"""Help teaching surface (audit 2026-12-18): one canonical first step,
top-level help as map+pointer, subcommand help that teaches standalone,
doctor/check next-step surfaces."""

import io
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import plw_cli
from core.cli.help_text import CANONICAL_FIRST_STEP, PLW_CLI_HELP_TEXT

ROOT = Path(__file__).resolve().parent.parent


def _help(fn, args=("--help",)):
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            fn(list(args))
    except SystemExit as exc:
        assert exc.code == 0, exc.code
    return " ".join(buf.getvalue().split())


class TestHelpTeachingSurface(unittest.TestCase):
    def test_canonical_first_step_everywhere(self):
        self.assertIn(CANONICAL_FIRST_STEP, PLW_CLI_HELP_TEXT)
        for name in ("AGENTS.md", "README.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn(CANONICAL_FIRST_STEP, text, name)
            self.assertNotIn("official first-contact entrypoint", text, name)
            self.assertNotIn("target-first entrypoint", text, name)

    def test_top_help_is_a_map(self):
        # Was 1,939 words; map+pointer stays well under the audit's
        # ~1,200-word target while keeping every command discoverable.
        self.assertLess(len(PLW_CLI_HELP_TEXT.split()), 900)
        for token in ("plw doctor", "plw topology [root]", "plw ast",
                      "plw agent orient", "plw check [root]", "plw calibrate",
                      "plw capability describe", "plw skill show",
                      "coverage", "orientation is not execution authority"):
            self.assertIn(token, PLW_CLI_HELP_TEXT)

    def test_subcommand_help_teaches_standalone(self):
        doctor = _help(plw_cli.cmd_doctor)
        self.assertIn("run first", doctor)
        self.assertIn("Stable topology", doctor)
        check = _help(plw_cli.cmd_check)
        self.assertIn("coverage", check)
        self.assertIn("public_surface", check)
        self.assertIn("entrypoint_candidate", check)
        self.assertIn("notable", check)
        topology = _help(plw_cli.cmd_topology)
        self.assertIn("not causality", topology)
        ast = _help(plw_cli.cmd_ast)
        self.assertIn("root-first", ast)
        self.assertIn("name-based leads", ast)
        agent = _help(plw_cli.cmd_agent)
        self.assertIn("orient", agent)
        self.assertIn("receipt", agent)
        self.assertIn("no execution", agent)

    def test_doctor_next_branches_on_readiness(self):
        ready = _help(plw_cli.cmd_doctor, (str(ROOT),))
        self.assertIn("# Next: map questions", ready)
        unready = io.StringIO()
        with redirect_stdout(unready):
            plw_cli.cmd_doctor(["/nonexistent-plw-root-xyz"])
        self.assertIn("# Next: fix the FAIL checks", unready.getvalue())
        self.assertNotIn("First contact: plw agent orient", unready.getvalue())

    def test_doctor_json_first_contact_alias(self):
        from core.portable_agent import doctor

        agent = doctor(str(ROOT))["agent"]
        self.assertEqual(agent["first_contact"], "plw doctor <root> --json")
        self.assertEqual(
            agent["direct_structural_first_contact"],
            agent["map_question_first_contact"],
        )
        self.assertIn("agent orient", agent["code_change_task_first_contact"])

    def test_agent_tool_capabilities_canonical_first_step(self):
        import agent_tool

        caps = agent_tool._capabilities()
        first = caps["first_contact_entrypoint"]
        self.assertIn("doctor", first["canonical_first_step"])
        self.assertEqual(first["map_question"]["mode"], "topology")
        self.assertIn("doctor", caps["semantic_bootstrap"]["first_contact_path"])

    def test_agent_tool_help_does_not_wait_on_stdin(self):
        import agent_tool

        buf = io.StringIO()
        import sys
        from unittest import mock

        with mock.patch.object(sys, "argv", ["agent_tool.py", "--help"]), \
                redirect_stdout(buf):
            self.assertEqual(agent_tool.main(), 0)
        self.assertIn("stdin", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
