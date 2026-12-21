"""Observation schema (stage 4: reference machine, not judge).

Legacy analyzer severity is removed from the observation surface:
no item carries a built-in verdict. A verdict exists only where a
project-declared policy rule states one (see ``policy`` below).

- ``observation_class``: ``inventory`` (map facts: entrypoints,
  diamonds, hubs, reach rows, manifold invariants) or ``observation``.
  Inventory items move to ``result["inventory"]`` and are not counted
  as findings.
- ``observation_id``: stable identity without severity
  (analyzer + type + structured subject), for baseline delta.
- ``evidence``: witness keys copied from the item itself.
- ``model``: per-analyzer measurement descriptor, only when absent.
- ``confidence``: measurement basis and its known limit (unresolved
  import count), not confidence in a verdict.
- ``attention``: derived from declared deterministic rules over signal
  combinations (see ``_derive_attention``). Strong is reserved for
  combinations, a violated project policy, or a delta against a
  baseline (``plw check --baseline``); an unclassified observation
  type earns no attention claim at all.
- ``policy``: ``{rule_id, verdict, reason}`` when a project-declared
  policy rule (``.plw/calibration.json`` ``policy_rules``) matches,
  else null. Severity/verdict lives here only.
"""

import hashlib
import json
from typing import Any, Dict, Tuple

_WITNESS_KEYS = (
    "file",
    "files",
    "source_files",
    "cycle",
    "cycle_length",
    "runtime_edge_count",
    "type_only_edge_count",
    "is_type_only",
    "fan_in",
    "fan_out",
    "is_entrypoint",
    "shape_signature",
    "member_count",
    "pair_count",
    "risk_score",
    "reasons",
)

_ANALYZER_MODELS: Dict[str, Dict[str, str]] = {
    "topo.orphan": {
        "name": "static_import_graph_reachability",
        "basis": "resolved import edges; entrypoints and calibrated roots are live",
        "limits": "unresolved or dynamic references can hide real usage",
    },
    "topo.entrypoint": {
        "name": "entrypoint_inventory",
        "basis": "declared and detected entrypoint classification",
        "limits": "inventory of the map, not a defect signal",
    },
    "topo.circular": {
        "name": "directed_import_cycles",
        "basis": "strongly connected components over resolved import edges",
        "limits": "type-only edges are reported separately from runtime edges",
    },
    "topo.reach": {
        "name": "dependency_reach_inventory",
        "basis": "fan_in/fan_out and test-path reachability over resolved import edges, every file",
        "limits": "reach is measured, risk is not; no per-file verdict is stated",
    },
    "topo.test_reachability": {
        "name": "static_test_import_reachability",
        "basis": "forward BFS from test files over resolved import edges",
        "limits": "static import reachability, not runtime coverage",
    },
    "hott.isomorphism": {
        "name": "structural_shape_similarity",
        "basis": "graph shape comparison across modules",
        "limits": "similar shape does not imply duplicated responsibility",
    },
    "hott.sheaf": {
        "name": "boundary_import_structure",
        "basis": "cross-boundary import edges at directory granularity",
        "limits": "no boundary policy is declared unless the project states one",
    },
    "hott.homotopy": {
        "name": "dependency_path_topology",
        "basis": "reconvergent dependency paths (diamonds, hubs) in the import graph",
        "limits": "reconvergent paths are normal modularity, not defects",
    },
    "hott.manifold": {
        "name": "component_topology_invariants",
        "basis": "connected components and cycle-space invariants of the import graph",
        "limits": "invariants describe shape; they do not imply circular imports",
    },
    "perf.async": {
        "name": "async_waterfall_pattern_heuristic",
        "basis": "code-pattern scan for sequential await in loops",
        "limits": "pattern heuristic, not runtime profiling; opt-in analyzer",
        "confidence_basis": "code_pattern_heuristic",
    },
    "perf.deopt": {
        "name": "v8_deopt_trigger_pattern_heuristic",
        "basis": "code-pattern scan for eval/delete/polymorphic shapes",
        "limits": "pattern heuristic, not runtime profiling; opt-in analyzer",
        "confidence_basis": "code_pattern_heuristic",
    },
    "perf.gc": {
        "name": "gc_pressure_pattern_heuristic",
        "basis": "code-pattern scan for large allocations in loops",
        "limits": "pattern heuristic, not runtime profiling; opt-in analyzer",
        "confidence_basis": "code_pattern_heuristic",
    },
    "perf.cache": {
        "name": "in_memory_cache_pattern_heuristic",
        "basis": "code-pattern scan of cache TTL/eviction/collision handling",
        "limits": "pattern heuristic, not runtime profiling; opt-in analyzer",
        "confidence_basis": "code_pattern_heuristic",
    },
    "cross_analyzer": {
        "name": "cross_analyzer_correlation",
        "basis": "co-occurrence of findings from independent analyzers on one file",
        "limits": "correlation of observations, not causal proof",
    },
}

