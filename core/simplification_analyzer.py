"""Proof-guided structural simplification analysis over canonical PLW anatomy.

This module does not rewrite code. Python rules use AST witnesses; TS/JS, Rust,
and Kotlin rules consume the same SharedGraph source snapshot through bounded
lexical witnesses. Behavioral equivalence remains a separate proof obligation."""
from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

from core.simplification.common import (
    SIMPLIFICATION_SCHEMA_VERSION,
    DEFAULT_IGNORES,
    _sha,
    _graph_signature,
    _canonical_language_inventory,
    _matching_js_brace,
    _matching_js_delimiter,
    _skip_js_space,
    _CONTINUATION_OPERATORS,
    _CONTINUATION_KEYWORDS,
    _CLAUSE_WITH_PAREN_KEYWORDS,
    _TAIL_CONTINUATION_START_CHARS,
    _TAIL_CONTINUATION_KEYWORDS,
    _INLINE_COMMENT_RE,
    _extract_exact_forwarding_args,
    _preceded_by_keyword,
    _leading_statement_boundary_ok,
    _terminal_top_level_statement_kind,
    _relative,
    _relative_graph_path,
    _member,
    _candidate,
)
from core.simplification.js_frontend import (
    JS_SEMANTIC_EXTENSIONS,
    _canonical_js_source_snapshot,
    _mask_js_noncode,
    _js_nonthrowing_literal,
    _terminal_js_return,
    _enclosing_js_function_name,
    _js_candidate_row,
    _js_try_catch_terminal_return_candidates,
    _js_terminal_literal_temporary_candidates,
    _js_function_body_open,
    _js_simple_parameter_names,
    _js_function_records,
    _js_normalized_body_tokens,
    _js_direct_forwarding_wrapper_candidates,
    _js_exact_function_body_duplication_candidates,
    _js_redundant_else_after_terminal_candidates,
    _js_boolean_guard_return_candidates,
    _js_terminal_expression_temporary_candidates,
)
from core.simplification.brace_frontend import (
    RS_SEMANTIC_EXTENSIONS,
    KT_SEMANTIC_EXTENSIONS,
    _brace_char_literal_end,
    _mask_rs_noncode,
    _mask_kt_noncode,
    _canonical_brace_source_snapshot,
    _canonical_rs_source_snapshot,
    _canonical_kt_source_snapshot,
    _split_top_level_commas,
    _rs_simple_parameter_names,
    _kt_simple_parameter_names,
    _rs_function_body_open,
    _KT_DECLARATION_KEYWORDS,
    _kt_function_body_open,
    _rs_function_records,
    _KT_FUNCTION_MODIFIERS,
    _preceding_kt_annotations,
    _kt_function_records,
    _brace_normalized_body_tokens,
    _brace_candidate_row,
    _brace_direct_forwarding_wrapper_candidates,
    _brace_exact_function_body_duplication_candidates,
    _brace_redundant_else_after_terminal_candidates,
    _rs_direct_forwarding_wrapper_candidates,
    _rs_exact_function_body_duplication_candidates,
    _rs_redundant_else_after_terminal_candidates,
    _kt_direct_forwarding_wrapper_candidates,
    _kt_exact_function_body_duplication_candidates,
    _kt_redundant_else_after_terminal_candidates,
)
from core.simplification.python_frontend import (
    _canonical_python_source_snapshot,
    _without_docstring,
    _function_body_fingerprint,
    _signature,
    _complexity_metrics,
    _pure_local_constant_condition,
    _function_parameters,
    _direct_forward_call_witness,
    _forwarding_wrapper_candidates,
    _sequence_control_transfer_free,
    _sequence_name_flow,
    _direct_body_sequence_windows,
    _repeated_statement_sequence_candidates,
    _iter_statement_blocks,
    _terminal_temporary_candidates,
    _literal_dict_keys,
    _parallel_payload_candidates,
    _semantic_control_flow_candidates,
)
from core.simplification.adjudication import (
    _build_proof_surface_graph_index,
    _proof_surface,
    _witness_has,
    _recommend_candidate,
    _adjudication,
    _adjudicate_candidate,
    _self_host_overlay_paths,
)

