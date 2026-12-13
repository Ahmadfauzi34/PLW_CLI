"""Full-stack validation pipeline CLI handlers (plan, evidence, coverage, request, authorization, lease, attempt, dispatch, runtime, result, proof, state)."""

import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from codebase.geometry_correspondence import GeometrySnapshotError, build_ui_reference_state
from core.cli.common import _PlwArgumentParser, _cli_error, _parse_cli_args
from core.cli.ui_cmds import (
    _apply_ui_reference_cache_mode,
    _geometric_impact_parsed,
    _geometric_impact_parser,
    _load_ui_reference_inputs,
    _resolve_geometry_query_positionals,
)
from fullstack.execution_backed_evidence import (
    ExecutionBackedEvidenceError,
    bind_execution_backed_scenario_evidence,
    load_execution_backed_scenario_evidence,
)
from fullstack.execution_backed_proof_coverage import (
    project_execution_backed_proof_obligations,
)
from fullstack.full_stack_validated_state import (
    SCHEMA_VERSION as FULL_STACK_VALIDATED_STATE_SCHEMA_VERSION,
    FullStackValidatedStateError,
    compose_full_stack_validated_state,
    load_json_artifact as load_full_stack_json_artifact,
)
from fullstack.geometric_impact import (
    GeometricImpactError,
    build_targeted_geometric_impact,
    load_geometric_impact_query,
)
from fullstack.postcondition_proof import (
    SCHEMA_VERSION as POSTCONDITION_PROOF_SCHEMA_VERSION,
    PostconditionProofError,
    assemble_postcondition_proof,
    load_postcondition_coverage,
    load_postcondition_spec,
)
from fullstack.proof_obligations import (
    EXECUTION_COVERAGE_SCHEMA_VERSION as EXECUTION_PROOF_COVERAGE_SCHEMA_VERSION,
    SCHEMA_VERSION as VALIDATION_PROOF_COVERAGE_SCHEMA_VERSION,
    ProofObligationError,
    load_proof_obligation_set,
    project_validation_proof_obligations,
)
from fullstack.runtime_geometry_capture import build_runtime_ui_reference_state
from fullstack.validation_attempt import (
    build_validation_attempt_request,
    inspect_validation_attempt,
    register_validation_attempt,
)
from fullstack.validation_authorization import (
    SCHEMA_VERSION as VALIDATION_AUTHORIZATION_BINDING_SCHEMA_VERSION,
    ValidationAuthorizationError,
    build_validation_authorization_binding,
)
from fullstack.validation_dispatch import (
    ValidationDispatchError,
    build_validation_dispatch_request_from_store,
    inspect_validation_dispatch_intent,
    prepare_validation_dispatch_intent,
)
from fullstack.validation_evidence import (
    ValidationEvidenceError,
    bind_validation_evidence,
    load_validation_evidence_bundle,
    load_validation_plan,
)
from fullstack.validation_execution import (
    SCHEMA_VERSION as VALIDATION_EXECUTION_REQUEST_SET_SCHEMA_VERSION,
    ValidationExecutionError,
    build_validation_execution_requests,
)
from fullstack.validation_lease import (
    SCHEMA_VERSION as VALIDATION_EXECUTION_LEASE_REQUEST_SCHEMA_VERSION,
    ValidationLeaseError,
    acquire_validation_execution_lease,
    build_validation_execution_lease_request,
    inspect_validation_execution_lease,
)
from fullstack.validation_result_evidence import (
    ValidationResultEvidenceError,
    accept_validation_result_evidence,
    inspect_validation_result_evidence,
    load_validation_execution_request_set,
    load_validation_result_payload,
)
from fullstack.validation_runtime import (
    claim_validation_runtime_handoff,
    inspect_validation_runtime,
    record_validation_runtime_observation,
)
from fullstack.validation_scenarios import (
    ValidationScenarioError,
    build_targeted_validation_plan,
    load_validation_scenario_catalog,
)


def _parse_validation_plan_args(args: List[str]) -> Optional[Dict[str, Any]]:
    # Track 3: shares the geometric parser (was a manual loop forwarding
    # everything but --scenario-catalog/--max-scenarios to it).
    parser = _geometric_impact_parser("plw validation-plan")
    parser.add_argument("--scenario-catalog", default=None, dest="catalog_path")
    parser.add_argument("--max-scenarios", type=int, default=8)
    opts = _parse_cli_args(parser, args)
    parsed = _geometric_impact_parsed(opts)
    parsed["catalog_path"] = opts.catalog_path
    parsed["max_scenarios"] = opts.max_scenarios
    return parsed


