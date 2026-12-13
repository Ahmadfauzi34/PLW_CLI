"""UI inspection, diagnosis, reproduction, causal probing, bounded fix, static UI reference, and geometric impact CLI handlers."""

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import hott_kernel
from codebase.angular_semantics import analyze_angular_ownership
from codebase.geometry_correspondence import (
    GeometrySnapshotError,
    build_ui_reference_state,
    load_geometry_snapshot,
)
from codebase.static_ui_reference import static_ui_reference
from core.cli.common import _PlwArgumentParser, _cli_error, _parse_cli_args
from fullstack.geometric_impact import (
    GeometricImpactError,
    build_targeted_geometric_impact,
    load_geometric_impact_query,
)
from fullstack.runtime_geometry_capture import build_runtime_ui_reference_state
from ui.bug_hunter import build_ui_bug_hunt
from ui.causal_probe import (
    UICausalProbeError,
    build_ui_causal_probe_plan,
    execute_ui_causal_isolation,
)
from ui.diagnose import build_cross_domain_ui_diagnosis
from ui.diff import build_ui_geometry_diff
from ui.fix import UIFixError, build_bounded_ui_fix_plan, verify_bounded_ui_fix
from ui.mapper import (
    UIMapperError,
    build_browser_capture_script,
    build_ui_map,
    inspect_ui_element,
)
from ui.reproduce import UIReproductionError, execute_targeted_ui_reproduction
from ui.scenarios import build_ui_scenario_map


def _parse_ui_reference_args(
    args: List[str], *, command: str, allow_store_dir: bool,
) -> Optional[Dict[str, Any]]:
    # Track 3: argparse via the shared wrapper. Parse errors raise
    # SystemExit(2) after _cli_error (JSON on stdout when --json,
    # text on stderr when human); the None return below is kept as
    # a guard for the callers' `if parsed is None: return 2`.
    parser = _PlwArgumentParser(prog=f"plw {command}")
    parser.add_argument("positional", nargs="*")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--no-resources", action="store_true")
    parser.add_argument("--root", default=None, dest="root_flag")
    parser.add_argument("--cache-mode", default=None)
    if allow_store_dir:
        parser.add_argument("--store-dir", default=None)
    opts = _parse_cli_args(parser, args)
    return {
        "cache_mode": opts.cache_mode,
        "store_dir": opts.store_dir if allow_store_dir else None,
        "as_json": opts.as_json,
        "read_resources": not opts.no_resources,
        "root_flag": opts.root_flag,
        "positional": opts.positional,
    }


def _apply_ui_reference_cache_mode(cache_mode: Optional[str], *, as_json: bool) -> bool:
    if cache_mode is None:
        return True
    cache_error = hott_kernel._set_graph_cache_mode(cache_mode)
    if not cache_error:
        return True
    # Track 3: JSON errors go to stdout when --json (was: JSON to stderr).
    if as_json:
        print(json.dumps(cache_error, ensure_ascii=False))
    else:
        print(f"[PLW Error] {cache_error.get('message')}", file=sys.stderr)
    return False


def _resolve_geometry_query_positionals(parsed: Dict[str, Any], command: str) -> Optional[tuple[str, str, bool]]:
    positional = parsed["positional"]
    if not positional or len(positional) > 2:
        # Track 3: positional-count errors follow the --json contract.
        _cli_error(f"{command} requires <snapshot.json> and accepts at most one root path",
                   "invalid_arguments", as_json=bool(parsed.get("as_json")), rc=2)
        return None
    snapshot_path = positional[0]
    root = parsed.get("root_flag") or (positional[1] if len(positional) == 2 else ".")
    return snapshot_path, root, bool(parsed["as_json"])


def _load_ui_reference_inputs(snapshot_path: str, root: str, *, read_resources: bool):
    payload = load_geometry_snapshot(snapshot_path)
    graph = hott_kernel._build_kernel_graph(root)
    ownership = analyze_angular_ownership(graph, read_resources=read_resources)
    return payload, graph, ownership


def _parse_ui_map_args(args: List[str], *, inspect: bool = False) -> Optional[Dict[str, Any]]:
    # Track 3: argparse via the shared wrapper (was a manual loop that
    # printed missing-value/bad-number/unknown-flag errors to stderr
    # even with --json, and swallowed nothing -- kept fail-closed).
    parser = _PlwArgumentParser(prog="plw ui inspect" if inspect else "plw ui map")
    parser.add_argument("positional", nargs="*")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--no-resources", action="store_true")
    parser.add_argument("--min-gap", type=float, default=0.0, dest="min_gap_px")
    parser.add_argument("--max-elements", type=int, default=200)
    parser.add_argument("--max-issues", type=int, default=100)
    parser.add_argument("--cache-mode", default=None)
    parser.add_argument("--root", default=None, dest="root_flag")
    opts = _parse_cli_args(parser, args)
    parsed: Dict[str, Any] = {
        "as_json": opts.as_json, "read_resources": not opts.no_resources,
        "cache_mode": opts.cache_mode, "min_gap_px": opts.min_gap_px,
        "max_elements": opts.max_elements, "max_issues": opts.max_issues,
        "positional": opts.positional, "root_flag": opts.root_flag,
    }
    needed = 2 if inspect else 1
    max_pos = 3 if inspect else 2
    if len(parsed["positional"]) < needed or len(parsed["positional"]) > max_pos:
        usage = "<snapshot.json> <ui-id> [root]" if inspect else "<snapshot.json> [root]"
        _cli_error(f"ui {'inspect' if inspect else 'map'} requires {usage}",
                   "invalid_arguments", as_json=bool(parsed["as_json"]), rc=2)
        return None
    return parsed


