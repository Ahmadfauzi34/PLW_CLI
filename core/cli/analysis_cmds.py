"""Core kernel analysis, context packing, transitions, Kan, check, and steering CLI handlers."""

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

import hott_kernel
from language_semantics import source_extensions
from core.cli.common import (
    _PlwArgumentParser,
    _parse_cli_args,
    _resolve_truth_scope,
)


def _attention_level_of(finding: Dict[str, Any]) -> str:
    attention = finding.get("attention")
    if isinstance(attention, dict) and attention.get("level"):
        return str(attention["level"])
    return "none"


def _format_context_output(result: Dict[str, Any], as_json: bool = False) -> None:
    if as_json or "error" in result:
        print(json.dumps(result, indent=2))
        return

    context_block = result.get("context_block", "")
    budget = result.get("budget", {})
    selection = result.get("selection", {})
    paths = selection.get("selected_paths", [])

    print(f"# [PLW Context Pack]")
    print(f"# Query: {result.get('query')}")
    requested_budget = budget.get("budget_tokens", budget.get("requested_estimated_tokens", "?"))
    print(f"# Budget: {budget.get('estimated_tokens', '?')}/{requested_budget} tokens (within_budget={budget.get('within_budget')})")
    print(f"# Selected: {len(paths)} files: {', '.join(paths[:5])}{'...' if len(paths) > 5 else ''}")
    evidence_roles = result.get("evidence_roles", {}) or {}
    if evidence_roles:
        source_roles = evidence_roles.get("source", {}) or {}
        memory_roles = evidence_roles.get("memory", {}) or {}
        enrichment = evidence_roles.get("optional_enrichment", {}) or {}
        print(
            "# Evidence roles: "
            f"source[due={len(source_roles.get('proof_due_paths', []) or [])},"
            f"explicit={len(source_roles.get('explicit_target_paths', []) or [])},"
            f"relevance={len(source_roles.get('selected_by_relevance_paths', []) or [])}] | "
            f"memory[due={len(memory_roles.get('proof_due_ids', []) or [])},"
            f"continuity={len(memory_roles.get('continuity_ids', []) or [])}] | "
            f"optional_kan={len(enrichment.get('kan_targets', []) or [])}"
        )
        for row in (source_roles.get("selected", []) or [])[:5]:
            signals = list(row.get("selection_signals", []) or [])
            signal_text = ",".join(signals[:3]) or "none"
            print(
                f"# WHY {row.get('file')}: {row.get('primary_role')} | "
                f"signals={signal_text}"
            )
        missing_due_memory = memory_roles.get("required_but_not_included_ids", []) or []
        if missing_due_memory:
            print(
                "# MEMORY_DUE_UNDELIVERED="
                + ",".join(str(v) for v in missing_due_memory[:3])
            )
    truth_floor = result.get("truth_floor", {})
    if truth_floor:
        gate = truth_floor.get("claim_gate", {})
        print(
            f"# Truth floor: {truth_floor.get('status')} | "
            f"current_source_claims_allowed={gate.get('current_source_claims_allowed')} | "
            f"historical_claims_allowed={gate.get('historical_or_rationale_claims_allowed')}"
        )
        floor_ledger = truth_floor.get("ledger", {})
        if floor_ledger.get("id"):
            print(f"# TRUTH_FLOOR_AUDIT=plw accountability {floor_ledger.get('id')}")
    truth_delivery = result.get("truth_delivery", {})
    if result.get("truth_scope") and result.get("truth_scope") != "unscoped":
        print(f"# Truth scope: {result.get('truth_scope')}")
    if truth_delivery.get("delivery_status") == "delivered":
        delivered = truth_delivery.get("delivered_targets", [])
        ledger = truth_delivery.get("ledger", {})
        print(
            f"# Truth delivery: proactive evidence restored={len(delivered)} "
            f"targets={','.join(delivered[:3])}{'...' if len(delivered) > 3 else ''}"
        )
        if ledger.get("id"):
            print(f"# TRUTH_AUDIT=plw accountability {ledger.get('id')}")
    claim_obligations = result.get("claim_obligations", {})
    if claim_obligations:
        blocked = claim_obligations.get("blocked_claims", []) or []
        requested = claim_obligations.get("requested_claims", []) or []
        print(
            f"# Claim obligations: {claim_obligations.get('status')} | "
            f"requested={','.join(requested) or 'none'} | blocked={','.join(blocked) or 'none'}"
        )
        claim_ledger = claim_obligations.get("ledger", {}) or {}
        if claim_ledger.get("id"):
            print(f"# CLAIM_AUDIT=plw accountability {claim_ledger.get('id')}")
    proof_transitions = result.get("proof_transitions", {}) or {}
    preferred = proof_transitions.get("preferred_transition") or {}
    if preferred:
        print(
            f"# Preferred transition: {preferred.get('transition_type')} | "
            f"authority={preferred.get('authority_domain')} | "
            f"side_effect={preferred.get('side_effect_class')}"
        )
        if preferred.get("command_hint"):
            print(f"# NEXT={preferred.get('command_hint')}")
        transition_ledger = proof_transitions.get("ledger", {}) or {}
        if transition_ledger.get("id"):
            print(f"# TRANSITION_AUDIT=plw accountability {transition_ledger.get('id')}")
        preferred_lineage = ((preferred.get("lineage") or {}).get("id"))
        if preferred_lineage:
            print(f"# NEXT_LINEAGE={preferred_lineage}")
    if truth_delivery.get("delivery_status") == "delivery_incomplete":
        print(
            "# Truth delivery: INCOMPLETE; recovery required for "
            + ",".join(truth_delivery.get("unresolved_due_targets", [])[:3])
        )
    accountability = result.get("accountability", {})
    ledger = accountability.get("ledger", {})
    debt = accountability.get("evidence_debt", {})
    if ledger.get("id"):
        print(
            f"# Accountability: {ledger.get('id')} | owner={accountability.get('responsible_role')} "
            f"| debt=files:{debt.get('project_files_omitted', 0)},"
            f"lines:{debt.get('source_excerpt_lines_omitted', 0)},"
            f"memory:{debt.get('memory_records_omitted', 0)}"
        )
        if ledger.get("available"):
            print(f"# AUDIT={ledger.get('command')}")
        lineage_id = ((accountability.get("lineage") or {}).get("id"))
        if lineage_id:
            print(f"# LINEAGE={lineage_id}")
    print("-" * 60)
    print(context_block.strip())
    print("-" * 60)


