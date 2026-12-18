"""Portable agent orientation, task-chain, target resolution, candidate provenance, and semantic CLI handlers."""

import json
import os
import sys
from pathlib import Path
from typing import List

import hott_kernel
from core.candidate_provenance import run_candidate_provenance
from core.cli.common import (
    _PlwArgumentParser,
    _check_receipt_arg,
    _load_receipt_arg,
    _parse_cli_args,
    _parse_target_task_args,
    _print_chain_result,
    _print_portable_result,
    _receipt_arg_error,
    _receipt_next_lines,
)
from core.operation_plan import resolve_operation_plan
from core.portable_agent import (
    describe_capability as portable_describe_capability,
    doctor as portable_doctor,
    dynamic_context as portable_dynamic_context,
    list_capabilities as portable_list_capabilities,
    list_skills as portable_list_skills,
    orientation_surface as portable_orientation_surface,
    read_skill as portable_read_skill,
)
from core.semantic_affordance import describe_command, route_task_semantics

# Orient slim projection caps (review 0.2.60): the default --json answer is
# a summary an agent can afford in context; --full returns the old envelope.
_ORIENT_SLIM_LIST_CAP = 10
_ORIENT_SLIM_FINDING_CAP = 3
_ORIENT_SLIM_CANDIDATE_CAP = 8
_ORIENT_SLIM_ENGINE_EXAMPLES = 5
_ORIENT_SLIM_STRING_CAP = 2500


def _slim_cap_value(value, path, truncated):
    if isinstance(value, dict):
        return {k: _slim_cap_value(v, f"{path}.{k}" if path else k, truncated)
                for k, v in value.items()}
    if isinstance(value, list):
        if len(value) > _ORIENT_SLIM_LIST_CAP:
            truncated[path] = {"total": len(value), "shown": _ORIENT_SLIM_LIST_CAP}
            value = value[:_ORIENT_SLIM_LIST_CAP]
        return [_slim_cap_value(v, f"{path}[]", truncated) for v in value]
    if isinstance(value, str) and len(value) > _ORIENT_SLIM_STRING_CAP:
        truncated[path] = {"total_chars": len(value), "shown_chars": _ORIENT_SLIM_STRING_CAP}
        return value[:_ORIENT_SLIM_STRING_CAP]
    return value


def _slim_orient_result(result):
    """Default orient --json projection: counts + capped top examples.

    The full envelope (engine symbol dump included) stays available via
    --full, byte-for-byte the pre-slim shape. Receipt/next are carried
    verbatim, so the receipt chain reads the slim answer unchanged.
    """
    if not isinstance(result, dict) or result.get("error"):
        return result
    truncated = {}
    # Engine dump first, before the generic capper: counts must be the
    # true totals, not the generic cap. Lists become count + examples;
    # coverage/scalars stay.
    import copy
    out = copy.deepcopy(result)
    engine = ((out.get("target_orientation") or {}).get("engine") or {})
    if isinstance(engine, dict):
        for key in ("symbol_edges", "symbol_nodes", "engine_file_edges"):
            rows = engine.get(key)
            if isinstance(rows, list):
                engine[key] = {
                    "count": len(rows),
                    "examples": rows[:_ORIENT_SLIM_ENGINE_EXAMPLES],
                    "truncated": len(rows) > _ORIENT_SLIM_ENGINE_EXAMPLES,
                }
                if len(rows) > _ORIENT_SLIM_ENGINE_EXAMPLES:
                    truncated[f"target_orientation.engine.{key}"] = {
                        "total": len(rows), "shown": _ORIENT_SLIM_ENGINE_EXAMPLES}
    fp = out.get("finding_projection") or {}
    if isinstance(fp.get("selected"), list) and len(fp["selected"]) > _ORIENT_SLIM_FINDING_CAP:
        truncated["finding_projection.selected"] = {
            "total": len(fp["selected"]), "shown": _ORIENT_SLIM_FINDING_CAP}
        fp["selected"] = fp["selected"][:_ORIENT_SLIM_FINDING_CAP]
        fp["shown"] = _ORIENT_SLIM_FINDING_CAP
    res = out.get("target_resolution") or {}
    if isinstance(res.get("candidate_targets"), list) and len(res["candidate_targets"]) > _ORIENT_SLIM_CANDIDATE_CAP:
        truncated["target_resolution.candidate_targets"] = {
            "total": len(res["candidate_targets"]), "shown": _ORIENT_SLIM_CANDIDATE_CAP}
        res["candidate_targets"] = res["candidate_targets"][:_ORIENT_SLIM_CANDIDATE_CAP]
    out = _slim_cap_value(out, "", truncated)
    out["schema_version"] = "4.3.0-agent-work"
    out["orient_projection"] = {
        "level": "slim_default",
        "definition": (
            "Counts plus capped top examples; sections named in "
            "truncated_sections were capped, not absent. The full envelope "
            "is opt-in via --full. Receipt and next are verbatim."
        ),
        "full_envelope_flag": "--full",
        "truncated_sections": truncated,
    }
    return out


