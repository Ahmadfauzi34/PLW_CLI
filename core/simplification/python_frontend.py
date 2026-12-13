"""AST-based structural simplification frontend for Python."""
from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
from language_semantics import is_generated_or_vendored_asset

from core.simplification.common import (
    DEFAULT_IGNORES,
    _sha,
    _relative_graph_path,
    _member,
    _candidate,
)

def _canonical_python_source_snapshot(
    root: Path,
    *,
    excluded: Optional[Set[str]] = None,
) -> Tuple[Dict[str, Any], List[Tuple[str, str]]]:
    """Return Python sources from the canonical SharedGraph discovery snapshot.

    Simplification owns semantic rules, not filesystem discovery.  The graph
    builder is therefore the single source inventory/content authority.  This
    keeps the Python self-host frontend aligned with the same ownership and
    topology snapshot used by the rest of PLW and avoids a second scan/read
    path inside the simplifier.
    """
    from core.shared_graph import DEFAULT_IGNORE_DIRS as GRAPH_DEFAULT_IGNORE_DIRS
    from core.shared_graph import build_shared_graph
    try:
        from core.graph_cache import build_cached_shared_graph
    except Exception:
        build_cached_shared_graph = None

    ignored = set(GRAPH_DEFAULT_IGNORE_DIRS) | set(DEFAULT_IGNORES)
    if build_cached_shared_graph is not None:
        graph = build_cached_shared_graph(
            str(root),
            ignore_dirs=ignored,
            include_tool_source=True,
        )
    else:
        graph = build_shared_graph(
            str(root),
            ignore_dirs=ignored,
            include_tool_source=True,
        )
    file_map = graph.get("file_map", {}) or {}
    sources: List[Tuple[str, str]] = []
    for raw_path in graph.get("vertices", []) or []:
        path = str(raw_path)
        if not path.endswith(".py"):
            continue
        source = file_map.get(raw_path)
        if not isinstance(source, str):
            continue
        rel = _relative_graph_path(path, root)
        if is_generated_or_vendored_asset(rel, source):
            if excluded is not None:
                excluded.add(rel)
            continue
        sources.append((rel, source))
    sources.sort(key=lambda row: row[0])
    return graph, sources


def _without_docstring(body: List[ast.stmt]) -> List[ast.stmt]:
    if body:
        first = body[0]
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            return body[1:]
    return body


def _function_body_fingerprint(node: ast.AST) -> str:
    body = _without_docstring(list(getattr(node, "body", [])))
    normalized = ast.dump(
        ast.Module(body=body, type_ignores=[]),
        include_attributes=False,
        annotate_fields=True,
    )
    return _sha(normalized)


def _signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    return ast.unparse(node.args) if hasattr(ast, "unparse") else node.name


def _complexity_metrics(tree: ast.AST) -> Dict[str, int]:
    counters = {
        "ast_nodes": 0,
        "branches": 0,
        "loops": 0,
        "try_blocks": 0,
        "functions": 0,
        "classes": 0,
    }
    for node in ast.walk(tree):
        counters["ast_nodes"] += 1
        if isinstance(node, (ast.If, ast.IfExp, ast.Match)):
            counters["branches"] += 1
        elif isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
            counters["loops"] += 1
        elif isinstance(node, ast.Try):
            counters["try_blocks"] += 1
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            counters["functions"] += 1
        elif isinstance(node, ast.ClassDef):
            counters["classes"] += 1
    return counters


def _pure_local_constant_condition(node: ast.AST) -> bool:
    """Return True only for conservative side-effect-free branch predicates.

    V1 intentionally accepts only local-name comparisons against literal
    constants/containers.  Removing such a condition cannot suppress a call,
    attribute access, subscription, or user-defined coercion performed by the
    predicate itself.
    """
    if not isinstance(node, ast.Compare) or len(node.ops) != 1 or len(node.comparators) != 1:
        return False
    if not isinstance(node.left, ast.Name):
        return False
    right = node.comparators[0]
    if isinstance(node.ops[0], (ast.Eq, ast.NotEq, ast.Is, ast.IsNot)):
        return isinstance(right, ast.Constant)
    if isinstance(node.ops[0], (ast.In, ast.NotIn)) and isinstance(right, (ast.Tuple, ast.List, ast.Set)):
        return all(isinstance(item, ast.Constant) for item in right.elts)
    return False


