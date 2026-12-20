"""Core codebase inspection & structural diagnostics (topology, mermaid, analyze, impact, outline, brief, cycle-break, establish, synthesize, steer)."""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

from core.observation_schema import attention_level as _attention_level
from core.observation_schema import enrich_correlations as _enrich_correlations
from core.observation_schema import enrich_findings as _enrich_findings
from core.kernel import runtime as _rt
from core.kernel.runtime import (
    CODEBASE_SCHEMA_VERSION,
    ENCODER_AVAILABLE,
    MERMAID_GRAPH_AVAILABLE,
    REGISTRY_AVAILABLE,
    SHARED_GRAPH_AVAILABLE,
    STEERING_AVAILABLE,
    TARGET_TOPOLOGY_AVAILABLE,
    TOPO_QUERIES_AVAILABLE,
    _analysis_status,
    _build_kernel_graph,
    _build_topology_engine_layer,
    _engine_lead_impact_for,
    _generate_mermaid_diagram,
    _kernel_error,
    _run_kernel_analyzers,
    _set_graph_cache_mode,
    _utc_timestamp,
    _validate_output_mode,
    _validate_scan_root,
    build_target_topology_orientation,
    encode_topological_invariants,
    establish_baseline,
    get_structural_analyzers,
    query_brief,
    query_impact,
    query_importers,
    query_outline,
    steer_decoder,
)

def kernel_topology(
    scan_root: str = ".",
    *,
    top_n: int = 8,
    include_edges: bool = False,
    full_engine: bool = False,
    full_engine_edges: bool = False,
    cache_mode: Optional[str] = None,
    include_engine: bool = True,
) -> Dict[str, Any]:
    """Bounded first-contact topology orientation for an unfamiliar target repo."""
    if not SHARED_GRAPH_AVAILABLE or not TARGET_TOPOLOGY_AVAILABLE:
        return {"error": "target topology bootstrap is unavailable", "available": False}
    root_error = _validate_scan_root(scan_root)
    if root_error:
        return root_error
    if isinstance(top_n, bool) or not isinstance(top_n, int) or not 1 <= top_n <= 50:
        return _kernel_error(
            "invalid_topology_limit",
            "Topology top_n must be an integer between 1 and 50.",
            top_n=top_n, minimum=1, maximum=50,
        )
    if cache_mode is not None:
        cache_err = _set_graph_cache_mode(cache_mode)
        if cache_err:
            return cache_err
    graph = _build_kernel_graph(scan_root)
    engine_layer = (
        _build_topology_engine_layer(
            scan_root,
            graph,
            full_engine=full_engine,
            full_engine_edges=full_engine_edges,
        )
        if include_engine
        else None
    )
    try:
        orientation = build_target_topology_orientation(
            graph, top_n=top_n, include_edges=include_edges, engine_layer=engine_layer
        )
    except ValueError as exc:
        return _kernel_error("invalid_topology_request", str(exc))
    # Full per-file reach inventory (stage 3): topology used to expose
    # only top-N hubs; the map now carries every file's reach row.
    reach: List[Dict[str, Any]] = []
    try:
        from codebase.topology_analyzers import reach_rows as _reach_rows
    except ImportError:
        try:
            from topology_analyzers import reach_rows as _reach_rows
        except ImportError:
            _reach_rows = None
    if _reach_rows is not None:
        # Same enrichment as check's reach inventory: stable
        # observation_id + observation_class + attention, so delta
        # consumers read topology and check rows identically.
        reach = _enrich_findings(
            "topo.reach",
            {"findings": [], "inventory": _reach_rows(graph)},
            graph,
        ).get("inventory", [])
    return {
        "schema_version": "4.3.0-target-topology",
        "mode": "topology",
        "scan_root": scan_root,
        "graph_cache": graph.get("cache", {}),
        "target_orientation": orientation,
        "reach": reach,
        "authority": {
            "read_only": True,
            "selects_PLW_capability": False,
            "mutate_source": False,
            "execute_runtime": False,
            "commit_truth": False,
        },
    }


def kernel_mermaid(
    scan_root: str = ".",
    *,
    depth: int = 1,
    focus: Optional[str] = None,
    direction: str = "LR",
    max_nodes: int = 24,
    include_tests: bool = False,
) -> Dict[str, Any]:
    """Generate a multi-depth Mermaid architecture & dependency diagram from SharedGraph."""
    if not SHARED_GRAPH_AVAILABLE or not TARGET_TOPOLOGY_AVAILABLE or not MERMAID_GRAPH_AVAILABLE:
        return {"error": "mermaid topology generator is unavailable", "available": False}
    root_error = _validate_scan_root(scan_root)
    if root_error:
        return root_error
    return _generate_mermaid_diagram(
        scan_root,
        depth=depth,
        focus=focus,
        direction=direction,
        max_nodes=max_nodes,
        include_tests=include_tests,
        graph_builder=_build_kernel_graph,
        orientation_builder=build_target_topology_orientation,
        impact_querier=query_impact if TOPO_QUERIES_AVAILABLE else None,
        outline_querier=query_outline if TOPO_QUERIES_AVAILABLE else None,
        signature_fn=globals().get("graph_content_signature"),
        error_factory=_kernel_error,
    )


_CHECK_FINDINGS_LIMIT = 100


_CHECK_COMPACT_FINDINGS_LIMIT = 10


_CHECK_LIMIT_AUTO = object()


_SUPPRESSIONS_APPLIED_LIMIT = 100


