#!/usr/bin/env python3
"""
PLW (Proof Logic Working) CLI — Native Linux Command Layer for HoTT Kernel
Provides zero-bloat, token-budgeted, single-command codebase intelligence.

Usage:
  plw --version | plw version [--json]
  plw doctor [root] [--json]
  plw agent orient [root] --task TASK [--target file] [--goal GOAL] [--depth DEPTH] [--json]
  plw capability list [--json]
  plw capability describe <command> [--json]
  plw operation-plan resolve <plan.json|-> [--json]
  plw skill list [--json]
  plw skill show <command-or-skill-path> [--json]
  plw topology [root] [--top N] [--full-edges] [--full-engine] [--full-engine-edges] [--json]
  plw work <task> [root] [--target file] [--goal auto|understand|change|architecture|performance|runtime|history] [--depth auto|quick|standard|deep] [--full-engine] [--full-engine-edges]
  plw semantic describe <command> [--json]
  plw semantic route <task> [--goal GOAL] [--json]
  plw context <query> [root] [--target file] [--budget N] [--cache-mode MODE] [--truth-scope ID] [--lineage sha256:id] [--no-proactive-truth] [--json]
  plw transitions <query> [root] [--target file] [--budget N] [--lineage sha256:id] [--json]
  plw kan <target_file_or_query> [root] [--mode lan|ran|both] [--json]
  plw check [root] [--analyzers a,b] [--limit N] [--all] [--compact] [--json]
  plw steer [root] [--json]
  plw brief <file> [root] [--json]
  plw impact <file> [root] [--json]
  plw outline <file> [root] [--json]
  plw importers <file> [root] [--json]
  plw compact-output [--command CMD] [--kind KIND] [--budget N] [--lineage sha256:id] [--json]
  plw recover-output <sha256:id> [--lineage sha256:id] [--no-telemetry]
  plw attest-runtime <sha256:output-id> --exit-code N --command CMD --claim runtime_test_result|runtime_behavior [--root .] [--target file] [--truth-scope ID] [--json]
  plw output-telemetry [--store-dir DIR] [--json]
  plw transition-memory [--json]
  plw transition-model [--state-class sha256:...] [--json]
  plw q-values [--state-class sha256:...] [--json]
  plw reconcile-outcomes [--record] [--json]
  plw lineage <sha256:id> [--json]
  plw simplify [root] [--reference stable-root] [--json]
  plw action-lease acquire [--store-dir DIR] --allow-state-change [--json]
  plw action-lease status <sha256:lease-id> [--store-dir DIR] [--json]
  plw action-outcome register [--store-dir DIR] --allow-state-change [--json]
  plw action-outcome record [--store-dir DIR] --allow-state-change [--json]
  plw action-outcome status <sha256:lease-id> [--store-dir DIR] [--json]
  plw action-adapter prepare [--store-dir DIR] --allow-state-change [--json]
  plw action-adapter observe [--store-dir DIR] --allow-state-change [--json]
  plw action-adapter status <sha256:lease-id> [--store-dir DIR] [--json]
  plw angular-anchors [root] [--file FILE] [--selector SELECTOR] [--no-resources] [--cache-mode MODE] [--json]
  plw ui static <query> [root] [--selector SELECTOR] [--max-candidates N] [--json]
  plw ui map <snapshot.json> [root] [--min-gap PX] [--max-elements N] [--max-issues N] [--json]
  plw ui inspect <snapshot.json> <ui-id> [root] [--json]
  plw ui scenarios <snapshot1.json> <snapshot2.json> [...] [--root ROOT] [--min-gap PX] [--json]
  plw ui diff <baseline.json> <candidate.json> [--root ROOT] [--baseline-root ROOT] [--min-gap PX] [--json]
  plw ui hunt <candidate.json> [--baseline baseline.json] [--root ROOT] [--runtime-reference FILE] [--min-gap PX] [--json]
  plw ui diagnose <candidate.json> [--baseline baseline.json] [--root ROOT] [--runtime-reference FILE] [--json]
  plw ui reproduce <diagnosis.json> --root ROOT (--url URL | --html-file FILE) [--candidate-id ID] [--setup-js FILE] [--out FILE] [--json]
  plw ui probe-plan <diagnosis.json> [--candidate-id ID] [--json]
  plw ui isolate <diagnosis.json> <probe-plan.json> --root ROOT (--url URL | --html-file FILE) [--json]
  plw ui probe-plan <diagnosis.json> [--candidate-id ID] [--json]
  plw ui isolate <diagnosis.json> <probe-plan.json> --root ROOT (--url URL | --html-file FILE) [--candidate-id ID] [--setup-js FILE] [--json]
  plw ui fix-plan <diagnosis.json> <isolation.json> [--candidate-id ID] [--out FILE] [--json]
  plw ui verify-fix <diagnosis.json> <fix-plan.json> --root ROOT (--url URL | --html-file FILE) [--proposal-id ID] [--setup-js FILE] [--json]
  plw ui capture-script [root] --revision REV [--state NAME] [--fixture NAME]
  plw ui-reference <snapshot.json> [root] [--no-resources] [--cache-mode MODE] [--json]
  plw runtime-ui-reference <lease-id> <snapshot.json> [root] [--store-dir DIR] [--no-resources] [--cache-mode MODE] [--json]
  plw geometric-impact <snapshot.json> [root] [--focus UI_ID] [--constraints query.json] [--proximity PX] [--lease-id ID --store-dir DIR] [--no-resources] [--cache-mode MODE] [--json]
  plw validation-plan <snapshot.json> [root] [--scenario-catalog catalog.json] [--max-scenarios N] [--focus UI_ID] [--constraints query.json] [--lease-id ID --store-dir DIR] [--json]
  plw validation-evidence <plan.json> <evidence.json> [--store-dir DIR] [--json]
  plw validation-coverage <plan.json> <evidence.json> <obligations.json> [--store-dir DIR] [--json]
  plw validation-coverage execution-backed <execution-binding.json> <obligations.json> [--json]
  plw validation-request <plan.json> <evidence.json> <obligations.json> --validator-id ID --executor-id ID [--store-dir DIR] [--json]
  plw validation-authorization <plan.json> <evidence.json> <obligations.json> <assertion.json> --request-id ID --validator-id ID --executor-id ID [--store-dir DIR] [--json]
  plw validation-lease acquire <plan.json> <evidence.json> <obligations.json> <assertion.json> --request-id ID --validator-id ID --executor-id ID --idempotency-key KEY [--lease-ttl-seconds N] [--store-dir DIR] --allow-state-change [--json]
  plw validation-lease status <sha256:lease-id> [--request-id ID] [--executor-id ID] [--store-dir DIR] [--json]
  plw validation-attempt register <lease-id> --attempt-key KEY --validator-id ID --executor-id ID --allow-state-change [--store-dir DIR] [--json]
  plw validation-attempt status <lease-id> [--request-id ID] [--executor-id ID] [--store-dir DIR] [--json]
  plw validation-dispatch prepare <attempt-id> --dispatch-key KEY --validator-id ID --executor-id ID --allow-state-change [--store-dir DIR] [--json]
  plw validation-dispatch status <attempt-id> [--request-id ID] [--executor-id ID] [--store-dir DIR] [--json]
  plw validation-runtime claim <dispatch-intent-id> --runtime-key KEY --allow-state-change [--store-dir DIR] [--json]
  plw validation-runtime observe <dispatch-intent-id> --dispatch-state STATE --reconciliation-state STATE [--terminal-status STATUS] [--observation-kind KIND] --observation-json JSON [--evidence-id sha256:...]... --allow-state-change [--store-dir DIR] [--json]
  plw validation-runtime status <dispatch-intent-id> [--store-dir DIR] [--json]
  plw validation-result accept <runtime-observation-id> <result.json> <request-set.json> --allow-state-change [--store-dir DIR] [--json]
  plw validation-result status <runtime-observation-id> [--store-dir DIR] [--json]
      -> Accepts exact validation.result content only; never executes runtime and never proves postconditions/truth
  plw validation-scenario-bind <acceptance-id> <plan.json> <result.json> [--store-dir DIR] [--json]
  plw postcondition-proof <execution-binding.json> <coverage.json> <obligations.json> <postcondition-spec.json> --current-revision REV [--json]
  plw fullstack-state <root> <execution-binding.json> <proof.json> <fullstack-spec.json> --current-revision REV [--geometry-impact FILE] [--ui-reference FILE] [--json]
      -> Binds one accepted runtime result to exact scenario identity; read-only and does not prove obligation coverage/postconditions/truth
  plw memory <subcommand> [args...]
  plw fiber <subcommand> [args...]
  plw <any hott_kernel mode> [args...]
"""

