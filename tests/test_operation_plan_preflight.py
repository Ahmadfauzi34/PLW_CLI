"""Local guard for the operation-plan preflight invariants.

scripts/check_operation_plan_preflight.py runs in CI before the binary
build; these tests make the same breakage fail in the local suite.
The invariant list is read from the script itself (AST, no import
side effects) so the test cannot drift from the checker.
"""

import ast
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.operation_plan import resolve_operation_plan  # noqa: E402


def _invariants():
    tree = ast.parse(
        (ROOT / "scripts/check_operation_plan_preflight.py").read_text(
            encoding="utf-8"
        )
    )
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(
            node.targets[0], "id", None
        ) == "INVARIANTS":
            return ast.literal_eval(node.value)
    raise AssertionError("INVARIANTS not found in preflight script")


class InvariantMarkerTests(unittest.TestCase):
    def test_eleven_invariants_declared(self):
        self.assertEqual(len(_invariants()), 11)

    def test_each_invariant_present_and_mutation_fails(self):
        for needle, rel in _invariants():
            with self.subTest(needle=needle, file=rel):
                text = (ROOT / rel).read_text(encoding="utf-8")
                self.assertIn(needle, text)
                # Mutation: strip the marker; the checker's predicate
                # (needle in text) must then fail. Removing every
                # occurrence matters for markers used more than once
                # (e.g. shlex.quote( in mermaid_graph.py).
                self.assertNotIn(needle, text.replace(needle, ""))

    def test_preflight_script_passes(self):
        proc = subprocess.run(
            [sys.executable, "scripts/check_operation_plan_preflight.py"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("RUNTIME_OPERATION_PLAN_PREFLIGHT: PASS", proc.stdout)


class OperationPlanBehaviorTests(unittest.TestCase):
    def test_exact_binding_resolves_without_authority(self):
        exact = resolve_operation_plan({
            "schema_version": "plw-operation-plan-v1",
            "capability": "candidate",
            "operation_id": "candidate.select.v1",
            "inputs": {"task": "Select isOne in src/guards.js", "root": "."},
        })
        self.assertEqual(exact["status"], "RESOLVED")
        self.assertEqual(exact["reason"], "EXACT_OPERATION_BINDING_RESOLVED")
        self.assertEqual(exact["next_gate"], "AGENT_MAY_CHOOSE_INVOCATION")
        self.assertIs(exact["authority"]["invocation_authorized"], False)
        self.assertIs(exact["executes_operation"], False)

    def test_missing_operation_id_is_ambiguous(self):
        ambiguous = resolve_operation_plan({
            "schema_version": "plw-operation-plan-v1",
            "capability": "candidate",
            "inputs": {"task": "Select isOne in src/guards.js", "root": "."},
        })
        self.assertEqual(ambiguous["status"], "AMBIGUOUS")
        self.assertEqual(ambiguous["next_gate"], "SELECT_EXACT_OPERATION_ID")
        self.assertIs(ambiguous["authority"]["invocation_authorized"], False)

    def test_unsupported_schema_rejected(self):
        rejected = resolve_operation_plan({
            "schema_version": "unsupported",
            "capability": "candidate",
            "inputs": {},
        })
        self.assertEqual(rejected["status"], "REJECTED")
        self.assertEqual(rejected["reason"], "PLAN_SCHEMA_UNSUPPORTED")
        self.assertIs(rejected["authority"]["invocation_authorized"], False)

    def test_unknown_operation_id_rejected(self):
        rejected = resolve_operation_plan({
            "schema_version": "plw-operation-plan-v1",
            "capability": "candidate",
            "operation_id": "nope.v1",
            "inputs": {"task": "Select isOne in src/guards.js", "root": "."},
        })
        self.assertEqual(rejected["status"], "REJECTED")
        self.assertEqual(
            rejected["reason"], "OPERATION_ID_NOT_FOUND_FOR_CAPABILITY"
        )
        self.assertIs(rejected["authority"]["invocation_authorized"], False)
        self.assertIs(rejected["executes_operation"], False)

    def test_missing_capability_rejected(self):
        rejected = resolve_operation_plan({
            "schema_version": "plw-operation-plan-v1",
            "inputs": {},
        })
        self.assertEqual(rejected["status"], "REJECTED")
        self.assertEqual(rejected["reason"], "CAPABILITY_REQUIRED")
        self.assertIs(rejected["authority"]["invocation_authorized"], False)


if __name__ == "__main__":
    unittest.main()
