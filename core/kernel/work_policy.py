"""Work & policy orchestration: target resolution, evidence needs, capability matching, work projections, and kernel_work."""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from core.kernel import runtime as _rt
from core.kernel.runtime import (
    ADAPTIVE_WORK_AVAILABLE,
    AGENT_COMMUNICATION_AVAILABLE,
    CAPABILITY_SELECTION_AVAILABLE,
    CLAIM_OBLIGATIONS_AVAILABLE,
    DEFAULT_BUDGET_TOKENS,
    DEFAULT_MAX_HOPS,
    EVIDENCE_NEEDS_AVAILABLE,
    MAX_BUDGET_TOKENS,
    MAX_HOPS,
    MIN_BUDGET_TOKENS,
    SEMANTIC_AFFORDANCE_AVAILABLE,
    TARGET_RESOLUTION_AVAILABLE,
    TARGET_TOPOLOGY_AVAILABLE,
    WORK_DEPTHS,
    WORK_GOALS,
    _bind_memory_scope_to_scan,
    _build_kernel_graph,
    _build_topology_engine_layer,
    _kernel_error,
    _resolve_engine_target_files,
    _run_kernel_analyzers,
    _validate_scan_root,
    build_adaptive_work_plan,
    build_agent_decision_frame,
    build_capability_selection,
    build_evidence_need_derivation,
    build_target_resolution,
    build_target_topology_orientation,
    build_ui_agent_handoff,
    build_work_semantics,
    classify_claim_intent,
    normalize_skill_handoff,
    query_brief,
    select_work_findings,
)
from core.kernel.inspection import (
    _observation_surface_summary,
)
from core.kernel.context_pack import (
    kernel_context,
)

def kernel_resolve_target(
    scan_root: str,
    task: str,
    *,
    target_files: Optional[List[str]] = None,
    top_n: int = 8,
    neighborhood_limit: int = 8,
) -> Dict[str, Any]:
    """Resolve task-relevant graph nodes without selecting a PLW capability."""
    if not TARGET_RESOLUTION_AVAILABLE:
        return {"error": "target resolution is unavailable", "available": False}
    root_error = _validate_scan_root(scan_root)
    if root_error:
        return root_error
    if not isinstance(task, str) or not task.strip():
        return _kernel_error("empty_target_resolution_task", "Target resolution requires a non-empty task.")
    try:
        graph = _build_kernel_graph(scan_root)
        resolution = build_target_resolution(
            graph, task, explicit_targets=target_files or None,
            top_n=top_n, neighborhood_limit=neighborhood_limit,
        )
    except (TypeError, ValueError) as exc:
        return _kernel_error("invalid_target_resolution_request", str(exc))
    return {
        "schema_version": "4.4.0-target-resolution",
        "mode": "resolve-target",
        "task": task,
        "scan_root": scan_root,
        "target_resolution": resolution,
        "authority": {
            "semantic_ownership_proven": False,
            "selects_PLW_capability": False,
            "execute_runtime": False,
            "mutate_source": False,
            "commit_truth": False,
        },
    }


def kernel_evidence_needs(
    scan_root: str,
    task: str,
    *,
    target_files: Optional[List[str]] = None,
    top_n: int = 8,
    neighborhood_limit: int = 8,
) -> Dict[str, Any]:
    """Derive target-grounded technical evidence needs without selecting a capability."""
    if not EVIDENCE_NEEDS_AVAILABLE or not TARGET_RESOLUTION_AVAILABLE:
        return {"error": "evidence-need derivation is unavailable", "available": False}
    root_error = _validate_scan_root(scan_root)
    if root_error:
        return root_error
    if not isinstance(task, str) or not task.strip():
        return _kernel_error("empty_evidence_need_task", "Evidence-need derivation requires a non-empty task.")
    try:
        graph = _build_kernel_graph(scan_root)
        resolution = build_target_resolution(
            graph, task, explicit_targets=target_files or None,
            top_n=top_n, neighborhood_limit=neighborhood_limit,
        )
        derivation = build_evidence_need_derivation(graph, task, resolution)
    except (TypeError, ValueError) as exc:
        return _kernel_error("invalid_evidence_need_request", str(exc))
    return {
        "schema_version": "4.5.0-evidence-needs",
        "mode": "evidence-needs",
        "task": task,
        "scan_root": scan_root,
        "target_resolution": resolution,
        "evidence_need_derivation": derivation,
        "authority": derivation.get("authority", {}),
    }


