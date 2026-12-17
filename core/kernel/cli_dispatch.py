"""HoTT Kernel CLI argument parsing, submode handlers, declarative dispatch table, and main()."""
from __future__ import annotations

import json
import os
import sys
from typing import Any, Callable, Dict, List, Optional

from core.kernel import runtime as _rt
from core.kernel.runtime import (
    CACHE_MODES,
    DEFAULT_BUDGET_TOKENS,
    DEFAULT_MAX_HOPS,
    MEMORY_RUNTIME_AVAILABLE,
    PUBLIC_KERNEL_MODES,
    REGISTRY_AVAILABLE,
    _MODE_HELP_USAGE,
    _bind_memory_scope_to_scan,
    _emit_cli_result,
    _kernel_error,
    _set_graph_cache_mode,
    configure_memory_runtime,
    get_available_analyzers,
    get_structural_analyzers,
    kernel_cache,
)
from core.kernel.inspection import (
    kernel_analyze,
    kernel_impact,
    kernel_outline,
    kernel_brief,
    kernel_cycle_break,
    kernel_establish,
    kernel_synthesize,
    kernel_steer,
)
from core.kernel.memory_ops import (
    kernel_memory_store,
    kernel_memory_get,
    kernel_memory_recall,
    kernel_memory_analyze,
    kernel_memory_stats,
    kernel_memory_associate,
    kernel_memory_consolidate,
    kernel_memory_steer,
    kernel_memory_establish,
    kernel_memory_drift,
    kernel_memory_consolidate_by_tag,
    kernel_memory_consolidate_auto,
    kernel_memory_unconsolidated_tags,
    kernel_memory_betti_breakdown,
    kernel_memory_compact,
    kernel_memory_bridge,
    kernel_memory_bridge_auto,
    kernel_memory_bridge_candidates,
    kernel_memory_kan,
    kernel_xanalyze,
    kernel_xsteer,
    kernel_xcontext,
    kernel_fiber,
    kernel_fiber_transport,
    kernel_fiber_list_archives,
)
from core.kernel.receipts import (
    _attach_task_receipt,
)
from core.kernel.context_pack import (
    kernel_context,
)
from core.kernel.work_policy import (
    kernel_work,
)

def _root_flag_from_argv(default: str) -> str:
    """--root DIR in sys.argv wins over the positional root (B1)."""
    for index, argument in enumerate(sys.argv):
        if argument == "--root" and index + 1 < len(sys.argv):
            return sys.argv[index + 1]
    return default


