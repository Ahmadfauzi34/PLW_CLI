"""
Analyzer Registry — HoTT Kernel
Schema Version: 3.0.0-kernel

Setiap analyzer adalah fungsi yang menerima SharedGraph
dan mengembalikan findings. Tidak ada analyzer yang boleh
melakukan filesystem scan sendiri.
"""

import hashlib
import inspect
import marshal
import os
import sys
from typing import Any, Dict, List, Optional
from core.project_calibration import apply_finding_suppressions as _apply_finding_suppressions
from core.observation_schema import enrich_findings as _enrich_findings

# Import topology analyzers
try:
    from codebase.topology_analyzers import (
        analyze_circular,
        analyze_reach,
        analyze_test_reachability,
    )
    TOPO_ANALYZERS_AVAILABLE = True
except ImportError:
    try:
        from topology_analyzers import (
            analyze_circular,
            analyze_reach,
            analyze_test_reachability,
        )
        TOPO_ANALYZERS_AVAILABLE = True
    except ImportError:
        TOPO_ANALYZERS_AVAILABLE = False


# Import performance analyzers
try:
    from codebase.performance_analyzers import (
        analyze_async_waterfall,
        analyze_deopt,
        analyze_gc_pressure,
        analyze_cache,
    )
    PERF_ANALYZERS_AVAILABLE = True
except ImportError:
    try:
        from performance_analyzers import (
            analyze_async_waterfall,
            analyze_deopt,
            analyze_gc_pressure,
            analyze_cache,
        )
        PERF_ANALYZERS_AVAILABLE = True
    except ImportError:
        PERF_ANALYZERS_AVAILABLE = False


# Import HoTT analyzers
try:
    from codebase.hott_analyzers import (
        analyze_isomorphism,
        analyze_sheaf,
        analyze_homotopy,
        analyze_manifold,
    )
    HOTT_ANALYZERS_AVAILABLE = True
except ImportError:
    try:
        from hott_analyzers import (
            analyze_isomorphism,
            analyze_sheaf,
            analyze_homotopy,
            analyze_manifold,
        )
        HOTT_ANALYZERS_AVAILABLE = True
    except ImportError:
        HOTT_ANALYZERS_AVAILABLE = False


ANALYZER_REGISTRY: Dict[str, Dict[str, Any]] = {}
# v2: suppressed entries carry rule_type (coverage manifest).
# v3: node metadata carries public_surface (package.json files[]);
# v4: node metadata carries entrypoint_candidate + dynamic-import
# ambiguous candidates; bump invalidates caches written without them.
# v5: dynamic-import candidates carry evidence reasons
# (dynamic_import vs path_composition_only).
# v6: shell source class (.sh/.bash discovered, script_reference
# edges, shell entrypoint candidates, dynamic shell-path candidates).
# v7: config class (coverage.config, unreferenced_config inventory,
# config_referenced shell rows).
# v8: unreferenced_config inventory rows carry bucket_truncated
# when the config token bucket dropped hits at the storage cap.
# v9: platform-convention config patterns (gradle wrapper and
# daemon-jvm properties, android res/resources.properties,
# .oxlintrc.json, pnpm-workspace.yaml) move files out of the
# unreferenced_config inventory. config_coverage source is not
# part of the engine signature hash, so without this bump a
# cached inventory keeps the old classification.
ANALYZER_ENGINE_SCHEMA_VERSION = "analyzer-engine-v9"


def register_analyzer(name: str, fn: Any, description: str, category: str, available: bool = True) -> None:
    """Mendaftarkan analyzer ke registry."""
    ANALYZER_REGISTRY[name] = {
        "fn": fn,
        "description": description,
        "category": category,
        "available": available,
    }