def kernel_capability_match(
    scan_root: str,
    task: str,
    *,
    target_files: Optional[List[str]] = None,
    top_n: int = 8,
    neighborhood_limit: int = 8,
) -> Dict[str, Any]:
    """Project candidate capabilities from target-grounded evidence needs."""
    if not CAPABILITY_SELECTION_AVAILABLE or not EVIDENCE_NEEDS_AVAILABLE or not TARGET_RESOLUTION_AVAILABLE:
        return {"error": "capability matching is unavailable", "available": False}
    root_error = _validate_scan_root(scan_root)
    if root_error:
        return root_error
    if not isinstance(task, str) or not task.strip():
        return _kernel_error("empty_capability_match_task", "Capability matching requires a non-empty task.")
    try:
        graph = _build_kernel_graph(scan_root)
        resolution = build_target_resolution(
            graph, task, explicit_targets=target_files or None,
            top_n=top_n, neighborhood_limit=neighborhood_limit,
        )
        derivation = build_evidence_need_derivation(graph, task, resolution)
        selection = build_capability_selection(derivation)
    except (TypeError, ValueError) as exc:
        return _kernel_error("invalid_capability_match_request", str(exc))
    return {
        "schema_version": "4.6.0-capability-match",
        "mode": "capability-match",
        "task": task,
        "scan_root": scan_root,
        "target_resolution": resolution,
        "evidence_need_derivation": derivation,
        "capability_selection": selection,
        "authority": selection.get("authority", {}),
    }


def _work_ledger_projection(value: Any) -> Dict[str, Any]:
    """Keep a recoverable ledger pointer without returning the stored payload."""
    if not isinstance(value, dict):
        return {}
    return {
        key: value.get(key)
        for key in ("available", "id", "decision_id", "lineage_id", "command", "reason")
        if key in value
    }


def _work_context_projection(context: Dict[str, Any], full_detail: bool, scan_root: str = ".") -> Dict[str, Any]:
    """Project context for an ordinary work call; deep mode preserves the full API."""
    if full_detail:
        return context
    budget = context.get("budget") or {}
    allocation = budget.get("allocation") or {}
    roles = context.get("evidence_roles") or {}
    source_roles = roles.get("source") or {}
    memory_roles = roles.get("memory") or {}
    truth_delivery = context.get("truth_delivery") or {}
    return {
        "schema_version": context.get("schema_version"),
        "context_status": context.get("context_status"),
        "context_block": str(context.get("context_block", "")).replace(
            os.path.abspath(scan_root).rstrip(os.sep) + os.sep, ""
        ),
        "selection": context.get("selection", {}),
        "budget": {
            "requested_estimated_tokens": budget.get("requested_estimated_tokens"),
            "char_budget": budget.get("char_budget"),
            "used_chars": budget.get("used_chars"),
            "estimated_tokens": budget.get("estimated_tokens"),
            "within_budget": budget.get("within_budget"),
            "source_grounding_satisfied": allocation.get("source_grounding_satisfied"),
            "source_witnesses": allocation.get("source_witnesses", []),
        },
        "compaction": context.get("compaction", {}),
        "evidence_roles": {
            "source": {
                "proof_due_paths": source_roles.get("proof_due_paths", []),
                "explicit_target_paths": source_roles.get("explicit_target_paths", []),
                "selected_by_relevance_paths": source_roles.get("selected_by_relevance_paths", []),
            },
            "memory": {
                "proof_due_ids": memory_roles.get("proof_due_ids", []),
                "continuity_ids": memory_roles.get("continuity_ids", []),
                "required_but_not_included_ids": memory_roles.get("required_but_not_included_ids", []),
            },
            "optional_enrichment": roles.get("optional_enrichment", {}),
            "omission_is_not_irrelevance": (roles.get("invariants") or {}).get(
                "omission_is_not_irrelevance", True
            ),
        },
        "truth_delivery": {
            "status": truth_delivery.get("status"),
            "delivery_status": truth_delivery.get("delivery_status"),
            "due_targets": truth_delivery.get("due_targets", []),
            "delivered_targets": truth_delivery.get("delivered_targets", []),
            "unresolved_due_targets": truth_delivery.get("unresolved_due_targets", []),
            "ledger": _work_ledger_projection(truth_delivery.get("ledger")),
        },
        "accountability": _work_ledger_projection(context.get("accountability")),
        "recovery": context.get("recovery", {}),
        "detail_contract": {
            "level": "compact_recoverable",
            "full_context_available_with_depth": "deep",
            "context_block_paths_relative_to_scan_root": True,
        },
    }


def _work_target_resolution_projection(value: Dict[str, Any], full_detail: bool) -> Dict[str, Any]:
    if full_detail or not isinstance(value, dict):
        return value
    resolution = value.get("resolution", {}) or {}
    candidates = []
    for row in value.get("candidate_targets", [])[:5]:
        ctx = row.get("structural_context", {}) or {}
        candidates.append({
            "file": row.get("file"),
            "score": row.get("score"),
            "evidence": row.get("evidence", [])[:4],
            "structural_context": {
                "fan_in": ctx.get("fan_in"), "fan_out": ctx.get("fan_out"),
                "direct_imports": ctx.get("direct_imports", [])[:6],
                "direct_importers": ctx.get("direct_importers", [])[:6],
                "affected_entrypoints": ctx.get("affected_entrypoints", [])[:6],
                "reachable_tests": ctx.get("reachable_tests", [])[:6],
            },
        })
    return {
        "schema_version": value.get("schema_version"), "policy": value.get("policy"),
        "stage": value.get("stage"), "resolution": resolution,
        "candidate_targets": candidates, "next_reasoning": value.get("next_reasoning"),
        "authority": value.get("authority", {}),
        "detail_contract": {"level": "compact_recoverable", "standalone_full_command": "plw resolve-target"},
    }