_KERNEL_MAIN_HELP = {
    "tool": "hott_kernel",
    "schema_version": "4.0.0-kernel",
    "global_options": {
        "cache_mode": "--cache-mode auto|refresh|off (or AI_STUDIO_GRAPH_CACHE)",
        "memory_project_root": "--memory-project-root PATH (or AI_STUDIO_PROJECT_ROOT)",
        "memory_scope": "--memory-scope NAME (or AI_STUDIO_MEMORY_SCOPE)",
        "memory_state_dir": "--memory-state-dir PATH (or AI_STUDIO_STATE_DIR)",
    },
    "usage": {
        "work": "python3 hott_kernel.py work <task> [root] [--root DIR] [--target file[,file]] [--goal auto|understand|change|architecture|performance|runtime|history] [--depth auto|quick|standard|deep] [--frame-only]",
        "analyze": "python3 hott_kernel.py analyze [root] [--root DIR] [--analyzers a,b] [--output full|summary|findings|graph]",
        "analyzers": "python3 hott_kernel.py analyzers",
        "cache": "python3 hott_kernel.py cache status|refresh|clear [root] [--root DIR]",
        "impact": "python3 hott_kernel.py impact <file> [root] [--root DIR] [--output full|summary]",
        "outline": "python3 hott_kernel.py outline <file> [root] [--root DIR]",
        "brief": "python3 hott_kernel.py brief <file> [root] [--root DIR] [--output full|summary]",
        "cycle_break": "python3 hott_kernel.py cycle-break [root] [--root DIR] [--target FILE] [--output full|summary]",
        "context": "python3 hott_kernel.py context <query> [root] [--root DIR] [--target file[,file]] [--budget-tokens 1200] [--max-hops 2] [--detail outline|source] [--output prompt|summary|full]",
        "establish": "python3 hott_kernel.py establish [root] [--root DIR] [--baseline path]",
        "synthesize": "python3 hott_kernel.py synthesize [root] [--root DIR] [--output full|summary]",
        "steer": "python3 hott_kernel.py steer [root] [--root DIR] [--output full|summary] [--baseline path]",
        "memory_store": "python3 hott_kernel.py memory_store <type> <content> [--source src] [--importance 0.5] [--tags t1,t2]",
        "memory_recall": "python3 hott_kernel.py memory_recall [query] [--type t] [--tags t1,t2] [--limit 20]",
        "memory_analyze": "python3 hott_kernel.py memory_analyze [--analyzers a,b] [--output full|summary] [--include-historical] [--include-provenance]",
        "memory_stats": "python3 hott_kernel.py memory_stats",
        "memory_associate": "python3 hott_kernel.py memory_associate <from_id> <to_id> <type> [--strength 0.7]",
        "memory_consolidate": "python3 hott_kernel.py memory_consolidate <id1,id2,...> --content '...' [--tags t1,t2]",
        "memory_steer": "python3 hott_kernel.py memory_steer [--output full|summary]",
        "memory_establish": "python3 hott_kernel.py memory_establish",
        "memory_drift": "python3 hott_kernel.py memory_drift",
        "memory_compact": "python3 hott_kernel.py memory compact [--consolidated|--all] [--type episodic] [--dry-run|--stats|--restore <id>|--restore-all]",
        "memory_bridge": "python3 hott_kernel.py memory bridge <from_id> <to_id> [type] [--strength 0.7] [--unsafe]",
        "memory_bridge_auto": "python3 hott_kernel.py memory bridge_auto [--min-shared-tags 1] [--type semantic] [--dry-run]",
        "memory_bridge_candidates": "python3 hott_kernel.py memory bridge_candidates [--min-shared-tags 1]",
        "memory_kan": "python3 hott_kernel.py memory kan <query> [--mode lan|ran|both] [--max-depth 2]",
        "fiber_init": "python3 hott_kernel.py fiber init <task> <focus>",
        "fiber_lift": "python3 hott_kernel.py fiber lift [--query q] [--type t] [--tags t1,t2] [--max 10]",
        "fiber_descend": "python3 hott_kernel.py fiber descend <memory_id> | --all [--reason r]",
        "fiber_status": "python3 hott_kernel.py fiber status",
        "fiber_section_start": "python3 hott_kernel.py fiber section_start <name> <narrative>",
        "fiber_section_add": "python3 hott_kernel.py fiber section_add <memory_id>",
        "fiber_section_status": "python3 hott_kernel.py fiber section_status",
        "fiber_switch": "python3 hott_kernel.py fiber switch <new_task> <new_focus>",
        "fiber_transport": "python3 hott_kernel.py fiber transport <source_fiber_id> <new_task> <new_focus> [--threshold 0.6] [--max 10] [--dry-run]",
        "fiber_list_archives": "python3 hott_kernel.py fiber list_archives",
        "xanalyze": "python3 hott_kernel.py xanalyze [root] [--root DIR] [--output summary|full] [--no-store] [--analyzers a,b]",
        "xsteer": "python3 hott_kernel.py xsteer [root] [--root DIR] [--output full|summary]",
        "xcontext": "python3 hott_kernel.py xcontext <file_path>",
    },
}


def _configure_cli_memory_runtime(argv: List[str]) -> None:
    runtime_options: Dict[str, Optional[str]] = {
        "project_root": None,
        "scope": None,
        "state_dir": None,
    }
    runtime_flags = {
        "--memory-project-root": "project_root",
        "--memory-scope": "scope",
        "--memory-state-dir": "state_dir",
    }
    for index, argument in enumerate(argv):
        option_name = runtime_flags.get(argument)
        if option_name is None:
            continue
        if index + 1 >= len(argv) or argv[index + 1].startswith("--"):
            _emit_cli_result(_kernel_error(
                "missing_memory_runtime_option",
                f"{argument} requires a non-empty value.",
                option=argument,
            ))
        runtime_options[option_name] = argv[index + 1]
    if any(value is not None for value in runtime_options.values()):
        if not MEMORY_RUNTIME_AVAILABLE:
            _emit_cli_result(_kernel_error(
                "memory_runtime_unavailable",
                "Memory runtime configuration is not available.",
            ))
        configure_memory_runtime(**runtime_options)
        if runtime_options["project_root"] is not None or runtime_options["scope"] is not None:
            _rt._set_memory_scope_explicit(True)


def _configure_cli_cache_mode(argv: List[str]) -> None:
    requested_cache_mode = _rt._ACTIVE_GRAPH_CACHE_MODE
    for index, argument in enumerate(argv):
        if argument == "--cache-mode":
            if index + 1 >= len(argv):
                _emit_cli_result(_kernel_error(
                    "missing_graph_cache_mode",
                    "--cache-mode requires auto, refresh, or off.",
                    supported_cache_modes=list(CACHE_MODES),
                ))
            requested_cache_mode = argv[index + 1]
    cache_mode_error = _set_graph_cache_mode(requested_cache_mode)
    if cache_mode_error:
        _emit_cli_result(cache_mode_error)


def _cli_positional_root(argv: List[str], idx: int = 2) -> str:
    root = argv[idx] if len(argv) > idx and not argv[idx].startswith("--") else "."
    return _root_flag_from_argv(root)


