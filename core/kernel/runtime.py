"""
HoTT Kernel — Unified Entry Point
Schema Version: 3.0.0-kernel

Single entry point untuk seluruh analisis codebase.
Menggantikan 13 tool calls terpisah menjadi 1.

Usage:
    python3 hott_kernel.py analyze src
    python3 hott_kernel.py analyze src --analyzers topo.orphan,topo.entrypoint
    python3 hott_kernel.py analyzers
"""

import os
import sys
import json
import hashlib
import datetime
from typing import Any, Callable, Dict, List, Optional, Sequence

# Import kernel components
_SCRIPT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

try:
    from core.shared_graph import (
        SOURCE_EXTENSIONS,
        build_shared_graph,
        graph_content_signature,
    )
    SHARED_GRAPH_AVAILABLE = True
except ImportError:
    try:
        from shared_graph import (
            SOURCE_EXTENSIONS,
            build_shared_graph,
            graph_content_signature,
        )
        SHARED_GRAPH_AVAILABLE = True
    except ImportError:
        SOURCE_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx")
        graph_content_signature = None
        SHARED_GRAPH_AVAILABLE = False

try:
    from core.graph_cache import (
        CACHE_MODES,
        build_cached_shared_graph,
        clear_graph_cache,
        get_graph_cache_status,
    )
    GRAPH_CACHE_AVAILABLE = True
except ImportError:
    CACHE_MODES = ("auto", "refresh", "off")
    GRAPH_CACHE_AVAILABLE = False

try:
    from core.analyzer_registry import (
        run_analyzers,
        get_available_analyzers,
        get_structural_analyzers,
    )
    REGISTRY_AVAILABLE = True
except ImportError:
    try:
        from analyzer_registry import (
            run_analyzers,
            get_available_analyzers,
            get_structural_analyzers,
        )
        REGISTRY_AVAILABLE = True
    except ImportError:
        REGISTRY_AVAILABLE = False

try:
    from core.analyzer_cache import (
        clear_analyzer_cache,
        get_analyzer_cache_status,
        run_cached_analyzers,
    )
    ANALYZER_CACHE_AVAILABLE = True
except ImportError:
    ANALYZER_CACHE_AVAILABLE = False

try:
    from core.context_optimizer import (
        DEFAULT_BUDGET_TOKENS,
        DEFAULT_MAX_HOPS,
        MAX_BUDGET_TOKENS,
        MAX_HOPS,
        MIN_BUDGET_TOKENS,
        build_context_pack,
    )
    CONTEXT_OPTIMIZER_AVAILABLE = True
except ImportError:
    CONTEXT_OPTIMIZER_AVAILABLE = False

try:
    from core.adaptive_work import (
        WORK_DEPTHS,
        WORK_GOALS,
        build_adaptive_work_plan,
        select_work_findings,
    )
    ADAPTIVE_WORK_AVAILABLE = True
except ImportError:
    WORK_DEPTHS = ("auto", "quick", "standard", "deep")
    WORK_GOALS = (
        "auto", "understand", "change", "architecture", "performance", "runtime", "history",
    )
    ADAPTIVE_WORK_AVAILABLE = False

try:
    from core.semantic_affordance import build_work_semantics
    SEMANTIC_AFFORDANCE_AVAILABLE = True
except ImportError:
    SEMANTIC_AFFORDANCE_AVAILABLE = False

try:
    from core.ui_agent_handoff import build_ui_agent_handoff
except ImportError:
    build_ui_agent_handoff = None

try:
    from core.target_topology import build_target_topology_orientation
    TARGET_TOPOLOGY_AVAILABLE = True
except ImportError:
    TARGET_TOPOLOGY_AVAILABLE = False

try:
    from core.target_resolution import build_target_resolution
    TARGET_RESOLUTION_AVAILABLE = True
except ImportError:
    TARGET_RESOLUTION_AVAILABLE = False

try:
    from core.evidence_needs import build_evidence_need_derivation
    EVIDENCE_NEEDS_AVAILABLE = True
except ImportError:
    EVIDENCE_NEEDS_AVAILABLE = False

try:
    from core.capability_selection import build_capability_selection
    CAPABILITY_SELECTION_AVAILABLE = True