def _function_parameters(node: ast.FunctionDef | ast.AsyncFunctionDef) -> Optional[List[str]]:
    """Return simple positional parameter names or None for complex signatures.

    Forwarding-wrapper V1 intentionally excludes defaults, keyword-only
    parameters, varargs and kwargs.  This makes one-to-one argument forwarding
    mechanically checkable without reasoning about call binding semantics.
    """
    args = node.args
    if args.vararg is not None or args.kwarg is not None or args.kwonlyargs:
        return None
    if args.defaults or args.kw_defaults:
        return None
    return [arg.arg for arg in [*args.posonlyargs, *args.args]]


def _direct_forward_call_witness(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    body: List[ast.stmt],
) -> Optional[Dict[str, Any]]:
    """Return a mechanical witness for a pure direct forwarding wrapper.

    V1 accepts exactly one `return callee(p1, ..., pn)` statement where the
    callee is a direct Name and every simple positional parameter is forwarded
    once, in order, without constants, transformations or keyword injection.
    """
    params = _function_parameters(fn)
    if params is None or len(body) != 1:
        return None
    stmt = body[0]
    if not isinstance(stmt, ast.Return) or not isinstance(stmt.value, ast.Call):
        return None
    call = stmt.value
    if not isinstance(call.func, ast.Name) or call.func.id == fn.name:
        return None
    if call.keywords or len(call.args) != len(params):
        return None
    forwarded: List[str] = []
    for expected, arg in zip(params, call.args):
        if not isinstance(arg, ast.Name) or arg.id != expected:
            return None
        forwarded.append(arg.id)
    return {
        "callee": call.func.id,
        "parameters": params,
        "forwarded_arguments": forwarded,
        "argument_forwarding_exact": True,
        "call_transformations_present": False,
    }


def _forwarding_wrapper_candidates(*, trees: List[Tuple[str, ast.AST]]) -> List[Dict[str, Any]]:
    """Find mechanically witnessed direct forwarding wrappers.

    Private wrappers can be simplification candidates when their proof surface
    is local.  Public wrappers are surfaced as structural debt but are deferred
    because the callable name itself may be a compatibility/API contract.
    """
    candidates: List[Dict[str, Any]] = []
    for rel, tree in trees:
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            body = _without_docstring(list(fn.body))
            witness = _direct_forward_call_witness(fn, body)
            if witness is None:
                continue
            start = int(fn.lineno)
            end = int(getattr(fn, "end_lineno", fn.lineno))
            private = fn.name.startswith("_")
            witness_payload = {
                "file": rel,
                "function": fn.name,
                "callee": witness["callee"],
                "parameters": witness["parameters"],
                "private": private,
            }
            candidates.append(_candidate(
                identity=witness_payload, kind="direct_forwarding_wrapper", files=[rel], names=[fn.name],
                members=[_member(rel, fn.name, start, end, private=private)], estimated_loc=max(1, end - start + 1),
                witness={"type": "direct_parameter_forwarding_wrapper", **witness, "wrapper_private": private,
                         "public_surface_contract_risk": not private, "authority": "syntactic_local_forwarding_witness_only"},
                proof_rule="remove only after all local wrapper call sites are redirected to the witnessed callee",
                validation=["preserve public callable surface; public wrappers defer by default",
                            "re-run affected context/kernel fixtures", "re-run kernel CLI/integration smoke",
                            "compare against stable reference contract"],
            ))
    return candidates