def _cli_flag_value(argv: List[str], *flags: str, default: Any = None) -> Any:
    value = default
    flag_set = set(flags)
    is_output_flag = "--output" in flag_set
    if is_output_flag:
        flag_set.add("--format")
    for i, arg in enumerate(argv):
        if arg in flag_set and i + 1 < len(argv):
            value = argv[i + 1]
        elif "=" in arg:
            flag_name, _, flag_val = arg.partition("=")
            if flag_name in flag_set:
                value = flag_val
    if is_output_flag and isinstance(value, str) and value.strip().lower() == "json":
        return "full"
    return value


def _cli_float_flag(argv: List[str], flag: str, default: float) -> float:
    raw = _cli_flag_value(argv, flag)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _cli_int_flag(argv: List[str], flag: str, default: int) -> int:
    raw = _cli_flag_value(argv, flag)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _cli_work(argv: List[str]) -> None:
    if len(argv) < 3 or argv[2].startswith("--"):
        _emit_cli_result(_kernel_error(
            "missing_work_task",
            "Usage: hott_kernel.py work <task> [root] [--target file[,file]] [--goal GOAL] [--depth DEPTH] [--frame-only]",
        ))
    task = argv[2]
    root = _cli_positional_root(argv, idx=3)
    targets: List[str] = []
    goal = "auto"
    depth = "auto"
    budget_tokens = DEFAULT_BUDGET_TOKENS
    max_hops = DEFAULT_MAX_HOPS
    detail = "source"
    max_findings = 24
    proactive_truth = True
    truth_scope = None
    ui_selector = None
    full_engine = False
    full_engine_edges = False
    frame_only = False
    receipt_arg = None
    parse_error = None
    for i, arg in enumerate(argv):
        if arg in ("--target", "--targets", "--target-file", "--target-files") and i + 1 < len(argv):
            targets.extend(value.strip() for value in argv[i + 1].split(",") if value.strip())
        elif arg == "--goal" and i + 1 < len(argv):
            goal = argv[i + 1]
        elif arg == "--depth" and i + 1 < len(argv):
            depth = argv[i + 1]
        elif arg in ("--frame-only", "--frame_only"):
            frame_only = True
        elif arg in ("--budget-tokens", "--budget_tokens", "--budget") and i + 1 < len(argv):
            try:
                budget_tokens = int(argv[i + 1])
            except ValueError:
                parse_error = _kernel_error(
                    "invalid_context_budget",
                    "--budget-tokens must be an integer.",
                    budget_tokens=argv[i + 1],
                )
        elif arg in ("--max-hops", "--max_hops") and i + 1 < len(argv):
            try:
                max_hops = int(argv[i + 1])
            except ValueError:
                parse_error = _kernel_error(
                    "invalid_context_hops",
                    "--max-hops must be an integer.",
                    max_hops=argv[i + 1],
                )
        elif arg == "--detail" and i + 1 < len(argv):
            detail = argv[i + 1]
        elif arg == "--max-findings" and i + 1 < len(argv):
            try:
                max_findings = int(argv[i + 1])
            except ValueError:
                parse_error = _kernel_error(
                    "invalid_work_finding_limit",
                    "--max-findings must be an integer.",
                    max_findings=argv[i + 1],
                )
        elif arg == "--truth-scope" and i + 1 < len(argv):
            truth_scope = argv[i + 1]
        elif arg == "--ui-selector" and i + 1 < len(argv):
            ui_selector = argv[i + 1]
        elif arg == "--no-proactive-truth":
            proactive_truth = False
        elif arg == "--full-engine":
            full_engine = True
        elif arg == "--full-engine-edges":
            full_engine_edges = True
        elif arg == "--receipt" and i + 1 < len(argv):
            receipt_arg = argv[i + 1]
    if receipt_arg is not None:
        _emit_cli_result(_kernel_error(
            "receipt_not_accepted",
            "plw work is an entry stage and takes no receipt; it issues the first receipt.",
        ))
    if parse_error:
        _emit_cli_result(parse_error)
    work_result = _rt._resolve_hook("kernel_work", kernel_work)(
        scan_root=root,
        task=task,
        target_files=targets or None,
        goal=goal,
        depth=depth,
        budget_tokens=budget_tokens,
        max_hops=max_hops,
        detail=detail,
        max_findings=max_findings,
        proactive_truth=proactive_truth,
        truth_scope=truth_scope,
        ui_selector=ui_selector,
        full_engine=full_engine,
        full_engine_edges=full_engine_edges,
        frame_only=frame_only,
    )
    _emit_cli_result(_attach_task_receipt(work_result, "work", task, root))


