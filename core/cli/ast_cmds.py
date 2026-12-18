"""Tree-sitter / codesearch-go AST CLI command handler and positional argument resolver."""

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List

from core.cli.common import _PlwArgumentParser, _parse_cli_args


def _resolve_ast_positionals(operation, pos1, pos2, flag_root):
    """Resolve `plw ast` positionals to (root, query, error).

    Two positionals always mean root-first: `plw ast callers <root>
    <query>`. A single positional is the query (root is the current
    directory) unless it names an existing directory, in which case it
    is the root and the query is missing. `--root DIR` is the
    always-explicit form and wins over any positional. `doctor` and
    `index` keep the legacy order — their first positional is always
    the root.
    """
    if flag_root is not None:
        # D3: --root wins over positionals (B1 rule, unified). Two
        # positionals: the first (positional root) is ignored, the
        # second is the query (or the index status word).
        root = Path(flag_root).expanduser().resolve()
        return root, pos2 if pos2 is not None else pos1, None
    if operation == "index" and pos1 in ("status", "warm", "clean"):
        root = (
            Path(pos2).expanduser().resolve()
            if pos2 is not None else Path(".").resolve()
        )
        return root, pos1, None
    if operation in ("doctor", "index"):
        root = (
            Path(pos1).expanduser().resolve()
            if pos1 is not None else Path(".").resolve()
        )
        return root, pos2, None
    if pos2 is not None:
        # Two positionals: legacy root-first, unchanged.
        return Path(pos1).expanduser().resolve(), pos2, None
    if pos1 is not None and Path(pos1).expanduser().is_dir():
        return Path(pos1).expanduser().resolve(), None, None
    return Path(".").resolve(), pos1, None


