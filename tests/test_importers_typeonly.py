"""PR1 Graphify steal: `plw importers` + type-only SCC line in check."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import plw_cli
import hott_kernel
from core.cli.help_text import PLW_CLI_HELP_TEXT


def _repo(files):
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return tmp, str(root)


FILES = {
    "src/b.ts": "export const b = 1;\nexport type B = number;\n",
    "src/a.ts": "import { b } from './b';\nexport const a = b;\n",
    "src/c.ts": "import type { B } from './b';\nexport const c: B = 2;\n",
    "src/dyn.ts": (
        "import * as path from 'path';\n"
        "export async function load(dir: string) {\n"
        "  return import(path.join(dir, 'b.ts'));\n"
        "}\n"
    ),
    "src/lonely.ts": "export const lonely = 0;\n",
    # type-only cycle x <-> y
    "src/x.ts": "import type { Y } from './y';\nexport type X = Y;\n",
    "src/y.ts": "import type { X } from './x';\nexport type Y = X;\n",
}


class TestImporters(unittest.TestCase):
    def setUp(self):
        self._tmp, self.root = _repo(FILES)
        self.addCleanup(self._tmp.cleanup)

    def test_certain_and_type_only_labeled(self):
        result = hott_kernel.kernel_importers(self.root, "src/b.ts")
        self.assertTrue(result["exists"])
        by_file = {Path(r["file"]).name: r for r in result["importers"]}
        self.assertEqual(by_file["a.ts"]["line"], 1)
        self.assertEqual(by_file["a.ts"]["import_nature"], "runtime")
        self.assertEqual(by_file["c.ts"]["import_nature"], "type_only")

    def test_mixed_value_and_type_labeled(self):
        tmp, root = _repo({
            "src/b.ts": "export const b = 1;\nexport type B = number;\n",
            "src/m.ts": (
                "import { b } from './b';\n"
                "import type { B } from './b';\n"
                "export const m: B = b;\n"
            ),
        })
        self.addCleanup(tmp.cleanup)
        result = hott_kernel.kernel_importers(root, "src/b.ts")
        self.assertEqual(result["schema_version"], "3.0.0-kernel")
        self.assertIn("targeted-query family", result["note"])
        row = result["importers"][0]
        self.assertEqual(row["import_nature"], "mixed")
        self.assertEqual(row["import_natures"], ["runtime", "type_only"])
        self.assertEqual(row["line_evidence"], "heuristic_pointer")

    def test_common_stem_line_is_specifier_matched(self):
        # 'utils'/'index' stems match unrelated earlier lines; the
        # evidence line must be the specifier that resolves to target.
        tmp, root = _repo({
            "src/utils.ts": "export const u = 1;\n",
            "src/utils-helpers.ts": "export const h = 1;\n",
            "src/feature/index.ts": "export const f = 1;\n",
            "src/main.ts": (
                "import { h } from './utils-helpers';\n"
                "// utils and index mentioned in a comment\n"
                "import { u } from './utils';\n"
                "import { f } from './feature';\n"
                "export const main = h + u + f;\n"
            ),
        })
        self.addCleanup(tmp.cleanup)
        utils = hott_kernel.kernel_importers(root, "src/utils.ts")
        self.assertEqual(utils["importers"][0]["line"], 3)
        index = hott_kernel.kernel_importers(root, "src/feature/index.ts")
        self.assertEqual(index["importers"][0]["line"], 4)

    def test_ambiguous_separate_not_certain(self):
        result = hott_kernel.kernel_importers(self.root, "src/b.ts")
        certain = {Path(r["file"]).name for r in result["importers"]}
        self.assertNotIn("dyn.ts", certain)
        amb = result["ambiguous_importers"]
        self.assertEqual([Path(r["file"]).name for r in amb], ["dyn.ts"])
        self.assertEqual(amb[0]["resolution"], "ambiguous_dynamic_import_basename")
        self.assertEqual(amb[0]["reason"], "dynamic_import")

    def test_zero_and_unknown_honest(self):
        zero = hott_kernel.kernel_importers(self.root, "src/lonely.ts")
        self.assertTrue(zero["exists"])
        self.assertEqual(zero["importer_count"], 0)
        missing = hott_kernel.kernel_importers(self.root, "src/nope.ts")
        self.assertFalse(missing["exists"])
        self.assertEqual(missing["error"], "file_not_found_in_graph")

    def test_cli_human_and_help_map(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = plw_cli.cmd_importers(["src/b.ts", self.root])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("src/a.ts:1", out)
        self.assertIn("[type_only]", out)
        self.assertIn("Ambiguous candidates", out)
        self.assertIn("plw importers <file> [root]", PLW_CLI_HELP_TEXT)
        self.assertLess(len(PLW_CLI_HELP_TEXT.split()), 900)

    def test_check_type_only_field_and_line(self):
        result = hott_kernel.kernel_analyze(self.root, output_mode="summary")
        self.assertEqual(result["unified_summary"]["type_only_cyclic_sccs"], 1)
        buf = io.StringIO()
        with redirect_stdout(buf):
            plw_cli._format_check_output(result)
        self.assertIn("Type-only SCCs: 1", buf.getvalue())
        # not a finding
        self.assertFalse(any(
            "type_only" in str(f.get("type", ""))
            for f in result.get("findings", [])
        ))


if __name__ == "__main__":
    unittest.main()
