"""Memory store/recall/consolidation/bridge/Kan, cross-domain bridge, and context fibration commands."""
from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional

from core.kernel import runtime as _rt
from core.observation_schema import attention_level as _attention_level
from core.kernel.runtime import (
    CROSS_DOMAIN_AVAILABLE,
    ENCODER_AVAILABLE,
    FIBRATION_AVAILABLE,
    KAN_EXTENSION_AVAILABLE,
    MEMORY_AVAILABLE,
    MEMORY_RUNTIME_AVAILABLE,
    MEMORY_SYNTH_AVAILABLE,
    REGISTRY_AVAILABLE,
    SHARED_GRAPH_AVAILABLE,
    _bind_memory_scope_to_scan,
    _build_kernel_graph,
    _exception_result,
    _kernel_error,
    _run_kernel_analyzers,
    _validate_scan_root,
    add_to_section,
    assemble_memory_prompt_block,
    auto_store_findings,
    build_memory_graph,
    check_consolidation_trigger,
    compute_memory_fingerprint,
    consolidate_memories,
    cross_domain_steer,
    descend_from_fiber,
    detect_memory_drift,
    encode_topological_invariants,
    establish_memory_baseline,
    fiber_status,
    filter_findings_for_memory,
    generate_memory_steering_signals,
    get_memory_context_for_file,
    get_memory_stats,
    get_section_status,
    get_structural_analyzers,
    graph_content_signature,
    init_fiber,
    kan_retrieve,
    lift_to_fiber,
    list_archived_fibers,
    load_memory_baseline,
    memory_runtime_provenance,
    recall_memories,
    run_memory_analyzers,
    start_section,
    store_association,
    store_memory,
    switch_base,
    transport_from_archive,
)
from core.kernel.inspection import _detect_cross_analyzer_correlations

def kernel_memory_store(
    memory_type: str,
    content: str,
    source: str = "manual",
    importance: float = 0.5,
    tags: Optional[str] = None,
) -> Dict[str, Any]:
    """Simpan memori baru."""
    if not MEMORY_AVAILABLE:
        return {"error": "memory modules not available"}

    tag_list = [t.strip() for t in tags.split(",")] if tags else []

    try:
        memory = store_memory(
            memory_type=memory_type,
            content=content,
            source=source,
            importance=importance,
            tags=tag_list,
        )
        return {
            "schema_version": "4.1.0-memory",
            "mode": "memory_store",
            "status": "stored",
            "memory": memory,
            "memory_scope": memory_runtime_provenance() if MEMORY_RUNTIME_AVAILABLE else {},
        }
    except Exception as exc:
        return _exception_result(exc)


def kernel_memory_get(memory_id: str) -> Dict[str, Any]:
    """Recover one exact canonical memory record by ID for evidence-debt settlement."""
    if not MEMORY_AVAILABLE:
        return {"error": "memory modules not available"}
    try:
        try:
            from memory.store import get_memory
        except ImportError:
            from memory_store import get_memory
        memory = get_memory(memory_id)
        if memory is None:
            return _kernel_error(
                "memory_not_found",
                f"Memory not found: {memory_id}",
                memory_id=memory_id,
            )
        return {
            "schema_version": "4.1.0-memory",
            "mode": "memory_get",
            "memory": memory,
            "memory_scope": memory_runtime_provenance() if MEMORY_RUNTIME_AVAILABLE else {},
            "authority": "historical_or_procedural_memory; verify current-source claims against source",
        }
    except Exception as exc:
        return _exception_result(exc)


def kernel_memory_recall(
    query: Optional[str] = None,
    memory_type: Optional[str] = None,
    tags: Optional[str] = None,
    limit: int = 20,
) -> Dict[str, Any]:
    """Recall memori berdasarkan filter."""
    if not MEMORY_AVAILABLE:
        return {"error": "memory modules not available"}

    tag_list = [t.strip() for t in tags.split(",")] if tags else None

    results = recall_memories(
        query=query,
        memory_type=memory_type,
        tags=tag_list,
        limit=limit,
        cache_mode=_rt._ACTIVE_GRAPH_CACHE_MODE,
    )

    return {
        "schema_version": "4.1.0-memory",
        "mode": "memory_recall",
        "query": query,
        "memory_type": memory_type,
        "results": results,
        "count": len(results),
        "memory_scope": memory_runtime_provenance() if MEMORY_RUNTIME_AVAILABLE else {},
    }