def _work_evidence_need_projection(value: Dict[str, Any], full_detail: bool) -> Dict[str, Any]:
    if full_detail or not isinstance(value, dict):
        return value
    return {
        "schema_version": value.get("schema_version"), "policy": value.get("policy"),
        "stage": value.get("stage"), "target_resolution_state": value.get("target_resolution_state"),
        "selected_targets": value.get("selected_targets", []),
        "known": value.get("known", [])[:6], "unknown": value.get("unknown", [])[:8],
        "evidence_needed": value.get("evidence_needed", [])[:8],
        "blocked_reason": value.get("blocked_reason"), "next_reasoning": value.get("next_reasoning"),
        "authority": value.get("authority", {}),
        "detail_contract": {"level": "compact_recoverable", "standalone_full_command": "plw evidence-needs"},
    }


def _work_capability_selection_projection(selection: Dict[str, Any], full_detail: bool) -> Dict[str, Any]:
    """Keep ordinary work bounded while preserving recoverable candidate semantics."""
    if full_detail or not isinstance(selection, dict):
        return selection
    candidates = []
    for row in selection.get("candidate_capabilities", [])[:6]:
        candidates.append({
            "capability": row.get("capability"),
            "covers_evidence_classes": row.get("covers_evidence_classes", []),
            "coverage": row.get("coverage"),
            "information_role": row.get("role"),
            "canonical_concepts": list(row.get("canonical_concepts", []) or [])[:2],
            "expected_information_gain": list(row.get("expected_information_gain", []) or [])[:2],
            "does_not_prove": list(row.get("does_not_prove", []) or [])[:2],
            "operation_contract_available": bool(row.get("operation_contract_available", False)),
            "operation_contract_count": int(row.get("operation_contract_count", 0) or 0),
            "skill_path": row.get("skill_path"),
            "state_change": row.get("state_change", False),
        })
    return {
        "schema_version": selection.get("schema_version"),
        "policy": selection.get("policy"),
        "stage": selection.get("stage"),
        "selected_targets": selection.get("selected_targets", []),
        "task_text_used_for_selection": selection.get("task_text_used_for_selection", False),
        "selection_basis": selection.get("selection_basis"),
        "candidate_capabilities": candidates,
        "ranking_semantics": "coverage breadth/information role only; action priority is not computed",
        "action_priority_computed": False,
        "uncovered_needs": selection.get("uncovered_needs", []),
        "summary": selection.get("summary", {}),
        "authority": selection.get("authority", {}),
        "next_reasoning": selection.get("next_reasoning"),
        "detail_contract": {
            "level": "compact_recoverable",
            "full_need_matches_available_with_depth": "deep",
            "standalone_full_command": "plw capability-match",
        },
    }


def _work_transition_projection(value: Any, full_detail: bool) -> Any:
    if full_detail or not isinstance(value, dict):
        return value
    return {
        key: value.get(key)
        for key in (
            "transition_id", "transition_type", "claim_type", "target", "precondition",
            "capability", "interface", "authority_domain", "produces", "side_effect_class",
            "execution_authority", "auto_execute_allowed", "validation", "command_hint",
            "rank", "preferred",
        )
        if key in value
    } | {"lineage": _work_ledger_projection(value.get("lineage"))}


def _work_proof_projection(
    context: Dict[str, Any],
    stop_reason: str,
    preferred_transition: Any,
    full_detail: bool,
) -> Dict[str, Any]:
    claims = context.get("claim_obligations") or {}
    truth = context.get("truth_floor") or {}
    proof_state = context.get("proof_state") or {}
    if full_detail:
        projected_claims = claims
        projected_truth = truth
        projected_state = proof_state
        projected_transition = preferred_transition
        detail_contract = {"level": "full"}
    else:
        obligations = []
        for obligation in claims.get("proof_obligations", []) or []:
            witnesses = obligation.get("witnesses", []) or []
            obligations.append({
                "claim_type": obligation.get("claim_type"),
                "satisfied": obligation.get("satisfied"),
                "missing": obligation.get("missing", []),
                "witness_types": sorted({
                    str(witness.get("type"))
                    for witness in witnesses
                    if isinstance(witness, dict) and witness.get("type")
                }),
                "scope_limits": obligation.get("scope_limits", []),
            })
        source_floor = truth.get("source_floor") or {}
        memory_floor = truth.get("memory_floor") or {}
        projected_claims = {
            "status": claims.get("status"),
            "requested_claims": claims.get("requested_claims", []),
            "allowed_claims": claims.get("allowed_claims", []),
            "blocked_claims": claims.get("blocked_claims", []),
            "proof_obligations": obligations,
            "required_transitions": claims.get("required_transitions", []),
            "ledger": _work_ledger_projection(claims.get("ledger")),
        }
        projected_truth = {
            "status": truth.get("status"),
            "truth_scope": truth.get("truth_scope"),
            "source_floor": {
                "due_targets": source_floor.get("due_targets", []),
                "delivered_targets": source_floor.get("delivered_targets", []),
                "unresolved": source_floor.get("unresolved", []),
            },
            "memory_floor": {
                "required_ids": memory_floor.get("required_ids", []),
                "delivered_ids": memory_floor.get("delivered_ids", []),
                "unresolved": memory_floor.get("unresolved", []),
                "current_source_precedence": memory_floor.get("current_source_precedence"),
            },
            "claim_gate": truth.get("claim_gate", {}),
            "required_transitions": truth.get("required_transitions", []),
            "ledger": _work_ledger_projection(truth.get("ledger")),
        }
        projected_state = {
            "phase": proof_state.get("phase"),
            "state_class_id": proof_state.get("state_class_id"),
            "state_instance_id": proof_state.get("state_instance_id"),
            "features": proof_state.get("features", {}),
        }
        projected_transition = _work_transition_projection(preferred_transition, False)
        detail_contract = {
            "level": "compact_recoverable",
            "full_proof_available_with_depth": "deep",
        }
    return {
        "claim_obligations": projected_claims,
        "truth_floor": projected_truth,
        "proof_state": projected_state,
        "preferred_transition": projected_transition,
        "runtime_evidence": context.get("runtime_evidence", {}),
        "stop_reason": stop_reason,
        "detail_contract": detail_contract,
    }