import json
import signal
import sys
from pathlib import Path
from typing import Callable, Dict, List, Tuple

# Automatically locate and resolve tools/ai_studio_tool directory
def _resolve_tool_root() -> Path:
    candidates = [
        Path(__file__).resolve().parent,
        Path.cwd() / "tools" / "ai_studio_tool",
        Path("/app/applet/tools/ai_studio_tool"),
    ]
    for c in candidates:
        if (c / "hott_kernel.py").is_file():
            return c
    return Path(__file__).resolve().parent

TOOL_ROOT = _resolve_tool_root()
if str(TOOL_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOL_ROOT))

# Import kernel functions
try:
    import hott_kernel
except ImportError as exc:
    print(f"[PLW Error] Unable to load hott_kernel from {TOOL_ROOT}: {exc}", file=sys.stderr)
    sys.exit(1)

# Load modular CLI domain handlers and re-export all symbols for compatibility
try:
    from core.cli.help_text import PLW_CLI_HELP_TEXT
    from core.portable_agent import build_version as portable_build_version
    from core.cli.common import (
        _resolve_truth_scope,
        _root_flag,
        _cli_error,
        _PlwArgumentParser,
        _normalize_output_json_argv,
        _parse_cli_args,
        _load_receipt_arg,
        _receipt_arg_error,
        _validate_task_receipt,
        _check_receipt_arg,
        _receipt_next_lines,
        _parse_target_task_args,
        _print_portable_result,
        _print_chain_result,
    )
    from core.cli.analysis_cmds import (
        _format_context_output,
        _format_kan_output,
        _format_check_output,
        _format_steer_output,
        cmd_context,
        cmd_transitions,
        cmd_kan,
        cmd_check,
        cmd_steer,
    )
    from core.cli.topology_cmds import (
        cmd_simplify,
        cmd_angular_anchors,
        cmd_topology,
        cmd_importers,
        cmd_mermaid,
    )
    from core.cli.calibration_cmds import cmd_calibrate
    from core.cli.ast_cmds import (
        _resolve_ast_positionals,
        cmd_ast,
    )
    from core.cli.agent_cmds import (
        cmd_resolve_target,
        cmd_evidence_needs,
        cmd_capability_match,
        cmd_operation_plan,
        cmd_candidate,
        cmd_doctor,
        cmd_capability,
        cmd_skill,
        cmd_chain,
        cmd_agent,
        cmd_semantic,
    )
    from core.cli.memory_cmds import (
        _format_command_output,
        cmd_compact_output,
        cmd_recover_output,
        cmd_attest_runtime,
        cmd_lineage,
        cmd_output_telemetry,
        cmd_transition_memory,
        cmd_transition_model,
        cmd_q_values,
        cmd_reconcile_outcomes,
        cmd_accountability_chain,
        cmd_accountability,
    )
    from core.cli.action_cmds import (
        _bundle_schema_diff,
        cmd_action_lease,
        cmd_action_outcome,
        cmd_action_adapter,
    )
    from core.cli.ui_cmds import (
        _parse_ui_reference_args,
        _apply_ui_reference_cache_mode,
        _resolve_geometry_query_positionals,
        _load_ui_reference_inputs,
        _parse_ui_map_args,
        _build_practical_ui_map,
        cmd_ui_map,
        cmd_ui_inspect,
        cmd_ui_scenarios,
        cmd_ui_diff,
        cmd_ui_hunt,
        cmd_ui_diagnose,
        cmd_ui_reproduce,
        cmd_ui_probe_plan,
        cmd_ui_isolate,
        cmd_ui_fix_plan,
        cmd_ui_verify_fix,
        cmd_ui_capture_script,
        cmd_ui_static,
        cmd_ui,
        cmd_ui_reference,
        cmd_runtime_ui_reference,
        _geometric_impact_parser,
        _geometric_impact_parsed,
        _parse_geometric_impact_args,
        cmd_geometric_impact,
    )
    from core.cli.validation_cmds import (
        _parse_validation_plan_args,
        cmd_validation_plan,
        _parse_validation_evidence_args,
        cmd_validation_evidence,
        _parse_validation_coverage_args,
        cmd_validation_coverage,
        _parse_validation_request_args,
        cmd_validation_request,
        _parse_validation_authorization_args,
        cmd_validation_authorization,
        cmd_validation_lease,
        _validation_boundary_parser,
        _add_validation_binding_options,
        _parse_validation_state_args,
        cmd_validation_attempt,
        cmd_validation_dispatch,
        cmd_validation_runtime,
        cmd_validation_result,
        cmd_validation_scenario_bind,
        cmd_postcondition_proof,
        cmd_fullstack_state,
    )
    from core.cli.umbrella_cmds import (
        cmd_lease,
        cmd_proof,
        cmd_ledger,
    )