def cmd_validation_plan(args: List[str]) -> int:
    """Compose F124-F128 into a bounded, non-executing validation scenario plan."""
    parsed = _parse_validation_plan_args(args)
    if parsed is None:
        return 2
    resolved = _resolve_geometry_query_positionals(parsed, "validation-plan")
    if resolved is None:
        return 2
    snapshot_path, root, as_json = resolved
    if parsed["store_dir"] is not None and parsed["lease_id"] is None:
        # Track 3: semantic errors follow the --json contract.
        _cli_error("--store-dir requires --lease-id for runtime provenance binding",
                   "invalid_arguments", as_json=as_json, rc=2)
        return 2
    if not _apply_ui_reference_cache_mode(parsed["cache_mode"], as_json=as_json):
        return 2
    try:
        payload, graph, ownership = _load_ui_reference_inputs(
            snapshot_path, root, read_resources=bool(parsed["read_resources"]),
        )
        runtime_capture = None
        if parsed["lease_id"] is not None:
            runtime_ref = build_runtime_ui_reference_state(
                payload, ownership, str(parsed["lease_id"]), store_dir=parsed["store_dir"],
            )
            ui_reference = runtime_ref["ui_reference"]
            runtime_capture = runtime_ref["runtime_capture"]
        else:
            ui_reference = build_ui_reference_state(payload, ownership)
        query = load_geometric_impact_query(parsed["constraints_path"]) if parsed["constraints_path"] else None
        impact = build_targeted_geometric_impact(
            ui_reference, ownership, graph, query,
            focus_ui_ids=parsed["focus_ui_ids"],
            proximity_px=parsed["proximity_px"],
            runtime_capture=runtime_capture,
        )
        catalog = load_validation_scenario_catalog(parsed["catalog_path"]) if parsed["catalog_path"] else None
        result = build_targeted_validation_plan(
            ui_reference, impact, catalog, max_scenarios=parsed["max_scenarios"],
        )
    except (GeometrySnapshotError, GeometricImpactError, ValidationScenarioError) as exc:
        error = {
            "schema_version": "validation-scenario-plan-v1",
            "error": str(exc),
            "error_code": "invalid_validation_plan_input",
            "source_mutated": False,
            "validation_executed": False,
        }
        # Track 3: JSON errors go to stdout when --json (was: JSON to stderr).
        if as_json:
            print(json.dumps(error, indent=2, ensure_ascii=False))
        else:
            print(f"[PLW Error] {exc}", file=sys.stderr)
        return 2
    if as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        plan = result.get("planning", {})
        targets = result.get("targets", {})
        print("# [PLW Targeted Validation Scenario Plan]")
        print(f"# Current scenario: {result.get('scenario_id')}")
        print(f"# Selected scenarios: {plan.get('selected_count', 0)} / eligible {plan.get('eligible_count', 0)} | omitted: {plan.get('omitted_count', 0)}")
        print(f"# Targets: ui={len(targets.get('ui_ids', []))} components={len(targets.get('component_files', []))}")
        print(f"# Uncovered variation axes: {', '.join(plan.get('uncovered_variation_axes', [])) or 'none'}")
        print("# Boundary: this is a recoverable validation plan only; no render/test execution, mutation authority, postcondition proof, or truth commit.")
    return 0


def _parse_validation_evidence_args(args: List[str]) -> Optional[Dict[str, Any]]:
    # Track 3: argparse via the shared wrapper (was a manual loop).
    parser = _PlwArgumentParser(prog="plw validation-evidence")
    parser.add_argument("positional", nargs="*")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--store-dir", default=None)
    opts = _parse_cli_args(parser, args)
    if len(opts.positional) != 2:
        _cli_error("validation-evidence requires <plan.json> <evidence.json>",
                   "invalid_arguments", as_json=opts.as_json, rc=2)
        return None
    return {
        "plan_path": opts.positional[0],
        "evidence_path": opts.positional[1],
        "store_dir": opts.store_dir,
        "as_json": opts.as_json,
    }


def cmd_validation_evidence(args: List[str]) -> int:
    """Bind bounded external validator evidence to exact F128 scenario identities."""
    parsed = _parse_validation_evidence_args(args)
    if parsed is None:
        return 2
    try:
        plan = load_validation_plan(parsed["plan_path"])
        evidence = load_validation_evidence_bundle(parsed["evidence_path"])
        result = bind_validation_evidence(plan, evidence, store_dir=parsed["store_dir"])
    except ValidationEvidenceError as exc:
        error = {
            "schema_version": "scenario-validation-evidence-binding-v1",
            "error": str(exc),
            "error_code": "invalid_validation_evidence_input",
            "validator_executed_by_binder": False,
            "source_mutated": False,
        }
        # Track 3: JSON errors go to stdout when --json (was: JSON to stderr).
        if parsed["as_json"]:
            print(json.dumps(error, indent=2, ensure_ascii=False))
        else:
            print(f"[PLW Error] {exc}", file=sys.stderr)
        return 2
    if parsed["as_json"]:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        summary = result.get("summary", {})
        print("# [PLW Scenario-Bound Validation Evidence]")
        print(f"# Plan: {result.get('validation_plan_digest')}")
        print(
            "# Scenarios: "
            f"observed={summary.get('observed_scenario_count', 0)} "
            f"missing={summary.get('missing_scenario_count', 0)} "
            f"conflicting={summary.get('conflicting_scenario_count', 0)}"
        )
        print(f"# Unplanned observations: {summary.get('unplanned_observation_count', 0)}")
        print(f"# F123 verified receipts: {summary.get('verified_F123_receipt_count', 0)}")
        print(f"# F123 content-bound provenance: {summary.get('verified_F123_provenance_count', 0)}")
        print("# Boundary: validator outcomes are scenario-bound evidence only; missing evidence is not failure and no postcondition/truth is committed.")
    return 0