def _coverage_summary(
    graph: Dict[str, Any],
    analyzer_output: Dict[str, Any],
    requested_analyzers: Optional[List[str]],
) -> Dict[str, Any]:
    """Coverage block for unified_summary: file accounting from the
    graph build plus analyzer/suppression surfaces for this run.

    ``analyzers_not_run`` is registry − run − failed with a reason
    per analyzer; a requested name the registry does not know is
    listed as ``unknown_analyzer`` (it also appears in
    ``analyzer_errors``) instead of vanishing. ``suppressions_applied``
    is always present, capped with declared count/total (full total),
    ``items_returned`` (items actually carried), and truncated flag.
    """
    coverage = dict(graph.get("coverage") or {})
    if not coverage:
        total = int((graph.get("summary") or {}).get("total_files", 0) or 0)
        coverage = {
            "definition": (
                "graph supplied without coverage accounting; counts "
                "derived from total_files only, excluded/failed unknown"
            ),
            "accounting_available": False,
            "files_discovered": total,
            "files_analyzed": total,
            "files_excluded": 0,
            "files_failed": 0,
            "excluded_by_reason": {},
            "failed_by_reason": {},
            "unsupported_extension": {"count": None, "examples": []},
            "invariant_holds": None,
        }

    results = analyzer_output.get("results", {}) or {}
    errors = analyzer_output.get("errors", {}) or {}
    try:
        from core.analyzer_registry import ANALYZER_REGISTRY, get_available_analyzers

        registry = list(get_available_analyzers())
        categories = {
            name: (ANALYZER_REGISTRY.get(name) or {}).get("category")
            for name in registry
        }
    except Exception:
        registry = []
        categories = {}
    not_run: List[Dict[str, Any]] = []
    for name in registry:
        if name in results or name in errors:
            continue
        reason = (
            "not_requested_opt_in"
            if categories.get(name) == "performance"
            else "not_requested"
        )
        not_run.append({"analyzer": name, "reason": reason})
    for name in requested_analyzers or []:
        if name not in registry:
            not_run.append({"analyzer": name, "reason": "unknown_analyzer"})
    not_run.sort(key=lambda item: item["analyzer"])
    coverage["analyzers_not_run"] = not_run
    # Formal check 2026-12-21: the coverage invariant stands on an
    # upstream accounting assumption, so verify it from the printed
    # counts (also for foreign graphs whose coverage predates the
    # field) and warn visibly instead of letting it break silently.
    # Always recompute: a stale field on a foreign block must not
    # outrank the printed counts. None stays None only when there
    # is no accounting to verify (fallback above).
    if coverage.get("accounting_available") is not False:
        coverage["invariant_holds"] = (
            coverage.get("files_discovered")
            == (coverage.get("files_analyzed") or 0)
            + (coverage.get("files_excluded") or 0)
            + (coverage.get("files_failed") or 0)
        )
    warnings = []
    if coverage.get("invariant_holds") is False:
        warnings.append(
            "coverage invariant broken: files_discovered "
            f"{coverage.get('files_discovered')} != analyzed "
            f"{coverage.get('files_analyzed')} + excluded "
            f"{coverage.get('files_excluded')} + failed "
            f"{coverage.get('files_failed')}; candidate accounting "
            "does not match the partitioned files"
        )
    config_cov = coverage.get("config")
    if not isinstance(config_cov, dict):
        config_cov = {}
    if config_cov:
        config_cov["invariant_holds"] = (
            config_cov.get("discovered")
            == (config_cov.get("platform_convention") or 0)
            + (config_cov.get("literal_referenced") or 0)
            + (config_cov.get("unreferenced") or 0)
            + (config_cov.get("excluded_lockfile") or 0)
        )
    if config_cov.get("invariant_holds") is False:
        warnings.append(
            "config coverage invariant broken: discovered "
            f"{config_cov.get('discovered')} != platform "
            f"{config_cov.get('platform_convention')} + literal "
            f"{config_cov.get('literal_referenced')} + unreferenced "
            f"{config_cov.get('unreferenced')} + excluded_lockfile "
            f"{config_cov.get('excluded_lockfile')}"
        )
    coverage["warnings"] = warnings

    applied: List[Dict[str, Any]] = []
    for result in results.values():
        if not isinstance(result, dict):
            continue
        for entry in (result.get("summary") or {}).get("calibrated_suppressed") or []:
            if not isinstance(entry, dict):
                continue
            applied.append({
                "analyzer": entry.get("analyzer"),
                "rule_type": entry.get("rule_type"),
                "file_pattern": entry.get("file_pattern"),
                "type": entry.get("type"),
                "file": entry.get("target"),
            })
    applied.sort(key=lambda e: (str(e["analyzer"]), str(e["file"]), str(e["type"])))
    returned = applied[:_SUPPRESSIONS_APPLIED_LIMIT]
    # count/total are the full applied total; items_returned is how
    # many items this envelope actually carries after the cap.
    coverage["suppressions_applied"] = {
        "count": len(applied),
        "total": len(applied),
        "items_returned": len(returned),
        "truncated": len(applied) > _SUPPRESSIONS_APPLIED_LIMIT,
        "items": returned,
    }
    return coverage