def _sequence_control_transfer_free(statements: List[ast.stmt]) -> bool:
    """Conservative witness for helper-extractable direct statement sequences.

    V1 permits ordinary assignments and nested local loops/branches, but rejects
    control transfer, scope mutation, async suspension, imports and nested
    definitions.  This proves only that the repeated block has the same AST and
    no obvious non-local control transfer; helper extraction still requires
    regression/reference validation because the call frame changes.
    """
    banned = (
        ast.Return, ast.Raise, ast.Break, ast.Continue,
        ast.Yield, ast.YieldFrom, ast.Await,
        ast.Global, ast.Nonlocal,
        ast.Import, ast.ImportFrom,
        ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef,
    )
    return not any(isinstance(node, banned) for stmt in statements for node in ast.walk(stmt))


def _sequence_name_flow(statements: List[ast.stmt]) -> Dict[str, List[str]]:
    loaded: set[str] = set()
    stored: set[str] = set()
    for stmt in statements:
        for node in ast.walk(stmt):
            if isinstance(node, ast.Name):
                if isinstance(node.ctx, ast.Load):
                    loaded.add(node.id)
                elif isinstance(node.ctx, (ast.Store, ast.Del)):
                    stored.add(node.id)
    return {
        "loaded_names": sorted(loaded),
        "assigned_names": sorted(stored),
        "external_name_candidates": sorted(loaded - stored),
    }


def _direct_body_sequence_windows(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    *,
    min_statements: int = 3,
    max_statements: int = 8,
) -> List[Dict[str, Any]]:
    body = _without_docstring(list(fn.body))
    rows: List[Dict[str, Any]] = []
    max_len = min(max_statements, len(body))
    for length in range(max_len, min_statements - 1, -1):
        for offset in range(0, len(body) - length + 1):
            statements = body[offset:offset + length]
            if not _sequence_control_transfer_free(statements):
                continue
            normalized = ast.dump(
                ast.Module(body=statements, type_ignores=[]),
                include_attributes=False,
                annotate_fields=True,
            )
            start = int(statements[0].lineno)
            end = int(getattr(statements[-1], "end_lineno", statements[-1].lineno))
            rows.append({
                "function": fn.name,
                "function_private": fn.name.startswith("_"),
                "offset": offset,
                "statement_count": length,
                "line_start": start,
                "line_end": end,
                "loc_span": end - start + 1,
                "normalized_ast": normalized,
                "sequence_fingerprint": _sha(normalized),
                "name_flow": _sequence_name_flow(statements),
            })
    return rows