def _format_kan_output(result: Dict[str, Any], as_json: bool = False) -> None:
    if as_json or "error" in result:
        print(json.dumps(result, indent=2))
        return

    query = result.get("target_file") or result.get("target") or result.get("query_fragment") or result.get("query", "")
    mode = result.get("mode", "both")
    print(f"# [PLW Kan Extension Imputation & Guidance]")
    print(f"# Target/Query: {query} (mode: {mode})")
    print("-" * 60)

    # Check for module imputation format
    lan = result.get("left_kan_extension") or result.get("lan_colimit", {})
    ran = result.get("right_kan_extension") or result.get("ran_limit", {})
    role = result.get("inferred_role") or (lan.get("role") if isinstance(lan, dict) else None) or "unknown"

    rendered_sections = False

    if lan and isinstance(lan, dict) and lan.get("status") != "no_match":
        rendered_sections = True
        print("[Left Kan Extension / Colimit (Imputed Topology)]")
        print(f"  Inferred Role: {role}")
        raw_isomorphs = result.get("isomorphic_modules", [])
        if raw_isomorphs:
            iso_strs = []
            for m in raw_isomorphs:
                if isinstance(m, dict):
                    f_name = m.get("file", "")
                    sim = m.get("similarity_score")
                    iso_strs.append(f"{f_name} (sim: {sim})" if sim else f_name)
                else:
                    iso_strs.append(str(m))
            print(f"  Isomorphic Modules: {', '.join(iso_strs[:4])}")

        deps = lan.get("imputed_dependencies", [])
        if deps:
            dep_strs = []
            for d in deps:
                if isinstance(d, dict):
                    conf = d.get("confidence")
                    freq = d.get("frequency")
                    label = f"{d.get('role')} (conf: {conf}, freq: {freq})" if conf and freq else d.get("role", str(d))
                    dep_strs.append(label)
                else:
                    dep_strs.append(str(d))
            print(f"  Expected Dependencies: {', '.join(dep_strs)}")

        callers = lan.get("imputed_dependents", [])
        if callers:
            caller_strs = []
            for c in callers:
                if isinstance(c, dict):
                    conf = c.get("confidence")
                    label = f"{c.get('role')} (conf: {conf})" if conf else c.get("role", str(c))
                    caller_strs.append(label)
                else:
                    caller_strs.append(str(c))
            print(f"  Expected Callers: {', '.join(caller_strs)}")

        comp_test = lan.get("expected_companion_test")
        if comp_test:
            print(f"  Expected Companion Test: {comp_test}")
        print()

    if ran and isinstance(ran, dict) and ran.get("status") != "no_match":
        rendered_sections = True
        print("[Right Kan Extension / Limit (Guided Hints & Conventions)]")
        hints = ran.get("guided_hints", [])
        for hint in hints:
            print(f"  * {hint}")
        conventions = ran.get("architectural_conventions", [])
        if conventions:
            print("  Architectural Conventions:")
            for conv in conventions:
                print(f"    - {conv}")
        print()

    synthesis = result.get("kan_synthesis")
    if synthesis and isinstance(synthesis, dict):
        summary = synthesis.get("summary")
        if summary:
            print(f"[Synthesis] {summary}\n")

    if not rendered_sections:
        if isinstance(lan, dict) and lan.get("status") == "no_match":
            msg = lan.get("message") or (ran.get("message") if isinstance(ran, dict) else None) or f"No matching memory or module nodes found for '{query}'."
            print(f"  Status: no_match — {msg}")
        else:
            print(json.dumps(result, indent=2))