def cmd_resolve_target(args: List[str]) -> int:
    """Resolve task-relevant graph nodes before capability selection."""
    opts = _parse_target_task_args(args, "plw resolve-target")
    rc = _check_receipt_arg(
        opts.receipt, "resolve-target", opts.task, opts.root,
        as_json=opts.as_json, strict_chain=opts.strict_chain,
    )
    if rc is not None:
        return rc
    result = hott_kernel.kernel_resolve_target(
        opts.root, opts.task, target_files=opts.target or None,
        top_n=opts.top, neighborhood_limit=opts.neighbors,
    )
    result = hott_kernel._attach_task_receipt(result, "resolve-target", opts.task, opts.root)
    res_state = (result.get("target_resolution") or {}).get("resolution", {}).get("state")
    selected = list((result.get("target_resolution") or {}).get("resolution", {}).get("selected_targets", []) or [])
    if res_state in ("RESOLVED", "MULTI_TARGET_RESOLVED") and selected:
        shortcut = {
            "command": "plw work",
            "args": [opts.task, opts.root, "--target", ",".join(selected)],
            "description": "Unified context, target briefs, analysis summary, and proof gate for resolved target(s) (entry stage; no receipt needed)",
        }
        result["recommended_shortcut"] = shortcut
        if isinstance(result.get("next"), dict):
            result["next"]["recommended_shortcut"] = {
                "command": shortcut["command"],
                "args": shortcut["args"],
            }
    code = 0 if not result.get("error") else 3
    if opts.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print("# [PLW Target Resolution]")
        print("# Authority: retrieval + graph-grounded structural relevance only")
        if result.get("error"):
            print("# Error: " + str(result.get("error")))
        else:
            resolution = (result.get("target_resolution") or {}).get("resolution", {})
            print("# State: " + str(resolution.get("state")))
            print("# Selected: " + ", ".join(resolution.get("selected_targets", []) or []))
            print("# Next: derive unknown/evidence needs; do not select capability from task wording alone.")
            if result.get("recommended_shortcut"):
                sc = result["recommended_shortcut"]
                print("# Recommended shortcut: %s %s" % (sc["command"], " ".join(sc["args"])))
            for line in _receipt_next_lines(result):
                print(line)
    return code


def cmd_evidence_needs(args: List[str]) -> int:
    """Derive known/unknown/evidence-needed after target grounding."""
    opts = _parse_target_task_args(args, "plw evidence-needs")
    rc = _check_receipt_arg(
        opts.receipt, "evidence-needs", opts.task, opts.root,
        as_json=opts.as_json, strict_chain=opts.strict_chain,
    )
    if rc is not None:
        return rc
    result = hott_kernel.kernel_evidence_needs(
        opts.root, opts.task, target_files=opts.target or None,
        top_n=opts.top, neighborhood_limit=opts.neighbors,
    )
    result = hott_kernel._attach_task_receipt(result, "evidence-needs", opts.task, opts.root)
    code = 0 if not result.get("error") else 3
    if opts.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print("# [PLW Evidence-Need Derivation]")
        print("# Authority: target-grounded gap derivation only; no capability selected")
        if result.get("error"):
            print("# Error: " + str(result.get("error")))
        else:
            deriv = result.get("evidence_need_derivation", {}) or {}
            print("# Stage: " + str(deriv.get("stage")))
            for row in deriv.get("evidence_needed", [])[:8]:
                print("# Need: " + str(row.get("need")))
            print("# Next: match unsatisfied evidence needs to capability contracts in a separate stage.")
            for line in _receipt_next_lines(result):
                print(line)
    return code


