"""Action execution lease, executor outcome, and executor adapter CLI handlers."""

import json
import sys
from typing import Any, Dict, List, Optional

from core.capability_action_lease import (
    acquire_action_lease,
    build_action_lease_request,
    inspect_action_lease,
)
from core.capability_executor_adapter import (
    build_adapter_dispatch_request,
    build_adapter_observation,
    inspect_adapter_dispatch,
    prepare_adapter_dispatch,
    record_adapter_observation,
)
from core.capability_executor_outcome import (
    build_executor_attempt_request,
    build_executor_outcome_request,
    inspect_executor_outcome,
    record_executor_outcome,
    register_executor_attempt,
)
from core.cli.common import _PlwArgumentParser, _cli_error, _parse_cli_args


def _bundle_schema_diff(
    bundle: Dict[str, Any], required: set[str], optional: set[str] | None = None,
) -> tuple[List[str], List[str]]:
    """Return missing/unknown keys for one exact CLI JSON bundle."""
    allowed = required | (optional or set())
    return sorted(required - set(bundle)), sorted(set(bundle) - allowed)


def cmd_action_lease(args: List[str]) -> int:
    """Acquire or inspect the F121 atomic nonce-pair execution lease."""
    usage = (
        "Usage:\n"
        "  plw action-lease acquire [--store-dir DIR] "
        "--allow-state-change [--json] < bundle.json\n"
        "  plw action-lease status <sha256:lease-id> [--executor-id ID] "
        "[--store-dir DIR] [--json]"
    )
    if not args or args[0] in ("-h", "--help", "help"):
        print(usage)
        return 0 if args else 2

    operation = args[0].lower()
    if operation not in {"acquire", "status"}:
        # Track 3: dispatch errors follow the --json contract (usage only in human mode).
        _cli_error(f"Unknown action-lease operation: {operation}", "invalid_arguments", as_json="--json" in args, rc=2)
        if "--json" not in args:
            print(usage, file=sys.stderr)
        return 2

    # Track 3: argparse via the shared wrapper (was a manual index loop).
    # operation is validated above (argparse choices would print the
    # usage without the two-form usage text this command documents).
    parser = _PlwArgumentParser(prog="plw action-lease")
    parser.add_argument("lease_id", nargs="?", default=None)
    parser.add_argument("--store-dir", default=None)
    parser.add_argument("--executor-id", default=None)
    parser.add_argument("--allow-state-change", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args[1:])
    store_dir = opts.store_dir
    executor_id = opts.executor_id
    allow_state_change = opts.allow_state_change
    as_json = opts.as_json
    lease_id = opts.lease_id

    if operation == "status":
        if lease_id is None:
            _cli_error("action-lease status requires a lease id",
                       "invalid_arguments", as_json=as_json, rc=2)
            return 2
        if allow_state_change:
            _cli_error("status is read-only; remove --allow-state-change",
                       "invalid_arguments", as_json=as_json, rc=2)
            return 2
        result = inspect_action_lease(
            str(lease_id or ""),
            executor_id=executor_id,
            store_dir=store_dir,
        )
        if as_json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            print("# [PLW Atomic Action Lease Status]")
            print(f"# Lease: {result.get('lease_id', lease_id)}")
            print(f"# Decision: {result.get('decision', result.get('error'))}")
            print("# Authority: inspection only; it cannot regrant executor start.")
        return 0 if result.get("lease_found") else 3

    if lease_id is not None:
        # acquire takes no positional; the old loop rejected it as unknown.
        _cli_error(f"Unknown action-lease argument: {lease_id}",
                   "invalid_arguments", as_json=as_json, rc=2)
        return 2
    if executor_id is not None:
        _cli_error("acquire binds executor_id from the JSON bundle",
                   "invalid_arguments", as_json=as_json, rc=2)
        return 2
    if not allow_state_change:
        result = {
            "error": "explicit_state_change_acknowledgement_required",
            "message": "action-lease acquire requires literal --allow-state-change",
            "source_mutation_authorized": False,
            "runtime_execution_authorized": False,
        }
        # Track 3: JSON errors go to stdout when --json, text to stderr when human
        # (was: JSON-or-message both to stdout).
        if as_json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            print(f"[PLW Error] {result['message']}", file=sys.stderr)
        return 3

    raw = sys.stdin.read(1_048_577)
    if len(raw) > 1_048_576:
        # Track 3: JSON errors go to stdout when --json (was: JSON to stderr).
        if as_json:
            print(json.dumps({"error": "lease_bundle_too_large"}))
        else:
            print("[PLW Error] lease bundle too large", file=sys.stderr)
        return 2
    try:
        bundle = json.loads(raw)
    except json.JSONDecodeError as exc:
        # Track 3: JSON errors go to stdout when --json (was: JSON to stderr).
        if as_json:
            print(json.dumps({"error": "invalid_lease_bundle_json", "message": exc.msg}))
        else:
            print(f"[PLW Error] invalid lease bundle JSON: {exc.msg}", file=sys.stderr)
        return 2
    if not isinstance(bundle, dict):
        # Track 3: JSON errors go to stdout when --json (was: JSON to stderr).
        if as_json:
            print(json.dumps({"error": "lease_bundle_must_be_object"}))
        else:
            print("[PLW Error] lease bundle must be a JSON object", file=sys.stderr)
        return 2
    required = {
        "preflight_accountability_id", "preflight_request", "dry_run_request",
        "gate_request", "authorization_request", "proposal_request",
        "current_envelope", "executor_id", "idempotency_key",
    }
    allowed = required | {"lease_ttl_seconds"}
    missing = sorted(required - set(bundle))
    unknown = sorted(set(bundle) - allowed)
    if missing or unknown:
        # Track 3: JSON errors go to stdout when --json (was: JSON to stderr).
        if as_json:
            print(json.dumps({
                "error": "invalid_lease_bundle_schema",
                "missing": missing,
                "unknown": unknown,
            }, indent=2))
        else:
            print(f"[PLW Error] invalid lease bundle schema: missing={missing} unknown={unknown}", file=sys.stderr)
        return 2

    request = build_action_lease_request(
        str(bundle.get("preflight_accountability_id") or ""),
        bundle.get("preflight_request"),
        str(bundle.get("executor_id") or ""),
        str(bundle.get("idempotency_key") or ""),
        lease_ttl_seconds=bundle.get("lease_ttl_seconds", 15),
    )
    result = acquire_action_lease(
        request,
        bundle.get("preflight_request"),
        bundle.get("dry_run_request"),
        bundle.get("gate_request"),
        bundle.get("authorization_request"),
        bundle.get("proposal_request"),
        bundle.get("current_envelope"),
        store_dir=store_dir,
    )
    if as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print("# [PLW Atomic Action Lease]")
        print(f"# Decision: {result.get('decision')}")
        print(f"# Lease: {result.get('lease_id') or '-'}")
        print(f"# Executor start authorized by this call: {result.get('executor_start_authorized')}")
        print("# Actual transition/runtime/patch/promotion/truth effects remain false.")
    return 0 if (
        result.get("lease_acquired") is True
        or result.get("idempotent_recovery") is True
    ) else 3


