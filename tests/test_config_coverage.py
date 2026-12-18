"""B2 config class: separate invariant, layered referenced classes."""

import json
import os
import tempfile
import unittest

from core.config_coverage import build_config_coverage
from core.shared_graph import build_shared_graph, DEFAULT_IGNORE_DIRS
from core.analyzer_registry import analyze_orphan


def _write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


class ConfigCoverageTests(unittest.TestCase):
    def _fixture(self, root):
        _write(root, "package.json", '{"name":"x"}\n')
        _write(root, "tsconfig.json", "{}\n")
        _write(root, "package-lock.json", "{}\n")
        _write(root, "Makefile", "run:\n\tbash scripts/deploy.sh\n")
        _write(root, ".github/workflows/ci.yml", "jobs: {}\n")
        _write(root, "config/app.yaml", "key: value\n")
        _write(root, "config/dead.toml", "x = 1\n")
        _write(root, "tests/fixtures/sample.json", "{}\n")
        _write(root, "build/gen.json", "{}\n")
        _write(root, "node_modules/dep/package.json", "{}\n")
        _write(root, "main.py", "open('config/app.yaml')\n")
        _write(root, "scripts/deploy.sh", "#!/bin/bash\necho hi\n")
        os.chmod(os.path.join(root, "scripts/deploy.sh"), 0o755)

    def test_invariant_and_classes(self):
        with tempfile.TemporaryDirectory() as root:
            self._fixture(root)
            block = build_config_coverage(
                root, set(DEFAULT_IGNORE_DIRS),
                {"main.py": "open('config/app.yaml')\n"},
                {"scripts/deploy.sh"},
            )
            self.assertEqual(
                block["discovered"],
                block["platform_convention"] + block["literal_referenced"]
                + block["unreferenced"] + block["excluded_lockfile"],
            )
            by_file = {i["file"]: i for i in block["items"]}
            self.assertEqual(by_file["package.json"]["class"], "platform_convention")
            self.assertEqual(by_file[".github/workflows/ci.yml"]["subclass"], "platform")
            self.assertEqual(by_file["Makefile"]["class"], "platform_convention")
            self.assertEqual(by_file["package-lock.json"]["class"], "excluded_lockfile")
            self.assertEqual(by_file["package-lock.json"]["reason"],
                             "excluded_config:lockfile")
            self.assertEqual(by_file["config/app.yaml"]["class"], "literal_referenced")
            self.assertEqual(
                by_file["config/app.yaml"]["referenced_by"][0]["line_evidence"],
                "heuristic_pointer",
            )
            # Full relative path mentioned: stronger evidence class.
            self.assertEqual(
                by_file["config/app.yaml"]["referenced_by"][0]["match_kind"],
                "path",
            )
            self.assertEqual(
                block["shell_references"]["scripts/deploy.sh"][0]["match_kind"],
                "path",
            )
            self.assertEqual(by_file["config/dead.toml"]["class"], "unreferenced_config")
            self.assertIn("test_fixture", by_file["tests/fixtures/sample.json"]["tags"])
            self.assertIn("generated_like", by_file["build/gen.json"]["tags"])
            self.assertNotIn("node_modules/dep/package.json", by_file)
            # Makefile -> shell literal reference (closes B1 limit).
            self.assertIn("scripts/deploy.sh", block["shell_references"])
            self.assertEqual(
                block["shell_references"]["scripts/deploy.sh"][0]["file"],
                "Makefile",
            )

    def test_graph_code_numbers_unmoved_and_shell_referenced(self):
        with tempfile.TemporaryDirectory() as root:
            self._fixture(root)
            graph = build_shared_graph(root)
            cov = graph["coverage"]
            self.assertEqual(
                cov["files_discovered"],
                cov["files_analyzed"] + cov["files_excluded"] + cov["files_failed"],
            )
            self.assertIn("config", cov)
            # Config files are not graph nodes.
            self.assertFalse(any(f.endswith(".yaml") for f in graph["vertices"]))
            result = analyze_orphan(graph)
            types = {(i["type"], i["file"]) for i in result["inventory"]}
            self.assertTrue(any(t == "config_referenced" and f.endswith("deploy.sh")
                                for t, f in types))
            self.assertFalse(any(t == "entrypoint_candidate" and f.endswith("deploy.sh")
                                 for t, f in types))
            self.assertIn(("unreferenced_config", "config/dead.toml"), types)
            self.assertFalse(any(f["file"].endswith(".toml")
                                 for f in result["findings"]))

    def test_config_to_config_literal(self):
        with tempfile.TemporaryDirectory() as root:
            _write(root, "a.yaml", "include: b.yaml\n")
            _write(root, "b.yaml", "x: 1\n")
            block = build_config_coverage(root, set(DEFAULT_IGNORE_DIRS), {}, set())
            by_file = {i["file"]: i for i in block["items"]}
            self.assertEqual(by_file["b.yaml"]["class"], "literal_referenced")
            # Bare name only: weaker evidence class, labeled as such.
            self.assertEqual(
                by_file["b.yaml"]["referenced_by"][0]["match_kind"],
                "basename_only",
            )

    def test_generic_basename_needs_path_match(self):
        with tempfile.TemporaryDirectory() as root:
            _write(root, "cfg/config.json", "{}\n")
            _write(root, "cfg/settings.yaml", "x: 1\n")
            _write(root, "index.json", "{}\n")
            _write(root, "data/model.json", "{}\n")
            _write(root, "cfg/specific.yaml", "x: 1\n")
            _write(root, "deep/nested/thing.yaml", "x: 1\n")
            _write(root, "Makefile", "run:\n\tbash main.sh\n")
            code = (
                "open('config.json')\n"          # bare generic: no
                "open('cfg/settings.yaml')\n"    # path generic: yes
                "open('./index.json')\n"         # ./path generic: yes
                "open('model.json')\n"           # bare generic: no
                "open('specific.yaml')\n"        # bare specific: yes
                "open('nested/thing.yaml')\n"    # suffix path: yes
                "open('./specific.yaml')\n"      # ./bare specific: basename
            )
            block = build_config_coverage(
                root, set(DEFAULT_IGNORE_DIRS),
                {"main.py": code}, {"scripts/main.sh"},
            )
            by_file = {i["file"]: i for i in block["items"]}
            self.assertEqual(by_file["cfg/config.json"]["class"],
                             "unreferenced_config")
            self.assertEqual(by_file["data/model.json"]["class"],
                             "unreferenced_config")
            self.assertEqual(by_file["cfg/settings.yaml"]["class"],
                             "literal_referenced")
            self.assertEqual(
                by_file["cfg/settings.yaml"]["referenced_by"][0]["match_kind"],
                "path",
            )
            self.assertEqual(by_file["index.json"]["class"],
                             "literal_referenced")
            self.assertEqual(
                by_file["index.json"]["referenced_by"][0]["match_kind"],
                "path",
            )
            self.assertEqual(
                [h["match_kind"]
                 for h in by_file["cfg/specific.yaml"]["referenced_by"]],
                ["basename_only", "basename_only"],
            )
            self.assertEqual(
                by_file["deep/nested/thing.yaml"]["referenced_by"][0]["match_kind"],
                "path",
            )
            # Same rule for shell references: bare generic main.sh in
            # the Makefile does not raise scripts/main.sh.
            self.assertNotIn("scripts/main.sh", block["shell_references"])


if __name__ == "__main__":
    unittest.main()