def _engine_answer_summary(
    target_orientation: Dict[str, Any],
    terms: Any = None,
    *,
    target_resolved: bool = True,
) -> Dict[str, Any]:
    """Summarize engine-located symbols for the agent decision frame.

    The topology target may stay unresolved (or ambiguous) while the
    engine layer already located symbol(s) in the target; the summary
    lets the decision frame say so up front instead of reading as "no
    answer". Returns {} when the engine located nothing, so the frame
    stays silent instead of claiming an answer. Never raises.

    Only ``calls`` edges are projected as calls: ``symbol_edges`` also
    carries ``related`` rows (re-export, ffi, ...) which have no caller
    or callee at all — projecting them unfiltered used to emit
    ``{"caller": {"file": null, "line": null}, "callee": null}`` rows
    (the engine's file/line sort puts ``related`` rows first). When
    ``terms`` (task-seed terms) are given, rows whose names contain a
    term rank first, stable within each group, before the [:4] cut —
    otherwise the cut keeps whatever the engine's sort put first, which
    need not be what the task asked about.
    """
    try:
        engine = (target_orientation or {}).get("engine") or {}
        nodes = [n for n in (engine.get("symbol_nodes") or []) if isinstance(n, dict)]
        edges = [
            e for e in (engine.get("symbol_edges") or [])
            if isinstance(e, dict) and e.get("kind") == "calls"
        ]
        if not nodes and not edges:
            return {}
        terms_l = [str(t).lower() for t in (terms or []) if str(t).strip()]

        def _term_score(name: str) -> tuple:
            lowered = (name or "").lower()
            parts = lowered.split()
            exact = sum(1 for t in terms_l if t and (lowered == t or t in parts))
            long_hits = sum(1 for t in terms_l if len(t) >= 4 and t in lowered)
            all_hits = sum(1 for t in terms_l if t and t in lowered)
            best_len = max((len(t) for t in terms_l if t and t in lowered), default=0)
            return (exact, long_hits, best_len, all_hits)

        def _ranked(rows, key):
            if not terms_l:
                return rows
            scored = sorted(
                enumerate(rows),
                key=lambda pair: (tuple(-v for v in _term_score(key(pair[1]))), pair[0]),
            )
            return [row for _, row in scored]

        def _call_name(edge: Dict[str, Any]) -> str:
            caller = edge.get("caller") or {}
            callee = edge.get("callee") or {}
            return "%s %s" % (caller.get("symbol") or "", callee.get("symbol") or "")

        nodes = _ranked(nodes, lambda n: str(n.get("symbol") or ""))
        edges = _ranked(edges, _call_name)
        if not target_resolved and terms_l:
            has_match = any(
                _term_score(str(n.get("symbol") or "")) > (0, 0, 0, 0) for n in nodes
            ) or any(
                _term_score(_call_name(e)) > (0, 0, 0, 0) for e in edges
            )
            if not has_match:
                return {}
        return {
            "symbols": [
                {
                    "symbol": n.get("symbol"),
                    "file": n.get("file"),
                    "line": n.get("line"),
                    "kind": n.get("kind"),
                    "authority": n.get("authority"),
                }
                for n in nodes[:4]
            ],
            "calls": [
                {
                    "caller": {
                        "file": (e.get("caller") or {}).get("file"),
                        "line": (e.get("caller") or {}).get("line"),
                    },
                    "callee": (e.get("callee") or {}).get("symbol"),
                }
                for e in edges[:4]
            ],
            "symbol_count": len(nodes),
            "call_count": len(edges),
        }
    except Exception:
        return {}