def _format_check_output(result: Dict[str, Any], as_json: bool = False) -> None:
    if as_json or "error" in result:
        print(json.dumps(result, indent=2))
        return

    summary = result.get("unified_summary", {})
    findings = result.get("findings", [])
    failed = summary.get("analyzers_failed", 0)
    total = summary.get("total_findings", len(findings))

    total_files = summary.get("total_files", result.get("total_files", "?"))
    map_parts = [f"Files: {total_files}"]
    if summary.get("total_edges") is not None:
        map_parts.append(f"Edges: {summary['total_edges']}")
    if summary.get("entrypoint_count") is not None:
        map_parts.append(f"Entrypoints: {summary['entrypoint_count']}")
    if summary.get("test_file_count") is not None:
        map_parts.append(f"Test files: {summary['test_file_count']}")
    print("# [PLW Codebase Map — Check]")
    print("# " + " | ".join(map_parts))
    surface = summary.get("observation_surface", {})
    by_attention = surface.get("findings_by_attention", {})
    obs_line = (
        f"# Observations: {total} total "
        f"(strong {by_attention.get('strong', 0)}, "
        f"notable {by_attention.get('notable', 0)}; "
        f"inventory {surface.get('inventory_count', 0)} excluded; "
        "detail in --json)"
    )
    if summary.get("calibration_present"):
        obs_line += f" | Calibrated suppressed: {summary.get('calibrated_suppressed_count', 0)}"
    print(obs_line)
    coverage = summary.get("coverage") or {}
    if coverage.get("accounting_available"):
        _eq = "=" if coverage.get("invariant_holds") is not False else "!="
        print(
            "# Coverage: discovered {d} " + _eq + " analyzed {a} + excluded {e} + failed {f}"
            " | analyzers not run: {n} | suppressions applied: {s}".format(
                d=coverage.get("files_discovered", "?"),
                a=coverage.get("files_analyzed", "?"),
                e=coverage.get("files_excluded", "?"),
                f=coverage.get("files_failed", "?"),
                n=len(coverage.get("analyzers_not_run") or []),
                s=(coverage.get("suppressions_applied") or {}).get("total", 0),
            )
        )
    for _warning in coverage.get("warnings") or []:
        print("# WARNING: " + str(_warning))
    _config_cov = coverage.get("config") or {}
    if _config_cov.get("discovered"):
        _bucket_truncated = _config_cov.get("bucket_truncated_count") or 0
        _ceq = "=" if _config_cov.get("invariant_holds") is not False else "!="
        print(
            "# Config: discovered {d} " + _ceq + " platform {p} + literal {l} + "
            "unreferenced {u} + excluded lockfile {x}{t} "
            "(outside code invariant; detail: coverage.config)".format(
                d=_config_cov.get("discovered", "?"),
                p=_config_cov.get("platform_convention", "?"),
                l=_config_cov.get("literal_referenced", "?"),
                u=_config_cov.get("unreferenced", "?"),
                x=_config_cov.get("excluded_lockfile", "?"),
                t=(
                    f" | bucket_truncated {_bucket_truncated} "
                    "(token cap dropped hits; unreferenced may be false)"
                    if _bucket_truncated else ""
                ),
            )
        )
    _type_only_sccs = summary.get("type_only_cyclic_sccs")
    if _type_only_sccs:
        print(
            f"# Type-only SCCs: {_type_only_sccs} (import type cycles; "
            "no runtime cycle, not a finding — detail: plw topology)"
        )
    policy = summary.get("policy") or {}
    verdicts = policy.get("verdicts") or {}
    if policy.get("rules_declared"):
        # Split by surface: an inventory verdict is the project's
        # declared choice and gates like a finding verdict, but it
        # must not read as an observation verdict.
        print(
            f"# Policy: {policy['rules_declared']} rule(s) declared, "
            f"{policy.get('matched', 0)} matched "
            f"(findings {policy.get('matched_findings', 0)}, "
            f"inventory {policy.get('matched_inventory', 0)}, "
            f"correlations {policy.get('matched_correlations', 0)}; "
            f"fail {verdicts.get('fail', 0)} "
            f"[findings {policy.get('fail_findings', 0)}, "
            f"inventory {policy.get('fail_inventory', 0)}, "
            f"correlations {policy.get('fail_correlations', 0)}], "
            f"warn {verdicts.get('warn', 0)}); "
            f"{policy.get('stale_count', 0)} stale rule(s) matched zero items"
        )
    else:
        print("# Policy: none declared; no verdict issued")
    if failed:
        print(f"# Analyzers failed: {failed}")
    print("-" * 60)

    high_findings = [
        f for f in findings if _attention_level_of(f) == "strong"
    ]
    print(f"# Strong attention (combination rules): {len(high_findings)}")
    for f in high_findings[:10]:
        analyzer = str(f.get("analyzer") or "")
        # Never fall back to the raw type name: legacy type strings
        # (boundary_violation) must not leak into human output.
        msg = str(
            f.get("message")
            or f.get("observation")
            or f.get("invariant")
            or f.get("description")
            or ""
        ).strip()
        loc = str(f.get("file") or "").strip()
        if not loc:
            seq = f.get("cycle") if isinstance(f.get("cycle"), list) else f.get("files")
            if isinstance(seq, list) and seq:
                loc = " -> ".join(str(item) for item in seq[:4])
        if loc and loc not in msg:
            print(f"  - {analyzer}: {msg} ({loc})")
        else:
            print(f"  - {analyzer}: {msg}")
    if len(high_findings) > 10:
        print(f"  ... and {len(high_findings) - 10} more.")


def _format_steer_output(result: Dict[str, Any], as_json: bool = False) -> None:
    if as_json or "error" in result:
        print(json.dumps(result, indent=2))
        return

    prompt_block = result.get("steering_prompt_block") or result.get("cross_domain_prompt_block", "")
    print(f"# [PLW Steering Guidance]")
    print("-" * 60)
    if prompt_block:
        print(prompt_block.strip())
    else:
        # Cross-domain & codebase signals
        cb = result.get("codebase_steering", {})
        mem = result.get("memory_steering", {})
        x_sig = result.get("cross_domain_signal", {})
        kan_guide = result.get("kan_guidance", {})

        if cb or x_sig:
            strategy = x_sig.get("unified_strategy") or cb.get("strategy", "balanced")
            budget = x_sig.get("recommended_budget") or cb.get("budget", "standard")
            cb_health = x_sig.get("codebase_health", cb.get("health_score"))
            mem_health = x_sig.get("memory_health", mem.get("health_score"))

            print(f"  Unified Strategy: {strategy}")
            print(f"  Recommended Budget: {budget}")
            if cb_health is not None:
                print(f"  Codebase Health Score: {cb_health}")
            if mem_health is not None:
                print(f"  Memory Health Score: {mem_health}")
            if cb.get("archetype"):
                print(f"  Codebase Archetype: {cb.get('archetype')}")
            print()

        signals = result.get("steering_signals", [])
        if signals:
            print("Steering Signals:")
            for s in signals:
                print(f"  * {s}")
            print()

        if kan_guide and isinstance(kan_guide, dict):
            zero_count = kan_guide.get("zero_context_modules_count", 0)
            hints = kan_guide.get("guided_hints", [])
            if zero_count > 0:
                print(f"Kan Extension Imputation Active: {zero_count} zero-context module(s) detected.")
            if hints:
                print("Architecture Conventions & Guided Hints:")
                for h in hints:
                    print(f"  * {h}")
                print()

    print("-" * 60)