def cmd_action_outcome(args: List[str]) -> int:
    """Register or inspect the F122 lease-bound executor outcome contract."""
    usage = (
        "Usage:\n"
        "  plw action-outcome register [--store-dir DIR] "
        "--allow-state-change [--json] < bundle.json\n"
        "  plw action-outcome record [--store-dir DIR] "
        "--allow-state-change [--json] < bundle.json\n"
        "  plw action-outcome status <sha256:lease-id> [--executor-id ID] "
        "[--store-dir DIR] [--json]"
    )
    if not args or args[0] in ("-h", "--help", "help"):
        print(usage)
        return 0 if args else 2

    operation = args[0].lower()
    if operation not in {"register", "record", "status"}:
        # Track 3: dispatch errors follow the --json contract (usage only in human mode).
        _cli_error(f"Unknown action-outcome operation: {operation}", "invalid_arguments", as_json="--json" in args, rc=2)
        if "--json" not in args:
            print(usage, file=sys.stderr)
        return 2

    store_dir = executor_id = lease_id = None
    allow_state_change = as_json = False
    # Track 3: argparse via the shared wrapper (was a manual index loop).
    # operation is validated above (argparse choices would print the
    # usage without the three-form usage text this command documents).
    parser = _PlwArgumentParser(prog="plw action-outcome")
    parser.add_argument("lease_id", nargs="?", default=None)
    parser.add_argument("--store-dir", default=None)
    parser.add_argument("--executor-id", default=None)
    parser.add_argument("--allow-state-change", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args[1:])
    store_dir = opts.store_dir
    executor_id = opts.executor_id
    allow_state_change = opts.allow_state_change
    as_json = opts.as_json
    lease_id = opts.lease_id

    if operation == "status":
        if lease_id is None:
            _cli_error("action-outcome status requires a lease id",
                       "invalid_arguments", as_json=as_json, rc=2)
            return 2
        if allow_state_change:
            _cli_error("status is read-only; remove --allow-state-change",
                       "invalid_arguments", as_json=as_json, rc=2)
            return 2

    if operation == "status":
        result = inspect_executor_outcome(
            str(lease_id or ""), executor_id=executor_id, store_dir=store_dir,
        )
        if as_json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            print("# [PLW Lease-Bound Executor Outcome Status]")
            print(f"# Lease: {result.get('lease_id', lease_id)}")
            print(f"# Decision: {result.get('decision', result.get('error'))}")
            print(f"# Terminal: {result.get('terminal_status')}")
            print("# Authority: inspection only; unresolved state is not success or failure.")
        return 0 if result.get("attempt_found") else 3

    if lease_id is not None:
        # register/record take no positional; the old loop rejected it as unknown.
        _cli_error(f"Unknown action-outcome argument: {lease_id}",
                   "invalid_arguments", as_json=as_json, rc=2)
        return 2
    if executor_id is not None:
        _cli_error(f"{operation} binds executor_id from the JSON bundle",
                   "invalid_arguments", as_json=as_json, rc=2)
        return 2
    if not allow_state_change:
        result = {
            "error": "explicit_state_change_acknowledgement_required",
            "message": f"action-outcome {operation} requires literal --allow-state-change",
            "source_mutation_authorized": False,
            "runtime_execution_authorized": False,
        }
        # Track 3: JSON errors go to stdout when --json, text to stderr when human.
        if as_json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            print(f"[PLW Error] {result['message']}", file=sys.stderr)
        return 3

    raw = sys.stdin.read(1_048_577)
    if len(raw) > 1_048_576:
        if as_json:
            print(json.dumps({"error": "action_outcome_bundle_too_large"}))
        else:
            print("[PLW Error] action outcome bundle too large", file=sys.stderr)
        return 2
    try:
        bundle = json.loads(raw)
    except json.JSONDecodeError as exc:
        if as_json:
            print(json.dumps({"error": "invalid_action_outcome_bundle_json", "message": exc.msg}))
        else:
            print(f"[PLW Error] invalid action outcome bundle JSON: {exc.msg}", file=sys.stderr)
        return 2
    if not isinstance(bundle, dict):
        if as_json:
            print(json.dumps({"error": "action_outcome_bundle_must_be_object"}))
        else:
            print("[PLW Error] action outcome bundle must be a JSON object", file=sys.stderr)
        return 2

    if operation == "register":
        required = {"lease_id", "executor_id", "attempt_key"}
        missing = sorted(required - set(bundle))
        unknown = sorted(set(bundle) - required)
        if missing or unknown:
            # Track 3: JSON errors go to stdout when --json (was: JSON to stderr).
            if as_json:
                print(json.dumps({
                    "error": "invalid_executor_attempt_bundle_schema",
                    "missing": missing,
                    "unknown": unknown,
                }, indent=2))
            else:
                print(f"[PLW Error] invalid executor attempt bundle schema: missing={missing} unknown={unknown}", file=sys.stderr)
            return 2
        request = build_executor_attempt_request(
            str(bundle.get("lease_id") or ""),
            str(bundle.get("executor_id") or ""),
            str(bundle.get("attempt_key") or ""),
        )
        result = register_executor_attempt(request, store_dir=store_dir)
        if as_json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            print("# [PLW Lease-Bound Executor Attempt]")
            print(f"# Decision: {result.get('decision')}")
            print(f"# Attempt: {result.get('attempt_id')}")
            print("# Boundary: registration is a durable handoff, not proof the external action started.")
        return 0 if result.get("attempt_registered") or result.get("idempotent_recovery") else 3

    required = {
        "lease_id", "executor_id", "attempt_id", "terminal_status",
        "observation_kind", "observation",
    }
    missing, unknown = _bundle_schema_diff(bundle, required, {"evidence_ids"})
    if missing or unknown:
        # Track 3: JSON errors go to stdout when --json (was: JSON to stderr).
        if as_json:
            print(json.dumps({
                "error": "invalid_executor_outcome_bundle_schema",
                "missing": missing,
                "unknown": unknown,
            }, indent=2))
        else:
            print(f"[PLW Error] invalid executor outcome bundle schema: missing={missing} unknown={unknown}", file=sys.stderr)
        return 2
    if not isinstance(bundle.get("observation"), dict):
        if as_json:
            print(json.dumps({"error": "executor_outcome_observation_must_be_object"}))
        else:
            print("[PLW Error] executor outcome observation must be a JSON object", file=sys.stderr)
        return 2
    evidence_ids = bundle.get("evidence_ids", [])
    if not isinstance(evidence_ids, list):
        if as_json:
            print(json.dumps({"error": "executor_outcome_evidence_ids_must_be_array"}))
        else:
            print("[PLW Error] executor outcome evidence_ids must be a JSON array", file=sys.stderr)
        return 2
    request = build_executor_outcome_request(
        str(bundle.get("lease_id") or ""),
        str(bundle.get("executor_id") or ""),
        str(bundle.get("attempt_id") or ""),
        str(bundle.get("terminal_status") or ""),
        str(bundle.get("observation_kind") or ""),
        bundle.get("observation"),
        evidence_ids=evidence_ids,
    )
    result = record_executor_outcome(
        request, bundle.get("observation"), store_dir=store_dir,
    )
    if as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print("# [PLW Lease-Bound Executor Outcome]")
        print(f"# Decision: {result.get('decision')}")
        print(f"# Terminal: {result.get('terminal_status')}")
        print("# Boundary: executor terminal report is not postcondition proof or truth settlement.")
    return 0 if result.get("outcome_recorded") or result.get("idempotent_recovery") else 3