def analyze_orphan(shared_graph: Dict[str, Any]) -> Dict[str, Any]:
    """Adapter untuk unreferenced_files detection."""
    findings = []
    metadata = shared_graph.get("node_metadata", {})
    variant_shadows = []
    variant_group_referenced = []
    dynamic_import_candidates = []
    shell_dynamic_candidates = []
    inventory = []

    for fp, meta in metadata.items():
        fan_in = meta.get("fan_in", 0)
        is_entrypoint = meta.get("is_entrypoint", False)
        is_test = meta.get("is_test", False)
        shadow_of = meta.get("variant_shadow_of")
        if shadow_of:
            # G5b B1: build-variant shadow of a live file — not an orphan.
            variant_shadows.append({"file": fp, "shadow_of": shadow_of})
            continue

        if fan_in == 0 and not is_entrypoint and not is_test:
            if meta.get("dynamic_import_referenced_by"):
                # Recorded regardless of the class below: a
                # public-surface or entrypoint-candidate file can
                # also be a dynamic-import candidate, and that
                # potential reference must stay readable.
                dynamic_import_candidates.append({
                    "file": fp,
                    "status": "potential_unproven",
                    "candidates": meta.get(
                        "dynamic_import_candidates", []
                    ),
                    "referenced_by": meta[
                        "dynamic_import_referenced_by"
                    ],
                    "reasons": meta.get("dynamic_import_reasons", []),
                })
            if meta.get("shell_dynamic_referenced_by"):
                # Computed shell path (bash "$DIR/x.sh"): potential
                # reference recorded regardless of class below,
                # liveness unproven — same contract as dynamic
                # import candidates.
                shell_dynamic_candidates.append({
                    "file": fp,
                    "status": "potential_unproven",
                    "candidates": meta.get(
                        "shell_dynamic_candidates", []
                    ),
                    "referenced_by": meta[
                        "shell_dynamic_referenced_by"
                    ],
                    "reasons": ["dynamic_shell_path"],
                })
            if meta.get("variant_group_referenced_by"):
                # Variant group referenced, per-variant liveness
                # unproven: not an orphan finding, and not clean-live
                # either — listed explicitly as potential.
                variant_group_referenced.append({
                    "file": fp,
                    "status": "potential_unproven",
                    "candidates": meta.get("variant_group_candidates", []),
                    "referenced_by": meta.get(
                        "variant_group_referenced_by", []
                    ),
                })
                continue
            if meta.get("config_referenced_by"):
                # Literal Makefile/config reference (B2): referenced,
                # not a candidate and not an orphan. Evidence is a
                # heuristic file:line pointer, stated as such.
                inventory.append({
                    "type": "config_referenced",
                    "file": fp,
                    "reason": "config_literal_reference",
                    "fan_in": 0,
                    "referenced_by": meta["config_referenced_by"],
                    "observation": (
                        f"File '{fp}' has fan_in=0 in the code graph "
                        f"but is literally referenced from config "
                        f"(Makefile/CI/config; heuristic file:line "
                        f"evidence in referenced_by)."
                    ),
                })
                continue
            if meta.get("public_surface"):
                # Publish-registered (package.json files[]) with no
                # in-repo importer: inventory, not an orphan finding.
                # The fact stays readable; files[] can contain dead
                # code, so this is not an entrypoint claim.
                inventory.append({
                    "type": "public_surface",
                    "file": fp,
                    "reason": meta["public_surface"],
                    "fan_in": 0,
                    "observation": (
                        f"File '{fp}' has fan_in=0 and is not an "
                        f"entrypoint, but is declared in package.json "
                        f"files[] (publish surface). No in-repo "
                        f"importer; liveness outside the repo is "
                        f"unproven."
                    ),
                })
                continue
            if meta.get("entrypoint_candidate"):
                # CLI content signal (top-level argv+usage/guard, or
                # top-level main call without exports) or shell
                # shebang/executable signal, with no importer:
                # declared candidate inventory, not an entrypoint
                # claim and not an orphan finding.
                inventory.append({
                    "type": "entrypoint_candidate",
                    "file": fp,
                    "reason": meta["entrypoint_candidate"],
                    "fan_in": 0,
                    "observation": (
                        f"File '{fp}' has fan_in=0 and is not a "
                        f"declared entrypoint, but carries an "
                        f"entrypoint signal ({meta['entrypoint_candidate']})."
                        f" Entrypoint candidacy is unproven; nothing "
                        f"in-repo imports it."
                    ),
                })
                continue
            if meta.get("dynamic_import_referenced_by") or meta.get(
                "shell_dynamic_referenced_by"
            ):
                # Dynamic basename candidate: potential reference
                # recorded above, liveness unproven — not an
                # orphan finding, not clean-live either.
                continue
            findings.append({
                "type": "unreferenced_file",
                "file": fp,
                "node_type": meta.get("type", "Other"),
                "observation": (
                    f"File '{fp}' has fan_in=0 and is not an entrypoint "
                    f"or test file. Potentially unreferenced."
                ),
            })

    inventory.sort(key=lambda f: f["file"])
    # B2: unreferenced config is its own inventory class (attention
    # none via _INVENTORY_TYPES); outside-repo references are not
    # visible, so this is not a dead-file claim.
    for item in ((shared_graph.get("coverage") or {}).get("config") or {}).get("items") or []:
        if item.get("class") == "unreferenced_config":
            row = {
                "type": "unreferenced_config",
                "file": item["file"],
                "reason": "no_platform_convention_or_literal_reference",
                "observation": (
                    f"Config file '{item['file']}' is not read by "
                    f"platform/build convention and no literal "
                    f"reference was found in code, shell, or config. "
                    f"References from outside the repo are not "
                    f"visible; not a dead-file claim."
                ),
            }
            if item.get("bucket_truncated"):
                # The token bucket dropped hits at the storage
                # cap, so a literal reference may have been
                # crowded out: possibly-false stays visible.
                row["bucket_truncated"] = True
                row["observation"] += (
                    " Its token bucket truncated at the storage "
                    "cap, so a literal reference may have been "
                    "crowded out — this unreferenced reading may "
                    "be false."
                )
            inventory.append(row)
    inventory.sort(key=lambda f: (f["file"], f["type"]))
    findings.sort(key=lambda f: f["file"])
    variant_shadows.sort(key=lambda s: s["file"])
    variant_group_referenced.sort(key=lambda s: s["file"])
    dynamic_import_candidates.sort(key=lambda s: s["file"])
    shell_dynamic_candidates.sort(key=lambda s: s["file"])

    return {
        "analyzer": "topo.orphan",
        "findings": findings,
        "inventory": inventory,
        "summary": {
            "total_findings": len(findings),
            "variant_shadow_suppressed": variant_shadows,
            "variant_group_referenced": variant_group_referenced,
            "dynamic_import_candidates": dynamic_import_candidates,
            "shell_dynamic_candidates": shell_dynamic_candidates,
        },
    }