# Map inventory: measured facts about the shape of the codebase, not
# observations that ask for attention. These leave `findings` so
# total_findings stops being dominated by the map itself.
_INVENTORY_TYPES = frozenset({
    "entrypoint",
    "multi_importer_hub",
    "structural_isomorphism",
    "mergeable_import",
    "independent_cycles",
    "disconnected_components",
    "enclosed_voids",
    "boundary_without_public_api",
    "dependency_reach",
    "public_surface",
    "entrypoint_candidate",
    "unreferenced_config",
    "config_referenced",
})


def observation_class(finding: Dict[str, Any]) -> str:
    """Inventory vs observation, from the measured kind alone."""
    ftype = str(finding.get("type", ""))
    if ftype in _INVENTORY_TYPES:
        return "inventory"
    if ftype == "diamond_dependency" and not finding.get("mutable_convergence"):
        # Reconvergent paths on a shared foundation: normal modularity.
        # The mutable-convergence variant stays an observation. The
        # producer states the measured fact; no severity is consulted.
        return "inventory"
    if ftype == "testless_component":
        # Singleton/pair islands are map inventory (both characterization
        # corpora: every testless component has source_count 1, already
        # covered by orphan/no-test-path signals). A testless island of
        # >=3 files is a subsystem without tests: an observation.
        try:
            source_count = int(finding.get("source_count") or 0)
        except (TypeError, ValueError):
            source_count = 0
        return "observation" if source_count >= 3 else "inventory"
    return "observation"