def kernel_memory_analyze(
    analyzer_names: Optional[List[str]] = None,
    output_mode: str = "full",
    include_historical: bool = False,
    include_provenance: bool = False,
) -> Dict[str, Any]:
    """Analisis topologi memori."""
    if not MEMORY_AVAILABLE:
        return {"error": "memory modules not available"}

    memory_graph = build_memory_graph(
        include_historical=include_historical,
        include_provenance=include_provenance,
    )
    analyzer_output = run_memory_analyzers(memory_graph, analyzer_names)

    total_findings = sum(
        len(r.get("findings", []))
        for r in analyzer_output.get("results", {}).values()
    )
    severity_counts = {"high": 0, "medium": 0, "low": 0}
    for r in analyzer_output.get("results", {}).values():
        for f in r.get("findings", []):
            sev = f.get("severity", "low")
            if sev in severity_counts:
                severity_counts[sev] += 1

    total_memories = memory_graph["summary"]["total_memories"]
    weighted_sum = (
        severity_counts["high"] * 3
        + severity_counts["medium"] * 2
        + severity_counts["low"] * 1
    )
    pressure = weighted_sum / max(1, total_memories)
    health_score = round(1.0 / (1.0 + pressure), 3)
    health_model = {
        "name": "severity_weighted_structural_pressure_v1",
        "formula": "1 / (1 + weighted_finding_count / max(1, current_vertices))",
        "weighted_finding_count": weighted_sum,
        "structural_pressure": round(pressure, 6),
        "not_correctness_or_truth_score": True,
        "healthy_fragmentation_possible": True,
        "bridge_requires_relation_witness": True,
    }
    betti_breakdown = analyzer_output.get("results", {}).get(
        "mem.betti_breakdown", {}
    )
    betti_data = betti_breakdown.get("betti_numbers", {})
    betti_numbers = {
        "beta_0": int(betti_data.get("beta_0", 0)),
        "beta_1": int(betti_data.get("beta_1_total", 0)),
        "beta_2": 0,
    }
    memory_archetype = analyzer_output.get("results", {}).get(
        "mem.manifold", {}
    ).get("summary", {}).get("memory_archetype", "unknown")
    circular_summary = analyzer_output.get("results", {}).get(
        "mem.circular", {}
    ).get("summary", {})
    cycle_semantics = {
        "beta_1_is_not_directed_cycle_count": True,
        "directed_reasoning_cycle_witness_count": (
            betti_breakdown.get("summary", {}).get(
                "directed_reasoning_cycle_witness_count", 0
            )
        ),
        "directed_cycle_witness_semantics": circular_summary.get(
            "directed_cycle_witness_semantics",
            "deduplicated DFS back-edge witnesses; not all elementary cycles",
        ),
    }

    if output_mode == "summary":
        return {
            "schema_version": "4.1.0-memory",
            "mode": "memory_analyze",
            "topological_model": memory_graph.get("model", {}),
            "cycle_semantics": cycle_semantics,
            "betti_numbers": betti_numbers,
            "memory_archetype": memory_archetype,
            "memory_stats": memory_graph["summary"],
            "memory_health_score": health_score,
            "memory_health_model": health_model,
            "findings_by_severity": severity_counts,
            "total_findings": total_findings,
            "analyzers_run": analyzer_output["analyzers_run"],
            "analyzers_failed": analyzer_output.get("analyzers_failed", 0),
            "analyzer_errors": analyzer_output.get("errors", {}),
        }

    return {
        "schema_version": "4.1.0-memory",
        "mode": "memory_analyze",
        "topological_model": memory_graph.get("model", {}),
        "cycle_semantics": cycle_semantics,
        "betti_numbers": betti_numbers,
        "memory_archetype": memory_archetype,
        "memory_graph_summary": memory_graph["summary"],
        "analyzers": analyzer_output,
        "memory_health_score": health_score,
        "memory_health_model": health_model,
        "unified_summary": {
            "total_memories": total_memories,
            "total_associations": memory_graph["summary"]["total_associations"],
            "total_findings": total_findings,
            "findings_by_severity": severity_counts,
            "memory_health_score": health_score,
            "memory_health_model": health_model,
            "betti_numbers": betti_numbers,
            "memory_archetype": memory_archetype,
        },
    }


def kernel_memory_stats() -> Dict[str, Any]:
    """Statistik memory store."""
    if not MEMORY_AVAILABLE:
        return {"error": "memory modules not available"}

    stats = get_memory_stats()
    return {
        "schema_version": "4.1.0-memory",
        "mode": "memory_stats",
        **stats,
    }


