"""Command output compaction/attestation, transition/Q-value memory, reconciliation, lineage, and accountability CLI handlers."""

import json
import os
import sys
from typing import Any, Dict, List

import hott_kernel
from core.capability_accountability_chain import query_accountability_chain
from core.cli.common import (
    _PlwArgumentParser,
    _cli_error,
    _parse_cli_args,
    _resolve_truth_scope,
)
from core.command_output import (
    OUTPUT_KINDS as COMMAND_OUTPUT_KINDS,
    compact_command_output,
    get_command_output_telemetry,
    recover_raw_output,
)
from core.context_accountability import load_accountability
from core.decision_lineage import trace_lineage
from core.outcome_reconciliation import (
    record_reconciliation_accountability,
    refresh_outcome_reconciliation,
)
from core.proof_transitions import transition_identity
from core.runtime_attestation import (
    create_runtime_attestation,
    find_runtime_attestation_lineages_for_output,
)
from memory.q_value_model import summarize_q_value_model
from memory.state_transition_model import (
    find_transition_intent,
    summarize_state_transition_model,
)
from memory.transition_outcomes import summarize_transition_outcomes


def _format_command_output(result: Dict[str, Any], as_json: bool = False) -> None:
    if as_json or "error" in result:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return

    raw = result.get("raw", {})
    compacted = result.get("compacted", {})
    recovery = result.get("recovery", {})
    print("# [PLW Command Output Observation]")
    print(f"# Policy: {result.get('policy')} | kind={result.get('kind')}")
    print(
        f"# Tokens: {raw.get('estimated_tokens', '?')} -> "
        f"{compacted.get('estimated_tokens', '?')} "
        f"(saved={compacted.get('estimated_tokens_saved', 0)}, "
        f"within_budget={compacted.get('within_budget')})"
    )
    print(
        "# Evidence: hard_truncation=false | "
        f"budget_omission={compacted.get('evidence_omitted_for_budget', False)}"
    )
    if recovery.get("available"):
        print(f"# RECOVER={recovery.get('command')}")
    elif recovery.get("id"):
        print(f"# Recovery unavailable for {recovery.get('id')}")
    accountability = result.get("accountability", {})
    ledger = accountability.get("ledger", {})
    if ledger.get("id"):
        print(f"# ACCOUNTABILITY={ledger.get('id')} owner={accountability.get('responsible_role')}")
        if ledger.get("available"):
            print(f"# AUDIT={ledger.get('command')}")
    print("-" * 60)
    output = result.get("output", "")
    if output:
        # Preserve output's own newline semantics as much as a terminal print can.
        sys.stdout.write(output)
        if not output.endswith("\n"):
            sys.stdout.write("\n")
    print("-" * 60)


def cmd_compact_output(args: List[str]) -> int:
    """Normalize command stdout from stdin without executing the command itself."""
    # Track 3: argparse via the shared wrapper (was a manual loop).
    parser = _PlwArgumentParser(prog="plw compact-output")
    parser.add_argument("--command", default="")
    parser.add_argument("--kind", default="auto")
    parser.add_argument("--budget", "--budget-tokens", type=int, default=1200)
    parser.add_argument("--lineage", action="append", default=None)
    parser.add_argument("--no-store", action="store_true")
    parser.add_argument("--no-telemetry", action="store_true")
    parser.add_argument("--store-dir", default=None)
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    command = opts.command
    kind = opts.kind.strip().lower()
    budget = max(1, opts.budget)
    as_json = opts.as_json
    store = not opts.no_store
    telemetry = not opts.no_telemetry
    store_dir = opts.store_dir
    lineage_ids = [v.strip() for raw in (opts.lineage or []) for v in raw.split(",") if v.strip()]

    if kind not in COMMAND_OUTPUT_KINDS:
        # Track 3: semantic errors follow the --json contract.
        _cli_error(f"Unsupported output kind '{kind}'. Expected one of: {', '.join(COMMAND_OUTPUT_KINDS)}",
                   "invalid_arguments", as_json=as_json, rc=2)
        return 2

    raw = sys.stdin.buffer.read()
    try:
        result = compact_command_output(
            raw,
            command=command,
            kind=kind,
            budget_tokens=budget,
            store=store,
            store_dir=store_dir,
            telemetry=telemetry,
            parent_lineage_ids=lineage_ids,
        )
    except Exception as exc:
        result = {
            "error": "command_output_compaction_failed",
            "exception_type": type(exc).__name__,
            "message": str(exc),
        }
        _format_command_output(result, as_json=True)
        return 1

    _format_command_output(result, as_json=as_json)
    return 0