def _derive_attention(
    analyzer_name: str, finding: Dict[str, Any]
) -> Tuple[str, list]:
    """Attention from declared rules over signal combinations.

    No single absolute threshold earns strong. Policy verdicts and
    baseline deltas raise attention in ``enrich_findings`` / the check
    CLI, on top of these combination rules.
    """
    if observation_class(finding) == "inventory":
        return "none", ["inventory"]
    ftype = str(finding.get("type", ""))
    reasons_in = finding.get("reasons") or []
    fan_in = finding.get("fan_in", 0)
    is_entrypoint = bool(finding.get("is_entrypoint")) or (
        "is_entrypoint" in reasons_in
    )
    if ftype == "circular_dependency":
        if finding.get("is_type_only") or finding.get("cycle_nature") == "type_only":
            return "none", ["type_only_cycle"]
        if finding.get("witness_kind") == "component":
            return "notable", ["cyclic_scc_enumeration_truncated"]
        return "notable", ["directed_runtime_cycle_scc"]
    if ftype == "circular_boundary":
        return "notable", ["boundary_cycle_scc"]
    if ftype == "direct_cross_boundary_import":
        return "notable", ["bypasses_declared_barrel"]
    if ftype == "high_influence_without_test_path":
        if is_entrypoint and isinstance(fan_in, int) and fan_in >= 4:
            return "strong", ["entrypoint", "hub_fan_in>=4", "no_test_path"]
        return "notable", ["no_static_test_path"] + [
            r for r in reasons_in if isinstance(r, str)
        ]
    if ftype == "isolated_test":
        return "notable", ["test_without_production_path"]
    if ftype == "no_test_files":
        return "notable", ["no_tests_declared"]
    if ftype == "unreferenced_file":
        return "notable", ["fan_in_zero_not_entrypoint"]
    if ftype == "diamond_dependency":
        return "notable", ["mutable_convergence"]
    if ftype == "entrypoint_hub":
        return "strong", ["entrypoint", "hub_fan_in>=3"]
    if ftype == "reach_without_test_path":
        if is_entrypoint and isinstance(fan_in, int) and fan_in >= 3:
            return "strong", ["entrypoint", "hub_fan_in>=3", "no_test_path"]
        return "notable", ["reach_without_test_path"]
    if ftype == "testless_component":
        return "notable", ["testless_component_island"]
    if ftype == "orphan_with_issues":
        # Combination of two notable signals (orphan file + perf
        # finding already notable/strong); formal check
        # 2026-12-22 found it falling to unclassified none,
        # quieter than either constituent signal.
        return "notable", ["orphan_plus_perf_issue"]
    if ftype == "boundary_isomorphism":
        # Declared rule, not unclassified: the same shape crossing a
        # module boundary is a combination signal (duplicated
        # responsibility candidate across the boundary); the same
        # shape inside one boundary is map inventory, stated as such.
        # A project policy rule can still raise either.
        if finding.get("boundary_a") != finding.get("boundary_b"):
            return "notable", ["isomorphic_shape_across_boundaries"]
        return "none", ["isomorphic_shape_same_boundary_inventory"]
    if analyzer_name.startswith("perf."):
        if finding.get("bounded_retry_guard") or finding.get("execution_context"):
            # Producer measured a guard/context that defuses the
            # pattern (bounded retry, CLI/tooling script): inventory-
            # grade attention, stated from the fact, not a severity.
            return "none", ["code_pattern_heuristic_guarded_context"]
        return "notable", ["code_pattern_heuristic"]
    # No declared rule covers this type: PLW claims no signal rather
    # than defaulting to notable (which would be medium renamed).
    return "none", [f"unclassified_observation:{ftype or 'unknown'}"]


