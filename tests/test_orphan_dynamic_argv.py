"""Orphan false positives, risky group (grill 2026-12-18).

Dynamic-import basename literals are ambiguous candidates, never
certain edges; CLI content signals are a declared
entrypoint_candidate class, never an entrypoint claim. Negative
fixtures pin the false-negative side of both mechanisms.
"""

import tempfile
import unittest
from pathlib import Path

from core.analyzer_registry import analyze_orphan
from core.kernel.inspection import _observation_surface_summary
from core.shared_graph import build_shared_graph
from language_semantics import (
    cli_entrypoint_candidate,
    dynamic_import_basename_refs,
    dynamic_import_basenames,
)


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


class DynamicImportBasenameTests(unittest.TestCase):
    def test_literal_in_import_path_join(self):
        self.assertEqual(
            dynamic_import_basenames(
                "const {load} = await import("
                "pathToFileURL(path.join(packageDir, 'node.mjs')).href);"
            ),
            ["node.mjs"],
        )
        self.assertEqual(
            dynamic_import_basenames(
                "await import(path.resolve(dir, \"plugin.js\"));"
            ),
            ["plugin.js"],
        )

    def test_reason_separates_import_from_path_composition(self):
        # Literal inside import(...): a load is proven.
        self.assertEqual(
            dynamic_import_basename_refs(
                "await import(path.join(dir, 'loaded.mjs'));"
            ),
            [("loaded.mjs", "dynamic_import")],
        )
        # Bare path composition: weaker existence reference only.
        self.assertEqual(
            dynamic_import_basename_refs(
                "const p = path.join(dir, 'maybe.mjs');"
                "if (existsSync(p)) run(p);"
            ),
            [("maybe.mjs", "path_composition_only")],
        )
        # Both contexts: the stronger reason wins.
        self.assertEqual(
            dynamic_import_basename_refs(
                "const p = path.resolve(dir, 'both.mjs');"
                "await import(path.join(dir, 'both.mjs'));"
            ),
            [("both.mjs", "dynamic_import")],
        )

    def test_basename_outside_import_context_never_candidate(self):
        self.assertEqual(
            dynamic_import_basenames(
                "const name = 'node.mjs'; console.log('other.js');"
                "const p = join(dir, 'bare.js');"
            ),
            [],
        )

    def test_path_literal_and_non_source_never_candidate(self):
        # A full relative specifier is the certain resolver's job;
        # a composed subpath is not a basename; data files are not
        # module candidates.
        self.assertEqual(
            dynamic_import_basenames(
                "await import('./real.js');"
                "await import(path.join(dir, 'sub/inner.js'));"
                "await import(path.join(dir, 'data.json'));"
            ),
            [],
        )


class ShadowSecondaryRecordingTests(unittest.TestCase):
    def test_shadow_still_records_dynamic_candidate(self):
        # Formal check 2026-12-22: secondary dynamic/shell
        # candidates are recorded regardless of primary class;
        # the variant-shadow branch used to skip recording.
        out = analyze_orphan({
            "node_metadata": {"x.ts": {
                "fan_in": 0, "is_entrypoint": False, "is_test": False,
                "variant_shadow_of": "live.ts",
                "dynamic_import_referenced_by": ["a.ts"],
                "dynamic_import_candidates": ["a.ts"],
                "shell_dynamic_referenced_by": ["a.sh"],
                "shell_dynamic_candidates": ["a.sh"],
            }},
            "coverage": {},
        })
        self.assertEqual(
            len(out["summary"]["variant_shadow_suppressed"]), 1)
        self.assertEqual(
            len(out["summary"]["dynamic_import_candidates"]), 1)
        self.assertEqual(
            len(out["summary"]["shell_dynamic_candidates"]), 1)
        self.assertEqual(out["findings"], [])