def _cli_analyze(argv: List[str]) -> None:
    root = _cli_positional_root(argv, idx=2)
    analyzers_raw = _cli_flag_value(argv, "--analyzers")
    analyzers = analyzers_raw.split(",") if analyzers_raw is not None else None
    include_perf = "--include-perf" in argv
    output_mode = _cli_flag_value(argv, "--output", default="full")
    if output_mode not in ("full", "summary", "findings", "graph"):
        _emit_cli_result(_kernel_error(
            "invalid_output_mode",
            f"Invalid output mode: {output_mode}",
            output_mode=output_mode,
            supported_output_modes=["full", "summary", "findings", "graph"],
        ))
    _emit_cli_result(_rt._resolve_hook("kernel_analyze", kernel_analyze)(root, analyzers, output_mode, include_perf=include_perf))


def _cli_analyzers(_argv: List[str]) -> None:
    if REGISTRY_AVAILABLE:
        all_names = get_available_analyzers()
        default_names = get_structural_analyzers()
        default_set = set(default_names)
        _emit_cli_result({
            "available_analyzers": all_names,
            "default_check_analyzers": default_names,
            "opt_in_analyzers": [name for name in all_names if name not in default_set],
        })
    else:
        _emit_cli_result(_kernel_error("registry_unavailable", "registry not available"))


def _cli_cache(argv: List[str]) -> None:
    if len(argv) < 3 or argv[2].startswith("--"):
        _emit_cli_result(_kernel_error(
            "missing_cache_action",
            "Usage: hott_kernel.py cache status|refresh|clear [root]",
            supported_actions=["status", "refresh", "clear"],
        ))
    action = argv[2]
    root = _cli_positional_root(argv, idx=3)
    _emit_cli_result(kernel_cache(action, root))


def _normalize_target_root_pair(argv: List[str]) -> tuple:
    target = argv[2]
    root = _cli_positional_root(argv, idx=3)
    if (
        len(argv) >= 4
        and not argv[3].startswith("--")
        and os.path.isdir(target)
        and not os.path.isdir(argv[3])
    ):
        root, target = target, argv[3]
    return root, target


def _cli_impact(argv: List[str]) -> None:
    if len(argv) < 3:
        _emit_cli_result(_kernel_error(
            "missing_argument",
            "Usage: hott_kernel.py impact <file> [root]",
        ))
    root, target = _normalize_target_root_pair(argv)
    output_mode = _cli_flag_value(argv, "--output", default="full")
    _emit_cli_result(kernel_impact(root, target, output_mode))


def _cli_outline(argv: List[str]) -> None:
    if len(argv) < 3:
        _emit_cli_result(_kernel_error(
            "missing_argument",
            "Usage: hott_kernel.py outline <file> [root]",
        ))
    root, target = _normalize_target_root_pair(argv)
    _emit_cli_result(kernel_outline(root, target))


def _cli_brief(argv: List[str]) -> None:
    if len(argv) < 3:
        _emit_cli_result(_kernel_error(
            "missing_argument",
            "Usage: hott_kernel.py brief <file> [root]",
        ))
    root, target = _normalize_target_root_pair(argv)
    output_mode = _cli_flag_value(argv, "--output", default="full")
    _emit_cli_result(kernel_brief(root, target, output_mode))


def _cli_cycle_break(argv: List[str]) -> None:
    target_file = _cli_flag_value(argv, "--target", "--target-file", "--file")
    output_mode = _cli_flag_value(argv, "--output", default="full")
    flag_root = _cli_flag_value(argv, "--root")
    pos_args: List[str] = []
    skip_next = False
    for idx in range(2, len(argv)):
        if skip_next:
            skip_next = False
            continue
        arg = argv[idx]
        if arg in ("--target", "--target-file", "--file", "--output", "--format", "--root", "--cache-mode"):
            skip_next = True
            continue
        if arg.startswith("-"):
            continue
        pos_args.append(arg)
    if flag_root:
        root = flag_root
        if target_file is None and pos_args:
            target_file = pos_args[0]
    elif len(pos_args) >= 2:
        p0, p1 = pos_args[0], pos_args[1]
        if os.path.isdir(p1) and not os.path.isdir(p0):
            root = p1
            if target_file is None:
                target_file = p0
        else:
            root = p0
            if target_file is None:
                target_file = p1
    elif len(pos_args) == 1:
        root = pos_args[0]
    else:
        root = "."
    _emit_cli_result(kernel_cycle_break(root, target_file, output_mode))