def observation_id(analyzer_name: str, finding: Dict[str, Any]) -> str:
    """Stable identity for baseline delta (no verdict component).

    Subject coordinates only (file/files/cycle/boundary/...), never
    prose, so wording changes revise in place instead of churning.
    """
    subject: Dict[str, Any] = {}
    for key in (
        "file", "files", "source_files", "cycle", "source", "convergence",
        "node", "boundary", "boundaries", "source_boundary",
        "target_boundary", "target_file", "file_b", "component_id",
        # Aggregated isomorphism entries and their correlations are
        # distinguished by shape and boundary pair: without these,
        # two signatures sharing files/boundaries collide on one id.
        # Keys enter the subject only when present, so ids of types
        # without these fields do not move.
        "shape_signature", "boundary_a", "boundary_b",
    ):
        value = finding.get(key)
        if value not in (None, "", []):
            if key == "shape_signature" and isinstance(value, list):
                # Props are a set: order and duplicates carry no
                # meaning, so the subject dedups as well as sorts —
                # a foreign entry with ["id", "id", "name"] is the
                # same shape as ["id", "name"] and must share its id.
                # Only this key: other lists (cycle, files) may carry
                # meaningful order/duplicates. Sorted-unique input
                # (the normal path) hashes identically to before.
                # Coercion policy matches the other two consumer
                # boundaries (isomorphism grouping, correlation
                # bucket): props are property names (strings), and a
                # foreign non-string prop is coerced via str() before
                # dedup/sort, so mixed-type ([1, "id"]) and
                # unhashable ([["id"], ["id"]]) signatures neither
                # crash nor split identity. Contract limit: str() of
                # a dict-valued prop is insertion-order sensitive, so
                # dict props are not a supported identity — only
                # property names are.
                subject[key] = sorted({str(prop) for prop in value})
            else:
                subject[key] = (
                    sorted(value) if isinstance(value, list) else value
                )
    payload = {
        "analyzer": analyzer_name,
        "type": str(finding.get("type", "unknown")),
        "subject": subject,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return "obs:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def attention_level(finding: Dict[str, Any]) -> str:
    """Attention level of a finding, preferring the enriched field."""
    attention = finding.get("attention")
    if isinstance(attention, dict) and attention.get("level") in (
        "strong",
        "notable",
        "none",
    ):
        return str(attention["level"])
    return "none"


def enrich_findings(
    analyzer_name: str,
    result: Dict[str, Any],
    shared_graph: Dict[str, Any],
) -> Dict[str, Any]:
    """Enrich items and split inventory out of findings (stage 3).

    Pre-existing ``result["inventory"]`` rows (e.g. reach rows handed
    over already classified) go through the same enrichment, so every
    inventory row carries observation_id/observation_class/attention
    and consumers can delta on observation_id + reach uniformly.
    """
    if not isinstance(result, dict) or "error" in result:
        return result
    findings = result.get("findings")
    if not isinstance(findings, list):
        findings = []
    pre_inventory = result.get("inventory")
    if not isinstance(pre_inventory, list):
        pre_inventory = []
    if not findings and not pre_inventory:
        return result

    calibration = shared_graph.get("calibration")
    policy_rules = []
    if isinstance(calibration, dict) and calibration.get("valid"):
        policy_rules = [
            rule for rule in (calibration.get("policy_rules") or [])
            if isinstance(rule, dict)
        ]
    scan_root = str(shared_graph.get("scan_root") or ".")

    unresolved = shared_graph.get("unresolved_imports")
    unresolved_count = len(unresolved) if isinstance(unresolved, list) else 0
    model = _ANALYZER_MODELS.get(analyzer_name)

    def _enrich_item(finding: Dict[str, Any]) -> Dict[str, Any]:
        item = dict(finding)
        # Stage 4: no built-in verdict on the surface, even if an old
        # cache or hand-built finding still carries one.
        item.pop("severity", None)
        item["evidence"] = {
            key: finding[key] for key in _WITNESS_KEYS if key in finding
        }
        if "model" not in item and model is not None:
            item["model"] = {
                key: value
                for key, value in model.items()
                if key != "confidence_basis"
            }
        basis = (model or {}).get("confidence_basis", "static_import_graph")
        confidence: Dict[str, Any] = {"basis": basis}
        if basis == "static_import_graph":
            confidence["unresolved_import_count"] = unresolved_count
        item["confidence"] = confidence
        level, reasons = _derive_attention(analyzer_name, finding)
        item["observation_class"] = observation_class(finding)
        item["observation_id"] = observation_id(analyzer_name, finding)
        policy = None
        if policy_rules:
            from core.project_calibration import match_policy_rule

            policy = match_policy_rule(
                analyzer_name, finding, policy_rules, scan_root
            )
        item["policy"] = policy
        if policy is not None:
            reasons = reasons + [f"policy:{policy.get('rule_id')}"]
            if policy.get("verdict") == "fail":
                level = "strong"
            elif level == "none":
                level = "notable"
        item["attention"] = {"level": level, "reasons": reasons}
        return item

    enriched = []
    inventory = [
        _enrich_item(item) if isinstance(item, dict) else item
        for item in pre_inventory
    ]
    for finding in findings:
        if not isinstance(finding, dict):
            enriched.append(finding)
            continue
        item = _enrich_item(finding)
        if item["observation_class"] == "inventory":
            inventory.append(item)
        else:
            enriched.append(item)

    updated = dict(result)
    updated["findings"] = enriched
    if inventory:
        updated["inventory"] = inventory
    summary = dict(result.get("summary") or {})
    if summary:
        summary["inventory_count"] = len(inventory)
        updated["summary"] = summary
    return updated


def enrich_correlations(
    correlations: Any,
    shared_graph: Dict[str, Any],
) -> Any:
    """Add observation-schema fields to cross-analyzer correlations."""
    if not isinstance(correlations, list) or not correlations:
        return correlations
    wrapped = enrich_findings(
        "cross_analyzer", {"findings": correlations}, shared_graph
    )
    return wrapped.get("findings", correlations)