def cmd_action_adapter(args: List[str]) -> int:
    """Prepare, observe, or inspect the F123 executor-adapter bridge."""
    usage = (
        "Usage:\n"
        "  plw action-adapter prepare [--store-dir DIR] "
        "--allow-state-change [--json] < bundle.json\n"
        "  plw action-adapter observe [--store-dir DIR] "
        "--allow-state-change [--json] < bundle.json\n"
        "  plw action-adapter status <sha256:lease-id> "
        "[--store-dir DIR] [--json]"
    )
    if not args or args[0] in ("-h", "--help", "help"):
        print(usage)
        return 0 if args else 2

    operation = args[0].lower()
    if operation not in {"prepare", "observe", "status"}:
        # Track 3: dispatch errors follow the --json contract (usage only in human mode).
        _cli_error(f"Unknown action-adapter operation: {operation}", "invalid_arguments", as_json="--json" in args, rc=2)
        if "--json" not in args:
            print(usage, file=sys.stderr)
        return 2

    store_dir: Optional[str] = None
    lease_id: Optional[str] = None
    allow_state_change = as_json = False
    # Track 3: argparse via the shared wrapper (was a manual index loop).
    # operation is validated above (argparse choices would print the
    # usage without the three-form usage text this command documents).
    parser = _PlwArgumentParser(prog="plw action-adapter")
    parser.add_argument("lease_id", nargs="?", default=None)
    parser.add_argument("--store-dir", default=None)
    parser.add_argument("--allow-state-change", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args[1:])
    store_dir = opts.store_dir
    lease_id = opts.lease_id
    allow_state_change = opts.allow_state_change
    as_json = opts.as_json

    if operation == "status":
        if lease_id is None:
            _cli_error("action-adapter status requires a lease id",
                       "invalid_arguments", as_json=as_json, rc=2)
            return 2
        if allow_state_change:
            _cli_error("status is read-only; remove --allow-state-change",
                       "invalid_arguments", as_json=as_json, rc=2)
            return 2
        result = inspect_adapter_dispatch(str(lease_id or ""), store_dir=store_dir)
        if as_json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            print("# [PLW Executor Adapter Bridge Status]")
            print(f"# Lease: {result.get('lease_id', lease_id)}")
            print(f"# Decision: {result.get('decision', result.get('error'))}")
            print(f"# F122 terminal: {result.get('f122_terminal_status')}")
            print("# Authority: inspection only; missing adapter observation stays unresolved.")
        return 0 if result.get("dispatch_found") else 3

    if lease_id is not None:
        # prepare/observe take no positional; the old loop rejected it as unknown.
        _cli_error(f"Unknown action-adapter argument: {lease_id}",
                   "invalid_arguments", as_json=as_json, rc=2)
        return 2
    if not allow_state_change:
        result = {
            "error": "explicit_state_change_acknowledgement_required",
            "message": f"action-adapter {operation} requires literal --allow-state-change",
            "source_mutation_authorized": False,
            "runtime_execution_authorized": False,
        }
        # Track 3: JSON errors go to stdout when --json, text to stderr when human.
        if as_json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            print(f"[PLW Error] {result['message']}", file=sys.stderr)
        return 3

    raw = sys.stdin.read(1_048_577)
    if len(raw) > 1_048_576:
        print(json.dumps({"error": "action_adapter_bundle_too_large"}), file=sys.stderr)
        return 2
    try:
        bundle = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(json.dumps({"error": "invalid_action_adapter_bundle_json", "message": exc.msg}), file=sys.stderr)
        return 2
    if not isinstance(bundle, dict):
        print(json.dumps({"error": "action_adapter_bundle_must_be_object"}), file=sys.stderr)
        return 2

    if operation == "prepare":
        required = {"lease_id", "attempt_id", "executor_id", "adapter_id", "operation_key"}
        missing = sorted(required - set(bundle))
        unknown = sorted(set(bundle) - required)
        if missing or unknown:
            print(json.dumps({
                "error": "invalid_adapter_dispatch_bundle_schema",
                "missing": missing,
                "unknown": unknown,
            }, indent=2), file=sys.stderr)
            return 2
        request = build_adapter_dispatch_request(
            str(bundle.get("lease_id") or ""),
            str(bundle.get("attempt_id") or ""),
            str(bundle.get("executor_id") or ""),
            str(bundle.get("adapter_id") or ""),
            str(bundle.get("operation_key") or ""),
        )
        result = prepare_adapter_dispatch(request, store_dir=store_dir)
        if as_json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            print("# [PLW Executor Adapter Dispatch Preparation]")
            print(f"# Decision: {result.get('decision')}")
            print(f"# Dispatch: {result.get('dispatch_id')}")
            print("# Boundary: durable dispatch intent is not proof external execution started.")
        return 0 if result.get("dispatch_prepared") or result.get("idempotent_recovery") else 3

    required = {
        "dispatch_receipt", "dispatch_state", "terminal_status",
        "observation_kind", "observation",
    }
    missing, unknown = _bundle_schema_diff(bundle, required, {"evidence_ids"})
    if missing or unknown:
        print(json.dumps({
            "error": "invalid_adapter_observation_bundle_schema",
            "missing": missing,
            "unknown": unknown,
        }, indent=2), file=sys.stderr)
        return 2
    if not isinstance(bundle.get("dispatch_receipt"), dict):
        if as_json:
            print(json.dumps({"error": "adapter_dispatch_receipt_must_be_object"}))
        else:
            print("[PLW Error] adapter dispatch receipt must be a JSON object", file=sys.stderr)
        return 2
    if not isinstance(bundle.get("observation"), dict):
        if as_json:
            print(json.dumps({"error": "adapter_observation_must_be_object"}))
        else:
            print("[PLW Error] adapter observation must be a JSON object", file=sys.stderr)
        return 2
    evidence_ids = bundle.get("evidence_ids", [])
    if not isinstance(evidence_ids, list):
        if as_json:
            print(json.dumps({"error": "adapter_evidence_ids_must_be_array"}))
        else:
            print("[PLW Error] adapter evidence_ids must be a JSON array", file=sys.stderr)
        return 2
    envelope = build_adapter_observation(
        dispatch_receipt=bundle["dispatch_receipt"],
        dispatch_state=str(bundle.get("dispatch_state") or ""),
        terminal_status=str(bundle.get("terminal_status") or "") or None,
        observation_kind=str(bundle.get("observation_kind") or ""),
        observation=bundle.get("observation"),
        evidence_ids=evidence_ids,
    )
    result = record_adapter_observation(
        envelope, bundle.get("observation"), store_dir=store_dir,
    )
    if as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print("# [PLW Executor Adapter Observation]")
        print(f"# Decision: {result.get('decision')}")
        print(f"# Reconciliation: {result.get('reconciliation', {}).get('reconciliation_state')}")
        print("# Boundary: adapter observation may feed F122; it does not prove postconditions or truth.")
    return 0 if result.get("observation_recorded") or result.get("idempotent_recovery") else 3