def _cli_context(argv: List[str]) -> None:
    if len(argv) < 3 or argv[2].startswith("--"):
        _emit_cli_result(_kernel_error(
            "missing_argument",
            "Usage: hott_kernel.py context <query> [root] [--target file[,file]] [--budget-tokens N] [--max-hops N] [--detail outline|source] [--truth-scope ID] [--no-proactive-truth] [--output prompt|summary|full]",
        ))
    root, query = _normalize_target_root_pair(argv)
    target_files: List[str] = []
    budget_tokens = DEFAULT_BUDGET_TOKENS
    max_hops = DEFAULT_MAX_HOPS
    detail = "source"
    output_mode = "prompt"
    proactive_truth = True
    truth_scope = None
    parse_error = None
    for i, arg in enumerate(argv):
        if arg in ("--target", "--targets", "--target-file", "--target-files") and i + 1 < len(argv):
            target_files.extend(
                value.strip()
                for value in argv[i + 1].split(",")
                if value.strip()
            )
        elif arg in ("--budget-tokens", "--budget_tokens") and i + 1 < len(argv):
            try:
                budget_tokens = int(argv[i + 1])
            except ValueError:
                parse_error = _kernel_error(
                    "invalid_context_budget",
                    "--budget-tokens must be an integer.",
                    budget_tokens=argv[i + 1],
                )
        elif arg in ("--max-hops", "--max_hops") and i + 1 < len(argv):
            try:
                max_hops = int(argv[i + 1])
            except ValueError:
                parse_error = _kernel_error(
                    "invalid_context_hops",
                    "--max-hops must be an integer.",
                    max_hops=argv[i + 1],
                )
        elif arg == "--detail" and i + 1 < len(argv):
            detail = argv[i + 1]
        elif arg == "--no-proactive-truth":
            proactive_truth = False
        elif arg == "--truth-scope" and i + 1 < len(argv):
            truth_scope = argv[i + 1]
        elif arg in ("--output", "--format") and i + 1 < len(argv):
            raw_out = argv[i + 1]
            output_mode = "full" if str(raw_out).strip().lower() == "json" else raw_out
        elif arg.startswith("--output=") or arg.startswith("--format="):
            raw_out = arg.split("=", 1)[1]
            output_mode = "full" if str(raw_out).strip().lower() == "json" else raw_out
    if parse_error:
        _emit_cli_result(parse_error)
    _emit_cli_result(kernel_context(
        root,
        query,
        target_files=target_files,
        budget_tokens=budget_tokens,
        max_hops=max_hops,
        detail=detail,
        output_mode=output_mode,
        proactive_truth=proactive_truth,
        truth_scope=truth_scope,
    ))


def _cli_establish(argv: List[str]) -> None:
    root = _cli_positional_root(argv, idx=2)
    baseline_path = _cli_flag_value(argv, "--baseline")
    _emit_cli_result(kernel_establish(root, baseline_path))


def _cli_synthesize(argv: List[str]) -> None:
    root = _cli_positional_root(argv, idx=2)
    output_mode = _cli_flag_value(argv, "--output", default="full")
    _emit_cli_result(kernel_synthesize(root, output_mode))


def _cli_steer(argv: List[str]) -> None:
    root = _cli_positional_root(argv, idx=2)
    output_mode = _cli_flag_value(argv, "--output", default="full")
    baseline_path = _cli_flag_value(argv, "--baseline")
    _emit_cli_result(kernel_steer(root, baseline_path, output_mode))