except ImportError:
    CAPABILITY_SELECTION_AVAILABLE = False

try:
    from core.agent_communication import build_agent_decision_frame, normalize_skill_handoff
    AGENT_COMMUNICATION_AVAILABLE = True
except ImportError:
    AGENT_COMMUNICATION_AVAILABLE = False

try:
    from core.truth_delivery import (
        finalize_truth_delivery,
        plan_proactive_truth_delivery,
    )
    TRUTH_DELIVERY_AVAILABLE = True
except ImportError:
    TRUTH_DELIVERY_AVAILABLE = False


try:
    from core.truth_floor import (
        evaluate_truth_floor,
        fail_closed_prompt,
        plan_truth_floor,
    )
    TRUTH_FLOOR_AVAILABLE = True
except ImportError:
    TRUTH_FLOOR_AVAILABLE = False


try:
    from core.claim_obligations import (
        classify_claim_intent,
        claim_guard_prompt,
        evaluate_claim_obligations,
    )
    CLAIM_OBLIGATIONS_AVAILABLE = True
except ImportError:
    CLAIM_OBLIGATIONS_AVAILABLE = False

try:
    from core.proof_transitions import (
        compile_proof_transitions,
        transition_guard_prompt,
    )
    PROOF_TRANSITIONS_AVAILABLE = True
except ImportError:
    PROOF_TRANSITIONS_AVAILABLE = False

try:
    from core.proof_state import abstract_proof_state
    PROOF_STATE_AVAILABLE = True
except ImportError:
    PROOF_STATE_AVAILABLE = False


try:
    from core.runtime_attestation import (
        find_admissible_runtime_attestations,
        find_runtime_attestation_attempts,
    )
    RUNTIME_ATTESTATION_AVAILABLE = True
except ImportError:
    RUNTIME_ATTESTATION_AVAILABLE = False


try:
    from memory.transition_outcomes import (
        annotate_transition_candidates,
        record_settled_runtime_outcomes,
        summarize_transition_outcomes,
    )
    TRANSITION_OUTCOME_MEMORY_AVAILABLE = True
except ImportError:
    TRANSITION_OUTCOME_MEMORY_AVAILABLE = False

try:
    from memory.state_transition_model import (
        annotate_candidates_with_state_model,
        register_transition_intents,
        summarize_state_transition_model,
    )
    STATE_TRANSITION_MODEL_AVAILABLE = True
except ImportError:
    STATE_TRANSITION_MODEL_AVAILABLE = False


try:
    from memory.q_value_model import (
        annotate_candidates_with_q_values,
        summarize_q_value_model,
    )
    Q_VALUE_MODEL_AVAILABLE = True
except ImportError:
    Q_VALUE_MODEL_AVAILABLE = False


try:
    from core.shadow_policy import evaluate_shadow_policy
    SHADOW_POLICY_AVAILABLE = True
except ImportError:
    SHADOW_POLICY_AVAILABLE = False


try:
    from core.outcome_reconciliation import refresh_outcome_reconciliation
    OUTCOME_RECONCILIATION_AVAILABLE = True
except ImportError:
    OUTCOME_RECONCILIATION_AVAILABLE = False


try:
    from codebase.targeted_queries import query_impact, query_importers, query_outline, query_brief
    TOPO_QUERIES_AVAILABLE = True
except ImportError:
    try:
        from topology_analyzers import query_impact, query_importers, query_outline, query_brief
        TOPO_QUERIES_AVAILABLE = True
    except ImportError:
        TOPO_QUERIES_AVAILABLE = False

try:
    from codebase.mermaid_graph import (
        MERMAID_DEPTH_NAMES as _MERMAID_DEPTH_NAMES,
        MERMAID_DIRECTIONS as _MERMAID_DIRECTIONS,
        generate_mermaid_diagram as _generate_mermaid_diagram,
        mermaid_build_path_trie as _mermaid_build_path_trie,
        mermaid_compact_group as _mermaid_compact_group,
        mermaid_escape as _mermaid_escape,
        mermaid_is_passthrough_dir as _mermaid_is_passthrough_dir,
        mermaid_short_module_label as _mermaid_short_module_label,
    )
    MERMAID_GRAPH_AVAILABLE = True