def cmd_context(args: List[str]) -> int:
    if not args:
        print("Usage: plw context <query> [root] [--target file[,file]] [--budget N] [--max-hops N] [--detail outline|source] [--output prompt|summary|full] [--cache-mode auto|refresh|off] [--truth-scope ID] [--lineage sha256:id] [--no-proactive-truth] [--json]")
        return 0
    parser = _PlwArgumentParser(prog="plw context")
    parser.add_argument("query", nargs="?", default=None)
    parser.add_argument("root", nargs="?", default=".")
    parser.add_argument("--query", "-q", "--task", default=None, dest="query_flag")
    parser.add_argument("--root", default=None, dest="root_flag")
    parser.add_argument("--target", "--targets", action="append", default=None, dest="targets")
    parser.add_argument("--budget", "--budget-tokens", type=int, default=1200)
    parser.add_argument("--hops", "--max-hops", type=int, default=2, dest="max_hops")
    parser.add_argument("--detail", choices=("source", "outline"), default="source")
    parser.add_argument("--output", choices=("prompt", "summary", "full"), default="prompt", dest="output_mode")
    parser.add_argument("--cache-mode", default=None)
    parser.add_argument("--truth-scope", default=None)
    parser.add_argument("--lineage", action="append", default=None)
    parser.add_argument("--no-proactive-truth", action="store_false", dest="proactive_truth")
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    query = opts.query
    root = opts.root
    if opts.query_flag is not None:
        if query is not None and root == "." and opts.root_flag is None:
            root = query
        query = opts.query_flag
    elif opts.root_flag is None and query is not None:
        if root != "." and os.path.isdir(query) and not os.path.isdir(root):
            query, root = root, query
        elif root == "." and os.path.isdir(query):
            root = query
            query = os.path.basename(os.path.abspath(query)) or "overview"
    root = opts.root_flag or root or "."
    if query is None:
        parser.error("the following arguments are required: query")
    target_files = [v.strip() for raw in (opts.targets or []) for v in raw.split(",") if v.strip()]
    budget = opts.budget
    max_hops = opts.max_hops
    detail = opts.detail
    output_mode = opts.output_mode
    cache_mode = opts.cache_mode
    truth_scope = opts.truth_scope
    lineage_ids = [v.strip() for raw in (opts.lineage or []) for v in raw.split(",") if v.strip()]
    proactive_truth = opts.proactive_truth
    as_json = opts.as_json

    if cache_mode is not None:
        cache_error = hott_kernel._set_graph_cache_mode(cache_mode)
        if cache_error:
            _format_context_output(cache_error, as_json=as_json)
            return 2

    # Bind runtime memory/fiber to the target project before resolving an
    # automatic fiber-backed truth scope.  This keeps task identity from another
    # project from leaking into the current context projection.
    try:
        hott_kernel._bind_memory_scope_to_scan(root)
    except Exception:
        pass
    truth_scope = _resolve_truth_scope(truth_scope)

    res = hott_kernel.kernel_context(
        scan_root=root,
        query=query,
        target_files=target_files if target_files else None,
        budget_tokens=budget,
        max_hops=max_hops,
        detail=detail,
        output_mode=output_mode,
        proactive_truth=proactive_truth,
        truth_scope=truth_scope,
        parent_lineage_ids=lineage_ids,
    )
    _format_context_output(res, as_json=as_json)
    if "error" in res:
        return 1
    if (
        res.get("truth_floor", {}).get("status") == "recovery_required"
        or res.get("claim_obligations", {}).get("status") == "recovery_required"
    ):
        return 3
    return 0