def kernel_memory_associate(
    from_id: str,
    to_id: str,
    assoc_type: str,
    strength: float = 0.5,
) -> Dict[str, Any]:
    """Buat asosiasi antara dua memori."""
    if not MEMORY_AVAILABLE:
        return {"error": "memory modules not available"}

    try:
        assoc = store_association(
            from_id=from_id,
            to_id=to_id,
            assoc_type=assoc_type,
            strength=strength,
        )
        return {
            "schema_version": "4.1.0-memory",
            "mode": "memory_associate",
            "status": "associated",
            "association": assoc,
        }
    except Exception as exc:
        return _exception_result(exc)


def kernel_memory_consolidate(
    source_ids: List[str],
    content: str,
    tags: Optional[str] = None,
    importance: float = 0.9,
) -> Dict[str, Any]:
    """Konsolidasi memori (colimit operation)."""
    if not MEMORY_AVAILABLE:
        return {"error": "memory modules not available"}

    tag_list = [t.strip() for t in tags.split(",")] if tags else []

    try:
        result = consolidate_memories(
            source_ids=source_ids,
            content=content,
            tags=tag_list,
            importance=importance,
        )
        return {
            "schema_version": "4.1.0-memory",
            "mode": "memory_consolidate",
            "status": "consolidated",
            **result,
        }
    except Exception as exc:
        return _exception_result(exc)


def kernel_memory_steer(output_mode: str = "full") -> Dict[str, Any]:
    """Memory steering: topology → reasoning strategy."""
    if not MEMORY_AVAILABLE or not MEMORY_SYNTH_AVAILABLE:
        return {"error": "memory modules not available"}

    # Build memory graph
    memory_graph = build_memory_graph()

    # Run manifold analyzer untuk Betti numbers
    from memory.analyzers import analyze_manifold
    manifold_result = analyze_manifold(memory_graph)
    manifold_data = manifold_result.get("manifold", {})

    # Compute health score
    from memory.analyzers import run_memory_analyzers
    analyzer_output = run_memory_analyzers(memory_graph)
    severity_counts = {"high": 0, "medium": 0, "low": 0}
    for r in analyzer_output.get("results", {}).values():
        for f in r.get("findings", []):
            sev = f.get("severity", "low")
            if sev in severity_counts:
                severity_counts[sev] += 1

    total_memories = memory_graph["summary"]["total_memories"]
    weighted_sum = (
        severity_counts["high"] * 3
        + severity_counts["medium"] * 2
        + severity_counts["low"] * 1
    )
    pressure = weighted_sum / max(1, total_memories)
    health_score = round(1.0 / (1.0 + pressure), 3)

    # Compute fingerprint
    memory_stats = memory_graph["summary"]
    fingerprint = compute_memory_fingerprint(manifold_data, memory_stats)

    # Load baseline & detect drift
    baseline = load_memory_baseline()
    drift = detect_memory_drift(fingerprint, baseline)

    # Generate steering signals
    directed_reasoning_count = (
        analyzer_output.get("results", {})
        .get("mem.betti_breakdown", {})
        .get("summary", {})
        .get("directed_reasoning_cycle_witness_count", 0)
    )
    signals = generate_memory_steering_signals(
        fingerprint,
        drift,
        health_score,
        directed_reasoning_cycle_witness_count=directed_reasoning_count,
    )

    # Assemble prompt block
    prompt_block = assemble_memory_prompt_block(fingerprint, drift, signals, health_score)

    if output_mode == "summary":
        return {
            "schema_version": "4.1.0-memory",
            "mode": "memory_steer",
            "summary": {
                "has_baseline": drift.get("has_baseline", False),
                "drift_interpretation": drift.get("interpretation", "no_baseline"),
                "reasoning_strategy": signals["reasoning_strategy"],
                "reasoning_budget": signals["reasoning_budget"],
                "regrounding_needed": signals["regrounding_needed"],
                "health_score": health_score,
            },
            "steering_signals": signals,
        }

    return {
        "schema_version": "4.1.0-memory",
        "mode": "memory_steer",
        "fingerprint": fingerprint,
        "health_score": health_score,
        "drift_analysis": drift,
        "steering_signals": signals,
        "steering_prompt_block": prompt_block,
    }


