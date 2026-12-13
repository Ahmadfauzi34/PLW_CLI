"""Proof-surface projection, candidate recommendations, and adjudication policy."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional

def _build_proof_surface_graph_index(graph: Dict[str, Any], root: Path) -> Dict[str, Any]:
    """Precompute normalized adjacency and incident edge lists once per graph.

    Avoids repeating O(|E|) `Path.resolve()` syscalls for every candidate in
    large polyglot repositories.
    """
    root_resolved = root.resolve()
    root_norm = root_resolved.as_posix().rstrip("/")
    prefix = root_norm + "/"
    norm_cache: Dict[str, str] = {}

    def _norm(raw_path: str) -> str:
        cached = norm_cache.get(raw_path)
        if cached is not None:
            return cached
        try:
            rel = Path(raw_path).resolve().relative_to(root_resolved).as_posix()
        except Exception:
            normalized = raw_path.replace("\\", "/")
            rel = normalized[len(prefix):] if normalized.startswith(prefix) else normalized
        norm_cache[raw_path] = rel
        return rel

    adjacency: Dict[str, set[str]] = {}
    reverse: Dict[str, set[str]] = {}
    out_edges: Dict[str, list[str]] = {}
    in_edges: Dict[str, list[str]] = {}
    for a, b in graph.get("edges", []):
        source = _norm(str(a))
        target = _norm(str(b))
        adjacency.setdefault(source, set()).add(target)
        reverse.setdefault(target, set()).add(source)
        out_edges.setdefault(source, []).append(target)
        in_edges.setdefault(target, []).append(source)
    return {
        "adjacency": adjacency,
        "reverse": reverse,
        "out_edges": out_edges,
        "in_edges": in_edges,
    }


def _proof_surface(
    candidate: Dict[str, Any],
    graph: Dict[str, Any],
    root: Path,
    *,
    _graph_index: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Estimate the amount of code/proof surface a simplification can disturb.

    This is a prioritization heuristic only.  It never proves equivalence and
    never changes the acceptance contract.
    """
    owners = set(candidate.get("files", []))
    index = _graph_index if _graph_index is not None else _build_proof_surface_graph_index(graph, root)
    adjacency: Dict[str, set[str]] = index["adjacency"]
    reverse: Dict[str, set[str]] = index["reverse"]
    out_edges: Dict[str, list[str]] = index["out_edges"]
    in_edges: Dict[str, list[str]] = index["in_edges"]

    direct: set[str] = set()
    for owner in owners:
        direct.update(adjacency.get(owner, set()))
        direct.update(reverse.get(owner, set()))
    direct.difference_update(owners)

    reached = set(owners) | set(direct)
    frontier = set(direct) or set(owners)
    for _ in range(1):  # expand to radius 2 from owners
        nxt: set[str] = set()
        for node in frontier:
            nxt.update(adjacency.get(node, set()))
            nxt.update(reverse.get(node, set()))
        nxt.difference_update(reached)
        reached.update(nxt)
        frontier = nxt
    two_hop = reached - owners

    public_members = sum(1 for member in candidate.get("members", []) if not member.get("private", False))
    owner_domains = {
        file.split("/", 1)[0] if "/" in file else "."
        for file in owners
    }
    neighborhood_domains = {
        file.split("/", 1)[0] if "/" in file else "."
        for file in owners | direct
    }
    cross_owner_domain_boundary = len(owner_domains) > 1
    test_neighbors = {
        file for file in direct
        if (
            file.endswith(("_test.py", ".spec.py", ".test.py"))
            or "/tests/" in f"/{file}"
            or file.startswith("tests/")
            or file == "fixture_check.py"
        )
    }
    fan_edges = sum(len(out_edges.get(owner, ())) for owner in owners) + sum(
        1 for owner in owners for src in in_edges.get(owner, ()) if src not in owners
    )

    # Deliberately interpretable ordinal risk.  Large cross-domain/public
    # surfaces become expensive even when LOC savings look attractive.
    risk_units = (
        2.0 * len(owners)
        + 0.50 * len(direct)
        + 0.15 * min(len(two_hop), 12)
        + 2.5 * public_members
        + 1.5 * max(0, len(neighborhood_domains) - 1)
        + 8.0 * max(0, len(owner_domains) - 1)
        + 0.5 * len(test_neighbors)
        + 0.10 * fan_edges
    )
    risk_units = round(max(1.0, risk_units), 3)
    risk_level = "low" if risk_units < 8 else "medium" if risk_units < 18 else "high"
    return {
        "owner_file_count": len(owners),
        "direct_neighbor_count": len(direct),
        "two_hop_reachable_count": len(two_hop),
        "incident_edge_count": fan_edges,
        "public_member_count": public_members,
        "top_level_domain_count": len(neighborhood_domains),
        "owner_top_level_domains": sorted(owner_domains),
        "owner_domain_count": len(owner_domains),
        "cross_owner_domain_boundary": cross_owner_domain_boundary,
        "neutral_abstraction_owner_required": cross_owner_domain_boundary,
        "direct_test_neighbor_count": len(test_neighbors),
        "risk_units": risk_units,
        "risk_level": risk_level,
        "authority": "structural_proof_surface_estimate_only",
    }