def _build_practical_ui_map(parsed: Dict[str, Any], *, inspect_id: Optional[str] = None) -> Dict[str, Any]:
    positional = parsed["positional"]
    snapshot_path = positional[0]
    root = parsed.get("root_flag") or (positional[2] if inspect_id is not None and len(positional) == 3 else (positional[1] if inspect_id is None and len(positional) == 2 else "."))
    if not _apply_ui_reference_cache_mode(parsed.get("cache_mode"), as_json=bool(parsed.get("as_json"))):
        raise UIMapperError("invalid graph cache mode")
    payload, graph, ownership = _load_ui_reference_inputs(snapshot_path, root, read_resources=bool(parsed["read_resources"]))
    ui_reference = build_ui_reference_state(payload, ownership)
    max_elements = 50000 if inspect_id is not None else int(parsed["max_elements"])
    return build_ui_map(
        payload, ui_reference=ui_reference, angular_ownership=ownership,
        min_gap_px=float(parsed["min_gap_px"]), max_elements=max_elements,
        max_issues=int(parsed["max_issues"]),
    )


def cmd_ui_map(args: List[str]) -> int:
    parsed = _parse_ui_map_args(args)
    if parsed is None: return 2
    try:
        result = _build_practical_ui_map(parsed)
    except (GeometrySnapshotError, UIMapperError) as exc:
        if parsed["as_json"]:
            print(json.dumps({"schema_version":"ui-map-v1","error":str(exc),"error_code":"invalid_ui_map_request"}, indent=2))
        else:
            print(f"[PLW Error] {exc}", file=sys.stderr)
        return 2
    if parsed["as_json"]:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        summary=result.get("summary",{}); scenario=result.get("scenario",{})
        print("# [PLW UI Map]")
        print(f"# Route: {scenario.get('route')} | viewport={scenario.get('viewport')}")
        print(f"# Elements: {summary.get('node_count',0)} | visible={summary.get('visible_node_count',0)} | roots={summary.get('root_count',0)}")
        print(f"# Issues: {summary.get('issue_count',0)} | by kind={summary.get('issues_by_kind',{})}")
        for row in result.get("issues",[])[:12]:
            print(f"# {row.get('severity')} {row.get('kind')}: {', '.join(row.get('ui_ids',[]))}")
        print("# Boundary: derived UI spatial map; no browser execution, source mutation, behavior proof, or truth commit.")
    return 0


def cmd_ui_inspect(args: List[str]) -> int:
    parsed = _parse_ui_map_args(args, inspect=True)
    if parsed is None: return 2
    ui_id = str(parsed["positional"][1])
    try:
        ui_map = _build_practical_ui_map(parsed, inspect_id=ui_id)
        result = inspect_ui_element(ui_map, ui_id)
    except (GeometrySnapshotError, UIMapperError) as exc:
        if parsed["as_json"]:
            print(json.dumps({"schema_version":"ui-inspect-v1","error":str(exc),"error_code":"invalid_ui_inspect_request"}, indent=2))
        else:
            print(f"[PLW Error] {exc}", file=sys.stderr)
        return 2
    if parsed["as_json"]: print(json.dumps(result,indent=2,ensure_ascii=False))
    else:
        el=result.get("element",{})
        print("# [PLW UI Inspect]")
        print(f"# UI: {ui_id} | tag={el.get('tag_name')} | bbox={el.get('bbox')}")
        print(f"# Hierarchy: {' > '.join(result.get('hierarchy_path',[]))}")
        print(f"# Code owner: {el.get('code_owner')}")
        print(f"# Related issues: {len(result.get('related_issues',[]))}")
    return 0