except ImportError as exc:
    print(f"[PLW Error] Unable to load modular CLI layer: {exc}", file=sys.stderr)
    sys.exit(1)


def _cmd_describe(args: List[str]) -> int:
    return cmd_semantic(["describe"] + args)


def _build_cli_dispatch() -> Dict[str, Callable[[List[str]], int]]:
    routes: List[Tuple[Tuple[str, ...], Callable[[List[str]], int]]] = [
        (("doctor",), cmd_doctor),
        (("ast", "codesearch", "tree-sitter", "tree_sitter"), cmd_ast),
        (("agent",), cmd_agent),
        (("chain", "task-chain", "task_chain", "pipeline"), cmd_chain),
        (("capability", "capabilities"), cmd_capability),
        (("skill", "skills"), cmd_skill),
        (("importers",), cmd_importers),
        (("topology", "codebase-topology", "codebase_topology", "import-graph", "import_graph"), cmd_topology),
        (("mermaid", "mermaid-graph", "mermaid_graph", "diagram"), cmd_mermaid),
        (("resolve-target", "resolve_target", "target-resolve", "target_resolve"), cmd_resolve_target),
        (("evidence-needs", "evidence_needs", "evidence-need", "evidence_need"), cmd_evidence_needs),
        (("capability-match", "capability_match"), cmd_capability_match),
        (("operation-plan", "operation_plan"), cmd_operation_plan),
        (("candidate",), cmd_candidate),
        (("semantic", "semantics", "affordance"), cmd_semantic),
        (("describe",), _cmd_describe),
        (("lease",), cmd_lease),
        (("proof",), cmd_proof),
        (("ledger",), cmd_ledger),
        (("context", "pack"), cmd_context),
        (("transitions", "transition", "proof-transitions", "proof_transitions"), cmd_transitions),
        (("kan",), cmd_kan),
        (("check",), cmd_check),
        (("calibrate", "calibration", "calibrations"), cmd_calibrate),
        (("steer",), cmd_steer),
        (("compact-output", "compact_output", "observe-output", "observe_output"), cmd_compact_output),
        (("recover-output", "recover_output"), cmd_recover_output),
        (("attest-runtime", "attest_runtime", "runtime-attest", "runtime_attest"), cmd_attest_runtime),
        (("output-telemetry", "output_telemetry", "command-telemetry", "command_telemetry"), cmd_output_telemetry),
        (("transition-memory", "transition_memory", "outcome-memory", "outcome_memory"), cmd_transition_memory),
        (("transition-model", "transition_model", "state-transition-model", "state_transition_model"), cmd_transition_model),
        (("q-values", "q_values", "q-value", "q_value", "policy-values", "policy_values"), cmd_q_values),
        (("reconcile-outcomes", "reconcile_outcomes", "delayed-cost", "delayed_cost"), cmd_reconcile_outcomes),
        (("simplify", "self-simplify", "self_simplify"), cmd_simplify),
        (("lineage", "decision-lineage", "decision_lineage"), cmd_lineage),
        (("accountability-chain", "accountability_chain", "workflow-audit-chain", "workflow_audit_chain"), cmd_accountability_chain),
        (("accountability", "context-accountability", "context_accountability", "audit-context", "audit_context"), cmd_accountability),
        (("action-lease", "action_lease", "execution-lease", "execution_lease"), cmd_action_lease),
        (("action-outcome", "action_outcome", "executor-outcome", "executor_outcome"), cmd_action_outcome),
        (("action-adapter", "action_adapter", "executor-adapter", "executor_adapter"), cmd_action_adapter),
        (("angular-anchors", "angular_anchors", "angular-ownership", "angular_ownership"), cmd_angular_anchors),
        (("ui",), cmd_ui),
        (("ui-map", "ui_map"), cmd_ui_map),
        (("ui-static", "ui_static"), cmd_ui_static),
        (("ui-reference", "ui_reference", "geometry-reference", "geometry_reference"), cmd_ui_reference),
        (("runtime-ui-reference", "runtime_ui_reference", "runtime-geometry-reference", "runtime_geometry_reference"), cmd_runtime_ui_reference),
        (("geometric-impact", "geometric_impact", "ui-impact", "ui_impact"), cmd_geometric_impact),
        (("validation-plan", "validation_plan", "scenario-plan", "scenario_plan"), cmd_validation_plan),
        (("validation-evidence", "validation_evidence", "scenario-evidence", "scenario_evidence"), cmd_validation_evidence),
        (("validation-coverage", "validation_coverage", "proof-obligations", "proof_obligations"), cmd_validation_coverage),
        (("validation-request", "validation_request", "validation-handoff", "validation_handoff"), cmd_validation_request),
        (("validation-authorization", "validation_authorization", "validation-authorize", "validation_authorize"), cmd_validation_authorization),
        (("validation-attempt", "validation_attempt", "validator-attempt", "validator_attempt"), cmd_validation_attempt),
        (("validation-dispatch", "validation_dispatch", "validator-dispatch", "validator_dispatch"), cmd_validation_dispatch),
        (("validation-runtime", "validation_runtime", "validator-runtime", "validator_runtime"), cmd_validation_runtime),
        (("validation-result", "validation_result", "validation-evidence-acceptance", "validation_evidence_acceptance"), cmd_validation_result),
        (("validation-scenario-bind", "validation_scenario_bind", "execution-backed-evidence", "execution_backed_evidence"), cmd_validation_scenario_bind),
        (("postcondition-proof", "postcondition_proof", "prove-postcondition", "prove_postcondition"), cmd_postcondition_proof),
        (("fullstack-state", "fullstack_state", "full-stack-state", "full_stack_state"), cmd_fullstack_state),
        (("validation-lease", "validation_lease", "validator-lease", "validator_lease"), cmd_validation_lease),
    ]
    dispatch: Dict[str, Callable[[List[str]], int]] = {}
    for aliases, handler in routes:
        for alias in aliases:
            dispatch[alias] = handler
    return dispatch