def _witness_has(witness: Dict[str, Any], *keys: str) -> bool:
    return all(bool(witness.get(key)) for key in keys)


def _recommend_candidate(group: Dict[str, Any], surface: Dict[str, Any], execution_lane: str) -> str:
    """Apply the bounded recommendation lattice without granting proof authority."""
    kind = str(group.get("kind", ""))
    witness = group.get("semantic_witness", {}) or {}
    risk = str(surface.get("risk_level", "high"))
    removable = int(group.get("estimated_removable_loc", 0))
    if surface.get("cross_owner_domain_boundary"):
        recommendation = "defer_cross_domain_until_neutral_owner_proven"
    elif kind == "direct_forwarding_wrapper" and _witness_has(witness, "argument_forwarding_exact") and not witness.get("wrapper_private"):
        recommendation = "defer_public_api_wrapper"
    elif kind == "parallel_payload_return_normalization" and _witness_has(witness, "literal_key_contract_identical", "same_function"):
        recommendation = "defer_payload_normalization_high_proof_surface" if risk == "high" else ("defer_payload_no_positive_patch_margin" if removable <= 1 else "candidate_local_payload_normalization")
    elif kind == "terminal_temporary_inline" and _witness_has(witness, "adjacent_statements", "returned_name_matches_assignment", "same_function"):
        recommendation = "defer_stable_lane_requires_selective_promotion" if execution_lane == "stable_lane_shadow" else ("defer_terminal_temporary_high_proof_surface" if risk == "high" else "candidate_intra_function_terminal_temporary")
    elif kind == "js_try_catch_identical_terminal_return" and _witness_has(witness, "terminal_return_expression_identical", "return_expression_nonthrowing_literal", "catch_boundary_preserved", "finally_absent"):
        recommendation = "defer_js_try_catch_high_proof_surface" if risk == "high" else "candidate_js_try_catch_return_hoist"
    elif kind == "js_terminal_literal_temporary" and _witness_has(witness, "adjacent_assignment_return", "const_binding", "returned_name_matches_assignment", "return_expression_nonthrowing_literal", "terminal_return_in_same_block"):
        recommendation = "defer_js_terminal_temporary_high_proof_surface" if risk == "high" else "candidate_js_terminal_literal_temporary_inline"
    elif kind == "js_terminal_expression_temporary" and _witness_has(witness, "adjacent_assignment_return", "const_binding", "returned_name_matches_assignment", "terminal_return_in_same_block"):
        recommendation = "defer_js_terminal_expression_high_proof_surface" if risk == "high" else "candidate_js_terminal_expression_temporary_inline"
    elif kind == "js_direct_forwarding_wrapper" and _witness_has(witness, "argument_forwarding_exact", "direct_identifier_callee"):
        if witness.get("wrapper_exported") or not witness.get("wrapper_private"):
            recommendation = "defer_js_public_api_wrapper"
        else:
            recommendation = "defer_js_forwarding_high_proof_surface" if risk == "high" else "candidate_js_private_forwarding_wrapper"
    elif kind == "js_exact_function_body_duplication" and witness.get("exact_token_body_identical"):
        recommendation = "defer_js_duplicate_high_proof_surface" if risk == "high" else "candidate_js_exact_body_dedup"
    elif kind == "js_redundant_else_after_terminal" and _witness_has(witness, "then_block_directly_terminal", "else_is_braced", "condition_evaluation_preserved"):
        recommendation = "defer_js_redundant_else_high_proof_surface" if risk == "high" else "candidate_js_redundant_else_elision"
    elif kind == "js_boolean_guard_return" and _witness_has(witness, "condition_evaluated_once_before_and_after", "true_false_terminals_opposite"):
        recommendation = "defer_js_boolean_return_high_proof_surface" if risk == "high" else "candidate_js_boolean_guard_collapse"
    elif kind == "rs_direct_forwarding_wrapper" and _witness_has(witness, "argument_forwarding_exact") and (witness.get("direct_identifier_callee") or witness.get("self_receiver_callee")):
        if witness.get("wrapper_exported") or not witness.get("wrapper_private"):
            recommendation = "defer_rs_public_api_wrapper"
        else:
            recommendation = "defer_rs_forwarding_high_proof_surface" if risk == "high" else "candidate_rs_private_forwarding_wrapper"
    elif kind == "kt_direct_forwarding_wrapper" and _witness_has(witness, "argument_forwarding_exact", "direct_identifier_callee"):
        if witness.get("wrapper_exported") or not witness.get("wrapper_private"):
            recommendation = "defer_kt_public_api_wrapper"
        else:
            recommendation = "defer_kt_forwarding_high_proof_surface" if risk == "high" else "candidate_kt_private_forwarding_wrapper"
    elif kind == "rs_exact_function_body_duplication" and witness.get("exact_token_body_identical"):
        recommendation = "defer_rs_duplicate_high_proof_surface" if risk == "high" else "candidate_rs_exact_body_dedup"
    elif kind == "kt_exact_function_body_duplication" and witness.get("exact_token_body_identical"):
        recommendation = "defer_kt_duplicate_high_proof_surface" if risk == "high" else "candidate_kt_exact_body_dedup"
    elif kind == "rs_redundant_else_after_terminal" and _witness_has(witness, "then_block_directly_terminal", "else_is_braced", "condition_evaluation_preserved"):
        recommendation = "defer_rs_redundant_else_high_proof_surface" if risk == "high" else "candidate_rs_redundant_else_elision"
    elif kind == "kt_redundant_else_after_terminal" and _witness_has(witness, "then_block_directly_terminal", "else_is_braced", "condition_evaluation_preserved"):
        recommendation = "defer_kt_redundant_else_high_proof_surface" if risk == "high" else "candidate_kt_redundant_else_elision"
    elif kind == "repeated_direct_statement_sequence" and _witness_has(witness, "repeated_sequence_ast_identical", "control_transfer_free_under_v1", "same_owner_file"):
        recommendation = "defer_sequence_no_positive_net_gain" if removable <= 0 else ("defer_sequence_high_proof_surface" if risk == "high" else "candidate_local_sequence_extraction")
    elif (kind == "redundant_branch_identical_body" and witness.get("branch_body_ast_identical")) or (kind == "direct_forwarding_wrapper" and witness.get("argument_forwarding_exact")):
        recommendation = "candidate_strong_local_witness"
    else:
        recommendation = "candidate" if risk in ("low", "medium") else "defer_until_narrower_candidates_exhausted"
    if execution_lane == "stable_lane_shadow" and recommendation.startswith("candidate"):
        return "defer_stable_lane_requires_selective_promotion"
    return recommendation