def cmd_transitions(args: List[str]) -> int:
    """Compile valid proof-recovery transitions without executing them."""
    if not args:
        print(
            "Usage: plw transitions <query> [root] [--target file[,file]] "
            "[--budget N] [--max-hops N] [--cache-mode auto|refresh|off] "
            "[--truth-scope ID] [--lineage sha256:id] [--no-proactive-truth] [--json]"
        )
        return 2
    # Track 3: argparse via the shared wrapper (was a manual loop that
    # took args[0] as the query whatever it was).
    parser = _PlwArgumentParser(prog="plw transitions")
    parser.add_argument("query")
    parser.add_argument("root", nargs="?", default=".")
    parser.add_argument("--root", default=None, dest="root_flag")
    parser.add_argument("--target", "--targets", action="append", default=None, dest="targets")
    parser.add_argument("--budget", "--budget-tokens", type=int, default=1200)
    parser.add_argument("--max-hops", type=int, default=2, dest="max_hops")
    parser.add_argument("--cache-mode", default=None)
    parser.add_argument("--truth-scope", default=None)
    parser.add_argument("--lineage", action="append", default=None)
    parser.add_argument("--no-proactive-truth", action="store_false", dest="proactive_truth")
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    query = opts.query
    pos_root = opts.root
    if opts.root_flag is None and pos_root != "." and os.path.isdir(query) and not os.path.isdir(pos_root):
        query, pos_root = pos_root, query
    root = opts.root_flag or pos_root or "."
    target_files = [v.strip() for raw in (opts.targets or []) for v in raw.split(",") if v.strip()]
    budget = opts.budget
    max_hops = opts.max_hops
    cache_mode = opts.cache_mode
    truth_scope = opts.truth_scope
    lineage_ids = [v.strip() for raw in (opts.lineage or []) for v in raw.split(",") if v.strip()]
    proactive_truth = opts.proactive_truth
    as_json = opts.as_json

    if cache_mode is not None:
        cache_error = hott_kernel._set_graph_cache_mode(cache_mode)
        if cache_error:
            # Track 3: JSON errors go to stdout when --json (was: JSON to stderr).
            if as_json:
                print(json.dumps(cache_error, indent=2))
            else:
                print(f"[PLW Error] {cache_error.get('error')}", file=sys.stderr)
            return 2
    try:
        hott_kernel._bind_memory_scope_to_scan(root)
    except Exception:
        pass
    truth_scope = _resolve_truth_scope(truth_scope)

    result = hott_kernel.kernel_context(
        scan_root=root,
        query=query,
        target_files=target_files or None,
        budget_tokens=budget,
        max_hops=max_hops,
        detail="source",
        output_mode="prompt",
        proactive_truth=proactive_truth,
        truth_scope=truth_scope,
        parent_lineage_ids=lineage_ids,
    )
    if "error" in result:
        if as_json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            print(f"[PLW Error] {result.get('error')}", file=sys.stderr)
        return 1

    registry = result.get("proof_transitions", {}) or {}
    payload = {
        "schema_version": "plw-proof-transitions-v1",
        "query_fingerprint": (result.get("claim_obligations", {}).get("ledger", {}) or {}).get("id"),
        "truth_scope": result.get("truth_scope"),
        "context_status": result.get("context_status"),
        "claim_status": result.get("claim_obligations", {}).get("status"),
        "requested_claims": result.get("claim_obligations", {}).get("requested_claims", []),
        "proof_state": result.get("proof_state", {}),
        "proof_transitions": registry,
        "state_transition_model": result.get("state_transition_model", {}),
        "q_value_model": result.get("q_value_model", {}),
        "shadow_policy": result.get("shadow_policy", {}),
    }
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0

    print("# [PLW Proof Transition Registry]")
    print(f"# Status: {registry.get('status')} | claims={','.join(registry.get('blocked_claims', [])) or 'none'}")
    proof_state = result.get("proof_state", {}) or {}
    if proof_state.get("state_class_id"):
        print(
            f"# Proof state: phase={proof_state.get('phase')} class={proof_state.get('state_class_id')} "
            f"instance={proof_state.get('state_instance_id')}"
        )
    for item in registry.get("candidates", []) or []:
        pref = "*" if item.get("preferred") else "-"
        cost = item.get("cost", {}) or {}
        print(
            f"{pref} {item.get('transition_type')} -> {item.get('authority_domain')} "
            f"[context={cost.get('context')} compute={cost.get('compute')} mutation={cost.get('mutation_risk')}]"
        )
        lineage_id = ((item.get("lineage") or {}).get("id"))
        if lineage_id:
            print(f"  lineage={lineage_id}")
        prior = item.get("outcome_memory_prior", {}) or {}
        if prior.get("available"):
            print(f"  global experience: attempts={prior.get('attempts')} settlement_rate={prior.get('settlement_rate')} (strategy-only)")
        state_prior = item.get("state_conditioned_prior", {}) or {}
        if state_prior.get("available"):
            print(
                f"  state-conditioned experience: attempts={state_prior.get('attempts')} "
                f"settlement_rate={state_prior.get('settlement_rate')} "
                "(P_hat strategy only; Markov sufficiency not proven)"
            )
        q_prior = item.get("q_value_prior", {}) or {}
        if q_prior.get("available"):
            print(
                f"  Q prior: visits={q_prior.get('visits')} q={q_prior.get('q_value')} "
                "(strategy value only; not truth confidence)"
            )
        print(f"  {item.get('command_hint')}")
    shadow = result.get("shadow_policy", {}) or {}
    shadow_pref = shadow.get("shadow_preferred_transition") or {}
    if shadow_pref:
        marker = "DIFFERS" if shadow.get("diverges_from_deterministic") else "same"
        print(
            f"# Shadow policy: {shadow_pref.get('transition_type')} "
            f"p={shadow_pref.get('policy_probability')} ({marker}; advisory-only)"
        )
        print("# Shadow probability is action preference, NOT truth confidence; deterministic registry ranking remains authoritative in v1.")
    ledger = registry.get("ledger", {}) or {}
    if ledger.get("id"):
        print(f"# AUDIT=plw accountability {ledger.get('id')}")
    print("# Registry is reference-only; execute externally and revalidate the claim gate afterward.")
    return 0