def kernel_analyze(
    scan_root: str = ".",
    analyzer_names: Optional[List[str]] = None,
    output_mode: str = "full",
    findings_limit: Any = _CHECK_LIMIT_AUTO,
    compact: bool = False,
    include_perf: bool = False,
) -> Dict[str, Any]:
    """
    Orkestrasi penuh: build SharedGraph + run analyzers + synthesize.

    Output modes:
    - "full"     : semua data termasuk shared_graph (default)
    - "summary"  : hanya unified_summary + counts
    - "findings" : findings analyzers + summary, tanpa shared_graph
    - "graph"    : hanya shared_graph (tanpa file_map), tanpa analyzers
    """
    if not SHARED_GRAPH_AVAILABLE:
        return {"error": "shared_graph module not found", "available": False}

    root_error = _validate_scan_root(scan_root)
    if root_error:
        return root_error
    output_error = _validate_output_mode(
        output_mode,
        ("full", "summary", "findings", "graph"),
    )
    if output_error:
        return output_error

    # Step 1: Build SharedGraph (1x scan, 1x graph build)
    shared_graph = _rt._resolve_hook("_build_kernel_graph", _build_kernel_graph)(scan_root)

    # Mode graph: langsung return tanpa jalankan analyzers
    if output_mode == "graph":
        graph_output = {k: v for k, v in shared_graph.items() if k != "file_map"}
        return {
            "schema_version": "5.0.0-kernel",
            "mode": "graph",
            "scan_root": scan_root,
            "graph_cache": shared_graph.get("cache", {}),
            "shared_graph": graph_output,
        }

    # Step 2: Run analyzers (structural topo.* + hott.* by default; perf.* is opt-in)
    if REGISTRY_AVAILABLE:
        effective_analyzers = analyzer_names
        if effective_analyzers is None and not include_perf:
            effective_analyzers = get_structural_analyzers()
        analyzer_output = _rt._resolve_hook("_run_kernel_analyzers", _run_kernel_analyzers)(shared_graph, effective_analyzers)
    else:
        analyzer_output = {"results": {}, "errors": {}, "analyzers_run": 0}

    # Step 3: Build unified summary
    coverage = _coverage_summary(shared_graph, analyzer_output, analyzer_names)
    unified_summary = {
        "total_files": shared_graph["summary"]["total_files"],
        "total_edges": shared_graph["summary"]["total_edges"],
        "total_boundaries": shared_graph["summary"]["total_boundaries"],
        "total_type_shapes": shared_graph["summary"]["total_type_shapes"],
        "entrypoint_count": shared_graph["summary"]["entrypoint_count"],
        "test_file_count": shared_graph["summary"]["test_file_count"],
        "total_findings": sum(
            len(r.get("findings", []))
            for r in analyzer_output.get("results", {}).values()
        ),
        **_observation_surface_summary(analyzer_output, shared_graph),
        "analyzers_run": analyzer_output.get("analyzers_run", 0),
        "analyzers_failed": analyzer_output.get("analyzers_failed", 0),
        "analyzer_errors": analyzer_output.get("errors", {}),
        "coverage": coverage,
        **_analysis_status(
            shared_graph["summary"]["total_files"],
            analyzer_output.get("analyzers_failed", 0),
            int(coverage.get("files_failed", 0) or 0),
        ),
    }
    # Type-only SCC count rides the summary (not a finding): check
    # readers saw runtime cycles only and read type-only cycles as
    # absent. Source is the manifold summary when it ran; otherwise
    # the topology projection of the same graph.
    _manifold_summary = (
        (analyzer_output.get("results", {}).get("hott.manifold", {}) or {})
        .get("summary", {})
    )
    if "type_only_cyclic_sccs" in _manifold_summary:
        unified_summary["type_only_cyclic_sccs"] = int(
            _manifold_summary["type_only_cyclic_sccs"] or 0
        )
    elif TARGET_TOPOLOGY_AVAILABLE:
        unified_summary["type_only_cyclic_sccs"] = int(
            build_target_topology_orientation(shared_graph)
            .get("inventory", {})
            .get("type_only_cyclic_sccs", 0)
            or 0
        )
    cal_graph = shared_graph.get("calibration")
    if isinstance(cal_graph, dict) and cal_graph.get("present"):
        cal_sup_total = sum(
            int((r.get("summary") or {}).get("calibrated_suppressed_count", 0))
            for r in analyzer_output.get("results", {}).values()
            if isinstance(r, dict)
        )
        # Suppression rules that suppressed zero findings in this run
        # are stale too (pattern still matches files, finding gone);
        # only analyzers that ran can judge their rules. A rule whose
        # pattern already matches zero files is counted once, in the
        # graph audit above.
        _file_stale_patterns = {
            rule.get("file_pattern")
            for rule in (cal_graph.get("stale_rules") or [])
            if isinstance(rule, dict)
            and rule.get("section") == "suppress_findings"
        }
        cal_suppression_stale_rules = [
            rule
            for r in analyzer_output.get("results", {}).values()
            if isinstance(r, dict)
            for rule in (
                (r.get("summary") or {}).get(
                    "calibration_suppression_stale_rules"
                )
                or []
            )
            if rule.get("file_pattern") not in _file_stale_patterns
        ]
        # Suppression rules naming an analyzer that no longer exists
        # (e.g. topo.risk, removed in stage 3) match zero findings by
        # construction: stale, stated instead of silently inert. A
        # rule naming a known analyzer that did not run (opt-in
        # perf.* in a structural check, or a partial --analyzers
        # selection) is not judged — same guard as _policy_summary.
        _ran_analyzers = set(analyzer_output.get("results", {}).keys())
        try:
            from core.analyzer_registry import get_available_analyzers

            _known_analyzers = set(get_available_analyzers())
        except Exception:
            _known_analyzers = set(_ran_analyzers)
        for rule in cal_graph.get("suppress_findings") or []:
            if not isinstance(rule, dict):
                continue
            if rule.get("analyzer") in _ran_analyzers:
                continue
            if rule.get("analyzer") in _known_analyzers:
                continue  # known analyzer did not run: not judged
            if rule.get("file_pattern") in _file_stale_patterns:
                continue
            cal_suppression_stale_rules.append({
                "section": "suppress_findings",
                "analyzer": rule.get("analyzer"),
                "file_pattern": rule.get("file_pattern"),
                "rule_type": rule.get("rule_type"),
                "reason": "matched_zero_findings",
            })
        unified_summary["calibration_present"] = True
        unified_summary["calibration_valid"] = bool(cal_graph.get("valid"))
        unified_summary["calibration_digest"] = cal_graph.get("digest")
        unified_summary["calibrated_suppressed_count"] = cal_sup_total
        policy_stale_rules = (
            (unified_summary.get("policy") or {}).get("stale_rules") or []
        )
        # A policy rule whose file_pattern matches zero source files
        # is already counted once in the graph audit above
        # (cal_graph stale_count); its match-level stale entry here
        # is the same rule, not a second stale rule.
        _file_stale_policy_ids = {
            rule.get("rule_id")
            for rule in (cal_graph.get("stale_rules") or [])
            if isinstance(rule, dict)
            and rule.get("section") == "policy_rules"
        }
        if _file_stale_policy_ids:
            policy_stale_rules = [
                rule
                for rule in policy_stale_rules
                if rule.get("rule_id") not in _file_stale_policy_ids
            ]
        unified_summary["calibration_stale_count"] = (
            int(cal_graph.get("stale_count", 0) or 0)
            + len(cal_suppression_stale_rules)
            + len(policy_stale_rules)
        )
        unified_summary["calibration_suppression_stale_rules"] = (
            cal_suppression_stale_rules
        )
        unified_summary["calibration_policy_stale_rules"] = policy_stale_rules
        # Stale fail rules gate --fail-on-policy (formal policy check
        # 2026-12-21): a fail rule that can never match — typo
        # analyzer, dead file_pattern — must not exit 0. Union of
        # match-level and file-level staleness, deduped by rule id.
        # File-level staleness is judged from paths alone, so a dead
        # pattern gates even when its analyzer is known but did not
        # run; the not-run exemption covers match-level judgment only.
        _stale_fail_ids = {
            rule.get("rule_id")
            for rule in policy_stale_rules
            if isinstance(rule, dict) and rule.get("verdict") == "fail"
        } | {
            rule.get("rule_id")
            for rule in (cal_graph.get("stale_rules") or [])
            if isinstance(rule, dict)
            and rule.get("section") == "policy_rules"
            and rule.get("verdict") == "fail"
        }
        unified_summary["calibration_policy_stale_fail_count"] = len(
            _stale_fail_ids
        )

    if findings_limit is _CHECK_LIMIT_AUTO:
        effective_limit: Optional[int] = (
            _CHECK_COMPACT_FINDINGS_LIMIT if compact else _CHECK_FINDINGS_LIMIT
        )
    else:
        effective_limit = findings_limit

    raw_graph_cache = shared_graph.get("cache", {}) or {}
    raw_analyzer_cache = analyzer_output.get("cache", {}) or {}
    if compact:
        graph_cache = {
            k: raw_graph_cache[k]
            for k in ("mode", "status", "cache_key", "graph_content_signature")
            if k in raw_graph_cache
        }
        analyzer_cache = {
            k: raw_analyzer_cache[k]
            for k in ("status", "cache_key", "source_cache_key", "cache_path")
            if k in raw_analyzer_cache
        }
    else:
        graph_cache = raw_graph_cache
        analyzer_cache = raw_analyzer_cache

    base: Dict[str, Any] = {
        # Stage 4 schema bump: no built-in severity anywhere on the
        # observation surface; verdicts only from declared policy.
        "schema_version": "5.0.0-kernel",
        "mode": "analyze",
        "output_mode": output_mode,
        "scan_root": scan_root,
        "timestamp": _utc_timestamp(),
        "graph_cache": graph_cache,
        "analyzer_cache": analyzer_cache,
    }
    if compact:
        base["compact"] = True

    # Step 4: Filter output berdasarkan mode
    if output_mode == "summary":
        base["unified_summary"] = unified_summary
        top_findings, findings_truncated = _top_check_findings(
            analyzer_output, limit=effective_limit, compact=compact
        )
        base["findings"] = top_findings
        base["findings_truncated"] = findings_truncated
        # Explicit surfaces the auditor used to dig out of the cache:
        # orphan files and the full per-file reach inventory.
        base["orphan_files"] = sorted(
            f.get("file")
            for f in (
                analyzer_output.get("results", {})
                .get("topo.orphan", {})
                .get("findings", [])
            )
            if f.get("file")
        )
        reach_result = analyzer_output.get("results", {}).get("topo.reach", {})
        if isinstance(reach_result, dict) and reach_result.get("inventory"):
            base["reach"] = reach_result["inventory"]
            base["reach_summary"] = reach_result.get("summary", {})
        if compact:
            base["detail_contract"] = {
                "compact": True,
                "findings_limit": effective_limit,
                "cycle_basis_cap": 2,
                "omitted_cache_fields": [
                    "graph_cache.stat_trust_boundary",
                    "graph_cache.cache_path",
                    "analyzer_cache.analyzers_*",
                ],
                "full_output_hint": "omit --compact (or inspect analyzer_cache.cache_path) to retrieve full check envelope",
            }
        return base

    elif output_mode == "findings":
        base["analyzers"] = analyzer_output
        base["unified_summary"] = unified_summary
        return base

    else:  # "full"
        graph_output = {k: v for k, v in shared_graph.items() if k != "file_map"}
        base["shared_graph"] = graph_output
        base["analyzers"] = analyzer_output
        base["unified_summary"] = unified_summary
        return base