def cmd_capability_match(args: List[str]) -> int:
    """Match target-grounded evidence classes to PLW capability contracts."""
    opts = _parse_target_task_args(args, "plw capability-match")
    rc = _check_receipt_arg(
        opts.receipt, "capability-match", opts.task, opts.root,
        as_json=opts.as_json, strict_chain=opts.strict_chain,
    )
    if rc is not None:
        return rc
    result = hott_kernel.kernel_capability_match(
        opts.root, opts.task, target_files=opts.target or None,
        top_n=opts.top, neighborhood_limit=opts.neighbors,
    )
    result = hott_kernel._attach_task_receipt(result, "capability-match", opts.task, opts.root)
    code = 0 if not result.get("error") else 3
    if opts.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print("# [PLW Evidence-Driven Capability Matching]")
        print("# Authority: candidate projection only; agent chooses; no capability executed")
        if result.get("error"):
            print("# Error: " + str(result.get("error")))
        else:
            selection = result.get("capability_selection", {}) or {}
            print("# Stage: " + str(selection.get("stage")))
            for row in selection.get("candidate_capabilities", [])[:8]:
                print("# Candidate: %s | covers=%s | aggregate=%s" % (
                    row.get("capability"),
                    ",".join(row.get("covers_evidence_classes", []) or []),
                    row.get("aggregate_score"),
                ))
            print("# Uncovered needs: " + str(len(selection.get("uncovered_needs", []) or [])))
            print("# Next: agent inspects information gain and exact skill paths before choosing any call.")
            for line in _receipt_next_lines(result):
                print(line)
    return code


def cmd_operation_plan(args: List[str]) -> int:
    """Resolve a declarative operation plan without invoking the operation."""
    parser = _PlwArgumentParser(prog="plw operation-plan")
    parser.add_argument("first", nargs="?", default=None)
    parser.add_argument("second", nargs="?", default=None)
    parser.add_argument("third", nargs="?", default=None)
    parser.add_argument("--root", default=None, dest="root_flag")
    parser.add_argument("--task", default=None, dest="task_flag")
    parser.add_argument("--capability", default="candidate")
    parser.add_argument("--operation-id", default="candidate.select.v1", dest="operation_id")
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    pos = [x for x in (opts.first, opts.second, opts.third) if x is not None]
    if pos and pos[0] == "resolve":
        pos = pos[1:]
    if not pos and opts.task_flag is None:
        parser.error("the following arguments are required: plan (or <root> <task>)")
    synthesized_plan = None
    if opts.task_flag is not None:
        root_val = opts.root_flag or (pos[0] if pos else ".")
        synthesized_plan = {
            "schema_version": "plw-operation-plan-v1",
            "capability": opts.capability,
            "operation_id": opts.operation_id,
            "inputs": {"task": opts.task_flag, "root": root_val},
        }
    elif len(pos) == 2 and (os.path.isdir(pos[0]) or os.path.isdir(pos[1])):
        root_val, task_val = (pos[0], pos[1]) if os.path.isdir(pos[0]) else (pos[1], pos[0])
        root_val = opts.root_flag or root_val
        synthesized_plan = {
            "schema_version": "plw-operation-plan-v1",
            "capability": opts.capability,
            "operation_id": opts.operation_id,
            "inputs": {"task": task_val, "root": root_val},
        }
    plan_arg = pos[0] if pos else ""
    try:
        if synthesized_plan is not None:
            plan = synthesized_plan
        elif plan_arg == "-":
            raw = sys.stdin.read()
            plan = json.loads(raw)
        elif plan_arg.lstrip().startswith("{"):
            plan = json.loads(plan_arg)
        else:
            raw = Path(plan_arg).read_text(encoding="utf-8")
            plan = json.loads(raw)
        if not isinstance(plan, dict):
            raise ValueError("operation plan must be a JSON object")
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        result = {
            "schema_version": "plw-operation-plan-cli-error-v1",
            "error": "PLAN_DOCUMENT_UNREADABLE_OR_INVALID",
            "detail": str(exc),
            "authority": {
                "invocation_authorized": False,
                "executes_operation": False,
                "commits_truth": False,
            },
        }
        if opts.as_json:
            print(json.dumps(result, indent=2, ensure_ascii=True))
        else:
            print("# [PLW Operation Plan]")
            print("# Error: " + result["error"])
            print("# Detail: " + result["detail"])
        return 2
    result = resolve_operation_plan(plan)
    if opts.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=True))
    else:
        print("# [PLW Operation Plan]")
        print("# Status: " + str(result.get("status")))
        print("# Reason: " + str(result.get("reason")))
        print("# Operation: " + str(result.get("resolved_operation_id") or "-"))
        print("# Compiled argv: " + json.dumps(result.get("compiled_argv"), ensure_ascii=False))
        print("# Authority: preflight only; no invocation, execution, mutation, correctness, evidence acceptance, or truth authority")
    return 0