def cmd_kan(args: List[str]) -> int:
    if not args:
        print("Usage: plw kan <target_module_or_query> [root] [--mode lan|ran|both] [--depth N] [--cache-mode auto|refresh|off] [--json]")
        return 0
    # Track 3: argparse via the shared wrapper (was a manual loop that
    # took args[0] as the target whatever it was and swallowed bad ints).
    parser = _PlwArgumentParser(prog="plw kan")
    parser.add_argument("target")
    parser.add_argument("root", nargs="?", default=".")
    parser.add_argument("--root", default=None, dest="root_flag")
    parser.add_argument("--mode", default="both")
    parser.add_argument("--depth", "--max-depth", type=int, default=2, dest="max_depth")
    parser.add_argument("--cache-mode", default=None)
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    target = opts.target
    if opts.root_flag is None and opts.root is not None and os.path.isdir(target) and not os.path.isdir(opts.root):
        target, root = opts.root, target
    else:
        root = opts.root_flag or opts.root or "."
    mode = opts.mode
    max_depth = opts.max_depth
    cache_mode = opts.cache_mode
    as_json = opts.as_json

    if cache_mode is not None:
        cache_error = hott_kernel._set_graph_cache_mode(cache_mode)
        if cache_error:
            _format_kan_output(cache_error, as_json=as_json)
            return 2

    # Check if target is a module file or path
    is_module_target = (
        (Path(target).exists() and not os.path.isdir(target))
        or (os.path.isdir(root) and (Path(root) / target).exists() and not (Path(root) / target).is_dir())
        or "/" in target
        or any(target.endswith(ext) for ext in source_extensions(include_python=True))
    )
    shared_graph = None
    if not is_module_target and " " not in target.strip() and len(target.strip()) >= 4 and os.path.isdir(root):
        try:
            from codebase.topology_analyzers import _resolve_query_target
            shared_graph = hott_kernel._build_kernel_graph(root)
            resolved_stem, _, _ = _resolve_query_target(
                target,
                set(shared_graph.get("vertices", [])),
                scan_root=shared_graph.get("scan_root") or root,
            )
            if resolved_stem:
                target = resolved_stem
                is_module_target = True
        except Exception:
            shared_graph = None

    if is_module_target:
        try:
            from memory.kan_extension import impute_module_relations

            # Reuse the same canonical cached SharedGraph used by context/brief/impact.
            # This keeps module-level Kan imputation inside the incremental reference
            # machine instead of reopening and reparsing every source file.
            if shared_graph is None:
                shared_graph = hott_kernel._build_kernel_graph(root)
            res = impute_module_relations(target, shared_graph=shared_graph)
            if isinstance(res, dict):
                res.setdefault("graph_cache", shared_graph.get("cache", {}))
            _format_kan_output(res, as_json=as_json)
            return 0 if "error" not in res else 1
        except Exception as exc:
            # A path-like target is an explicit module-level request. Do not silently
            # reinterpret a failed module analysis as a memory query; surface the
            # failed transition so the agent can recover deterministically.
            res = {
                "error": "module_kan_failed",
                "error_code": "module_kan_failed",
                "target": target,
                "scan_root": root,
                "exception_type": type(exc).__name__,
                "message": str(exc),
            }
            _format_kan_output(res, as_json=as_json)
            return 1

    res = hott_kernel.kernel_memory_kan(target, mode=mode, max_depth=max_depth)
    _format_kan_output(res, as_json=as_json)
    return 0 if "error" not in res else 1


def _apply_baseline_delta(res: Dict[str, Any], baseline_path: str) -> None:
    """Delta attention vs a previous check envelope (stage 4).

    Observations whose stable observation_id was absent from the
    baseline rise from notable to strong with reason
    delta:new_vs_baseline. Reach change is summarized with the same
    reach_delta the stage-3 fixtures use. Limits are stated in the
    output: a baseline envelope may itself be findings-truncated.
    """
    try:
        with open(baseline_path, "r", encoding="utf-8") as handle:
            baseline = json.load(handle)
    except Exception as exc:
        res["delta"] = {"error": f"baseline unreadable: {exc}"}
        return
    baseline_ids = {
        f.get("observation_id")
        for f in (baseline.get("findings") or [])
        if isinstance(f, dict) and f.get("observation_id")
    }
    new_ids = []
    current_ids = set()
    for finding in res.get("findings") or []:
        if not isinstance(finding, dict):
            continue
        oid = finding.get("observation_id")
        if oid:
            current_ids.add(oid)
        if oid and oid not in baseline_ids:
            new_ids.append(oid)
            attention = finding.get("attention")
            if isinstance(attention, dict) and attention.get("level") == "notable":
                attention["level"] = "strong"
                attention.setdefault("reasons", []).append(
                    "delta:new_vs_baseline"
                )
    delta: Dict[str, Any] = {
        "baseline": baseline_path,
        "new_observations": len(new_ids),
        "resolved_observations": len(baseline_ids - current_ids),
        "baseline_findings_truncated": bool(
            baseline.get("findings_truncated")
        ),
    }
    before_reach = baseline.get("reach") or []
    after_reach = res.get("reach") or []
    if before_reach and after_reach:
        try:
            from codebase.topology_analyzers import reach_delta

            rd = reach_delta(before_reach, after_reach)
            delta["reach"] = {
                "changed_files": len(rd.get("changed") or []),
                "new_files": rd.get("new_files") or [],
                "removed_files": rd.get("removed_files") or [],
                "new_isolated_entrypoints": (
                    rd.get("new_isolated_entrypoints") or []
                ),
                "test_path_lost": rd.get("test_path_lost") or [],
                "test_path_gained": rd.get("test_path_gained") or [],
            }
        except Exception as exc:
            delta["reach"] = {"error": str(exc)}
    res["delta"] = delta
    # Attention counts changed; keep the summary honest.
    summary = res.get("unified_summary")
    if isinstance(summary, dict):
        surface = summary.get("observation_surface")
        if isinstance(surface, dict):
            counts = {"strong": 0, "notable": 0, "none": 0}
            for finding in res.get("findings") or []:
                level = _attention_level_of(finding)
                if level in counts:
                    counts[level] += 1
            # Envelope may be truncated vs total; only restate counts
            # when the envelope holds every finding.
            if not res.get("findings_truncated"):
                surface["findings_by_attention"] = counts