def _parse_validation_coverage_args(args: List[str]) -> Optional[Dict[str, Any]]:
    # Track 3: argparse via the shared wrapper (was a manual loop).
    parser = _PlwArgumentParser(prog="plw validation-coverage")
    parser.add_argument("positional", nargs="*")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--store-dir", default=None)
    opts = _parse_cli_args(parser, args)
    positionals = opts.positional
    as_json = opts.as_json
    store_dir = opts.store_dir
    if positionals and positionals[0] in {"execution-backed", "execution_backed"}:
        if len(positionals) != 3:
            _cli_error("validation-coverage execution-backed requires <f139-binding.json> <obligations.json>",
                       "invalid_arguments", as_json=as_json, rc=2)
            return None
        if store_dir is not None:
            _cli_error("--store-dir is not used for execution-backed coverage; F139 binding is already self-contained",
                       "invalid_arguments", as_json=as_json, rc=2)
            return None
        return {
            "mode": "execution-backed",
            "binding_path": positionals[1],
            "obligations_path": positionals[2],
            "store_dir": None,
            "as_json": as_json,
        }
    if len(positionals) != 3:
        _cli_error("validation-coverage requires <plan.json> <evidence.json> <obligations.json>",
                   "invalid_arguments", as_json=as_json, rc=2)
        return None
    return {
        "mode": "legacy-f129",
        "plan_path": positionals[0],
        "evidence_path": positionals[1],
        "obligations_path": positionals[2],
        "store_dir": store_dir,
        "as_json": as_json,
    }


def cmd_validation_coverage(args: List[str]) -> int:
    """Re-derive proof-obligation coverage from F129 or F139 evidence."""
    parsed = _parse_validation_coverage_args(args)
    if parsed is None:
        return 2
    try:
        obligations = load_proof_obligation_set(parsed["obligations_path"])
        if parsed["mode"] == "execution-backed":
            binding = load_execution_backed_scenario_evidence(parsed["binding_path"])
            result = project_execution_backed_proof_obligations(binding, obligations)
        else:
            plan = load_validation_plan(parsed["plan_path"])
            evidence = load_validation_evidence_bundle(parsed["evidence_path"])
            binding = bind_validation_evidence(plan, evidence, store_dir=parsed["store_dir"])
            result = project_validation_proof_obligations(binding, obligations)
    except (ValidationEvidenceError, ExecutionBackedEvidenceError, ProofObligationError) as exc:
        error = {
            "schema_version": (
                EXECUTION_PROOF_COVERAGE_SCHEMA_VERSION
                if parsed.get("mode") == "execution-backed"
                else VALIDATION_PROOF_COVERAGE_SCHEMA_VERSION
            ),
            "error": str(exc),
            "error_code": "invalid_validation_coverage_input",
            "validator_executed_by_projector": False,
            "runtime_dispatched_by_projector": False,
            "source_mutated": False,
            "postcondition_proven": False,
            "truth_committed": False,
        }
        # Track 3: JSON errors go to stdout when --json (was: JSON to stderr).
        if parsed["as_json"]:
            print(json.dumps(error, indent=2, ensure_ascii=False))
        else:
            print(f"[PLW Error] {exc}", file=sys.stderr)
        return 2
    if parsed["as_json"]:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        summary = result.get("summary", {})
        label = "Execution-Backed Proof Coverage" if parsed["mode"] == "execution-backed" else "Validation Evidence Coverage"
        print(f"# [PLW {label}]")
        print(f"# Plan: {result.get('validation_plan_digest')}")
        print(
            "# Obligations: "
            f"covered={summary.get('covered_count', 0)} "
            f"partial={summary.get('partial_count', 0)} "
            f"missing={summary.get('missing_count', 0)} "
            f"conflicting={summary.get('conflicting_count', 0)}"
        )
        print(f"# Next evidence requests: {len(result.get('next_evidence_requests', []))}")
        if parsed["mode"] == "execution-backed":
            print("# Boundary: F139 execution-backed evidence has been freshly re-derived over obligations; even complete coverage is not postcondition proof or truth.")
        else:
            print("# Boundary: evidence coverage is not postcondition proof or truth; conflicts are preserved and missing coverage is not validator failure.")
    return 0


def _parse_validation_request_args(args: List[str]) -> Optional[Dict[str, Any]]:
    # Track 3: argparse via the shared wrapper (was a manual loop).
    parser = _PlwArgumentParser(prog="plw validation-request")
    parser.add_argument("positional", nargs="*")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--store-dir", default=None)
    parser.add_argument("--validator-id", default=None)
    parser.add_argument("--executor-id", default=None)
    opts = _parse_cli_args(parser, args)
    positionals = opts.positional
    if len(positionals) != 3:
        _cli_error("validation-request requires <plan.json> <evidence.json> <obligations.json>",
                   "invalid_arguments", as_json=opts.as_json, rc=2)
        return None
    if not opts.validator_id or not opts.executor_id:
        _cli_error("validation-request requires --validator-id ID and --executor-id ID",
                   "invalid_arguments", as_json=opts.as_json, rc=2)
        return None
    return {
        "plan_path": positionals[0],
        "evidence_path": positionals[1],
        "obligations_path": positionals[2],
        "validator_id": opts.validator_id,
        "executor_id": opts.executor_id,
        "store_dir": opts.store_dir,
        "as_json": opts.as_json,
    }