def _observation_surface_summary(
    analyzer_output: Dict[str, Any],
    graph: Any = None,
) -> Dict[str, Any]:
    """Stage-4 counts: findings exclude inventory; attention from
    declared combination rules; verdicts only from declared policy."""
    by_attention = {"strong": 0, "notable": 0, "none": 0}
    by_type: Dict[str, int] = {}
    inventory_count = 0
    inventory_counts: Dict[str, int] = {}
    for result in analyzer_output.get("results", {}).values():
        if not isinstance(result, dict):
            continue
        for item in result.get("inventory") or []:
            inventory_count += 1
            itype = (
                str(item.get("type", "unknown"))
                if isinstance(item, dict)
                else "unknown"
            )
            inventory_counts[itype] = inventory_counts.get(itype, 0) + 1
        for finding in result.get("findings", []):
            level = _attention_level(finding)
            if level in by_attention:
                by_attention[level] += 1
            ftype = str(finding.get("type", "unknown"))
            by_type[ftype] = by_type.get(ftype, 0) + 1
    return {
        "observation_surface": {
            "total_findings_meaning": (
                "observations only; inventory kinds and per-file reach "
                "excluded; no built-in severity (schema 5.0.0-kernel, "
                "not comparable with earlier totals)"
            ),
            "inventory_count": inventory_count,
            "inventory_counts": dict(sorted(inventory_counts.items())),
            "findings_by_attention": by_attention,
            "findings_by_type": dict(sorted(by_type.items())),
        },
        "policy": _policy_summary(analyzer_output, graph),
    }


def _policy_summary(
    analyzer_output: Dict[str, Any], graph: Any = None
) -> Dict[str, Any]:
    """Declared-policy verdict counts (stage 4).

    Always present, even with zero rules declared, so the absence of
    a project policy never reads as a pass: observations are counted
    by type/attention regardless, and this block states plainly that
    no verdict rule exists.

    Verdicts are split by surface (findings / inventory /
    correlations): a rule matching inventory rows raises those rows
    to strong attention and its fail verdicts gate --fail-on-policy
    exactly like finding verdicts -- the project declared it -- but
    the split keeps that visible instead of blending map rows into
    the observation count.

    A declared rule matching zero items this run is stale
    (matched_zero_items), judged by matching, not by winning the
    first-match assignment, so overlapping rules are not stale. A
    rule naming a known analyzer that did not run (e.g. opt-in
    perf.* in a structural check) is not judged; a rule naming an
    analyzer that does not exist (typo) matches nothing by
    construction and is stale.
    """
    items = []  # (analyzer, surface, item)
    for analyzer_name, result in analyzer_output.get("results", {}).items():
        if not isinstance(result, dict):
            continue
        for item in result.get("findings") or []:
            if isinstance(item, dict):
                items.append((str(analyzer_name), "findings", item))
        for item in result.get("inventory") or []:
            if isinstance(item, dict):
                items.append((str(analyzer_name), "inventory", item))
    if isinstance(graph, dict):
        correlations = _enrich_correlations(
            _detect_cross_analyzer_correlations(graph, analyzer_output), graph
        )
        for item in correlations or []:
            if isinstance(item, dict):
                items.append(("cross_analyzer", "correlations", item))

    matched = {"findings": 0, "inventory": 0, "correlations": 0}
    verdicts = {"fail": 0, "warn": 0}
    split = {
        surface: {"fail": 0, "warn": 0}
        for surface in ("findings", "inventory", "correlations")
    }
    for _analyzer, surface, item in items:
        policy = item.get("policy")
        if isinstance(policy, dict):
            matched[surface] += 1
            if policy.get("verdict") in verdicts:
                verdicts[policy["verdict"]] += 1
                split[surface][policy["verdict"]] += 1

    rules = []
    calibration = graph.get("calibration") if isinstance(graph, dict) else None
    if isinstance(calibration, dict) and calibration.get("valid"):
        rules = [
            rule for rule in (calibration.get("policy_rules") or [])
            if isinstance(rule, dict)
        ]

    stale_rules = []
    if rules:
        from core.project_calibration import policy_rule_matches

        scan_root = str(graph.get("scan_root") or ".") if isinstance(graph, dict) else "."
        ran = set(analyzer_output.get("results", {}).keys()) | {"cross_analyzer"}
        try:
            from core.analyzer_registry import get_available_analyzers

            known = set(get_available_analyzers()) | {"cross_analyzer"}
        except Exception:
            known = set(ran)
        for rule in rules:
            selector = str(rule.get("analyzer") or "")
            if selector and selector in known and selector not in ran:
                continue  # known analyzer did not run: not judged
            if any(
                policy_rule_matches(rule, analyzer, item, scan_root)
                for analyzer, _surface, item in items
            ):
                continue
            stale_rules.append({
                "section": "policy_rules",
                "rule_id": rule.get("id"),
                "verdict": rule.get("verdict"),
                "analyzer": rule.get("analyzer") or None,
                "type": rule.get("type") or None,
                "file_pattern": rule.get("file_pattern") or None,
                "reason": "matched_zero_items",
            })

    return {
        "rules_declared": len(rules),
        "matched": sum(matched.values()),
        "matched_findings": matched["findings"],
        "matched_inventory": matched["inventory"],
        "matched_correlations": matched["correlations"],
        "verdicts": verdicts,
        "fail_findings": split["findings"]["fail"],
        "fail_inventory": split["inventory"]["fail"],
        "fail_correlations": split["correlations"]["fail"],
        "warn_findings": split["findings"]["warn"],
        "warn_inventory": split["inventory"]["warn"],
        "warn_correlations": split["correlations"]["warn"],
        "stale_count": len(stale_rules),
        "stale_fail_count": sum(
            1 for rule in stale_rules if rule.get("verdict") == "fail"
        ),
        "stale_rules": stale_rules,
    }