def kernel_memory_establish() -> Dict[str, Any]:
    """Establish memory baseline."""
    if not MEMORY_AVAILABLE or not MEMORY_SYNTH_AVAILABLE:
        return {"error": "memory modules not available"}

    # Build graph & compute fingerprint
    memory_graph = build_memory_graph()
    from memory.analyzers import analyze_manifold, run_memory_analyzers
    manifold_result = analyze_manifold(memory_graph)
    manifold_data = manifold_result.get("manifold", {})

    # Compute health score
    analyzer_output = run_memory_analyzers(memory_graph)
    severity_counts = {"high": 0, "medium": 0, "low": 0}
    for r in analyzer_output.get("results", {}).values():
        for f in r.get("findings", []):
            sev = f.get("severity", "low")
            if sev in severity_counts:
                severity_counts[sev] += 1

    total_memories = memory_graph["summary"]["total_memories"]
    weighted_sum = (
        severity_counts["high"] * 3
        + severity_counts["medium"] * 2
        + severity_counts["low"] * 1
    )
    pressure = weighted_sum / max(1, total_memories)
    health_score = round(1.0 / (1.0 + pressure), 3)

    # Compute fingerprint
    fingerprint = compute_memory_fingerprint(manifold_data, memory_graph["summary"])

    # Establish baseline
    result = establish_memory_baseline(fingerprint, health_score)

    return {
        "schema_version": "4.1.0-memory",
        "mode": "memory_establish",
        **result,
    }


def kernel_memory_drift() -> Dict[str, Any]:
    """Detect memory drift against baseline."""
    if not MEMORY_AVAILABLE or not MEMORY_SYNTH_AVAILABLE:
        return {"error": "memory modules not available"}

    # Build graph & compute fingerprint
    memory_graph = build_memory_graph()
    from memory.analyzers import analyze_manifold
    manifold_result = analyze_manifold(memory_graph)
    manifold_data = manifold_result.get("manifold", {})

    fingerprint = compute_memory_fingerprint(manifold_data, memory_graph["summary"])

    # Load baseline & detect drift
    baseline = load_memory_baseline()
    drift = detect_memory_drift(fingerprint, baseline)

    return {
        "schema_version": "4.1.0-memory",
        "mode": "memory_drift",
        "fingerprint": fingerprint,
        "drift_analysis": drift,
    }


def kernel_memory_consolidate_by_tag(
    tag: str,
    content: Optional[str] = None,
    importance: float = 0.9,
) -> Dict[str, Any]:
    """Konsolidasi memori berdasarkan tag."""
    if not MEMORY_AVAILABLE:
        return {"error": "memory modules not available"}
    try:
        from memory.store import consolidate_by_tag
        result = consolidate_by_tag(tag=tag, content=content, importance=importance)
        return {
            "schema_version": "4.1.0-memory",
            "mode": "memory_consolidate_by_tag",
            **result,
        }
    except Exception as exc:
        return _exception_result(exc)


def kernel_memory_consolidate_auto(
    min_group_size: int = 3,
    importance: float = 0.9,
) -> Dict[str, Any]:
    """Otomatis konsolidasi semua tag groups yang memenuhi threshold."""
    if not MEMORY_AVAILABLE:
        return {"error": "memory modules not available"}
    try:
        from memory.store import consolidate_by_tag_auto
        result = consolidate_by_tag_auto(
            min_group_size=min_group_size,
            importance=importance,
        )
        return {
            "schema_version": "4.1.0-memory",
            "mode": "memory_consolidate_auto",
            **result,
        }
    except Exception as exc:
        return _exception_result(exc)


def kernel_memory_unconsolidated_tags() -> Dict[str, Any]:
    """Lihat ringkasan unconsolidated memories by tag."""
    if not MEMORY_AVAILABLE:
        return {"error": "memory modules not available"}
    try:
        from memory.store import get_unconsolidated_by_tag
        result = get_unconsolidated_by_tag()
        return {
            "schema_version": "4.1.0-memory",
            "mode": "memory_unconsolidated_tags",
            **result,
        }
    except Exception as exc:
        return _exception_result(exc)


def kernel_memory_betti_breakdown() -> Dict[str, Any]:
    """Hitung β₁ breakdown per kategori edge type."""
    if not MEMORY_AVAILABLE:
        return {"error": "memory modules not available"}
    try:
        from memory.graph import build_memory_graph
        from memory.analyzers import analyze_betti_breakdown
        memory_graph = build_memory_graph()
        result = analyze_betti_breakdown(memory_graph)
        return {
            "schema_version": "4.1.0-memory",
            "mode": "memory_betti_breakdown",
            **result,
        }
    except Exception as exc:
        return _exception_result(exc)