def cmd_validation_request(args: List[str]) -> int:
    """Build F132 validation execution requests without authorization or dispatch."""
    parsed = _parse_validation_request_args(args)
    if parsed is None:
        return 2
    try:
        plan = load_validation_plan(parsed["plan_path"])
        evidence = load_validation_evidence_bundle(parsed["evidence_path"])
        binding = bind_validation_evidence(plan, evidence, store_dir=parsed["store_dir"])
        obligations = load_proof_obligation_set(parsed["obligations_path"])
        result = build_validation_execution_requests(
            plan,
            binding,
            obligations,
            validator_id=parsed["validator_id"],
            executor_id=parsed["executor_id"],
        )
    except (ValidationEvidenceError, ProofObligationError, ValidationExecutionError) as exc:
        error = {
            "schema_version": VALIDATION_EXECUTION_REQUEST_SET_SCHEMA_VERSION,
            "error": str(exc),
            "error_code": "invalid_validation_request_input",
            "authorization_granted": False,
            "runtime_dispatched": False,
            "validator_executed": False,
            "source_mutated": False,
        }
        # Track 3: JSON errors go to stdout when --json (was: JSON to stderr).
        if parsed["as_json"]:
            print(json.dumps(error, indent=2, ensure_ascii=False))
        else:
            print(f"[PLW Error] {exc}", file=sys.stderr)
        return 2
    if parsed["as_json"]:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        summary = result.get("summary", {})
        print("# [PLW Validation Execution Requests]")
        print(f"# Plan: {result.get('validation_plan_digest')}")
        print(f"# Validator: {result.get('validator_id')} | executor: {result.get('executor_id')}")
        print(
            "# Obligations: "
            f"covered={summary.get('covered_obligation_count', 0)} "
            f"unresolved={summary.get('unresolved_obligation_count', 0)} "
            f"requests={summary.get('execution_request_count', 0)}"
        )
        for row in result.get("execution_requests", []):
            print(
                f"{row.get('request_id')} {row.get('action_class')} "
                f"scenario={row.get('scenario_id')} obligations={len(row.get('obligations', []))}"
            )
        print("# Boundary: REQUESTED != AUTHORIZED != LEASED != DISPATCHED != EXECUTED != EVIDENCE-RETURNED != PROVEN.")
    return 0


def _parse_validation_authorization_args(args: List[str]) -> Optional[Dict[str, Any]]:
    # Track 3: argparse via the shared wrapper (was a manual loop).
    parser = _PlwArgumentParser(prog="plw validation-authorization")
    parser.add_argument("positional", nargs="*")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--store-dir", default=None)
    parser.add_argument("--request-id", default=None)
    parser.add_argument("--validator-id", default=None)
    parser.add_argument("--executor-id", default=None)
    opts = _parse_cli_args(parser, args)
    positionals = opts.positional
    if len(positionals) != 4:
        _cli_error("validation-authorization requires <plan.json> <evidence.json> <obligations.json> <assertion.json>",
                   "invalid_arguments", as_json=opts.as_json, rc=2)
        return None
    if not opts.request_id or not opts.validator_id or not opts.executor_id:
        _cli_error("validation-authorization requires --request-id, --validator-id, and --executor-id",
                   "invalid_arguments", as_json=opts.as_json, rc=2)
        return None
    return {
        "plan_path": positionals[0], "evidence_path": positionals[1],
        "obligations_path": positionals[2], "assertion_path": positionals[3],
        "request_id": opts.request_id, "validator_id": opts.validator_id,
        "executor_id": opts.executor_id,
        "store_dir": opts.store_dir, "as_json": opts.as_json,
    }


def cmd_validation_authorization(args: List[str]) -> int:
    """Verify a host-issued F133 assertion and bind it to one exact F132 request."""
    parsed = _parse_validation_authorization_args(args)
    if parsed is None:
        return 2
    try:
        plan = load_validation_plan(parsed["plan_path"])
        evidence = load_validation_evidence_bundle(parsed["evidence_path"])
        evidence_binding = bind_validation_evidence(plan, evidence, store_dir=parsed["store_dir"])
        obligations = load_proof_obligation_set(parsed["obligations_path"])
        request_set = build_validation_execution_requests(
            plan, evidence_binding, obligations,
            validator_id=parsed["validator_id"], executor_id=parsed["executor_id"],
        )
        raw_assertion = json.loads(Path(parsed["assertion_path"]).read_text(encoding="utf-8"))
        if not isinstance(raw_assertion, dict):
            raise ValidationAuthorizationError("authorization assertion must be a JSON object")
        result = build_validation_authorization_binding(
            request_set, parsed["request_id"], raw_assertion,
            plan=plan, binding=evidence_binding, obligation_set=obligations,
            validator_id=parsed["validator_id"], executor_id=parsed["executor_id"],
            store_dir=parsed["store_dir"],
        )
    except (OSError, json.JSONDecodeError, ValidationEvidenceError, ProofObligationError, ValidationExecutionError, ValidationAuthorizationError) as exc:
        error = {
            "schema_version": VALIDATION_AUTHORIZATION_BINDING_SCHEMA_VERSION,
            "error": str(exc), "error_code": "invalid_validation_authorization_input",
            "authorization_bound": False, "execution_lease_acquired": False,
            "runtime_dispatched": False, "validator_executed": False,
        }
        # Track 3: JSON errors go to stdout when --json (was: JSON to stderr).
        if parsed["as_json"]:
            print(json.dumps(error, indent=2, ensure_ascii=False))
        else:
            print(f"[PLW Error] {exc}", file=sys.stderr)
        return 2
    if parsed["as_json"]:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print("# [PLW Validation Authorization Binding]")
        print(f"# Request: {result.get('request_id')}")
        print(f"# Principal: {result.get('authorization_principal')}")
        print(f"# State: {result.get('authorization_state')}")
        print("# Boundary: authorization is bound, but no lease/attempt/dispatch/runtime authority is granted.")
    return 0