def _top_check_findings(
    analyzer_output: Dict[str, Any],
    limit: Optional[int] = _CHECK_FINDINGS_LIMIT,
    compact: bool = False,
) -> tuple:
    """Flatten actionable findings for the `plw check --json` envelope.

    Returns notable+strong observations (stage 3: attention from
    declared rules, not legacy severity), each tagged with its
    analyzer, in a deterministic order (attention, analyzer, file/node,
    full JSON), bounded to `limit` with a truncation flag
    (`limit=None` means uncapped). Inventory and attention-none
    observations stay in the analyzer cache / inventory surface.
    Orphans are notable, so they are explicit here, not cache archaeology.

    Selection (G6): one finding per analyzer per round, in sorted
    analyzer order, each analyzer's findings in declared order
    internally — so no single analyzer can fill the envelope alone
    (the old global sort let `perf.async` take all 100 slots). The
    selected set is re-sorted by the documented order before it is
    returned, so the envelope stays sorted; only its membership is
    fair across analyzers.
    """
    rank = {"strong": 0, "notable": 1}

    def _order(f):
        return (
            rank.get(_attention_level(f), 1),
            f.get("analyzer", ""),
            f.get("file", "") or f.get("node", ""),
            json.dumps(f, sort_keys=True, ensure_ascii=False),
        )

    by_analyzer = {}
    for name, result in analyzer_output.get("results", {}).items():
        items = []
        for finding in result.get("findings", []):
            if _attention_level(finding) not in rank:
                continue
            item = dict(finding)
            item.setdefault("analyzer", name)
            raw_basis = item.get("cycle_basis")
            if isinstance(raw_basis, list):
                basis_cap = 2 if compact else 5
                compacted_basis = []
                for entry in raw_basis[:basis_cap]:
                    if isinstance(entry, dict) and (
                        "witness_edges" in entry or "vertices" in entry
                    ):
                        compacted = {
                            k: v
                            for k, v in entry.items()
                            if k not in ("witness_edges", "vertices")
                        }
                        if isinstance(entry.get("witness_edges"), list):
                            compacted["witness_edge_count"] = len(entry["witness_edges"])
                        compacted_basis.append(compacted)
                    else:
                        compacted_basis.append(entry)
                item["cycle_basis"] = compacted_basis
                if len(raw_basis) > basis_cap:
                    item["cycle_basis_omitted_count"] = len(raw_basis) - basis_cap
                    item["cycle_basis_truncated"] = True
            items.append(item)
        if items:
            items.sort(key=_order)
            by_analyzer[name] = items

    total = sum(len(v) for v in by_analyzer.values())
    selected = []
    names = sorted(by_analyzer)
    round_idx = 0
    while (limit is None or len(selected) < limit) and any(
        round_idx < len(by_analyzer[n]) for n in names
    ):
        for name in names:
            if limit is not None and len(selected) >= limit:
                break
            items = by_analyzer[name]
            if round_idx < len(items):
                selected.append(items[round_idx])
        round_idx += 1
    selected.sort(key=_order)
    return selected, (limit is not None and total > limit)


def kernel_impact(
    scan_root: str,
    target_file: str,
    output_mode: str = "full",
) -> Dict[str, Any]:
    """Targeted impact analysis via SharedGraph."""
    if not SHARED_GRAPH_AVAILABLE or not TOPO_QUERIES_AVAILABLE:
        return {"error": "required modules not available"}

    root_error = _validate_scan_root(scan_root)
    if root_error:
        return root_error
    output_error = _validate_output_mode(output_mode, ("full", "summary"))
    if output_error:
        return output_error

    graph = _build_kernel_graph(scan_root)
    result = query_impact(graph, target_file)

    if output_mode == "summary":
        summary_payload: Dict[str, Any] = {
            "schema_version": "3.0.0-kernel",
            "mode": "impact",
            "graph_cache": graph.get("cache", {}),
            "target": result.get("target"),
            "requested_target": result.get("requested_target", target_file),
            "target_resolution": result.get("target_resolution"),
            "exists": result.get("exists"),
            "change_risk_level": result.get("change_risk_level"),
            "affected_entrypoints": result.get("affected_entrypoints", []),
            "downstream_count": result.get("downstream_count", 0),
            "upstream_count": result.get("upstream_count", 0),
            "target_fan_in": result.get("target_fan_in", 0),
        }
        if result.get("candidate_targets"):
            summary_payload["candidate_targets"] = result.get("candidate_targets", [])
        if "error" in result:
            summary_payload["error"] = result["error"]
        return summary_payload

    engine_target = (
        str(result.get("target"))
        if result.get("exists") and result.get("target")
        else target_file
    )
    engine_lead_impact = _engine_lead_impact_for(scan_root, graph, engine_target)

    return {
        "schema_version": "3.0.0-kernel",
        "mode": "impact",
        "graph_cache": graph.get("cache", {}),
        "engine_lead_impact": engine_lead_impact,
        **result,
    }


def kernel_importers(
    scan_root: str,
    target_file: str,
) -> Dict[str, Any]:
    """Reverse file edges via SharedGraph: who imports this file."""
    if not SHARED_GRAPH_AVAILABLE or not TOPO_QUERIES_AVAILABLE:
        return {"error": "required modules not available"}
    root_error = _validate_scan_root(scan_root)
    if root_error:
        return root_error
    graph = _build_kernel_graph(scan_root)
    result = query_importers(graph, target_file)
    return {
        "schema_version": "3.0.0-kernel",
        "mode": "importers",
        "graph_cache": graph.get("cache", {}),
        **result,
    }


def kernel_outline(
    scan_root: str,
    target_file: str,
) -> Dict[str, Any]:
    """Targeted outline extraction via SharedGraph."""
    if not SHARED_GRAPH_AVAILABLE or not TOPO_QUERIES_AVAILABLE:
        return {"error": "required modules not available"}

    root_error = _validate_scan_root(scan_root)
    if root_error:
        return root_error

    graph = _build_kernel_graph(scan_root)
    result = query_outline(graph, target_file)

    return {
        "schema_version": "3.0.0-kernel",
        "mode": "outline",
        "graph_cache": graph.get("cache", {}),
        **result,
    }


