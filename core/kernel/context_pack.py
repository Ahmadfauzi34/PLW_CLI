"""Budgeted codebase & memory context-pack assembly (kernel_context)."""
from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional

from core.kernel import runtime as _rt
from core.kernel.runtime import (
    CLAIM_OBLIGATIONS_AVAILABLE,
    CONTEXT_OPTIMIZER_AVAILABLE,
    CROSS_DOMAIN_AVAILABLE,
    DEFAULT_BUDGET_TOKENS,
    DEFAULT_MAX_HOPS,
    MAX_BUDGET_TOKENS,
    MAX_HOPS,
    MIN_BUDGET_TOKENS,
    OUTCOME_RECONCILIATION_AVAILABLE,
    PROOF_STATE_AVAILABLE,
    PROOF_TRANSITIONS_AVAILABLE,
    Q_VALUE_MODEL_AVAILABLE,
    REGISTRY_AVAILABLE,
    RUNTIME_ATTESTATION_AVAILABLE,
    SHADOW_POLICY_AVAILABLE,
    SHARED_GRAPH_AVAILABLE,
    STATE_TRANSITION_MODEL_AVAILABLE,
    TRANSITION_OUTCOME_MEMORY_AVAILABLE,
    TRUTH_DELIVERY_AVAILABLE,
    TRUTH_FLOOR_AVAILABLE,
    _bind_memory_scope_to_scan,
    _build_kernel_graph,
    _kernel_error,
    _run_kernel_analyzers,
    _validate_output_mode,
    _validate_scan_root,
    abstract_proof_state,
    annotate_candidates_with_q_values,
    annotate_candidates_with_state_model,
    annotate_transition_candidates,
    build_context_pack,
    claim_guard_prompt,
    compile_proof_transitions,
    evaluate_claim_obligations,
    evaluate_shadow_policy,
    evaluate_truth_floor,
    fail_closed_prompt,
    finalize_truth_delivery,
    find_admissible_runtime_attestations,
    find_runtime_attestation_attempts,
    get_memory_evidence,
    graph_content_signature,
    plan_proactive_truth_delivery,
    plan_truth_floor,
    record_settled_runtime_outcomes,
    refresh_outcome_reconciliation,
    register_transition_intents,
    summarize_q_value_model,
    summarize_state_transition_model,
    summarize_transition_outcomes,
    transition_guard_prompt,
)

def _memory_context_metadata(memory_context: Dict[str, Any]) -> Dict[str, Any]:
    """Expose memory provenance without duplicating prompt content outside its budget."""
    return {
        "selected_count": memory_context.get("selected_count", 0),
        "retrieved_count": memory_context.get("retrieved_count", 0),
        "selected": [
            {
                "id": item.get("id"),
                "type": item.get("type"),
                "file": item.get("file"),
                "evidence_status": item.get("evidence_status"),
                "freshness": item.get("freshness"),
                "source_content_sha256": item.get("source_content_sha256"),
                "content_sha256": item.get("content_sha256"),
                "content_truncated": item.get("content_truncated", False),
                "retrieval_match": item.get("retrieval_match", {}),
            }
            for item in memory_context.get("memories", [])
        ],
        "memory_scope": memory_context.get("memory_scope", {}),
        "retrieval": memory_context.get("retrieval", {}),
    }