def cmd_ui_scenarios(args: List[str]) -> int:
    parser = _PlwArgumentParser(prog="plw ui scenarios")
    parser.add_argument("snapshots", nargs="+")
    parser.add_argument("--root", default=".")
    parser.add_argument("--min-gap", type=float, default=0.0)
    parser.add_argument("--max-elements", type=int, default=500)
    parser.add_argument("--max-issues", type=int, default=100)
    parser.add_argument("--max-scenarios", type=int, default=32)
    parser.add_argument("--max-issue-patterns", type=int, default=200)
    parser.add_argument("--cache-mode")
    parser.add_argument("--no-resources", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    if len(opts.snapshots) < 2:
        print("[PLW Error] ui scenarios requires at least two snapshot files", file=sys.stderr)
        return 2
    if not _apply_ui_reference_cache_mode(opts.cache_mode, as_json=opts.as_json):
        return 2
    try:
        graph = hott_kernel._build_kernel_graph(opts.root)
        ownership = analyze_angular_ownership(graph, read_resources=not opts.no_resources)
        payloads = [load_geometry_snapshot(path) for path in opts.snapshots]
        refs = [build_ui_reference_state(payload, ownership) for payload in payloads]
        result = build_ui_scenario_map(
            payloads, ui_references=refs, angular_ownership=ownership,
            min_gap_px=opts.min_gap, max_elements=opts.max_elements,
            max_issues=opts.max_issues, max_scenarios=opts.max_scenarios,
            max_issue_patterns=opts.max_issue_patterns,
        )
    except (GeometrySnapshotError, UIMapperError) as exc:
        payload = {"schema_version":"ui-scenario-map-v2","error":str(exc),"error_code":"invalid_ui_scenario_map_request"}
        print(json.dumps(payload, indent=2) if opts.as_json else f"[PLW Error] {exc}", file=sys.stderr)
        return 2
    if opts.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        summary=result.get("summary",{}); axes=result.get("scenario_axes",{})
        print("# [PLW UI Scenario Map V2]")
        print(f"# Revision: {result.get('code_revision')} | scenarios={result.get('scenario_count',0)}")
        print(f"# Routes: {axes.get('routes',[])} | viewports={axes.get('viewports',[])}")
        print(f"# UI IDs: {summary.get('unique_ui_id_count',0)} | conditional={summary.get('conditional_ui_id_count',0)} | major shifts={summary.get('major_layout_shift_count',0)}")
        print(f"# Issue patterns: {summary.get('issue_pattern_count',0)} | scenario-specific={summary.get('scenario_specific_issue_pattern_count',0)}")
        print("# Boundary: one-revision scenario/responsive mapping only; no cross-revision regression claim, browser execution, mutation, or truth commit.")
    return 0


def cmd_ui_diff(args: List[str]) -> int:
    parser = _PlwArgumentParser(prog="plw ui diff")
    parser.add_argument("baseline")
    parser.add_argument("candidate")
    parser.add_argument("--root", default=".", help="candidate revision project root")
    parser.add_argument("--baseline-root", help="optional source tree matching baseline revision")
    parser.add_argument("--min-gap", type=float, default=0.0)
    parser.add_argument("--move-threshold", type=float, default=2.0)
    parser.add_argument("--size-threshold", type=float, default=2.0)
    parser.add_argument("--max-changes", type=int, default=500)
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--cache-mode")
    parser.add_argument("--no-resources", action="store_true")
    opts = _parse_cli_args(parser, args)
    if not _apply_ui_reference_cache_mode(opts.cache_mode, as_json=opts.as_json):
        return 2
    try:
        baseline = load_geometry_snapshot(opts.baseline)
        candidate = load_geometry_snapshot(opts.candidate)
        candidate_graph = hott_kernel._build_kernel_graph(opts.root)
        candidate_ownership = analyze_angular_ownership(candidate_graph, read_resources=not opts.no_resources)
        candidate_ref = build_ui_reference_state(candidate, candidate_ownership)
        baseline_ownership = None
        baseline_ref = None
        if opts.baseline_root:
            baseline_graph = hott_kernel._build_kernel_graph(opts.baseline_root)
            baseline_ownership = analyze_angular_ownership(baseline_graph, read_resources=not opts.no_resources)
            baseline_ref = build_ui_reference_state(baseline, baseline_ownership)
        result = build_ui_geometry_diff(
            baseline, candidate,
            baseline_ui_reference=baseline_ref,
            candidate_ui_reference=candidate_ref,
            baseline_angular_ownership=baseline_ownership,
            candidate_angular_ownership=candidate_ownership,
            min_gap_px=opts.min_gap,
            move_threshold_px=opts.move_threshold,
            size_threshold_px=opts.size_threshold,
            max_changes=opts.max_changes,
        )
    except (GeometrySnapshotError, UIMapperError) as exc:
        payload = {"schema_version":"ui-geometry-diff-v3","error":str(exc),"error_code":"invalid_ui_geometry_diff_request"}
        print(json.dumps(payload, indent=2) if opts.as_json else f"[PLW Error] {exc}", file=sys.stderr)
        return 2
    if opts.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        summary = result.get("summary", {})
        identity = result.get("scenario_identity", {})
        print("# [PLW UI Geometry Diff V3]")
        print(f"# Revisions: {result.get('baseline_revision')} -> {result.get('candidate_revision')}")
        print(f"# Scenario: {identity.get('route')} | viewport={identity.get('viewport')} | state={identity.get('ui_state')} | fixture={identity.get('data_fixture')}")
        print(f"# Changed UI IDs: {summary.get('changed_ui_id_count',0)} | changes={summary.get('total_change_count',0)}")
        print(f"# New issues: {summary.get('introduced_issue_count',0)} | resolved issues={summary.get('resolved_issue_count',0)}")
        print(f"# By kind: {summary.get('changes_by_kind',{})}")
        print("# Boundary: geometry change facts only; no automatic bug/regression verdict, mutation, or truth commit.")
    return 0


def cmd_ui_hunt(args: List[str]) -> int:
    parser = _PlwArgumentParser(prog="plw ui hunt")
    parser.add_argument("candidate")
    parser.add_argument("--baseline")
    parser.add_argument("--root", default=".", help="candidate revision project root")
    parser.add_argument("--baseline-root", help="optional source tree matching baseline revision")
    parser.add_argument("--runtime-reference", help="optional runtime-ui-reference JSON for exact capture provenance")
    parser.add_argument("--min-gap", type=float, default=0.0)
    parser.add_argument("--max-candidates", type=int, default=100)
    parser.add_argument("--cache-mode")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--no-resources", action="store_true")
    opts = _parse_cli_args(parser, args)
    if not _apply_ui_reference_cache_mode(opts.cache_mode, as_json=opts.as_json):
        return 2
    try:
        candidate = load_geometry_snapshot(opts.candidate)
        candidate_graph = hott_kernel._build_kernel_graph(opts.root)
        candidate_ownership = analyze_angular_ownership(candidate_graph, read_resources=not opts.no_resources)
        candidate_ref = build_ui_reference_state(candidate, candidate_ownership)
        baseline = None
        baseline_ownership = None
        baseline_ref = None
        if opts.baseline:
            baseline = load_geometry_snapshot(opts.baseline)
            if opts.baseline_root:
                baseline_graph = hott_kernel._build_kernel_graph(opts.baseline_root)
                baseline_ownership = analyze_angular_ownership(baseline_graph, read_resources=not opts.no_resources)
                baseline_ref = build_ui_reference_state(baseline, baseline_ownership)
        runtime_reference = None
        if opts.runtime_reference:
            runtime_reference = json.loads(Path(opts.runtime_reference).read_text(encoding="utf-8"))
        result = build_ui_bug_hunt(
            candidate,
            candidate_ui_reference=candidate_ref,
            candidate_angular_ownership=candidate_ownership,
            baseline_snapshot=baseline,
            baseline_ui_reference=baseline_ref,
            baseline_angular_ownership=baseline_ownership,
            runtime_reference=runtime_reference,
            min_gap_px=opts.min_gap,
            max_candidates=opts.max_candidates,
        )
    except (OSError, json.JSONDecodeError, GeometrySnapshotError, UIMapperError) as exc:
        payload = {"schema_version":"ui-bug-hunter-v1","error":str(exc),"error_code":"invalid_ui_bug_hunt_request"}
        print(json.dumps(payload, indent=2) if opts.as_json else f"[PLW Error] {exc}", file=sys.stderr)
        return 2
    if opts.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        summary=result.get("summary",{})
        print("# [PLW UI Bug Hunter V1]")
        print(f"# Scenario: {result.get('scenario_id')} | revision={result.get('candidate_revision')} | baseline={result.get('baseline_revision')}")
        print(f"# Candidates: {summary.get('candidate_count',0)} | highest={summary.get('highest_severity')}")
        print(f"# Lifecycle: {summary.get('by_lifecycle',{})}")
        for row in result.get("candidates",[])[:10]:
            print(f"# {row.get('severity')} {row.get('lifecycle_state')} {row.get('category')} ui={row.get('ui_ids')}")
        print("# Boundary: bug candidates only; PROVEN is unavailable in V1 and no source mutation/truth commit occurs.")
    return 0


def cmd_ui_diagnose(args: List[str]) -> int:
    parser = _PlwArgumentParser(prog="plw ui diagnose")
    parser.add_argument("candidate")
    parser.add_argument("--root", default=".", help="candidate revision project root")
    parser.add_argument("--max-structural", type=int, default=24)
    parser.add_argument("--baseline")
    parser.add_argument("--runtime-reference", help="optional runtime-ui-reference JSON for exact capture provenance")
    parser.add_argument("--min-gap", type=float, default=0.0)
    parser.add_argument("--no-resources", action="store_true")
    parser.add_argument("--baseline-root", help="optional source tree matching baseline revision")
    parser.add_argument("--max-candidates", type=int, default=100)
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--cache-mode")
    opts = _parse_cli_args(parser, args)
    if not _apply_ui_reference_cache_mode(opts.cache_mode, as_json=opts.as_json):
        return 2
    try:
        candidate = load_geometry_snapshot(opts.candidate)
        candidate_graph = hott_kernel._build_kernel_graph(opts.root)
        candidate_ownership = analyze_angular_ownership(candidate_graph, read_resources=not opts.no_resources)
        candidate_ref = build_ui_reference_state(candidate, candidate_ownership)
        baseline = baseline_ownership = baseline_ref = None
        if opts.baseline:
            baseline = load_geometry_snapshot(opts.baseline)
            if opts.baseline_root:
                baseline_graph = hott_kernel._build_kernel_graph(opts.baseline_root)
                baseline_ownership = analyze_angular_ownership(baseline_graph, read_resources=not opts.no_resources)
                baseline_ref = build_ui_reference_state(baseline, baseline_ownership)
        runtime_reference = None
        if opts.runtime_reference:
            runtime_reference = json.loads(Path(opts.runtime_reference).read_text(encoding="utf-8"))
        result = build_cross_domain_ui_diagnosis(
            candidate, ui_reference=candidate_ref, angular_ownership=candidate_ownership, shared_graph=candidate_graph,
            baseline_snapshot=baseline, baseline_ui_reference=baseline_ref, baseline_angular_ownership=baseline_ownership,
            runtime_reference=runtime_reference, min_gap_px=opts.min_gap, max_bug_candidates=opts.max_candidates,
            max_structural_candidates=opts.max_structural, root_hint=opts.root,
        )
    except (OSError, json.JSONDecodeError, GeometrySnapshotError, UIMapperError, ValueError, GeometricImpactError) as exc:
        payload = {"schema_version":"ui-cross-domain-diagnosis-v1","error":str(exc),"error_code":"invalid_ui_cross_domain_diagnosis_request"}
        print(json.dumps(payload, indent=2) if opts.as_json else f"[PLW Error] {exc}", file=sys.stderr)
        return 2
    if opts.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        summary = result.get("summary", {})
        print("# [PLW Cross-Domain UI Diagnosis]")
        print(f"# Scenario: {result.get('scenario_id')} | revision={result.get('candidate_revision')} | baseline={result.get('baseline_revision')}")
        print(f"# Bug candidates: {summary.get('bug_candidate_count',0)} | component files={summary.get('affected_component_files',[])}")
        for row in result.get("diagnoses", [])[:8]:
            structural = row.get("structural_context", {})
            causes = structural.get("structural_cause_candidates", [])
            top = causes[0] if causes else {}
            print(f"# {row.get('severity')} {row.get('lifecycle_state')} {row.get('category')} ui={row.get('ui_ids')} top_structural={top.get('path')}")
        print("# Boundary: structural cause candidates are hypotheses, not causal proof; planner does not execute a browser or mutate source.")
    return 0


def cmd_ui_reproduce(args: List[str]) -> int:
    parser = _PlwArgumentParser(prog="plw ui reproduce")
    parser.add_argument("diagnosis")
    parser.add_argument("--root", required=True, help="candidate revision project root")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--url")
    source.add_argument("--html-file")
    parser.add_argument("--candidate-id")
    parser.add_argument("--setup-js")
    parser.add_argument("--browser")
    parser.add_argument("--timeout", type=int, default=20)
    parser.add_argument("--min-gap", type=float, default=0.0)
    parser.add_argument("--max-nodes", type=int, default=5000)
    parser.add_argument("--no-resources", action="store_true")
    parser.add_argument("--out")
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    try:
        diagnosis = json.loads(Path(opts.diagnosis).read_text(encoding="utf-8"))
        graph = hott_kernel._build_kernel_graph(opts.root)
        ownership = analyze_angular_ownership(graph, read_resources=not opts.no_resources)
        result = execute_targeted_ui_reproduction(
            diagnosis,
            angular_ownership=ownership,
            candidate_id=opts.candidate_id,
            url=opts.url,
            html_file=opts.html_file,
            setup_js_file=opts.setup_js,
            browser=opts.browser,
            timeout_seconds=opts.timeout,
            min_gap_px=opts.min_gap,
            max_nodes=opts.max_nodes,
        )
        if opts.out and isinstance(result.get("observed_geometry_snapshot"), dict):
            Path(opts.out).write_text(json.dumps(result["observed_geometry_snapshot"], indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
            result["observed_snapshot_written_to"] = opts.out
    except (OSError, json.JSONDecodeError, ValueError, UIReproductionError) as exc:
        payload={"schema_version":"ui-targeted-runtime-reproduction-v1","error":str(exc),"error_code":"invalid_ui_reproduction_request"}
        print(json.dumps(payload, indent=2) if opts.as_json else f"[PLW Error] {exc}", file=sys.stderr)
        return 2
    if opts.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print("# [PLW Targeted Runtime Reproduction V1]")
        print(f"# State: {result.get('reproduction_state')} | reason={result.get('reason')}")
        print(f"# Browser: {result.get('execution',{}).get('browser_executable')} | mode={result.get('execution',{}).get('execution_mode')} | elapsed_ms={result.get('execution',{}).get('elapsed_ms')}")
        print(f"# Runtime-bound owners: {[row.get('path') for row in result.get('runtime_bound_owners',[])]}")
        print("# Boundary: runtime symptom reproduction is not root-cause proof, postcondition proof, source mutation, promotion, or truth commit.")
    return 0


def cmd_ui_probe_plan(args: List[str]) -> int:
    parser = _PlwArgumentParser(prog="plw ui probe-plan")
    parser.add_argument("diagnosis")
    parser.add_argument("--max-candidates", type=int, default=12)
    parser.add_argument("--candidate-id")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--out")
    parser.set_defaults(_ui_operation="probe-plan")
    opts = _parse_cli_args(parser, args)
    try:
        diagnosis = json.loads(Path(opts.diagnosis).read_text(encoding="utf-8"))
        result = build_ui_causal_probe_plan(diagnosis, candidate_id=opts.candidate_id, max_candidates=opts.max_candidates)
        if opts.out:
            Path(opts.out).write_text(json.dumps(result, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
            result["probe_plan_written_to"] = opts.out
    except (OSError, json.JSONDecodeError, ValueError, UICausalProbeError) as exc:
        payload={"schema_version":"ui-causal-probe-plan-v1","error":str(exc),"error_code":"invalid_ui_causal_probe_plan_request"}
        print(json.dumps(payload, indent=2) if opts.as_json else f"[PLW Error] {exc}", file=sys.stderr)
        return 2
    if opts.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print("# [PLW UI Causal Probe Plan V1]")
        print(f"# Candidate: {result.get('candidate_id')} | probes={len(result.get('probes',[]))}")
        print("# Fill each intervention.javascript with one narrow browser-side counterfactual before executing `plw ui isolate`.")
        print("# Boundary: generated probes are hypotheses, not execution authority or root-cause proof.")
    return 0


def cmd_ui_isolate(args: List[str]) -> int:
    parser = _PlwArgumentParser(prog="plw ui isolate")
    parser.add_argument("diagnosis")
    parser.add_argument("probe_plan")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--candidate-id")
    parser.add_argument("--root", required=True, help="candidate revision project root")
    parser.add_argument("--max-nodes", type=int, default=5000)
    parser.set_defaults(_ui_operation="causal-isolate")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--html-file")
    parser.add_argument("--min-gap", type=float, default=0.0)
    source.add_argument("--url")
    parser.add_argument("--no-resources", action="store_true")
    parser.add_argument("--timeout", type=int, default=20)
    parser.add_argument("--setup-js")
    parser.add_argument("--browser")
    opts = _parse_cli_args(parser, args)
    try:
        diagnosis = json.loads(Path(opts.diagnosis).read_text(encoding="utf-8"))
        probe_plan = json.loads(Path(opts.probe_plan).read_text(encoding="utf-8"))
        graph = hott_kernel._build_kernel_graph(opts.root)
        ownership = analyze_angular_ownership(graph, read_resources=not opts.no_resources)
        result = execute_ui_causal_isolation(
            diagnosis, probe_plan,
            angular_ownership=ownership,
            candidate_id=opts.candidate_id,
            url=opts.url,
            html_file=opts.html_file,
            base_setup_js_file=opts.setup_js,
            browser=opts.browser,
            timeout_seconds=opts.timeout,
            min_gap_px=opts.min_gap,
            max_nodes=opts.max_nodes,
        )
    except (OSError, json.JSONDecodeError, ValueError, UIReproductionError, UICausalProbeError) as exc:
        payload={"schema_version":"ui-causal-isolation-v1","error":str(exc),"error_code":"invalid_ui_causal_isolation_request"}
        print(json.dumps(payload, indent=2) if opts.as_json else f"[PLW Error] {exc}", file=sys.stderr)
        return 2
    if opts.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print("# [PLW UI Causal Isolation V1]")
        print(f"# State: {result.get('isolation_state')} | support={result.get('summary',{}).get('counterfactual_support_count',0)}")
        for row in result.get("ranked_candidates", [])[:8]:
            print(f"# {row.get('causal_evidence_state')} {row.get('role')} {row.get('structural_path')}")
        print("# Boundary: counterfactual symptom sensitivity is causal support, not unique root-cause proof or truth.")
    return 0


def cmd_ui_fix_plan(args: List[str]) -> int:
    parser = _PlwArgumentParser(prog="plw ui fix-plan")
    parser.add_argument("diagnosis")
    parser.add_argument("isolation")
    parser.add_argument("--candidate-id")
    parser.add_argument("--max-proposals", type=int, default=3)
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--out")
    opts = _parse_cli_args(parser, args)
    try:
        diagnosis = json.loads(Path(opts.diagnosis).read_text(encoding="utf-8"))
        isolation = json.loads(Path(opts.isolation).read_text(encoding="utf-8"))
        result = build_bounded_ui_fix_plan(diagnosis, isolation, candidate_id=opts.candidate_id, max_proposals=opts.max_proposals)
        if opts.out:
            Path(opts.out).write_text(json.dumps(result, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
            result["fix_plan_written_to"] = opts.out
    except (OSError, json.JSONDecodeError, ValueError, UIFixError) as exc:
        payload={"schema_version":"ui-bounded-fix-plan-v1","error":str(exc),"error_code":"invalid_ui_fix_plan_request"}
        print(json.dumps(payload, indent=2) if opts.as_json else f"[PLW Error] {exc}", file=sys.stderr)
        return 2
    if opts.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print("# [PLW Bounded UI Fix Plan V1]")
        print(f"# Candidate: {result.get('candidate_id')} | proposals={result.get('summary',{}).get('proposal_count',0)}")
        for row in result.get("proposals", [])[:8]:
            print(f"# {row.get('proposal_id')} {row.get('role')} {row.get('structural_path')}")
        print("# Boundary: plan is read-only; PLW does not mutate source. Apply the smallest justified source change externally, then run `plw ui verify-fix`.")
    return 0


def cmd_ui_verify_fix(args: List[str]) -> int:
    parser = _PlwArgumentParser(prog="plw ui verify-fix")
    parser.add_argument("diagnosis")
    parser.add_argument("fix_plan")
    parser.add_argument("--root", required=True, help="post-fix candidate project root")
    parser.add_argument("--candidate-id")
    parser.add_argument("--proposal-id")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--html-file")
    source.add_argument("--url")
    parser.add_argument("--browser")
    parser.add_argument("--min-gap", type=float, default=0.0)
    parser.add_argument("--setup-js")
    parser.add_argument("--timeout", type=int, default=20)
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--no-resources", action="store_true")
    parser.add_argument("--max-nodes", type=int, default=5000)
    opts = _parse_cli_args(parser, args)
    try:
        diagnosis = json.loads(Path(opts.diagnosis).read_text(encoding="utf-8"))
        fix_plan = json.loads(Path(opts.fix_plan).read_text(encoding="utf-8"))
        graph = hott_kernel._build_kernel_graph(opts.root)
        ownership = analyze_angular_ownership(graph, read_resources=not opts.no_resources)
        result = verify_bounded_ui_fix(
            diagnosis, fix_plan, angular_ownership=ownership,
            candidate_id=opts.candidate_id, proposal_id=opts.proposal_id,
            url=opts.url, html_file=opts.html_file, setup_js_file=opts.setup_js,
            browser=opts.browser, timeout_seconds=opts.timeout,
            min_gap_px=opts.min_gap, max_nodes=opts.max_nodes,
        )
    except (OSError, json.JSONDecodeError, ValueError, UIReproductionError, UIFixError) as exc:
        payload={"schema_version":"ui-post-fix-verification-v1","error":str(exc),"error_code":"invalid_ui_fix_verification_request"}
        print(json.dumps(payload, indent=2) if opts.as_json else f"[PLW Error] {exc}", file=sys.stderr)
        return 2
    if opts.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print("# [PLW Post-Fix Exact-Scenario Verification V1]")
        print(f"# State: {result.get('verification_state')} | reason={result.get('reason')}")
        print(f"# Target: {result.get('structural_path')} | proposal={result.get('proposal_id')}")
        print("# Boundary: exact-scenario fix verification is not full regression proof, postcondition proof, stable promotion, or truth commit.")
    return 0


def cmd_ui_capture_script(args: List[str]) -> int:
    parser=_PlwArgumentParser(prog="plw ui capture-script")
    parser.add_argument("root", nargs="?", default=".")
    parser.add_argument("--root", default=None, dest="root_flag")
    parser.add_argument("--revision", required=True)
    parser.add_argument("--state", default="default")
    parser.add_argument("--fixture", default="default")
    parser.add_argument("--max-nodes", type=int, default=5000)
    parser.add_argument("--no-resources", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts=_parse_cli_args(parser, args)
    opts.root = opts.root_flag if opts.root_flag is not None else opts.root
    try:
        graph=hott_kernel._build_kernel_graph(opts.root)
        ownership=analyze_angular_ownership(graph, read_resources=not opts.no_resources)
        script=build_browser_capture_script(
            code_revision=opts.revision,
            graph_content_signature=ownership.get("graph_content_signature"),
            angular_ownership_digest=ownership.get("ownership_digest"),
            ui_state=opts.state, data_fixture=opts.fixture, max_nodes=opts.max_nodes,
        )
    except UIMapperError as exc:
        print(f"[PLW Error] {exc}",file=sys.stderr); return 2
    if opts.as_json:
        print(json.dumps({
            "schema_version":"ui-capture-script-v1",
            "capture_contract":"geometry-snapshot-v1",
            "scan_root":opts.root,
            "graph_content_signature":ownership.get("graph_content_signature"),
            "angular_ownership_digest":ownership.get("ownership_digest"),
            "javascript":script,
            "execution":"evaluate javascript in the target page/browser context and save the returned object as JSON",
            "authority":{"browser_executed_by_command":False,"source_mutated":False,"truth_committed":False},
        },indent=2,ensure_ascii=False))
    else:
        print(script)
    return 0


def cmd_ui_static(args: List[str]) -> int:
    """Locate Angular UI source witnesses without a browser or geometry snapshot."""
    parser = _PlwArgumentParser(prog="plw ui static")
    parser.add_argument("query")
    parser.add_argument("root", nargs="?", default=".")
    parser.add_argument("--root", default=None, dest="root_flag")
    parser.add_argument("--selector")
    parser.add_argument("--max-candidates", type=int, default=8)
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    if opts.root != "." and opts.root_flag is None and os.path.isdir(opts.query) and not os.path.isdir(opts.root):
        opts.root, opts.query = opts.query, opts.root
    opts.root = opts.root_flag if opts.root_flag is not None else opts.root
    try:
        graph = hott_kernel._build_kernel_graph(opts.root)
        result = static_ui_reference(opts.query, graph,
                                     selector=opts.selector, max_candidates=opts.max_candidates)
    except ValueError as exc:
        print(json.dumps({"error": str(exc), "error_code": "invalid_static_ui_query"})
              if opts.as_json else f"[PLW Error] {exc}", file=sys.stderr)
        return 2
    if opts.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        decision = result["decision"]
        print("# [PLW UI Static Reference]")
        print("# Status: " + decision["status"])
        print("# Candidates: " + str(decision["matching_candidate_count"]))
        for item in result["candidates"]:
            t_line = item.get("template_line")
            d_line = item.get("template_declaration_line")
            loc_suffix = (
                f":{t_line}"
                if t_line is not None
                else (f"@decl:{d_line}" if d_line is not None else "")
            )
            el = item["element"]
            label = el["label"]
            attrs = el.get("attributes") or {}
            ev_attr_keys = list(((item.get("match_evidence") or {}).get("attribute_terms") or {}).keys())
            shown_attrs = []
            for key in ev_attr_keys + ["aria-label", "title", "id", "name", "routerlink", "class"]:
                if key in attrs and key not in {k for k, _ in shown_attrs}:
                    val = str(attrs[key]).strip()
                    if val:
                        shown_attrs.append((key, val[:48]))
                if len(shown_attrs) >= 2:
                    break
            attr_note = (
                " [" + ", ".join(f"{k}={v!r}" for k, v in shown_attrs) + "]"
                if shown_attrs and (not label or ev_attr_keys)
                else ""
            )
            print(
                f"- {item['component_file']} -> {item['template_file']}{loc_suffix} "
                f"{el['tag']} {label!r}{attr_note}"
            )
        print("# Runtime geometry: UNOBSERVED; browser execution: false")
    return 0


def cmd_ui(args: List[str]) -> int:
    if not args:
        print("Usage: plw ui <static|map|inspect|scenarios|diff|hunt|diagnose|reproduce|probe-plan|isolate|fix-plan|verify-fix|capture-script> ...", file=sys.stderr); return 2
    sub,args=args[0],args[1:]
    if sub in ("-h", "--help"):
        print("Usage: plw ui <static|map|inspect|scenarios|diff|hunt|diagnose|reproduce|probe-plan|isolate|fix-plan|verify-fix|capture-script> ...")
        return 0
    if sub == "static": return cmd_ui_static(args)
    if sub == "map": return cmd_ui_map(args)
    if sub == "inspect": return cmd_ui_inspect(args)
    if sub in {"scenarios", "scenario-map", "scenario_map", "responsive"}: return cmd_ui_scenarios(args)
    if sub in {"diff", "geometry-diff", "geometry_diff", "compare"}: return cmd_ui_diff(args)
    if sub in {"hunt", "bugs", "bug-hunt", "bug_hunt", "bug-hunter", "bug_hunter"}: return cmd_ui_hunt(args)
    if sub in {"diagnose", "diagnosis", "cross-domain", "cross_domain", "trace-bug", "trace_bug"}: return cmd_ui_diagnose(args)
    if sub in {"reproduce", "reproduction", "runtime-reproduce", "runtime_reproduce"}: return cmd_ui_reproduce(args)
    if sub in {"probe-plan", "probe_plan", "causal-plan", "causal_plan"}: return cmd_ui_probe_plan(args)
    if sub in {"isolate", "causal-isolate", "causal_isolate", "root-cause-probe", "root_cause_probe"}: return cmd_ui_isolate(args)
    if sub in {"fix-plan", "fix_plan", "bounded-fix", "bounded_fix"}: return cmd_ui_fix_plan(args)
    if sub in {"verify-fix", "verify_fix", "post-fix", "post_fix"}: return cmd_ui_verify_fix(args)
    if sub in {"capture-script","capture_script"}: return cmd_ui_capture_script(args)
    # Track 3: dispatch errors follow the --json contract.
    _cli_error(f"unknown ui subcommand: {sub}", "invalid_arguments", as_json="--json" in args, rc=2)
    return 2


def cmd_ui_reference(args: List[str]) -> int:
    """Validate geometry↔code reference state or expose practical UI mapping subcommands."""
    # Track 4 (H5): "static" routes to cmd_ui_static via cmd_ui —
    # without it, `ui-reference static …` fell through to the snapshot
    # parser and died with "requires <snapshot.json>".
    if args and args[0] in {"static", "map", "inspect", "scenarios", "scenario-map", "scenario_map", "responsive", "diff", "geometry-diff", "geometry_diff", "compare", "hunt", "bugs", "bug-hunt", "bug_hunt", "bug-hunter", "bug_hunter", "diagnose", "diagnosis", "cross-domain", "cross_domain", "trace-bug", "trace_bug", "reproduce", "reproduction", "runtime-reproduce", "runtime_reproduce", "probe-plan", "probe_plan", "causal-plan", "causal_plan", "isolate", "causal-isolate", "causal_isolate", "root-cause-probe", "root_cause_probe", "fix-plan", "fix_plan", "bounded-fix", "bounded_fix", "verify-fix", "verify_fix", "post-fix", "post_fix", "capture-script", "capture_script"}:
        return cmd_ui(args)
    parsed = _parse_ui_reference_args(args, command="ui-reference", allow_store_dir=False)
    if parsed is None:
        return 2
    resolved = _resolve_geometry_query_positionals(parsed, "ui-reference")
    if resolved is None:
        return 2
    snapshot_path, root, as_json = resolved
    if not _apply_ui_reference_cache_mode(parsed["cache_mode"], as_json=as_json):
        return 2
    try:
        payload, graph, ownership = _load_ui_reference_inputs(
            snapshot_path, root, read_resources=bool(parsed["read_resources"]),
        )
        result = build_ui_reference_state(payload, ownership)
    except GeometrySnapshotError as exc:
        error = {
            "schema_version": "ui-reference-v1",
            "error": str(exc),
            "error_code": "invalid_geometry_snapshot",
            "source_mutated": False,
            "runtime_executed": False,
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
        geometry = result.get("geometry", {}).get("summary", {})
        corr = result.get("correspondence", {}).get("summary", {})
        static = result.get("correspondence", {}).get("static_context", {})
        print("# [PLW UI Reference State]")
        print(f"# Scenario: {result.get('scenario_id')}")
        print(f"# Geometry nodes: {geometry.get('node_count', 0)} | inside viewport: {geometry.get('fully_inside_viewport_count', 0)}")
        print(f"# Correspondence: exact={corr.get('exact_count', 0)} structural={corr.get('structural_count', 0)} unresolved={corr.get('unresolved_count', 0)}")
        print(f"# Static snapshot bound: {static.get('static_snapshot_bound', False)}")
        print("# Boundary: validated geometry payload + correspondence reference only; no browser execution, behavior proof, mutation authority, or truth commit.")
    return 0


def cmd_runtime_ui_reference(args: List[str]) -> int:
    """Bind one F125 UI reference state to verified F123 capture provenance."""
    parsed = _parse_ui_reference_args(args, command="runtime-ui-reference", allow_store_dir=True)
    if parsed is None:
        return 2
    positional = parsed["positional"]
    if len(positional) not in (2, 3):
        print("[PLW Error] runtime-ui-reference requires <lease-id> <snapshot.json> and accepts at most one root path", file=sys.stderr)
        return 2
    lease_id, snapshot_path = positional[0], positional[1]
    root = parsed.get("root_flag") or (positional[2] if len(positional) == 3 else ".")
    as_json = bool(parsed["as_json"])
    if not _apply_ui_reference_cache_mode(parsed["cache_mode"], as_json=as_json):
        return 2
    try:
        payload, graph, ownership = _load_ui_reference_inputs(
            snapshot_path, root, read_resources=bool(parsed["read_resources"]),
        )
        result = build_runtime_ui_reference_state(
            payload, ownership, lease_id, store_dir=parsed["store_dir"],
        )
    except GeometrySnapshotError as exc:
        error = {
            "schema_version": "runtime-ui-reference-v1",
            "error": str(exc),
            "error_code": "invalid_geometry_snapshot",
            "source_mutated": False,
            "runtime_executed_by_this_query": False,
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
        capture = result.get("runtime_capture", {})
        ui_ref = result.get("ui_reference", {})
        corr = ui_ref.get("correspondence", {}).get("summary", {})
        print("# [PLW Runtime UI Reference State]")
        print(f"# Scenario: {result.get('scenario_id')}")
        print(f"# Runtime capture: {capture.get('proof_class')} | reason={capture.get('reason')}")
        print(f"# Correspondence: exact={corr.get('exact_count', 0)} structural={corr.get('structural_count', 0)} unresolved={corr.get('unresolved_count', 0)}")
        print("# Boundary: verified adapter observation provenance only; this query performs no runtime execution and proves no geometry correctness, behavior, mutation authority, or truth.")
    return 0


def _geometric_impact_parser(prog: str):
    """Shared argparse parser for geometric-impact-shaped args (D2).

    Used by _parse_geometric_impact_args and _parse_validation_plan_args
    (the old plan parser forwarded everything but its two options to
    the geometric parser; one combined parse keeps --json/--root
    working in any position instead of two passes).
    """
    parser = _PlwArgumentParser(prog=prog)
    parser.add_argument("positional", nargs="*")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--no-resources", action="store_true")
    parser.add_argument("--cache-mode", default=None)
    parser.add_argument("--store-dir", default=None)
    parser.add_argument("--lease-id", default=None)
    parser.add_argument("--constraints", default=None, dest="constraints_path")
    parser.add_argument("--proximity", type=float, default=None, dest="proximity_px")
    parser.add_argument("--focus", action="append", default=None, dest="focus_ui_ids")
    parser.add_argument("--root", default=None, dest="root_flag")
    return parser


def _geometric_impact_parsed(opts) -> Dict[str, Any]:
    return {
        "cache_mode": opts.cache_mode, "store_dir": opts.store_dir,
        "lease_id": opts.lease_id, "constraints_path": opts.constraints_path,
        "proximity_px": opts.proximity_px, "focus_ui_ids": opts.focus_ui_ids or [],
        "as_json": opts.as_json, "read_resources": not opts.no_resources,
        "positional": opts.positional, "root_flag": opts.root_flag,
    }


def _parse_geometric_impact_args(args: List[str]) -> Optional[Dict[str, Any]]:
    # Track 3: argparse via the shared wrapper (was a manual loop).
    return _geometric_impact_parsed(
        _parse_cli_args(_geometric_impact_parser("plw geometric-impact"), args))


def cmd_geometric_impact(args: List[str]) -> int:
    """Evaluate explicit geometry constraints and project selected surfaces to topology."""
    parsed = _parse_geometric_impact_args(args)
    if parsed is None:
        return 2
    resolved = _resolve_geometry_query_positionals(parsed, "geometric-impact")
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
        result = build_targeted_geometric_impact(
            ui_reference, ownership, graph, query,
            focus_ui_ids=parsed["focus_ui_ids"],
            proximity_px=parsed["proximity_px"],
            runtime_capture=runtime_capture,
        )
    except (GeometrySnapshotError, GeometricImpactError) as exc:
        error = {
            "schema_version": "geometric-impact-v1",
            "error": str(exc),
            "error_code": "invalid_geometric_impact_query",
            "source_mutated": False,
            "runtime_executed_by_query": False,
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
        evidence = result.get("geometric_evidence", {}).get("summary", {})
        projection = result.get("impact_projection", {})
        selection = result.get("selection", {})
        capture = result.get("runtime_capture", {})
        print("# [PLW Targeted Geometric Impact]")
        print(f"# Scenario: {result.get('scenario_id')}")
        print(f"# Selected UI: {len(selection.get('selected_ui_ids', []))} | omitted geometry nodes: {selection.get('omitted_geometry_nodes', 0)}")
        print(f"# Constraints: satisfied={evidence.get('satisfied_count', 0)} violated={evidence.get('violated_count', 0)} unresolved={evidence.get('unresolved_count', 0)}")
        print(f"# Projected component files: {projection.get('projected_component_file_count', 0)} | unresolved UI owners: {projection.get('unresolved_ui_count', 0)}")
        if capture.get("provided"):
            print(f"# Runtime capture provenance: {capture.get('proof_class')}")
        print("# Boundary: geometric facts and declared constraints are reference evidence only; no browser execution, behavior proof, mutation authority, or truth commit.")
    return 0