def cmd_ast(args: List[str]) -> int:
    """Tree-sitter structural queries via the codesearch-go engine.

    Read-only discovery over the target root: where a symbol is
    defined, who calls it, what it relates to, or a ranked search.
    The engine is an external binary (explicit --binary, CODESEARCH_BIN,
    or PATH) supplied by the agent harness; a missing or incompatible
    engine fails closed with exit 3 and an error envelope.  Callers are
    name-based leads, not type-resolved proof: read the cited file
    before claiming a call.  `plw ast index <root> status|warm|clean`
    reports, builds, or deletes the engine's gob index for that root
    (G9); the index lives under PLW's cache root unless --cache-dir
    or CODESEARCH_CACHE_DIR says otherwise.

    Argument order: two positionals are always root-first (root, then
    query); a single positional is the query unless it names a
    directory, in which case it is the root; --root DIR is always
    explicit.
    """
    parser = _PlwArgumentParser(
        prog="plw ast",
        description="Symbol questions via the tree-sitter engine: defs (where "
                    "defined), callers (who calls it), affected (transitive "
                    "callers — what a change reaches), path (shortest call "
                    "chain A -> B), related, search. Callers "
                    "are name-based leads, not proof — read the cited file "
                    "before claiming a call. Missing engine fails closed (exit 3).",
        epilog="Argument order: two positionals are always root-first (root, then "
               "query); a single positional is the query unless it names a "
               "directory, in which case it is the root; --root DIR is always "
               "explicit. Examples: plw ast defs . Greet --json; "
               "plw ast callers . Greet --json; plw ast doctor . --json. "
               "Callers answers carry a graph_miss cross-check (on by "
               "default; --no-graph-miss opts out and the answer "
               "declares it disabled): name occurrences (engine search) "
               "no call row covers, labeled unverified candidates with "
               "cap, per-kind counts, and method stated; generic names "
               "are skipped with the reason declared. "
               "definition_occurrences_excluded counts only occurrences "
               "the common definition pattern detected, not every "
               "definition. Affected walks callers transitively "
               "(--depth N, default 2, max 10 — pass --depth "
               "explicitly to walk deeper; --limit caps nodes, "
               "default 200): every edge is labeled resolution "
               "single_definition/qualified/name_only "
               "(single_definition = exactly one definition "
               "visible, not proof the call points at that "
               "symbol), a node reached through a qualified "
               "(receiver type unproven) or name_only edge is "
               "potential, not certain impact, and potential "
               "propagates; certain is only a node reached "
               "solely through single_definition edges; counts "
               "reconcile (one edge per node, total = certain + "
               "potential) and edges observed to an "
               "already-visited name or from an unknown caller "
               "are listed separately as observed_edges_no_node, "
               "outside the totals; generic and framework "
               "lifecycle caller names (onCreate and kin) are "
               "not expanded (declared), "
               "and inherits/implements edges are not produced by "
               "the engine for any language, so they are not claimed. "
               "Example: plw ast affected . Greet --depth 2. "
               "Path finds one shortest call chain A -> ... -> B "
               "(plw ast path <root> A B [--depth N], default depth "
               "4, max 10; --limit caps expanded nodes, default "
               "200): direction is caller -> callee, walked "
               "backwards from B over callers; cost is two batch "
               "scans per BFS level (--callers plus --defs), so "
               "the default depth 4 runs up to 8 batch scans and "
               "each extra --depth level adds 2; every edge "
               "carries the same resolution labels as affected "
               "and a path through a qualified or name_only edge "
               "is potential, not a proven chain; "
               "equal_length_alternatives counts the other "
               "distinct equal-length chains visible in the "
               "expanded frontier; if the expansion cap "
               "truncates the frontier the claim drops to "
               "shortest found within expansion cap; no path "
               "within the bounds is stated with the bounds, not "
               "proof of no relation; generic intermediate names "
               "are not expanded (declared), inherits/implements "
               "are not claimed. Example: plw ast path . Main "
               "Greet.",
    )
    parser.add_argument(
        "operation",
        choices=(
            "defs", "def", "definitions", "symbols",
            "callers", "refs", "references", "affected", "path",
            "related", "search", "doctor", "index",
            "status", "warm", "clean",
        ),
    )
    parser.add_argument("root", nargs="?", default=None)
    parser.add_argument("query", nargs="?", default=None)
    parser.add_argument("query2", nargs="?", default=None,
                        help="path only: target symbol B")
    parser.add_argument("--root", default=None, dest="root_flag")
    parser.add_argument("--file", "--target", default=None, dest="file_flag")
    parser.add_argument("--binary", default=None)
    parser.add_argument("--cache-dir", default=None)
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument(
        "--depth", type=int, default=None,
        help="affected/path only: walk depth (affected default 2, "
             "path default 4, max 10; pass explicitly to walk "
             "deeper; path costs two batch scans per level)",
    )
    parser.add_argument(
        "--no-graph-miss", action="store_true", dest="no_graph_miss",
        help="callers only: skip the graph_miss occurrence cross-check "
             "(on by default); the answer declares it disabled",
    )
    parser.add_argument("--json", action="store_true", dest="as_json")
    opts = _parse_cli_args(parser, args)
    if opts.operation in ("status", "warm", "clean"):
        idx_mode = opts.operation
        opts.operation = "index"
        if opts.query is None:
            opts.query = idx_mode
    elif opts.operation in ("def", "definitions", "symbols"):
        opts.operation = "defs"
    elif opts.operation in ("refs", "references"):
        opts.operation = "callers"
    query_derived_from_file = False
    if opts.file_flag and opts.query is None and opts.operation in ("defs", "callers", "related", "search", "affected"):
        if opts.root is None or os.path.isdir(opts.root):
            opts.query = Path(opts.file_flag).stem
            query_derived_from_file = True
    path_target = None
    if opts.operation == "path":
        if opts.root_flag is not None:
            root = Path(opts.root_flag).expanduser().resolve()
            query, path_target = opts.root, opts.query
        elif opts.query2 is not None:
            root = Path(opts.root).expanduser().resolve()
            query, path_target = opts.query, opts.query2
        else:
            parser.error(
                "plw ast path requires <root> <A> <B> — or "
                "--root DIR <A> <B>; direction is A calls ... B")
        resolve_error = None
        if not query or not path_target:
            parser.error(
                "plw ast path requires <root> <A> <B> — or "
                "--root DIR <A> <B>; direction is A calls ... B")
    else:
        root, query, resolve_error = _resolve_ast_positionals(
            opts.operation, opts.root, opts.query, opts.root_flag,
        )
    if resolve_error:
        parser.error(resolve_error)
    try:
        from core.codesearch_engine import (
            DEFAULT_TIMEOUT_S,
            discover_codesearch,
            doctor_envelope,
            error_envelope,
            run_batch_query,
            run_affected,
            run_path,
            run_index_command,
            run_query,
            EngineError,
        )
    except Exception as exc:  # engine module must never take the CLI down
        result: Dict[str, Any] = error_envelope(
            opts.operation, str(root), query or "",
            f"codesearch engine module unavailable: {exc}",
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 3
    timeout_s = opts.timeout if opts.timeout is not None else DEFAULT_TIMEOUT_S
    try:
        if opts.operation == "doctor":
            result = doctor_envelope(root, opts.binary, opts.cache_dir)
        elif opts.operation == "index":
            if (query or "") not in ("status", "warm", "clean"):
                parser.error("plw ast index requires status|warm|clean")
            binary, discovered_via = discover_codesearch(opts.binary)
            result = run_index_command(
                query, root, binary, discovered_via,
                timeout_s, opts.cache_dir,
            )
        else:
            if not query:
                parser.error(
                    "plw ast defs|callers|affected|related|search requires <query> — "
                    "write the query alone (root is the current directory), "
                    "write the root first then the query, or use --root DIR"
                )
            binary, discovered_via = discover_codesearch(opts.binary)
            if opts.operation == "affected":
                from core.codesearch_engine import AFFECTED_DEFAULT_DEPTH
                result = run_affected(
                    root, query, binary, discovered_via, timeout_s,
                    depth=(opts.depth if opts.depth is not None
                           else AFFECTED_DEFAULT_DEPTH),
                    limit=opts.limit, cache_dir=opts.cache_dir,
                )
            elif opts.operation == "path":
                from core.codesearch_engine import PATH_DEFAULT_DEPTH
                result = run_path(
                    root, query, path_target, binary, discovered_via,
                    timeout_s,
                    depth=(opts.depth if opts.depth is not None
                           else PATH_DEFAULT_DEPTH),
                    limit=opts.limit, cache_dir=opts.cache_dir,
                )
            # graph_miss opt-in lives here and only here: the ast
            # callers answer surface pays the per-name cross-check
            # (unless --no-graph-miss); run_query/run_batch_query
            # default it off so internal consumers never pay per symbol.
            # G8: a comma-separated query answers all names in one scan.
            names = [n.strip() for n in query.split(",") if n.strip()] \
                if opts.operation in ("defs", "callers", "related") else []
            if opts.operation in ("affected", "path"):
                pass  # result already computed above
            elif len(names) > 1:
                result = run_batch_query(
                    opts.operation, root, names,
                    binary, discovered_via, timeout_s,
                    opts.cache_dir, opts.limit,
                    graph_miss=(opts.operation == "callers"
                           and not opts.no_graph_miss),
                )
            else:
                result = run_query(
                    opts.operation, root, query,
                    binary, discovered_via, timeout_s, opts.limit,
                    opts.cache_dir,
                    graph_miss=(opts.operation == "callers"
                           and not opts.no_graph_miss),
                )
    except EngineError as exc:
        result = error_envelope(opts.operation, str(root), query or "", str(exc))
    if opts.file_flag and not query_derived_from_file and result.get("ok") and opts.operation in ("defs", "callers", "related", "search"):
        f_flt = str(opts.file_flag).strip().replace("\\", "/").strip("/")
        f_l = f_flt.lower()
        has_sep_or_ext = ("/" in f_l) or (os.path.splitext(os.path.basename(f_l))[1] != "")
        f_collapsed = re.sub(r"[._-]+", "", os.path.splitext(os.path.basename(f_l))[0])

        def _row_matches_strict(row: Any) -> bool:
            if not isinstance(row, dict):
                return False
            rp = str(row.get("path") or "").replace("\\", "/").strip().lstrip("./")
            if not rp:
                return False
            rp_l = rp.lower()
            if has_sep_or_ext:
                if rp_l == f_l or rp_l.endswith("/" + f_l) or rp_l.startswith(f_l + "/") or ("/" + f_l + "/") in ("/" + rp_l + "/"):
                    return True
                if os.path.splitext(os.path.basename(f_l))[1] == "":
                    rp_no_ext = os.path.splitext(rp_l)[0]
                    if rp_no_ext == f_l or rp_no_ext.endswith("/" + f_l):
                        return True
                return False
            stem_l = os.path.splitext(os.path.basename(rp_l))[0]
            if stem_l == f_l:
                return True
            if len(f_collapsed) >= 4 and re.sub(r"[._-]+", "", stem_l) == f_collapsed:
                return True
            return False

        def _row_matches_segment(row: Any) -> bool:
            if not isinstance(row, dict):
                return False
            rp = str(row.get("path") or "").replace("\\", "/").strip().lstrip("./")
            if not rp:
                return False
            rp_l = rp.lower()
            return ("/" + f_l + "/") in ("/" + rp_l + "/") or f_l in os.path.basename(rp_l)

        def _filter_ast_list(rows: List[Any]) -> List[Any]:
            strict = [r for r in rows if _row_matches_strict(r)]
            if strict or has_sep_or_ext:
                return strict
            return [r for r in rows if _row_matches_segment(r)]

        eng_res = result.get("engine_result")
        total_filtered = 0
        if isinstance(eng_res, dict):
            for rk in ("hits", "calls", "related"):
                if isinstance(eng_res.get(rk), list):
                    eng_res[rk] = _filter_ast_list(eng_res[rk])
                    total_filtered = len(eng_res[rk])
        grouped_map = result.get("grouped")
        if isinstance(grouped_map, dict):
            total_filtered = 0
            for gk in list(grouped_map.keys()):
                if isinstance(grouped_map[gk], list):
                    grouped_map[gk] = _filter_ast_list(grouped_map[gk])
                    total_filtered += len(grouped_map[gk])
        if isinstance(result.get("summary"), dict):
            result["summary"]["total"] = total_filtered
            if "shown" in result["summary"]:
                result["summary"]["shown"] = total_filtered
        result["file_filter"] = opts.file_flag
    if opts.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        def _print_row(row):
            if "snippet" in row:
                print(f"{row.get('path')}:{row.get('start')}\t{row.get('kind')}\t{row.get('snippet')}")
            elif "caller" in row:
                print(f"{row.get('path')}:{row.get('line')}\tcaller={row.get('caller')}\t{row.get('text', '').strip()}")
            else:
                print(f"{row.get('path')}:{row.get('line')}\t{row.get('kind')}\t{row.get('detail')}")
        print("# [PLW AST]")
        if not result.get("ok"):
            print("# Error: " + str(result.get("error")))
        elif result.get("mode") == "index":
            engine = result.get("engine") or {}
            status = result.get("engine_result") or {}
            print("# Operation: " + str(result.get("operation")))
            print("# Engine: " + str(engine.get("binary")) + " schema=" + str(engine.get("schema")))
            print("# Cache dir: " + str(status.get("cache_dir")))
            print("# Index: " + str(status.get("index_path")))
            print("# Exists: " + str(status.get("exists")) + " schema=" + str(status.get("schema")))
            print("# Files: " + str(status.get("files")) + " chunks=" + str(status.get("chunks")) +
                  " size_bytes=" + str(status.get("size_bytes")))
            stale = status.get("stale") or {}
            print("# Stale: changed=" + str(stale.get("changed")) + " added=" + str(stale.get("added")) +
                  " removed=" + str(stale.get("removed")))
            if status.get("removed") is not None:
                print("# Removed: " + str(status.get("removed")))
        else:
            engine = result.get("engine") or {}
            print("# Mode: " + str(result.get("mode")))
            print("# Engine: " + str(engine.get("binary")) + " schema=" + str(engine.get("schema")))
            print("# Total: " + str((result.get("summary") or {}).get("total")))
            shown = (result.get("summary") or {}).get("shown")
            if shown is not None:
                print("# Shown: " + str(shown))
            if result.get("fallback_hint"):
                print("# Hint: " + str(result.get("fallback_hint")))
            if result.get("mode") == "affected":
                eng = result.get("engine_result") or {}
                counts = eng.get("counts_by_certainty") or {}
                res = eng.get("counts_by_resolution") or {}
                print("# Depth: " + str(eng.get("depth_reached")) +
                      "/" + str(eng.get("depth_requested")) +
                      " cap=" + str(eng.get("cap")) +
                      " truncated=" + str(eng.get("truncated")) +
                      " elapsed_ms=" + str(eng.get("elapsed_ms")))
                print("# Certainty: certain=" + str(counts.get("certain")) +
                      " potential=" + str(counts.get("potential")) +
                      " (potential = reached through a qualified or "
                      "name_only edge; certain = single_definition "
                      "edges only)")
                print("# Edge resolution: single_definition=" +
                      str(res.get("single_definition")) +
                      " qualified=" + str(res.get("qualified")) +
                      " name_only=" + str(res.get("name_only")) +
                      " (one edge per node; totals reconcile)")
                if eng.get("observed_edge_count"):
                    obs = eng.get("observed_counts_by_resolution") or {}
                    print("# Observed edges without a new node: " +
                          str(eng["observed_edge_count"]) +
                          " (single_definition=" +
                          str(obs.get("single_definition")) +
                          " qualified=" + str(obs.get("qualified")) +
                          " name_only=" + str(obs.get("name_only")) +
                          "; already-visited name or unknown caller, "
                          "not counted in totals)")
                if eng.get("skipped_generic_expansion"):
                    print("# Generic/lifecycle caller names not "
                          "expanded: " +
                          ", ".join(eng["skipped_generic_expansion"]))
                if eng.get("unknown_caller_sites"):
                    print("# Unknown-caller sites (terminal): " +
                          str(eng["unknown_caller_sites"]))
                print("# Edge kinds: calls only; inherits/implements "
                      "not produced by the engine, not claimed")
                for node in eng.get("nodes") or []:
                    print(f"{node.get('path')}:{node.get('line')}\t"
                          f"depth={node.get('depth')}\t"
                          f"{node.get('symbol')} -> {node.get('via')}\t"
                          f"[{node.get('resolution')}]"
                          + (" [potential]" if node.get("certainty") == "potential" else ""))
            if result.get("mode") == "path":
                eng = result.get("engine_result") or {}
                res = eng.get("counts_by_resolution") or {}
                print("# Direction: " + str(eng.get("direction")))
                print("# Depth: " + str(eng.get("depth_reached")) +
                      "/" + str(eng.get("depth_requested")) +
                      " expanded=" + str(eng.get("expanded_nodes")) +
                      " cap=" + str(eng.get("cap")) +
                      " truncated=" + str(eng.get("truncated")) +
                      " elapsed_ms=" + str(eng.get("elapsed_ms")))
                print("# Status: " + str(
                    eng.get("status") or "").replace("_", " "))
                if eng.get("found"):
                    print("# Path (" + str(eng.get("certainty")) +
                          ", length " + str(eng.get("path_length")) +
                          ", equal-length alternatives visible: " +
                          str(eng.get("equal_length_alternatives")) +
                          "): " + " -> ".join(eng.get("path") or []))
                else:
                    print("# Path: none within the stated bounds "
                          "(not proof of no relation)")
                print("# Edge resolution: single_definition=" +
                      str(res.get("single_definition")) +
                      " qualified=" + str(res.get("qualified")) +
                      " name_only=" + str(res.get("name_only")))
                if eng.get("skipped_generic_expansion"):
                    print("# Generic names not expanded: " +
                          ", ".join(eng["skipped_generic_expansion"]))
                print("# Edge kinds: calls only; inherits/implements "
                      "not produced by the engine, not claimed")
                for edge in eng.get("edges") or []:
                    print(f"{edge.get('path')}:{edge.get('line')}\t"
                          f"{edge.get('from')} -> {edge.get('to')}\t"
                          f"[{edge.get('resolution')}]")
            grouped = result.get("grouped")
            if isinstance(grouped, dict):
                print("# Batch: " + str(result.get("batch_mode")) +
                      " (" + str(len(grouped)) + " symbols)")
                for name in grouped:
                    print("# " + str(name) + ":")
                    for row in grouped[name]:
                        _print_row(row)
            else:
                rows = ((result.get("engine_result") or {}).get("hits")
                        or (result.get("engine_result") or {}).get("calls")
                        or (result.get("engine_result") or {}).get("related") or [])
                for row in rows:
                    _print_row(row)
            graph_miss = result.get("graph_miss")
            if isinstance(graph_miss, dict):
                for name, entry in (graph_miss.get("by_name") or {}).items():
                    if entry.get("status") == "disabled":
                        print(f"# Graph-miss cross-check disabled for {name} "
                              "(--no-graph-miss; occurrences not checked)")
                    elif entry.get("status") == "skipped":
                        print(f"# Graph-miss cross-check skipped for {name}: "
                              + str(entry.get("reason")))
                    elif entry.get("status") == "unavailable":
                        print(f"# Graph-miss cross-check unavailable for {name}: "
                              + str(entry.get("error")))
                    else:
                        counts = entry.get("candidate_counts_by_kind") or {}
                        composition = ", ".join(
                            f"{kind} {counts.get(kind, 0)}"
                            for kind in ("call_shaped",
                                         "reference_shaped", "mention"))
                        print(f"# Graph-miss candidates for {name}: "
                              f"{entry.get('total_candidates')} unverified "
                              f"({composition}; shown {entry.get('shown')}, "
                              f"cap {entry.get('cap')}; occurrences no call "
                              "row covers — not edges, read the cited line)")
                        for cand in entry.get("candidates") or []:
                            print(f"{cand.get('path')}:{cand.get('line')}\t"
                                  f"[{cand.get('kind')}] {cand.get('text', '')}")
    return 0 if result.get("ok") else 3