class CliEntrypointCandidateTests(unittest.TestCase):
    def test_argv_top_level_with_usage(self):
        self.assertEqual(
            cli_entrypoint_candidate(
                "import {run} from './run.mjs';\n"
                "if (process.argv.length !== 4) throw new Error("
                "'usage: node tool.mjs HOST');\n"
                "run(process.argv[2]);\n"
            ),
            "cli_argv",
        )

    def test_argv_inside_function_is_library(self):
        self.assertIsNone(
            cli_entrypoint_candidate(
                "export function parse() {\n"
                "  const usage = 'usage: tool';\n"
                "  return process.argv[2] ?? usage;\n"
                "}\n"
            )
        )

    def test_top_level_main_call_without_exports(self):
        self.assertEqual(
            cli_entrypoint_candidate(
                "async function train() {}\n"
                "train().catch(console.error);\n"
            ),
            "top_level_main_call",
        )

    def test_top_level_call_with_exports_is_library_init(self):
        self.assertIsNone(
            cli_entrypoint_candidate(
                "function init() {}\ninit();\nexport const x = 1;\n"
            )
        )

    def test_top_level_call_with_commonjs_exports_is_library(self):
        for tail in (
            "module.exports = {init};\n",
            "module.exports.init = init;\n",
            "exports.init = init;\n",
        ):
            self.assertIsNone(
                cli_entrypoint_candidate(
                    "function init() {}\ninit();\n" + tail
                ),
                tail,
            )

    def test_regex_literal_braces_do_not_skew_depth(self):
        # Brace-bearing regex literals around a library argv read:
        # the heuristic must not promote it to top level.
        for head in ("const re = /}/;\n", "const re = /[{}]/;\n"):
            self.assertIsNone(
                cli_entrypoint_candidate(
                    head
                    + "export function parse() {\n"
                    "  const usage = 'usage: tool';\n"
                    "  return process.argv[2] ?? usage;\n"
                    "}\n"
                ),
                head,
            )
        self.assertIsNone(
            cli_entrypoint_candidate(
                "export function parse() {\n"
                "  const re = /{/;\n"
                "  const usage = 'usage: tool';\n"
                "  return process.argv[2] ?? usage;\n"
                "}\n"
            )
        )


class OrphanRiskyGroupFixtureTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name) / "repo"
        # Dynamic import of a composed basename matching two files.
        _write(
            self.repo / "src/host.mjs",
            "import path from 'node:path';\n"
            "export async function load(dir) {\n"
            "  return import(path.join(dir, 'plugin.mjs'));\n"
            "}\n",
        )
        _write(self.repo / "a/plugin.mjs", "export const a = 1;\n")
        _write(self.repo / "b/plugin.mjs", "export const b = 1;\n")
        # Single candidate still ambiguous, never certain.
        _write(
            self.repo / "src/loader.mjs",
            "import path from 'node:path';\n"
            "export const load = (dir) =>"
            " import(path.join(dir, 'only.mjs'));\n",
        )
        _write(self.repo / "lib/only.mjs", "export const only = 1;\n")
        # Path composition without import: weaker reason label.
        _write(
            self.repo / "src/probe.mjs",
            "import path from 'node:path';\n"
            "import {existsSync} from 'node:fs';\n"
            "export const probe = (dir) =>"
            " existsSync(path.join(dir, 'probed.mjs'));\n",
        )
        _write(self.repo / "lib/probed.mjs", "export const p = 1;\n")
        # Basename string without import context: no candidate.
        _write(
            self.repo / "src/mention.mjs",
            "export const name = 'mentioned.mjs';\n",
        )
        _write(self.repo / "lib/mentioned.mjs", "export const m = 1;\n")
        # CLI argv signal, rp init_ingress shape.
        _write(
            self.repo / "tools/init.mjs",
            "if (process.argv.length !== 3) throw new Error("
            "'usage: node init.mjs HOST');\n"
            "console.log(process.argv[2]);\n",
        )
        # Top-level main call, rp train-rl shape.
        _write(
            self.repo / "scripts/train.ts",
            "async function train() {}\ntrain().catch(console.error);\n",
        )
        # Library reading argv inside a function: stays orphan.
        _write(
            self.repo / "src/arglib.ts",
            "export function arg() {\n"
            "  const usage = 'usage: lib';\n"
            "  return process.argv[2] ?? usage;\n"
            "}\n",
        )
        # scripts/ location alone is not a signal.
        _write(
            self.repo / "scripts/dead.ts",
            "export const dead = 1;\n",
        )
        self.graph = build_shared_graph(str(self.repo))
        self.orphans = analyze_orphan(self.graph)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _meta(self, suffix: str):
        for fp, meta in self.graph["node_metadata"].items():
            if fp.endswith(suffix):
                return fp, meta
        self.fail(f"no node ending {suffix}")

    def _orphan_suffixes(self):
        return {
            f["file"].split("/repo/")[-1] for f in self.orphans["findings"]
        }

    def test_basename_matching_two_files_is_ambiguous_not_certain(self):
        for suffix in ("a/plugin.mjs", "b/plugin.mjs"):
            _, meta = self._meta(suffix)
            self.assertEqual(meta["fan_in"], 0, suffix)
            self.assertEqual(meta["fan_in_ambiguous"], 1, suffix)
            self.assertNotIn(suffix, self._orphan_suffixes())
        ambiguous = [
            e for e in self.graph["ambiguous_edges"]
            if e["resolution"] == "ambiguous_dynamic_import_basename"
            and e["raw_import"] == "plugin.mjs"
        ]
        self.assertEqual(len(ambiguous), 2)
        for edge in ambiguous:
            self.assertEqual(len(edge["candidates"]), 2)
            self.assertEqual(edge["reason"], "dynamic_import")
        certain = {(s, t) for s, t in self.graph["edges"]}
        self.assertFalse(any(
            t.endswith("plugin.mjs") for _, t in certain
        ))
        potential = {
            item["file"].split("/repo/")[-1]: item
            for item in self.orphans["summary"]["dynamic_import_candidates"]
        }
        self.assertEqual(potential["a/plugin.mjs"]["status"],
                         "potential_unproven")
        self.assertEqual(len(potential["a/plugin.mjs"]["candidates"]), 2)
        self.assertEqual(potential["a/plugin.mjs"]["reasons"],
                         ["dynamic_import"])

    def test_path_composition_only_reason_is_weaker_label(self):
        _, meta = self._meta("lib/probed.mjs")
        self.assertEqual(meta["fan_in"], 0)
        self.assertEqual(meta["dynamic_import_reasons"],
                         ["path_composition_only"])
        self.assertNotIn("lib/probed.mjs", self._orphan_suffixes())
        edges = [
            e for e in self.graph["ambiguous_edges"]
            if e["raw_import"] == "probed.mjs"
        ]
        self.assertEqual(len(edges), 1)
        self.assertEqual(edges[0]["reason"], "path_composition_only")

    def test_single_candidate_still_potential_unproven(self):
        _, meta = self._meta("lib/only.mjs")
        self.assertEqual(meta["fan_in"], 0)
        self.assertEqual(meta["fan_in_ambiguous"], 1)
        self.assertNotIn("lib/only.mjs", self._orphan_suffixes())

    def test_basename_without_import_context_stays_orphan(self):
        _, meta = self._meta("lib/mentioned.mjs")
        self.assertEqual(meta.get("fan_in_ambiguous", 0), 0)
        self.assertIn("lib/mentioned.mjs", self._orphan_suffixes())

    def test_cli_signals_are_entrypoint_candidates_not_entrypoints(self):
        inventory = {
            item["file"].split("/repo/")[-1]: item
            for item in self.orphans["inventory"]
        }
        self.assertEqual(inventory["tools/init.mjs"]["type"],
                         "entrypoint_candidate")
        self.assertEqual(inventory["tools/init.mjs"]["reason"], "cli_argv")
        self.assertEqual(inventory["scripts/train.ts"]["type"],
                         "entrypoint_candidate")
        self.assertEqual(inventory["scripts/train.ts"]["reason"],
                         "top_level_main_call")
        for suffix in ("tools/init.mjs", "scripts/train.ts"):
            _, meta = self._meta(suffix)
            self.assertFalse(meta["is_entrypoint"], suffix)
            self.assertNotIn(suffix, self._orphan_suffixes())

    def test_argv_in_function_and_scripts_location_stay_orphans(self):
        self.assertIn("src/arglib.ts", self._orphan_suffixes())
        self.assertIn("scripts/dead.ts", self._orphan_suffixes())

    def test_entrypoint_candidate_counted_in_inventory_counts(self):
        surface = _observation_surface_summary(
            {"results": {"topo.orphan": self.orphans}}
        )["observation_surface"]
        self.assertEqual(
            surface["inventory_counts"].get("entrypoint_candidate"), 2
        )


if __name__ == "__main__":
    unittest.main()