def analyze_entrypoint_impact(shared_graph: Dict[str, Any]) -> Dict[str, Any]:
    """Adapter untuk entrypoint impact analysis."""
    findings = []
    metadata = shared_graph.get("node_metadata", {})

    for fp, meta in metadata.items():
        if meta.get("is_entrypoint"):
            findings.append({
                "type": "entrypoint",
                "file": fp,
                "entrypoint_kind": meta.get("entrypoint_kind", "none"),
                "confidence": meta.get("entrypoint_confidence", 0.0),
                "fan_in": meta.get("fan_in", 0),
                "fan_out": meta.get("fan_out", 0),
            })

    return {
        "analyzer": "topo.entrypoint",
        "findings": findings,
        "summary": {
            "total_entrypoints": len(findings),
        },
    }


# Register all 13 analyzers
register_analyzer("topo.orphan", analyze_orphan, "Deteksi unreferenced/orphan source files", "topology")
register_analyzer("topo.entrypoint", analyze_entrypoint_impact, "Deteksi entry points dan transitively reachable files", "topology")

if TOPO_ANALYZERS_AVAILABLE:
    register_analyzer("topo.circular", analyze_circular, "Deteksi circular import dependencies (cycle basis)", "topology")
    register_analyzer("topo.reach", analyze_reach, "Inventaris dependency reach semua file (fan_in/fan_out, entrypoint, jalur tes)", "topology")
    register_analyzer(
        "topo.test_reachability",
        analyze_test_reachability,
        "Petakan static import reachability dari test ke source (bukan runtime coverage)",
        "topology",
    )

if PERF_ANALYZERS_AVAILABLE:
    register_analyzer("perf.async", analyze_async_waterfall, "Deteksi sequential await di loop dan waterfall async", "performance")
    register_analyzer("perf.deopt", analyze_deopt, "Deteksi V8 deoptimization triggers (eval, delete, polymorphic)", "performance")
    register_analyzer("perf.gc", analyze_gc_pressure, "Deteksi GC pressure patterns (large allocations in loops)", "performance")
    register_analyzer("perf.cache", analyze_cache, "Audit implementasi in-memory cache (TTL, eviction, collision)", "performance")