def kernel_brief(
    scan_root: str,
    target_file: str,
    output_mode: str = "full",
) -> Dict[str, Any]:
    """Targeted brief (outline + impact) via SharedGraph."""
    if not SHARED_GRAPH_AVAILABLE or not TOPO_QUERIES_AVAILABLE:
        return {"error": "required modules not available"}

    root_error = _validate_scan_root(scan_root)
    if root_error:
        return root_error
    output_error = _validate_output_mode(output_mode, ("full", "summary"))
    if output_error:
        return output_error

    graph = _build_kernel_graph(scan_root)
    result = query_brief(graph, target_file)

    if output_mode == "summary":
        impact_data = result.get("impact", {})
        outline_data = result.get("outline", {})
        summary_payload: Dict[str, Any] = {
            "schema_version": "3.0.0-kernel",
            "mode": "brief",
            "graph_cache": graph.get("cache", {}),
            "file": result.get("file"),
            "requested_target": result.get("requested_target", target_file),
            "target_resolution": result.get("target_resolution"),
            "exists": result.get("exists"),
            "export_count": outline_data.get("stats", {}).get("export_count", 0),
            "import_count": outline_data.get("stats", {}).get("import_count", 0),
            "change_risk_level": impact_data.get("change_risk_level"),
            "affected_entrypoints": impact_data.get("affected_entrypoints", []),
            "downstream_count": impact_data.get("downstream_count", 0),
        }
        if result.get("candidate_targets"):
            summary_payload["candidate_targets"] = result.get("candidate_targets", [])
        if "error" in result:
            summary_payload["error"] = result["error"]
        return summary_payload

    return {
        "schema_version": "3.0.0-kernel",
        "mode": "brief",
        "graph_cache": graph.get("cache", {}),
        **result,
    }


def kernel_cycle_break(
    scan_root: str,
    target_file: Optional[str] = None,
    output_mode: str = "full",
) -> Dict[str, Any]:
    """Targeted cycle-break advisor and Feedback Arc Set plan via SharedGraph."""
    if not SHARED_GRAPH_AVAILABLE:
        return {"error": "required modules not available"}

    root_error = _validate_scan_root(scan_root)
    if root_error:
        return root_error
    output_error = _validate_output_mode(output_mode, ("full", "summary"))
    if output_error:
        return output_error

    graph = _build_kernel_graph(scan_root)
    from codebase.cycle_break import analyze_cycle_breaks
    advisor_result = analyze_cycle_breaks(graph)

    plan = advisor_result.get("summary", {})
    advisories = advisor_result.get("advisories", [])

    target_norm: Optional[str] = None
    if target_file:
        target_norm = os.path.normpath(target_file).replace("\\", "/")
        if target_norm.startswith("./"):
            target_norm = target_norm[2:]
        resolved_cb_target: Optional[str] = None
        try:
            from codebase.topology_analyzers import _resolve_query_target
            resolved_cb_target, _, _ = _resolve_query_target(
                target_norm,
                set(graph.get("vertices", [])),
                scan_root=scan_root,
            )
        except Exception:
            resolved_cb_target = None
        match_tokens = [target_norm]
        if resolved_cb_target and resolved_cb_target not in match_tokens:
            match_tokens.append(resolved_cb_target)
        # Filter advisories and cuts affecting target_file
        advisories = [
            adv for adv in advisories
            if any(any(tok in node for tok in match_tokens) for node in adv.get("cycle", []))
        ]
        recommended_cuts = [
            cut for cut in plan.get("recommended_cuts", [])
            if any(tok in cut.get("source", "") or tok in cut.get("target", "") for tok in match_tokens)
        ]
        optional_type_only_cuts = [
            cut for cut in plan.get("optional_type_only_cuts", [])
            if any(tok in cut.get("source", "") or tok in cut.get("target", "") for tok in match_tokens)
        ]
        plan = {
            **plan,
            "target_filtered": True,
            "target_file": target_norm,
            "cycles_affecting_target": len(advisories),
            "runtime_cycles_affecting_target": sum(1 for a in advisories if not a.get("is_type_only")),
            "type_only_cycles_affecting_target": sum(1 for a in advisories if a.get("is_type_only")),
            "cuts_affecting_target": len(recommended_cuts),
            "recommended_cuts": recommended_cuts,
            "optional_type_only_cuts": optional_type_only_cuts,
        }

    if output_mode == "summary":
        out: Dict[str, Any] = {
            "schema_version": CODEBASE_SCHEMA_VERSION,
            "mode": "cycle_break",
            "scan_root": scan_root,
            "graph_cache": graph.get("cache", {}),
            "summary": plan,
        }
        if target_norm is not None:
            out["target"] = target_norm
        return out

    out = {
        "schema_version": CODEBASE_SCHEMA_VERSION,
        "mode": "cycle_break",
        "scan_root": scan_root,
        "graph_cache": graph.get("cache", {}),
        "summary": plan,
        "advisories": advisories,
    }
    if target_norm is not None:
        out["target"] = target_norm
    return out