def cmd_check(args: List[str]) -> int:
    parser = _PlwArgumentParser(
        prog="plw check",
        description="Structural observation map (topo.* + hott.* by default). "
                    "No built-in severity or verdict: verdicts come only from "
                    "project policy_rules in .plw/calibration.json. Attention "
                    "'notable' is the normal state, not a work queue; 'strong' "
                    "means a declared combination/policy/delta rule fired.",
        epilog="Read unified_summary.coverage before calling a repo clean: "
               "files_discovered = analyzed + excluded + failed, plus "
               "analyzers_not_run and suppressions_applied. Inventory classes "
               "public_surface (publish-declared, no in-repo importer) and "
               "entrypoint_candidate (CLI-shaped or shell shebang/"
               "executable, unproven) are neither "
               "orphans nor proven entrypoints; ambiguous dynamic-import "
               "and dynamic shell-path candidates stay potential_unproven. "
               "Shell (.sh/.bash) is a source class: script_reference "
               "edges (source/bash/exec/path call), never imports. "
               "Config (.json/.yaml/.yml/.toml, Makefile, workflow YAML) "
               "is its own class in coverage.config, outside the code "
               "invariant: platform_convention (package.json/tsconfig/"
               "Makefile/workflow), literal_referenced (heuristic "
               "file:line, match_kind path vs basename_only; a "
               "generic basename like config.json only counts on a "
               "path match), unreferenced_config inventory at attention "
               "none (outside-repo references not visible), lockfiles "
               "excluded with reason. A literal Makefile/config "
               "reference raises a shell candidate to config_referenced. "
               "Declared limit: extensionless scripts are not graph "
               "nodes. "
               "Stale suppressions for "
               "analyzers that did not run (opt-in perf.* by default) surface "
               "only via plw calibrate status (file level) or plw check "
               "--include-perf; a default check never judges their staleness. "
               "Example: plw check . --json",
    )
    parser.add_argument("root", nargs="?", default=".", help="target repo root (default: .)")
    parser.add_argument("--root", default=None, dest="root_flag", help="explicit root; wins over positional")
    parser.add_argument("--analyzers", default=None, help="comma-separated analyzer names (default: structural set)")
    parser.add_argument(
        "--include-perf",
        action="store_true",
        dest="include_perf",
        help="Opt in to perf.* coding-pattern heuristics (excluded from default structural check)",
    )
    parser.add_argument("--cache-mode", default=None, help="graph cache mode (auto/refresh/off)")
    parser.add_argument("--limit", type=int, default=None, help="cap findings shown (default: bounded; --all for every finding)")
    parser.add_argument("--target", "--targets", "--file", "--files", action="append", default=[], dest="target_filters", help="only findings touching these files")
    parser.add_argument("--all", action="store_true", dest="all_findings", help="show every finding")
    parser.add_argument(
        "--fail-on-policy", action="store_true", dest="fail_on_policy",
        help="Exit 2 when a project-declared policy rule verdict is fail, "
             "a fail rule is stale (can never match), or calibration is "
             "present but invalid. Without this flag check never fails "
             "on observations.",
    )
    parser.add_argument(
        "--baseline", default=None,
        help="Previous `plw check --json` output file; observations new "
             "vs baseline rise to strong attention (delta).",
    )
    parser.add_argument("--compact", action="store_true", dest="compact", help="smaller findings cap for agent context")
    parser.add_argument("--json", action="store_true", dest="as_json", help="machine-readable envelope (coverage, inventory, policy)")
    opts = _parse_cli_args(parser, args)
    root = opts.root_flag or opts.root or "."
    analyzers = opts.analyzers.split(",") if opts.analyzers else None
    cache_mode = opts.cache_mode
    as_json = opts.as_json
    target_filters = [p.strip() for item in (opts.target_filters or []) for p in str(item).split(",") if p.strip()]
    # --all wins over --limit; --compact defaults to the compact slot cap when neither --all nor --limit is set.
    if opts.all_findings:
        findings_limit = None
    elif opts.limit is not None:
        findings_limit = opts.limit
    elif opts.compact:
        findings_limit = hott_kernel._CHECK_COMPACT_FINDINGS_LIMIT
    else:
        findings_limit = hott_kernel._CHECK_FINDINGS_LIMIT

    if cache_mode is not None:
        cache_error = hott_kernel._set_graph_cache_mode(cache_mode)
        if cache_error:
            _format_check_output(cache_error, as_json=as_json)
            return 2

    res = hott_kernel.kernel_analyze(
        root,
        analyzer_names=analyzers,
        output_mode="summary",
        findings_limit=None if target_filters else findings_limit,
        compact=opts.compact,
        include_perf=opts.include_perf,
    )
    if target_filters and "error" not in res and isinstance(res.get("findings"), list):
        root_abs = os.path.abspath(root).replace("\\", "/").rstrip("/")
        path_keys = (
            "file", "target_file", "source", "convergence", "source_boundary",
            "target_boundary", "cycle", "files", "intermediate_nodes",
            "path_one", "path_two", "cycle_basis",
        )

        def _extract_paths(obj: Any, acc: List[str]) -> None:
            if isinstance(obj, str) and obj.strip():
                acc.append(obj.strip())
            elif isinstance(obj, list):
                for it in obj:
                    _extract_paths(it, acc)

        def _norm_rel(raw_path: str) -> str:
            rp = raw_path.replace("\\", "/").strip()
            if root_abs and rp.startswith(root_abs + "/"):
                return rp[len(root_abs) + 1:].lower()
            return rp.lstrip("./").lower()

        def _norm_flt(flt: str) -> str:
            f_norm = flt.replace("\\", "/").strip().strip("/")
            if root_abs and f_norm.startswith(root_abs + "/"):
                f_norm = f_norm[len(root_abs) + 1:]
            return f_norm.lower()

        def _path_matches_strict(rp_l: str, f_l: str) -> bool:
            if not f_l:
                return False
            has_sep_or_ext = ("/" in f_l) or (os.path.splitext(os.path.basename(f_l))[1] != "")
            if has_sep_or_ext:
                if rp_l == f_l or rp_l.endswith("/" + f_l) or rp_l.startswith(f_l + "/") or ("/" + f_l + "/") in ("/" + rp_l + "/"):
                    return True
                if os.path.splitext(os.path.basename(f_l))[1] == "":
                    rp_no_ext = os.path.splitext(rp_l)[0]
                    if rp_no_ext == f_l or rp_no_ext.endswith("/" + f_l):
                        return True
                return False
            base = os.path.basename(rp_l)
            stem = os.path.splitext(base)[0]
            if stem == f_l or base == f_l:
                return True
            f_col = re.sub(r"[._-]+", "", f_l)
            if len(f_col) >= 4 and re.sub(r"[._-]+", "", stem) == f_col:
                return True
            return False

        def _path_matches_segment(rp_l: str, f_l: str) -> bool:
            if not f_l or "/" in f_l or os.path.splitext(os.path.basename(f_l))[1] != "":
                return False
            return ("/" + f_l + "/") in ("/" + rp_l + "/") or rp_l == f_l

        orig_findings = res["findings"]
        finding_paths: List[Tuple[Dict[str, Any], List[str]]] = []
        for finding in orig_findings:
            if not isinstance(finding, dict):
                continue
            cand_paths: List[str] = []
            for pk in path_keys:
                if pk in finding:
                    _extract_paths(finding.get(pk), cand_paths)
            finding_paths.append((finding, [_norm_rel(cp) for cp in cand_paths]))

        matched_ids: set[int] = set()
        for raw_flt in target_filters:
            f_l = _norm_flt(raw_flt)
            strict_hits = [
                idx for idx, (_, rps) in enumerate(finding_paths)
                if any(_path_matches_strict(rp_l, f_l) for rp_l in rps)
            ]
            if strict_hits:
                matched_ids.update(strict_hits)
            else:
                seg_hits = [
                    idx for idx, (_, rps) in enumerate(finding_paths)
                    if any(_path_matches_segment(rp_l, f_l) for rp_l in rps)
                ]
                matched_ids.update(seg_hits)
        filtered_findings = [finding_paths[i][0] for i in sorted(matched_ids)]
        truncated_after_filter = False
        total_matched = len(filtered_findings)
        if findings_limit is not None and total_matched > findings_limit:
            filtered_findings = filtered_findings[:findings_limit]
            truncated_after_filter = True
        res["findings"] = filtered_findings
        res["findings_truncated"] = truncated_after_filter
        res["target_filter"] = target_filters
        res["unfiltered_findings_count"] = len(orig_findings)
        summary = res.get("unified_summary")
        if isinstance(summary, dict):
            att_counts: Dict[str, int] = {}
            for item in filtered_findings:
                level = _attention_level_of(item)
                att_counts[level] = att_counts.get(level, 0) + 1
            summary["total_findings"] = total_matched
            surface = summary.get("observation_surface")
            if isinstance(surface, dict):
                surface["findings_by_attention"] = att_counts
    if opts.baseline and "error" not in res:
        _apply_baseline_delta(res, opts.baseline)
    _format_check_output(res, as_json=as_json)
    if "error" in res:
        return 1
    if opts.fail_on_policy:
        # Only declared policy verdicts gate here (findings, inventory,
        # and correlations alike -- the split is in summary.policy).
        # Baseline-delta strong attention is not a verdict and never
        # affects this exit code.
        summary = res.get("unified_summary") or {}
        verdicts = (summary.get("policy") or {}).get("verdicts") or {}
        calibration_invalid = bool(
            summary.get("calibration_present")
            and not summary.get("calibration_valid", True)
        )
        # A stale fail rule (typo analyzer, dead file_pattern) can
        # never match, so it never produces a fail verdict; gating
        # on verdicts alone exited 0 (formal policy check
        # 2026-12-21). Fail-closed means it gates too.
        stale_fail = summary.get("calibration_policy_stale_fail_count")
        if stale_fail is None:
            stale_fail = (summary.get("policy") or {}).get(
                "stale_fail_count", 0
            )
        if (
            verdicts.get("fail", 0) > 0
            or int(stale_fail or 0) > 0
            or calibration_invalid
        ):
            return 2
    return 0