_CLI_COMMAND_DISPATCH: Dict[str, Callable[[List[str]], int]] = _build_cli_dispatch()


def main() -> None:
    # Unix: when stdout is piped to `head` (or any reader that exits
    # early), die silently on SIGPIPE (exit 141) instead of raising
    # BrokenPipeError with a traceback at the print call / shutdown
    # flush. This covers every command that prints long output to a
    # pipe, not just `agent orient`. Guarded: SIGPIPE does not exist
    # on Windows.
    if hasattr(signal, "SIGPIPE"):
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    if len(sys.argv) >= 2 and sys.argv[1] in ("--version", "-V", "version"):
        options = sys.argv[2:]
        if options not in ([], ["--json"]):
            print("[PLW Error] version accepts only --json", file=sys.stderr)
            sys.exit(2)
        version = portable_build_version()
        if options == ["--json"]:
            print(json.dumps({"schema_version": "plw-version-v1", "version": version}))
        else:
            print(f"plw {version}")
        sys.exit(0 if version != "unknown" else 1)
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help", "help"):
        print(PLW_CLI_HELP_TEXT)
        sys.exit(0)

    cmd = sys.argv[1].lower()
    sub_args = sys.argv[2:]

    handler = _CLI_COMMAND_DISPATCH.get(cmd)
    if handler is not None:
        sys.exit(handler(sub_args))

    # Standard passthrough to hott_kernel.main()
    # Rewriting sys.argv so hott_kernel sees original arguments
    sys.argv = [sys.argv[0]] + sys.argv[1:]
    is_help = any(arg in ("-h", "--help") for arg in sub_args)
    try:
        if is_help:
            import io
            from contextlib import redirect_stdout
            buf = io.StringIO()
            raised = False
            exit_code = None
            try:
                with redirect_stdout(buf):
                    hott_kernel.main()
            except SystemExit as se:
                raised = True
                exit_code = se.code
            sys.stdout.write(buf.getvalue().replace("python3 hott_kernel.py ", "plw "))
            if raised:
                sys.exit(exit_code)
            return
        hott_kernel.main()
    except SystemExit as se:
        sys.exit(se.code)
    except Exception as exc:
        print(f"[PLW Error] {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