except ImportError:
    _MERMAID_DIRECTIONS = ("LR", "TD", "TB", "RL", "BT")
    _MERMAID_DEPTH_NAMES = {
        1: "subsystem_overview",
        2: "module_dependency_flow",
        3: "file_architecture_graph",
        4: "file_micro_neighborhood",
    }
    _generate_mermaid_diagram = None
    MERMAID_GRAPH_AVAILABLE = False

try:
    from core.synthesizer import encode_topological_invariants
    ENCODER_AVAILABLE = True
except ImportError:
    try:
        from invariant_encoder import encode_topological_invariants
        ENCODER_AVAILABLE = True
    except ImportError:
        ENCODER_AVAILABLE = False

try:
    from core.synthesizer import establish_baseline, steer_decoder
    STEERING_AVAILABLE = True
except ImportError:
    try:
        from decoder_steering import establish_baseline, steer_decoder
        STEERING_AVAILABLE = True
    except ImportError:
        STEERING_AVAILABLE = False

try:
    from memory.store import (
        store_memory, recall_memories, get_memory_stats,
        store_association, consolidate_memories,
    )
    from memory.graph import build_memory_graph
    from memory.analyzers import run_memory_analyzers
    MEMORY_AVAILABLE = True
except ImportError:
    try:
        from memory_store import (
            store_memory, recall_memories, get_memory_stats,
            store_association, consolidate_memories,
        )
        from memory_graph import build_memory_graph
        from memory_analyzers import run_memory_analyzers
        MEMORY_AVAILABLE = True
    except ImportError:
        MEMORY_AVAILABLE = False

try:
    from memory.store import (
        clear_memory_recall_cache,
        get_memory_recall_cache_status,
        refresh_memory_recall_cache,
    )
    MEMORY_RECALL_CACHE_AVAILABLE = True
except ImportError:
    try:
        from memory_store import (
            clear_memory_recall_cache,
            get_memory_recall_cache_status,
            refresh_memory_recall_cache,
        )
        MEMORY_RECALL_CACHE_AVAILABLE = True
    except ImportError:
        MEMORY_RECALL_CACHE_AVAILABLE = False

try:
    from memory.synthesizer import (
        compute_memory_fingerprint,
        establish_memory_baseline,
        load_memory_baseline,
        detect_memory_drift,
        generate_memory_steering_signals,
        assemble_memory_prompt_block,
    )
    MEMORY_SYNTH_AVAILABLE = True
except ImportError:
    try:
        from memory_synthesizer import (
            compute_memory_fingerprint,
            establish_memory_baseline,
            load_memory_baseline,
            detect_memory_drift,
            generate_memory_steering_signals,
            assemble_memory_prompt_block,
        )
        MEMORY_SYNTH_AVAILABLE = True
    except ImportError:
        MEMORY_SYNTH_AVAILABLE = False

try:
    from bridge.xanalyze import (
        filter_findings_for_memory,
        auto_store_findings,
        check_consolidation_trigger,
    )
    from bridge.xsteer import cross_domain_steer
    from bridge.xcontext import get_memory_context_for_file, get_memory_evidence
    CROSS_DOMAIN_AVAILABLE = True
except ImportError:
    try:
        from cross_domain_bridge import (
            filter_findings_for_memory,
            auto_store_findings,
            check_consolidation_trigger,
            cross_domain_steer,
            get_memory_context_for_file,
            get_memory_evidence,
        )
        CROSS_DOMAIN_AVAILABLE = True
    except ImportError:
        CROSS_DOMAIN_AVAILABLE = False

try:
    from memory.runtime import (
        MemoryStateError,
        configure_memory_runtime,
        memory_runtime_provenance,
    )
    MEMORY_RUNTIME_AVAILABLE = True
except ImportError:
    MEMORY_RUNTIME_AVAILABLE = False

    class MemoryStateError(RuntimeError):
        """Fallback exception type when the optional memory runtime is absent."""

        error_code = "memory_state_error"
        details: Dict[str, Any] = {}

