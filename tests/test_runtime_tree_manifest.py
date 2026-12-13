"""Runtime tree manifest oracle (capsule refactor stage 0, 2026-12-14).

The manifest is the equivalence proof for moving the runtime source
from capsule+overlays to tracked files: the verifier must fail on a
missing, extra, content-changed, or mode-changed file, and pass only
on an identical tree. Non-Python files and empty files are part of
the tree; __pycache__/*.pyc build artifacts are not.
"""

import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "runtime_tree_manifest", REPO_ROOT / "scripts" / "runtime_tree_manifest.py"
)
manifest = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(manifest)

DIRS = ("core", "skills")
ROOT_FILES = ("plw_cli.py",)


def _write(root: Path, rel: str, content: bytes = b"x = 1\n") -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


class ManifestVerifierTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _write(self.root, "plw_cli.py")
        _write(self.root, "core/__init__.py", b"")
        _write(self.root, "core/mod.py")
        _write(self.root, "skills/guide.md", b"# guide\n")
        self.expected = manifest.collect_entries(self.root, DIRS, ROOT_FILES)

    def tearDown(self):
        self._tmp.cleanup()

    def problems(self):
        actual = manifest.collect_entries(self.root, DIRS, ROOT_FILES)
        return manifest.compare_entries(self.expected, actual)

    def test_identical_tree_passes_and_counts_md_and_empty(self):
        paths = [entry["path"] for entry in self.expected]
        self.assertEqual(
            paths,
            ["core/__init__.py", "core/mod.py", "plw_cli.py", "skills/guide.md"],
        )
        self.assertEqual(self.problems(), [])

    def test_missing_file_fails(self):
        (self.root / "core/mod.py").unlink()
        self.assertEqual(self.problems(), ["missing: core/mod.py"])

    def test_extra_file_fails(self):
        _write(self.root, "core/new.py")
        self.assertEqual(self.problems(), ["extra: core/new.py"])

    def test_content_change_fails(self):
        _write(self.root, "core/mod.py", b"x = 2\n")
        self.assertEqual(self.problems(), ["content changed: core/mod.py"])

    def test_executable_bit_change_fails(self):
        path = self.root / "core/mod.py"
        os.chmod(path, 0o755)
        self.assertEqual(
            self.problems(), ["mode changed: core/mod.py (0644 -> 0755)"]
        )

    def test_pycache_and_pyc_are_outside_the_definition(self):
        _write(self.root, "core/__pycache__/mod.cpython-312.pyc", b"\x00")
        _write(self.root, "core/stray.pyc", b"\x00")
        self.assertEqual(self.problems(), [])

    def test_symlink_is_recorded_by_target(self):
        os.symlink("mod.py", self.root / "core/link.py")
        entries = manifest.collect_entries(self.root, DIRS, ROOT_FILES)
        link = next(e for e in entries if e["path"] == "core/link.py")
        self.assertEqual(link["type"], "symlink")
        self.assertEqual(link["link_target"], "mod.py")
        problems = manifest.compare_entries(self.expected, entries)
        self.assertEqual(problems, ["extra: core/link.py"])


class CommittedFixtureTests(unittest.TestCase):
    def test_fixture_matches_this_tree(self):
        # The stage-0 oracle: the committed fixture must describe the
        # runtime tree in this checkout exactly. In CI the tree is
        # the fresh unpack; after stage 1 it is also the tracked
        # source. Any source edit must regenerate the fixture in the
        # same change or this fails.
        fixture = json.loads(
            (REPO_ROOT / "runtime_source" / "MANIFEST.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(fixture["format_version"], manifest.FORMAT_VERSION)
        self.assertEqual(fixture["file_count"], len(fixture["entries"]))
        actual = manifest.collect_entries(REPO_ROOT)
        self.assertEqual(
            manifest.compare_entries(fixture["entries"], actual), []
        )


if __name__ == "__main__":
    unittest.main()
