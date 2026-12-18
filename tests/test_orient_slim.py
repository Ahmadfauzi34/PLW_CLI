"""Orient slim JSON default (review 0.2.60): counts + capped examples,
--full returns the old envelope, receipt chain reads slim unchanged."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import plw_cli
from core.cli.agent_cmds import _slim_orient_result


def _big_envelope():
    return {
        "schema_version": "4.2.0-agent-work",
        "mode": "work",
        "target_orientation": {"engine": {
            "available": True,
            "symbol_edges": [{"caller": f"f{i}", "callee": "g"} for i in range(1200)],
            "symbol_nodes": [{"symbol": f"s{i}"} for i in range(400)],
            "engine_file_edges": [{"from": f"a{i}", "to": "b"} for i in range(400)],
            "coverage": {"symbol_edges": 1200},
        }},
        "finding_projection": {
            "selected": [{"analyzer": "x", "blob": "y" * 5000} for _ in range(24)],
            "selected_count": 24, "eligible_count": 48, "truncated": True, "limit": 24,
        },
        "target_resolution": {
            "resolution": {"state": "AMBIGUOUS", "selected_targets": []},
            "candidate_targets": [{"file": f"f{i}.py"} for i in range(30)],
        },
        "receipt": {"schema_version": "plw-task-receipt-v1", "stage": "orient"},
        "next": {"command": "plw resolve-target", "stage": "resolve-target"},
    }


class OrientSlimTest(unittest.TestCase):
    def test_slim_caps_declared_and_receipt_verbatim(self):
        full = _big_envelope()
        slim = _slim_orient_result(full)
        self.assertEqual(slim["schema_version"], "4.3.0-agent-work")
        self.assertEqual(slim["receipt"], full["receipt"])
        self.assertEqual(slim["next"], full["next"])
        eng = slim["target_orientation"]["engine"]
        self.assertEqual(eng["symbol_edges"]["count"], 1200)
        self.assertEqual(len(eng["symbol_edges"]["examples"]), 5)
        self.assertTrue(eng["symbol_edges"]["truncated"])
        self.assertEqual(len(slim["finding_projection"]["selected"]), 3)
        self.assertEqual(slim["finding_projection"]["selected_count"], 24)
        self.assertEqual(len(slim["target_resolution"]["candidate_targets"]), 8)
        trunc = slim["orient_projection"]["truncated_sections"]
        self.assertEqual(trunc["target_orientation.engine.symbol_edges"]["total"], 1200)
        self.assertEqual(trunc["finding_projection.selected"]["total"], 24)
        self.assertLess(len(json.dumps(slim)), 100 * 1024)
        # input untouched
        self.assertEqual(len(full["target_orientation"]["engine"]["symbol_edges"]), 1200)

    def test_full_flag_returns_old_envelope_and_slim_receipt_chains(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            (repo / "main.py").write_text("def fix_bug():\n    return 1\n", encoding="utf-8")
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = plw_cli.cmd_agent(["orient", str(repo), "--task", "fix bug", "--json"])
            self.assertEqual(rc, 0)
            slim = json.loads(buf.getvalue())
            self.assertEqual(slim["schema_version"], "4.3.0-agent-work")
            self.assertIn("orient_projection", slim)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = plw_cli.cmd_agent(
                    ["orient", str(repo), "--task", "fix bug", "--json", "--full"])
            self.assertEqual(rc, 0)
            full = json.loads(buf.getvalue())
            self.assertEqual(full["schema_version"], "4.2.0-agent-work")
            self.assertNotIn("orient_projection", full)
            # receipt chain: slim receipt feeds resolve-target unchanged
            rcpt = repo / "receipt.json"
            rcpt.write_text(json.dumps(slim["receipt"]), encoding="utf-8")
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = plw_cli.cmd_resolve_target(
                    [str(repo), "--task", "fix bug", "--receipt", str(rcpt), "--json"])
            self.assertEqual(rc, 0)
            nxt = json.loads(buf.getvalue())
            self.assertEqual(nxt["receipt"]["stage"], "resolve-target")
            self.assertEqual(nxt["next"]["stage"], "evidence-needs")


if __name__ == "__main__":
    unittest.main()