def _repeated_statement_sequence_candidates(*, trees: List[Tuple[str, ast.AST]]) -> List[Dict[str, Any]]:
    """Find exact direct-body statement sequences repeated across functions in one owner.

    The detector is intentionally owner-local.  It never proposes cross-file
    extraction, and it does not claim helper extraction is behaviorally
    equivalent merely because statement ASTs match.
    """
    candidates: List[Dict[str, Any]] = []
    for rel, tree in trees:
        top_level_functions = [
            node for node in getattr(tree, "body", [])
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        grouped: Dict[str, List[Dict[str, Any]]] = {}
        for fn in top_level_functions:
            for row in _direct_body_sequence_windows(fn):
                grouped.setdefault(row["sequence_fingerprint"], []).append(row)

        raw: List[Dict[str, Any]] = []
        for fingerprint, occurrences in grouped.items():
            distinct_functions = sorted({row["function"] for row in occurrences})
            if len(distinct_functions) < 2:
                continue
            # One occurrence per function is sufficient for V1 and avoids
            # inflating support when a function repeats the same sequence twice.
            chosen: List[Dict[str, Any]] = []
            seen_functions: set[str] = set()
            for row in sorted(occurrences, key=lambda r: (r["function"], r["line_start"])):
                if row["function"] in seen_functions:
                    continue
                seen_functions.add(row["function"])
                chosen.append(row)
            if len(chosen) < 2:
                continue
            statement_count = int(chosen[0]["statement_count"])
            min_span = min(int(row["loc_span"]) for row in chosen)
            repeated_span_total = sum(int(row["loc_span"]) for row in chosen)
            estimated_helper_loc = min_span + 2  # def/signature + conservative return/packing allowance
            estimated_callsite_loc = len(chosen)
            estimated_net_reduction = max(
                0,
                repeated_span_total - estimated_helper_loc - estimated_callsite_loc,
            )
            name_flow = chosen[0]["name_flow"]
            witness_payload = {
                "file": rel,
                "functions": sorted(row["function"] for row in chosen),
                "sequence_fingerprint": fingerprint,
                "statement_count": statement_count,
            }
            raw.append(_candidate(
                identity=witness_payload, kind="repeated_direct_statement_sequence", files=[rel],
                names=sorted(row["function"] for row in chosen),
                members=[_member(rel, row["function"], row["line_start"], row["line_end"],
                                 private=row["function_private"]) for row in chosen],
                estimated_loc=estimated_net_reduction,
                witness={"type": "same_owner_exact_direct_statement_sequence", "same_owner_file": True,
                         "direct_function_body_only": True, "repeated_sequence_ast_identical": True,
                         "control_transfer_free_under_v1": True, "statement_count": statement_count,
                         "occurrence_count": len(chosen), "sequence_fingerprint": fingerprint,
                         "repeated_span_total_loc": repeated_span_total, "estimated_helper_loc": estimated_helper_loc,
                         "estimated_callsite_loc": estimated_callsite_loc,
                         "estimated_net_loc_reduction": estimated_net_reduction,
                         "estimate_is_structural_not_codegen": True, **name_flow,
                         "helper_extraction_changes_call_frame": True,
                         "authority": "syntactic_repeated_sequence_witness_only"},
                proof_rule="extract only to a private same-owner helper with explicit inputs/outputs and preserve every occurrence",
                validation=["preserve public function signatures", "preserve occurrence count and execution order",
                            "re-run affected domain fixtures", "re-run kernel CLI/integration smoke",
                            "compare against stable reference contract"],
            ))

        # Keep maximal representatives.  Sub-windows with the same occurrence
        # function set and wholly-contained source ranges add noise but no new
        # simplification information.
        raw.sort(key=lambda row: (-int(row["semantic_witness"]["statement_count"]), -int(row["member_count"]), row["candidate_id"]))
        accepted: List[Dict[str, Any]] = []
        for row in raw:
            functions = tuple(row["names"])
            contained = False
            for previous in accepted:
                if tuple(previous["names"]) != functions:
                    continue
                previous_by_name = {m["name"]: m for m in previous["members"]}
                if all(
                    previous_by_name[m["name"]]["line_start"] <= m["line_start"]
                    and previous_by_name[m["name"]]["line_end"] >= m["line_end"]
                    for m in row["members"]
                ):
                    contained = True
                    break
            if not contained:
                accepted.append(row)
        candidates.extend(accepted)
    return candidates


def _iter_statement_blocks(node: ast.AST) -> Iterable[List[ast.stmt]]:
    """Yield statement lists inside one function without crossing nested scopes."""
    for field_name, value in ast.iter_fields(node):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)) and field_name != "body":
            continue
        if isinstance(value, list) and value and all(isinstance(item, ast.stmt) for item in value):
            yield value
            for item in value:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    continue
                yield from _iter_statement_blocks(item)
        elif isinstance(value, ast.AST):
            if isinstance(value, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                continue
            yield from _iter_statement_blocks(value)


def _terminal_temporary_candidates(*, trees: List[Tuple[str, ast.AST]]) -> List[Dict[str, Any]]:
    """Find adjacent ``name = expr; return name`` inside one function/block.

    The witness is intentionally syntactic.  It proves that no Python statement
    occurs between assignment and return and that the assigned local is returned
    unchanged.  It does not claim debug/trace line-event equivalence, so every
    patch still needs regression/reference validation.
    """
    candidates: List[Dict[str, Any]] = []
    for rel, tree in trees:
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for block in _iter_statement_blocks(fn):
                for assign, ret in zip(block, block[1:]):
                    if isinstance(assign, ast.Assign) and len(assign.targets) == 1:
                        target = assign.targets[0]
                        rhs_node = assign.value
                        annotated_assign = False
                    elif (
                        isinstance(assign, ast.AnnAssign)
                        and assign.simple == 1
                        and assign.value is not None
                    ):
                        target = assign.target
                        rhs_node = assign.value
                        annotated_assign = True
                    else:
                        continue
                    if not isinstance(target, ast.Name):
                        continue
                    if not isinstance(ret, ast.Return) or not isinstance(ret.value, ast.Name):
                        continue
                    if ret.value.id != target.id:
                        continue
                    start = int(assign.lineno)
                    end = int(getattr(ret, "end_lineno", ret.lineno))
                    payload = {
                        "file": rel,
                        "function": fn.name,
                        "local": target.id,
                        "assign_line": start,
                        "return_line": int(ret.lineno),
                    }
                    candidates.append(_candidate(
                        identity=payload, kind="terminal_temporary_inline", files=[rel], names=[fn.name],
                        members=[_member(rel, fn.name, start, end)], estimated_loc=1,
                        witness={"type": "adjacent_terminal_local_assignment_return", "same_function": True,
                                 "same_statement_block": True, "adjacent_statements": True, "single_name_assignment": True,
                                 "returned_name_matches_assignment": True, "local_name": target.id,
                                 "annotated_assignment": annotated_assign,
                                 "rhs_ast": ast.dump(rhs_node, include_attributes=False),
                                 "debug_line_event_equivalence_not_claimed": True,
                                 "authority": "syntactic_terminal_temporary_witness_only"},
                        proof_rule="inline only when assignment/return stay adjacent and stable behavior tests remain equivalent",
                        validation=["preserve expression evaluation order and exception behavior", "re-run affected domain fixtures",
                                    "re-run stable critical fixtures", "re-run kernel CLI/integration smoke"],
                    ))
    return candidates


def _literal_dict_keys(node: ast.AST) -> Optional[List[str]]:
    if not isinstance(node, ast.Dict) or not node.keys:
        return None
    keys: List[str] = []
    for key in node.keys:
        if not isinstance(key, ast.Constant) or not isinstance(key.value, str):
            return None
        keys.append(key.value)
    return keys


def _parallel_payload_candidates(*, trees: List[Tuple[str, ast.AST]]) -> List[Dict[str, Any]]:
    """Find owner-local guard/terminal dict returns with the same key contract.

    V1 is deliberately narrow: the guard must be a direct-body ``if`` without
    ``else`` whose last statement returns a literal-key dict, and the same
    function must end with another literal-key dict return using the exact same
    ordered key contract.  This witnesses duplicated payload construction only;
    normalization still needs regression proof because value evaluation order and
    early-return behavior must be preserved explicitly by the refactor.
    """
    candidates: List[Dict[str, Any]] = []
    for rel, tree in trees:
        for fn in getattr(tree, 'body', []):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            body = _without_docstring(list(fn.body))
            if len(body) < 2 or not isinstance(body[-1], ast.Return):
                continue
            terminal = body[-1]
            terminal_keys = _literal_dict_keys(terminal.value)
            if terminal_keys is None or len(terminal_keys) < 4:
                continue
            for offset, stmt in enumerate(body[:-1]):
                if not isinstance(stmt, ast.If) or stmt.orelse or not stmt.body:
                    continue
                guard_return = stmt.body[-1]
                if not isinstance(guard_return, ast.Return):
                    continue
                guard_keys = _literal_dict_keys(guard_return.value)
                if guard_keys != terminal_keys:
                    continue
                # The remaining direct-body statements are part of the non-guard
                # path.  We only surface the shape; we do not claim moving values
                # across the guard is safe.
                key_count = len(terminal_keys)
                guard_start = int(guard_return.lineno)
                guard_end = int(getattr(guard_return, 'end_lineno', guard_return.lineno))
                terminal_start = int(terminal.lineno)
                terminal_end = int(getattr(terminal, 'end_lineno', terminal.lineno))
                duplicate_payload_span = (guard_end - guard_start + 1) + (terminal_end - terminal_start + 1)
                estimated_net = max(1, min(key_count, duplicate_payload_span // 2))
                test_text = ast.unparse(stmt.test) if hasattr(ast, 'unparse') else '<guard>'
                payload = {
                    'file': rel,
                    'function': fn.name,
                    'keys': terminal_keys,
                    'guard_line': int(stmt.lineno),
                    'terminal_line': terminal_start,
                }
                candidates.append(_candidate(
                    identity=payload, kind='parallel_payload_return_normalization', files=[rel], names=[fn.name],
                    members=[_member(rel, fn.name, int(stmt.lineno), terminal_end)], estimated_loc=estimated_net,
                    witness={'type': 'same_literal_key_payload_guard_and_terminal_return', 'same_owner_file': True,
                             'same_function': True, 'guard_has_no_else': True, 'guard_condition': test_text,
                             'literal_key_contract_identical': True, 'ordered_keys': terminal_keys, 'key_count': key_count,
                             'value_expressions_may_differ': True, 'early_return_semantics_must_be_preserved': True,
                             'evaluation_order_equivalence_not_proven': True,
                             'authority': 'syntactic_payload_contract_witness_only'},
                    proof_rule='normalize payload construction only if guard evaluation, lazy branch-only work, key order, values, and return shape remain equivalent',
                    validation=['preserve exact ordered output keys', 'preserve guard-only/terminal-only side effects and I/O',
                                're-run affected domain cache/integrity fixtures', 'compare against stable reference contract'],
                ))
    return candidates


def _semantic_control_flow_candidates(
    *,
    trees: List[Tuple[str, ast.AST]],
) -> List[Dict[str, Any]]:
    """Find mechanically witnessed local control-flow simplifications.

    These are stronger than generic complexity heuristics: a candidate is only
    emitted when the branch condition is side-effect-free under the narrow V1
    predicate and the branch body is AST-identical to its fallback body.
    Even then, the analyzer proposes a candidate; regression/reference proof is
    still required before accepting a patch.
    """
    candidates: List[Dict[str, Any]] = []
    for rel, tree in trees:
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(fn):
                if not isinstance(node, ast.If) or not node.body or not node.orelse:
                    continue
                # `elif` is represented as a single nested If in orelse; the
                # candidate here intentionally targets a final branch whose
                # fallback performs exactly the same work.
                if len(node.orelse) == 1 and isinstance(node.orelse[0], ast.If):
                    continue
                if not _pure_local_constant_condition(node.test):
                    continue
                body_dump = ast.dump(ast.Module(body=node.body, type_ignores=[]), include_attributes=False)
                else_dump = ast.dump(ast.Module(body=node.orelse, type_ignores=[]), include_attributes=False)
                if body_dump != else_dump:
                    continue
                start = int(node.lineno)
                end = int(getattr(node, 'end_lineno', node.lineno))
                body_start = int(getattr(node.body[0], 'lineno', start + 1))
                else_start = int(getattr(node.orelse[0], 'lineno', end))
                # Removing the condition branch preserves the fallback copy;
                # count only source lines that disappear, never the survivor.
                body_end = int(getattr(node.body[-1], 'end_lineno', body_start))
                removed_loc = max(1, body_end - start + 1)
                test_text = ast.unparse(node.test) if hasattr(ast, 'unparse') else '<pure-local-compare>'
                witness_payload = {
                    'file': rel,
                    'function': fn.name,
                    'line_start': start,
                    'line_end': end,
                    'test': test_text,
                    'body': body_dump,
                }
                candidates.append(_candidate(
                    identity=witness_payload, kind='redundant_branch_identical_body', files=[rel], names=[fn.name],
                    members=[_member(rel, fn.name, start, end)], estimated_loc=removed_loc,
                    witness={'type': 'identical_branch_body_with_pure_local_condition', 'condition': test_text,
                             'condition_side_effect_free_under_v1': True, 'branch_body_ast_identical': True,
                             'witness_sha256': _sha(body_dump + '\n' + test_text),
                             'authority': 'syntactic_local_equivalence_witness_only'},
                    proof_rule='remove redundant branch only when the surviving fallback body remains identical',
                    validation=['preserve function public signature', 're-run claim-obligation fixtures',
                                're-run kernel CLI/integration smoke', 'compare against stable reference contract'],
                ))
    return candidates