def _cli_memory_operation(op: str, argv: List[str], arg_offset: int) -> bool:
    """Shared CLI parser for both legacy `memory_<op>` and `memory <op>` commands."""
    usage_prefix = "hott_kernel.py memory_" if arg_offset == 2 else "memory "

    if op == "store":
        type_aliases = {
            "episodic": "episodic",
            "event": "episodic",
            "log": "episodic",
            "observation": "episodic",
            "semantic": "semantic",
            "architectural": "semantic",
            "architecture": "semantic",
            "fact": "semantic",
            "knowledge": "semantic",
            "note": "semantic",
            "design": "semantic",
            "procedural": "procedural",
            "workflow": "procedural",
            "skill": "procedural",
            "strategy": "procedural",
            "action": "procedural",
        }
        pos_args = []
        idx = arg_offset
        while idx < len(argv):
            tok = argv[idx]
            if tok.startswith("--"):
                if tok in ("--type", "--source", "--importance", "--tags", "--content") and idx + 1 < len(argv):
                    idx += 2
                else:
                    idx += 1
                continue
            pos_args.append(tok)
            idx += 1
        flag_type = _cli_flag_value(argv, "--type")
        flag_content = _cli_flag_value(argv, "--content")
        if len(pos_args) >= 2 and pos_args[0].lower() in type_aliases:
            mem_type = type_aliases[pos_args[0].lower()]
            content = pos_args[1]
        elif len(pos_args) >= 1:
            raw_t = (flag_type or "semantic").lower()
            mem_type = type_aliases.get(raw_t, raw_t)
            content = flag_content if (flag_content and pos_args[0].lower() in type_aliases) else pos_args[0]
        elif flag_content:
            raw_t = (flag_type or "semantic").lower()
            mem_type = type_aliases.get(raw_t, raw_t)
            content = flag_content
        else:
            _emit_cli_result({"error": f"Usage: {usage_prefix}store [<type>] <content> [--type episodic|semantic|procedural] [--source src] [--importance 0.5] [--tags t1,t2]"})
            return True
        _emit_cli_result(kernel_memory_store(
            mem_type,
            content,
            _cli_flag_value(argv, "--source", default="manual"),
            _cli_float_flag(argv, "--importance", 0.5),
            _cli_flag_value(argv, "--tags"),
        ))
        return True
    if op in ("recall", "list", "search"):
        raw_q = argv[arg_offset] if len(argv) > arg_offset and not argv[arg_offset].startswith("--") else None
        query = None if (raw_q is not None and op == "list" and os.path.isdir(raw_q)) else raw_q
        _emit_cli_result(kernel_memory_recall(
            query,
            _cli_flag_value(argv, "--type"),
            _cli_flag_value(argv, "--tags"),
            _cli_int_flag(argv, "--limit", 20),
        ))
        return True
    if op == "analyze":
        analyzers_raw = _cli_flag_value(argv, "--analyzers")
        _emit_cli_result(kernel_memory_analyze(
            analyzers_raw.split(",") if analyzers_raw is not None else None,
            _cli_flag_value(argv, "--output", default="full"),
            include_historical="--include-historical" in argv,
            include_provenance="--include-provenance" in argv,
        ))
        return True
    if op in ("stats", "status"):
        _emit_cli_result(kernel_memory_stats())
        return True
    if op == "associate":
        if len(argv) < arg_offset + 3:
            _emit_cli_result({"error": f"Usage: {usage_prefix}associate <from_id> <to_id> <type> [--strength 0.7]"})
            return True
        _emit_cli_result(kernel_memory_associate(
            argv[arg_offset],
            argv[arg_offset + 1],
            argv[arg_offset + 2],
            _cli_float_flag(argv, "--strength", 0.5),
        ))
        return True
    if op == "consolidate":
        content = _cli_flag_value(argv, "--content", default="")
        raw_ids = argv[arg_offset] if len(argv) > arg_offset and not argv[arg_offset].startswith("--") else None
        if not content and (raw_ids is None or os.path.isdir(raw_ids)):
            _emit_cli_result(kernel_memory_consolidate_auto(
                _cli_int_flag(argv, "--min-size", 3),
                _cli_float_flag(argv, "--importance", 0.9),
            ))
            return True
        if not raw_ids:
            _emit_cli_result({"error": f"Usage: {usage_prefix}consolidate [<id1,id2,...> --content '...'] [--min-size 3]"})
            return True
        if not content:
            _emit_cli_result({"error": "--content is required"})
            return True
        _emit_cli_result(kernel_memory_consolidate(
            raw_ids.split(","),
            content,
            _cli_flag_value(argv, "--tags"),
            _cli_float_flag(argv, "--importance", 0.9),
        ))
        return True
    if op == "steer":
        _emit_cli_result(kernel_memory_steer(_cli_flag_value(argv, "--output", default="full")))
        return True
    if op == "establish":
        _emit_cli_result(kernel_memory_establish())
        return True
    if op == "drift":
        _emit_cli_result(kernel_memory_drift())
        return True
    if op == "get":
        if len(argv) < 4:
            _emit_cli_result({"error": "Usage: memory get <memory_id>"})
            return True
        _emit_cli_result(kernel_memory_get(argv[3]))
        return True
    if op == "betti_breakdown":
        _emit_cli_result(kernel_memory_betti_breakdown())
        return True
    if op == "consolidate_by_tag":
        if len(argv) < 4:
            _emit_cli_result({"error": "Usage: memory consolidate_by_tag <tag> [--content '...'] [--importance 0.9]"})
            return True
        _emit_cli_result(kernel_memory_consolidate_by_tag(
            argv[3],
            _cli_flag_value(argv, "--content"),
            _cli_float_flag(argv, "--importance", 0.9),
        ))
        return True
    if op == "consolidate_auto":
        _emit_cli_result(kernel_memory_consolidate_auto(
            _cli_int_flag(argv, "--min-size", 3),
            _cli_float_flag(argv, "--importance", 0.9),
        ))
        return True
    if op == "unconsolidated_tags":
        _emit_cli_result(kernel_memory_unconsolidated_tags())
        return True
    if op == "compact":
        only_consolidated = True
        memory_type = "episodic"
        dry_run = False
        restore_all = False
        restore_id = None
        stats = False
        i = 3
        while i < len(argv):
            arg = argv[i]
            if arg == "--consolidated":
                only_consolidated = True
            elif arg == "--all":
                only_consolidated = False
            elif arg == "--type" and i + 1 < len(argv):
                memory_type = argv[i + 1]
                i += 1
            elif arg == "--dry-run":
                dry_run = True
            elif arg == "--restore-all":
                restore_all = True
            elif arg == "--restore" and i + 1 < len(argv):
                restore_id = argv[i + 1]
                i += 1
            elif arg == "--stats":
                stats = True
            i += 1
        _emit_cli_result(kernel_memory_compact(
            only_consolidated=only_consolidated,
            memory_type=memory_type,
            dry_run=dry_run,
            restore_id=restore_id,
            restore_all=restore_all,
            stats=stats,
        ))
        return True
    if op == "bridge":
        if len(argv) < 5:
            _emit_cli_result({"error": "Usage: memory bridge <from_id> <to_id> [type] [--strength 0.7]"})
            return True
        assoc_type = argv[5] if len(argv) > 5 and not argv[5].startswith("--") else "semantic"
        _emit_cli_result(kernel_memory_bridge(
            argv[3],
            argv[4],
            assoc_type,
            _cli_float_flag(argv, "--strength", 0.7),
            "--unsafe" not in argv,
        ))
        return True
    if op == "bridge_auto":
        _emit_cli_result(kernel_memory_bridge_auto(
            _cli_int_flag(argv, "--min-shared-tags", 1),
            _cli_flag_value(argv, "--type", default="semantic"),
            "--unsafe" not in argv,
            "--dry-run" in argv,
        ))
        return True
    if op == "bridge_candidates":
        _emit_cli_result(kernel_memory_bridge_candidates(
            _cli_int_flag(argv, "--min-shared-tags", 1)
        ))
        return True
    if op == "kan":
        if len(argv) < 4:
            _emit_cli_result({"error": "Usage: memory kan <query> [--mode lan|ran|both] [--max-depth 2]"})
            return True
        kan_mode = _cli_flag_value(argv, "--mode", default="both")
        if kan_mode not in ("lan", "ran", "both"):
            _emit_cli_result({"error": f"Invalid mode: {kan_mode}. Use lan, ran, or both."})
            return True
        _emit_cli_result(kernel_memory_kan(
            argv[3],
            kan_mode,
            _cli_int_flag(argv, "--max-depth", 2),
        ))
        return True
    return False