try:
    from context.fibration import (
        init_fiber, lift_to_fiber, descend_from_fiber,
        start_section, add_to_section, get_section_status,
        fiber_status, switch_base,
        transport_from_archive, list_archived_fibers,
    )
    FIBRATION_AVAILABLE = True
except ImportError:
    try:
        from memory_fibration import (
            init_fiber, lift_to_fiber, descend_from_fiber,
            start_section, add_to_section, get_section_status,
            fiber_status, switch_base,
            transport_from_archive, list_archived_fibers,
        )
        FIBRATION_AVAILABLE = True
    except ImportError:
        FIBRATION_AVAILABLE = False

try:
    from memory.kan_extension import kan_retrieve
    KAN_EXTENSION_AVAILABLE = True
except ImportError:
    try:
        from memory_kan_extension import kan_retrieve
        KAN_EXTENSION_AVAILABLE = True
    except ImportError:
        KAN_EXTENSION_AVAILABLE = False




def _sync_facade_attr(name: str, value: Any) -> None:
    """Keep the thin hott_kernel facade module synchronized on mutable runtime state."""
    facade = sys.modules.get("hott_kernel")
    if facade is not None:
        setattr(facade, name, value)


def _set_memory_scope_explicit(explicit: bool) -> bool:
    """Record explicit CLI memory scope configuration across runtime and facade."""
    global _MEMORY_SCOPE_EXPLICIT
    _MEMORY_SCOPE_EXPLICIT = bool(explicit)
    _sync_facade_attr("_MEMORY_SCOPE_EXPLICIT", _MEMORY_SCOPE_EXPLICIT)
    return _MEMORY_SCOPE_EXPLICIT


def _resolve_hook(name: str, default: Callable[..., Any]) -> Callable[..., Any]:
    """Honor test/caller monkey-patches applied on the hott_kernel facade without cyclic imports."""
    facade = sys.modules.get("hott_kernel")
    if facade is not None:
        candidate = getattr(facade, name, None)
        if callable(candidate):
            return candidate
    return default


CODEBASE_SCHEMA_VERSION = "3.0.0-kernel"


# Usage lines for modes whose --help must answer instead of being swallowed
# as a positional (work: task, impact/outline/brief: file, memory/fiber:
# subcommand). Strings mirror the usage map in main()'s top-level help
# (work/impact/outline/brief) and the branches' own usage errors
# (memory/fiber). Only modes listed here answer --help; every other mode
# keeps its existing behavior.
_MODE_HELP_USAGE = {
    "work": "python3 hott_kernel.py work <task> [root] [--root DIR] [--target file[,file]] [--goal auto|understand|change|architecture|performance|runtime|history] [--depth auto|quick|standard|deep] [--frame-only] [--full-engine] [--full-engine-edges]",
    "impact": "python3 hott_kernel.py impact <file> [root] [--root DIR] [--output full|summary]",
    "outline": "python3 hott_kernel.py outline <file> [root] [--root DIR]",
    "brief": "python3 hott_kernel.py brief <file> [root] [--root DIR] [--output full|summary]",
    "cycle_break": "python3 hott_kernel.py cycle-break [root] [--root DIR] [--target FILE] [--output full|summary]",
    "memory": "python3 hott_kernel.py memory <status|stats|list|search|recall|store|get|associate|consolidate|compact|drift|establish|analyze|steer|bridge|bridge-candidates|bridge-auto|kan> [args]",
    "fiber": "python3 hott_kernel.py fiber <init|lift|descend|status|section_start|section_add|section_status|switch|transport|list_archives> [args]",
}


PUBLIC_KERNEL_MODES = (
    "work",
    "analyze",
    "analyzers",
    "cache",
    "impact",
    "outline",
    "brief",
    "cycle_break",
    "context",
    "establish",
    "synthesize",
    "steer",
    "memory_store",
    "memory_recall",
    "memory_analyze",
    "memory_stats",
    "memory_associate",
    "memory_consolidate",
    "memory_steer",
    "memory_establish",
    "memory_drift",
    "memory_compact",
    "memory_bridge",
    "memory_bridge_auto",
    "memory_bridge_candidates",
    "memory_kan",
    "memory",
    "fiber",
    "xanalyze",
    "xsteer",
    "xcontext",
)