def analyze_simplification(root: str = ".") -> Dict[str, Any]:
    root_path = Path(root).resolve()
    self_host_overlay_paths = _self_host_overlay_paths(root_path)
    file_rows: List[Dict[str, Any]] = []
    functions: List[Dict[str, Any]] = []
    parsed_trees: List[Tuple[str, ast.AST]] = []
    parse_errors: List[Dict[str, str]] = []
    totals = {
        "python_files": 0,
        "source_loc": 0,
        "ast_nodes": 0,
        "branches": 0,
        "loops": 0,
        "try_blocks": 0,
        "functions": 0,
        "classes": 0,
    }

    excluded_generated: Set[str] = set()
    graph, source_snapshot = _canonical_python_source_snapshot(root_path, excluded=excluded_generated)
    js_source_snapshot = _canonical_js_source_snapshot(graph, root_path, excluded=excluded_generated)
    rs_source_snapshot = _canonical_rs_source_snapshot(graph, root_path, excluded=excluded_generated)
    kt_source_snapshot = _canonical_kt_source_snapshot(graph, root_path, excluded=excluded_generated)
    language_inventory = _canonical_language_inventory(graph)
    for rel, source in source_snapshot:
        try:
            tree = ast.parse(source, filename=rel)
            parsed_trees.append((rel, tree))
        except Exception as exc:
            parse_errors.append({"file": rel, "error": type(exc).__name__})
            continue

        lines = source.splitlines()
        metrics = _complexity_metrics(tree)
        loc = len(lines)
        row = {"file": rel, "source_loc": loc, **metrics}
        file_rows.append(row)
        totals["python_files"] += 1
        totals["source_loc"] += loc
        for key in metrics:
            totals[key] += metrics[key]

        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            end = int(getattr(node, "end_lineno", node.lineno))
            body_fp = _function_body_fingerprint(node)
            functions.append({
                "file": rel,
                "name": node.name,
                "signature": _signature(node),
                "line_start": int(node.lineno),
                "line_end": end,
                "loc": end - int(node.lineno) + 1,
                "body_fingerprint": body_fp,
                "private": node.name.startswith("_"),
            })

    by_fp: Dict[str, List[Dict[str, Any]]] = {}
    for row in functions:
        by_fp.setdefault(row["body_fingerprint"], []).append(row)

    duplicate_groups: List[Dict[str, Any]] = []
    for fingerprint, members in by_fp.items():
        if len(members) < 2:
            continue
        files = sorted({m["file"] for m in members})
        if len(files) < 2:
            continue
        locs = sorted((m["loc"] for m in members), reverse=True)
        removable = sum(locs[1:])
        if removable <= 0:
            continue
        names = sorted({m["name"] for m in members})
        duplicate_groups.append({
            "candidate_id": _sha(json.dumps({"fp": fingerprint, "files": files, "names": names}, sort_keys=True)),
            "kind": "exact_function_body_duplication",
            "body_fingerprint": fingerprint,
            "members": sorted(members, key=lambda m: (m["file"], m["line_start"], m["name"])),
            "member_count": len(members),
            "files": files,
            "names": names,
            "total_loc": sum(locs),
            "estimated_removable_duplicate_loc": removable,
            "proof_obligation": {
                "required": True,
                "rule": "extract/shared implementation only if callers and observable behavior remain equivalent",
                "validation": [
                    "preserve public callable surface",
                    "preserve import-resolution behavior",
                    "run affected fixtures",
                    "run kernel CLI/integration smoke",
                ],
            },
        })

    detector_specs = (
        ("semantic", _semantic_control_flow_candidates, "semantic_control_flow_candidates", "estimated_removable_semantic_loc"),
        ("forwarding", _forwarding_wrapper_candidates, "semantic_forwarding_wrapper_candidates", "estimated_removable_forwarding_loc"),
        ("sequence", _repeated_statement_sequence_candidates, "semantic_repeated_sequence_candidates", "estimated_removable_sequence_loc"),
        ("payload", _parallel_payload_candidates, "semantic_parallel_payload_candidates", "estimated_removable_payload_loc"),
        ("terminal", _terminal_temporary_candidates, "semantic_terminal_temporary_candidates", "estimated_removable_terminal_temporary_loc"),
    )
    detected = {name: detector(trees=parsed_trees) for name, detector, _, _ in detector_specs}
    js_try_catch_candidates = _js_try_catch_terminal_return_candidates(sources=js_source_snapshot)
    js_terminal_temporary_candidates = _js_terminal_literal_temporary_candidates(sources=js_source_snapshot)
    js_forwarding_candidates = _js_direct_forwarding_wrapper_candidates(sources=js_source_snapshot)
    js_duplicate_body_candidates = _js_exact_function_body_duplication_candidates(sources=js_source_snapshot)
    js_redundant_else_candidates = _js_redundant_else_after_terminal_candidates(sources=js_source_snapshot)
    js_boolean_return_candidates = _js_boolean_guard_return_candidates(sources=js_source_snapshot)
    js_terminal_expression_candidates = _js_terminal_expression_temporary_candidates(sources=js_source_snapshot)
    js_candidates = (
        js_try_catch_candidates
        + js_terminal_temporary_candidates
        + js_forwarding_candidates
        + js_duplicate_body_candidates
        + js_redundant_else_candidates
        + js_boolean_return_candidates
        + js_terminal_expression_candidates
    )
    rs_forwarding_candidates = _rs_direct_forwarding_wrapper_candidates(sources=rs_source_snapshot)
    rs_duplicate_body_candidates = _rs_exact_function_body_duplication_candidates(sources=rs_source_snapshot)
    rs_redundant_else_candidates = _rs_redundant_else_after_terminal_candidates(sources=rs_source_snapshot)
    rs_candidates = (
        rs_forwarding_candidates
        + rs_duplicate_body_candidates
        + rs_redundant_else_candidates
    )
    kt_forwarding_candidates = _kt_direct_forwarding_wrapper_candidates(sources=kt_source_snapshot)
    kt_duplicate_body_candidates = _kt_exact_function_body_duplication_candidates(sources=kt_source_snapshot)
    kt_redundant_else_candidates = _kt_redundant_else_after_terminal_candidates(sources=kt_source_snapshot)
    kt_candidates = (
        kt_forwarding_candidates
        + kt_duplicate_body_candidates
        + kt_redundant_else_candidates
    )
    all_candidates = (
        duplicate_groups
        + [candidate for name, _, _, _ in detector_specs for candidate in detected[name]]
        + js_candidates
        + rs_candidates
        + kt_candidates
    )

    proof_surface_index = _build_proof_surface_graph_index(graph, root_path)
    for group in all_candidates:
        surface = _proof_surface(group, graph, root_path, _graph_index=proof_surface_index)
        gain_loc = int(group.get("estimated_removable_loc", group.get("estimated_removable_duplicate_loc", 0)))
        implementation_reduction = max(1, int(group.get("member_count", 1)) - 1)
        gain_units = float(gain_loc) + 2.0 * float(implementation_reduction)
        priority = round(gain_units / (max(1.0, float(surface["risk_units"])) ** 1.2), 6)
        group["simplification_gain"] = {
            "loc_reduction": gain_loc,
            "duplicate_loc": int(group.get("estimated_removable_duplicate_loc", 0)),
            "duplicate_implementations_removed_if_extracted": implementation_reduction if group.get("kind") == "exact_function_body_duplication" else 0,
            "gain_units": round(gain_units, 3),
        }
        group["proof_surface"] = surface
        risk_level = str(surface.get("risk_level", "high"))
        cross_domain = bool(surface.get("cross_owner_domain_boundary"))
        candidate_files = {str(path).replace("\\", "/") for path in group.get("files", [])}
        if self_host_overlay_paths is None:
            execution_lane = "target"
        elif candidate_files and candidate_files.issubset(self_host_overlay_paths):
            execution_lane = "experimental_overlay"
        else:
            execution_lane = "stable_lane_shadow"
        group["execution_lane"] = execution_lane
        recommendation = _recommend_candidate(group, surface, execution_lane)
        group["priority"] = {
            "policy": "intra_function_frontier_then_existing_gates_v8",
            "score": priority,
            "higher_is_better_within_risk_gate": True,
            "risk_gate": "defer_cross_domain_and_high_surface_by_default",
            "recommendation": recommendation,
            "cross_domain_dedup_requires_neutral_abstraction_owner": cross_domain,
            "execution_lane": execution_lane,
            "stable_lane_mutation_requires_selective_promotion": execution_lane == "stable_lane_shadow",
            "does_not_prove_equivalence": True,
        }
        group["adjudication"] = _adjudicate_candidate(group)

    all_candidates.sort(
        key=lambda group: (
            1 if not str(group.get("priority", {}).get("recommendation", "")).startswith("candidate") else 0,
            1 if group.get("proof_surface", {}).get("risk_level") == "high" else 0,
            -float(group.get("priority", {}).get("score", 0.0)),
            -int(group.get("estimated_removable_loc", group.get("estimated_removable_duplicate_loc", 0))),
            group["candidate_id"],
        )
    )
    recommended_candidates = [
        group for group in all_candidates
        if str(group.get("priority", {}).get("recommendation", "")).startswith("candidate")
    ]
    recommendation_counts: Dict[str, int] = {}
    for group in all_candidates:
        label = str(group.get("priority", {}).get("recommendation", "unknown"))
        recommendation_counts[label] = recommendation_counts.get(label, 0) + 1
    if not language_inventory.get("zero_candidate_is_clean_evidence", True):
        frontier_status = "SEMANTIC_FRONTEND_COVERAGE_INCOMPLETE"
    else:
        frontier_status = (
            "LOCAL_SIMPLIFICATION_FRONTIER_REACHED"
            if not recommended_candidates
            else "LOCAL_SIMPLIFICATION_FRONTIER_OPEN"
        )
    lane_counts: Dict[str, int] = {}
    for group in all_candidates:
        lane = str(group.get("execution_lane", "target"))
        lane_counts[lane] = lane_counts.get(lane, 0) + 1
    stable_shadow_candidates = [
        group for group in all_candidates
        if group.get("execution_lane") == "stable_lane_shadow"
        and group.get("kind") == "terminal_temporary_inline"
    ]
    disposition_counts: Dict[str, int] = {}
    decision_counts: Dict[str, int] = {}
    for group in all_candidates:
        adjudication = group.get("adjudication", {}) or {}
        disposition = str(adjudication.get("disposition", "UNADJUDICATED"))
        decision = str(adjudication.get("owner_decision", "UNADJUDICATED"))
        disposition_counts[disposition] = disposition_counts.get(disposition, 0) + 1
        decision_counts[decision] = decision_counts.get(decision, 0) + 1
    unadjudicated = sum(
        1 for group in all_candidates
        if not group.get("adjudication")
        or str(group.get("adjudication", {}).get("owner_decision", "")).startswith("UNCLASSIFIED")
    )

    removable_total = sum(int(g["estimated_removable_duplicate_loc"]) for g in duplicate_groups)
    detector_metrics: Dict[str, int] = {}
    for name, _, count_key, removable_key in detector_specs:
        rows = detected[name]
        detector_metrics[count_key] = len(rows)
        detector_metrics[removable_key] = sum(int(g.get("estimated_removable_loc", 0)) for g in rows)
    detector_metrics["semantic_candidates_total"] = sum(len(rows) for rows in detected.values()) + len(js_candidates) + len(rs_candidates) + len(kt_candidates)
    detector_metrics["semantic_js_try_catch_candidates"] = len(js_try_catch_candidates)
    detector_metrics["estimated_removable_js_try_catch_loc"] = sum(int(g.get("estimated_removable_loc", 0)) for g in js_try_catch_candidates)
    detector_metrics["semantic_js_terminal_literal_temporary_candidates"] = len(js_terminal_temporary_candidates)
    detector_metrics["estimated_removable_js_terminal_literal_temporary_loc"] = sum(int(g.get("estimated_removable_loc", 0)) for g in js_terminal_temporary_candidates)
    detector_metrics["semantic_js_forwarding_wrapper_candidates"] = len(js_forwarding_candidates)
    detector_metrics["estimated_removable_js_forwarding_loc"] = sum(int(g.get("estimated_removable_loc", 0)) for g in js_forwarding_candidates)
    detector_metrics["semantic_js_exact_duplicate_body_candidates"] = len(js_duplicate_body_candidates)
    detector_metrics["estimated_removable_js_duplicate_body_loc"] = sum(int(g.get("estimated_removable_loc", 0)) for g in js_duplicate_body_candidates)
    detector_metrics["semantic_js_redundant_else_candidates"] = len(js_redundant_else_candidates)
    detector_metrics["estimated_removable_js_redundant_else_loc"] = sum(int(g.get("estimated_removable_loc", 0)) for g in js_redundant_else_candidates)
    detector_metrics["semantic_js_boolean_guard_return_candidates"] = len(js_boolean_return_candidates)
    detector_metrics["estimated_removable_js_boolean_guard_return_loc"] = sum(int(g.get("estimated_removable_loc", 0)) for g in js_boolean_return_candidates)
    detector_metrics["semantic_js_terminal_expression_temporary_candidates"] = len(js_terminal_expression_candidates)
    detector_metrics["estimated_removable_js_terminal_expression_temporary_loc"] = sum(int(g.get("estimated_removable_loc", 0)) for g in js_terminal_expression_candidates)
    detector_metrics["js_semantic_files_scanned"] = len(js_source_snapshot)
    detector_metrics["js_semantic_source_loc"] = sum(len(source.splitlines()) for _, source, _ in js_source_snapshot)
    detector_metrics["semantic_rs_forwarding_wrapper_candidates"] = len(rs_forwarding_candidates)
    detector_metrics["estimated_removable_rs_forwarding_loc"] = sum(int(g.get("estimated_removable_loc", 0)) for g in rs_forwarding_candidates)
    detector_metrics["semantic_rs_exact_duplicate_body_candidates"] = len(rs_duplicate_body_candidates)
    detector_metrics["estimated_removable_rs_duplicate_body_loc"] = sum(int(g.get("estimated_removable_loc", 0)) for g in rs_duplicate_body_candidates)
    detector_metrics["semantic_rs_redundant_else_candidates"] = len(rs_redundant_else_candidates)
    detector_metrics["estimated_removable_rs_redundant_else_loc"] = sum(int(g.get("estimated_removable_loc", 0)) for g in rs_redundant_else_candidates)
    detector_metrics["rs_semantic_files_scanned"] = len(rs_source_snapshot)
    detector_metrics["rs_semantic_source_loc"] = sum(len(source.splitlines()) for _, source, _ in rs_source_snapshot)
    detector_metrics["semantic_kt_forwarding_wrapper_candidates"] = len(kt_forwarding_candidates)
    detector_metrics["estimated_removable_kt_forwarding_loc"] = sum(int(g.get("estimated_removable_loc", 0)) for g in kt_forwarding_candidates)
    detector_metrics["semantic_kt_exact_duplicate_body_candidates"] = len(kt_duplicate_body_candidates)
    detector_metrics["estimated_removable_kt_duplicate_body_loc"] = sum(int(g.get("estimated_removable_loc", 0)) for g in kt_duplicate_body_candidates)
    detector_metrics["semantic_kt_redundant_else_candidates"] = len(kt_redundant_else_candidates)
    detector_metrics["estimated_removable_kt_redundant_else_loc"] = sum(int(g.get("estimated_removable_loc", 0)) for g in kt_redundant_else_candidates)
    detector_metrics["kt_semantic_files_scanned"] = len(kt_source_snapshot)
    detector_metrics["kt_semantic_source_loc"] = sum(len(source.splitlines()) for _, source, _ in kt_source_snapshot)
    detector_metrics["generated_files_excluded"] = len(excluded_generated)
    return {
        "schema_version": SIMPLIFICATION_SCHEMA_VERSION,
        "root": ".",
        "language": "canonical_multi_frontend",
        "legacy_python_api_compatibility": True,
        "analysis_authority": "structural_candidate_generation_only",
        "canonical_anatomy_bridge": {
            "inventory_authority": "core.shared_graph",
            "source_content_authority": "shared_graph.file_map",
            "shared_graph_schema_version": graph.get("schema_version"),
            "shared_graph_content_signature": _graph_signature(graph),
            "semantic_frontend": "python_ast+js_structural_v2",
            "semantic_frontend_scope": {
                "python": "existing AST rule registry",
                "ts_js": "shared structural v2 frontend for TS/JS/TSX/JSX with seven conservative mechanical rules; still not a full language parser",
                "ts_js_rule_count": 7,
                "ts_js_rule_families": ["try_catch_terminal_return", "terminal_literal_temporary", "direct_forwarding_wrapper", "exact_function_body_duplication", "redundant_else_after_terminal", "boolean_guard_return", "terminal_expression_temporary"],
                "ts_js_shared_primitives": ["shared_graph.file_map", "_mask_js_noncode", "_js_function_records", "_matching_js_delimiter", "_js_normalized_body_tokens"],
                "rs_kt": "shared structural v1 frontend for Rust/Kotlin with three conservative mechanical rules per language; still not a full language parser",
                "rs_rule_count": 3,
                "kt_rule_count": 3,
                "rs_rule_families": ["direct_forwarding_wrapper", "exact_function_body_duplication", "redundant_else_after_terminal"],
                "kt_rule_families": ["direct_forwarding_wrapper", "exact_function_body_duplication", "redundant_else_after_terminal"],
                "rs_kt_shared_primitives": ["shared_graph.file_map", "_mask_rs_noncode", "_mask_kt_noncode", "_rs_function_records", "_kt_function_records", "_matching_js_delimiter", "_brace_normalized_body_tokens"],
                "independent_second_lexer_or_scanner": False,
            },
            "single_discovery_snapshot": True,
            "independent_simplifier_filesystem_scan": False,
            "python_source_count": len(source_snapshot),
            "language_inventory": language_inventory,
        },
        "candidate_priority_policy": "intra_function_frontier_then_existing_gates_v8",
        "architectural_adjudication_policy": "f90_remaining_debt_disposition_v1",
        "self_host_scan": {
            "explicit_analyzer_mode": True,
            "ordinary_global_scan_must_exclude_tool_implementation": True,
            "stable_overlay_lane_boundary_active": self_host_overlay_paths is not None,
        },
        "cannot_assert_behavioral_equivalence": True,
        "architectural_adjudication": {
            "status": "ARCHITECTURAL_DEBT_ADJUDICATED" if unadjudicated == 0 else "ARCHITECTURAL_DEBT_AMBIGUOUS",
            "unadjudicated_candidate_count": unadjudicated,
            "disposition_counts": dict(sorted(disposition_counts.items())),
            "owner_decision_counts": dict(sorted(decision_counts.items())),
            "patches_applied_by_F90": 0,
            "meaning": "remaining debt has an explicit architecture/API/economic disposition; F90 opens no new detector frontier",
        },
        "frontier": {
            "status": frontier_status,
            "recommended_local_candidates": len(recommended_candidates),
            "remaining_candidate_count": len(all_candidates),
            "remaining_debt_by_recommendation": dict(sorted(recommendation_counts.items())),
            "candidate_count_by_execution_lane": dict(sorted(lane_counts.items())),
            "stable_lane_shadow_candidates": len(stable_shadow_candidates),
            "meaning": (
                "reference inventory is available, but one or more observed source languages lack an active semantic simplification frontend; zero candidates is not clean evidence"
                if frontier_status == "SEMANTIC_FRONTEND_COVERAGE_INCOMPLETE"
                else (
                    "no remaining mechanically recommended local-safe simplification; remaining debt needs architectural/API/high-risk/no-margin decisions"
                    if frontier_status == "LOCAL_SIMPLIFICATION_FRONTIER_REACHED"
                    else "one or more local-safe mechanically witnessed candidates remain"
                )
            ),
        },
        "metrics": {
            **totals,
            "exact_duplicate_groups": len(duplicate_groups),
            "estimated_removable_duplicate_loc": removable_total,
            **detector_metrics,
        },
        "candidates": all_candidates,
        "parse_errors": parse_errors,
        "invariants": {
            "candidate_is_not_patch": True,
            "lower_loc_is_not_equivalence": True,
            "tests_are_evidence_not_universal_equivalence": True,
            "reference_validation_required_before_accept": True,
            "highest_loc_saving_is_not_automatically_highest_priority": True,
            "proof_surface_priority_is_not_equivalence": True,
            "cross_domain_duplication_is_not_automatically_a_refactor_target": True,
            "neutral_abstraction_owner_required_before_cross_domain_dedup": True,
            "semantic_candidate_requires_mechanical_witness": True,
            "semantic_witness_is_not_regression_proof": True,
            "branch_condition_must_be_side_effect_free_before_elision": True,
            "forwarding_wrapper_requires_exact_parameter_forwarding": True,
            "public_forwarding_wrapper_is_not_auto_removable": True,
            "repeated_sequence_requires_same_owner_exact_ast": True,
            "repeated_sequence_requires_control_transfer_free_witness": True,
            "repeated_sequence_witness_does_not_prove_helper_equivalence": True,
            "repeated_sequence_raw_duplication_is_not_net_simplification": True,
            "sequence_extraction_requires_positive_estimated_net_gain": True,
            "sequence_extraction_respects_high_proof_surface_gate": True,
            "parallel_payload_requires_identical_literal_key_contract": True,
            "parallel_payload_witness_does_not_prove_value_evaluation_equivalence": True,
            "parallel_payload_normalization_respects_high_proof_surface_gate": True,
            "payload_normalization_requires_positive_patch_margin": True,
            "frontier_status_requires_zero_recommended_local_candidates": True,
            "terminal_temporary_requires_adjacent_same_block_assignment_return": True,
            "terminal_temporary_debug_line_event_equivalence_is_not_claimed": True,
            "stable_lane_candidate_requires_selective_promotion_under_F86": True,
            "remaining_debt_requires_explicit_architectural_disposition_under_F90": True,
            "F90_adjudication_does_not_authorize_patch": True,
            "js_frontend_consumes_shared_graph_source_snapshot": True,
            "js_try_catch_return_hoist_requires_nonthrowing_literal_expression": True,
            "js_try_catch_prefixes_and_catch_boundary_must_be_preserved": True,
            "js_structural_frontend_v2_is_not_a_full_js_ts_parser": True,
            "js_frontend_v2_supports_ts_tsx_js_jsx_uniformly": True,
            "js_rule2_reuses_v1_lexical_substrate": True,
            "js_rule2_does_not_add_independent_lexer_or_scanner": True,
            "js_terminal_literal_temporary_requires_nonthrowing_literal": True,
            "rs_structural_frontend_v1_is_not_a_full_rust_parser": True,
            "kt_structural_frontend_v1_is_not_a_full_kotlin_parser": True,
            "rs_kt_forwarding_wrapper_requires_exact_parameter_forwarding": True,
            "rs_kt_redundant_else_requires_statement_position_and_value_free_else_block": True,
            "rs_kt_else_if_chain_inner_if_excluded": True,
        },
    }