def cmd_candidate(args: List[str]) -> int:
    """Select a discovery candidate and optionally match its internal contract."""
    parser = _PlwArgumentParser(prog="plw candidate")
    parser.add_argument("operation", choices=("select", "list", "capability-match", "match"))
    parser.add_argument("task", nargs="?", default=None)
    parser.add_argument("root", nargs="?", default=".")
    parser.add_argument("--task", default=None, dest="task_flag")
    parser.add_argument("--root", default=None, dest="root_flag")
    parser.add_argument("--receipt", default=None)
    parser.add_argument("--strict-chain", action="store_true", dest="strict_chain")
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    if opts.operation == "list":
        opts.operation = "select"
    elif opts.operation == "match":
        opts.operation = "capability-match"
    if opts.task_flag is not None:
        if opts.task is not None and opts.root == "." and opts.root_flag is None:
            opts.root = opts.task
        opts.task = opts.task_flag
    elif opts.root != "." and opts.root_flag is None and opts.task is not None:
        if os.path.isdir(opts.task) and not os.path.isdir(opts.root):
            opts.root, opts.task = opts.task, opts.root
    opts.root = opts.root_flag if opts.root_flag is not None else opts.root
    if opts.task is None:
        parser.error("the following arguments are required: task")
    stage = "candidate-select" if opts.operation == "select" else "candidate-capability-match"
    rc = _check_receipt_arg(
        opts.receipt, stage, opts.task, opts.root,
        as_json=opts.as_json, strict_chain=opts.strict_chain,
    )
    if rc is not None:
        return rc
    result = run_candidate_provenance(
        opts.root,
        opts.task,
        include_capability_match=opts.operation == "capability-match",
    )
    result = hott_kernel._attach_task_receipt(result, stage, opts.task, opts.root)
    if opts.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        selection = result.get("candidate_selection", {}) or {}
        print("# [PLW Candidate Selection]")
        print("# Resolution: " + str(selection.get("resolution")))
        print("# Reason: " + str(selection.get("reason")))
        print("# Discovery snapshot: " + str(selection.get("discovery_snapshot_digest")))
        print("# Candidate set: " + str(selection.get("candidate_set_digest")))
        print("# Selected candidate: " + str(selection.get("selected_candidate_id") or "-"))
        print("# Symbol/path: %s | %s" % (
            selection.get("selected_symbol") or "-",
            selection.get("selected_source_path") or "-",
        ))
        if "candidate_capability_match" in result:
            route = result["candidate_capability_match"]
            print("# Capability match: " + str(route.get("status")))
            print("# Matched internal contract: " + str(route.get("matched_capability_id") or "-"))
        print("# Authority: selection/match only; no authorization, execution, mutation, correctness, or evidence acceptance")
        for line in _receipt_next_lines(result):
            print(line)
    return 0


def cmd_doctor(args: List[str]) -> int:
    """Verify standalone portable-agent readiness without touching target source."""
    parser = _PlwArgumentParser(
        prog="plw doctor",
        description="Readiness gate — run first on any target repo. Verifies the "
                    "portable interface, target root, embedded skills, calibration, "
                    "and tree-sitter engine without touching target source.",
        epilog="Read output: READY covers interface+root; 'Stable topology' is a "
               "separate source-support check. Doctor grants no authority. "
               "Next: map questions -> plw topology / plw ast; code-change "
               "tasks -> plw agent orient --task TASK. Example: plw doctor . --json",
    )
    parser.add_argument("root", nargs="?", default=".", help="target repo root (default: .)")
    parser.add_argument("--root", default=None, dest="root_flag", help="explicit root; wins over positional")
    parser.add_argument("--json", action="store_true", dest="as_json", help="machine-readable envelope")
    opts = _parse_cli_args(parser, args)
    opts.root = opts.root_flag if opts.root_flag is not None else opts.root
    result = portable_doctor(opts.root)
    return _print_portable_result(result, as_json=opts.as_json, title="PLW Doctor")