def kernel_work(
    scan_root: str,
    task: str,
    target_files: Optional[List[str]] = None,
    goal: str = "auto",
    depth: str = "auto",
    budget_tokens: int = DEFAULT_BUDGET_TOKENS,
    max_hops: int = DEFAULT_MAX_HOPS,
    detail: str = "source",
    max_findings: int = 24,
    proactive_truth: bool = True,
    truth_scope: Optional[str] = None,
    ui_selector: Optional[str] = None,
    full_engine: bool = False,
    full_engine_edges: bool = False,
    frame_only: bool = False,
) -> Dict[str, Any]:
    """Build one adaptive, bounded work pack from one canonical graph snapshot.

    This is the preferred agent-facing entrypoint for ordinary repository work.
    It composes context, target briefs, analysis summary, and the existing proof
    gate without executing commands or mutating source.
    """
    if not ADAPTIVE_WORK_AVAILABLE:
        return _kernel_error(
            "adaptive_work_unavailable",
            "Adaptive work routing is not available.",
        )
    if not isinstance(task, str) or not task.strip():
        return _kernel_error(
            "empty_work_task",
            "Adaptive work requires a non-empty task.",
        )
    normalized_goal = str(goal or "auto").strip().lower()
    if normalized_goal not in WORK_GOALS:
        return _kernel_error(
            "invalid_work_goal",
            "Adaptive work goal is invalid.",
            requested_goal=goal,
            supported_goals=list(WORK_GOALS),
        )
    normalized_depth = str(depth or "auto").strip().lower()
    if normalized_depth not in WORK_DEPTHS:
        return _kernel_error(
            "invalid_work_depth",
            "Adaptive work depth is invalid.",
            requested_depth=depth,
            supported_depths=list(WORK_DEPTHS),
        )
    root_error = _validate_scan_root(scan_root)
    if root_error:
        return root_error
    if target_files is not None and not isinstance(target_files, list):
        return _kernel_error(
            "invalid_work_targets",
            "Adaptive work target_files must be a list of paths.",
        )
    targets = list(target_files or [])
    if (
        len(targets) > 8
        or any(not isinstance(value, str) or not value.strip() for value in targets)
    ):
        return _kernel_error(
            "invalid_work_targets",
            "Adaptive work accepts at most eight non-empty target paths.",
            target_count=len(targets),
            maximum=8,
        )
    if (
        isinstance(max_findings, bool)
        or not isinstance(max_findings, int)
        or not 0 <= max_findings <= 100
    ):
        return _kernel_error(
            "invalid_work_finding_limit",
            "max_findings must be an integer between 0 and 100.",
            max_findings=max_findings,
            minimum=0,
            maximum=100,
        )
    if (
        isinstance(budget_tokens, bool)
        or not isinstance(budget_tokens, int)
        or not MIN_BUDGET_TOKENS <= budget_tokens <= MAX_BUDGET_TOKENS
    ):
        return _kernel_error(
            "invalid_context_budget",
            "Adaptive work budget is outside the context contract.",
            budget_tokens=budget_tokens,
            minimum=MIN_BUDGET_TOKENS,
            maximum=MAX_BUDGET_TOKENS,
        )
    if (
        isinstance(max_hops, bool)
        or not isinstance(max_hops, int)
        or not 0 <= max_hops <= MAX_HOPS
    ):
        return _kernel_error(
            "invalid_context_hops",
            "Adaptive work max_hops is outside the context contract.",
            max_hops=max_hops,
            minimum=0,
            maximum=MAX_HOPS,
        )
    if detail not in ("outline", "source"):
        return _kernel_error(
            "invalid_context_detail",
            "Adaptive work detail must be outline or source.",
            detail=detail,
            supported_details=["outline", "source"],
        )
    if not isinstance(proactive_truth, bool):
        return _kernel_error(
            "invalid_proactive_truth",
            "proactive_truth must be a literal boolean.",
        )
    if ui_selector is not None and (not isinstance(ui_selector, str) or not ui_selector.strip()):
        return _kernel_error("invalid_ui_selector", "ui_selector must be a non-empty selector.")

    initial_requested_claims: List[str] = []
    if CLAIM_OBLIGATIONS_AVAILABLE:
        claim_intent = classify_claim_intent(task)
        initial_requested_claims = [
            str(item.get("type"))
            for item in claim_intent.get("claims", []) or []
            if isinstance(item, dict) and item.get("type")
        ]
    initial_plan = build_adaptive_work_plan(
        task=task,
        requested_goal=normalized_goal,
        requested_depth=normalized_depth,
        requested_claims=initial_requested_claims,
        target_count=len(targets),
        max_findings=max_findings,
    )
    if initial_plan.get("error"):
        return _kernel_error(
            str(initial_plan.get("error")),
            "Adaptive work routing input is invalid.",
            **{key: value for key, value in initial_plan.items() if key != "error"},
        )
    planned_analyzers = list(initial_plan.get("finding_analyzers", []))
    analyzer_request = None if "*" in planned_analyzers else planned_analyzers

    # The graph and routed analyzer evidence are built exactly once.
    # kernel_context
    # receives these private immutable-by-contract objects rather than scanning
    # the same repository again.
    _bind_memory_scope_to_scan(scan_root)
    graph = _rt._resolve_hook("_build_kernel_graph", _build_kernel_graph)(scan_root)
    ui_source_handoff = (
        build_ui_agent_handoff(task, graph, selector=ui_selector)
        if build_ui_agent_handoff is not None else {"status": "UNAVAILABLE"}
    )
    target_resolution = (
        build_target_resolution(
            graph, task, explicit_targets=targets or None, top_n=8, neighborhood_limit=8
        )
        if TARGET_RESOLUTION_AVAILABLE else {}
    )
    engine_targets = _resolve_engine_target_files(
        scan_root,
        graph,
        explicit_targets=targets,
        target_resolution=target_resolution,
        full_engine=full_engine,
    )
    task_seed_block = (target_resolution or {}).get("task_seed") or {}
    work_seed_terms = (
        list(task_seed_block.get("terms") or [])
        + list(task_seed_block.get("path_or_identifier_hints") or [])
    ) if engine_targets is None else None
    engine_layer = _build_topology_engine_layer(
        scan_root,
        graph,
        target_files=engine_targets,
        full_engine=full_engine,
        full_engine_edges=full_engine_edges,
        seed_terms=work_seed_terms,
    )
    target_orientation = (
        build_target_topology_orientation(graph, top_n=8, include_edges=False, engine_layer=engine_layer)
        if TARGET_TOPOLOGY_AVAILABLE else {}
    )
    if targets and ui_source_handoff.get("source_target_hint"):
        selected_work_targets = list(
            (target_resolution.get("resolution") or {}).get("selected_targets", []) or []
        )
        hinted_target = ui_source_handoff["source_target_hint"]["component_file"]
        ui_source_handoff["explicit_target_alignment"] = {
            "status": "MATCH" if selected_work_targets == [hinted_target] else "MISMATCH",
            "selected_work_targets": selected_work_targets,
            "hinted_component_file": hinted_target,
            "scope": "source_identity_comparison_only",
        }
    evidence_need_derivation = (
        build_evidence_need_derivation(graph, task, target_resolution)
        if EVIDENCE_NEEDS_AVAILABLE else {}
    )
    capability_selection = (
        build_capability_selection(evidence_need_derivation)
        if CAPABILITY_SELECTION_AVAILABLE else {}
    )
    analyzer_output = _rt._resolve_hook("_run_kernel_analyzers", _run_kernel_analyzers)(graph, analyzer_request)
    context = _rt._resolve_hook("kernel_context", kernel_context)(
        scan_root=scan_root,
        query=task,
        target_files=targets or None,
        budget_tokens=budget_tokens,
        max_hops=max_hops,
        detail=detail,
        output_mode="prompt",
        proactive_truth=proactive_truth,
        truth_scope=truth_scope,
        _shared_graph=graph,
        _analyzer_output=analyzer_output,
    )
    if context.get("error"):
        semantics = (
            build_work_semantics(
                task, goal=initial_plan.get("goal", "understand"), work_status="blocked",
                target_resolution_state=str((target_resolution.get("resolution") or {}).get("state") or ""),
                evidence_need_stage=str(evidence_need_derivation.get("stage") or ""),
                capability_selection_stage=str(capability_selection.get("stage") or ""),
            )
            if SEMANTIC_AFFORDANCE_AVAILABLE else {}
        )
        blocked_readiness = {
            "reference_pack": "BLOCKED",
            "action": "NOT_READY",
            "task_postcondition": "UNPROVEN",
        }
        blocked_authority = {
            "execute_runtime": False,
            "mutate_source": False,
            "mutate_external_repository": False,
            "commit_truth": False,
        }
        if frame_only:
            handoff = dict(semantics.get("skill_handoff") or {})
            handoff_frame = {k: v for k, v in handoff.items() if k != "inline_contract"}
            res_block = target_resolution.get("resolution") or {}
            target_res_frame = {
                "schema_version": target_resolution.get("schema_version"),
                "stage": target_resolution.get("stage"),
                "resolution": {
                    "state": res_block.get("state"),
                    "selected_targets": list(res_block.get("selected_targets") or []),
                    "reason": res_block.get("reason"),
                },
                "authority": target_resolution.get("authority", {}),
            }
            return {
                **context,
                "mode": "work",
                "frame_only": True,
                "work_status": "blocked",
                "readiness": blocked_readiness,
                "task": task,
                "ui_source_handoff": ui_source_handoff,
                "skill_handoff": handoff_frame,
                "target_resolution": target_res_frame,
                "detail_contract": {
                    "level": "frame_only",
                    "omitted": ["target_orientation", "evidence_need_derivation", "capability_selection"],
                },
                "authority": blocked_authority,
            }
        return {
            **context,
            "mode": "work",
            "work_status": "blocked",
            "readiness": blocked_readiness,
            "task": task,
            "target_orientation": target_orientation,
            "ui_source_handoff": ui_source_handoff,
            "target_resolution": target_resolution,
            "evidence_need_derivation": evidence_need_derivation,
            "capability_selection": capability_selection,
            **semantics,
            "authority": blocked_authority,
        }

    requested_claims = list(
        (context.get("claim_obligations") or {}).get("requested_claims", []) or []
    )
    plan = build_adaptive_work_plan(
        task=task,
        requested_goal=normalized_goal,
        requested_depth=normalized_depth,
        requested_claims=requested_claims,
        target_count=len(targets),
        max_findings=max_findings,
    )
    if plan.get("error"):
        return _kernel_error(
            str(plan.get("error")),
            "Adaptive work routing input is invalid.",
            **{key: value for key, value in plan.items() if key != "error"},
        )
    plan["routing_consistency"] = {
        "initial_goal": initial_plan.get("goal"),
        "proof_gate_goal": plan.get("goal"),
        "stable": initial_plan.get("goal") == plan.get("goal"),
    }
    plan["analyzer_execution"] = {
        "selection": "all" if analyzer_request is None else "goal_specific_subset",
        "requested": list(analyzer_output.get("analyzers_run", [])),
        "single_execution_pass": True,
    }

    target_evidence: List[Dict[str, Any]] = []
    if plan.get("include_target_briefs"):
        for target in targets:
            target_evidence.append(query_brief(graph, target))
    # Resolve target matching from the exact briefs. Proactive truth targets in
    # context remain advisory and do not inflate caller-target telemetry.
    resolved_targets = [
        str(item.get("file"))
        for item in target_evidence
        if item.get("exists") is True and item.get("file")
    ]

    total_findings = sum(
        len(result.get("findings", []) or [])
        for result in (analyzer_output.get("results") or {}).values()
    )
    analysis_summary = {
        "scope": "all_analyzers" if analyzer_request is None else "adaptive_goal_subset",
        "total_files": (graph.get("summary") or {}).get("total_files", 0),
        "total_edges": (graph.get("summary") or {}).get("total_edges", 0),
        "total_boundaries": (graph.get("summary") or {}).get("total_boundaries", 0),
        "total_type_shapes": (graph.get("summary") or {}).get("total_type_shapes", 0),
        "entrypoint_count": (graph.get("summary") or {}).get("entrypoint_count", 0),
        "test_file_count": (graph.get("summary") or {}).get("test_file_count", 0),
        "total_findings": total_findings,
        **_observation_surface_summary(analyzer_output, graph),
        "analyzers_run": analyzer_output.get("analyzers_run", []),
        "analyzers_failed": analyzer_output.get("analyzers_failed", 0),
        "analyzer_errors": analyzer_output.get("errors", {}),
    }
    finding_projection = select_work_findings(
        analyzer_output,
        plan.get("finding_analyzers", []),
        resolved_targets,
        int(plan.get("finding_limit", 0)),
    )

    claim_status = str((context.get("claim_obligations") or {}).get("status", ""))
    truth_status = str((context.get("truth_floor") or {}).get("status", ""))
    recovery_required = (
        context.get("context_status") == "recovery_required"
        or claim_status == "recovery_required"
        or truth_status == "recovery_required"
    )
    preferred_transition = (
        (context.get("proof_transitions") or {}).get("preferred_transition")
    )
    stop_reason = (
        "valid_recovery_transition_available"
        if recovery_required and preferred_transition
        else "proof_recovery_required"
        if recovery_required
        else "bounded_reference_pack_ready"
    )

    full_detail = plan.get("depth") == "deep"
    context_projection = _work_context_projection(context, full_detail, scan_root)
    proof_projection = _work_proof_projection(
        context,
        stop_reason,
        preferred_transition,
        full_detail,
    )
    call_reduction = {
        **(plan.get("call_reduction") or {}),
        "graph_reused_by": ["target_orientation", "target_resolution", "evidence_need_derivation", "capability_selection", "context", "analysis_summary", "target_briefs"],
        "filesystem_rescans_inside_call": 0,
        "response_projection": "full" if full_detail else "compact_recoverable",
        "full_detail_available_with_depth": "deep",
    }
    semantics = (
        build_work_semantics(
            task, goal=str(plan.get("goal") or "understand"),
            work_status="recovery_required" if recovery_required else "ready",
            preferred_transition=preferred_transition,
            target_resolution_state=str((target_resolution.get("resolution") or {}).get("state") or ""),
            evidence_need_stage=str(evidence_need_derivation.get("stage") or ""),
            capability_selection_stage=str(capability_selection.get("stage") or ""),
        )
        if SEMANTIC_AFFORDANCE_AVAILABLE else {}
    )
    target_resolution_projection = _work_target_resolution_projection(target_resolution, full_detail)
    evidence_need_projection = _work_evidence_need_projection(evidence_need_derivation, full_detail)
    capability_selection_projection = _work_capability_selection_projection(capability_selection, full_detail)
    if not full_detail and isinstance(semantics.get("semantic_orientation"), dict):
        orientation = semantics["semantic_orientation"]
        semantics["semantic_orientation"] = {
            "schema_version": orientation.get("schema_version"),
            "policy": orientation.get("policy"),
            "current_epistemic_gap": orientation.get("current_epistemic_gap", {}),
            "canonical_concepts": orientation.get("canonical_concepts", []),
            "expected_information_gain": orientation.get("expected_information_gain", []),
            "does_not_prove": orientation.get("does_not_prove", []),
            "authority": orientation.get("authority"),
            "detail_contract": {
                "level": "compact_recoverable",
                "full_semantic_orientation_available_with_depth": "deep",
            },
        }
    if AGENT_COMMUNICATION_AVAILABLE:
        normalized_handoff = normalize_skill_handoff(
            semantics.get("skill_handoff", {}),
            capability_selection_stage=str(capability_selection.get("stage") or ""),
            target_resolution_state=str((target_resolution.get("resolution") or {}).get("state") or ""),
        )
        semantics["skill_handoff"] = normalized_handoff
        agent_decision_frame = build_agent_decision_frame(
            work_status="recovery_required" if recovery_required else "ready",
            target_resolution=target_resolution_projection,
            evidence_need_derivation=evidence_need_projection,
            capability_selection=capability_selection_projection,
            proof_gate=proof_projection,
            skill_handoff=normalized_handoff,
            engine_answer=_engine_answer_summary(
                target_orientation,
                terms=(
                    list((target_resolution.get("task_seed") or {}).get("terms") or [])
                    + list((target_resolution.get("task_seed") or {}).get("path_or_identifier_hints") or [])
                ),
                target_resolved=str(
                    (target_resolution.get("resolution") or {}).get("state") or ""
                ) in ("RESOLVED", "MULTI_TARGET_RESOLVED"),
            ),
        )
    else:
        agent_decision_frame = {}
    if frame_only:
        handoff = dict(semantics.get("skill_handoff") or {})
        handoff_frame = {k: v for k, v in handoff.items() if k != "inline_contract"}
        if isinstance(agent_decision_frame, dict) and isinstance(agent_decision_frame.get("skill_handoff"), dict):
            frame_handoff = dict(agent_decision_frame["skill_handoff"])
            delivery = dict(frame_handoff.get("inline_contract_delivery") or {})
            if delivery:
                delivery["status"] = "OMITTED_IN_FRAME_ONLY"
                delivery["detail_location"] = "omit --frame-only to retrieve inline_contract"
                frame_handoff["inline_contract_delivery"] = delivery
                agent_decision_frame = dict(agent_decision_frame)
                agent_decision_frame["skill_handoff"] = frame_handoff
        target_res_frame = {
            "schema_version": target_resolution.get("schema_version"),
            "stage": target_resolution.get("stage"),
            "resolution": {
                "state": (target_resolution.get("resolution") or {}).get("state"),
                "selected_targets": list((target_resolution.get("resolution") or {}).get("selected_targets") or []),
                "reason": (target_resolution.get("resolution") or {}).get("reason"),
            },
            "authority": target_resolution.get("authority", {}),
        }
        ui_handoff_frame = dict(ui_source_handoff) if isinstance(ui_source_handoff, dict) else ui_source_handoff
        if isinstance(ui_handoff_frame, dict) and isinstance(ui_handoff_frame.get("candidates"), list):
            raw_ui_cands = ui_handoff_frame["candidates"]
            if len(raw_ui_cands) > 2:
                ui_handoff_frame["candidates"] = raw_ui_cands[:2]
                ui_handoff_frame["candidates_omitted_in_frame"] = len(raw_ui_cands) - 2
        return {
            "schema_version": "4.2.0-agent-work",
            "mode": "work",
            "frame_only": True,
            "work_status": "recovery_required" if recovery_required else "ready",
            "work_status_scope": "reference_pack_status_only",
            "readiness": {
                "reference_pack": "RECOVERY_REQUIRED" if recovery_required else "READY",
                "action": agent_decision_frame.get("action_readiness", "NOT_ESTABLISHED"),
                "task_postcondition": "UNPROVEN",
            },
            "task": task,
            "scan_root": scan_root,
            "agent_decision_frame": agent_decision_frame,
            "ui_source_handoff": ui_handoff_frame,
            "skill_handoff": handoff_frame,
            "target_resolution": target_res_frame,
            "stop_reason": stop_reason,
            "authority": plan.get("authority", {}),
            "detail_contract": {
                "level": "frame_only",
                "full_work_pack_command": f"plw work {task} {scan_root} --json",
            },
        }
    return {
        "schema_version": "4.2.0-agent-work",
        "mode": "work",
        "work_status": "recovery_required" if recovery_required else "ready",
        "work_status_scope": "reference_pack_status_only",
        "readiness": {
            "reference_pack": "RECOVERY_REQUIRED" if recovery_required else "READY",
            "action": agent_decision_frame.get("action_readiness", "NOT_ESTABLISHED"),
            "task_postcondition": "UNPROVEN",
        },
        "task": task,
        "scan_root": scan_root,
        "agent_decision_frame": agent_decision_frame,
        "target_orientation": target_orientation,
        "ui_source_handoff": ui_source_handoff,
        "target_resolution": target_resolution_projection,
        "evidence_need_derivation": evidence_need_projection,
        "capability_selection": capability_selection_projection,
        **semantics,
        "adaptive_plan": plan,
        "call_reduction": call_reduction,
        "graph_cache": graph.get("cache", {}),
        "analyzer_cache": analyzer_output.get("cache", {}),
        "context": context_projection,
        "target_evidence": target_evidence,
        **(
            {"analysis_summary": analysis_summary}
            if plan.get("include_analysis_summary")
            else {}
        ),
        "finding_projection": finding_projection,
        "proof_gate": proof_projection,
        "state_effect_contract": plan.get("state_effect_contract", {}),
        "authority": plan.get("authority", {}),
    }