def cmd_validation_lease(args: List[str]) -> int:
    """Acquire or inspect one F134 single-use validation execution lease."""
    usage = (
        "Usage:\n"
        "  plw validation-lease acquire <plan.json> <evidence.json> <obligations.json> <assertion.json> "
        "--request-id ID --validator-id ID --executor-id ID --idempotency-key KEY "
        "[--lease-ttl-seconds N] [--store-dir DIR] --allow-state-change [--json]\n"
        "  plw validation-lease status <sha256:lease-id> [--request-id ID] [--executor-id ID] "
        "[--store-dir DIR] [--json]"
    )
    if not args or args[0] in ("-h", "--help", "help"):
        print(usage)
        return 0 if args else 2
    operation = args[0].lower()
    if operation not in {"acquire", "status"}:
        # Track 3: dispatch errors follow the --json contract (usage only in human mode).
        _cli_error(f"Unknown validation-lease operation: {operation}", "invalid_arguments", as_json="--json" in args, rc=2)
        if "--json" not in args:
            print(usage, file=sys.stderr)
        return 2

    # Track 3: argparse via the shared wrapper (was a manual index loop).
    # operation is validated above (argparse choices would print the
    # usage without the two-form usage text this command documents).
    parser = _PlwArgumentParser(prog="plw validation-lease")
    parser.add_argument("positional", nargs="*")
    parser.add_argument("--store-dir", default=None)
    parser.add_argument("--request-id", default=None)
    parser.add_argument("--validator-id", default=None)
    parser.add_argument("--executor-id", default=None)
    parser.add_argument("--idempotency-key", default=None)
    parser.add_argument("--lease-ttl-seconds", type=int, default=15)
    parser.add_argument("--allow-state-change", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args[1:])
    positionals = opts.positional
    store_dir = opts.store_dir
    request_id = opts.request_id
    validator_id = opts.validator_id
    executor_id = opts.executor_id
    idempotency_key = opts.idempotency_key
    lease_ttl_seconds = opts.lease_ttl_seconds
    allow_state_change = opts.allow_state_change
    as_json = opts.as_json

    if operation == "status":
        if len(positionals) != 1:
            _cli_error("validation-lease status requires exactly one lease id",
                       "invalid_arguments", as_json=as_json, rc=2)
            return 2
        if allow_state_change or validator_id is not None or idempotency_key is not None or lease_ttl_seconds != 15:
            _cli_error("validation-lease status is read-only; remove acquire-only options",
                       "invalid_arguments", as_json=as_json, rc=2)
            return 2
        result = inspect_validation_execution_lease(
            positionals[0], request_id=request_id, executor_id=executor_id, store_dir=store_dir,
        )
        if as_json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            print("# [PLW Validation Execution Lease Status]")
            print(f"# Lease: {result.get('lease_id', positionals[0])}")
            print(f"# Decision: {result.get('decision', result.get('error'))}")
            print("# Authority: inspection only; it cannot regrant attempt registration or dispatch.")
        return 0 if result.get("lease_found") else 3

    if len(positionals) != 4:
        _cli_error("validation-lease acquire requires <plan.json> <evidence.json> <obligations.json> <assertion.json>",
                   "invalid_arguments", as_json=as_json, rc=2)
        return 2
    if not request_id or not validator_id or not executor_id or not idempotency_key:
        _cli_error("validation-lease acquire requires --request-id, --validator-id, --executor-id, and --idempotency-key",
                   "invalid_arguments", as_json=as_json, rc=2)
        return 2
    if not allow_state_change:
        result = {
            "schema_version": VALIDATION_EXECUTION_LEASE_REQUEST_SCHEMA_VERSION,
            "error": "explicit_state_change_acknowledgement_required",
            "message": "validation-lease acquire requires literal --allow-state-change",
            "lease_acquired": False,
            "runtime_execution_authorized": False,
        }
        # Track 3: JSON errors go to stdout when --json, text to stderr when human.
        if as_json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            print(f"[PLW Error] {result['message']}", file=sys.stderr)
        return 3

    try:
        plan = load_validation_plan(positionals[0])
        evidence = load_validation_evidence_bundle(positionals[1])
        evidence_binding = bind_validation_evidence(plan, evidence, store_dir=store_dir)
        obligations = load_proof_obligation_set(positionals[2])
        request_set = build_validation_execution_requests(
            plan, evidence_binding, obligations,
            validator_id=validator_id, executor_id=executor_id,
        )
        assertion = json.loads(Path(positionals[3]).read_text(encoding="utf-8"))
        if not isinstance(assertion, dict):
            raise ValidationAuthorizationError("authorization assertion must be a JSON object")
        authorization_binding = build_validation_authorization_binding(
            request_set, request_id, assertion,
            plan=plan, binding=evidence_binding, obligation_set=obligations,
            validator_id=validator_id, executor_id=executor_id, store_dir=store_dir,
        )
        lease_request = build_validation_execution_lease_request(
            authorization_binding, idempotency_key, lease_ttl_seconds=lease_ttl_seconds,
        )
        result = acquire_validation_execution_lease(
            lease_request, authorization_binding, request_set, request_id, assertion,
            plan=plan, binding=evidence_binding, obligation_set=obligations,
            validator_id=validator_id, executor_id=executor_id, store_dir=store_dir,
        )
    except (OSError, json.JSONDecodeError, ValidationEvidenceError, ProofObligationError,
            ValidationExecutionError, ValidationAuthorizationError, ValidationLeaseError) as exc:
        error = {
            "schema_version": VALIDATION_EXECUTION_LEASE_REQUEST_SCHEMA_VERSION,
            "error": str(exc), "error_code": "invalid_validation_lease_input",
            "lease_acquired": False, "attempt_registered": False,
            "runtime_dispatched": False, "validator_executed": False,
        }
        # Track 3: JSON errors go to stdout when --json (was: JSON to stderr).
        if as_json:
            print(json.dumps(error, indent=2, ensure_ascii=False))
        else:
            print(f"[PLW Error] {exc}", file=sys.stderr)
        return 2
    if as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print("# [PLW Validation Execution Lease]")
        print(f"# Decision: {result.get('decision')}")
        print(f"# Lease: {result.get('lease_id') or '-'}")
        print(f"# Attempt registration authorized by this call: {result.get('attempt_registration_authorized')}")
        print("# Boundary: no attempt, dispatch, runtime, validator result, postcondition, or truth has occurred.")
    return 0 if result.get("lease_acquired") is True or result.get("idempotent_recovery") is True else 3