_ACTIVE_GRAPH_CACHE_MODE = os.environ.get(
    "AI_STUDIO_GRAPH_CACHE",
    "auto",
).strip().lower()


_MEMORY_SCOPE_EXPLICIT = any(
    os.environ.get(name)
    for name in (
        "AI_STUDIO_PROJECT_ROOT",
        "AI_STUDIO_MEMORY_SCOPE",
    )
)


def _utc_timestamp() -> str:
    """Return an explicit UTC timestamp without deprecated naive datetime APIs."""
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def _kernel_error(error_code: str, message: str, **details: Any) -> Dict[str, Any]:
    """Build a stable machine-readable error payload for CLI and API callers."""
    return {
        "schema_version": CODEBASE_SCHEMA_VERSION,
        "error": message,
        "error_code": error_code,
        **details,
    }


def _infer_project_root(scan_root: str) -> str:
    """Infer the nearest project boundary without coupling to Angular names."""
    scan_path = os.path.abspath(scan_root)
    candidate = scan_path if os.path.isdir(scan_path) else os.path.dirname(scan_path)
    markers = ("package.json", "tsconfig.json", "pyproject.toml", ".git")
    current = candidate
    for _ in range(6):
        if any(os.path.exists(os.path.join(current, marker)) for marker in markers):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    if os.path.basename(candidate).lower() in ("src", "source"):
        return os.path.dirname(candidate)
    return candidate


def _bind_memory_scope_to_scan(scan_root: str) -> None:
    """Keep scan-backed memory isolated even when the CLI runs outside a project."""
    if not MEMORY_RUNTIME_AVAILABLE or _MEMORY_SCOPE_EXPLICIT:
        return
    configure_memory_runtime(project_root=_infer_project_root(scan_root))


def _validate_scan_root(scan_root: str) -> Optional[Dict[str, Any]]:
    if not os.path.exists(scan_root):
        return _kernel_error(
            "scan_root_not_found",
            f"Scan root does not exist: {scan_root}",
            scan_root=scan_root,
        )
    if not os.path.isdir(scan_root):
        return _kernel_error(
            "scan_root_not_directory",
            f"Scan root is not a directory: {scan_root}",
            scan_root=scan_root,
        )
    return None


def _validate_output_mode(
    output_mode: str,
    allowed: tuple[str, ...],
) -> Optional[Dict[str, Any]]:
    if output_mode in allowed:
        return None
    return _kernel_error(
        "invalid_output_mode",
        f"Invalid output mode: {output_mode}",
        output_mode=output_mode,
        supported_output_modes=list(allowed),
    )


def _set_graph_cache_mode(mode: str) -> Optional[Dict[str, Any]]:
    """Validate and activate one cache policy for this kernel process."""
    global _ACTIVE_GRAPH_CACHE_MODE
    normalized = str(mode).strip().lower()
    if normalized not in CACHE_MODES:
        return _kernel_error(
            "invalid_graph_cache_mode",
            f"Invalid graph cache mode: {mode}",
            cache_mode=mode,
            supported_cache_modes=list(CACHE_MODES),
        )
    _ACTIVE_GRAPH_CACHE_MODE = normalized
    _sync_facade_attr("_ACTIVE_GRAPH_CACHE_MODE", normalized)
    return None


def _build_kernel_graph(scan_root: str) -> Dict[str, Any]:
    """Build the canonical graph using the active cross-invocation cache policy."""
    if GRAPH_CACHE_AVAILABLE:
        return build_cached_shared_graph(
            scan_root,
            mode=_ACTIVE_GRAPH_CACHE_MODE,
        )
    graph = build_shared_graph(scan_root)
    graph["cache"] = {
        "mode": "off",
        "status": "unavailable",
        "files_discovered": graph.get("summary", {}).get("total_files", 0),
        "files_reused": 0,
        "files_read": graph.get("summary", {}).get("total_files", 0),
        "hit_ratio": 0.0,
    }
    return graph