def cmd_recover_output(args: List[str]) -> int:
    if not args:
        print("Usage: plw recover-output <sha256:id> [--store-dir DIR] [--lineage sha256:id] [--no-telemetry]")
        return 2
    # Track 3: argparse via the shared wrapper (was a manual loop).
    parser = _PlwArgumentParser(prog="plw recover-output")
    parser.add_argument("output_id")
    parser.add_argument("--store-dir", default=None)
    parser.add_argument("--lineage", action="append", default=None)
    parser.add_argument("--no-telemetry", action="store_true")
    opts = _parse_cli_args(parser, args)
    output_id = opts.output_id
    store_dir = opts.store_dir
    telemetry = not opts.no_telemetry
    lineage_ids = [v.strip() for raw in (opts.lineage or []) for v in raw.split(",") if v.strip()]

    try:
        if not lineage_ids:
            exact_parents = find_runtime_attestation_lineages_for_output(output_id)
            if len(exact_parents) == 1:
                lineage_ids = exact_parents
        raw = recover_raw_output(
            output_id, store_dir=store_dir, telemetry=telemetry,
            parent_lineage_ids=lineage_ids,
        )
    except (ValueError, FileNotFoundError) as exc:
        print(f"[PLW Error] {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"[PLW Error] Recovery failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    sys.stdout.buffer.write(raw)
    return 0


def cmd_attest_runtime(args: List[str]) -> int:
    """Bind an already-observed command output to a scoped runtime proof state."""
    if not args:
        print(
            "Usage: plw attest-runtime <sha256:output-id> --exit-code N --command CMD "
            "--claim runtime_test_result|runtime_behavior [--root .] [--target file[,file]] "
            "[--truth-scope ID] [--cache-mode auto|refresh|off] "
            "[--output-store-dir DIR] [--attestation-store-dir DIR] [--json]"
        )
        return 2
    # Track 3: argparse via the shared wrapper (was a manual loop).
    parser = _PlwArgumentParser(prog="plw attest-runtime")
    parser.add_argument("output_id")
    parser.add_argument("--exit-code", type=int, default=None)
    parser.add_argument("--command", default="")
    parser.add_argument("--claim", default="")
    parser.add_argument("--root", default=".")
    parser.add_argument("--target", "--targets", action="append", default=None, dest="targets")
    parser.add_argument("--truth-scope", default=None)
    parser.add_argument("--cache-mode", default=None)
    parser.add_argument("--output-store-dir", default=None)
    parser.add_argument("--attestation-store-dir", default=None)
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    output_id = opts.output_id
    root = opts.root
    exit_code = opts.exit_code
    command = opts.command
    claim_type = opts.claim.strip()
    targets = [v.strip() for raw in (opts.targets or []) for v in raw.split(",") if v.strip()]
    truth_scope = opts.truth_scope
    cache_mode = opts.cache_mode
    output_store_dir = opts.output_store_dir
    attestation_store_dir = opts.attestation_store_dir
    as_json = opts.as_json

    if exit_code is None or not command or not claim_type:
        # Track 3: semantic errors follow the --json contract.
        _cli_error("--exit-code, --command, and --claim are required",
                   "invalid_arguments", as_json=as_json, rc=2)
        return 2
    if cache_mode is not None:
        cache_error = hott_kernel._set_graph_cache_mode(cache_mode)
        if cache_error:
            # Track 3: JSON errors go to stdout when --json (was: JSON to stdout
            # in both modes, text to stdout in human mode).
            if as_json:
                print(json.dumps(cache_error, indent=2))
            else:
                print(f"[PLW Error] {cache_error}", file=sys.stderr)
            return 2
    try:
        hott_kernel._bind_memory_scope_to_scan(root)
    except Exception:
        pass
    truth_scope = _resolve_truth_scope(truth_scope)
    if not truth_scope:
        # Track 3: semantic errors follow the --json contract.
        _cli_error("Runtime attestation requires --truth-scope or an active fiber",
                   "invalid_arguments", as_json=as_json, rc=2)
        return 2

    try:
        graph = hott_kernel._build_kernel_graph(root)
        graph_sig = (graph.get("cache", {}) or {}).get("graph_content_signature")
        if not graph_sig and getattr(hott_kernel, "graph_content_signature", None):
            graph_sig = hott_kernel.graph_content_signature(graph)

        # Resolve explicit targets to canonical graph paths before attestation.
        # Ambiguous basename/path matches are rejected rather than widened.
        graph_paths = [str(v) for v in (graph.get("file_map", {}) or {}).keys()]
        canonical_targets: List[str] = []
        for target in targets:
            norm = os.path.normpath(target).replace("\\", "/")
            if norm.startswith("./"):
                norm = norm[2:]
            matches = [
                path for path in graph_paths
                if os.path.normpath(path).replace("\\", "/") == norm
                or os.path.normpath(path).replace("\\", "/").endswith("/" + norm)
            ]
            if len(matches) != 1:
                raise ValueError(f"Runtime attestation target must resolve uniquely: {target}")
            canonical_targets.append(matches[0])

        transition_target = canonical_targets[0] if canonical_targets else claim_type
        transition_id = transition_identity(claim_type, "obtain_runtime_validation", transition_target, graph_sig)
        source_binding = find_transition_intent(transition_id=transition_id, truth_scope=truth_scope)
        result = create_runtime_attestation(
            output_id=output_id,
            exit_code=exit_code,
            command=command,
            claim_type=claim_type,
            truth_scope=truth_scope,
            graph_content_signature=graph_sig,
            target_paths=canonical_targets,
            output_store_dir=output_store_dir,
            attestation_store_dir=attestation_store_dir,
            source_proof_state_binding=source_binding,
        )
    except Exception as exc:
        payload = {
            "error": "runtime_attestation_failed",
            "exception_type": type(exc).__name__,
            "message": str(exc),
        }
        print(json.dumps(payload, indent=2) if as_json else f"[PLW Error] {payload['message']}")
        return 1

    if as_json:
        print(json.dumps(result, indent=2))
    else:
        print("# [PLW Runtime Evidence Attestation]")
        print(f"# Attestation: {result.get('attestation_id')}")
        print(f"# Claim: {result.get('claim_type')} | exit_code={result.get('exit_code')}")
        print(f"# Scope: {result.get('truth_scope')}")
        print(f"# Graph: {result.get('graph_content_signature')}")
        print(f"# Output: {result.get('output_id')} (recoverable exact evidence)")
        state_binding = result.get("source_proof_state", {}) or {}
        if state_binding.get("available"):
            print(f"# Source proof state: {state_binding.get('source_state_class_id')} (policy provenance only)")
        print("# Authority: current runtime observation only; re-run claim validation after attestation.")
    return 0


def cmd_lineage(args: List[str]) -> int:
    """Trace explicit causal ancestors without inferring semantic causality."""
    if not args:
        print("Usage: plw lineage <sha256:id> [--json]")
        return 2
    # Track 3: argparse via the shared wrapper (was a hand-rolled
    # "--json" in args scan that took args[0] as the id whatever it was).
    parser = _PlwArgumentParser(prog="plw lineage")
    parser.add_argument("lineage_id")
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    lineage_id = opts.lineage_id
    as_json = opts.as_json
    try:
        result = trace_lineage(lineage_id)
    except Exception as exc:
        print(f"[PLW Error] {exc}", file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    print("# [PLW Causal Decision Lineage]")
    print(f"# Root: {result.get('root_lineage_id')} | nodes={result.get('node_count')}")
    for node in result.get("nodes", []) or []:
        print(f"- {node.get('node_type')} {node.get('lineage_id')} ref={node.get('reference_type')}:{node.get('reference_id')}")
    if result.get("missing_parent_ids"):
        print(f"# Missing parents: {','.join(result.get('missing_parent_ids', []))}")
    print("# Only explicit parent links are causal; absent links remain unknown.")
    return 0


def cmd_output_telemetry(args: List[str]) -> int:
    """Summarize local command-output behavior without exposing raw commands/output."""
    # Track 3: argparse via the shared wrapper (was a manual loop).
    parser = _PlwArgumentParser(prog="plw output-telemetry")
    parser.add_argument("--store-dir", default=None)
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    store_dir = opts.store_dir
    as_json = opts.as_json

    try:
        result = get_command_output_telemetry(store_dir=store_dir)
    except Exception as exc:
        result = {
            "error": "command_output_telemetry_failed",
            "exception_type": type(exc).__name__,
            "message": str(exc),
        }
        # Track 3: JSON errors go to stdout when --json, text to stderr when human
        # (was: JSON to stdout in both modes).
        if as_json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            print(f"[PLW Error] {result['message']}", file=sys.stderr)
        return 1

    if as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0

    events = result.get("events", {})
    efficiency = result.get("efficiency", {})
    behavior = result.get("behavior", {})
    pressure = result.get("pressure", {})
    print("# [PLW Command Output Telemetry]")
    print(
        f"# Observations={events.get('observations', 0)} | Recoveries={events.get('recoveries', 0)} "
        f"| Invalid={events.get('invalid', 0)}"
    )
    print(
        f"# Estimated tokens saved={efficiency.get('estimated_tokens_saved', 0)} "
        f"(rate={efficiency.get('estimated_savings_rate', 0)}) | "
        f"over_budget_rate={efficiency.get('over_budget_rate', 0)}"
    )
    print(
        f"# Recovery rate={behavior.get('recovery_rate', 0)} | "
        f"repeat command rate={behavior.get('repeated_command_rate', 0)} | "
        f"repeat search rate={behavior.get('repeated_search_rate', 0)}"
    )
    print(
        f"# Pressure={pressure.get('status')} | "
        f"reasons={','.join(pressure.get('reasons', [])) or 'none'} | auto_action=none"
    )
    print("# Telemetry stores fingerprints/metrics only; raw command text and stdout are excluded.")
    return 0


def cmd_transition_memory(args: List[str]) -> int:
    """Inspect procedural transition-outcome memory; never use it as truth evidence."""
    # Track 3: argparse via the shared wrapper (was a for-loop over args).
    parser = _PlwArgumentParser(prog="plw transition-memory")
    parser.add_argument("root", nargs="?", default=".")
    parser.add_argument("--root", default=None, dest="root_flag")
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    as_json = opts.as_json
    try: result = summarize_transition_outcomes()
    except Exception as exc:
        payload={"error":"transition_outcome_memory_failed","exception_type":type(exc).__name__,"message":str(exc)}
        # Track 3: JSON errors go to stdout when --json, text to stderr when human.
        if as_json:
            print(json.dumps(payload,indent=2,ensure_ascii=False))
        else:
            print(f"[PLW Error] {payload['message']}", file=sys.stderr)
        return 1
    if as_json: print(json.dumps(result,indent=2,ensure_ascii=False)); return 0
    print("# [PLW Transition Outcome Memory]")
    print(f"# Outcomes: {result.get('outcome_count',0)} | authority={result.get('authority')}")
    for item in result.get("by_transition",[]) or []:
        print(f"- {item.get('claim_type')}::{item.get('transition_type')} attempts={item.get('attempts')} settled={item.get('settled')} rate={item.get('settlement_rate')}")
    print("# Policy memory only: cannot satisfy a claim, change transition validity, or override source/runtime evidence.")
    return 0


def cmd_transition_model(args: List[str]) -> int:
    """Inspect empirical P_hat(S'|S,A) policy memory; never treat it as truth confidence."""
    # Track 3: argparse via the shared wrapper (was a manual loop).
    parser = _PlwArgumentParser(prog="plw transition-model")
    parser.add_argument("--state-class", default=None)
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    as_json = opts.as_json
    state_class = opts.state_class
    try:
        result = summarize_state_transition_model(source_state_class_id=state_class)
    except Exception as exc:
        payload={"error":"state_transition_model_failed","exception_type":type(exc).__name__,"message":str(exc)}
        # Track 3: JSON errors go to stdout when --json, text to stderr when human.
        if as_json:
            print(json.dumps(payload,indent=2,ensure_ascii=False))
        else:
            print(f"[PLW Error] {payload['message']}", file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps(result,indent=2,ensure_ascii=False)); return 0
    print("# [PLW State-Conditioned Transition Model]")
    print(f"# Observations: {result.get('observation_count',0)} | authority={result.get('authority')}")
    print(f"# MDP status: {result.get('mdp_status')}")
    for item in result.get("state_action_models",[]) or []:
        print(f"- {item.get('source_state_class_id')} :: {item.get('transition_type')} attempts={item.get('attempts')} settled={item.get('settled')} rate={item.get('settlement_rate')}")
        for outcome in item.get("settlement_distribution",[]) or []:
            print(f"    outcome {outcome.get('settlement')} p_hat={outcome.get('empirical_probability')}")
        for dest in item.get("destination_distribution",[]) or []:
            print(f"    -> {dest.get('state_class_id')} p_hat={dest.get('empirical_probability')} phase={dest.get('phase')}")
    print("# Empirical action/outcome frequencies only: not truth confidence; Markov sufficiency is not proven.")
    return 0


def cmd_q_values(args: List[str]) -> int:
    """Inspect proof-constrained empirical Q/value policy memory."""
    # Track 3: argparse via the shared wrapper (was a manual loop).
    parser = _PlwArgumentParser(prog="plw q-values")
    parser.add_argument("--state-class", default=None)
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    as_json = opts.as_json
    state_class = opts.state_class
    try:
        refresh_outcome_reconciliation()
        result = summarize_q_value_model(source_state_class_id=state_class)
    except Exception as exc:
        payload={"error":"q_value_model_failed","exception_type":type(exc).__name__,"message":str(exc)}
        # Track 3: JSON errors go to stdout when --json, text to stderr when human.
        if as_json:
            print(json.dumps(payload,indent=2,ensure_ascii=False))
        else:
            print(f"[PLW Error] {payload['message']}", file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps(result,indent=2,ensure_ascii=False)); return 0
    print("# [PLW Proof-Constrained Q/Value Model]")
    print(f"# Samples: {result.get('sample_count',0)} | authority={result.get('authority')}")
    print(f"# Reward policy: {result.get('reward_policy')} | gamma={result.get('gamma')}")
    for item in result.get("state_action_values",[]) or []:
        print(
            f"- {item.get('source_state_class_id')} :: {item.get('transition_type')} "
            f"visits={item.get('visits')} reward={item.get('immediate_reward_mean')} q={item.get('q_value')}"
        )
    print("# Q/value estimates rank strategy only: not truth confidence, proof status, or transition legality.")
    return 0


def cmd_reconcile_outcomes(args: List[str]) -> int:
    """Inspect post-settlement recovery/rerun costs attributed to transition outcomes."""
    # Track 3: argparse via the shared wrapper (was a manual loop).
    parser = _PlwArgumentParser(prog="plw reconcile-outcomes")
    parser.add_argument("root", nargs="?", default=".")
    parser.add_argument("--root", default=None, dest="root_flag")
    parser.add_argument("--record", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    as_json = opts.as_json
    record = opts.record
    target_root = opts.root_flag or opts.root or "."
    try:
        hott_kernel._bind_memory_scope_to_scan(target_root)
    except Exception:
        pass
    try:
        result = refresh_outcome_reconciliation()
        if record:
            result = {**result, "accountability": record_reconciliation_accountability()}
    except Exception as exc:
        payload = {"error":"outcome_reconciliation_failed","exception_type":type(exc).__name__,"message":str(exc)}
        # Track 3: JSON errors go to stdout when --json, text to stderr when human.
        if as_json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            print(f"[PLW Error] {payload['message']}", file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    print("# [PLW Delayed Outcome Cost Reconciliation]")
    print(f"# Outcomes: {result.get('outcome_count',0)} | with_delayed_cost={result.get('with_delayed_cost',0)}")
    for item in result.get("reconciliations", []) or []:
        delayed = item.get("delayed_cost", {}) or {}
        print(
            f"- {item.get('claim_type')}::{item.get('transition_type')} "
            f"reruns+={delayed.get('repeat_observations',0)} "
            f"recoveries+={delayed.get('output_recoveries',0)} "
            f"compacted_tokens+={delayed.get('compacted_tokens_observed',0)} "
            f"causal_context_tokens+={delayed.get('context_reexpansion_tokens',0)}"
        )
        owner = item.get("representation_accountability", {}) or {}
        if owner.get("available"):
            print(f"    representation_owner={owner.get('responsible_role')} decision={owner.get('decision_id')}")
    coverage = result.get("coverage", {}) or {}
    if coverage.get("context_reexpansion_attribution") == "explicit_parent_lineage_only":
        print("# Cross-step context cost is attributed only through explicit parent lineage; semantic similarity/timing never establish causality.")
    if record:
        print(f"# accountability={((result.get('accountability') or {}).get('decision_id'))}")
    return 0


def cmd_accountability_chain(args: List[str]) -> int:
    """Read a verified F111 relevance -> F112 delivery audit chain."""
    if not args:
        print("Usage: plw accountability-chain <sha256:decision-id> [--store-dir DIR] [--limit N] [--json]")
        return 2
    # Track 3: argparse via the shared wrapper (was a manual loop).
    parser = _PlwArgumentParser(prog="plw accountability-chain")
    parser.add_argument("decision_id")
    parser.add_argument("--store-dir", default=None)
    parser.add_argument("--limit", type=int, default=16)
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    decision_id = opts.decision_id
    store_dir = opts.store_dir
    limit = opts.limit
    as_json = opts.as_json

    try:
        result = query_accountability_chain(decision_id, store_dir=store_dir, delivery_limit=limit)
    except (ValueError, FileNotFoundError) as exc:
        print(f"[PLW Error] {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"[PLW Error] Accountability-chain read failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    if as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0

    rel = result.get("relevance", {})
    print("# [PLW Capability Workflow Accountability Chain]")
    print(f"# Relevance: {rel.get('decision_id')} | capability={rel.get('capability_id')} | relevant={rel.get('relevant')}")
    print(f"# State: {rel.get('workflow_state')} | decision={rel.get('relevance_decision')}")
    print(f"# Evidence: {rel.get('workflow_evidence_digest')} | request={rel.get('request_digest')}")
    print(f"# Deliveries: {result.get('delivery_count')} | truncated={result.get('deliveries_truncated')}")
    for row in result.get("deliveries", []):
        selected = " *selected*" if row.get("decision_id") == result.get("selected_delivery_id") else ""
        print(f"# - {row.get('delivery_outcome')} {row.get('decision_id')}{selected} reason={row.get('delivery_reason')} chars={row.get('context_block_chars')}")
    print(f"# Chain digest: {result.get('chain_digest')}")
    print("# Authority: audit query only; no execution, transition, patch, promotion, or truth authority.")
    return 0


def cmd_accountability(args: List[str]) -> int:
    """Read one content-filtering/compaction decision ledger."""
    if not args:
        print("Usage: plw accountability <sha256:decision-id> [--store-dir DIR] [--json]")
        return 2
    # Track 3: argparse via the shared wrapper (was a manual loop).
    parser = _PlwArgumentParser(prog="plw accountability")
    parser.add_argument("decision_id")
    parser.add_argument("--store-dir", default=None)
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    decision_id = opts.decision_id
    store_dir = opts.store_dir
    as_json = opts.as_json

    try:
        result = load_accountability(decision_id, store_dir=store_dir)
    except (ValueError, FileNotFoundError) as exc:
        print(f"[PLW Error] {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"[PLW Error] Accountability read failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    if as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0

    debt = result.get("evidence_debt", {})
    obligation = result.get("recovery_obligation", {})
    print("# [PLW Context Accountability Ledger]")
    print(f"# Decision: {result.get('decision_id')}")
    print(f"# Owner: {result.get('responsible_component')} ({result.get('responsible_role')})")
    print(f"# Policy: {result.get('policy')} | type={result.get('decision_type')}")
    print(
        "# Evidence debt: "
        f"files={debt.get('project_files_omitted', debt.get('candidate_files_omitted', 0))}, "
        f"lines={debt.get('source_excerpt_lines_omitted', 0)}, "
        f"memory={debt.get('memory_records_omitted', 0)}, "
        f"externalized_exact={debt.get('raw_exactness_externalized', False)}"
    )
    print(f"# Recovery obligation: {obligation.get('required_transition') or obligation.get('required_when')}")
    print("# Authority: representation decision only; omission is never proof of irrelevance/absence.")
    return 0