def _cli_memory(argv: List[str]) -> None:
    if len(argv) < 3 or argv[2] in ("-h", "--help", "help"):
        _emit_cli_result({
            "tool": "hott_kernel",
            "schema_version": "4.0.0-kernel",
            "mode": "memory",
            "usage": "plw memory <submode> [...]",
            "submodes": [
                "status", "stats", "list", "search", "recall", "store", "get",
                "associate", "consolidate", "consolidate-auto", "consolidate-by-tag",
                "compact", "drift", "establish", "analyze", "steer",
                "bridge", "bridge-candidates", "bridge-auto", "kan",
            ],
            "examples": [
                "plw memory status . --json",
                "plw memory list . --json",
                "plw memory store 'Note text' --type semantic --tags tag1,tag2 --json",
                "plw memory search 'query' --json",
                "plw memory get <memory_id> --json",
                "plw memory drift . --json",
                "plw memory consolidate . --json",
            ],
        })
        return
    submode = argv[2].lower().replace("-", "_")
    if not _cli_memory_operation(submode, argv, arg_offset=3):
        _emit_cli_result({"error": f"Unknown memory submode: {argv[2]}"})


def _cli_xanalyze(argv: List[str]) -> None:
    root = _cli_positional_root(argv, idx=2)
    analyzers_raw = _cli_flag_value(argv, "--analyzers")
    _emit_cli_result(kernel_xanalyze(
        root,
        analyzers_raw.split(",") if analyzers_raw is not None else None,
        _cli_flag_value(argv, "--output", default="summary"),
        "--no-store" not in argv,
    ))


def _cli_xsteer(argv: List[str]) -> None:
    root = _cli_positional_root(argv, idx=2)
    _emit_cli_result(kernel_xsteer(root, _cli_flag_value(argv, "--output", default="full")))


def _cli_xcontext(argv: List[str]) -> None:
    if len(argv) < 3:
        _emit_cli_result({"error": "Usage: hott_kernel.py xcontext <file_path>"})
        return
    _emit_cli_result(kernel_xcontext(argv[2]))