def kernel_establish(
    scan_root: str = ".",
    baseline_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Establish topological baseline via decoder_steering."""
    if not STEERING_AVAILABLE:
        return {"error": "steering module not available"}
    root_error = _validate_scan_root(scan_root)
    if root_error:
        return root_error
    graph = _rt._resolve_hook("_build_kernel_graph", _build_kernel_graph)(scan_root)
    analyzer_output = _rt._resolve_hook("_run_kernel_analyzers", _run_kernel_analyzers)(
        graph,
        ["hott.manifold", "topo.test_reachability"],
    )
    result = establish_baseline(
        scan_root,
        baseline_path,
        shared_graph=graph,
        analyzer_output=analyzer_output,
    )
    return {
        "schema_version": "3.0.0-kernel",
        "graph_cache": graph.get("cache", {}),
        "analyzer_cache": analyzer_output.get("cache", {}),
        **result,
    }


def _detect_cross_analyzer_correlations(
    graph: Dict[str, Any],
    analyzer_output: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Deteksi korelasi lintas analyzer (gluing synthesis)."""
    correlations: List[Dict[str, Any]] = []
    results = analyzer_output.get("results", {})

    # 1. Isomorphic types across boundaries. Since stage 3 the
    # isomorphism entries live in inventory, aggregated per shape
    # signature (one entry, member list) — reading only findings
    # silently killed this correlation. Emit one correlation per
    # (signature, unordered boundary pair), never one per type pair,
    # so a large same-shape family cannot explode the surface.
    iso_block = results.get("hott.isomorphism", {})
    iso_entries = [
        entry
        for entry in (
            list(iso_block.get("findings") or [])
            + list(iso_block.get("inventory") or [])
        )
        if isinstance(entry, dict)
        and entry.get("type") == "structural_isomorphism"
    ]
    if iso_entries:
        file_to_boundary = graph.get("file_to_boundary", {}) or {}
        # Normalize aggregated entries and legacy pair entries (old
        # analyzer cache) into signature -> {(name, file)} members.
        signatures: Dict[tuple, Dict[str, Any]] = {}
        for entry in iso_entries:
            members = entry.get("members")
            if not (isinstance(members, list) and members):
                members = [
                    {
                        "name": (entry.get("space_a") or {}).get("name"),
                        "file": entry.get("file"),
                    },
                    {
                        "name": (entry.get("space_b") or {}).get("name"),
                        "file": entry.get("file_b"),
                    },
                ]
            props = entry.get("shape_signature") or entry.get("properties")
            if not isinstance(props, list):
                props = (entry.get("space_a") or {}).get("properties") or []
            # Canonicalize at this cache boundary: props are a set, so
            # order/duplicates carry no meaning. Without sort+dedup an
            # aggregated entry (sorted) and a legacy entry (reversed)
            # for the same shape land in two buckets, correlations go
            # missing, and the published shape_signature depends on
            # which entry arrived first. Properties publish from the
            # canonical key, never from first-seen order. The str()
            # coercion is deliberate at this cache boundary: props are
            # property names (strings), and a legacy/foreign entry
            # carrying a non-string prop (e.g. 1) should merge with
            # its string form ("1") rather than crash the bucket key
            # or split the shape; rejecting it would silently drop
            # the correlation. Same coercion as the grouping
            # fallback in analyze_isomorphism.
            key = tuple(sorted({str(p) for p in props}))
            bucket = signatures.setdefault(key, {
                "properties": list(key),
                "members": {},
                "confidence": 0.0,
            })
            # Legacy pair entries for one signature may carry
            # differing confidences; take the max so the result
            # does not depend on cache entry order.
            try:
                entry_confidence = float(
                    entry.get("isomorphism_confidence") or 0.0
                )
            except (TypeError, ValueError):
                entry_confidence = 0.0
            bucket["confidence"] = max(
                bucket["confidence"], entry_confidence
            )
            for member in members:
                if not isinstance(member, dict):
                    continue
                name = str(member.get("name") or "")
                mfile = str(member.get("file") or "")
                if name and mfile:
                    bucket["members"][(mfile, name)] = {
                        "name": name,
                        "file": mfile,
                    }
        for key in sorted(signatures):
            bucket = signatures[key]
            members = [
                bucket["members"][k] for k in sorted(bucket["members"])
            ]
            if len(members) < 2:
                continue
            by_boundary: Dict[str, List[Dict[str, Any]]] = {}
            for member in members:
                boundary = str(
                    file_to_boundary.get(member["file"]) or ""
                )
                by_boundary.setdefault(boundary, []).append(member)
            boundaries = sorted(by_boundary)
            for i, boundary_a in enumerate(boundaries):
                for boundary_b in boundaries[i:]:
                    group_a = by_boundary[boundary_a]
                    group_b = by_boundary[boundary_b]
                    if boundary_a == boundary_b:
                        if len(group_a) < 2:
                            continue
                        rep_a, rep_b = group_a[0], group_a[1]
                        pair_count = len(group_a) * (len(group_a) - 1) // 2
                    else:
                        rep_a, rep_b = group_a[0], group_b[0]
                        pair_count = len(group_a) * len(group_b)
                    correlations.append({
                        "type": "boundary_isomorphism",
                        "file": rep_a["file"],
                        "file_b": rep_b["file"],
                        "type_name_a": rep_a["name"],
                        "type_name_b": rep_b["name"],
                        "boundary_a": boundary_a or None,
                        "boundary_b": boundary_b or None,
                        "shape_signature": bucket["properties"],
                        "member_count": len(members),
                        "pair_count": pair_count,
                        "isomorphism_confidence": bucket["confidence"],
                        "observation": (
                            f"{len(members)} type spaces share one shape "
                            f"({len(bucket['properties'])} properties); "
                            f"{pair_count} isomorphic pair(s) between "
                            f"boundary '{boundary_a or '(none)'}' and "
                            f"'{boundary_b or '(none)'}' "
                            f"(e.g. '{rep_a['name']}' ({rep_a['file']}) and "
                            f"'{rep_b['name']}' ({rep_b['file']})). "
                            f"Type duplication correlates with boundary surface."
                        ),
                    })

    # 2. Orphan files with performance issues
    orphan_res = results.get("topo.orphan", {}).get("findings", [])
    orphan_files = {f.get("file") for f in orphan_res if f.get("file")}
    if orphan_files:
        for analyzer_name in ("perf.async", "perf.cache", "perf.deopt", "perf.gc"):
            for finding in results.get(analyzer_name, {}).get("findings", []):
                f_path = finding.get("file")
                if f_path and f_path in orphan_files and _attention_level(finding) in ("strong", "notable"):
                    correlations.append({
                        "type": "orphan_with_issues",
                        "file": f_path,
                        "analyzer": analyzer_name,
                        "issue_type": finding.get("type"),
                        "observation": f"Orphan file '{f_path}' also has a {finding.get('type')} observation from '{analyzer_name}'.",
                    })

    # 3+4. Reach combinations, derived from graph facts (stage 3:
    # topo.risk findings no longer exist to derive them from).
    metadata = graph.get("node_metadata", {})
    test_reachability = results.get("topo.test_reachability", {})
    unreachable_from_tests = set(test_reachability.get("unreachable_sources", []))
    for f_path in sorted(metadata.keys()):
        meta = metadata[f_path]
        if meta.get("is_test"):
            continue
        fan_in = meta.get("fan_in", 0)
        is_entrypoint = bool(meta.get("is_entrypoint"))
        if is_entrypoint and fan_in >= 3:
            correlations.append({
                "type": "entrypoint_hub",
                "type_aliases": ["entrypoint_high_risk"],
                "file": f_path,
                "fan_in": fan_in,
                "fan_out": meta.get("fan_out", 0),
                "is_entrypoint": True,
                "reasons": ["is_entrypoint", "hub_fan_in>=3"],
                "observation": (
                    f"Entrypoint '{f_path}' is also a hub "
                    f"(fan_in={fan_in}): combination signal, not a verdict."
                ),
            })
        if (is_entrypoint or fan_in >= 3) and f_path in unreachable_from_tests:
            correlations.append({
                "type": "reach_without_test_path",
                "type_aliases": ["change_risk_without_test_path"],
                "file": f_path,
                "fan_in": fan_in,
                "fan_out": meta.get("fan_out", 0),
                "is_entrypoint": is_entrypoint,
                "reasons": (
                    (["is_entrypoint"] if is_entrypoint else [])
                    + (["hub_fan_in>=3"] if fan_in >= 3 else [])
                    + ["no_test_path"]
                ),
                "test_model": "static_test_import_reachability",
                "observation": (
                    f"'{f_path}' has entrypoint/hub reach but no static import "
                    "path from a supported test file. This is not runtime coverage evidence."
                ),
            })

    correlations.sort(key=lambda c: (
        c.get("type", ""), c.get("file", ""), c.get("file_b", ""),
        str(c.get("boundary_a") or ""), str(c.get("boundary_b") or ""),
        json.dumps(c.get("shape_signature") or []),
    ))
    return correlations


def kernel_synthesize(
    scan_root: str = ".",
    output_mode: str = "full",
    analyzer_names: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Synthesis: SEMUA 13 analyzer + fingerprint + correlations.
    Menggunakan analyzer_registry.
    """
    if not SHARED_GRAPH_AVAILABLE or not REGISTRY_AVAILABLE:
        return {"error": "required modules not available", "available": False}

    root_error = _validate_scan_root(scan_root)
    if root_error:
        return root_error
    output_error = _validate_output_mode(
        output_mode,
        ("full", "summary", "findings"),
    )
    if output_error:
        return output_error

    # Step 1: Build SharedGraph (1x scan)
    graph = _rt._resolve_hook("_build_kernel_graph", _build_kernel_graph)(scan_root)

    # Step 2: Run ALL 13 analyzers
    analyzer_output = _rt._resolve_hook("_run_kernel_analyzers", _run_kernel_analyzers)(graph, analyzer_names)
    results = analyzer_output.get("results", {})

    # Step 3: Fingerprint via invariant_encoder
    fingerprint = None
    if ENCODER_AVAILABLE:
        enc_res = encode_topological_invariants(
            scan_root,
            shared_graph=graph,
            analyzer_output=analyzer_output,
        )
        if enc_res.get("available"):
            fingerprint = enc_res.get("topological_fingerprint")

    if not fingerprint and "hott.manifold" in results:
        manifold_data = results["hott.manifold"].get("manifold", {})
        fingerprint = {
            "signature_hash": "sha256:unknown",
            "complexity_score": manifold_data.get("complexity_score", 0.0),
            "structural_archetype": manifold_data.get("structural_archetype", "unknown"),
        }

    # Step 4: Correlations (health score deleted in stage 3: a single
    # weighted verdict number is not a reference-machine surface;
    # counts per type/attention replace it).
    total_files = graph.get("summary", {}).get("total_files", 0)
    correlations = _enrich_correlations(
        _detect_cross_analyzer_correlations(graph, analyzer_output), graph
    )

    # Step 5: Unified summary
    coverage = _coverage_summary(graph, analyzer_output, analyzer_names)
    unified_summary = {
        "total_files": total_files,
        "total_edges": graph.get("summary", {}).get("total_edges", 0),
        "total_boundaries": graph.get("summary", {}).get("total_boundaries", 0),
        "total_type_shapes": graph.get("summary", {}).get("total_type_shapes", 0),
        "entrypoint_count": graph.get("summary", {}).get("entrypoint_count", 0),
        "test_file_count": graph.get("summary", {}).get("test_file_count", 0),
        "total_findings": sum(len(r.get("findings", [])) for r in results.values()),
        **_observation_surface_summary(analyzer_output, graph),
        "correlation_count": len(correlations),
        "analyzers_run": analyzer_output.get("analyzers_run", 0),
        "analyzers_failed": analyzer_output.get("analyzers_failed", 0),
        "analyzer_errors": analyzer_output.get("errors", {}),
        "coverage": coverage,
        **_analysis_status(
            total_files,
            analyzer_output.get("analyzers_failed", 0),
            int(coverage.get("files_failed", 0) or 0),
        ),
    }

    if output_mode == "summary":
        return {
            "schema_version": "5.0.0-kernel",
            "mode": "synthesize",
            "scan_root": scan_root,
            "graph_cache": graph.get("cache", {}),
            "analyzer_cache": analyzer_output.get("cache", {}),
            "fingerprint": fingerprint,
            "correlations": correlations,
            "unified_summary": unified_summary,
        }
    elif output_mode == "findings":
        return {
            "schema_version": "5.0.0-kernel",
            "mode": "synthesize",
            "scan_root": scan_root,
            "graph_cache": graph.get("cache", {}),
            "analyzer_cache": analyzer_output.get("cache", {}),
            "fingerprint": fingerprint,
            "correlations": correlations,
            "unified_summary": unified_summary,
            "analyzers": analyzer_output,
        }
    else:  # "full"
        graph_output = {k: v for k, v in graph.items() if k != "file_map"}
        return {
            "schema_version": "5.0.0-kernel",
            "mode": "synthesize",
            "scan_root": scan_root,
            "graph_cache": graph.get("cache", {}),
            "analyzer_cache": analyzer_output.get("cache", {}),
            "shared_graph": graph_output,
            "fingerprint": fingerprint,
            "correlations": correlations,
            "unified_summary": unified_summary,
            "analyzers": analyzer_output,
        }


def kernel_steer(
    scan_root: str = ".",
    baseline_path: Optional[str] = None,
    output_mode: str = "full",
) -> Dict[str, Any]:
    """Topological decoder steering via decoder_steering."""
    if not STEERING_AVAILABLE:
        return {"error": "steering module not available"}

    root_error = _validate_scan_root(scan_root)
    if root_error:
        return root_error
    output_error = _validate_output_mode(output_mode, ("full", "summary"))
    if output_error:
        return output_error

    graph = _rt._resolve_hook("_build_kernel_graph", _build_kernel_graph)(scan_root)
    analyzer_output = _rt._resolve_hook("_run_kernel_analyzers", _run_kernel_analyzers)(
        graph,
        ["hott.manifold", "topo.test_reachability"],
    )
    result = steer_decoder(
        scan_root,
        baseline_path,
        shared_graph=graph,
        analyzer_output=analyzer_output,
    )

    if output_mode == "summary":
        return {
            "schema_version": "3.0.0-kernel",
            "mode": "steer",
            "scan_root": scan_root,
            "graph_cache": graph.get("cache", {}),
            "analyzer_cache": analyzer_output.get("cache", {}),
            "baseline": result.get("baseline"),
            "summary": result.get("summary"),
            "steering_signals": result.get("steering_signals"),
            "cycle_semantics": result.get("cycle_semantics"),
            "test_topology": result.get("test_topology"),
            "steering_prompt_block": result.get("steering_prompt_block"),
        }

    return {
        "schema_version": "3.0.0-kernel",
        "mode": "steer",
        "graph_cache": graph.get("cache", {}),
        "analyzer_cache": analyzer_output.get("cache", {}),
        **result,
    }