def _adjudication(disposition: str, decision: str, reopen: str, owner: Optional[str] = None) -> Dict[str, Any]:
    return {
        "disposition": disposition,
        "owner_decision": decision,
        "reopen_condition": reopen,
        "neutral_owner": owner,
    }


def _adjudicate_candidate(group: Dict[str, Any]) -> Dict[str, Any]:
    """Give already-detected F90 debt an explicit architecture disposition."""
    recommendation = str(group.get("priority", {}).get("recommendation", ""))
    names = {str(name) for name in group.get("names", [])}
    files = {str(path).replace("\\", "/") for path in group.get("files", [])}
    gain = int(group.get("estimated_removable_loc", group.get("estimated_removable_duplicate_loc", 0)))

    if recommendation == "defer_public_api_wrapper":
        return _adjudication(
            "API_PROOF_CANDIDATE", "PUBLIC_COMPATIBILITY_SURFACE_MUST_BE_PROVEN",
            "prove all callers/consumers and provide compatibility or deprecation transition before wrapper removal",
        )
    if recommendation in {"defer_payload_no_positive_patch_margin", "defer_sequence_no_positive_net_gain"}:
        return _adjudication(
            "KEEP", "NO_POSITIVE_NET_SIMPLIFICATION_GAIN",
            "reopen only if surrounding code changes create a positive measured patch margin",
        )
    if recommendation in {"defer_sequence_high_proof_surface", "defer_js_try_catch_high_proof_surface"}:
        return _adjudication(
            "DEFER", "HIGH_PROOF_SURFACE_REQUIRES_DOMAIN_SPECIFIC_REVIEW",
            "provide bounded behavioral differential and reduce or explicitly accept the affected proof surface",
        )
    if recommendation == "candidate_js_try_catch_return_hoist":
        return _adjudication(
            "DEFER", "JS_LOCAL_SEMANTIC_CANDIDATE_REQUIRES_BEHAVIORAL_PROOF",
            "apply only in a target worktree after preserving try/catch exception behavior and passing affected TS/Angular tests",
        )
    if recommendation == "candidate_js_terminal_literal_temporary_inline":
        return _adjudication(
            "DEFER", "JS_LOCAL_TERMINAL_TEMPORARY_REQUIRES_BEHAVIORAL_PROOF",
            "apply only in a target worktree after proving literal value/order preservation and passing affected TS/JS tests",
        )
    if recommendation in {
        "candidate_rs_private_forwarding_wrapper",
        "candidate_rs_exact_body_dedup", "candidate_rs_redundant_else_elision",
        "candidate_kt_private_forwarding_wrapper",
        "candidate_kt_exact_body_dedup", "candidate_kt_redundant_else_elision",
    }:
        return _adjudication(
            "DEFER", "RS_KT_STRUCTURAL_V1_CANDIDATE_REQUIRES_BEHAVIORAL_PROOF",
            "apply only in a target worktree after Rust/Kotlin tests, type-check where applicable, and bounded reference validation",
        )
    if recommendation in {"defer_rs_public_api_wrapper", "defer_kt_public_api_wrapper"}:
        return _adjudication(
            "API_PROOF_CANDIDATE", "RS_KT_EXPORTED_OR_PUBLIC_WRAPPER_COMPATIBILITY_MUST_BE_PROVEN",
            "preserve the callable surface or prove all consumers before wrapper removal",
        )
    if recommendation in {
        "defer_rs_forwarding_high_proof_surface", "defer_rs_duplicate_high_proof_surface",
        "defer_rs_redundant_else_high_proof_surface",
        "defer_kt_forwarding_high_proof_surface", "defer_kt_duplicate_high_proof_surface",
        "defer_kt_redundant_else_high_proof_surface",
    }:
        return _adjudication(
            "DEFER", "RS_KT_STRUCTURAL_V1_HIGH_PROOF_SURFACE",
            "reduce the affected proof surface or provide domain-specific differential evidence before patching",
        )
    if recommendation in {
        "candidate_js_terminal_expression_temporary_inline", "candidate_js_private_forwarding_wrapper",
        "candidate_js_exact_body_dedup", "candidate_js_redundant_else_elision",
        "candidate_js_boolean_guard_collapse",
    }:
        return _adjudication(
            "DEFER", "JS_STRUCTURAL_V2_CANDIDATE_REQUIRES_BEHAVIORAL_PROOF",
            "apply only in a target worktree after TypeScript/JavaScript tests, type-check where applicable, and bounded reference validation",
        )
    if recommendation == "defer_js_public_api_wrapper":
        return _adjudication(
            "API_PROOF_CANDIDATE", "JS_EXPORTED_OR_PUBLIC_WRAPPER_COMPATIBILITY_MUST_BE_PROVEN",
            "preserve the callable surface or prove all consumers before wrapper removal",
        )
    if recommendation in {
        "defer_js_forwarding_high_proof_surface", "defer_js_duplicate_high_proof_surface",
        "defer_js_redundant_else_high_proof_surface", "defer_js_boolean_return_high_proof_surface",
        "defer_js_terminal_expression_high_proof_surface",
    }:
        return _adjudication(
            "DEFER", "JS_STRUCTURAL_V2_HIGH_PROOF_SURFACE",
            "reduce the affected proof surface or provide domain-specific differential evidence before patching",
        )
    if recommendation == "defer_until_narrower_candidates_exhausted":
        if names == {"expect"} and files == {"fixture_check.py", "experimental_fixture_check.py"}:
            return _adjudication(
                "KEEP", "PROOF_LANE_INDEPENDENCE_IS_INTENTIONAL",
                "reopen only if stable and experimental proof harnesses acquire a neutral test-support layer without coupling their execution lanes",
            )
        return _adjudication(
            "DEFER", "HIGH_RISK_GENERAL_DEBT_NEEDS_MANUAL_ARCHITECTURE_PROOF",
            "supply a narrower mechanical witness or an explicit architecture review with bounded regression proof",
        )
    if recommendation == "defer_cross_domain_until_neutral_owner_proven":
        if names.issubset({"normalize_path", "_normalize_path"}) and "language_semantics.py" in files:
            return _adjudication(
                "NEUTRAL_OWNER_CANDIDATE", "EXISTING_NEUTRAL_OWNER_ALREADY_PRESENT",
                "selectively migrate remaining callers to language_semantics.normalize_path and prove cache/path identity compatibility",
                "language_semantics.normalize_path",
            )
        if names & {"_now", "_now_iso", "_utc_now", "_utc_timestamp"} and len(files) >= 8:
            return _adjudication(
                "NEUTRAL_OWNER_CANDIDATE", "NEW_NEUTRAL_CLOCK_OWNER_MAY_JUSTIFY_BROAD_DEDUP",
                "define one stdlib-only UTC timestamp contract and prove serialization/time-format compatibility across all owners",
                "UNPROVEN_UTC_TIME_SEMANTICS_OWNER",
            )
        if gain <= 6:
            return _adjudication(
                "KEEP", "LOCAL_DUPLICATION_CHEAPER_THAN_NEW_CROSS_DOMAIN_COUPLING",
                "reopen only if a neutral owner already exists or reuse expands enough to outweigh dependency cost",
            )
        return _adjudication(
            "DEFER", "CROSS_DOMAIN_SEMANTICS_NEED_NEUTRAL_OWNER_PROOF",
            "identify a neutral owner and prove domain-specific semantics remain equivalent before extraction",
        )
    return _adjudication(
        "DEFER", "UNCLASSIFIED_BY_F90_POLICY",
        "manual adjudication required before any patch",
    )


def _self_host_overlay_paths(root: Path) -> Optional[set[str]]:
    """Return F86 overlay paths when self-host lane separation is available."""
    manifest = root / "experiments" / "f86_stable_rebase_experimental_reattach.json"
    if not manifest.is_file():
        return None
    try:
        payload = json.loads(manifest.read_text(encoding="utf-8"))
    except Exception:
        return None
    if payload.get("checkpoint") != "F86":
        return None
    overlay = payload.get("overlay_files", {}) or {}
    return {str(path).replace("\\", "/") for path in overlay}