def kernel_memory_compact(
    only_consolidated: bool = True,
    memory_type: str = "episodic",
    dry_run: bool = False,
    restore: bool = False,
    restore_all: bool = False,
    restore_id: Optional[str] = None,
    stats: bool = False,
) -> Dict[str, Any]:
    """Memory compact: quotient forgetting untuk archived memories."""
    if not MEMORY_AVAILABLE:
        return {"error": "memory modules not available"}

    try:
        from memory.store import (
            compact_memories, get_archive_stats,
            restore_memory, restore_all_archived,
        )
        from memory.graph import build_memory_graph
        from memory.analyzers import analyze_manifold
    except ImportError as exc:
        return {"error": f"import failed: {exc}"}

    # Mode: stats
    if stats:
        archive_stats = get_archive_stats()
        # Hitung Betti untuk active graph
        active_graph = build_memory_graph(include_archived=False)
        active_manifold = analyze_manifold(active_graph)
        # Hitung Betti untuk full graph (termasuk archived)
        full_graph = build_memory_graph(include_archived=True)
        full_manifold = analyze_manifold(full_graph)

        return {
            "schema_version": "4.1.0-memory",
            "mode": "memory_compact_stats",
            "archive_stats": archive_stats,
            "active_graph_betti": active_manifold["manifold"]["betti_numbers"],
            "full_graph_betti": full_manifold["manifold"]["betti_numbers"],
        }

    # Mode: restore
    if restore_all:
        result = restore_all_archived()
        return {
            "schema_version": "4.1.0-memory",
            "mode": "memory_compact_restore",
            **result,
        }

    if restore_id:
        result = restore_memory(restore_id)
        if result is None:
            return {"error": f"Memory not found: {restore_id}"}
        return {
            "schema_version": "4.1.0-memory",
            "mode": "memory_compact_restore",
            "restored": result,
        }

    # Mode: compact (dengan Betti impact analysis)
    # Hitung Betti SEBELUM compact
    graph_before = build_memory_graph(include_archived=False)
    manifold_before = analyze_manifold(graph_before)
    betti_before = manifold_before["manifold"]["betti_numbers"]

    # Execute compact
    compact_result = compact_memories(
        only_consolidated=only_consolidated,
        memory_type=memory_type,
        dry_run=dry_run,
    )

    if dry_run:
        return {
            "schema_version": "4.1.0-memory",
            "mode": "memory_compact",
            **compact_result,
            "betti_before": betti_before,
        }

    # Hitung Betti SESUDAH compact
    graph_after = build_memory_graph(include_archived=False)
    manifold_after = analyze_manifold(graph_after)
    betti_after = manifold_after["manifold"]["betti_numbers"]

    # Hitung Betti impact
    betti_impact = {
        "beta_0": {"before": betti_before["beta_0"], "after": betti_after["beta_0"],
                    "delta": betti_after["beta_0"] - betti_before["beta_0"]},
        "beta_1": {"before": betti_before["beta_1"], "after": betti_after["beta_1"],
                    "delta": betti_after["beta_1"] - betti_before["beta_1"]},
        "beta_2": {"before": betti_before["beta_2"], "after": betti_after["beta_2"],
                    "delta": betti_after["beta_2"] - betti_before["beta_2"]},
    }

    return {
        "schema_version": "4.1.0-memory",
        "mode": "memory_compact",
        **compact_result,
        "betti_before": betti_before,
        "betti_after": betti_after,
        "betti_impact": betti_impact,
    }


def kernel_memory_bridge(
    from_id: str,
    to_id: str,
    assoc_type: str = "semantic",
    strength: float = 0.7,
    safe_mode: bool = True,
) -> Dict[str, Any]:
    """Manual bridge antara dua memories."""
    if not MEMORY_AVAILABLE:
        return {"error": "memory modules not available"}
    try:
        from memory.store import bridge_memories
        result = bridge_memories(
            from_id=from_id,
            to_id=to_id,
            assoc_type=assoc_type,
            strength=strength,
            safe_mode=safe_mode,
        )
        return {
            "schema_version": "4.1.0-memory",
            "mode": "memory_bridge",
            **result,
        }
    except Exception as exc:
        return _exception_result(exc)


