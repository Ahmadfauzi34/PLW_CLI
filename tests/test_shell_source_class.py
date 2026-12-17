"""Shell source class (B1, Graphify grill 2026-12-18).

.sh/.bash join discovery/coverage; command-position references are
`script_reference` edges, never imports; computed paths are labeled
ambiguous candidates; unreferenced shebang/executable shell is an
entrypoint_candidate, plain unreferenced shell stays an orphan.
Negative fixtures pin the false-positive side.
"""

import os
import tempfile
import unittest
from pathlib import Path

from codebase.topology_analyzers import analyze_test_reachability
from core.analyzer_registry import analyze_orphan
from core.shared_graph import build_shared_graph
from language_semantics import (
    parse_shell_references,
    shell_entrypoint_candidate,
    source_language,
)


def _write(path: Path, content: str, executable: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    if executable:
        os.chmod(path, 0o755)


class ShellParserTests(unittest.TestCase):
    def _refs(self, content):
        return [
            (i["statement"], i["raw_import"],
             i.get("shell_dynamic_basename"))
            for i in parse_shell_references(content)
        ]

    def test_source_and_dot(self):
        self.assertEqual(
            self._refs("source ./lib.sh\n. ../common.bash\n"),
            [("source", "./lib.sh", None),
             ("source", "../common.bash", None)],
        )

    def test_interpreter_exec_and_path_call(self):
        self.assertEqual(
            self._refs(
                "bash -e scripts/build.sh && ./run.sh; exec ./serve.sh\n"
            ),
            [("interpreter", "scripts/build.sh", None),
             ("path_call", "./run.sh", None),
             ("path_call", "./serve.sh", None)],
        )

    def test_comment_string_and_assignment_never_reference(self):
        self.assertEqual(
            self._refs(
                "# bash ./nope.sh\n"
                'echo "bash ./nope.sh"\n'
                "X=./nope.sh\n"
                "echo ./nope.sh\n"
                "printf 'exec ./nope.sh\\n'\n"
            ),
            [],
        )

    def test_dynamic_path_is_candidate_not_certain(self):
        self.assertEqual(
            self._refs(
                'bash "$DIR/helper.sh"\n'
                '"$SCRIPT_DIR/lib.bash"\n'
                'bash "$SCRIPT"\n'
            ),
            [("interpreter", "helper.sh", "helper.sh"),
             ("path_call", "lib.bash", "lib.bash")],
        )

    def test_wrappers_keywords_and_bash_c(self):
        self.assertEqual(
            self._refs(
                "sudo env FOO=1 bash ./x.sh\n"
                "if ./check.sh; then source ./y.sh; fi\n"
                "bash -c './inner.sh'\n"
                "out=$(bash ./sub.sh)\n"
            ),
            [("interpreter", "./x.sh", None),
             ("path_call", "./check.sh", None),
             ("source", "./y.sh", None),
             ("path_call", "./inner.sh", None),
             ("interpreter", "./sub.sh", None)],
        )

    def test_absolute_and_extensionless_never_reference(self):
        self.assertEqual(
            self._refs("bash /usr/lib/x.sh\nsource lib/common\n"),
            [],
        )

    def test_entrypoint_candidate_signals(self):
        self.assertEqual(
            shell_entrypoint_candidate("#!/bin/sh\n", True),
            "shell_shebang_executable",
        )
        self.assertEqual(
            shell_entrypoint_candidate("#!/usr/bin/env bash\n", False),
            "shell_shebang",
        )
        self.assertEqual(
            shell_entrypoint_candidate("echo hi\n", True),
            "shell_executable",
        )
        self.assertIsNone(shell_entrypoint_candidate("echo hi\n", False))
        self.assertEqual(source_language("a/b.sh"), "shell")


class ShellGraphTests(unittest.TestCase):
    def _graph(self, files):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for rel, spec in files.items():
            content, executable = (
                spec if isinstance(spec, tuple) else (spec, False)
            )
            _write(root / rel, content, executable)
        return build_shared_graph(str(root))

    def _suffixes(self, paths):
        return sorted("/".join(p.split("/")[-2:]) for p in paths)

    def test_script_reference_edges_and_coverage(self):
        graph = self._graph({
            "main.sh": ("#!/bin/sh\nsource ./lib.sh\nbash tools/build.sh\n", True),
            "lib.sh": "echo lib\n",
            "tools/build.sh": "echo build\n",
            "app.ts": "export const x = 1;\n",
        })
        coverage = graph["coverage"]
        self.assertEqual(coverage["files_discovered"], 4)
        self.assertEqual(coverage["files_analyzed"], 4)
        self.assertEqual(
            coverage["files_discovered"],
            coverage["files_analyzed"]
            + coverage["files_excluded"]
            + coverage["files_failed"],
        )
        natures = {
            (os.path.basename(d["source"]), os.path.basename(d["target"])):
                d["import_nature"]
            for d in graph["edge_details"]
        }
        self.assertEqual(natures[("main.sh", "lib.sh")], "script_reference")
        self.assertEqual(
            natures[("main.sh", "build.sh")], "script_reference"
        )
        self.assertEqual(graph["summary"]["script_reference_edge_count"], 2)

    def test_unreferenced_shell_classes(self):
        graph = self._graph({
            "install.sh": ("#!/bin/sh\necho install\n", True),
            "plain.sh": "echo plain\n",
            "lib.sh": "echo lib\n",
            "main.sh": "source ./lib.sh\n",
        })
        orphans = analyze_orphan(graph)
        inventory = {
            os.path.basename(i["file"]): i for i in orphans["inventory"]
        }
        self.assertEqual(
            inventory["install.sh"]["type"], "entrypoint_candidate"
        )
        self.assertEqual(
            inventory["install.sh"]["reason"], "shell_shebang_executable"
        )
        finding_files = {
            os.path.basename(f["file"]) for f in orphans["findings"]
        }
        # Plain unreferenced shell stays an honest orphan; the
        # referenced lib and the candidate do not.
        self.assertIn("plain.sh", finding_files)
        self.assertNotIn("install.sh", finding_files)
        self.assertNotIn("lib.sh", finding_files)
        meta = {
            os.path.basename(k): v
            for k, v in graph["node_metadata"].items()
        }
        self.assertFalse(meta["install.sh"]["is_entrypoint"])
        self.assertEqual(meta["lib.sh"]["fan_in"], 1)

    def test_dynamic_shell_path_candidate_not_certain(self):
        graph = self._graph({
            "main.sh": 'bash "$DIR/helper.sh"\n',
            "a/helper.sh": "echo a\n",
            "b/helper.sh": "echo b\n",
        })
        self.assertEqual(graph["edges"], [])
        ambiguous = graph["ambiguous_edges"]
        self.assertEqual(len(ambiguous), 2)
        self.assertTrue(all(
            e["resolution"] == "ambiguous_shell_dynamic_path"
            and e["reason"] == "dynamic_shell_path"
            and e["import_nature"] == "script_reference"
            for e in ambiguous
        ))
        orphans = analyze_orphan(graph)
        candidates = orphans["summary"]["shell_dynamic_candidates"]
        self.assertEqual(len(candidates), 2)
        self.assertTrue(all(
            c["status"] == "potential_unproven" for c in candidates
        ))
        finding_files = {
            os.path.basename(f["file"]) for f in orphans["findings"]
        }
        self.assertNotIn("helper.sh", finding_files)

    def test_pure_shell_islands_excluded_from_testless(self):
        # Scripts are invoked (CI/Makefile/operator), not test-imported:
        # a pure-shell island carries no testless signal and is counted
        # as excluded, never silent. A mixed shell+code island stays.
        graph = self._graph({
            "install.sh": ("#!/bin/sh\necho install\n", True),
            "chain.sh": "bash helper.sh\n",
            "helper.sh": "echo helper\n",
            "lonely.py": "VALUE = 1\n",
        })
        result = analyze_test_reachability(graph)
        testless_files = {
            os.path.basename(f)
            for c in result["testless_components"]
            for f in c["source_files"]
        }
        self.assertNotIn("install.sh", testless_files)
        self.assertNotIn("chain.sh", testless_files)
        self.assertNotIn("helper.sh", testless_files)
        self.assertIn("lonely.py", testless_files)
        # Exclusion is declared with its count: install.sh singleton +
        # chain/helper island.
        self.assertEqual(
            result["summary"]["shell_only_testless_components_excluded"],
            2,
        )
        self.assertEqual(
            result["summary"]["testless_component_count"],
            len(result["testless_components"]),
        )


if __name__ == "__main__":
    unittest.main()