# Compatibility alias: historical callers keep the old name without creating a
# forwarding-wrapper function that would become self-host simplification debt.
analyze_python_simplification = analyze_simplification


def compare_simplification(reference_root: str, candidate_root: str) -> Dict[str, Any]:
    reference = analyze_python_simplification(reference_root)
    candidate = analyze_python_simplification(candidate_root)
    ref_metrics = reference["metrics"]
    cand_metrics = candidate["metrics"]
    keys = (
        "source_loc", "ast_nodes", "branches", "loops", "try_blocks",
        "functions", "classes", "exact_duplicate_groups",
        "estimated_removable_duplicate_loc",
        "semantic_control_flow_candidates", "semantic_forwarding_wrapper_candidates",
        "semantic_repeated_sequence_candidates", "semantic_parallel_payload_candidates", "semantic_terminal_temporary_candidates", "semantic_candidates_total", "estimated_removable_semantic_loc",
        "estimated_removable_forwarding_loc", "estimated_removable_sequence_loc", "estimated_removable_payload_loc", "estimated_removable_terminal_temporary_loc",
        "semantic_js_try_catch_candidates", "estimated_removable_js_try_catch_loc",
        "semantic_js_terminal_literal_temporary_candidates", "estimated_removable_js_terminal_literal_temporary_loc",
        "semantic_js_forwarding_wrapper_candidates", "estimated_removable_js_forwarding_loc",
        "semantic_js_exact_duplicate_body_candidates", "estimated_removable_js_duplicate_body_loc",
        "semantic_js_redundant_else_candidates", "estimated_removable_js_redundant_else_loc",
        "semantic_js_boolean_guard_return_candidates", "estimated_removable_js_boolean_guard_return_loc",
        "semantic_js_terminal_expression_temporary_candidates", "estimated_removable_js_terminal_expression_temporary_loc",
        "js_semantic_files_scanned", "js_semantic_source_loc",
    )
    delta = {key: int(cand_metrics.get(key, 0)) - int(ref_metrics.get(key, 0)) for key in keys}
    return {
        "schema_version": SIMPLIFICATION_SCHEMA_VERSION,
        "reference": reference,
        "candidate": candidate,
        "delta_candidate_minus_reference": delta,
        "interpretation": {
            "negative_complexity_delta_is_only_a_simplification_signal": True,
            "behavioral_equivalence_requires_separate_validation": True,
        },
    }


__all__ = [
    "SIMPLIFICATION_SCHEMA_VERSION",
    "analyze_simplification",
    "analyze_python_simplification",
    "compare_simplification",
]