def _topology_engine_unavailable(
    reason: str,
    *,
    full_engine_edges: bool = False,
) -> Dict[str, Any]:
    """Explicit no-engine layer for the topology path. Never raises."""
    schema_version = (
        "plw-topology-engine-v1"
        if full_engine_edges
        else "plw-topology-engine-v2"
    )
    return {
        "schema_version": schema_version,
        "available": False,
        "engine": None,
        "reason": str(reason),
        "error": None,
        "symbol_nodes": [],
        "symbol_edges": [],
        "engine_file_edges": [],
        "coverage": {
            "languages": [],
            "engine_language_files": 0,
            "target_files": 0,
            "symbol_nodes": 0,
            "symbol_edges": 0,
            "scope": "target-grounded",
            "symbols_total": 0,
            "symbols_filtered_common": 0,
            "budget": None,
            "truncated": False,
            "window_hits_dropped": 0,
            "generated_files_excluded": 0,
            "self_edges_excluded": 0,
            "high_caller_suppressed": [],
            "batch_mode": None,
            "cache_status": "miss",
            "symbols_queried": [],
            "symbols_without_definition": [],
            "symbols_failed": [],
        },
        "authority_note": (
            "codesearch --callers/--related is name-based (trailing identifier), "
            "not type-resolved. Rows are leads: read the cited file before treating "
            "a call or relation as proven. Topology is not causality; candidate is not patch."
        ),
    }


