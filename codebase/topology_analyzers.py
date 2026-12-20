"""
Topology Analyzers — HoTT Kernel
Schema Version: 3.0.0-kernel

Migrated dari file_scanner.py:
- Circular dependency detection  → topo.circular  (global, registry)
- Dependency reach inventory     → topo.reach     (global, registry)
- Impact analysis                → query_impact   (targeted, kernel)
- File outline extraction        → query_outline  (targeted, kernel)
- Brief (outline + impact)       → query_brief    (targeted, kernel)

Semua fungsi mengonsumsi SharedGraph. Tidak ada os.walk() di sini.
"""

import os
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from language_semantics import (
    is_tool_config_file as _is_tool_config_file,
    normalize_path as _normalize_path,
    rust_has_inline_tests as _rust_has_inline_tests,
    strip_js_comments as _strip_comments,
)

_TEST_CASE_MARKER_RE = re.compile(
    r"@\s*(?:org\.junit\.(?:jupiter\.api\.)?|kotlin\.test\.)?Test\b"
    r"|#\[\s*(?:[A-Za-z_][\w]*::)*test\b"
    r"|^\s*(?:async\s+)?def\s+test_"
    r"|\b(?:test|it|describe)\s*\(",
    re.MULTILINE,
)


# ============================================================
# Regex patterns untuk outline extraction
# ============================================================

_IMPORT_RE = re.compile(
    r"import\s+(?:\{([^}]*)\}\s+from\s+)?"
    r"(?:\*\s+as\s+\w+\s+from\s+)?"
    r"(?:\w+\s*,\s*)?"
    r"['\"]([^'\"]+)['\"]"
)
_EXPORT_INTERFACE_RE = re.compile(r"(?:export\s+)?interface\s+(\w+)")
_EXPORT_TYPE_RE = re.compile(r"(?:export\s+)?type\s+(\w+)\s*=")
_EXPORT_CLASS_RE = re.compile(r"(?:export\s+)?(?:abstract\s+)?class\s+(\w+)")
_EXPORT_FUNCTION_RE = re.compile(r"(?:export\s+)?(?:async\s+)?function\s+(\w+)")
_EXPORT_CONST_RE = re.compile(r"(?:export\s+)?const\s+(\w+)\s*[=:]")
_EXPORT_ENUM_RE = re.compile(r"(?:export\s+)?enum\s+(\w+)")
_DECORATOR_RE = re.compile(r"^\s*@(\w+)", re.MULTILINE)
_EXPORT_DEFAULT_RE = re.compile(r"export\s+default")
_EXPORT_NAMED_RE = re.compile(r"export\s+\{([^}]*)\}")



# ============================================================
# topo.circular — Circular Dependency Detection (GLOBAL)
# ============================================================

def analyze_circular(shared_graph: Dict[str, Any]) -> Dict[str, Any]:
    """
    Deteksi circular dependency dalam graph menggunakan Iterative Tarjan SCC +
    Bounded Iterative Johnson elementary cycle enumeration.
    """
    from codebase.cycle_break import (
        _build_directed_adjacency,
        compute_cycle_break_advisory,
        find_cyclic_sccs,
        find_directed_cycles_with_metadata,
    )

    edge_natures = shared_graph.get("edge_natures", {})
    cycle_meta = find_directed_cycles_with_metadata(shared_graph)
    detected_cycles: List[List[str]] = cycle_meta["cycles"]
    cyclic_sccs: List[Dict[str, Any]] = cycle_meta["cyclic_sccs"]
    files_in_cycles: List[str] = cycle_meta["files_in_cycles"]
    truncated: bool = bool(cycle_meta["truncated"])

    # One observation per cyclic SCC (stage 3): elementary-cycle
    # permutations of one component are one measured fact, with the
    # shortest runtime cycle as witness. Enumerated cycle counts stay
    # in the summary and on the finding.
    _adj_v, _adj, _loops = _build_directed_adjacency(shared_graph)
    scc_components = find_cyclic_sccs(_adj_v, _adj, _loops)
    scc_of: Dict[str, int] = {}
    for idx, component in enumerate(scc_components):
        for member in component:
            scc_of[member] = idx

    def _cycle_nature(cycle_nodes: List[str]) -> Tuple[bool, int, int]:
        natures = [
            edge_natures.get(f"{cycle_nodes[i]} -> {cycle_nodes[i + 1]}", "runtime")
            for i in range(len(cycle_nodes) - 1)
        ]
        type_only = sum(1 for n in natures if n == "type_only")
        # Any type-only edge breaks runtime circularity along the cycle
        # (compiler-elided import), as before.
        return bool(natures) and type_only > 0, type_only, len(natures) - type_only

    cycles_by_scc: Dict[int, List[List[str]]] = {}
    for cycle_nodes in detected_cycles:
        if len(cycle_nodes) < 2:
            continue
        idx = scc_of.get(cycle_nodes[0])
        if idx is not None:
            cycles_by_scc.setdefault(idx, []).append(cycle_nodes)

    findings: List[Dict[str, Any]] = []
    for idx, component in enumerate(scc_components):
        member_cycles = cycles_by_scc.get(idx, [])
        runtime_cycles = [
            c for c in member_cycles if not _cycle_nature(c)[0]
        ]
        witness_pool = runtime_cycles or member_cycles
        if witness_pool:
            witness = min(
                witness_pool, key=lambda c: (len(c) - 1, tuple(c[:-1]))
            )
            witness_kind = "cycle"
            is_type_only, type_only_count, runtime_count = _cycle_nature(
                witness
            )
            if not runtime_cycles and member_cycles:
                is_type_only = True
            cycle_nature = "type_only" if is_type_only else "runtime"
        else:
            # SCC known cyclic but enumeration truncated before any
            # cycle of this component was listed. The component is
            # NOT a witness path: consecutive members may have no
            # edge between them. Label it component, claim no cycle
            # path and no runtime/type-only nature.
            witness = []
            witness_kind = "component"
            is_type_only = False
            type_only_count = 0
            runtime_count = 0
            cycle_nature = "unknown_enumeration_truncated"
        if witness_kind == "component":
            observation = (
                f"Circular dependency in one SCC ({len(component)} "
                f"files, cycle enumeration truncated before any cycle "
                f"of this component was listed); component: "
                f"{', '.join(sorted(component))}"
            )
        elif is_type_only:
            observation = (
                f"Type-only circular dependency in one SCC "
                f"({len(component)} files, {len(member_cycles)} elementary "
                f"cycle(s)); witness: {' -> '.join(witness)} "
                f"[compiler-elided, no runtime crash risk]"
            )
        else:
            observation = (
                f"Circular dependency in one SCC ({len(component)} "
                f"files, {len(member_cycles)} elementary cycle(s)); "
                f"witness: {' -> '.join(witness)}"
            )
        findings.append({
            "type": "circular_dependency",
            "cycle_nature": cycle_nature,
            "is_type_only": is_type_only,
            "type_only_edge_count": type_only_count,
            "runtime_edge_count": runtime_count,
            "cycle": witness,
            "cycle_length": len(witness) - 1 if witness else 0,
            "witness_kind": witness_kind,
            "component": sorted(component),
            "files": sorted(component),
            "scc_size": len(component),
            "elementary_cycle_count": len(member_cycles),
            "runtime_cycle_count": len(runtime_cycles),
            "observation": observation,
        })

    findings.sort(key=lambda f: (f["cycle_length"], tuple(f["files"])))

    # Cycle-Break Advisory over ALL elementary cycles (a cut must
    # cover every permutation, not only SCC witnesses); each SCC
    # finding carries the advisory of its witness cycle.
    break_advisory_data = compute_cycle_break_advisory(
        shared_graph, detected_cycles
    )
    cycle_advisories = break_advisory_data.get("advisories_by_cycle", [])
    advisory_by_cycle = {
        tuple(cycle): adv
        for cycle, adv in zip(detected_cycles, cycle_advisories)
    }
    for f in findings:
        adv = advisory_by_cycle.get(tuple(f["cycle"]))
        if adv:
            f["break_advisory"] = adv.get("recommended_cut")
            f["candidate_edges"] = adv.get("candidate_edges", [])

    summary: Dict[str, Any] = {
        "total_cycles": len(detected_cycles),
        "runtime_cycles": sum(
            f.get("runtime_cycle_count", 0) for f in findings
        ),
        "type_only_cycles": sum(
            f.get("elementary_cycle_count", 0)
            - f.get("runtime_cycle_count", 0)
            for f in findings
        ),
        "scc_observation_count": len(findings),
        "files_in_cycles": len(files_in_cycles),
        "cyclic_scc_count": len(cyclic_sccs),
        "truncated": truncated,
        "cyclic_sccs": cyclic_sccs,
        "cycle_break_plan": break_advisory_data.get("cycle_break_plan", {}),
    }
    if truncated:
        rec_cuts = {
            (c["source"], c["target"])
            for c in summary["cycle_break_plan"].get("recommended_cuts", [])
            if c.get("source") and c.get("target")
        }
        res_v, res_adj, res_loops = _build_directed_adjacency(
            shared_graph,
            excluded_edges=rec_cuts,
            excluded_edge_natures={"same_package", "type_only"},
        )
        residual_sccs = find_cyclic_sccs(res_v, res_adj, res_loops)
        summary["covers_all_graph_cycles"] = len(residual_sccs) == 0
        summary["residual_cyclic_scc_count"] = len(residual_sccs)

    # Potential cycles through ambiguous variant-twin edges: a union
    # SCC that only closes via group-level edges is not a runtime
    # cycle of any single build, so it is reported labeled in the
    # summary, never as a circular_dependency finding. A union SCC
    # containing a certain cyclic SCC is labeled
    # potential_extension_of_certain_cycle: the certain cycle stays a
    # finding, only its ambiguous extension is potential.
    ambiguous_edges = shared_graph.get("ambiguous_edges") or []
    potential_cycles: List[Dict[str, Any]] = []
    if ambiguous_edges:
        ambiguous_pairs = {
            (str(e["source"]), str(e["target"])) for e in ambiguous_edges
        }
        union_graph = dict(shared_graph)
        union_graph["edges"] = list(shared_graph.get("edges", [])) + [
            [src, tgt] for src, tgt in sorted(ambiguous_pairs)
        ]
        union_v, union_adj, union_loops = _build_directed_adjacency(union_graph)
        certain_v, certain_adj, certain_loops = _build_directed_adjacency(
            shared_graph
        )
        certain_scc_sets = [
            frozenset(component)
            for component in find_cyclic_sccs(
                certain_v, certain_adj, certain_loops
            )
        ]
        for component in find_cyclic_sccs(union_v, union_adj, union_loops):
            members = set(component)
            internal_ambiguous = sorted(
                [src, tgt]
                for src, tgt in ambiguous_pairs
                if src in members and tgt in members
            )
            if not internal_ambiguous:
                continue
            if frozenset(component) in certain_scc_sets:
                continue
            # A union SCC grown from a certain cyclic SCC contains a
            # cycle that is real in every build; only the ambiguous
            # extension is potential. Label it as such instead of
            # claiming the whole component is not single-build.
            certain_subsets = sorted(
                sorted(subset)
                for subset in certain_scc_sets
                if subset < members
            )
            entry: Dict[str, Any] = {
                "files": component,
                "resolution": "ambiguous_variant_twin",
                "ambiguous_edges": internal_ambiguous,
                "status": (
                    "potential_extension_of_certain_cycle"
                    if certain_subsets
                    else "potential_not_single_build"
                ),
            }
            if certain_subsets:
                entry["certain_cycle_files"] = certain_subsets
            potential_cycles.append(entry)
    summary["potential_cycles"] = potential_cycles
    summary["potential_cycle_count"] = len(potential_cycles)

    return {
        "analyzer": "topo.circular",
        "findings": findings,
        "summary": summary,
    }


