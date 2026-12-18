"""Codebase topology, Mermaid diagrams, simplification analysis, and Angular anchor CLI handlers."""

import json
import os
import time
import re
import sys
from pathlib import Path
from typing import Any, Dict, List

import hott_kernel
from codebase.angular_semantics import analyze_angular_ownership
from core.cli.common import _PlwArgumentParser, _cli_error, _parse_cli_args
from core.project_calibration import (
    load_project_calibration as _load_project_calibration,
    match_repo_glob as _match_repo_glob,
    repo_relative_path as _repo_relative_path,
)
from core.simplification_analyzer import analyze_simplification, compare_simplification
from language_semantics import source_extensions


def cmd_simplify(args: List[str]) -> int:
    # Track 3: argparse via the shared wrapper (was a manual loop that
    # silently dropped extra positionals).
    parser = _PlwArgumentParser(prog="plw simplify")
    parser.add_argument("root", nargs="?", default=".")
    parser.add_argument("--root", default=None, dest="root_flag")
    parser.add_argument("--reference", default=None)
    parser.add_argument("--target", "--file", default=None, dest="target_filter")
    parser.add_argument("--kind", default=None, dest="kind_filter")
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    root = opts.root_flag or opts.root or "."
    reference = opts.reference
    as_json = opts.as_json
    try:
        result = compare_simplification(reference, root) if reference else analyze_simplification(root)
    except Exception as exc:
        print(f"[PLW Error] simplify failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    if opts.target_filter or opts.kind_filter:
        t_flt = (opts.target_filter or "").strip().replace("\\", "/").strip("/")
        t_collapsed = re.sub(r"[._-]+", "", t_flt.lower()) if t_flt else ""
        k_flt = (opts.kind_filter or "").strip().lower()

        def _match_cand(row: Dict[str, Any]) -> bool:
            if k_flt and k_flt not in str(row.get("kind", "")).lower():
                return False
            if t_flt:
                row_files = [str(f).replace("\\", "/") for f in (row.get("files", []) or [])]
                row_names = [str(n) for n in (row.get("names", []) or [])]
                matched_f = any(
                    t_flt.lower() in rf.lower()
                    or (len(t_collapsed) >= 4 and t_collapsed in re.sub(r"[._-]+", "", os.path.splitext(os.path.basename(rf))[0].lower()))
                    for rf in row_files
                ) or any(
                    t_flt.lower() == rn.lower()
                    or (len(t_collapsed) >= 4 and t_collapsed == re.sub(r"[._-]+", "", rn.lower()))
                    for rn in row_names
                )
                if not matched_f:
                    return False
            return True

        target_container = result.get("candidate", {}) if reference else result
        if isinstance(target_container, dict) and isinstance(target_container.get("candidates"), list):
            target_container["candidates"] = [r for r in target_container["candidates"] if _match_cand(r)]
            result["filters"] = {"target": opts.target_filter, "kind": opts.kind_filter}

    cal_state = _load_project_calibration(root)
    if cal_state and cal_state.get("valid"):
        simp_ignores = (
            (cal_state["config"].get("style_preferences") or {}).get("simplify_ignore_patterns") or []
        )
        if simp_ignores:
            target_container = result.get("candidate", {}) if reference else result
            if isinstance(target_container, dict) and isinstance(target_container.get("candidates"), list):
                kept_cands = []
                suppressed_cands = 0
                for row in target_container["candidates"]:
                    row_files = [_repo_relative_path(str(f), root) for f in (row.get("files", []) or [])]
                    if row_files and all(any(_match_repo_glob(rf, pat) for pat in simp_ignores) for rf in row_files):
                        suppressed_cands += 1
                    else:
                        kept_cands.append(row)
                if suppressed_cands:
                    target_container["candidates"] = kept_cands
                    result["calibration_simplify_suppressed_count"] = suppressed_cands

    if as_json:
        print(json.dumps(result, indent=2))
        return 0

    if reference:
        ref = result.get("reference", {}).get("metrics", {})
        cand = result.get("candidate", {}).get("metrics", {})
        delta = result.get("delta_candidate_minus_reference", {})
        print("# [PLW Self-Simplification Comparison]")
        print(f"# reference={reference} candidate={root}")
        print(
            "# duplicate debt: "
            f"{ref.get('estimated_removable_duplicate_loc', 0)} -> "
            f"{cand.get('estimated_removable_duplicate_loc', 0)} "
            f"(delta={delta.get('estimated_removable_duplicate_loc', 0)})"
        )
        print(
            "# exact duplicate groups: "
            f"{ref.get('exact_duplicate_groups', 0)} -> {cand.get('exact_duplicate_groups', 0)}"
        )
        print(
            "# total source LOC: "
            f"{ref.get('source_loc', 0)} -> {cand.get('source_loc', 0)} "
            f"(delta={delta.get('source_loc', 0)})"
        )
        candidates = result.get("candidate", {}).get("candidates", [])
    else:
        metrics = result.get("metrics", {})
        print("# [PLW Simplification Candidates]")
        print(
            f"# Python files={metrics.get('python_files', 0)} | "
            f"LOC={metrics.get('source_loc', 0)} | AST={metrics.get('ast_nodes', 0)} | "
            f"TS/JS semantic files={metrics.get('js_semantic_files_scanned', 0)} | "
            f"RS semantic files={metrics.get('rs_semantic_files_scanned', 0)} | "
            f"KT semantic files={metrics.get('kt_semantic_files_scanned', 0)} | "
            f"duplicate_groups={metrics.get('exact_duplicate_groups', 0)} | "
            f"duplicate_debt_loc={metrics.get('estimated_removable_duplicate_loc', 0)} | "
            f"semantic_candidates={metrics.get('semantic_candidates_total', 0)}"
        )
        bridge = result.get("canonical_anatomy_bridge", {}) or {}
        inventory = bridge.get("language_inventory", {}) or {}
        counts = inventory.get("reference_source_counts", {}) or {}
        observed = ",".join(f"{ext}={count}" for ext, count in counts.items() if count) or "none"
        pending = ",".join(inventory.get("reference_covered_but_semantic_rules_pending", []) or []) or "none"
        frontend_scope = bridge.get("semantic_frontend_scope", {}) or {}
        print(
            f"# Anatomy bridge: inventory={bridge.get('inventory_authority', 'unknown')} | "
            f"observed={observed} | semantic_frontend={bridge.get('semantic_frontend', 'unknown')} | "
            f"ts_js_rules={frontend_scope.get('ts_js_rule_count', 0)} | "
            f"rs_rules={frontend_scope.get('rs_rule_count', 0)} | "
            f"kt_rules={frontend_scope.get('kt_rule_count', 0)} | rules_pending={pending}"
        )
        if not inventory.get("zero_candidate_is_clean_evidence", True):
            print("# Coverage note: zero candidates is NOT clean evidence for source languages without an active semantic simplification frontend.")
        frontier = result.get("frontier", {}) or {}
        print(
            f"# Frontier: {frontier.get('status', 'unknown')} | "
            f"recommended_local_candidates={frontier.get('recommended_local_candidates', '?')} | "
            f"remaining={frontier.get('remaining_candidate_count', '?')}"
        )
        adjudication = result.get("architectural_adjudication", {}) or {}
        counts = adjudication.get("disposition_counts", {}) or {}
        if adjudication:
            print(
                f"# Adjudication: {adjudication.get('status', 'unknown')} | "
                f"KEEP={counts.get('KEEP', 0)} | DEFER={counts.get('DEFER', 0)} | "
                f"NEUTRAL_OWNER={counts.get('NEUTRAL_OWNER_CANDIDATE', 0)} | "
                f"API_PROOF={counts.get('API_PROOF_CANDIDATE', 0)}"
            )
        candidates = result.get("candidates", [])

    print("# Authority: structural_candidate_generation_only; equivalence requires separate proof validation.")
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for row in candidates:
        grouped.setdefault(str(row.get("kind", "unknown")), []).append(row)
    for kind, rows in grouped.items():
        print(f"# kind={kind} ({len(rows)} candidates)")
        for row in rows:
            names = ",".join(row.get("names", []))
            files = ",".join(row.get("files", []))
            priority = row.get("priority", {}) or {}
            surface = row.get("proof_surface", {}) or {}
            save_loc = row.get("estimated_removable_loc", row.get("estimated_removable_duplicate_loc", 0))
            witness = row.get("semantic_witness", {}) or {}
            witness_text = f" | witness={witness.get('type')}" if witness else ""
            adjudication = row.get("adjudication", {}) or {}
            disposition_text = (
                f" | disposition={adjudication.get('disposition')}:{adjudication.get('owner_decision')}"
                if adjudication else ""
            )
            locs = ",".join(
                f"{m.get('file')}:{m.get('line_start')}-{m.get('line_end')}"
                if m.get("line_start") is not None and m.get("line_end") is not None
                else str(m.get("file", ""))
                for m in (row.get("members", []) or [])
                if m.get("file")
            )
            loc_text = f" | loc={locs}" if locs else ""
            print(
                f"- priority={float(priority.get('score', 0.0)):.3f} | "
                f"kind={row.get('kind')} | "
                f"risk={surface.get('risk_level', 'unknown')}({surface.get('risk_units', '?')}) | "
                f"save≈{save_loc} LOC | "
                f"owners={surface.get('owner_file_count', len(row.get('files', [])))} | "
                f"domains={','.join(surface.get('owner_top_level_domains', [])) or '.'} | "
                f"neighbors={surface.get('direct_neighbor_count', '?')} | "
                f"lane={row.get('execution_lane', 'target')} | "
                f"recommend={priority.get('recommendation', 'unknown')} | "
                f"{names} | {files} | candidate={row.get('candidate_id')}{witness_text}{disposition_text}{loc_text}"
            )
    return 0


def cmd_angular_anchors(args: List[str]) -> int:
    """Read-only Angular ownership sidecar over one canonical SharedGraph snapshot."""
    # Track 3: argparse via the shared wrapper (was a manual loop).
    parser = _PlwArgumentParser(prog="plw angular-anchors")
    parser.add_argument("positional", nargs="*")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--no-resources", action="store_true")
    parser.add_argument("--file", "--target", default=None, dest="file_filter")
    parser.add_argument("--selector", default=None, dest="selector_filter")
    parser.add_argument("--cache-mode", default=None)
    parser.add_argument("--root", default=None, dest="root_flag")
    opts = _parse_cli_args(parser, args)
    positional = opts.positional
    as_json = opts.as_json
    read_resources = not opts.no_resources
    file_filter = opts.file_filter
    selector_filter = opts.selector_filter
    cache_mode = opts.cache_mode
    if len(positional) > 2 or (len(positional) == 2 and (file_filter is not None or opts.root_flag is not None or (os.path.isdir(positional[0]) and os.path.isdir(positional[1])))):
        _cli_error("angular-anchors accepts at most one root path",
                   "invalid_arguments", as_json=as_json, rc=2)
        return 2
    if len(positional) == 2:
        p0, p1 = positional[0], positional[1]
        if os.path.isdir(p1) and not os.path.isdir(p0):
            root, file_filter = p1, p0
        else:
            root, file_filter = p0, p1
    else:
        root = opts.root_flag or (positional[0] if positional else ".")
    if cache_mode is not None:
        cache_error = hott_kernel._set_graph_cache_mode(cache_mode)
        if cache_error:
            # Track 3: JSON errors go to stdout when --json (was: JSON to stderr).
            if as_json:
                print(json.dumps(cache_error, ensure_ascii=False))
            else:
                print(f"[PLW Error] {cache_error.get('message')}", file=sys.stderr)
            return 2
    graph = hott_kernel._build_kernel_graph(root)
    result = analyze_angular_ownership(
        graph,
        file_filter=file_filter,
        selector_filter=selector_filter,
        read_resources=read_resources,
    )
    if as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        summary = result.get("summary", {})
        print("# [PLW Angular Ownership Anchors]")
        print(f"# Components: {summary.get('component_count', 0)} | selectors: {summary.get('selector_count', 0)} | unresolved: {summary.get('unresolved_component_count', 0)}")
        for row in result.get("components", []):
            selector = row.get("selector", {}).get("value") or "<unresolved-selector>"
            template = row.get("template", {})
            template_label = template.get("resolved_path") or template.get("kind")
            print(f"{selector} -> {row.get('class_name')} @ {row.get('file')} | template={template_label} | proof={row.get('proof_class')}")
        print("# Boundary: static ownership only; no runtime, geometry, behavior, mutation, or truth authority.")
    return 0


def _topology_cache_line(engine: Dict[str, Any], cache_mode: Any,
                         elapsed_s: float) -> str:
    """Declared cost line: cold engine build vs warm cache, with elapsed.

    A cold topology run builds the engine index and symbol layer;
    that cost must be visible in the answer, not only in CHANGELOG.
    """
    cov = (engine or {}).get("coverage", {}) or {}
    status = cov.get("cache_status")
    if not (engine or {}).get("available"):
        return f"# Elapsed: {elapsed_s:.1f}s | engine layer unavailable"
    if str(cache_mode or "").lower() == "off":
        return (f"# Elapsed: {elapsed_s:.1f}s | engine cache: off "
                "(layer built this run, not reused)")
    if status == "hit":
        return (f"# Elapsed: {elapsed_s:.1f}s | engine cache: hit "
                "(warm; index/layer reused)")
    return (f"# Elapsed: {elapsed_s:.1f}s | engine cache: miss — "
            "cold run, engine index/layer built this run; "
            "the next run reuses the cache")


def cmd_topology(args: List[str]) -> int:
    """Bounded first-contact file→import→file orientation for a target repository."""
    parser = _PlwArgumentParser(
        prog="plw topology",
        description="Map question surface: file->import->file graph with hubs, "
                    "entrypoints, tests, cycles (SCCs), unresolved/external "
                    "imports. Static orientation only; topology is not causality.",
        epilog="Example: plw topology . --json. Read unresolved imports before "
               "trusting absence: an unreferenced file may still be a "
               "public_surface or entrypoint_candidate in plw check inventory. "
               "Cost: a cold run on a root builds the engine index and "
               "symbol layer (tens of seconds on a large corpus); warm "
               "runs reuse the cache and take seconds. The human output "
               "declares elapsed time and engine cache hit/miss. "
               "Next: plw ast defs/callers for symbols, plw agent orient for tasks.",
    )
    parser.add_argument("root", nargs="?", default=".", help="target repo root (default: .)")
    parser.add_argument("--root", default=None, dest="root_flag", help="explicit root; wins over positional")
    parser.add_argument("--top", type=int, default=8, help="rows per ranked list (default: 8)")
    parser.add_argument("--cache-mode", default=None, choices=("auto", "refresh", "off"), help="graph cache mode")
    parser.add_argument("--full-edges", action="store_true", help="emit every import edge")
    parser.add_argument("--full-engine", action="store_true", help="full tree-sitter symbol layer")
    parser.add_argument("--full-engine-edges", action="store_true", help="every engine symbol edge")
    parser.add_argument("--compact", "--no-engine", action="store_true", dest="no_engine", help="skip the engine layer")
    parser.add_argument("--json", action="store_true", dest="as_json", help="machine-readable envelope")
    opts = _parse_cli_args(parser, args)
    opts.root = opts.root_flag if opts.root_flag is not None else opts.root
    _started = time.monotonic()
    result = hott_kernel.kernel_topology(
        opts.root,
        top_n=opts.top,
        include_edges=opts.full_edges,
        full_engine=opts.full_engine,
        full_engine_edges=opts.full_engine_edges,
        cache_mode=opts.cache_mode,
        include_engine=not opts.no_engine,
    )
    code = 0 if not result.get("error") else 3
    if opts.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print("# [PLW Target Codebase Topology]")
        print("# Authority: static structural orientation only")
        if result.get("error"):
            print("# Error: " + str(result.get("error")))
        else:
            orient = result.get("target_orientation", {}) or {}
            inv = orient.get("inventory", {}) or {}
            # R1: the scope lists the live source-extension contract, so the
            # label can never again lag the count (it used to hardcode the
            # JS-only list even after Kotlin joined the graph).
            _topo_exts = "/".join(source_extensions())
            print(f"# Files: {inv.get('files', 0)} (stable-topology sources only; {_topo_exts}) | internal import edges: {inv.get('internal_import_edges', 0)}")
            _to_scc = inv.get("type_only_cyclic_sccs", 0)
            _scc_note = f" (type-only SCCs: {_to_scc})" if _to_scc else ""
            print(f"# Entrypoints: {inv.get('entrypoints', 0)} | tests: {inv.get('tests', 0)} | cyclic SCCs: {inv.get('cyclic_sccs', 0)}{_scc_note}")
            print(f"# Unresolved imports: {inv.get('unresolved_imports', 0)} | external imports: {inv.get('external_imports', 0)}")
            cal_orient = orient.get("calibration")
            if isinstance(cal_orient, dict) and cal_orient.get("present"):
                print(
                    f"# Calibration: {'valid' if cal_orient.get('valid') else 'invalid'} "
                    f"(digest={cal_orient.get('digest')}, stale={cal_orient.get('stale_count', 0)})"
                )
            engine = (result.get("target_orientation") or {}).get("engine") or {}
            if engine:
                if engine.get("available"):
                    cov = engine.get("coverage", {}) or {}
                    print(f"# Engine layer: {cov.get('symbol_nodes', 0)} symbol nodes, {cov.get('symbol_edges', 0)} symbol edges (scope {cov.get('scope', 'target-grounded')})")
                else:
                    print("# Engine layer: unavailable (" + str(engine.get("reason", ""))[:120] + ")")
            print(_topology_cache_line(engine, opts.cache_mode,
                                       time.monotonic() - _started))
            print("# Next: resolve the task target inside this topology before selecting a specialized capability.")
    return code


def cmd_importers(args: List[str]) -> int:
    """Who imports this file: certain reverse edges, ambiguous labeled."""
    parser = _PlwArgumentParser(
        prog="plw importers",
        description="Reverse file edges: every file that imports FILE, "
                    "as file:line. Certain importers are resolved static "
                    "edges; ambiguous candidates (variant twins, "
                    "dynamic-import basenames) are listed separately with "
                    "their labels — liveness unproven, never merged into "
                    "the certain list.",
        epilog="Argument order: file first, root second "
               "(plw importers src/a.ts .); --root DIR always wins. "
               "The line is a heuristic evidence pointer "
               "(specifier-matched), not full precision: the edge "
               "is the fact, the line is where to verify it. "
               "Value+type importers are labeled [mixed]. "
               "An unknown file or zero importers is stated plainly. "
               "Next: plw impact for transitive downstream, "
               "plw ast callers for symbol callers.",
    )
    parser.add_argument("file", help="target file (path, suffix, or unique stem)")
    parser.add_argument("root", nargs="?", default=".", help="target repo root (default: .)")
    parser.add_argument("--root", default=None, dest="root_flag", help="explicit root; wins over positional")
    parser.add_argument("--json", action="store_true", dest="as_json", help="machine-readable envelope")
    opts = _parse_cli_args(parser, args)
    root = opts.root_flag if opts.root_flag is not None else opts.root
    result = hott_kernel.kernel_importers(root, opts.file)
    if opts.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if result.get("exists") else 3
    if result.get("error") and not result.get("exists"):
        print(f"# [PLW Importers] {opts.file}: not in graph ({result['error']})")
        for cand in result.get("candidate_targets", []) or []:
            print(f"  candidate: {cand}")
        print("# Next: plw topology for the file map, or check the path/root.")
        return 3
    root_abs = os.path.abspath(root)
    def _rel(path: str) -> str:
        try:
            rel = os.path.relpath(path, root_abs)
        except ValueError:
            return path
        return path if rel.startswith("..") else rel
    print(f"# [PLW Importers] {_rel(str(result.get('target')))}")
    importers = result.get("importers", []) or []
    if importers:
        for row in importers:
            loc = f"{_rel(row['file'])}:{row['line']}" if row.get("line") else _rel(row["file"])
            nature = row.get("import_nature")
            suffix = f"  [{nature}]" if nature and nature != "runtime" else ""
            print(f"{loc}{suffix}")
    else:
        print("# No certain importers in the static graph.")
    ambiguous = result.get("ambiguous_importers", []) or []
    if ambiguous:
        print(f"# Ambiguous candidates (liveness unproven): {len(ambiguous)}")
        for row in ambiguous:
            loc = f"{_rel(row['file'])}:{row['line']}" if row.get("line") else _rel(row["file"])
            label = row.get("resolution") or "ambiguous"
            if row.get("reason"):
                label += f"/{row['reason']}"
            print(f"  ? {loc}  [{label}]")
    return 0


def cmd_mermaid(args: List[str]) -> int:
    """Generate a multi-depth Mermaid architecture & dependency diagram (depths 1..4)."""
    parser = _PlwArgumentParser(prog="plw mermaid")
    parser.add_argument("root", nargs="?", default=".")
    parser.add_argument("focus_pos", nargs="?", default=None)
    parser.add_argument("--root", default=None, dest="root_flag")
    parser.add_argument("--depth", type=int, default=1)
    parser.add_argument("--focus", default=None)
    parser.add_argument("--target", "--file", default=None, dest="target_focus")
    parser.add_argument("--direction", default="LR")
    parser.add_argument("--max-nodes", type=int, default=24, dest="max_nodes")
    parser.add_argument("--include-tests", action="store_true", dest="include_tests")
    parser.add_argument("--out", default=None)
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    if opts.focus_pos is not None and opts.root_flag is None:
        if os.path.isdir(opts.focus_pos) and not os.path.isdir(opts.root):
            opts.root, opts.focus_pos = opts.focus_pos, opts.root
    opts.root = opts.root_flag if opts.root_flag is not None else opts.root
    opts.focus = opts.focus if opts.focus is not None else (opts.target_focus if opts.target_focus is not None else opts.focus_pos)

    result = hott_kernel.kernel_mermaid(
        opts.root,
        depth=opts.depth,
        focus=opts.focus,
        direction=opts.direction,
        max_nodes=opts.max_nodes,
        include_tests=opts.include_tests,
    )
    has_err = bool(result.get("error")) or result.get("decision") == "FOCUS_NOT_FOUND"
    code = 0 if not has_err else 3

    if opts.out and not has_err and result.get("mermaid_source"):
        try:
            out_abs = os.path.abspath(opts.out)
            os.makedirs(os.path.dirname(out_abs) or ".", exist_ok=True)
            mmd_src = str(result.get("mermaid_source") or "")
            if out_abs.lower().endswith(".md"):
                payload_text = (
                    f"# PLW Mermaid Graph (`depth={result.get('depth')}: {result.get('depth_name')}`)\n\n"
                    f"```mermaid\n{mmd_src}\n```\n"
                )
            else:
                payload_text = mmd_src + "\n"
            Path(out_abs).write_text(payload_text, encoding="utf-8")
            result["written_to"] = out_abs
        except OSError as exc:
            return _cli_error(
                f"Failed to write Mermaid output to {opts.out}: {exc}",
                "io_error",
                as_json=opts.as_json,
                rc=2,
            )

    if opts.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print("# [PLW Multi-Depth Mermaid Graph]")
        print("# Authority: static structural visualization only; read-only")
        if result.get("error"):
            print("# Error: " + str(result.get("error")))
            if result.get("message"):
                print("# Message: " + str(result.get("message")))
            return code
        print(
            f"# Depth: {result.get('depth')} ({result.get('depth_name')}) | "
            f"Direction: {result.get('direction')} | "
            f"Focus: {result.get('focus') or 'all'}"
        )
        summary = result.get("summary") or {}
        print(
            f"# Decision: {result.get('decision')} | "
            f"Rendered nodes: {summary.get('rendered_nodes', 0)} | "
            f"Rendered edges: {summary.get('rendered_edges', 0)}"
        )
        if result.get("written_to"):
            print(f"# Written to: {result.get('written_to')}")
        if result.get("decision") == "FOCUS_NOT_FOUND":
            avail = result.get("available_subsystems") or result.get("available_modules") or []
            if avail:
                print("# Available targets: " + ", ".join(str(x) for x in avail[:10]))
        mmd = result.get("mermaid_source") or ""
        if mmd:
            print("")
            print(mmd)
            print("")
        hints = result.get("next_zoom_hints") or []
        if hints:
            print("# Progressive Zoom Hints (for Humans & Coding Agents):")
            for h in hints[:6]:
                if isinstance(h, dict) and h.get("command"):
                    reason = h.get("reason") or h.get("description") or ""
                    suffix = f"  # {reason}" if reason else ""
                    print(f"#   -> {h['command']}{suffix}")
    return code