def kernel_memory_bridge_auto(
    min_shared_tags: int = 1,
    assoc_type: str = "semantic",
    safe_mode: bool = True,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Auto bridge: hubungkan semantic memories yang share tags."""
    if not MEMORY_AVAILABLE:
        return {"error": "memory modules not available"}
    try:
        from memory.store import bridge_auto
        result = bridge_auto(
            min_shared_tags=min_shared_tags,
            assoc_type=assoc_type,
            safe_mode=safe_mode,
            dry_run=dry_run,
        )
        return {
            "schema_version": "4.1.0-memory",
            "mode": "memory_bridge_auto",
            **result,
        }
    except Exception as exc:
        return _exception_result(exc)


def kernel_memory_bridge_candidates(
    min_shared_tags: int = 1,
) -> Dict[str, Any]:
    """Lihat kandidat bridge sebelum eksekusi."""
    if not MEMORY_AVAILABLE:
        return {"error": "memory modules not available"}
    try:
        from memory.store import get_bridge_candidates
        result = get_bridge_candidates(min_shared_tags=min_shared_tags)
        return {
            "schema_version": "4.1.0-memory",
            "mode": "memory_bridge_candidates",
            **result,
        }
    except Exception as exc:
        return _exception_result(exc)


def kernel_memory_kan(
    query: str,
    mode: str = "both",
    max_depth: int = 2,
) -> Dict[str, Any]:
    """Kan Extension retrieval: structured completion."""
    if not KAN_EXTENSION_AVAILABLE:
        return {"error": "memory_kan_extension not available"}

    try:
        result = kan_retrieve(query, mode=mode, max_depth=max_depth)
        return {
            "schema_version": "4.1.0-memory",
            "mode": "memory_kan",
            **result,
        }
    except Exception as exc:
        return _exception_result(exc)


def kernel_xanalyze(
    scan_root: str = ".",
    analyzer_names: Optional[List[str]] = None,
    output_mode: str = "summary",
    auto_store: bool = True,
) -> Dict[str, Any]:
    """
    Cross-Domain Analyze: analisis codebase + auto-store findings ke memory.
    """
    if not SHARED_GRAPH_AVAILABLE or not REGISTRY_AVAILABLE:
        return {"error": "required modules not available"}

    _bind_memory_scope_to_scan(scan_root)

    # Step 1: Build graph + run analyzers
    graph = _rt._resolve_hook("_build_kernel_graph", _build_kernel_graph)(scan_root)
    analyzer_output = _rt._resolve_hook("_run_kernel_analyzers", _run_kernel_analyzers)(graph, analyzer_names)
    analyzer_results = analyzer_output.get("results", {})

    # Step 2: Synthesize (untuk correlations & fingerprint)
    total_files = graph.get("summary", {}).get("total_files", 0)
    correlations = _detect_cross_analyzer_correlations(graph, analyzer_output)
    fingerprint = {}
    if ENCODER_AVAILABLE:
        enc_res = encode_topological_invariants(
            scan_root,
            shared_graph=graph,
            analyzer_output=analyzer_output,
        )
        if enc_res.get("available"):
            fingerprint = enc_res.get("topological_fingerprint", {})
    if not fingerprint and "hott.manifold" in analyzer_results:
        manifold_data = analyzer_results["hott.manifold"].get("manifold", {})
        fingerprint = {
            "signature_hash": "sha256:unknown",
            "complexity_score": manifold_data.get("complexity_score", 0.0),
            "structural_archetype": manifold_data.get("structural_archetype", "unknown"),
        }

    # Step 3: Selective filter + auto-store
    store_result = {"stored_count": 0, "skipped": True}
    if auto_store and CROSS_DOMAIN_AVAILABLE:
        storeable = filter_findings_for_memory(analyzer_results, correlations)
        full_graph_signature = graph.get("cache", {}).get(
            "graph_content_signature"
        )
        if not full_graph_signature and graph_content_signature is not None:
            full_graph_signature = graph_content_signature(graph)
        file_content_hashes = {
            path: f"sha256:{hashlib.sha256(content.encode('utf-8')).hexdigest()}"
            for path, content in graph.get("file_map", {}).items()
        }
        store_result = auto_store_findings(
            storeable,
            scan_root,
            evidence_signature=fingerprint.get("signature_hash"),
            graph_content_signature=full_graph_signature,
            active_files=graph.get("vertices", []),
            file_content_hashes=file_content_hashes,
            analyzers_observed=analyzer_output.get(
                "analyzers_succeeded", analyzer_results.keys()
            ),
            analyzers_failed=analyzer_output.get("errors", {}).keys(),
        )

    # Step 4: Check consolidation trigger
    consolidation_signal = {"trigger": False}
    reconciled_activity = sum(
        int(store_result.get(key, 0))
        for key in (
            "stored_count", "reused_count", "revised_count",
            "resolved_count", "orphaned_count", "stale_count",
        )
    )
    if CROSS_DOMAIN_AVAILABLE and reconciled_activity > 0:
        consolidation_signal = check_consolidation_trigger()

    # Step 5: Format output
    total_findings = sum(
        len(r.get("findings", [])) for r in analyzer_results.values()
    )
    attention_counts = {"strong": 0, "notable": 0, "none": 0}
    for r in analyzer_results.values():
        for f in r.get("findings", []):
            level = _attention_level(f)
            if level in attention_counts:
                attention_counts[level] += 1

    if output_mode == "summary":
        return {
            "schema_version": "4.1.0-memory",
            "mode": "xanalyze",
            "scan_root": scan_root,
            "graph_cache": graph.get("cache", {}),
            "analyzer_cache": analyzer_output.get("cache", {}),
            "analysis_summary": {
                "total_findings": total_findings,
                "findings_by_attention": attention_counts,
                "correlation_count": len(correlations),
                "archetype": fingerprint.get("structural_archetype", "unknown"),
            },
            "memory_store_result": store_result,
            "consolidation_signal": {
                "consolidation_candidate": consolidation_signal.get("trigger", False),
                "reasons": consolidation_signal.get("reasons", []),
            },
        }

    return {
        "schema_version": "4.1.0-memory",
        "mode": "xanalyze",
        "scan_root": scan_root,
        "graph_cache": graph.get("cache", {}),
        "analyzer_cache": analyzer_output.get("cache", {}),
        "analyzers": analyzer_output,
        "synthesis": {
            "fingerprint": fingerprint,
            "correlations": correlations,
        },
        "memory_store_result": store_result,
        "consolidation_signal": consolidation_signal,
    }


def kernel_xsteer(scan_root: str = ".", output_mode: str = "full") -> Dict[str, Any]:
    """Cross-Domain Steer: unified codebase + memory steering."""
    if not CROSS_DOMAIN_AVAILABLE:
        return {"error": "cross_domain_bridge not available"}

    _bind_memory_scope_to_scan(scan_root)

    root_error = _validate_scan_root(scan_root)
    if root_error:
        return root_error
    graph = _rt._resolve_hook("_build_kernel_graph", _build_kernel_graph)(scan_root)
    structural = get_structural_analyzers() if REGISTRY_AVAILABLE else None
    analyzer_output = _rt._resolve_hook("_run_kernel_analyzers", _run_kernel_analyzers)(graph, structural)
    result = cross_domain_steer(
        scan_root,
        shared_graph=graph,
        analyzer_output=analyzer_output,
    )

    if output_mode == "summary":
        return {
            "schema_version": "4.1.0-memory",
            "mode": "xsteer",
            "graph_cache": graph.get("cache", {}),
            "analyzer_cache": analyzer_output.get("cache", {}),
            "codebase": result.get("codebase_steering", {}),
            "memory": result.get("memory_steering", {}),
            "memory_scope": result.get("memory_scope", {}),
            "consolidation_candidate": result.get("consolidation_signal", {}).get("consolidation_candidate", False),
        }

    return result


def kernel_xcontext(file_path: str) -> Dict[str, Any]:
    """Cross-Domain Context: recall relevant memories untuk file."""
    if not CROSS_DOMAIN_AVAILABLE:
        return {"error": "cross_domain_bridge not available"}

    return get_memory_context_for_file(file_path)


def kernel_fiber(subcommand: str, args: List[str]) -> Dict[str, Any]:
    """Router untuk fiber operations."""
    if not FIBRATION_AVAILABLE:
        return {"error": "memory_fibration not available"}

    if subcommand == "init":
        task = args[0] if len(args) > 0 else "general"
        focus = args[1] if len(args) > 1 else "general"
        return {"schema_version": "4.1.0-memory", "mode": "fiber_init", **init_fiber(task, focus)}

    elif subcommand == "lift":
        query = None
        mem_type = None
        tags = None
        max_lift = 10
        i = 0
        while i < len(args):
            if args[i] == "--query" and i + 1 < len(args):
                query = args[i + 1]
                i += 2
            elif args[i] == "--type" and i + 1 < len(args):
                mem_type = args[i + 1]
                i += 2
            elif args[i] == "--tags" and i + 1 < len(args):
                tags = args[i + 1].split(",")
                i += 2
            elif args[i] == "--max" and i + 1 < len(args):
                try:
                    max_lift = int(args[i + 1])
                except ValueError:
                    pass
                i += 2
            else:
                i += 1
        result = lift_to_fiber(query=query, memory_type=mem_type, tags=tags, max_lift=max_lift)
        return {"schema_version": "4.1.0-memory", "mode": "fiber_lift", **result}

    elif subcommand == "descend":
        memory_id = args[0] if args and not args[0].startswith("--") else None
        descend_all = "--all" in args
        reason = "task_completed"
        for i, arg in enumerate(args):
            if arg == "--reason" and i + 1 < len(args):
                reason = args[i + 1]
        result = descend_from_fiber(memory_id=memory_id, descend_all=descend_all, reason=reason)
        return {"schema_version": "4.1.0-memory", "mode": "fiber_descend", **result}

    elif subcommand == "status":
        return {"schema_version": "4.1.0-memory", "mode": "fiber_status", **fiber_status()}

    elif subcommand == "section_start":
        name = args[0] if len(args) > 0 else "unnamed"
        narrative = args[1] if len(args) > 1 else ""
        result = start_section(name, narrative)
        return {"schema_version": "4.1.0-memory", "mode": "fiber_section_start", **result}

    elif subcommand == "section_add":
        if not args:
            return {"error": "Usage: fiber section_add <memory_id>"}
        result = add_to_section(args[0])
        return {"schema_version": "4.1.0-memory", "mode": "fiber_section_add", **result}

    elif subcommand == "section_status":
        return {"schema_version": "4.1.0-memory", "mode": "fiber_section_status", **get_section_status()}

    elif subcommand == "switch":
        task = args[0] if len(args) > 0 else "new_task"
        focus = args[1] if len(args) > 1 else "new_focus"
        result = switch_base(task, focus)
        return {"schema_version": "4.1.0-memory", "mode": "fiber_switch", **result}

    elif subcommand == "list_archives":
        return kernel_fiber_list_archives()

    elif subcommand == "transport":
        if len(args) < 3:
            return {"error": "Usage: fiber transport <source_fiber_id> <new_task> <new_focus> [--threshold 0.6] [--max 10] [--dry-run]"}
        source_id = args[0]
        new_task = args[1]
        new_focus = args[2]
        threshold = 0.6
        max_transport = 10
        dry_run = False
        i = 3
        while i < len(args):
            if args[i] == "--threshold" and i + 1 < len(args):
                try:
                    threshold = float(args[i + 1])
                except ValueError:
                    pass
                i += 2
            elif args[i] == "--max" and i + 1 < len(args):
                try:
                    max_transport = int(args[i + 1])
                except ValueError:
                    pass
                i += 2
            elif args[i] == "--dry-run":
                dry_run = True
                i += 1
            else:
                i += 1
        return kernel_fiber_transport(source_id, new_task, new_focus, threshold, max_transport, dry_run)

    else:
        return {"error": f"Unknown fiber subcommand: {subcommand}"}


def kernel_fiber_transport(
    source_fiber_id: str,
    new_task: str,
    new_focus: str,
    threshold: float = 0.6,
    max_transport: int = 10,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Parallel transport dari fiber lama ke fiber baru."""
    if not FIBRATION_AVAILABLE:
        return {"error": "memory_fibration not available"}
    
    try:
        result = transport_from_archive(
            source_fiber_id=source_fiber_id,
            new_task=new_task,
            new_focus=new_focus,
            threshold=threshold,
            max_transport=max_transport,
            dry_run=dry_run,
        )
        return {"schema_version": "4.1.0-memory", "mode": "fiber_transport", **result}
    except Exception as exc:
        return _exception_result(exc)


def kernel_fiber_list_archives() -> Dict[str, Any]:
    """List archived fibers."""
    if not FIBRATION_AVAILABLE:
        return {"error": "memory_fibration not available"}
    
    try:
        result = list_archived_fibers()
        return {"schema_version": "4.1.0-memory", "mode": "fiber_list_archives", **result}
    except Exception as exc:
        return _exception_result(exc)