def _cli_fiber(argv: List[str]) -> None:
    cleaned: List[str] = []
    i = 2
    root_dir = None
    while i < len(argv):
        tok = argv[i]
        if tok == "--json":
            i += 1
            continue
        if tok == "--root" and i + 1 < len(argv):
            root_dir = argv[i + 1]
            i += 2
            continue
        if tok.startswith("--root="):
            root_dir = tok.split("=", 1)[1]
            i += 1
            continue
        cleaned.append(tok)
        i += 1
    if cleaned and os.path.isdir(cleaned[0]):
        root_dir = root_dir or cleaned.pop(0)
    elif len(cleaned) >= 2 and os.path.isdir(cleaned[-1]) and cleaned[0].replace("-", "_") in (
        "status", "stats", "info", "list", "archives", "list_archives", "section_status"
    ):
        root_dir = root_dir or cleaned.pop(-1)
    if root_dir:
        try:
            _bind_memory_scope_to_scan(root_dir)
        except Exception:
            pass
    if not cleaned:
        subcommand = "status"
        rest: List[str] = []
    else:
        subcommand = cleaned[0].lower().replace("-", "_")
        rest = cleaned[1:]
    alias_map = {
        "list": "list_archives",
        "archives": "list_archives",
        "stats": "status",
        "info": "status",
        "start_section": "section_start",
        "add_section": "section_add",
    }
    subcommand = alias_map.get(subcommand, subcommand)
    if subcommand in ("--help", "-h", "help"):
        _emit_cli_result({
            "mode": "fiber",
            "usage": "plw fiber [status|init|lift|descend|section-start|section-add|section-status|switch|transport|list-archives] [args] [--root DIR] [--json]",
        })
        return
    if subcommand == "transport":
        if len(rest) < 3:
            _emit_cli_result({
                "error": "Usage: fiber transport <source_fiber_id> <new_task> <new_focus> [--threshold 0.6] [--max 10] [--dry-run]"
            })
            return
        _emit_cli_result(kernel_fiber_transport(
            rest[0],
            rest[1],
            rest[2],
            _cli_float_flag(argv, "--threshold", 0.6),
            _cli_int_flag(argv, "--max", 10),
            "--dry-run" in argv,
        ))
    elif subcommand == "list_archives":
        _emit_cli_result(kernel_fiber_list_archives())
    else:
        _emit_cli_result(kernel_fiber(subcommand, rest))


def _memory_alias_handler(submode: str) -> Callable[[List[str]], None]:
    def _handler(argv: List[str]) -> None:
        _cli_memory_operation(submode, argv, arg_offset=2)
    return _handler


def _rewire_memory_submode_handler(submode: str) -> Callable[[List[str]], None]:
    def _handler(argv: List[str]) -> None:
        _cli_memory_operation(submode, [argv[0], "memory", submode, *argv[2:]], arg_offset=3)
    return _handler


_KERNEL_CLI_DISPATCH: Dict[str, Callable[[List[str]], None]] = {
    "work": _cli_work,
    "analyze": _cli_analyze,
    "analyzers": _cli_analyzers,
    "cache": _cli_cache,
    "impact": _cli_impact,
    "outline": _cli_outline,
    "brief": _cli_brief,
    "cycle_break": _cli_cycle_break,
    "context": _cli_context,
    "establish": _cli_establish,
    "synthesize": _cli_synthesize,
    "steer": _cli_steer,
    "memory_store": _memory_alias_handler("store"),
    "memory_recall": _memory_alias_handler("recall"),
    "memory_analyze": _memory_alias_handler("analyze"),
    "memory_stats": _memory_alias_handler("stats"),
    "memory_associate": _memory_alias_handler("associate"),
    "memory_consolidate": _memory_alias_handler("consolidate"),
    "memory_steer": _memory_alias_handler("steer"),
    "memory_establish": _memory_alias_handler("establish"),
    "memory_drift": _memory_alias_handler("drift"),
    "memory_compact": _rewire_memory_submode_handler("compact"),
    "memory_bridge": _rewire_memory_submode_handler("bridge"),
    "memory_bridge_auto": _rewire_memory_submode_handler("bridge_auto"),
    "memory_bridge_candidates": _rewire_memory_submode_handler("bridge_candidates"),
    "memory_kan": _rewire_memory_submode_handler("kan"),
    "memory": _cli_memory,
    "fiber": _cli_fiber,
    "xanalyze": _cli_xanalyze,
    "xsteer": _cli_xsteer,
    "xcontext": _cli_xcontext,
}


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1] in ("--help", "-h", "help"):
        print(json.dumps(_KERNEL_MAIN_HELP, indent=2))
        return

    _configure_cli_memory_runtime(sys.argv)
    _configure_cli_cache_mode(sys.argv)

    mode = {"cycle-break": "cycle_break"}.get(sys.argv[1], sys.argv[1])
    valid_modes = set(PUBLIC_KERNEL_MODES)
    if mode not in valid_modes:
        _emit_cli_result(_kernel_error(
            "unknown_mode",
            f"Unknown mode: '{mode}'.",
            valid_modes=sorted(valid_modes),
            suggested_fix=(
                "Run `plw --help` for the command map. Kernel modes: use work for an ordinary agent task, or choose an explicit mode: analyze, context, synthesize, "
                "steer, impact, outline, brief, cache, memory_recall, memory_store, xanalyze, xsteer, xcontext."
            ),
        ))
        return

    if ("--help" in sys.argv[2:] or "-h" in sys.argv[2:]) and mode in _MODE_HELP_USAGE:
        print(json.dumps({
            "tool": "hott_kernel",
            "schema_version": "4.0.0-kernel",
            "mode": mode,
            "usage": _MODE_HELP_USAGE[mode],
        }, indent=2))
        return

    handler = _KERNEL_CLI_DISPATCH.get(mode)
    if handler is not None:
        handler(sys.argv)
        return

    _emit_cli_result(_kernel_error(
        "unknown_mode",
        f"Unknown mode: {mode}",
        mode=mode,
    ))