if HOTT_ANALYZERS_AVAILABLE:
    register_analyzer("hott.isomorphism", analyze_isomorphism, "Observasi type shape equivalence (Univalence)", "hott")
    register_analyzer("hott.sheaf", analyze_sheaf, "Verifikasi boundary gluing across architectural layers", "hott")
    register_analyzer("hott.homotopy", analyze_homotopy, "Analisis import path contractibility dan cycle topology", "hott")
    register_analyzer("hott.manifold", analyze_manifold, "Konstruksi topological manifold dan Betti numbers (beta_0, beta_1, beta_2)", "hott")


def get_available_analyzers() -> List[str]:
    """Mengembalikan daftar nama analyzer yang terdaftar dan available."""
    return [k for k, v in ANALYZER_REGISTRY.items() if v.get("available", True)]


def get_structural_analyzers() -> List[str]:
    """Return objective structural/topological analyzers (excludes opt-in perf.* coding heuristics)."""
    return [
        k
        for k, v in ANALYZER_REGISTRY.items()
        if v.get("available", True) and v.get("category") != "performance"
    ]


def get_analyzer_engine_signature(
    analyzer_names: Optional[List[str]] = None,
) -> str:
    """Hash analyzer source modules so code changes invalidate cached evidence."""
    names = analyzer_names if analyzer_names is not None else get_available_analyzers()
    digest = hashlib.sha256()
    digest.update(ANALYZER_ENGINE_SCHEMA_VERSION.encode("utf-8"))
    digest.update(repr(tuple(sys.version_info[:3])).encode("utf-8"))
    module_payloads: Dict[str, bytes] = {}

    for name in sorted(set(names)):
        entry = ANALYZER_REGISTRY.get(name, {})
        fn = entry.get("fn")
        digest.update(name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(str(entry.get("category", "")).encode("utf-8"))
        digest.update(b"\0")
        if not callable(fn):
            digest.update(b"unavailable\0")
            continue

        module_name = getattr(fn, "__module__", "")
        digest.update(module_name.encode("utf-8"))
        digest.update(b"\0")
        source_path = inspect.getsourcefile(fn)
        if source_path and os.path.isfile(source_path):
            normalized_path = os.path.abspath(source_path)
            if normalized_path not in module_payloads:
                with open(normalized_path, "rb") as handle:
                    module_payloads[normalized_path] = handle.read()
            payload = module_payloads[normalized_path]
        else:
            code = getattr(fn, "__code__", None)
            payload = marshal.dumps(code) if code is not None else repr(fn).encode("utf-8")
        digest.update(hashlib.sha256(payload).digest())

    return f"sha256:{digest.hexdigest()}"


def run_analyzers(
    shared_graph: Dict[str, Any],
    analyzer_names: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Menjalankan kumpulan analyzer terhadap satu SharedGraph.
    
    Args:
        shared_graph: Dict SharedGraph yang dibangun oleh build_shared_graph()
        analyzer_names: List nama analyzer yang ingin dijalankan (None = semua)
    
    Returns:
        Dict dengan structure { "results": { analyzer_name: output }, ... }
    """
    to_run = analyzer_names if analyzer_names is not None else get_available_analyzers()
    results: Dict[str, Any] = {}
    errors: Dict[str, str] = {}
    succeeded: List[str] = []
    
    for name in to_run:
        entry = ANALYZER_REGISTRY.get(name)
        if not entry:
            message = f"Analyzer '{name}' not found in registry"
            results[name] = {"error": message, "analyzer": name}
            errors[name] = message
            continue
        
        fn = entry.get("fn")
        if not callable(fn):
            message = f"Analyzer function for '{name}' is not callable"
            results[name] = {"error": message, "analyzer": name}
            errors[name] = message
            continue
        
        try:
            raw_res = fn(shared_graph)
            results[name] = _enrich_findings(
                name,
                _apply_finding_suppressions(name, raw_res, shared_graph),
                shared_graph,
            )
            succeeded.append(name)
        except Exception as exc:
            message = str(exc)
            results[name] = {"error": message, "analyzer": name}
            errors[name] = message
            
    return {
        "analyzers_run": list(results.keys()),
        "analyzers_succeeded": succeeded,
        "analyzers_failed": len(errors),
        "errors": errors,
        "results": results,
    }