# ============================================================
# topo.reach — Dependency Reach Inventory (GLOBAL)
# ============================================================

# Declared hub threshold for the inventory hub list. A measurement
# label, not a verdict: every file's reach row is published below it.
REACH_HUB_FAN_IN = 4


def reach_rows(shared_graph: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Reach row for every file: the map facts topo.risk used to judge.

    fan_in splits by importer kind (production vs test) so a hub held
    up only by tests reads differently from a production hub.
    has_test_path is static import reachability from any test file
    (or the file being a test / carrying inline tests), not coverage.
    """
    metadata = shared_graph.get("node_metadata", {})
    edges = [tuple(e) for e in shared_graph.get("edges", [])]
    forward: Dict[str, Set[str]] = {}
    fan_in_production: Dict[str, int] = {}
    fan_in_test: Dict[str, int] = {}
    for src, tgt in edges:
        forward.setdefault(src, set()).add(tgt)
        if metadata.get(src, {}).get("is_test"):
            fan_in_test[tgt] = fan_in_test.get(tgt, 0) + 1
        else:
            fan_in_production[tgt] = fan_in_production.get(tgt, 0) + 1

    reachable_from_tests: Set[str] = set()
    queue = [
        fp for fp, meta in metadata.items()
        if meta.get("is_test") or meta.get("has_inline_tests")
    ]
    reachable_from_tests.update(queue)
    cursor = 0
    while cursor < len(queue):
        node = queue[cursor]
        cursor += 1
        for neighbor in sorted(forward.get(node, set())):
            if neighbor not in reachable_from_tests:
                reachable_from_tests.add(neighbor)
                queue.append(neighbor)

    rows: List[Dict[str, Any]] = []
    for fp in sorted(metadata.keys()):
        meta = metadata[fp]
        rows.append({
            "type": "dependency_reach",
            "file": fp,
            "fan_in": meta.get("fan_in", 0),
            "fan_out": meta.get("fan_out", 0),
            "fan_in_production": fan_in_production.get(fp, 0),
            "fan_in_test": fan_in_test.get(fp, 0),
            "fan_in_ambiguous": meta.get("fan_in_ambiguous", 0),
            "is_entrypoint": bool(meta.get("is_entrypoint")),
            "is_test": bool(meta.get("is_test")),
            "has_test_path": fp in reachable_from_tests,
        })
    return rows


def analyze_reach(shared_graph: Dict[str, Any]) -> Dict[str, Any]:
    """Dependency reach inventory for every file (stage 3).

    Replaces topo.risk: no per-file finding, no score, no verdict.
    Rows travel through `findings` so enrichment classifies them as
    inventory; consumers read them from `inventory` / check `reach`.
    """
    rows = reach_rows(shared_graph)

    def _distribution(key: str) -> Dict[str, int]:
        buckets = {"0": 0, "1": 0, "2": 0, "3": 0, "4-7": 0, "8+": 0}
        for row in rows:
            value = row[key]
            if value >= 8:
                buckets["8+"] += 1
            elif value >= 4:
                buckets["4-7"] += 1
            else:
                buckets[str(value)] += 1
        return buckets

    hubs = [
        {"file": row["file"], "fan_in": row["fan_in"], "fan_out": row["fan_out"]}
        for row in sorted(rows, key=lambda r: (-r["fan_in"], r["file"]))
        if row["fan_in"] >= REACH_HUB_FAN_IN
    ]
    return {
        "analyzer": "topo.reach",
        "findings": rows,
        "summary": {
            "total_files": len(rows),
            "hub_fan_in_threshold": REACH_HUB_FAN_IN,
            "hubs": hubs,
            "fan_in_distribution": _distribution("fan_in"),
            "fan_out_distribution": _distribution("fan_out"),
            "entrypoint_count": sum(1 for r in rows if r["is_entrypoint"]),
            "isolated_entrypoints": sorted(
                r["file"] for r in rows
                if r["is_entrypoint"] and r["fan_in"] == 0 and r["fan_out"] == 0
            ),
            "without_test_path_count": sum(
                1 for r in rows if not r["is_test"] and not r["has_test_path"]
            ),
        },
    }


def reach_delta(
    before_rows: List[Dict[str, Any]],
    after_rows: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Delta between two reach inventories (base -> head).

    This is where the old topo.risk tripwires now live: a new isolated
    entrypoint, a fan_in jump, a test path appearing or vanishing —
    read as measured change, not as a per-file verdict.
    """
    before = {row["file"]: row for row in before_rows}
    after = {row["file"]: row for row in after_rows}
    changed = []
    for fp in sorted(set(before) & set(after)):
        old, new = before[fp], after[fp]
        delta = {
            "file": fp,
            "fan_in_before": old["fan_in"],
            "fan_in_after": new["fan_in"],
            "fan_out_before": old["fan_out"],
            "fan_out_after": new["fan_out"],
            "entrypoint_before": old["is_entrypoint"],
            "entrypoint_after": new["is_entrypoint"],
            "has_test_path_before": old["has_test_path"],
            "has_test_path_after": new["has_test_path"],
        }
        if (
            delta["fan_in_before"] != delta["fan_in_after"]
            or delta["fan_out_before"] != delta["fan_out_after"]
            or delta["entrypoint_before"] != delta["entrypoint_after"]
            or delta["has_test_path_before"] != delta["has_test_path_after"]
        ):
            changed.append(delta)
    new_files = sorted(set(after) - set(before))
    return {
        "new_files": new_files,
        "removed_files": sorted(set(before) - set(after)),
        "changed": changed,
        "new_isolated_entrypoints": sorted(
            fp for fp in new_files
            if after[fp]["is_entrypoint"]
            and after[fp]["fan_in"] == 0
            and after[fp]["fan_out"] == 0
        ),
        "test_path_lost": sorted(
            d["file"] for d in changed
            if d["has_test_path_before"] and not d["has_test_path_after"]
        ),
        "test_path_gained": sorted(
            d["file"] for d in changed
            if not d["has_test_path_before"] and d["has_test_path_after"]
        ),
    }


# ============================================================
# topo.test_reachability — Static Test Import Topology
# ============================================================

def _reconstruct_path(parents: Dict[str, Optional[str]], target: str) -> List[str]:
    path: List[str] = []
    current: Optional[str] = target
    while current is not None:
        path.append(current)
        current = parents.get(current)
    path.reverse()
    return path


def analyze_test_reachability(shared_graph: Dict[str, Any]) -> Dict[str, Any]:
    """
    Map static import reachability from test files into production files.

    This is intentionally not called runtime coverage: a resolved import path is
    evidence that a test can reach a source file statically, not that statements
    or branches execute at runtime.
    """
    vertices = sorted(shared_graph.get("vertices", []))
    edges = list(map(tuple, shared_graph.get("edges", [])))
    metadata = shared_graph.get("node_metadata", {})
    file_map = shared_graph.get("file_map") or {}
    tests = sorted(vertex for vertex in vertices if metadata.get(vertex, {}).get("is_test"))
    test_set = set(tests)
    production = sorted(set(vertices) - test_set)
    production_set = set(production)

    forward: Dict[str, Set[str]] = {vertex: set() for vertex in vertices}
    reverse_edges: Dict[str, Set[str]] = {vertex: set() for vertex in vertices}
    undirected: Dict[str, Set[str]] = {vertex: set() for vertex in vertices}
    for source, target in edges:
        forward.setdefault(source, set()).add(target)
        reverse_edges.setdefault(target, set()).add(source)
        undirected.setdefault(source, set()).add(target)
        undirected.setdefault(target, set()).add(source)

    coverage_by_test: Dict[str, Dict[str, Any]] = {}
    source_test_witnesses: Dict[str, List[Dict[str, Any]]] = {}
    reachable_sources: Set[str] = set()
    directly_tested_sources: Set[str] = set()
    findings: List[Dict[str, Any]] = []

    for test_file in tests:
        parents: Dict[str, Optional[str]] = {test_file: None}
        queue = [test_file]
        cursor = 0
        while cursor < len(queue):
            node = queue[cursor]
            cursor += 1
            for neighbor in sorted(forward.get(node, set())):
                if neighbor not in parents:
                    parents[neighbor] = node
                    queue.append(neighbor)

        direct_targets = sorted(forward.get(test_file, set()) & production_set)
        reachable = sorted(set(parents) & production_set)
        directly_tested_sources.update(direct_targets)
        reachable_sources.update(reachable)
        coverage_by_test[test_file] = {
            "direct_targets": direct_targets,
            "reachable_sources": reachable,
            "reachable_count": len(reachable),
        }

        for source_file in reachable:
            source_test_witnesses.setdefault(source_file, []).append({
                "test": test_file,
                "path": _reconstruct_path(parents, source_file),
            })

        if not reachable:
            content = file_map.get(test_file)
            is_test_helper = bool(metadata.get(test_file, {}).get("is_test_helper")) or (
                content is not None
                and not _TEST_CASE_MARKER_RE.search(content)
                and bool(reverse_edges.get(test_file, set()) & test_set)
            )
            if not is_test_helper:
                findings.append({
                    "type": "isolated_test",
                    "file": test_file,
                    "observation": (
                        f"Test '{test_file}' has no direct or transitive resolved "
                        "relative import path to a production source file."
                    ),
                    "model": "static_test_import_reachability",
                })

    inline_tested_sources: Set[str] = set()
    for prod_file in production:
        pmeta = metadata.get(prod_file, {})
        has_inline = bool(pmeta.get("has_inline_tests"))
        if not has_inline and prod_file.endswith(".rs") and prod_file in file_map and "has_inline_tests" not in pmeta:
            has_inline = _rust_has_inline_tests(file_map[prod_file])
        if not has_inline:
            continue
        inline_tested_sources.add(prod_file)
        parents_in: Dict[str, Optional[str]] = {prod_file: None}
        q_in = [prod_file]
        cur_in = 0
        while cur_in < len(q_in):
            node = q_in[cur_in]
            cur_in += 1
            for neighbor in sorted(forward.get(node, set())):
                if neighbor not in parents_in:
                    parents_in[neighbor] = node
                    q_in.append(neighbor)
        reachable_in = sorted(set(parents_in) & production_set)
        directly_tested_sources.add(prod_file)
        directly_tested_sources.update(sorted(forward.get(prod_file, set()) & production_set))
        reachable_sources.update(reachable_in)
        for source_file in reachable_in:
            source_test_witnesses.setdefault(source_file, []).append({
                "test": prod_file,
                "inline_test": True,
                "path": _reconstruct_path(parents_in, source_file),
            })

    unreachable_sources = sorted(production_set - reachable_sources)

    ambient_declaration_excluded = 0
    for source_file in unreachable_sources:
        meta = metadata.get(source_file, {})
        # Ambient declaration files (*.d.ts, *.types.ts) declare
        # types for the compiler, not runtime behavior a test could
        # reach; flagging them high-influence is noise. Counted,
        # never silent.
        if source_file.lower().endswith((".d.ts", ".types.ts")):
            ambient_declaration_excluded += 1
            continue
        if _is_tool_config_file(source_file) and meta.get("fan_in", 0) < 2:
            continue
        if (
            meta.get("entrypoint_kind")
            in (
                "project_calibration:config",
                "project_calibration:tooling",
                "project_calibration:script",
                "project_calibration:test_setup",
            )
            and meta.get("fan_in", 0) < 2
        ):
            continue
        if meta.get("is_entrypoint") or meta.get("fan_in", 0) >= 2:
            reasons = []
            if meta.get("is_entrypoint"):
                reasons.append("is_entrypoint")
            if meta.get("fan_in", 0) >= 2:
                reasons.append("high_fan_in")
            findings.append({
                "type": "high_influence_without_test_path",
                "file": source_file,
                "fan_in": meta.get("fan_in", 0),
                "reasons": reasons,
                "observation": (
                    f"Influential source '{source_file}' has no static import path "
                    f"from a test ({', '.join(reasons)})."
                ),
                "model": "static_test_import_reachability",
            })

    # Connected components are computed on the undirected graph only to group
    # islands. Reachability above remains directional.
    seen: Set[str] = set()
    components: List[List[str]] = []
    for vertex in vertices:
        if vertex in seen:
            continue
        stack = [vertex]
        seen.add(vertex)
        component: List[str] = []
        while stack:
            node = stack.pop()
            component.append(node)
            for neighbor in sorted(undirected.get(node, set()), reverse=True):
                if neighbor not in seen:
                    seen.add(neighbor)
                    stack.append(neighbor)
        components.append(sorted(component))

    testless_components: List[Dict[str, Any]] = []
    shell_only_testless_excluded = 0
    for component in sorted(components, key=lambda item: item[0] if item else ""):
        component_tests = sorted(set(component) & test_set)
        component_sources = sorted(set(component) & production_set)
        component_inline_tests = sorted(set(component_sources) & inline_tested_sources)
        if component_sources and not component_tests and not component_inline_tests:
            # Pure-shell islands are excluded: scripts are invoked by
            # CI/Makefile/operators, not imported by tests, so "no test
            # import path" carries no signal for them (OOPBoT corpus:
            # 10/10 shell islands were singletons already readable as
            # entrypoint_candidate/orphan rows). The exclusion is
            # counted, never silent. Mixed shell+code islands stay.
            if all(
                f.lower().endswith((".sh", ".bash"))
                for f in component_sources
            ):
                shell_only_testless_excluded += 1
                continue
            component_data = {
                "component_id": f"testless_{len(testless_components) + 1}",
                "source_files": component_sources,
                "source_count": len(component_sources),
            }
            testless_components.append(component_data)
            findings.append({
                "type": "testless_component",
                **component_data,
                "observation": (
                    f"Undirected source component with {len(component_sources)} file(s) "
                    "contains no test file."
                ),
                "model": "static_test_import_reachability",
            })

    if not tests and production:
        findings.append({
            "type": "no_test_files",
            "source_count": len(production),
            "observation": "No supported .spec/.test source files were found.",
            "model": "static_test_import_reachability",
        })

    findings.sort(key=lambda item: (
        item.get("type", ""),
        item.get("file", item.get("component_id", "")),
    ))

    # Variant groups reachable only through ambiguous edges: the test
    # reaches the importer, so the GROUP is potentially test-reachable;
    # neither variant is individually reachable in the certain graph.
    variant_group_test_reachable: List[Dict[str, Any]] = []
    _group_witnesses: Dict[Tuple[str, ...], Dict[str, Any]] = {}
    for amb in shared_graph.get("ambiguous_edges") or []:
        importer = str(amb.get("source", ""))
        candidates = tuple(sorted(str(c) for c in amb.get("candidates", [])))
        if not importer or not candidates or candidates in _group_witnesses:
            continue
        if importer in test_set:
            witness = {"test": importer, "path": [importer]}
        elif importer in reachable_sources and source_test_witnesses.get(importer):
            witness = source_test_witnesses[importer][0]
        else:
            continue
        _group_witnesses[candidates] = {
            "candidates": list(candidates),
            "status": "group_potential",
            "resolution": "ambiguous_variant_twin",
            "importer": importer,
            "witness": witness,
        }
    variant_group_test_reachable = [
        _group_witnesses[key] for key in sorted(_group_witnesses)
    ]

    ratio = round(len(reachable_sources) / len(production), 4) if production else 1.0
    return {
        "analyzer": "topo.test_reachability",
        "model": {
            "name": "static_test_import_reachability",
            "edge_semantics": "resolved relative import",
            "direction": "test or source file to imported dependency",
            "not_runtime_coverage": True,
            "shell_only_components": (
                "excluded from testless_components (scripts are invoked, "
                "not test-imported); counted in "
                "summary.shell_only_testless_components_excluded"
            ),
            "interpretation": (
                "Reachability is structural evidence for LLM context and must not "
                "be reported as executed statements or branch coverage."
            ),
        },
        "findings": findings,
        "coverage_by_test": coverage_by_test,
        "source_test_witnesses": source_test_witnesses,
        "unreachable_sources": unreachable_sources,
        "variant_group_test_reachable": variant_group_test_reachable,
        "testless_components": testless_components,
        "summary": {
            "total_tests": len(tests),
            "total_production_files": len(production),
            "directly_tested_files": len(directly_tested_sources),
            "statically_reachable_files": len(reachable_sources),
            "statically_unreachable_files": len(unreachable_sources),
            "static_test_reachability_ratio": ratio,
            "testless_component_count": len(testless_components),
            "shell_only_testless_components_excluded": (
                shell_only_testless_excluded
            ),
            "ambient_declaration_excluded": ambient_declaration_excluded,
            "high_influence_without_test_path": sum(
                1 for item in findings
                if item.get("type") == "high_influence_without_test_path"
            ),
            "isolated_test_count": sum(
                1 for item in findings if item.get("type") == "isolated_test"
            ),
            "variant_group_test_reachable_count": len(
                variant_group_test_reachable
            ),
        },
    }


# ============================================================
# TARGETED QUERY: Impact Analysis
# ============================================================

def _resolve_query_target(
    target_file: str,
    candidate_paths: Set[str],
    scan_root: Optional[str] = None,
) -> Tuple[Optional[str], List[str], str]:
    """Resolve a targeted-query path without guessing between duplicate suffixes.

    SharedGraph preserves the caller's root representation, so an absolute scan
    root produces absolute vertices even when an agent naturally supplies a
    root-relative target such as ``src/app.ts``. Exact identity remains first,
    including exact root-relative resolution against ``scan_root``; one unique
    suffix is a valid representation bridge; multiple suffix matches are
    returned as explicit ambiguity evidence.
    """
    requested = _normalize_path(str(target_file))
    candidates = {_normalize_path(str(path)) for path in candidate_paths}
    if requested in candidates:
        return requested, [], "exact"
    if os.path.isabs(requested):
        return None, [], "unresolved"
    if scan_root:
        rooted = _normalize_path(os.path.join(str(scan_root), requested))
        if rooted in candidates:
            return rooted, [], "root_relative_exact"

    suffix = "/" + requested.lstrip("/")
    matches = sorted(path for path in candidates if path.endswith(suffix))
    if len(matches) == 1:
        return matches[0], [], "unique_root_relative_suffix"
    if not matches and os.path.splitext(os.path.basename(requested))[1] == "":
        if "/" in requested:
            stem_matches = sorted(
                path for path in candidates
                if os.path.splitext(path)[0].endswith(suffix) or path.endswith(suffix)
            )
        elif len(requested) >= 2:
            req_l = requested.lower()
            req_collapsed = re.sub(r"[._-]+", "", req_l)
            exact_stem = sorted(
                path for path in candidates
                if os.path.splitext(os.path.basename(path))[0].lower() == req_l
            )
            if exact_stem:
                stem_matches = exact_stem
            elif len(req_collapsed) >= 4:
                stem_matches = sorted(
                    path for path in candidates
                    if re.sub(r"[._-]+", "", os.path.splitext(os.path.basename(path))[0].lower()) == req_collapsed
                )
            else:
                stem_matches = []
        else:
            stem_matches = []
        if len(stem_matches) == 1:
            return stem_matches[0], [], "unique_stem_match"
        if len(stem_matches) > 1:
            return None, stem_matches, "ambiguous"
    return None, matches, "ambiguous" if matches else "unresolved"


def _missing_query_target(
    field: str,
    target_file: str,
    candidates: List[str],
    resolution: str,
) -> Dict[str, Any]:
    requested = _normalize_path(str(target_file))
    return {
        field: requested,
        "requested_target": requested,
        "target_resolution": resolution,
        "candidate_targets": candidates,
        "exists": False,
        "error": "ambiguous_file_target" if candidates else "file_not_found_in_graph",
    }

def query_impact(shared_graph: Dict[str, Any], target_file: str) -> Dict[str, Any]:
    """
    Analisis dampak perubahan untuk satu file spesifik.
    Migrated dari file_scanner.py get_impacted_files().
    """
    requested_target = _normalize_path(target_file)
    vertices = shared_graph.get("vertices", [])
    edges = shared_graph.get("edges", [])
    node_metadata = shared_graph.get("node_metadata", {})
    target, candidates, resolution = _resolve_query_target(
        requested_target,
        set(vertices),
        scan_root=shared_graph.get("scan_root"),
    )

    if target is None:
        return _missing_query_target(
            "target", requested_target, candidates, resolution,
        )

    # Build adjacency
    adj_upstream: Dict[str, List[str]] = {}    # node -> what it imports
    adj_downstream: Dict[str, List[str]] = {}  # node -> who imports it

    for src, tgt in edges:
        adj_upstream.setdefault(src, []).append(tgt)
        adj_downstream.setdefault(tgt, []).append(src)

    # Deterministik
    for k in adj_upstream:
        adj_upstream[k] = sorted(set(adj_upstream[k]))
    for k in adj_downstream:
        adj_downstream[k] = sorted(set(adj_downstream[k]))

    # Transitive traversal with cycle safety
    def _traverse(start: str, adj: Dict[str, List[str]]) -> Tuple[List[str], List[str]]:
        visited: Set[str] = set()
        rec_stack: Set[str] = set()
        result: List[str] = []
        cycles: List[str] = []

        def _dfs(node: str) -> None:
            if node in rec_stack:
                cycles.append(node)
                return
            if node in visited:
                return
            rec_stack.add(node)
            visited.add(node)
            if node != start:
                result.append(node)
            for neighbor in adj.get(node, []):
                _dfs(neighbor)
            rec_stack.discard(node)

        _dfs(start)
        return result, cycles

    upstream_nodes, upstream_cycles = _traverse(target, adj_upstream)
    downstream_nodes, downstream_cycles = _traverse(target, adj_downstream)

    # Extract semantic usages targeting this file
    direct_downstream = sorted(set(adj_downstream.get(target, [])))
    semantic_usages = []
    edge_details = shared_graph.get("edge_details", [])
    for ed in edge_details:
        if ed.get("target") == target and ed.get("semantic_usages"):
            for usage in ed.get("semantic_usages"):
                semantic_usages.append(f"{ed.get('source')} -> {usage}")
    semantic_usages = sorted(list(set(semantic_usages)))

    # Affected entrypoints
    entrypoint_ids = {
        fp for fp, meta in node_metadata.items()
        if meta.get("is_entrypoint")
    }
    downstream_set = set(downstream_nodes)
    affected_entrypoints = sorted(entrypoint_ids & (downstream_set | {target}))
    target_is_entrypoint = target in entrypoint_ids

    # Metadata
    meta = node_metadata.get(target, {})
    target_fan_in = meta.get("fan_in", 0)
    target_fan_out = meta.get("fan_out", 0)
    target_is_test = meta.get("is_test", False)

    # Risk level
    risk_score = 0
    risk_reasons: List[str] = []

    if target_is_entrypoint:
        risk_score += 3
        risk_reasons.append("is_entrypoint")
    if len(affected_entrypoints) > 0 and not target_is_entrypoint:
        risk_score += 3
        risk_reasons.append("affects_entrypoints")
    if target_fan_in >= 3:
        risk_score += 2
        risk_reasons.append("high_fan_in")
    elif target_fan_in >= 1:
        risk_score += 1
        risk_reasons.append("has_dependents")
    if target_is_test:
        risk_score = max(0, risk_score - 2)
        risk_reasons.append("test_file")

    if risk_score >= 5:
        risk_level = "high"
    elif risk_score >= 2:
        risk_level = "medium"
    else:
        risk_level = "low"

    circular_refs = sorted(set(upstream_cycles + downstream_cycles))
    cycle_break_advisory = None
    if circular_refs:
        from codebase.cycle_break import (
            compute_cycle_break_advisory,
            find_directed_cycles_with_metadata,
        )
        cycle_meta = find_directed_cycles_with_metadata(shared_graph)
        circ_nodes = set(cycle_meta.get("files_in_cycles", []))
        circular_refs = [ref for ref in circular_refs if ref in circ_nodes]
        relevant_cycles = [
            cyc for cyc in cycle_meta.get("cycles", [])
            if target in cyc[:-1]
        ]
        if relevant_cycles:
            adv_data = compute_cycle_break_advisory(shared_graph, relevant_cycles)
            cycle_break_advisory = adv_data.get("cycle_break_plan")

    return {
        "target": target,
        "requested_target": requested_target,
        "target_resolution": resolution,
        "candidate_targets": [],
        "exists": True,
        "upstream": sorted(set(upstream_nodes)),
        "downstream": sorted(set(downstream_nodes)),
        "direct_upstream": sorted(set(adj_upstream.get(target, []))),
        "direct_downstream": direct_downstream,
        "semantic_usages": semantic_usages,
        "circular_references": circular_refs,
        "cycle_break_advisory": cycle_break_advisory,
        "target_is_entrypoint": target_is_entrypoint,
        "target_is_test": target_is_test,
        "affected_entrypoints": affected_entrypoints,
        "target_fan_in": target_fan_in,
        "target_fan_out": target_fan_out,
        "change_risk_level": risk_level,
        "change_risk_reasons": risk_reasons,
        "upstream_count": len(set(upstream_nodes)),
        "downstream_count": len(set(downstream_nodes)),
    }


def _import_tokens(src: str, target: str, scan_root: Any) -> List[str]:
    """Specifier tokens for the evidence line, most specific first.

    The relative specifier that resolves src -> target (`./b`,
    `../lib/utils`, directory form for index/__init__/mod) beats the
    root-relative path, which beats the basename; the bare stem is
    last because common stems (index, utils) match unrelated lines.
    """
    tokens: List[str] = []

    def add(tok: str) -> None:
        tok = tok.replace(os.sep, "/")
        if tok and tok not in tokens:
            tokens.append(tok)

    def add_path_forms(path: str) -> None:
        add(path)
        stem_path, ext = os.path.splitext(path)
        if ext:
            add(stem_path)
        if os.path.basename(stem_path) in ("index", "__init__", "mod"):
            parent = os.path.dirname(path)
            if parent not in ("", ".", "./"):
                add(parent)

    try:
        rel = os.path.relpath(target, os.path.dirname(src) or ".")
    except ValueError:
        rel = ""
    if rel and not rel.startswith(".."):
        rel = "./" + rel
    if rel:
        add_path_forms(rel)
    if scan_root:
        try:
            add_path_forms(os.path.relpath(target, str(scan_root)))
        except ValueError:
            pass
    add(os.path.basename(target))
    add(os.path.splitext(os.path.basename(target))[0])
    return tokens


def _import_line(content: str, tokens: List[str]) -> Optional[int]:
    """First line that plausibly carries the import of the target.

    Heuristic evidence pointer only: the edge itself comes from the
    graph, the line is where a reader verifies it — not full
    precision. Tokens are tried most specific first (the specifier
    resolving to the target before the bare stem); within a token,
    import-shaped lines win over any line naming it.
    """
    lines = content.splitlines()
    importish = ("import", "from", "require", "use ", "mod ", "include", "export")

    def names(line: str, tok: str) -> bool:
        # Boundary-aware: './utils' must not match './utils-helpers',
        # stem 'utils' must not match 'myutils'.
        start = 0
        while True:
            pos = line.find(tok, start)
            if pos < 0:
                return False
            before = line[pos - 1] if pos else ""
            after = line[pos + len(tok)] if pos + len(tok) < len(line) else ""
            if not (before.isalnum() or before in "_-") and not (
                after.isalnum() or after in "_-"
            ):
                return True
            start = pos + 1

    for tok in tokens:
        if not tok:
            continue
        for idx, line in enumerate(lines, 1):
            if names(line, tok) and any(k in line.lower() for k in importish):
                return idx
    for tok in tokens:
        if not tok:
            continue
        for idx, line in enumerate(lines, 1):
            if names(line, tok):
                return idx
    return None


def query_importers(shared_graph: Dict[str, Any], target_file: str) -> Dict[str, Any]:
    """Reverse file edges: who imports this file, certain vs ambiguous.

    Certain importers come from the certain `edges` graph. Ambiguous
    candidates (variant twins, dynamic-import basenames) are reported
    separately with their resolution/reason labels — never merged into
    the certain list, because their liveness is unproven.
    """
    requested_target = _normalize_path(target_file)
    vertices = shared_graph.get("vertices", [])
    target, candidates, resolution = _resolve_query_target(
        requested_target,
        set(vertices),
        scan_root=shared_graph.get("scan_root"),
    )
    if target is None:
        missing = _missing_query_target(
            "target", requested_target, candidates, resolution,
        )
        missing.update({"importers": [], "ambiguous_importers": []})
        return missing

    file_map = shared_graph.get("file_map", {}) or {}
    edge_natures = shared_graph.get("edge_natures", {}) or {}
    detail_natures = {
        (d.get("source"), d.get("target")): d.get("import_natures") or []
        for d in shared_graph.get("edge_details", []) or []
    }
    scan_root = shared_graph.get("scan_root")

    importers = []
    for src, tgt in shared_graph.get("edges", []) or []:
        if tgt != target:
            continue
        natures = sorted(set(detail_natures.get((src, tgt), []))) or [
            edge_natures.get(f"{src} -> {tgt}", "runtime")
        ]
        importers.append({
            "file": src,
            "line": _import_line(
                str(file_map.get(src, "")),
                _import_tokens(src, target, scan_root),
            ),
            "line_evidence": "heuristic_pointer",
            # Value+type (or any nature mix) to the same target is
            # labeled mixed, never flattened to plain runtime.
            "import_nature": natures[0] if len(natures) == 1 else "mixed",
            "import_natures": natures,
        })
    importers.sort(key=lambda row: row["file"])

    ambiguous = []
    for edge in shared_graph.get("ambiguous_edges", []) or []:
        if edge.get("target") != target:
            continue
        src = str(edge.get("source", ""))
        raw = str(edge.get("raw_import", ""))
        ambiguous.append({
            "file": src,
            "line": _import_line(
                str(file_map.get(src, "")),
                [raw, *_import_tokens(src, target, scan_root)],
            ),
            "line_evidence": "heuristic_pointer",
            "resolution": edge.get("resolution"),
            "reason": edge.get("reason"),
            "raw_import": raw or None,
            "candidates": edge.get("candidates", []),
        })
    ambiguous.sort(key=lambda row: (row["file"], str(row["resolution"])))

    return {
        "target": target,
        "requested_target": requested_target,
        "target_resolution": resolution,
        "candidate_targets": [],
        "exists": True,
        "importers": importers,
        "importer_count": len(importers),
        "ambiguous_importers": ambiguous,
        "ambiguous_importer_count": len(ambiguous),
        "note": (
            "certain importers are resolved static edges; ambiguous "
            "importers are labeled candidates whose liveness is "
            "unproven and which stay out of fan_in; line is a "
            "heuristic evidence pointer (specifier-matched), not "
            "full precision — the edge is the fact, the line is "
            "where to verify it; schema_version 3.0.0-kernel is "
            "the targeted-query family (impact/outline/brief), "
            "5.0.0-kernel is the check observation surface"
        ),
    }


# ============================================================
# TARGETED QUERY: File Outline Extraction
# ============================================================

def query_outline(shared_graph: Dict[str, Any], target_file: str) -> Dict[str, Any]:
    """
    Ekstrak outline ringkas dari satu file spesifik.
    Migrated dari file_scanner.py get_file_outline().
    """
    import bisect

    requested_target = _normalize_path(target_file)
    file_map = shared_graph.get("file_map", {})
    if requested_target in file_map:
        target, candidates, resolution = requested_target, [], "exact"
    else:
        target, candidates, resolution = _resolve_query_target(
            requested_target,
            set(file_map),
            scan_root=shared_graph.get("scan_root"),
        )

    if target is None:
        return _missing_query_target(
            "file", requested_target, candidates, resolution,
        )

    content = file_map[target]
    lines = content.splitlines()
    imports: List[str] = []
    internal_imports: List[str] = []
    external_imports: List[str] = []
    declarations: List[Dict[str, Any]] = []
    decorators: List[str] = []
    exports: List[str] = []

    from language_semantics import (
        source_language,
        parse_rust_imports,
        parse_kotlin_imports,
        kotlin_strip_comments_and_strings,
        kotlin_package_of,
        _KOTLIN_SAME_PKG_DECL_REGEX,
    )
    lang = source_language(target)

    if lang == "python":
        import ast as _py_ast
        try:
            tree = _py_ast.parse(content)
        except (SyntaxError, ValueError):
            tree = None
        if tree is not None:
            explicit_all: Optional[Set[str]] = None
            for node in tree.body:
                if isinstance(node, (_py_ast.Assign, _py_ast.AnnAssign)):
                    targets = node.targets if isinstance(node, _py_ast.Assign) else [node.target]
                    val = getattr(node, "value", None)
                    for t in targets:
                        if isinstance(t, _py_ast.Name) and t.id == "__all__" and isinstance(val, (_py_ast.List, _py_ast.Tuple, _py_ast.Set)):
                            explicit_all = {
                                elt.value for elt in val.elts
                                if isinstance(elt, _py_ast.Constant) and isinstance(elt.value, str)
                            }
            for node in _py_ast.walk(tree):
                if isinstance(node, _py_ast.Import):
                    for alias in node.names:
                        mod_name = alias.name
                        imports.append(mod_name)
                        rel_py = mod_name.replace(".", "/") + ".py"
                        if any(k == rel_py or k.endswith("/" + rel_py) for k in file_map):
                            internal_imports.append(mod_name)
                        else:
                            external_imports.append(mod_name)
                elif isinstance(node, _py_ast.ImportFrom):
                    mod_base = ("." * (node.level or 0)) + (node.module or "")
                    if not mod_base and node.names:
                        mod_base = "." + node.names[0].name
                    if mod_base:
                        imports.append(mod_base)
                        if (node.level or 0) > 0:
                            internal_imports.append(mod_base)
                        else:
                            rel_py = (node.module or "").replace(".", "/") + ".py"
                            if any(k == rel_py or k.endswith("/" + rel_py) for k in file_map):
                                internal_imports.append(mod_base)
                            else:
                                external_imports.append(mod_base)
            for node in tree.body:
                if isinstance(node, (_py_ast.FunctionDef, _py_ast.AsyncFunctionDef, _py_ast.ClassDef)):
                    kind = "class" if isinstance(node, _py_ast.ClassDef) else "function"
                    name = node.name
                    line_no = getattr(node, "lineno", 1)
                    sig_line = lines[line_no - 1].strip() if 1 <= line_no <= len(lines) else f"{kind} {name}"
                    is_exported = (name in explicit_all) if explicit_all is not None else (not name.startswith("_"))
                    declarations.append({
                        "line": line_no,
                        "kind": kind,
                        "name": name,
                        "exported": is_exported,
                        "signature": sig_line[:220],
                    })
                    for dec in getattr(node, "decorator_list", []):
                        dec_name = None
                        if isinstance(dec, _py_ast.Name):
                            dec_name = dec.id
                        elif isinstance(dec, _py_ast.Attribute):
                            dec_name = dec.attr
                        elif isinstance(dec, _py_ast.Call):
                            func = dec.func
                            if isinstance(func, _py_ast.Name):
                                dec_name = func.id
                            elif isinstance(func, _py_ast.Attribute):
                                dec_name = func.attr
                        if dec_name and dec_name not in decorators:
                            decorators.append(dec_name)
                elif isinstance(node, (_py_ast.Assign, _py_ast.AnnAssign)):
                    targets = node.targets if isinstance(node, _py_ast.Assign) else [node.target]
                    line_no = getattr(node, "lineno", 1)
                    sig_line = lines[line_no - 1].strip() if 1 <= line_no <= len(lines) else ""
                    for t in targets:
                        if isinstance(t, _py_ast.Name) and t.id != "__all__" and t.id[:1].isupper():
                            is_exported = (t.id in explicit_all) if explicit_all is not None else (not t.id.startswith("_"))
                            declarations.append({
                                "line": line_no,
                                "kind": "const",
                                "name": t.id,
                                "exported": is_exported,
                                "signature": sig_line[:220],
                            })
            for decl in declarations:
                if decl["exported"] and decl["name"] not in exports:
                    exports.append(decl["name"])
            if explicit_all:
                for item in sorted(explicit_all):
                    if item not in exports:
                        exports.append(item)
    elif lang == "rust":
        stripped = _strip_comments(content)
        stripped_lines = stripped.split("\n")
        line_starts = [0]
        for ln in stripped_lines[:-1]:
            line_starts.append(line_starts[-1] + len(ln) + 1)
        for imp in parse_rust_imports(content):
            raw = imp.get("raw_import", "")
            if raw:
                imports.append(raw)
                if (
                    imp.get("rust_mod")
                    or raw in ("crate", "self", "super")
                    or raw.startswith(("crate::", "self::", "super::"))
                ):
                    internal_imports.append(raw)
                else:
                    external_imports.append(raw)
        rust_decl_re = re.compile(
            r"^(?:(?P<macro>macro_rules!)\s+(?P<mname>[A-Za-z_][\w]*)|"
            r"(?:(?P<pub>pub(?:\([^)]*\))?)\s+)?"
            r'(?:async\s+|unsafe\s+|const\s+|extern\s+"[^"]*"\s+|default\s+)*'
            r"(?P<kw>fn|struct|enum|union|trait|type|const|static|mod)\s+(?P<name>[A-Za-z_][\w]*))",
            re.MULTILINE,
        )
        for match in rust_decl_re.finditer(stripped):
            line_no = bisect.bisect_right(line_starts, match.start())
            sig_line = lines[line_no - 1].strip() if 1 <= line_no <= len(lines) else ""
            if match.group("macro"):
                kind = "macro"
                name = match.group("mname")
                is_exported = True
            else:
                kw = match.group("kw")
                kind = "function" if kw == "fn" else kw
                name = match.group("name")
                is_exported = bool(match.group("pub"))
            declarations.append({
                "line": line_no,
                "kind": kind,
                "name": name,
                "exported": is_exported,
                "signature": sig_line[:220],
            })
            if is_exported and name not in exports:
                exports.append(name)
        for attr_m in re.finditer(r"#\[([A-Za-z_][\w:]*)", stripped):
            attr_name = attr_m.group(1)
            if attr_name not in decorators:
                decorators.append(attr_name)
    elif lang == "kotlin":
        clean = kotlin_strip_comments_and_strings(content)
        clean_lines = clean.split("\n")
        line_starts = [0]
        for ln in clean_lines[:-1]:
            line_starts.append(line_starts[-1] + len(ln) + 1)
        pkg = kotlin_package_of(content)
        pkg_root = ".".join(pkg.split(".")[:2]) if pkg else ""
        for imp in parse_kotlin_imports(content):
            raw = imp.get("raw_import", "")
            if raw:
                imports.append(raw)
                if pkg_root and raw.startswith(pkg_root + "."):
                    internal_imports.append(raw)
                else:
                    external_imports.append(raw)

        # Anchor line_no on the declaration itself (modifiers or keyword), not leading `@Composable` annotations.
        seen_kt_decl_keys: Set[Tuple[int, str]] = set()
        for match in _KOTLIN_SAME_PKG_DECL_REGEX.finditer(clean):
            mods = set((match.group("mods") or "").split())
            kw = match.group("kw")
            kind = "function" if kw == "fun" else ("const" if kw in ("val", "var") else kw)
            name = match.group("name")
            decl_pos = match.start("mods") if match.group("mods") else match.start("kw")
            line_no = bisect.bisect_right(line_starts, decl_pos)
            sig_line = lines[line_no - 1].strip() if 1 <= line_no <= len(lines) else ""
            is_exported = "private" not in mods
            seen_kt_decl_keys.add((line_no, name))
            declarations.append({
                "line": line_no,
                "kind": kind,
                "name": name,
                "exported": is_exported,
                "signature": sig_line[:220],
            })
            if is_exported and name not in exports:
                exports.append(name)

        # Also extract direct non-local member declarations inside `class` / `object` / `interface` bodies
        # using brace+paren depth tracking so constructor params and local `val`s inside functions are excluded.
        kt_member_re = re.compile(
            r"^\s*(?:@[\w.]+(?:\([^)]*\))?\s+)*"
            r"(?P<mods>(?:(?:public|internal|private|protected|open|abstract|data|sealed|final|"
            r"expect|actual|inline|value|external|override|crossinline|noinline|tailrec|"
            r"suspend|operator|infix|lateinit|const|companion|annotation)\s+)*)"
            r"(?P<kw>class|interface|object|fun|val|var|typealias|enum)"
            r"(?:\s+(?:class|interface))?\s+"
            r"(?:<[^>]*>\s+)?"
            r"(?:[\w]+(?:<[^>]*>)?\??\.)?"
            r"(?P<name>[A-Za-z_][\w]*)"
        )
        brace_depth = 0
        paren_depth = 0
        block_stack: List[Tuple[int, str]] = []
        pending_type_body = False
        for idx_ln, cln in enumerate(clean_lines, start=1):
            in_type_body = (
                paren_depth == 0
                and bool(block_stack)
                and block_stack[-1][0] == brace_depth
                and block_stack[-1][1] == "type"
            )
            if in_type_body:
                m_mem = kt_member_re.match(cln)
                if m_mem:
                    mods = set((m_mem.group("mods") or "").split())
                    kw = m_mem.group("kw")
                    kind = "function" if kw == "fun" else ("const" if kw in ("val", "var") else kw)
                    name = m_mem.group("name")
                    if (idx_ln, name) not in seen_kt_decl_keys:
                        seen_kt_decl_keys.add((idx_ln, name))
                        sig_line = lines[idx_ln - 1].strip() if 1 <= idx_ln <= len(lines) else ""
                        declarations.append({
                            "line": idx_ln,
                            "kind": kind,
                            "name": name,
                            "exported": ("private" not in mods and "protected" not in mods),
                            "signature": sig_line[:220],
                        })
            elif paren_depth == 0 and brace_depth == 0:
                m_top = _KOTLIN_SAME_PKG_DECL_REGEX.match(cln)
                if m_top and m_top.group("kw") in ("class", "interface", "object", "enum"):
                    pending_type_body = True

            if in_type_body:
                m_nested_type = kt_member_re.match(cln)
                if m_nested_type and m_nested_type.group("kw") in ("class", "interface", "object", "enum"):
                    pending_type_body = True
                elif re.match(r"^\s*(?:companion\s+object)\b", cln):
                    pending_type_body = True

            for ch in cln:
                if ch == "(":
                    paren_depth += 1
                elif ch == ")" and paren_depth > 0:
                    paren_depth -= 1
                elif ch == "{":
                    brace_depth += 1
                    bkind = "type" if pending_type_body else "code"
                    block_stack.append((brace_depth, bkind))
                    pending_type_body = False
                elif ch == "}" and brace_depth > 0:
                    if block_stack and block_stack[-1][0] == brace_depth:
                        block_stack.pop()
                    brace_depth -= 1
            if pending_type_body and not re.search(r"(?:class|interface|object|enum)\b", cln) and ":" not in cln and "(" not in cln and cln.strip():
                pending_type_body = False

        for dec_m in _DECORATOR_RE.finditer(_strip_comments(content)):
            dec_name = dec_m.group(1)
            if dec_name not in decorators:
                decorators.append(dec_name)
    else:
        stripped = _strip_comments(content)
        stripped_lines = stripped.split("\n")
        line_starts = [0]
        for ln in stripped_lines[:-1]:
            line_starts.append(line_starts[-1] + len(ln) + 1)
        n_stripped_lines = len(stripped_lines)

        for match in _IMPORT_RE.finditer(stripped):
            import_path = match.group(2)
            if import_path:
                imports.append(import_path)
                if import_path.startswith("."):
                    internal_imports.append(import_path)
                else:
                    external_imports.append(import_path)

        decl_patterns = [
            ("interface", _EXPORT_INTERFACE_RE),
            ("type", _EXPORT_TYPE_RE),
            ("class", _EXPORT_CLASS_RE),
            ("function", _EXPORT_FUNCTION_RE),
            ("const", _EXPORT_CONST_RE),
            ("enum", _EXPORT_ENUM_RE),
        ]

        for kind, pattern in decl_patterns:
            for match in pattern.finditer(stripped):
                name = match.group(1)
                line_no = bisect.bisect_right(line_starts, match.start())
                match_line = stripped_lines[line_no - 1].strip() if line_no <= n_stripped_lines else ""
                is_exported = match_line.startswith("export")

                declarations.append({
                    "line": line_no,
                    "kind": kind,
                    "name": name,
                    "exported": is_exported,
                    "signature": match_line[:220],
                })

        for match in _DECORATOR_RE.finditer(stripped):
            dec_name = match.group(1)
            if dec_name not in decorators:
                decorators.append(dec_name)

        for decl in declarations:
            if decl["exported"] and decl["name"] not in exports:
                exports.append(decl["name"])

        if _EXPORT_DEFAULT_RE.search(stripped):
            if "default" not in exports:
                exports.append("default")

        for match in _EXPORT_NAMED_RE.finditer(stripped):
            for item in match.group(1).split(","):
                item = item.strip()
                if " as " in item:
                    item = item.split(" as ")[-1].strip()
                if item and item not in exports:
                    exports.append(item)

    declarations.sort(key=lambda d: d["line"])

    return {
        "file": target,
        "requested_target": requested_target,
        "target_resolution": resolution,
        "candidate_targets": [],
        "exists": True,
        "imports": sorted(set(imports)),
        "internal_imports": sorted(set(internal_imports)),
        "external_imports": sorted(set(external_imports)),
        "exports": exports,
        "decorators": decorators,
        "declarations": declarations,
        "stats": {
            "total_lines": len(lines),
            "outline_entries": len(declarations),
            "export_count": len(exports),
            "import_count": len(set(imports)),
        },
    }


# ============================================================
# TARGETED QUERY: Brief (Outline + Impact)
# ============================================================

def query_brief(shared_graph: Dict[str, Any], target_file: str) -> Dict[str, Any]:
    """
    Gabungan outline + impact untuk satu file spesifik.
    Migrated dari file_scanner.py get_file_brief().
    """
    outline = query_outline(shared_graph, target_file)
    impact = query_impact(shared_graph, target_file)

    if not outline.get("exists") or not impact.get("exists"):
        failed = outline if not outline.get("exists") else impact
        return {
            "file": failed.get("file", failed.get("target", target_file)),
            "requested_target": failed.get("requested_target", _normalize_path(target_file)),
            "target_resolution": failed.get("target_resolution", "unresolved"),
            "candidate_targets": failed.get("candidate_targets", []),
            "exists": False,
            "error": failed.get("error"),
        }

    return {
        "file": outline["file"],
        "requested_target": outline.get("requested_target", _normalize_path(target_file)),
        "target_resolution": outline.get("target_resolution", "exact"),
        "candidate_targets": [],
        "exists": True,
        "outline": {
            "imports": outline["imports"],
            "internal_imports": outline["internal_imports"],
            "external_imports": outline["external_imports"],
            "exports": outline["exports"],
            "decorators": outline["decorators"],
            "declarations": outline["declarations"],
            "stats": outline["stats"],
        },
        "impact": {
            "target_is_entrypoint": impact["target_is_entrypoint"],
            "target_is_test": impact["target_is_test"],
            "affected_entrypoints": impact["affected_entrypoints"],
            "direct_downstream": impact["direct_downstream"],
            "semantic_usages": impact.get("semantic_usages", []),
            "downstream_count": impact["downstream_count"],
            "upstream_count": impact["upstream_count"],
            "target_fan_in": impact["target_fan_in"],
            "target_fan_out": impact["target_fan_out"],
            "change_risk_level": impact["change_risk_level"],
            "change_risk_reasons": impact["change_risk_reasons"],
            "circular_references": impact["circular_references"],
            "cycle_break_advisory": impact.get("cycle_break_advisory"),
        },
    }


from codebase.cycle_break import analyze_cycle_breaks, compute_cycle_break_advisory
