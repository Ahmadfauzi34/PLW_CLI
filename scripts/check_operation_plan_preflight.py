#!/usr/bin/env python3
"""Operation-plan preflight + runtime invariant checks.

Until capsule refactor stage 2 this ran as the tail of
scripts/apply_runtime_overlays.sh after every unpack. The runtime
source is tracked now, so the same checks run directly against it
in CI before the binary build. The invariant strings are contract
markers other surfaces key on; losing one silently is a break.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

INVARIANTS = [
    ("plw-portable-agent-v1", "core/portable_agent.py"),
    ("candidate-selection-provenance-v1", "core/candidate_provenance.py"),
    ("def _non_cyclic_rust_mod_edges(", "codebase/cycle_break.py"),
    ('"optional_type_only_cuts"', "codebase/cycle_break.py"),
    ('"type_only_cyclic_sccs"', "core/target_topology.py"),
    ("shlex.quote(", "codebase/mermaid_graph.py"),
    ('KNOWN_SCHEMA = "go16"', "core/codesearch_engine.py"),
    ('"go16": "plw-codesearch-engine-v1"', "core/codesearch_engine.py"),
    (
        "4ace319063b87e3c120ad5d971ea2aa12e0a3c94f009550ca48193982bdb78b3",
        "core/codesearch_engine.py",
    ),
    ("plw-project-calibration-v1", "core/project_calibration.py"),
    ('"calibrate"', "plw_cli.py"),
]

for needle, rel in INVARIANTS:
    text = (ROOT / rel).read_text(encoding="utf-8")
    if needle not in text:
        raise SystemExit(f"invariant missing: {needle!r} not in {rel}")

from core.operation_plan import resolve_operation_plan

exact = resolve_operation_plan({
    "schema_version": "plw-operation-plan-v1",
    "capability": "candidate",
    "operation_id": "candidate.select.v1",
    "inputs": {"task": "Select isOne in src/guards.js", "root": "."},
})
assert exact["status"] == "RESOLVED", exact
assert exact["reason"] == "EXACT_OPERATION_BINDING_RESOLVED", exact
assert exact["next_gate"] == "AGENT_MAY_CHOOSE_INVOCATION", exact
assert exact["authority"]["invocation_authorized"] is False, exact
assert exact["executes_operation"] is False, exact

ambiguous = resolve_operation_plan({
    "schema_version": "plw-operation-plan-v1",
    "capability": "candidate",
    "inputs": {"task": "Select isOne in src/guards.js", "root": "."},
})
assert ambiguous["status"] == "AMBIGUOUS", ambiguous
assert ambiguous["next_gate"] == "SELECT_EXACT_OPERATION_ID", ambiguous
assert ambiguous["authority"]["invocation_authorized"] is False, ambiguous

rejected = resolve_operation_plan({
    "schema_version": "unsupported",
    "capability": "candidate",
    "inputs": {},
})
assert rejected["status"] == "REJECTED", rejected
assert rejected["reason"] == "PLAN_SCHEMA_UNSUPPORTED", rejected
assert rejected["authority"]["invocation_authorized"] is False, rejected

print("RUNTIME_OPERATION_PLAN_PREFLIGHT: PASS")
