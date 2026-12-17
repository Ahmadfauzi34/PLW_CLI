"""Orphan false positives, safe group (grill 2026-12-18).

Worker URL literals are certain references; package.json
exports/bin/main are declared entrypoints; package.json files[] is a
declared public surface (inventory), never an entrypoint or an edge,
so dead code that merely ships stays readable as such.
"""

import json
import tempfile
import unittest
from pathlib import Path

from core.analyzer_registry import analyze_orphan
from core.kernel.inspection import _observation_surface_summary
from core.shared_graph import build_shared_graph
from language_semantics import package_json_public_surface, worker_url_imports


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


class WorkerUrlTests(unittest.TestCase):
    def test_literal_forms(self):
        self.assertEqual(
            worker_url_imports(
                "new Worker(new URL('lore-engine.worker', import.meta.url))"
            ),
            ["./lore-engine.worker"],
        )
        self.assertEqual(
            worker_url_imports(
                "new Worker(new URL('./a.ts?worker', import.meta.url));"
                "new SharedWorker(new URL('../b.js', import.meta.url))"
            ),
            ["./a.ts", "../b.js"],
        )

    def test_bare_url_asset_never_edge(self):
        # Non-module asset idiom: no Worker construction, no edge —
        # even when the literal names a source-looking file.
        self.assertEqual(
            worker_url_imports(
                "const u = new URL('./asset-data.ts', import.meta.url);"
                "fetch(u);"
                "const img = new URL('./logo.svg', import.meta.url);"
            ),
            [],
        )

    def test_external_literals_never_edge(self):
        self.assertEqual(
            worker_url_imports(
                "new Worker(new URL('https://cdn.example/w.js', import.meta.url));"
                "new Worker(new URL('/abs.js', import.meta.url));"
                "new Worker(new URL('//cdn.example/w.js', import.meta.url));"
                "new Worker(new URL('data:text/javascript,x', import.meta.url))"
            ),
            [],
        )


class OrphanSafeGroupFixtureTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name) / "repo"
        # Worker referenced extensionlessly, rp lore-engine shape.
        _write(
            self.repo / "src/engine.service.ts",
            "export class S { start() { return new Worker("
            "new URL('engine.worker', import.meta.url)); } }\n",
        )
        _write(self.repo / "src/engine.worker.ts", "export const w = 1;\n")
        # Worker URL to a missing file: unresolved, not an edge.
        _write(
            self.repo / "src/ghost.service.ts",
            "export class G { start() { return new Worker("
            "new URL('./missing.worker', import.meta.url)); } }\n",
        )
        # Subdir package: exports/bin/main entrypoints + files[] surface
        # containing a dead file and a directory entry with negation.
        _write(
            self.repo / "pkg/package.json",
            json.dumps({
                "name": "pkg",
                "main": "lib/main.js",
                "bin": {"pkg-cli": "bin/cli.js"},
                "exports": {".": "./lib/main.js", "./extra": "./lib/extra.js"},
                "files": ["lib/dead.js", "surface", "!surface/secret.js"],
            }),
        )
        _write(self.repo / "pkg/lib/main.js", "export const main = 1;\n")
        _write(self.repo / "pkg/lib/extra.js", "export const extra = 1;\n")
        _write(self.repo / "pkg/bin/cli.js", "console.log('cli');\n")
        _write(self.repo / "pkg/lib/dead.js", "export const dead = 1;\n")
        _write(self.repo / "pkg/surface/pub.js", "export const pub = 1;\n")
        _write(self.repo / "pkg/surface/secret.js", "export const s = 1;\n")
        _write(self.repo / "src/lonely.ts", "export const lonely = 1;\n")
        # Bare new URL asset reference: must not edge to the module.
        _write(
            self.repo / "src/asset.service.ts",
            "export const u = new URL('./asset-data.ts', "
            "import.meta.url);\n",
        )
        _write(self.repo / "src/asset-data.ts", "export const d = 1;\n")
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

    def test_worker_url_edges_to_sibling_with_extension_probing(self):
        worker_fp, worker_meta = self._meta("src/engine.worker.ts")
        self.assertEqual(worker_meta["fan_in"], 1)
        self.assertNotIn("src/engine.worker.ts", self._orphan_suffixes())
        edges = {(s.split("/repo/")[-1], t.split("/repo/")[-1])
                 for s, t in self.graph["edges"]}
        self.assertIn(
            ("src/engine.service.ts", "src/engine.worker.ts"), edges
        )

    def test_worker_url_missing_file_is_unresolved_not_edge(self):
        unresolved = [
            u for u in self.graph["unresolved_imports"]
            if u["raw_import"] == "./missing.worker"
        ]
        self.assertEqual(len(unresolved), 1)
        self.assertFalse(any(
            "missing" in target for _, target in self.graph["edges"]
        ))

    def test_package_entrypoints_declared(self):
        for suffix in ("pkg/lib/main.js", "pkg/lib/extra.js",
                       "pkg/bin/cli.js"):
            _, meta = self._meta(suffix)
            self.assertTrue(meta["is_entrypoint"], suffix)
            self.assertNotIn(suffix, self._orphan_suffixes())

    def test_files_surface_is_inventory_not_entrypoint(self):
        for suffix in ("pkg/lib/dead.js", "pkg/surface/pub.js"):
            _, meta = self._meta(suffix)
            self.assertFalse(meta["is_entrypoint"], suffix)
            self.assertEqual(meta.get("public_surface"), "package_files")
            self.assertEqual(meta["fan_in"], 0)
            self.assertNotIn(suffix, self._orphan_suffixes())
        inventory = {
            item["file"].split("/repo/")[-1]: item
            for item in self.orphans["inventory"]
        }
        self.assertEqual(
            set(inventory), {"pkg/lib/dead.js", "pkg/surface/pub.js"}
        )
        for item in inventory.values():
            self.assertEqual(item["type"], "public_surface")
            self.assertEqual(item["reason"], "package_files")
            self.assertIn("No in-repo importer", item["observation"])

    def test_negated_files_entry_and_lonely_stay_orphans(self):
        # !surface/secret.js is excluded from the publish surface, and
        # an ordinary unreferenced file is untouched by this change.
        self.assertIn("pkg/surface/secret.js", self._orphan_suffixes())
        self.assertIn("src/lonely.ts", self._orphan_suffixes())

    def test_bare_url_asset_module_stays_orphan_no_edge(self):
        _, meta = self._meta("src/asset-data.ts")
        self.assertEqual(meta["fan_in"], 0)
        self.assertIn("src/asset-data.ts", self._orphan_suffixes())
        self.assertFalse(any(
            target.endswith("src/asset-data.ts")
            for _, target in self.graph["edges"]
        ))

    def test_public_surface_counted_in_inventory_counts(self):
        surface = _observation_surface_summary(
            {"results": {"topo.orphan": self.orphans}}
        )["observation_surface"]
        self.assertEqual(surface["inventory_counts"], {"public_surface": 2})
        self.assertEqual(surface["inventory_count"], 2)


class NpmFilesGlobTests(unittest.TestCase):
    def test_star_stays_in_segment_and_negation_is_ordered(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            _write(
                repo / "package.json",
                json.dumps({
                    "name": "globpkg",
                    "files": [
                        "*.js",
                        "lib/*.js",
                        "!lib/top.js",
                        "lib/top.js",
                        "lib/**/*.js",
                        "!lib/sub/deep.js",
                    ],
                }),
            )
            rels = [
                "root.js",
                "sub/rootish.js",
                "lib/top.js",
                "lib/sub/deep.js",
                "lib/sub/keep.js",
                "other/x.js",
            ]
            for rel in rels:
                _write(repo / rel, "export const x = 1;\n")
            surface = package_json_public_surface(
                str(repo), {str(repo / rel) for rel in rels}
            )
            got = {
                Path(fp).relative_to(repo).as_posix() for fp in surface
            }
            # *.js is root-only; lib/*.js does not reach lib/sub;
            # !lib/top.js then lib/top.js re-includes (ordered);
            # lib/**/*.js reaches the subdir, then deep is negated.
            self.assertEqual(
                got, {"root.js", "lib/top.js", "lib/sub/keep.js"}
            )


if __name__ == "__main__":
    unittest.main()