def _build_topology_engine_layer(
    scan_root: str,
    graph: Dict[str, Any],
    target_files: Optional[List[str]] = None,
    *,
    max_symbols: Optional[int] = None,
    full_engine: bool = False,
    full_engine_edges: bool = False,
    seed_terms: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Best-effort engine symbol layer for topology/impact. Never raises.

    The layer is built outside the cached SharedGraph and merged at
    projection time, so a missing or failing engine can never break
    topology, orient, or impact.
    """
    try:
        from core.topology_engine import build_engine_layer
    except ImportError as exc:
        return _topology_engine_unavailable(
            f"topology engine module unavailable: {exc}",
            full_engine_edges=full_engine_edges,
        )
    try:
        return build_engine_layer(
            scan_root,
            graph,
            target_files=target_files,
            max_symbols=max_symbols,
            full_engine=full_engine,
            full_engine_edges=full_engine_edges,
            cache_mode=_ACTIVE_GRAPH_CACHE_MODE,
            seed_terms=seed_terms,
        )
    except Exception as exc:
        return _topology_engine_unavailable(
            f"topology engine layer failed: {exc}",
            full_engine_edges=full_engine_edges,
        )


def _resolve_engine_target_files(
    scan_root: str,
    graph: Dict[str, Any],
    *,
    explicit_targets: List[str],
    target_resolution: Dict[str, Any],
    full_engine: bool,
) -> Optional[List[str]]:
    """Derive target-grounded engine scope (1-hop neighborhood) for kernel_work.

    Guardrail #2: when target_resolution resolves one or more graph targets
    without full_engine, scope the engine to resolved_targets union
    direct_imports union direct_importers so blast-radius leads remain intact
    while keeping large repositories fast.
    """
    if full_engine:
        return None
    resolution = (target_resolution or {}).get("resolution") or {}
    state = str(resolution.get("state") or "")
    selected = [str(item) for item in (resolution.get("selected_targets") or []) if item]
    if state in ("RESOLVED", "MULTI_TARGET_RESOLVED") and selected:
        try:
            from core.topology_engine import _canon_rel
        except ImportError:
            _canon_rel = lambda p, _r: str(p).replace("\\", "/")
        root_abs = os.path.abspath(scan_root or ".").replace("\\", "/")
        seed_scope = {_canon_rel(item, root_abs) for item in selected}
        for item in explicit_targets:
            if str(item).strip():
                seed_scope.add(_canon_rel(str(item), root_abs))
        one_hop = set(seed_scope)
        for edge in (graph.get("edges") or []):
            if not isinstance(edge, (list, tuple)) or len(edge) != 2:
                continue
            src = _canon_rel(str(edge[0]), root_abs)
            dst = _canon_rel(str(edge[1]), root_abs)
            if src in seed_scope:
                one_hop.add(dst)
            if dst in seed_scope:
                one_hop.add(src)
        return sorted(one_hop)
    if explicit_targets:
        return sorted({str(item) for item in explicit_targets if str(item).strip()}) or None
    return None


def _engine_lead_impact_for(
    scan_root: str,
    graph: Dict[str, Any],
    target_file: str,
) -> Dict[str, Any]:
    """Impact via engine file edges only, separate from import impact."""
    layer = _build_topology_engine_layer(scan_root, graph, target_files=[target_file])
    try:
        from core.topology_engine import engine_lead_impact
    except ImportError as exc:
        return {
            "target": str(target_file),
            "exists_in_engine_layer": False,
            "upstream": [],
            "downstream": [],
            "upstream_count": 0,
            "downstream_count": 0,
            "authority": "lead-name-based",
            "note": f"engine lead impact unavailable: {exc}",
        }
    try:
        return engine_lead_impact(layer, target_file, scan_root=scan_root)
    except Exception as exc:
        return {
            "target": str(target_file),
            "exists_in_engine_layer": False,
            "upstream": [],
            "downstream": [],
            "upstream_count": 0,
            "downstream_count": 0,
            "authority": "lead-name-based",
            "note": f"engine lead impact failed: {exc}",
        }


def _run_kernel_analyzers(
    graph: Dict[str, Any],
    analyzer_names: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Run analyzers under the same cache policy as the canonical graph."""
    if not REGISTRY_AVAILABLE:
        return {
            "analyzers_run": [],
            "analyzers_succeeded": [],
            "analyzers_failed": 0,
            "errors": {},
            "results": {},
            "cache": {
                "mode": "off",
                "status": "unavailable",
                "analyzers_requested": analyzer_names or [],
                "analyzers_reused": [],
                "analyzers_executed": [],
                "reused_count": 0,
                "executed_count": 0,
                "hit_ratio": 0.0,
            },
        }
    if ANALYZER_CACHE_AVAILABLE:
        return run_cached_analyzers(
            graph,
            analyzer_names,
            mode=_ACTIVE_GRAPH_CACHE_MODE,
        )

    output = run_analyzers(graph, analyzer_names)
    executed = list(output.get("analyzers_run", []))
    output["cache"] = {
        "mode": "off",
        "status": "unavailable",
        "analyzers_requested": executed,
        "analyzers_reused": [],
        "analyzers_executed": executed,
        "reused_count": 0,
        "executed_count": len(executed),
        "hit_ratio": 0.0,
    }
    return output


def kernel_cache(action: str, scan_root: str = ".") -> Dict[str, Any]:
    """Manage source, analyzer, and scoped memory-recall derived caches."""
    if not GRAPH_CACHE_AVAILABLE:
        return _kernel_error(
            "graph_cache_unavailable",
            "persistent graph cache module is not available",
        )
    if action not in ("status", "refresh", "clear"):
        return _kernel_error(
            "invalid_cache_action",
            f"Invalid cache action: {action}",
            action=action,
            supported_actions=["status", "refresh", "clear"],
        )
    if action != "clear":
        root_error = _validate_scan_root(scan_root)
        if root_error:
            return root_error
    _bind_memory_scope_to_scan(scan_root)
    if action == "status":
        cache_result = get_graph_cache_status(scan_root)
        if ANALYZER_CACHE_AVAILABLE:
            analyzer_cache_result = get_analyzer_cache_status(
                cache_result.get("cache_key", ""),
                cache_result.get("graph_content_signature"),
            )
            source_status = cache_result.get("status")
            if (
                source_status != "valid"
                and analyzer_cache_result.get("status") not in ("missing", "corrupt")
            ):
                stale_reasons = list(analyzer_cache_result.get("stale_reasons", []))
                reason = f"source_snapshot_{source_status}"
                if reason not in stale_reasons:
                    stale_reasons.append(reason)
                analyzer_cache_result.update({
                    "status": "stale",
                    "stale_reasons": stale_reasons,
                })
            cache_result["analyzer_cache"] = analyzer_cache_result
        else:
            cache_result["analyzer_cache"] = {"status": "unavailable"}
        cache_result["memory_recall_cache"] = (
            get_memory_recall_cache_status()
            if MEMORY_RECALL_CACHE_AVAILABLE
            else {"status": "unavailable"}
        )
    elif action == "clear":
        cache_result = clear_graph_cache(scan_root)
        if cache_result.get("status") == "clear_failed":
            return _kernel_error(
                "graph_cache_clear_failed",
                "persistent graph cache entry could not be removed",
                scan_root=scan_root,
                cache=cache_result,
            )
        if ANALYZER_CACHE_AVAILABLE:
            analyzer_cache_result = clear_analyzer_cache(
                cache_result.get("cache_key", ""),
            )
            cache_result["analyzer_cache"] = analyzer_cache_result
            if analyzer_cache_result.get("status") == "clear_failed":
                return _kernel_error(
                    "analyzer_cache_clear_failed",
                    "persistent analyzer cache entry could not be removed",
                    scan_root=scan_root,
                    cache=cache_result,
                )
        else:
            cache_result["analyzer_cache"] = {"status": "unavailable"}
        memory_cache_result = (
            clear_memory_recall_cache()
            if MEMORY_RECALL_CACHE_AVAILABLE
            else {"status": "unavailable"}
        )
        cache_result["memory_recall_cache"] = memory_cache_result
        if memory_cache_result.get("status") == "clear_failed":
            return _kernel_error(
                "memory_recall_cache_clear_failed",
                "derived memory recall cache could not be removed",
                scan_root=scan_root,
                cache=cache_result,
            )
    else:
        graph = build_cached_shared_graph(scan_root, mode="refresh")
        analyzer_output = (
            run_cached_analyzers(graph, mode="refresh")
            if ANALYZER_CACHE_AVAILABLE and REGISTRY_AVAILABLE
            else _run_kernel_analyzers(graph)
        )
        cache_result = graph.get("cache", {})
        cache_result = {
            **cache_result,
            "analyzer_cache": analyzer_output.get("cache", {}),
            "memory_recall_cache": (
                refresh_memory_recall_cache()
                if MEMORY_RECALL_CACHE_AVAILABLE
                else {"status": "unavailable"}
            ),
            "graph_summary": graph.get("summary", {}),
        }
        if cache_result["memory_recall_cache"].get("status") == "write_failed":
            return _kernel_error(
                "memory_recall_cache_refresh_failed",
                "derived memory recall cache could not be refreshed",
                scan_root=scan_root,
                cache=cache_result,
            )
    return {
        "schema_version": CODEBASE_SCHEMA_VERSION,
        "mode": "cache",
        "action": action,
        "scan_root": scan_root,
        "cache": cache_result,
    }


def _analysis_status(
    total_files: int,
    analyzers_failed: int = 0,
    files_failed: int = 0,
) -> Dict[str, Any]:
    """Describe whether a supported TS/JS analysis domain was discovered.

    Behavior change (coverage manifest): files that were discovered
    but failed to read/parse make the status ``partial`` even when
    every analyzer succeeded — ``complete`` must not cover files the
    analysis never actually saw.
    """
    if total_files <= 0 and files_failed <= 0:
        state = "empty"
    elif analyzers_failed > 0 or files_failed > 0:
        state = "partial"
    else:
        state = "complete"
    status = {
        "analysis_status": state,
        "supported_source_extensions": list(SOURCE_EXTENSIONS),
    }
    if total_files == 0:
        status["analysis_warning"] = (
            "No supported TypeScript/JavaScript source files were found in scan_root."
        )
    return status


def _emit_cli_result(result: Dict[str, Any]) -> None:
    """Print one JSON result and expose a reliable status to Bash callers."""
    print(json.dumps(result, indent=2))
    if result.get("error"):
        raise SystemExit(2)
    if result.get("unified_summary", {}).get("analyzers_failed", 0) > 0:
        raise SystemExit(3)


def _exception_result(exc: Exception) -> Dict[str, Any]:
    """Preserve typed durable-state failures for the top-level CLI boundary."""
    if isinstance(exc, MemoryStateError):
        raise exc
    error_code = getattr(exc, "error_code", None)
    if error_code:
        return _kernel_error(
            str(error_code),
            str(exc),
            **getattr(exc, "details", {}),
        )
    return {"error": str(exc)}