def cmd_steer(args: List[str]) -> int:
    parser = _PlwArgumentParser(prog="plw steer")
    parser.add_argument("root", nargs="?", default=".")
    parser.add_argument("goal", nargs="?", default=None)
    parser.add_argument("--root", default=None, dest="root_flag")
    parser.add_argument("--goal", "--query", "--task", default=None, dest="goal_flag")
    parser.add_argument("--cache-mode", default=None)
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    pos_root = opts.root or "."
    if opts.root_flag is None:
        if opts.goal is not None and os.path.isdir(opts.goal) and not os.path.isdir(pos_root):
            pos_root = opts.goal
        elif opts.goal is None and pos_root != "." and not os.path.isdir(pos_root) and " " in pos_root:
            pos_root = "."
    root = opts.root_flag or pos_root or "."
    cache_mode = opts.cache_mode
    as_json = opts.as_json

    if cache_mode is not None:
        cache_error = hott_kernel._set_graph_cache_mode(cache_mode)
        if cache_error:
            _format_steer_output(cache_error, as_json=as_json)
            return 2

    # Cross-domain steer preferred if available
    if getattr(hott_kernel, "CROSS_DOMAIN_AVAILABLE", False):
        res = hott_kernel.kernel_xsteer(root, output_mode="full")
    else:
        res = hott_kernel.kernel_steer(root, output_mode="full")
    _format_steer_output(res, as_json=as_json)
    return 0 if "error" not in res else 1