def kernel_context(
    scan_root: str,
    query: str,
    target_files: Optional[List[str]] = None,
    budget_tokens: int = DEFAULT_BUDGET_TOKENS,
    max_hops: int = DEFAULT_MAX_HOPS,
    detail: str = "source",
    output_mode: str = "prompt",
    proactive_truth: bool = True,
    truth_scope: Optional[str] = None,
    parent_lineage_ids: Optional[List[str]] = None,
    capability_workflow_context: Optional[Dict[str, Any]] = None,
    _shared_graph: Optional[Dict[str, Any]] = None,
    _analyzer_output: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build a query-directed, budget-bounded context projection for an LLM."""
    if not SHARED_GRAPH_AVAILABLE or not REGISTRY_AVAILABLE or not CONTEXT_OPTIMIZER_AVAILABLE:
        return _kernel_error(
            "context_optimizer_unavailable",
            "context optimizer dependencies are not available",
        )

    root_error = _validate_scan_root(scan_root)
    if root_error:
        return root_error
    if not query or not query.strip():
        return _kernel_error(
            "empty_context_query",
            "Context query must contain non-whitespace text.",
        )
    output_error = _validate_output_mode(output_mode, ("prompt", "summary", "full"))
    if output_error:
        return output_error
    if detail not in ("outline", "source"):
        return _kernel_error(
            "invalid_context_detail",
            f"Invalid context detail: {detail}",
            detail=detail,
            supported_details=["outline", "source"],
        )
    if not isinstance(budget_tokens, int) or not MIN_BUDGET_TOKENS <= budget_tokens <= MAX_BUDGET_TOKENS:
        return _kernel_error(
            "invalid_context_budget",
            (
                f"Context budget must be an integer between {MIN_BUDGET_TOKENS} "
                f"and {MAX_BUDGET_TOKENS} estimated tokens."
            ),
            budget_tokens=budget_tokens,
            minimum=MIN_BUDGET_TOKENS,
            maximum=MAX_BUDGET_TOKENS,
        )
    if not isinstance(max_hops, int) or not 0 <= max_hops <= MAX_HOPS:
        return _kernel_error(
            "invalid_context_hops",
            f"Context max_hops must be an integer between 0 and {MAX_HOPS}.",
            max_hops=max_hops,
            minimum=0,
            maximum=MAX_HOPS,
        )

    _bind_memory_scope_to_scan(scan_root)

    # One canonical scan; an adaptive work caller may inject the exact snapshot
    # it already built so context, target queries, and findings share one graph.
    graph = _shared_graph if _shared_graph is not None else _rt._resolve_hook("_build_kernel_graph", _build_kernel_graph)(scan_root)
    analyzer_output = (
        _analyzer_output
        if _analyzer_output is not None
        else _rt._resolve_hook("_run_kernel_analyzers", _run_kernel_analyzers)(graph)
    )

    user_target_files = list(target_files or [])
    truth_plan: Dict[str, Any] = {
        "enabled": bool(proactive_truth and TRUTH_DELIVERY_AVAILABLE),
        "status": "disabled" if not proactive_truth else "unavailable",
        "proactive_targets": [],
        "naturally_due_targets": [],
    }
    if proactive_truth and TRUTH_DELIVERY_AVAILABLE:
        truth_plan = plan_proactive_truth_delivery(
            graph,
            query,
            explicit_targets=user_target_files,
            truth_scope=truth_scope,
        )

    effective_target_files = list(user_target_files)
    for proactive_target in truth_plan.get("proactive_targets", []) or []:
        if proactive_target not in effective_target_files:
            effective_target_files.append(proactive_target)

    memory_context: Dict[str, Any] = {}
    current_graph_signature = graph.get("cache", {}).get("graph_content_signature")
    if not current_graph_signature and graph_content_signature is not None:
        current_graph_signature = graph_content_signature(graph)
    if CROSS_DOMAIN_AVAILABLE:
        current_graph_signature = graph.get("cache", {}).get(
            "graph_content_signature"
        )
        if not current_graph_signature and graph_content_signature is not None:
            current_graph_signature = graph_content_signature(graph)
        current_file_hashes = {
            path: f"sha256:{hashlib.sha256(content.encode('utf-8')).hexdigest()}"
            for path, content in graph.get("file_map", {}).items()
        }
        memory_context = get_memory_evidence(
            query=query,
            target_files=effective_target_files or None,
            max_memories=5,
            current_graph_signature=current_graph_signature,
            current_file_hashes=current_file_hashes,
            cache_mode=_rt._ACTIVE_GRAPH_CACHE_MODE,
            graph=graph,
            max_hops=max_hops,
        )

    truth_floor_plan: Dict[str, Any] = {
        "required_memory_ids": [],
        "history_intent": False,
        "truth_scope": str(truth_scope or "unscoped"),
    }
    if TRUTH_FLOOR_AVAILABLE:
        truth_floor_plan = plan_truth_floor(
            query=query,
            graph_signature=str(current_graph_signature or ""),
            truth_scope=truth_scope,
            memory_context=memory_context,
        )

    pack = build_context_pack(
        graph,
        query,
        target_files=effective_target_files or None,
        budget_tokens=budget_tokens,
        max_hops=max_hops,
        detail=detail,
        analyzer_output=analyzer_output,
        memory_context=memory_context,
        truth_scope=truth_scope,
        required_memory_ids=truth_floor_plan.get("required_memory_ids", []),
        user_target_files=user_target_files,
        due_source_files=list(dict.fromkeys(
            list(truth_plan.get("naturally_due_targets", []) or [])
            + list(truth_plan.get("proactive_targets", []) or [])
        )),
        parent_lineage_ids=parent_lineage_ids or [],
        capability_workflow_context=capability_workflow_context,
    )
    context_decision_id = (
        pack.get("accountability", {}).get("ledger", {}).get("id")
        if isinstance(pack.get("accountability"), dict)
        else None
    )
    truth_delivery = (
        finalize_truth_delivery(
            truth_plan,
            selected_paths=pack.get("selection", {}).get("selected_paths", []),
            current_context_decision_id=context_decision_id,
        )
        if proactive_truth and TRUTH_DELIVERY_AVAILABLE
        else truth_plan
    )
    pack["truth_delivery"] = truth_delivery

    truth_floor: Dict[str, Any] = {
        "status": "unavailable",
        "claim_gate": {
            "current_source_claims_allowed": True,
            "historical_or_rationale_claims_allowed": True,
            "context_may_be_presented_as_complete": True,
        },
    }
    if TRUTH_FLOOR_AVAILABLE:
        truth_floor = evaluate_truth_floor(
            plan=truth_floor_plan,
            pack=pack,
            truth_delivery=truth_delivery,
            detail=detail,
        )
    pack["truth_floor"] = truth_floor

    claim_obligations: Dict[str, Any] = {
        "status": "unavailable",
        "requested_claims": [],
        "allowed_claims": [],
        "blocked_claims": [],
        "required_transitions": [],
    }
    runtime_attestations: List[Dict[str, Any]] = []
    runtime_attempts: List[Dict[str, Any]] = []
    if RUNTIME_ATTESTATION_AVAILABLE:
        runtime_targets = pack.get("selection", {}).get("resolved_targets", []) \
            or pack.get("selection", {}).get("selected_paths", [])
        runtime_attempts = find_runtime_attestation_attempts(
            truth_scope=truth_scope, target_paths=runtime_targets,
        )
        runtime_attestations = find_admissible_runtime_attestations(
            truth_scope=truth_scope,
            graph_content_signature=current_graph_signature,
            target_paths=runtime_targets,
        )

    if CLAIM_OBLIGATIONS_AVAILABLE:
        claim_obligations = evaluate_claim_obligations(
            query=query,
            shared_graph=graph,
            analyzer_output=analyzer_output,
            pack=pack,
            truth_floor=truth_floor,
            runtime_attestations=runtime_attestations,
        )
    pack["claim_obligations"] = claim_obligations

    proof_state: Dict[str, Any] = {
        "status": "unavailable",
        "authority": "state_abstraction_only",
        "invariants": {"does_not_assert_truth": True, "markov_sufficiency_proven": False},
    }
    if PROOF_STATE_AVAILABLE:
        try:
            proof_state = abstract_proof_state(
                claim_obligations=claim_obligations,
                truth_floor=truth_floor,
                pack=pack,
                graph_content_signature=current_graph_signature,
                truth_scope=truth_scope,
                target_paths=pack.get("selection", {}).get("resolved_targets", [])
                    or pack.get("selection", {}).get("selected_paths", []),
            )
        except Exception as exc:
            proof_state = {**proof_state, "error": f"proof_state_abstraction_failed:{type(exc).__name__}"}
    pack["proof_state"] = proof_state

    transition_outcome_settlement: Dict[str, Any] = {
        "stored_count": 0, "reused_count": 0, "outcome_ids": [],
        "authority": "strategy_experience_only",
    }
    if TRANSITION_OUTCOME_MEMORY_AVAILABLE and (runtime_attestations or runtime_attempts):
        try:
            transition_outcome_settlement = record_settled_runtime_outcomes(
                runtime_attestations=runtime_attestations, claim_obligations=claim_obligations,
                destination_proof_state=proof_state, runtime_attempts=runtime_attempts,
                current_graph_content_signature=current_graph_signature,
            )
        except Exception as exc:
            transition_outcome_settlement = {**transition_outcome_settlement, "error": f"transition_outcome_record_failed:{type(exc).__name__}"}
    pack["transition_outcome_settlement"] = transition_outcome_settlement

    proof_transitions: Dict[str, Any] = {
        "status": "unavailable",
        "blocked_claims": list(claim_obligations.get("blocked_claims", []) or []),
        "candidates": [],
        "preferred_transition": None,
    }
    if PROOF_TRANSITIONS_AVAILABLE:
        context_lineage_id = str(((pack.get("accountability", {}) or {}).get("lineage", {}) or {}).get("id") or "")
        proof_transitions = compile_proof_transitions(
            claim_obligations=claim_obligations,
            truth_floor=truth_floor,
            graph_content_signature=current_graph_signature,
            target_paths=pack.get("selection", {}).get("resolved_targets", [])
                or pack.get("selection", {}).get("selected_paths", []),
            parent_lineage_ids=[context_lineage_id] if context_lineage_id else [],
            truth_scope=truth_scope,
        )

    transition_state_binding: Dict[str, Any] = {
        "available": False, "stored_count": 0, "reused_count": 0, "intent_ids": [],
        "authority": "strategy_state_binding_only",
    }
    if STATE_TRANSITION_MODEL_AVAILABLE and proof_state.get("state_class_id") and proof_transitions.get("candidates"):
        try:
            transition_state_binding = {
                **register_transition_intents(
                    proof_state=proof_state,
                    candidates=proof_transitions.get("candidates", []) or [],
                    truth_scope=str(truth_scope or "unscoped"),
                ),
                "authority": "strategy_state_binding_only",
            }
        except Exception as exc:
            transition_state_binding = {**transition_state_binding, "error": f"transition_state_binding_failed:{type(exc).__name__}"}
    pack["transition_state_binding"] = transition_state_binding

    transition_outcome_memory: Dict[str, Any] = {
        "authority": "strategy_experience_only", "outcome_count": 0,
        "invariants": {"cannot_satisfy_claim_obligations": True, "cannot_change_transition_validity": True, "changes_ranking_in_v1": False},
    }
    if TRANSITION_OUTCOME_MEMORY_AVAILABLE:
        try:
            transition_outcome_memory = summarize_transition_outcomes()
            annotated = annotate_transition_candidates(proof_transitions.get("candidates", []) or [])
            if STATE_TRANSITION_MODEL_AVAILABLE and proof_state.get("state_class_id"):
                annotated = annotate_candidates_with_state_model(
                    annotated, source_state_class_id=str(proof_state.get("state_class_id"))
                )
            if Q_VALUE_MODEL_AVAILABLE and proof_state.get("state_class_id"):
                annotated = annotate_candidates_with_q_values(
                    annotated, source_state_class_id=str(proof_state.get("state_class_id"))
                )
            proof_transitions["candidates"] = annotated
            preferred_id = (proof_transitions.get("preferred_transition") or {}).get("transition_id")
            if preferred_id:
                proof_transitions["preferred_transition"] = next((item for item in annotated if item.get("transition_id") == preferred_id), proof_transitions.get("preferred_transition"))
            proof_transitions["outcome_memory"] = {
                "authority": "strategy_experience_only", "outcome_count": transition_outcome_memory.get("outcome_count", 0),
                "changes_ranking_in_v1": False, "cannot_change_transition_validity": True,
            }
        except Exception as exc:
            transition_outcome_memory = {**transition_outcome_memory, "error": f"transition_outcome_summary_failed:{type(exc).__name__}"}
    pack["transition_outcome_memory"] = transition_outcome_memory

    state_transition_model: Dict[str, Any] = {
        "authority": "strategy_experience_only",
        "observation_count": 0,
        "state_action_models": [],
        "mdp_status": "state_conditioned_empirical_model_unavailable",
        "invariants": {
            "cannot_change_transition_validity": True,
            "cannot_satisfy_claim_obligations": True,
            "empirical_probability_is_not_truth_confidence": True,
            "markov_sufficiency_proven": False,
        },
    }
    if STATE_TRANSITION_MODEL_AVAILABLE:
        try:
            state_transition_model = summarize_state_transition_model(
                source_state_class_id=str(proof_state.get("state_class_id") or "") or None
            )
        except Exception as exc:
            state_transition_model = {**state_transition_model, "error": f"state_transition_model_failed:{type(exc).__name__}"}
    pack["state_transition_model"] = state_transition_model

    q_value_model: Dict[str, Any] = {
        "authority": "strategy_experience_only",
        "sample_count": 0,
        "state_action_values": [],
        "model_family": "proof_constrained_empirical_one_step_q_value",
        "invariants": {
            "q_value_is_not_truth_confidence": True,
            "cannot_change_transition_validity": True,
            "cannot_satisfy_claim_obligations": True,
            "reward_is_proof_first": True,
            "markov_sufficiency_proven": False,
            "bellman_optimality_proven": False,
        },
    }
    if Q_VALUE_MODEL_AVAILABLE:
        try:
            if OUTCOME_RECONCILIATION_AVAILABLE:
                refresh_outcome_reconciliation()
            q_value_model = summarize_q_value_model(
                source_state_class_id=str(proof_state.get("state_class_id") or "") or None
            )
        except Exception as exc:
            q_value_model = {**q_value_model, "error": f"q_value_model_failed:{type(exc).__name__}"}
    pack["q_value_model"] = q_value_model
    pack["proof_transitions"] = proof_transitions

    shadow_policy: Dict[str, Any] = {
        "status": "unavailable",
        "authority": "strategy_advisory_only",
        "invariants": {
            "cannot_change_transition_validity": True,
            "cannot_satisfy_claim_obligations": True,
            "probability_is_not_truth_confidence": True,
            "deterministic_registry_ranking_remains_authoritative_in_v1": True,
        },
    }
    if SHADOW_POLICY_AVAILABLE:
        try:
            shadow_policy = evaluate_shadow_policy(proof_transitions=proof_transitions)
        except Exception as exc:
            shadow_policy = {**shadow_policy, "error": f"shadow_policy_failed:{type(exc).__name__}"}
    pack["shadow_policy"] = shadow_policy

    if truth_floor.get("status") == "recovery_required":
        pack["partial_context_block"] = pack.get("context_block", "")
        pack["context_block"] = fail_closed_prompt(truth_floor)
    elif claim_obligations.get("status") == "recovery_required":
        # Claim-specific fail-closed keeps the bounded evidence visible so the
        # agent can choose the narrowest recovery transition, while preventing
        # the requested claim from being asserted prematurely.
        pack["partial_context_block"] = pack.get("context_block", "")
        pack["context_block"] = (
            claim_guard_prompt(claim_obligations)
            + transition_guard_prompt(proof_transitions)
            + pack.get("context_block", "")
        )

    unresolved_targets = pack.get("selection", {}).get("unresolved_targets", [])
    if unresolved_targets:
        return _kernel_error(
            "context_target_not_found",
            "One or more explicit context targets could not be resolved uniquely.",
            unresolved_targets=unresolved_targets,
            scan_root=scan_root,
        )

    base = {
        "schema_version": "3.0.0-kernel",
        "mode": "context",
        "output_mode": output_mode,
        "scan_root": scan_root,
        "query": query,
        "truth_scope": str(truth_scope or "unscoped"),
        "context_status": (
            "recovery_required"
            if truth_floor.get("status") == "recovery_required"
            or claim_obligations.get("status") == "recovery_required"
            else truth_floor.get("status", "unavailable")
        ),
        "graph_cache": graph.get("cache", {}),
        "analyzer_cache": analyzer_output.get("cache", {}),
        "runtime_evidence": {
            "attempt_count": len(runtime_attempts),
            "admissible_count": len(runtime_attestations),
            "attestation_ids": [item.get("attestation_id") for item in runtime_attestations],
            "authority": "current_runtime_observation",
        },
    }
    if output_mode == "prompt":
        selection = pack.get("selection", {})
        memory_metadata = _memory_context_metadata(pack.get("memory_context", {}))
        return {
            **base,
            "model": pack.get("model", {}),
            "selection": {
                "mode": selection.get("mode"),
                "confidence": selection.get("confidence"),
                "selected_paths": selection.get("selected_paths", []),
                "resolved_targets": selection.get("resolved_targets", []),
                "user_requested_targets": user_target_files,
                "proactive_targets": truth_delivery.get("proactive_targets", []),
                "max_hops": selection.get("max_hops"),
            },
            "budget": pack.get("budget", {}),
            "provenance": pack.get("provenance", {}),
            "compaction": pack.get("compaction", {}),
            "evidence_roles": pack.get("evidence_roles", {}),
            "accountability": pack.get("accountability", {}),
            "truth_delivery": truth_delivery,
            "truth_floor": truth_floor,
            "claim_obligations": claim_obligations,
            "proof_state": proof_state,
            "proof_transitions": proof_transitions,
            "transition_state_binding": transition_state_binding,
            "transition_outcome_memory": transition_outcome_memory,
            "state_transition_model": state_transition_model,
            "q_value_model": q_value_model,
            "shadow_policy": shadow_policy,
            "transition_outcome_settlement": transition_outcome_settlement,
            "recovery": pack.get("recovery", {}),
            "memory_context": memory_metadata,
            **({"capability_workflow": pack.get("capability_workflow", {})} if capability_workflow_context is not None else {}),
            "context_block": pack.get("context_block", ""),
        }
    if output_mode == "summary":
        memory_metadata = _memory_context_metadata(pack.get("memory_context", {}))
        return {
            **base,
            "model": pack.get("model", {}),
            "selection": pack.get("selection", {}),
            "budget": pack.get("budget", {}),
            "provenance": pack.get("provenance", {}),
            "compaction": pack.get("compaction", {}),
            "evidence_roles": pack.get("evidence_roles", {}),
            "accountability": pack.get("accountability", {}),
            "truth_delivery": truth_delivery,
            "truth_floor": truth_floor,
            "claim_obligations": claim_obligations,
            "proof_state": proof_state,
            "proof_transitions": proof_transitions,
            "transition_state_binding": transition_state_binding,
            "transition_outcome_memory": transition_outcome_memory,
            "state_transition_model": state_transition_model,
            "q_value_model": q_value_model,
            "shadow_policy": shadow_policy,
            "transition_outcome_settlement": transition_outcome_settlement,
            "recovery": pack.get("recovery", {}),
            "memory_context": memory_metadata,
            **({"capability_workflow": pack.get("capability_workflow", {})} if capability_workflow_context is not None else {}),
            "quotient_summary": pack.get("quotient_graph", {}).get("summary", {}),
            "selected_files": [
                {
                    "file": item.get("file"),
                    "score": item.get("score"),
                    "graph_distance": item.get("graph_distance"),
                    "primary_evidence_role": item.get("primary_evidence_role"),
                    "evidence_roles": item.get("evidence_roles", []),
                    "selection_signals": item.get("selection_signals", []),
                }
                for item in pack.get("selected_files", [])
            ],
        }
    return {**base, **pack}