def _validation_boundary_parser(prog: str, operations: tuple[str, ...], identity_name: str):
    parser = _PlwArgumentParser(prog=prog)
    parser.add_argument("operation", choices=operations)
    parser.add_argument(identity_name)
    return parser


def _add_validation_binding_options(parser) -> None:
    parser.add_argument("--validator-id")
    parser.add_argument("--executor-id")
    parser.add_argument("--request-id")


def _parse_validation_state_args(parser, args: List[str]):
    parser.add_argument("--store-dir")
    parser.add_argument("--allow-state-change", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    return _parse_cli_args(parser, args)


def cmd_validation_attempt(args: List[str]) -> int:
    """Register or inspect the sole F135 attempt for an exact F134 lease."""
    parser = _validation_boundary_parser("plw validation-attempt", ("register", "status"), "lease_id")
    parser.add_argument("--attempt-key")
    _add_validation_binding_options(parser)
    opts = _parse_validation_state_args(parser, args)
    if opts.operation == "status":
        if opts.attempt_key or opts.validator_id or opts.allow_state_change:
            parser.error("status is read-only; remove registration-only options")
        result = inspect_validation_attempt(
            opts.lease_id, request_id=opts.request_id, executor_id=opts.executor_id,
            store_dir=opts.store_dir,
        )
        code = 0 if result.get("attempt_found") else 3
    else:
        if not opts.attempt_key or not opts.validator_id or not opts.executor_id:
            parser.error("register requires --attempt-key, --validator-id and --executor-id")
        if not opts.allow_state_change:
            result = {"error": "explicit_state_change_acknowledgement_required",
                      "attempt_registered": False, "dispatch_authorized": False}
            code = 3
        else:
            parent = inspect_validation_execution_lease(opts.lease_id, store_dir=opts.store_dir)
            if not parent.get("lease_found"):
                result = {"error": parent.get("error"), "attempt_registered": False,
                          "dispatch_authorized": False}
                code = 3
            else:
                request = build_validation_attempt_request(parent["lease_receipt"], opts.attempt_key)
                request["executor_id"] = opts.executor_id
                request["validator_id"] = opts.validator_id
                if opts.request_id is not None:
                    request["request_id"] = opts.request_id
                result = register_validation_attempt(request, store_dir=opts.store_dir)
                code = 0 if result.get("attempt_registered") or result.get("idempotent_recovery") else 3
    if opts.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print("# [PLW Validation Attempt]")
        print("# Decision: " + str(result.get("decision", result.get("error", "REJECTED"))))
        print("# Attempt: " + str(result.get("attempt_id") or "-"))
        print("# Boundary: durable registration only; dispatch requires a separate contract.")
    return code


def cmd_validation_dispatch(args: List[str]) -> int:
    parser = _validation_boundary_parser("plw validation-dispatch", ("prepare", "status"), "attempt_id")
    parser.add_argument("--dispatch-key")
    _add_validation_binding_options(parser)
    opts = _parse_validation_state_args(parser, args)
    if opts.operation == "status":
        if opts.dispatch_key or opts.validator_id or opts.allow_state_change:
            parser.error("status is read-only; remove preparation-only options")
        result = inspect_validation_dispatch_intent(opts.attempt_id, request_id=opts.request_id,
                                                    executor_id=opts.executor_id, store_dir=opts.store_dir)
        code = 0 if result.get("dispatch_intent_found") else 3
    else:
        if not opts.dispatch_key or not opts.validator_id or not opts.executor_id:
            parser.error("prepare requires --dispatch-key, --validator-id and --executor-id")
        if not opts.allow_state_change:
            result = {"error":"explicit_state_change_acknowledgement_required","dispatch_intent_prepared":False}
            code = 3
        else:
            try:
                req = build_validation_dispatch_request_from_store(opts.attempt_id, opts.dispatch_key, store_dir=opts.store_dir)
                req["validator_id"] = opts.validator_id
                req["executor_id"] = opts.executor_id
                if opts.request_id is not None:
                    req["request_id"] = opts.request_id
                result = prepare_validation_dispatch_intent(req, store_dir=opts.store_dir)
                code = 0 if result.get("dispatch_intent_prepared") or result.get("idempotent_recovery") else 3
            except (ValidationDispatchError, OSError, ValueError) as exc:
                result = {"error":str(exc),"dispatch_intent_prepared":False,"runtime_dispatch_authorized":False}
                code = 3
    print(json.dumps(result, indent=2, ensure_ascii=False) if opts.as_json else str(result.get("decision", result.get("error"))))
    return code


def cmd_validation_runtime(args: List[str]) -> int:
    parser = _validation_boundary_parser("plw validation-runtime", ("claim", "observe", "status"), "dispatch_intent_id")
    parser.add_argument("--runtime-key")
    parser.add_argument("--dispatch-state")
    parser.add_argument("--reconciliation-state")
    parser.add_argument("--terminal-status", default="")
    parser.add_argument("--observation-kind", default="runtime_status")
    parser.add_argument("--observation-json")
    parser.add_argument("--evidence-id", action="append", default=[], dest="evidence_ids")
    opts = _parse_validation_state_args(parser, args)
    if opts.operation == "status":
        if opts.allow_state_change or opts.runtime_key or opts.observation_json:
            parser.error("status is read-only")
        result = inspect_validation_runtime(opts.dispatch_intent_id, store_dir=opts.store_dir)
        code = 0 if result.get("runtime_state_found") else 3
    elif opts.operation == "claim":
        if not opts.runtime_key:
            parser.error("claim requires --runtime-key")
        if not opts.allow_state_change:
            result={"error":"explicit_state_change_acknowledgement_required","handoff_claimed":False}
            code=3
        else:
            result=claim_validation_runtime_handoff(opts.dispatch_intent_id, opts.runtime_key, store_dir=opts.store_dir)
            code=0 if result.get("handoff_claimed") or result.get("idempotent_recovery") else 3
    else:
        if not opts.allow_state_change:
            result={"error":"explicit_state_change_acknowledgement_required","observation_recorded":False}
            code=3
        elif not opts.dispatch_state or not opts.reconciliation_state or opts.observation_json is None:
            parser.error("observe requires --dispatch-state, --reconciliation-state and --observation-json")
        else:
            try:
                payload=json.loads(opts.observation_json)
            except json.JSONDecodeError as exc:
                parser.error(f"invalid --observation-json: {exc}")
            result=record_validation_runtime_observation(opts.dispatch_intent_id, {
                "dispatch_state":opts.dispatch_state,
                "reconciliation_state":opts.reconciliation_state,
                "terminal_status":opts.terminal_status,
                "observation_kind":opts.observation_kind,
                "observation":payload,
                "evidence_ids":list(opts.evidence_ids),
            }, store_dir=opts.store_dir)
            code=0 if result.get("observation_recorded") or result.get("idempotent_recovery") else 3
    print(json.dumps(result, indent=2, ensure_ascii=False) if opts.as_json else str(result.get("decision", result.get("error"))))
    return code


def cmd_validation_result(args: List[str]) -> int:
    parser = _validation_boundary_parser(
        "plw validation-result", ("accept", "status"), "runtime_observation_id"
    )
    parser.add_argument("result_json", nargs="?")
    parser.add_argument("request_set_json", nargs="?")
    opts = _parse_validation_state_args(parser, args)
    if opts.operation == "status":
        if opts.allow_state_change or opts.result_json or opts.request_set_json:
            parser.error("status is read-only")
        result = inspect_validation_result_evidence(
            opts.runtime_observation_id, store_dir=opts.store_dir
        )
        code = 0 if result.get("acceptance_found") else 3
    else:
        if not opts.result_json or not opts.request_set_json:
            parser.error("accept requires result.json and request-set.json")
        if not opts.allow_state_change:
            result = {
                "error": "explicit_state_change_acknowledgement_required",
                "evidence_accepted": False,
                "postcondition_proven": False,
                "truth_committed": False,
            }
            code = 3
        else:
            try:
                payload = load_validation_result_payload(opts.result_json)
                request_set = load_validation_execution_request_set(opts.request_set_json)
                result = accept_validation_result_evidence(
                    opts.runtime_observation_id, payload, request_set, store_dir=opts.store_dir
                )
                code = 0 if result.get("evidence_accepted") else 3
            except (ValidationResultEvidenceError, OSError, ValueError) as exc:
                result = {
                    "error": str(exc),
                    "evidence_accepted": False,
                    "postcondition_proven": False,
                    "truth_committed": False,
                }
                code = 3
    print(json.dumps(result, indent=2, ensure_ascii=False) if opts.as_json else str(result.get("decision", result.get("error"))))
    return code


def cmd_validation_scenario_bind(args: List[str]) -> int:
    parser = _PlwArgumentParser(prog="plw validation-scenario-bind")
    parser.add_argument("acceptance_id")
    parser.add_argument("plan_json")
    parser.add_argument("result_json")
    parser.add_argument("--store-dir")
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    try:
        plan = load_validation_plan(opts.plan_json)
        payload = load_validation_result_payload(opts.result_json)
        result = bind_execution_backed_scenario_evidence(
            plan, payload, opts.acceptance_id, store_dir=opts.store_dir
        )
        code = 0
    except (ExecutionBackedEvidenceError, ValidationEvidenceError, ValidationResultEvidenceError, OSError, ValueError) as exc:
        result = {
            "error": str(exc),
            "execution_backed_evidence_bound": False,
            "proof_obligation_coverage": False,
            "postcondition_proven": False,
            "truth_committed": False,
        }
        code = 3
    print(json.dumps(result, indent=2, ensure_ascii=False) if opts.as_json else str(result.get("execution_backed_evidence_binding_digest", result.get("error"))))
    return code


def cmd_postcondition_proof(args: List[str]) -> int:
    parser = _PlwArgumentParser(prog="plw postcondition-proof")
    parser.add_argument("binding_json")
    parser.add_argument("coverage_json")
    parser.add_argument("obligations_json")
    parser.add_argument("spec_json")
    parser.add_argument("--current-revision", required=True)
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    try:
        binding = load_execution_backed_scenario_evidence(opts.binding_json)
        coverage = load_postcondition_coverage(opts.coverage_json)
        obligations = load_proof_obligation_set(opts.obligations_json)
        spec = load_postcondition_spec(opts.spec_json)
        result = assemble_postcondition_proof(
            binding, coverage, obligations, spec, current_revision=opts.current_revision,
        )
        code = 0
    except (ExecutionBackedEvidenceError, ProofObligationError, PostconditionProofError, OSError, ValueError) as exc:
        result = {
            "schema_version": POSTCONDITION_PROOF_SCHEMA_VERSION,
            "error": str(exc),
            "proof_state": "UNRESOLVED",
            "postcondition_proven": False,
            "truth_committed": False,
        }
        code = 3
    if opts.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(f"# [PLW Postcondition Proof] {result.get('proof_state', 'UNRESOLVED')}")
        print(f"# Postcondition proven: {result.get('authority', {}).get('postcondition_proven', False)}")
        print("# Boundary: proof is scoped to declared change/revision/scenarios/checks/obligations; no source mutation attestation, stable promotion, or truth commit.")
    return code


def cmd_fullstack_state(args: List[str]) -> int:
    parser = _PlwArgumentParser(prog="plw fullstack-state")
    parser.add_argument("root")
    parser.add_argument("--root", default=None, dest="root_flag")
    parser.add_argument("behavior_json")
    parser.add_argument("postcondition_json")
    parser.add_argument("spec_json")
    parser.add_argument("--geometry-impact", action="append", default=[])
    parser.add_argument("--ui-reference", action="append", default=[])
    parser.add_argument("--current-revision", required=True)
    parser.add_argument("--json", action="store_true", dest="as_json")
    # argparse cannot mix a nargs="?" leading positional with required
    # positionals after it when an optional sits between them, so root stays
    # required and a missing leading root is supplied here: --root alone
    # (or any flag-first call) still works, and no-args still errors.
    argv = list(args)
    if argv and argv[0].startswith("-"):
        argv.insert(0, ".")
    opts = _parse_cli_args(parser, argv)
    opts.root = opts.root_flag if opts.root_flag is not None else opts.root
    try:
        behavior = load_execution_backed_scenario_evidence(opts.behavior_json)
        postcondition = load_full_stack_json_artifact(opts.postcondition_json)
        spec = load_full_stack_json_artifact(opts.spec_json)
        impacts = [load_full_stack_json_artifact(path) for path in opts.geometry_impact]
        refs = [load_full_stack_json_artifact(path) for path in opts.ui_reference]
        result = compose_full_stack_validated_state(
            opts.root, behavior, postcondition, spec, current_revision=opts.current_revision,
            geometric_impacts=impacts, ui_references=refs,
        )
        code = 0
    except (ExecutionBackedEvidenceError, FullStackValidatedStateError, OSError, ValueError) as exc:
        result = {
            "schema_version": FULL_STACK_VALIDATED_STATE_SCHEMA_VERSION,
            "error": str(exc), "composition_state": "UNRESOLVED",
            "truth_committed": False, "stable_promoted": False,
        }
        code = 3
    if opts.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(f"# [PLW Full-Stack State] {result.get('composition_state', 'UNRESOLVED')}")
        print("# Boundary: authority composition only; no graph merge, evidence voting, source mutation attestation, stable promotion, or truth commit.")
    return code