def cmd_capability(args: List[str]) -> int:
    """List or describe the embedded semantic capability registry."""
    parser = _PlwArgumentParser(prog="plw capability")
    parser.add_argument("operation", choices=("list", "describe"))
    parser.add_argument("value", nargs="?")
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    if opts.operation == "list":
        result = portable_list_capabilities()
    else:
        if not opts.value:
            parser.error("capability describe requires <command>")
        result = portable_describe_capability(opts.value)
    return _print_portable_result(result, as_json=opts.as_json, title="PLW Capability")


def cmd_skill(args: List[str]) -> int:
    """List or read exact version-aligned skill contracts bundled with PLW."""
    parser = _PlwArgumentParser(prog="plw skill")
    parser.add_argument("operation", choices=("list", "show"))
    parser.add_argument("value", nargs="?")
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    if opts.operation == "list":
        result = portable_list_skills()
    else:
        if not opts.value:
            parser.error("skill show requires <command-or-skill-path>")
        result = portable_read_skill(opts.value)
    return _print_portable_result(result, as_json=opts.as_json, title="PLW Skill")


def cmd_chain(args: List[str]) -> int:
    """Execute the full task-routing pipeline in a single process with HMAC receipt chaining."""
    parser = _PlwArgumentParser(prog="plw chain")
    parser.add_argument("task", nargs="?", default=None)
    parser.add_argument("root", nargs="?", default=".")
    parser.add_argument("--task", default=None, dest="task_flag")
    parser.add_argument("--root", default=None, dest="root_flag")
    parser.add_argument("--target", "--targets", "--target-file", "--target-files", "--file", action="append", default=[], dest="target")
    parser.add_argument("--top", type=int, default=8)
    parser.add_argument("--neighbors", type=int, default=8)
    parser.add_argument("--with-candidates", action="store_true", dest="with_candidates")
    parser.add_argument("--ui-selector", default=None)
    parser.add_argument("--goal", default="auto")
    parser.add_argument("--depth", default="auto")
    parser.add_argument("--frame-only", action="store_true", dest="frame_only")
    parser.add_argument("--full-engine", action="store_true")
    parser.add_argument("--full-engine-edges", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--receipt", default=None)
    opts = _parse_cli_args(parser, args)
    opts.target = [p.strip() for item in (opts.target or []) for p in str(item).split(",") if p.strip()]
    if opts.task_flag is not None:
        if opts.task is not None and opts.root == "." and opts.root_flag is None:
            opts.root = opts.task
        opts.task = opts.task_flag
    elif opts.root != "." and opts.root_flag is None and opts.task is not None:
        if os.path.isdir(opts.task) and not os.path.isdir(opts.root):
            opts.root, opts.task = opts.task, opts.root
    elif opts.target and opts.task is not None and opts.root == "." and opts.root_flag is None and os.path.isdir(opts.task):
        opts.root = opts.task
        opts.task = None
    opts.root = opts.root_flag if opts.root_flag is not None else opts.root
    if not opts.task and opts.target:
        opts.task = " ".join(opts.target)
    if not opts.task:
        parser.error("the following arguments are required: task")
    if opts.receipt is not None:
        return _receipt_arg_error(
            "plw chain starts from entry stage orient and takes no incoming receipt",
            code="receipt_not_accepted",
            as_json=opts.as_json,
        )
    result = hott_kernel.kernel_task_chain(
        scan_root=opts.root,
        task=opts.task,
        target_files=opts.target or None,
        top_n=opts.top,
        neighborhood_limit=opts.neighbors,
        include_candidates=opts.with_candidates,
        goal=opts.goal,
        depth=opts.depth,
        ui_selector=opts.ui_selector,
        full_engine=opts.full_engine,
        full_engine_edges=opts.full_engine_edges,
        frame_only=opts.frame_only,
    )
    return _print_chain_result(result, as_json=opts.as_json)


def cmd_agent(args: List[str]) -> int:
    """Official target-first portable-agent orientation and pipeline chain entrypoint."""
    parser = _PlwArgumentParser(
        prog="plw agent",
        description="Code-change task entrypoint (after plw doctor). "
                    "'orient' grounds the task in the graph and issues the first "
                    "receipt; 'chain' runs orient -> resolve-target -> "
                    "evidence-needs -> capability-match in one process. "
                    "Orientation only: no execution or mutation authority.",
        epilog="Example: plw agent orient . --task \"fix login redirect\" --json. "
               "Orient --json is slim by default (counts + capped examples, "
               "truncated_sections declared; receipt verbatim); --full returns "
               "the full envelope including the engine symbol dump. "
               "Read target_resolution before specialized commands; ambiguity "
               "blocks routing — narrow with --target FILE. Entry stages take "
               "no --receipt; later stages read it and name the next command.",
    )
    parser.add_argument("operation", choices=("orient", "chain"), help="orient = first stage only; chain = full pipeline")
    parser.add_argument("root", nargs="?", default=".", help="target repo root (default: .)")
    parser.add_argument("task_pos", nargs="?", default=None, help="task text (or use --task)")
    parser.add_argument("--root", default=None, dest="root_flag", help="explicit root; wins over positional")
    parser.add_argument("--task", default=None, help="task description")
    parser.add_argument("--target", action="append", default=[], help="known target file (repeatable)")
    parser.add_argument("--top", type=int, default=8)
    parser.add_argument("--neighbors", type=int, default=8)
    parser.add_argument("--with-candidates", action="store_true", dest="with_candidates")
    parser.add_argument("--ui-selector", default=None)
    parser.add_argument("--goal", default="auto")
    parser.add_argument("--depth", default="auto")
    parser.add_argument("--frame-only", action="store_true", dest="frame_only")
    parser.add_argument("--full-engine", action="store_true")
    parser.add_argument("--full-engine-edges", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--full", action="store_true", dest="full",
                        help="orient --json: full envelope instead of slim default")
    parser.add_argument("--receipt", default=None)
    opts = _parse_cli_args(parser, args)
    if opts.task is None:
        if opts.task_pos is not None:
            if opts.root_flag is None and not os.path.isdir(opts.root) and os.path.isdir(opts.task_pos):
                opts.task, opts.root = opts.root, opts.task_pos
            else:
                opts.task = opts.task_pos
        elif opts.root != "." and opts.root_flag is None and not os.path.isdir(opts.root):
            opts.task, opts.root = opts.root, "."
    if not opts.task:
        parser.error("the following arguments are required: --task")
    opts.root = opts.root_flag if opts.root_flag is not None else opts.root
    opts.target = [p.strip() for item in (opts.target or []) for p in str(item).split(",") if p.strip()]
    if opts.receipt is not None:
        return _receipt_arg_error(
            f"agent {opts.operation} is an entry stage and takes no receipt; it issues the first receipt",
            code="receipt_not_accepted", as_json=opts.as_json)
    if opts.operation == "chain":
        result = hott_kernel.kernel_task_chain(
            scan_root=opts.root,
            task=opts.task,
            target_files=opts.target or None,
            top_n=opts.top,
            neighborhood_limit=opts.neighbors,
            include_candidates=opts.with_candidates,
            goal=opts.goal,
            depth=opts.depth,
            ui_selector=opts.ui_selector,
            full_engine=opts.full_engine,
            full_engine_edges=opts.full_engine_edges,
            frame_only=opts.frame_only,
        )
        return _print_chain_result(result, as_json=opts.as_json)
    result = hott_kernel.kernel_work(
        scan_root=opts.root,
        task=opts.task,
        target_files=opts.target or None,
        goal=opts.goal,
        depth=opts.depth,
        ui_selector=opts.ui_selector,
        full_engine=opts.full_engine,
        full_engine_edges=opts.full_engine_edges,
        frame_only=opts.frame_only,
    )
    support = (portable_doctor(opts.root).get("target_support", {}) or {})
    if isinstance(result, dict):
        result = dict(result)
        result["portable_agent_surface"] = portable_orientation_surface()
        result["target_support"] = support
        result["dynamic_context"] = portable_dynamic_context(opts.root)
        reason = str(support.get("reason") or "")
        if support.get("topology_ready"):
            portable_state = "TARGET_TOPOLOGY_READY"
        elif reason == "NO_STABLE_TOPOLOGY_SOURCE_FILES":
            portable_state = "TARGET_TOPOLOGY_LANGUAGE_UNSUPPORTED"
        else:
            portable_state = "TARGET_TOPOLOGY_UNAVAILABLE"
        result["portable_agent_state"] = portable_state
        result["portable_agent_reason"] = reason
    result = hott_kernel._attach_task_receipt(result, "orient", opts.task, opts.root)
    code = 0 if isinstance(result, dict) and not result.get("error") else 3
    if opts.as_json:
        shown = result if opts.full else _slim_orient_result(result)
        print(json.dumps(shown, indent=2, ensure_ascii=False))
    else:
        print("# [PLW Agent Orient]")
        if isinstance(result, dict) and result.get("error"):
            print("# Error: " + str(result.get("error")))
        else:
            frame = (result.get("agent_decision_frame", {}) or {}) if isinstance(result, dict) else {}
            target = (frame.get("target", {}) or {})
            handoff = (result.get("skill_handoff", {}) or {}) if isinstance(result, dict) else {}
            print("# Portable topology state: " + str(result.get("portable_agent_state", "unknown")))
            print("# Topology support reason: " + str(result.get("portable_agent_reason", "unknown")))
            ctx = result.get("dynamic_context", {}) or {}
            print("# Dynamic context: " + str(ctx.get("context", "unknown")))
            print("# Context reason: " + str(ctx.get("reason", "unknown")))
            sq = ctx.get("structural_query", {}) or {}
            if sq.get("route"):
                print("# Structural route: " + str(sq["route"]))
            print("# Target state: " + str(target.get("state", "unknown")))
            answer = (frame.get("engine_answer", {}) or {})
            if answer.get("symbols") or answer.get("calls"):
                parts = []
                for s in (answer.get("symbols") or [])[:4]:
                    parts.append("%s defined %s:%s" % (s.get("symbol"), s.get("file"), s.get("line")))
                for c in (answer.get("calls") or [])[:4]:
                    caller = c.get("caller") or {}
                    parts.append("%s:%s calls %s" % (caller.get("file"), caller.get("line"), c.get("callee")))
                print("# Engine answer: " + "; ".join(parts) + " (detail: target_orientation.engine)")
            ui_handoff = result.get("ui_source_handoff", {}) or {}
            if ui_handoff.get("status") != "NOT_APPLICABLE":
                print("# UI source handoff: " + str(ui_handoff.get("status", "unknown")))
                if ui_handoff.get("source_target_hint"):
                    print("# UI source target hint: " + str(ui_handoff["source_target_hint"]["component_file"]))
            print("# Action readiness: " + str(frame.get("action_readiness", "unknown")))
            print("# Skill handoff: " + str(handoff.get("skill_path", "-")))
            print("# Authority: orientation only; no runtime execution or source mutation granted")
            for line in _receipt_next_lines(result):
                print(line)
    return code


def cmd_semantic(args: List[str]) -> int:
    """Read-only predictive semantics for agents unfamiliar with PLW vocabulary."""
    parser = _PlwArgumentParser(prog="plw semantic")
    parser.add_argument("operation", nargs="?", default=None)
    parser.add_argument("value", nargs="?", default=None)
    parser.add_argument("extra", nargs="?", default=None)
    parser.add_argument("extra2", nargs="?", default=None)
    parser.add_argument("--root", default=None, dest="root_flag")
    parser.add_argument("--goal", default="auto")
    parser.add_argument("--receipt", default=None)
    parser.add_argument("--strict-chain", action="store_true", dest="strict_chain")
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    if opts.operation not in ("describe", "route"):
        if opts.operation is not None and os.path.isdir(opts.operation):
            if opts.root_flag is None:
                opts.root_flag = opts.operation
            if opts.value is not None:
                opts.operation = "route"
            else:
                opts.operation = "describe"
                opts.value = "check"
        elif opts.operation is not None and opts.value is None:
            opts.value = opts.operation
            opts.operation = "describe"
        else:
            parser.error(f"argument operation: invalid choice: {opts.operation!r} (choose from 'describe', 'route')")
    from core.semantic_affordance import ALIAS_TO_CANONICAL, COMMAND_CONTRACTS, FIRST_CONTACT_HELP
    _plw_terms = set(COMMAND_CONTRACTS) | set(ALIAS_TO_CANONICAL) | set(FIRST_CONTACT_HELP)
    if opts.extra2 is not None and opts.extra is not None and opts.value is not None:
        if opts.operation == "describe" and (
            opts.value.lower() in _plw_terms or not os.path.isdir(opts.value)
        ) and not os.path.isdir(opts.extra):
            opts.value = f"{opts.value} {opts.extra}"
            opts.extra = opts.extra2
    if opts.extra is not None and opts.value is not None:
        val_is_dir = os.path.isdir(opts.value) and opts.value.lower() not in _plw_terms
        if val_is_dir and not os.path.isdir(opts.extra):
            if opts.root_flag is None:
                opts.root_flag = opts.value
            opts.value = opts.extra
        elif os.path.isdir(opts.extra) and opts.root_flag is None:
            opts.root_flag = opts.extra
        elif opts.operation == "describe" and not os.path.isdir(opts.extra):
            opts.value = f"{opts.value} {opts.extra}"
    if opts.value is None:
        if opts.operation == "describe":
            opts.value = "check"
        else:
            parser.error("the following arguments are required: value")
    inherited_root = opts.root_flag
    inherited_graph_sig = None
    if opts.operation == "describe":
        if opts.receipt is not None:
            return _receipt_arg_error(
                "semantic describe is not a pipeline stage and takes no receipt",
                code="receipt_not_accepted", as_json=opts.as_json)
    else:
        rc = _check_receipt_arg(
            opts.receipt, "semantic-route", opts.value, opts.root_flag,
            as_json=opts.as_json, strict_chain=opts.strict_chain,
        )
        if rc is not None:
            return rc
        if opts.receipt is not None:
            try:
                incoming = _load_receipt_arg(opts.receipt)
                if inherited_root is None and incoming.get("scan_root") is not None:
                    inherited_root = incoming.get("scan_root")
                if isinstance(incoming.get("graph_signature"), str):
                    inherited_graph_sig = incoming.get("graph_signature")
            except Exception:
                pass
    result = (
        describe_command(opts.value)
        if opts.operation == "describe"
        else route_task_semantics(opts.value, goal=opts.goal)
    )
    if opts.operation == "route" and result.get("route_found"):
        result = hott_kernel._attach_task_receipt(
            result,
            "semantic-route",
            opts.value,
            inherited_root,
            inherited_graph_signature=inherited_graph_sig,
        )
    code = 0 if result.get("known", result.get("route_found", False)) else 3
    if opts.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print("# [PLW Semantic Affordance]")
        print("# Authority: descriptive/documentation routing only")
        if opts.operation == "describe":
            print("# Command: " + str(result.get("command")))
            print("# Canonical: " + ", ".join(result.get("canonical_concepts", [])[:4]))
            gap = result.get("epistemic_gap", {}) or {}
            print("# Missing: " + str(gap.get("missing", result.get("error", "-"))))
            print("# Information gain: " + "; ".join(result.get("information_gain", [])[:4]))
            print("# Read before use: " + str(result.get("read_before_use", "-")))
            if result.get("alias_of"):
                print("# Alias of: " + str(result.get("alias_of")))
            if result.get("hint"):
                print("# Hint: " + str(result.get("hint")))
            if not result.get("known") and not result.get("hint") and result.get("available_commands"):
                print("# Available commands: " + ", ".join(result.get("available_commands", [])[:12]))
        else:
            print("# Capability: " + str(result.get("capability", "-")))
            print("# Skill: " + str(result.get("skill_path", "-")))
            print("# Canonical: " + ", ".join(result.get("canonical_concepts", [])[:4]))
            print("# Information gain: " + "; ".join(result.get("information_gain", [])[:4]))
            for line in _receipt_next_lines(result):
                print(line)
    return code
