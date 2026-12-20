"""
SharedGraph Builder — HoTT Kernel Foundation
Schema Version: 3.0.0-kernel

Membangun SharedGraph dalam SATU discovery pass:
- Filesystem scan (1x, sebelumnya 9x)
- Import parsing (1x, sebelumnya 5x)
- Graph construction (1x, sebelumnya 4x)
- Node metadata extraction (1x)
- Boundary detection (1x)
- Type shape extraction (1x)

SharedGraph kemudian di-share ke semua analyzer. Cache layer boleh memakai
discovery manifest dan memasok snapshot file yang tervalidasi; analyzer tetap
tidak boleh scan filesystem sendiri.
"""

import copy
import os
import re
import json
import hashlib
import datetime
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from core.config_coverage import build_config_coverage as _build_config_coverage
from core.project_calibration import (
    audit_calibration_rules as _audit_calibration_rules,
    calibration_alias_rules as _calibration_alias_rules,
    filter_excluded_paths as _filter_excluded_paths,
    load_project_calibration as _load_project_calibration,
    match_entrypoint_rule as _match_entrypoint_rule,
    match_test_path_rule as _match_test_path_rule,
    repo_relative_path as _repo_relative_path,
)
from language_semantics import (
    JS_RESOLUTION_EXTENSIONS as RESOLUTION_EXTENSIONS,
    RUST_STDLIB_CRATES,
    SOURCE_EXTENSIONS,
    alias_candidates as _alias_candidates,
    android_manifest_entrypoints as _android_manifest_entrypoints,
    candidate_targets as _candidate_targets,
    classify_js_import_nature as classify_import_nature,
    has_cli_shebang as _has_cli_shebang,
    is_kotlin_test_resource_path as _is_kotlin_test_resource_path,
    is_declaration_file as _is_declaration_file,
    is_source_file as _is_source_file,
    is_tool_config_file as _is_tool_config_file,
    kotlin_aidl_fqns as _kotlin_aidl_fqns,
    kotlin_class_members as _kotlin_class_members,
    kotlin_companion_fqns as _kotlin_companion_fqns,
    kotlin_constructor_property_types as _kotlin_constructor_property_types,
    kotlin_extension_declarations as _kotlin_extension_declarations,
    kotlin_is_generated_import as _kotlin_is_generated,
    kotlin_is_internal_import as _kotlin_is_internal,
    kotlin_local_declared_types as _kotlin_local_declared_types,
    kotlin_module_candidates as _kotlin_module_candidates,
    kotlin_package_of as _kotlin_package_of,
    kotlin_same_package_declarations as _kotlin_same_package_declarations,
    kotlin_source_root as _kotlin_source_root,
    kotlin_strip_comments_and_strings as _kotlin_strip_comments_and_strings,
    kotlin_top_level_names as _kotlin_top_level_names,
    load_alias_rules as _load_alias_rules,
    non_cyclic_rust_edges,
    normalize_path as _normalize_path,
    package_json_entrypoints as _package_json_entrypoints,
    package_json_public_surface as _package_json_public_surface,
    worker_url_imports as _worker_url_imports,
    dynamic_import_basename_refs as _dynamic_import_basename_refs,
    cli_entrypoint_candidate as _cli_entrypoint_candidate,
    parse_kotlin_imports as _parse_kotlin_imports,
    parse_python_imports,
    parse_shell_references as _parse_shell_references,
    shell_entrypoint_candidate as _shell_entrypoint_candidate,
    python_parse_failed as _python_parse_failed,
    parse_rust_imports as _parse_rust_imports,
    pick_preferred_entrypoint as _pick_preferred_entrypoint,
    python_module_candidates,
    resolve_relative_import_path as _resolve_import_path,
    rust_cargo_bin_exe_refs as _rust_cargo_bin_exe_refs,
    rust_cargo_external_deps as _rust_cargo_external_deps,
    rust_cargo_package_name as _rust_cargo_package_name,
    rust_cargo_targets as _rust_cargo_targets,
    rust_has_inline_tests as _rust_has_inline_tests,
    rust_inline_modules_and_symbols as _rust_inline_modules_and_symbols,
    rust_macro_export_names as _rust_macro_export_names,
    rust_manifest_entrypoints as _rust_manifest_entrypoints,
    rust_module_path_of as _rust_module_path_of,
    rust_pub_reexports as _rust_pub_reexports,
    _rust_strip_comments_and_strings,
    rust_strip_cfg_test_and_imports as _rust_strip_cfg_test_and_imports,
    rust_top_level_names as _rust_top_level_names,
    source_extensions as _source_extensions,
    source_language,
    source_path_allowed,
    strip_js_comments as _strip_comments,
    strip_jsonc_comments as _strip_jsonc_comments,
)

SCHEMA_VERSION = "3.0.0-kernel"

BARREL_FILENAMES = ("index.ts", "index.tsx", "index.js", "index.jsx", "public-api.ts")

DEFAULT_IGNORE_DIRS = {
    "node_modules", ".git", "dist", ".angular",
    ".Jules", "coverage", ".next", "out", "fixtures_min",
    # Track 4 (K5 follow-up): "vendor" is third-party code vendored
    # into the repo (Go `go mod vendor`), not the repo's own code —
    # without it, the whole-repo topology walk swallowed 1555 vendor
    # files (11,488 symbols) and the batch defs query blew the 120s
    # timeout on a slow CPU, even though both engine binaries answer
    # the same batch identically.
    "vendor",
}

IMPORT_EXPORT_REGEX = re.compile(
    r"""(?:import\s+(?:[^"';\n]*?\bfrom\s+)?|export\s+[^"';\n]*?\bfrom\s+|import\s*\(\s*)["']([^"']+)["']"""
)
IMPORT_REGEX = IMPORT_EXPORT_REGEX

IMPORT_STATEMENT_REGEX = re.compile(
    r"""(?:(?P<stmt>(?:import|export)\s+(?:[^"';]*?\bfrom\s+)?|import\s*\(\s*))["'](?P<path>[^"']+)["']""",
    re.MULTILINE,
)


def _extract_imported_symbols(stmt: str) -> List[str]:
    stmt = re.sub(r'\b(?:import|export|from|type)\b', '', stmt)
    symbols = []
    
    named_match = re.search(r'\{([^}]+)\}', stmt)
    if named_match:
        named_str = named_match.group(1)
        for s in named_str.split(','):
            s = s.strip()
            if not s: continue
            if ' as ' in s:
                symbols.append(s.split(' as ')[1].strip())
            else:
                symbols.append(s)
        stmt = stmt.replace('{' + named_str + '}', '')
    
    stmt = stmt.strip()
    if stmt:
        for s in stmt.split(','):
            s = s.strip()
            if not s: continue
            if s.startswith('* as '):
                symbols.append(s[5:].strip())
            elif '*' not in s:
                symbols.append(s)
                
    return symbols

_SEM_IDENT_REGEX = re.compile(r"^[A-Za-z0-9_]+$")
_SEM_NEW_REGEX = re.compile(r"\bnew\s+([A-Za-z0-9_]+)\b")
_SEM_CALL_REGEX = re.compile(
    r"\b([A-Za-z0-9_]+)\s*(?:::\s*)?(?:<(?:[^<>\n{}();&]|\|(?!\|))+>\s*)?\("
)
_SEM_DEC_REGEX = re.compile(r"@([A-Za-z0-9_]+)\b")
_SEM_COLON_TYPE_REGEX = re.compile(r":\s*([A-Za-z0-9_]+)\b")
_SEM_ANGLE_TYPE_REGEX = re.compile(r"<([A-Za-z0-9_]+)>")
_SEM_MULTI_ANGLE_TYPE_REGEX = re.compile(
    r"<([A-Za-z_][A-Za-z0-9_]*(?:\s*,\s*[A-Za-z_][A-Za-z0-9_]*)+)>"
)
_SEM_UNION_TYPE_REGEX = re.compile(r"(?:\||&(?!&))\s*([A-Z][A-Za-z0-9_]*)\b")
_SEM_CAST_TYPE_REGEX = re.compile(r"\b(?:as|satisfies)\s+([A-Z][A-Za-z0-9_]*)\b")
_SEM_JSX_REGEX = re.compile(r"<([A-Za-z0-9_]+)\b")
_SEM_INH_REGEX = re.compile(r"\b(?:extends|implements)\s+([A-Za-z0-9_]+)\b")
_SEM_NS_REGEX = re.compile(r"\b([A-Za-z0-9_]+)(?:\.|::)")
_RUST_IDENT_TOKEN_REGEX = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")


def _build_semantic_usage_index(
    content: str,
) -> Tuple[Set[str], Set[str], Set[str], Set[str], Set[str], Set[str], Set[str]]:
    type_tokens = (
        set(_SEM_COLON_TYPE_REGEX.findall(content))
        | set(_SEM_ANGLE_TYPE_REGEX.findall(content))
        | set(_SEM_UNION_TYPE_REGEX.findall(content))
        | set(_SEM_CAST_TYPE_REGEX.findall(content))
    )
    for group in _SEM_MULTI_ANGLE_TYPE_REGEX.findall(content):
        for part in group.split(","):
            tok = part.strip()
            if tok:
                type_tokens.add(tok)
    return (
        set(_SEM_NEW_REGEX.findall(content)),
        set(_SEM_CALL_REGEX.findall(content)),
        set(_SEM_DEC_REGEX.findall(content)),
        type_tokens,
        set(_SEM_JSX_REGEX.findall(content)),
        set(_SEM_INH_REGEX.findall(content)),
        set(_SEM_NS_REGEX.findall(content)),
    )


def _find_semantic_usages(
    symbols: List[str],
    content: str,
    _usage_index: Optional[
        Tuple[Set[str], Set[str], Set[str], Set[str], Set[str], Set[str], Set[str]]
    ] = None,
) -> List[str]:
    if not symbols:
        return []
    s_new, s_call, s_dec, s_typ, s_jsx, s_inh, s_ns = (
        _usage_index if _usage_index is not None else _build_semantic_usage_index(content)
    )
    usages = []
    for sym in symbols:
        if not _SEM_IDENT_REGEX.match(sym):
            continue

        if sym in s_new:
            usages.append(f"instantiated({sym})")
        elif sym in s_call:
            if sym in s_dec:
                usages.append(f"decorator({sym})")
            else:
                usages.append(f"called({sym})")
        elif sym in s_typ:
            usages.append(f"typed({sym})")
        elif sym in s_jsx:
            usages.append(f"jsx_component({sym})")
        elif sym in s_inh:
            usages.append(f"inherited({sym})")
        elif sym in s_ns:
            usages.append(f"namespace_access({sym})")

    return sorted(set(usages))


def parse_imports_with_nature(content: str, file_path: str = "") -> List[Dict[str, Any]]:
    lang = source_language(file_path)
    if lang == "shell":
        return _parse_shell_references(content)
    if lang == "python":
        return parse_python_imports(content)
    if lang == "kotlin":
        items = _parse_kotlin_imports(content)
        if items:
            clean_content = _kotlin_strip_comments_and_strings(content)
            clean_body = re.sub(
                r"^[ \t]*(?:package|import)\b[^\n]*",
                "",
                clean_content,
                flags=re.MULTILINE,
            )
            usage_idx = _build_semantic_usage_index(clean_body)
            for item in items:
                item["semantic_usages"] = _find_semantic_usages(
                    item.get("symbols", []), clean_body, usage_idx
                )
        return items
    if lang == "rust":
        items = _parse_rust_imports(content)
        if items:
            clean_raw = _rust_strip_comments_and_strings(content)
            clean_prod = _rust_strip_cfg_test_and_imports(clean_raw)
            usage_idx = _build_semantic_usage_index(clean_prod)
            body_tokens = set(_RUST_IDENT_TOKEN_REGEX.findall(clean_prod))
            for item in items:
                existing = list(item.get("semantic_usages") or ())
                if item.get("rust_mod") or item.get("cfg_test"):
                    item["semantic_usages"] = sorted(set(existing))
                    continue
                syms = item.get("symbols", [])
                found = _find_semantic_usages(syms, clean_prod, usage_idx)
                if not item.get("wildcard") and any(
                    sym != "*" and sym in body_tokens for sym in syms
                ):
                    found.append("rust_body_ref")
                item["semantic_usages"] = sorted(set(existing + found))
        return items
    clean_content = _strip_comments(content)
    results: List[Dict[str, str]] = []
    usage_idx: Optional[
        Tuple[Set[str], Set[str], Set[str], Set[str], Set[str], Set[str], Set[str]]
    ] = None

    for match in IMPORT_STATEMENT_REGEX.finditer(clean_content):
        raw_path = match.group("path")
        stmt = match.group("stmt") or ""
        nature = classify_import_nature(stmt)

        symbols = _extract_imported_symbols(stmt)
        if symbols and usage_idx is None:
            usage_idx = _build_semantic_usage_index(clean_content)
        usages = _find_semantic_usages(symbols, clean_content, usage_idx) if symbols else []

        results.append(
            {
                "raw_import": raw_path,
                "import_nature": nature,
                "statement": stmt,
                "symbols": symbols,
                "semantic_usages": usages,
            }
        )

    # Worker idiom: new Worker(new URL('./x.worker', import.meta.url))
    # is a certain reference to a sibling module (extension probing
    # happens in the relative resolver, like ordinary imports).
    for specifier in _worker_url_imports(clean_content):
        results.append(
            {
                "raw_import": specifier,
                "import_nature": "runtime",
                "statement": "new URL(..., import.meta.url)",
                "symbols": [],
                "semantic_usages": [],
            }
        )

    return results

ENTRYPOINT_RULES = [
    (re.compile(r"^main\.server\.(ts|js)$"), "ssr_bootstrap", 0.95),
    (re.compile(r"^main\.(ts|js)$"), "browser_bootstrap", 0.95),
    # R1: a Rust binary crate's entry point.
    (re.compile(r"^main\.rs$"), "binary_entry", 0.90),
    (re.compile(r"^server\.(ts|js)$"), "server_http", 0.90),
    (re.compile(r"^entry\.server\.(ts|js)$"), "ssr_bootstrap", 0.90),
    (re.compile(r"^entry\.client\.(ts|js)$"), "browser_bootstrap", 0.90),
    (re.compile(r"^bootstrap\.(ts|js)$"), "app_bootstrap", 0.80),
]

TEST_FILE_REGEX = re.compile(
    r"\.(spec|test)\.(ts|tsx|js|jsx|mts|cts|mjs|cjs)$"
)

INTERFACE_REGEX = re.compile(
    r"(?:export\s+)?interface\s+(\w+)[^{]*\{([^}]*)\}",
    re.DOTALL
)

TYPE_ALIAS_REGEX = re.compile(
    r"(?:export\s+)?type\s+(\w+)\s*=\s*\{([^}]*)\}",
    re.DOTALL
)


def _is_test_file(file_path: str) -> bool:
    # K6/R1: Recognize JS/TS (`*.spec.*`/`*.test.*`), Kotlin (`*Test.kt`,
    # `*Tests.kt`, `*Spec.kt`, `src/test/`, `src/androidTest/`), Rust
    # (`tests/`, `*_test.rs`), and Python (`test_*.py`, `*_test.py`).
    if TEST_FILE_REGEX.search(file_path):
        return True
    base = os.path.basename(file_path)
    if base in ("tests.rs", "test.rs"):
        return True
    if base.endswith((
        "Test.kt", "Tests.kt", "Spec.kt", "_test.rs",
        "Test.ts", "Tests.ts", "Spec.ts", "Test.tsx", "Tests.tsx", "Spec.tsx",
        "Test.js", "Tests.js", "Spec.js", "Test.jsx", "Tests.jsx", "Spec.jsx",
        "-test.ts", "-spec.ts", "-test.tsx", "-spec.tsx",
        "-test.js", "-spec.js", "-test.jsx", "-spec.jsx",
    )):
        return True
    if base.endswith(".py") and (base.startswith("test_") or base.endswith("_test.py")):
        return True
    norm = "/" + file_path.replace("\\", "/").lstrip("/")
    if "/src/test/" in norm or "/src/androidTest/" in norm:
        return True
    # R1: Rust integration tests live under a `tests/` directory.
    return "/tests/" in norm or "/__tests__/" in norm


def _read_file(path: str) -> Optional[str]:
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read()
    except Exception:
        return None


def graph_content_signature(shared_graph: Dict[str, Any]) -> str:
    """Hash the stable semantic graph, excluding timestamp and cache metrics."""
    semantic_graph = {}
    for key, value in shared_graph.items():
        # Coverage is accounting about the scan, not semantic graph
        # content: adding a README (unsupported extension) must not
        # invalidate analyzer evidence for unchanged source.
        if key in ("scan_timestamp", "cache", "coverage"):
            continue
        if isinstance(value, dict):
            semantic_graph[key] = {
                (f"{k[0]} -> {k[1]}" if isinstance(k, tuple) else str(k)): v
                for k, v in value.items()
            }
        else:
            semantic_graph[key] = value

    encoded = json.dumps(
        semantic_graph,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    digest = hashlib.sha256(encoded)
    return f"sha256:{digest.hexdigest()}"


def _detect_entrypoint(filename: str) -> Tuple[bool, str, float]:
    base = os.path.basename(filename)
    for pattern, kind, confidence in ENTRYPOINT_RULES:
        if pattern.match(base):
            return True, kind, confidence
    return False, "none", 0.0


def _classify_node(file_path: str, content: str) -> str:
    lower_path = file_path.lower()
    if lower_path.endswith((".sh", ".bash")):
        return "ShellScript"
    if ".service." in lower_path or "@Injectable" in content:
        return "Service"
    if ".component." in lower_path or "@Component" in content:
        return "Component"
    if ".module." in lower_path or ".routes." in lower_path:
        return "Module"
    if "util" in lower_path or "helper" in lower_path:
        return "Helper"
    return "Other"


def _find_matching_brace(content: str, start_idx: int) -> int:
    """
    Menemukan indeks '}' penutup yang cocok untuk '{' pada start_idx.
    Memperhatikan string literal ('...', "...", `...`) dan escape sequence.
    Mengembalikan -1 jika kurung kurawal tidak seimbang.
    """
    depth = 0
    in_quote: Optional[str] = None
    escaped = False
    n = len(content)

    for idx in range(start_idx, n):
        c = content[idx]
        if in_quote:
            if escaped:
                escaped = False
            elif c == "\\":
                escaped = True
            elif c == in_quote:
                in_quote = None
            continue

        if c in ('"', "'", "`"):
            in_quote = c
            escaped = False
            continue

        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return idx

    return -1


def _parse_body_props(body_str: str) -> Set[str]:
    """
    Mengekstrak nama properti dari body type/interface menggunakan
    brace-matching counter untuk mendukung tipe bertingkat (nested types).
    Menghasilkan properti tingkat atas serta jalur nested (e.g. 'user', 'user.profile.id').
    """
    props: Set[str] = set()
    bi = 0
    bn = len(body_str)
    path: List[str] = []
    current_token: List[str] = []
    in_quote: Optional[str] = None
    escaped = False
    paren_depth = 0
    angle_depth = 0

    def _flush_stmt():
        nonlocal current_token
        stmt = "".join(current_token).strip()
        current_token = []
        if stmt:
            m = re.match(r"^(?:readonly\s+)?([A-Za-z0-9_$]+)\s*\??\s*[:(]", stmt)
            if m:
                pname = m.group(1)
                if pname not in ("get", "set", "new", "type", "interface", "export", "default"):
                    if path:
                        non_anon = [p for p in path if p != "_anon"]
                        if non_anon:
                            dot_prefix = ".".join(non_anon)
                            props.add(f"{dot_prefix}.{pname}")
                        else:
                            props.add(pname)
                    else:
                        props.add(pname)

    while bi < bn:
        char = body_str[bi]
        if in_quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == in_quote:
                in_quote = None
            bi += 1
            continue

        if char in ('"', "'", "`"):
            in_quote = char
            escaped = False
            bi += 1
            continue

        if char == "(":
            paren_depth += 1
        elif char == ")":
            paren_depth = max(0, paren_depth - 1)
        elif char == "<":
            angle_depth += 1
        elif char == ">":
            angle_depth = max(0, angle_depth - 1)

        # Menangani kurung kurawal pembuka bersarang (nested object property)
        if char == "{" and paren_depth == 0:
            prefix = "".join(current_token).strip()
            current_token = []
            prop_name: Optional[str] = None
            m = re.search(r"(?:readonly\s+)?([A-Za-z0-9_$]+)\s*\??\s*:\s*$", prefix)
            if m:
                prop_name = m.group(1)
            elif prefix:
                m2 = re.search(r"([A-Za-z0-9_$]+)\s*$", prefix)
                if m2:
                    prop_name = m2.group(1)

            if prop_name and prop_name not in ("get", "set", "new", "type", "interface", "export", "default"):
                path.append(prop_name)
                full = ".".join(path)
                props.add(full)
            else:
                path.append("_anon")
            bi += 1
            continue
        elif char == "}":
            _flush_stmt()
            if path:
                path.pop()
            bi += 1
            continue

        if (char in (";", "\n", ",") or bi == bn - 1) and paren_depth == 0 and angle_depth == 0:
            if bi == bn - 1 and char not in (";", "\n", ","):
                current_token.append(char)
            _flush_stmt()
            bi += 1
            continue

        current_token.append(char)
        bi += 1

    return props


def _type_shape_raw(
    content: str,
) -> Tuple[Dict[str, Set[str]], Dict[str, List[str]]]:
    """
    Ekstrak nama type/interface dan himpunan property names dengan AST & shape rigor:
    - Menangani kurung kurawal bersarang (brace-matching counter) untuk nested types
    - Menangani generic types (interface ApiResponse<T>)
    - Menangani union/intersection types (type AdminUser = User & { role: 'admin' })
    - Menangani utility types (Partial<T>, Readonly<T>, Pick<T, ...>, Omit<T, ...>)
    - Menangani pewarisan interface (interface A extends B)
    """
    if "interface" not in content and "type" not in content:
        return {}, {}
    clean = _strip_comments(content)
    n = len(clean)
    raw_shapes: Dict[str, Set[str]] = {}
    inheritance: Dict[str, List[str]] = {}

    # 1. Scan interfaces
    interface_pattern = re.compile(
        r"(?:export\s+)?(?:default\s+)?interface\s+([A-Za-z0-9_$]+)"
    )
    for match in interface_pattern.finditer(clean):
        name = match.group(1)
        cursor = match.end()
        angle_d = 0
        open_brace = -1
        header_chars: List[str] = []

        while cursor < n:
            c = clean[cursor]
            if c == "<":
                angle_d += 1
            elif c == ">":
                angle_d = max(0, angle_d - 1)
            elif c == "{" and angle_d == 0:
                open_brace = cursor
                break
            else:
                header_chars.append(c)
            cursor += 1

        if open_brace != -1:
            close_brace = _find_matching_brace(clean, open_brace)
            if close_brace != -1:
                body = clean[open_brace + 1:close_brace]
                props = _parse_body_props(body)
                raw_shapes[name] = props

                header_str = "".join(header_chars)
                ext_match = re.search(r"\bextends\s+([^{]+)", header_str)
                if ext_match:
                    parents = [
                        p.strip().split("<")[0].strip()
                        for p in ext_match.group(1).split(",")
                        if p.strip()
                    ]
                    inheritance[name] = parents

    # 2. Scan type aliases
    type_pattern = re.compile(
        r"(?:export\s+)?(?:default\s+)?type\s+([A-Za-z0-9_$]+)(?:<[^>]*>)?\s*="
    )
    for match in type_pattern.finditer(clean):
        name = match.group(1)
        rhs_start = match.end()

        cursor = rhs_start
        angle_d = 0
        paren_d = 0
        brace_d = 0
        end_idx = n
        while cursor < n:
            c = clean[cursor]
            if c == "<":
                angle_d += 1
            elif c == ">":
                angle_d = max(0, angle_d - 1)
            elif c == "(":
                paren_d += 1
            elif c == ")":
                paren_d = max(0, paren_d - 1)
            elif c == "{":
                brace_d += 1
            elif c == "}":
                brace_d = max(0, brace_d - 1)
            elif c == ";" and angle_d == 0 and paren_d == 0 and brace_d == 0:
                end_idx = cursor
                break
            cursor += 1

        rhs = clean[rhs_start:end_idx]
        props: Set[str] = set()
        parents: List[str] = []

        rc = 0
        rn = len(rhs)
        while rc < rn:
            if rhs[rc] == "{":
                g_close = _find_matching_brace(clean, rhs_start + rc)
                if g_close != -1:
                    body = clean[rhs_start + rc + 1:g_close]
                    props.update(_parse_body_props(body))
                    rc = (g_close - rhs_start) + 1
                    continue
            rc += 1

        # Utility types: Partial<User>, Readonly<User>, Required<User>, Pick<User, ...>, Omit<User, ...>
        util_match = re.finditer(
            r"\b(?:Partial|Readonly|Required|Pick|Omit)\s*<\s*([A-Za-z0-9_$]+)",
            rhs
        )
        for um in util_match:
            parents.append(um.group(1))

        # Referensi type langsung: type AdminUser = User & { ... } atau type Alias = User
        ref_match = re.finditer(
            r"(?:^|&|\||=)\s*([A-Za-z0-9_$]+)\s*(?:&|\||;|$)",
            rhs
        )
        ts_primitives = {
            "true", "false", "null", "undefined", "any", "unknown", "never",
            "string", "number", "boolean", "object", "symbol", "bigint", "void"
        }
        for rm in ref_match:
            ref_name = rm.group(1).strip()
            if ref_name and ref_name not in ts_primitives:
                parents.append(ref_name)

        raw_shapes[name] = props
        if parents:
            inheritance[name] = parents

    return raw_shapes, inheritance


def _propagate_type_shapes(
    raw_shapes: Dict[str, Set[str]],
    inheritance: Dict[str, List[str]],
    known_shapes: Optional[Dict[str, Set[str]]] = None,
) -> Dict[str, Set[str]]:
    # 3. Propagasi inheritance dan utility types
    shapes = {k: set(v) for k, v in raw_shapes.items()}
    for _ in range(5):
        changed = False
        for child, parent_list in inheritance.items():
            if child in shapes:
                for parent in parent_list:
                    if parent in shapes:
                        before_len = len(shapes[child])
                        shapes[child].update(shapes[parent])
                        if len(shapes[child]) != before_len:
                            changed = True
                    elif known_shapes and parent in known_shapes:
                        before_len = len(shapes[child])
                        shapes[child].update(known_shapes[parent])
                        if len(shapes[child]) != before_len:
                            changed = True
        if not changed:
            break

    return shapes


def _extract_type_shapes(
    content: str,
    known_shapes: Optional[Dict[str, Set[str]]] = None,
) -> Dict[str, Set[str]]:
    raw_shapes, inheritance = _type_shape_raw(content)
    return _propagate_type_shapes(raw_shapes, inheritance, known_shapes)


def derived_file_facts(content: str, path: str) -> Dict[str, Any]:
    """Pure per-file derived facts, cacheable in the graph record.

    Perf B remainder: Kotlin index facts and raw type shapes are a
    pure function of (content, path) — the same contract parse_items
    already has — so the graph cache stores them and warm builds
    skip re-deriving them. Corpus-level merging (uniqueness gates,
    known-shape propagation) still happens every build; only the
    per-file extraction is reused. JSON-serializable by construction.
    """
    raw_shapes, inheritance = _type_shape_raw(content)
    facts: Dict[str, Any] = {
        "type_shapes": {
            name: sorted(props) for name, props in raw_shapes.items()
        },
        "type_inheritance": {
            name: list(parents) for name, parents in inheritance.items()
        },
        "kotlin": None,
    }
    if path.endswith(".kt"):
        stripped = _kotlin_strip_comments_and_strings(content)
        facts["kotlin"] = {
            "package": _kotlin_package_of(content),
            "top_names": list(_kotlin_top_level_names(content)),
            "same_pkg": dict(
                _kotlin_same_package_declarations(content, _stripped=stripped)
            ),
            "extensions": [
                [recv, member, kind]
                for (recv, member), kind in _kotlin_extension_declarations(
                    content, _stripped=stripped
                ).items()
            ],
            "prop_types": {
                prop: sorted(types)
                for prop, types in _kotlin_constructor_property_types(
                    content, _stripped=stripped
                ).items()
            },
            "members": [
                [type_name, member, ret]
                for (type_name, member), ret in _kotlin_class_members(
                    content, _stripped=stripped
                ).items()
            ],
        }
    return facts


def _detect_boundaries(
    all_files: List[str],
    scan_root: str,
) -> Tuple[Dict[str, Dict], Dict[str, str]]:
    """
    Deteksi module boundaries.
    Boundary = folder dengan barrel file, atau top-level folder.
    """
    scan_root_norm = _normalize_path(scan_root)

    # Identifikasi folder dengan barrel
    barrel_folders: Dict[str, str] = {}
    for fp in all_files:
        dirname = os.path.dirname(fp)
        basename = os.path.basename(fp)
        if basename in BARREL_FILENAMES:
            barrel_folders[dirname] = fp

    # Assign setiap file ke boundary
    boundaries: Dict[str, Dict] = {}
    file_to_boundary: Dict[str, str] = {}

    for fp in all_files:
        current = os.path.dirname(fp)
        assigned = None

        while current and current.startswith(scan_root_norm):
            if current in barrel_folders:
                assigned = current
                break
            parent = os.path.dirname(current)
            if parent == current:
                break
            current = parent

        if assigned is None:
            rel = os.path.relpath(fp, scan_root_norm)
            top_folder = rel.split("/")[0] if "/" in rel else ""
            if top_folder:
                assigned = _normalize_path(os.path.join(scan_root_norm, top_folder))
            else:
                assigned = scan_root_norm

        if assigned not in boundaries:
            boundaries[assigned] = {
                "barrel": barrel_folders.get(assigned),
                "files": [],
            }

        boundaries[assigned]["files"].append(fp)
        file_to_boundary[fp] = assigned

    return boundaries, file_to_boundary


_COVERAGE_EXAMPLE_LIMIT = 10


def discover_source_files_with_coverage(
    scan_root: str = ".",
    ignore_dirs: Optional[Set[str]] = None,
    include_tool_source: bool = False,
) -> Tuple[Dict[str, Dict[str, int]], Dict[str, Any]]:
    """Discover supported source files, accounting for every candidate.

    A *candidate* (the ``files_discovered`` definition) is a file
    outside ignored and dot-prefixed directories whose name ends with
    a supported source extension. Candidates that do not enter the
    graph are accounted as excluded (declaration file, tool-source
    boundary) or failed (stat failure) instead of vanishing. Files
    with unsupported extensions are outside the candidate definition
    and counted separately, so "no findings" never silently means
    "never looked".
    """
    ignored = set(DEFAULT_IGNORE_DIRS if ignore_dirs is None else ignore_dirs)
    extensions = _source_extensions(include_python=include_tool_source)
    discovered: Dict[str, Dict[str, int]] = {}
    excluded: Dict[str, List[str]] = {}
    failed: Dict[str, List[str]] = {}
    unsupported_count = 0
    unsupported_examples: List[str] = []
    candidates = 0
    for root, dirs, files in os.walk(scan_root):
        dirs[:] = sorted(
            [
                directory
                for directory in dirs
                if directory not in ignored and not directory.startswith(".")
            ]
        )
        for filename in sorted(files):
            full_path = _normalize_path(os.path.join(root, filename))
            if not filename.endswith(extensions):
                unsupported_count += 1
                if len(unsupported_examples) < _COVERAGE_EXAMPLE_LIMIT:
                    unsupported_examples.append(full_path)
                continue
            candidates += 1
            if _is_declaration_file(filename):
                excluded.setdefault("declaration_file", []).append(full_path)
                continue
            if not _is_source_file(filename, include_python=include_tool_source):
                excluded.setdefault("unsupported_extension", []).append(full_path)
                continue
            if not source_path_allowed(full_path, include_tool_source=include_tool_source, scan_root=scan_root):
                excluded.setdefault("tool_source_boundary", []).append(full_path)
                continue
            try:
                stat = os.stat(full_path)
            except OSError:
                failed.setdefault("stat_failed", []).append(full_path)
                continue
            discovered[full_path] = {
                "size": int(stat.st_size),
                "mtime_ns": int(stat.st_mtime_ns),
                "ctime_ns": int(stat.st_ctime_ns),
            }
    accounting: Dict[str, Any] = {
        "candidate_files": candidates,
        "excluded": excluded,
        "failed": failed,
        "unsupported_extension_count": unsupported_count,
        "unsupported_extension_examples": unsupported_examples,
        "ignore_dirs": sorted(ignored),
    }
    return dict(sorted(discovered.items())), accounting


def discover_source_files(
    scan_root: str = ".",
    ignore_dirs: Optional[Set[str]] = None,
    include_tool_source: bool = False,
) -> Dict[str, Dict[str, int]]:
    """Discover supported source files and cheap stat fingerprints once."""
    discovered, _accounting = discover_source_files_with_coverage(
        scan_root, ignore_dirs, include_tool_source=include_tool_source
    )
    return discovered


def _rust_manifest_info_for_file(
    file_path: str,
    manifest_cache: Optional[Dict[str, Tuple[str, str, Set[str]]]] = None,
) -> Tuple[str, str, Set[str]]:
    """Return `(lib_name, lib_root, external_deps)` from the nearest Cargo.toml."""
    directory = os.path.dirname(file_path)
    visited: List[str] = []
    while True:
        if manifest_cache is not None and directory in manifest_cache:
            res = manifest_cache[directory]
            for d in visited:
                manifest_cache[d] = res
            return res
        visited.append(directory)
        fs_dir = os.path.abspath(directory) if directory else os.getcwd()
        manifest = os.path.join(fs_dir, "Cargo.toml")
        if os.path.isfile(manifest):
            try:
                with open(manifest, encoding="utf-8", errors="ignore") as f:
                    text = f.read()
            except OSError:
                res = ("", "", set())
            else:
                _package, lib_name = _rust_cargo_package_name(text)
                ext_deps = _rust_cargo_external_deps(text)
                if not lib_name:
                    res = ("", "", ext_deps)
                else:
                    lib_root = _normalize_path(os.path.join(directory, "src")) if directory else "src"
                    res = (lib_name, lib_root, ext_deps)
            if manifest_cache is not None:
                for d in visited:
                    manifest_cache[d] = res
            return res
        if not directory:
            res = ("", "", set())
            if manifest_cache is not None:
                for d in visited:
                    manifest_cache[d] = res
            return res
        parent = os.path.dirname(directory)
        if parent == directory:
            res = ("", "", set())
            if manifest_cache is not None:
                for d in visited:
                    manifest_cache[d] = res
            return res
        directory = parent


def _rust_package_for_file(file_path: str) -> Tuple[str, str]:
    """Return (lib_name, lib_root) for a Rust file from its nearest Cargo.toml (R1)."""
    lib_name, lib_root, _deps = _rust_manifest_info_for_file(file_path)
    return lib_name, lib_root


@dataclass
class _KotlinCorpusIndex:
    packages: Set[str]
    roots: List[str]
    symbol_index: Dict[Tuple[str, str], str]
    # All owners per (package, top-level name); symbol_index keeps the
    # first owner for compatibility, this map is the fail-closed source.
    symbol_owners: Dict[Tuple[str, str], List[str]]
    file_packages: Dict[str, str]
    same_pkg_index: Dict[str, List[Tuple[str, str, str]]]
    stripped_map: Dict[str, str]
    aidl_fqns: Set[str]
    java_fqns: Set[str]
    # (package, receiver, member) -> owner file, unique owner only.
    ext_index: Dict[Tuple[str, str, str], str]
    # Property name -> set of declared base types, per package and global.
    prop_types_pkg: Dict[Tuple[str, str], Set[str]]
    prop_types_global: Dict[str, Set[str]]
    # (package, top-level type name) -> files declaring it (variant shadow).
    fqn_index: Dict[Tuple[str, str], List[str]]
    # (package, type, member) -> declared return/property type (None =
    # member exists, return unknown). Kotlin members win over extensions.
    member_index: Dict[Tuple[str, str, str], Optional[str]]
    # (type, member) -> same, only when exactly one file in the corpus
    # declares it (unique-owner global fallback).
    member_index_global: Dict[Tuple[str, str], Optional[str]]


@dataclass
class _RustCorpusIndex:
    file_module: Dict[str, Tuple[str, Tuple[str, ...]]]
    module_index: Dict[Tuple[str, Tuple[str, ...]], str]
    symbol_index: Dict[Tuple[str, Tuple[str, ...], str], str]
    super_symbol_index: Dict[Tuple[str, Tuple[str, ...], str], str]
    top_modules: Dict[str, Set[str]]
    package_lib: Dict[str, str]
    file_decls: Dict[str, Set[str]]
    module_decls: Dict[Tuple[str, Tuple[str, ...]], Set[str]]
    prod_body_tokens: Dict[str, Set[str]]
    bin_cache: Dict[str, Dict[str, str]]
    module_aliases: Dict[Tuple[str, Tuple[str, ...], str], Tuple[str, Tuple[str, ...]]]
    super_module_aliases: Dict[Tuple[str, Tuple[str, ...], str], Tuple[str, Tuple[str, ...]]]
    external_deps: Dict[str, Set[str]]


@dataclass
class _ImportResolutionState:
    scan_root_norm: str
    all_files_set: Set[str]
    file_map: Dict[str, str]
    alias_rules: List[Dict[str, Any]]
    kotlin_index: _KotlinCorpusIndex
    rust_index: _RustCorpusIndex
    edges: List[Tuple[str, str]]
    # Potential group-level dependencies (variant twins): never part of
    # the certain `edges` graph; see _record_ambiguous_variant_edges.
    ambiguous_edges: List[Dict[str, Any]]
    unresolved_imports: List[Dict[str, Any]]
    external_imports: List[Dict[str, Any]]
    resolved_edge_natures: Dict[Tuple[str, str], List[str]]
    resolved_edge_usages: Dict[Tuple[str, str], List[str]]
    cfg_test_mod_targets: Set[str]
    non_cfg_test_targets: Set[str]


def _collect_corpus_sources(
    scan_root: str,
    ignore_dirs: Set[str],
    _file_snapshot: Optional[Dict[str, Dict[str, Any]]],
    include_tool_source: bool,
) -> Tuple[List[str], Dict[str, str], Dict[str, List[Dict[str, Any]]], Dict[str, Any]]:
    """PASS 1: Filesystem discovery (or snapshot load) + file reading + import parsing.

    The fourth return value is coverage facts: discovery accounting
    (filesystem path only; the snapshot path's caller supplies it),
    read failures, invalid snapshot records, tool-boundary exclusions
    inside a snapshot, and Python parse failures. Parse failure is
    only detectable for Python (AST frontend); other languages use
    heuristic regex extraction with no failure signal — that boundary
    is declared in the coverage block, not hidden.
    """
    all_files: List[str] = []
    file_map: Dict[str, str] = {}
    file_imports: Dict[str, List[Dict[str, Any]]] = {}
    facts: Dict[str, Any] = {
        "accounting": None,
        "read_failed": [],
        "parse_failed": [],
        "excluded": {},
        "failed": {},
    }

    if _file_snapshot is None:
        discovered, accounting = discover_source_files_with_coverage(
            scan_root, ignore_dirs, include_tool_source=include_tool_source
        )
        facts["accounting"] = accounting
        for full_path in discovered:
            content = _read_file(full_path)
            if content is None:
                facts["read_failed"].append(full_path)
                continue
            all_files.append(full_path)
            file_map[full_path] = content
            if full_path.endswith(".py") and _python_parse_failed(content):
                facts["parse_failed"].append(full_path)
            file_imports[full_path] = parse_imports_with_nature(content, full_path)
        return all_files, file_map, file_imports, facts

    for full_path in sorted(_file_snapshot):
        if not source_path_allowed(
            full_path, include_tool_source=include_tool_source, scan_root=scan_root
        ):
            facts["excluded"].setdefault("tool_source_boundary", []).append(full_path)
            continue
        record = _file_snapshot[full_path]
        content = record.get("content")
        imports = record.get("imports")
        if not isinstance(content, str) or not isinstance(imports, list):
            facts["failed"].setdefault("invalid_snapshot_record", []).append(full_path)
            continue
        all_files.append(full_path)
        file_map[full_path] = content
        if full_path.endswith(".py") and _python_parse_failed(content):
            facts["parse_failed"].append(full_path)
        parse_items = record.get("parse_items")
        if isinstance(parse_items, list) and all(
            isinstance(item, dict) and isinstance(item.get("raw_import"), str)
            for item in parse_items
        ):
            # Perf B0: cached parse facts are a pure function of
            # (content, path); reuse instead of re-parsing. Deep
            # copy because downstream resolution may annotate items,
            # and the snapshot record must stay pristine for the
            # next build in this process.
            file_imports[full_path] = copy.deepcopy(parse_items)
        elif content:
            file_imports[full_path] = parse_imports_with_nature(content, full_path)
        else:
            file_imports[full_path] = [
                {"raw_import": str(value), "import_nature": "runtime"}
                for value in imports
            ]
    return all_files, file_map, file_imports, facts


def _build_kotlin_index(
    all_files: List[str],
    file_map: Dict[str, str],
    scan_root_norm: str = "",
    ignore_dirs: Optional[Set[str]] = None,
    derived_facts: Optional[Dict[str, Dict[str, Any]]] = None,
) -> _KotlinCorpusIndex:
    """PASS 1.5 (Kotlin K5): Build package, root, top-level symbol, AIDL, and same-package indexes."""
    kotlin_packages: Set[str] = set()
    kotlin_roots: List[str] = []
    kotlin_symbol_index: Dict[Tuple[str, str], str] = {}
    kotlin_symbol_owners_raw: Dict[Tuple[str, str], Set[str]] = {}
    kotlin_file_packages: Dict[str, str] = {}
    kotlin_same_pkg_raw: Dict[Tuple[str, str], Dict[str, str]] = {}
    kotlin_ext_raw: Dict[Tuple[str, str, str], Dict[str, str]] = {}
    kotlin_prop_types_pkg: Dict[Tuple[str, str], Set[str]] = {}
    kotlin_prop_types_global: Dict[str, Set[str]] = {}
    kotlin_fqn_raw: Dict[Tuple[str, str], Set[str]] = {}
    kotlin_member_raw: Dict[Tuple[str, str, str], Dict[str, Optional[str]]] = {}
    kotlin_stripped_map: Dict[str, str] = {}
    has_kotlin = False

    for _fp in all_files:
        if not _fp.endswith(".kt"):
            continue
        has_kotlin = True
        if _is_kotlin_test_resource_path(_fp):
            continue
        _content = file_map.get(_fp, "")
        _facts = (derived_facts or {}).get(_fp, {}).get("kotlin")
        if _facts is None:
            _facts = derived_file_facts(_content, _fp)["kotlin"]
        _pkg = _facts["package"]
        if not _pkg:
            continue
        kotlin_packages.add(_pkg)
        kotlin_file_packages[_fp] = _pkg
        _root = _kotlin_source_root(_fp, _pkg)
        if _root and _root not in kotlin_roots:
            kotlin_roots.append(_root)
        for _name in _facts["top_names"]:
            kotlin_symbol_index.setdefault((_pkg, _name), _fp)
            kotlin_symbol_owners_raw.setdefault((_pkg, _name), set()).add(_fp)
        kotlin_stripped_map[_fp] = _kotlin_strip_comments_and_strings(_content)
        for _sym, _skind in _facts["same_pkg"].items():
            kotlin_same_pkg_raw.setdefault((_pkg, _sym), {})[_fp] = _skind
            if _skind == "pascal":
                kotlin_fqn_raw.setdefault((_pkg, _sym), set()).add(_fp)
        for _recv, _member, _ekind in _facts["extensions"]:
            kotlin_ext_raw.setdefault((_pkg, _recv, _member), {})[_fp] = _ekind
        for _prop, _types in _facts["prop_types"].items():
            kotlin_prop_types_pkg.setdefault((_pkg, _prop), set()).update(_types)
            kotlin_prop_types_global.setdefault(_prop, set()).update(_types)
        for _t, _m, _ret in _facts["members"]:
            kotlin_member_raw.setdefault((_pkg, _t, _m), {})[_fp] = _ret

    # Keep only unique (package, symbol) owners so duplicate-named top-level
    # symbols across variant source roots (e.g. src/debug vs src/release) fail closed.
    kotlin_same_pkg_index: Dict[str, List[Tuple[str, str, str]]] = {}
    for (_pkg, _sym), _owners in kotlin_same_pkg_raw.items():
        if len(_owners) == 1:
            _owner_fp, _skind = next(iter(_owners.items()))
            kotlin_same_pkg_index.setdefault(_pkg, []).append((_sym, _owner_fp, _skind))
    for _pkg in kotlin_same_pkg_index:
        kotlin_same_pkg_index[_pkg].sort()

    # Extension owners: same uniqueness gate — a (package, receiver,
    # member) declared by two files resolves to neither.
    kotlin_ext_index: Dict[Tuple[str, str, str], str] = {}
    for _key, _owners in kotlin_ext_raw.items():
        if len(_owners) == 1:
            kotlin_ext_index[_key] = next(iter(_owners))

    kotlin_symbol_owners: Dict[Tuple[str, str], List[str]] = {
        _key: sorted(_owners)
        for _key, _owners in kotlin_symbol_owners_raw.items()
    }
    kotlin_fqn_index: Dict[Tuple[str, str], List[str]] = {
        _key: sorted(_owners)
        for _key, _owners in kotlin_fqn_raw.items()
        if len(_owners) > 1
    }

    # Class members: agreed known return type wins; conflicting known
    # returns collapse to None (member exists, return unknown).
    kotlin_member_index: Dict[Tuple[str, str, str], Optional[str]] = {}
    _member_global_owner: Dict[Tuple[str, str], str] = {}
    _member_global_pkg: Dict[Tuple[str, str], str] = {}
    _member_global_multi: Set[Tuple[str, str]] = set()
    for (_pkg, _t, _m), _owners in kotlin_member_raw.items():
        _known = {_r for _r in _owners.values() if _r is not None}
        kotlin_member_index[(_pkg, _t, _m)] = (
            next(iter(_known)) if len(_known) == 1 else None
        )
        for _fp in _owners:
            _gkey = (_t, _m)
            if _gkey in _member_global_multi:
                continue
            if _gkey in _member_global_owner and _member_global_owner[_gkey] != _fp:
                del _member_global_owner[_gkey]
                _member_global_pkg.pop(_gkey, None)
                _member_global_multi.add(_gkey)
            else:
                _member_global_owner[_gkey] = _fp
                _member_global_pkg.setdefault(_gkey, _pkg)
    kotlin_member_global: Dict[Tuple[str, str], Optional[str]] = {
        (_t, _m): kotlin_member_index.get((_member_global_pkg[(_t, _m)], _t, _m))
        for (_t, _m) in _member_global_owner
    }

    if has_kotlin and scan_root_norm:
        aidl_fqns, java_fqns = _kotlin_companion_fqns(
            scan_root_norm, ignore_dirs=ignore_dirs
        )
    else:
        aidl_fqns, java_fqns = set(), set()

    return _KotlinCorpusIndex(
        packages=kotlin_packages,
        roots=kotlin_roots,
        symbol_index=kotlin_symbol_index,
        symbol_owners=kotlin_symbol_owners,
        file_packages=kotlin_file_packages,
        same_pkg_index=kotlin_same_pkg_index,
        stripped_map=kotlin_stripped_map,
        aidl_fqns=aidl_fqns,
        java_fqns=java_fqns,
        ext_index=kotlin_ext_index,
        prop_types_pkg=kotlin_prop_types_pkg,
        prop_types_global=kotlin_prop_types_global,
        fqn_index=kotlin_fqn_index,
        member_index=kotlin_member_index,
        member_index_global=kotlin_member_global,
    )


def _resolve_rust_reexport_path(
    raw_path: str,
    own_root: str,
    own_mod: Tuple[str, ...],
    rust_module_index: Dict[Tuple[str, Tuple[str, ...]], str],
    rust_top_modules: Dict[str, Set[str]],
    rust_package_lib: Dict[str, str],
) -> Optional[Tuple[str, Tuple[str, ...], List[str]]]:
    """Resolve the base module path of a Rust `pub use` re-export spec."""
    segs = raw_path.split("::")
    if not segs:
        return None
    if segs[0] == "crate":
        return own_root, (), segs[1:]
    if segs[0] == "self":
        return own_root, own_mod, segs[1:]
    if segs[0] == "super":
        ups = 0
        while ups < len(segs) and segs[ups] == "super":
            ups += 1
        base = own_mod[: max(0, len(own_mod) - ups)]
        return own_root, base, segs[ups:]
    if segs[0] in RUST_STDLIB_CRATES:
        return None
    if segs[0] in rust_package_lib:
        return rust_package_lib[segs[0]], (), segs[1:]
    if own_mod and (own_root, own_mod + (segs[0],)) in rust_module_index:
        return own_root, own_mod, segs
    if segs[0] in rust_top_modules.get(own_root, set()):
        return own_root, (), segs
    return None


def _follow_rust_module_aliases(
    target_root: str,
    base: Tuple[str, ...],
    rest: List[str],
    module_aliases: Dict[Tuple[str, Tuple[str, ...], str], Tuple[str, Tuple[str, ...]]],
) -> Tuple[str, Tuple[str, ...], List[str], bool]:
    """Follow Rust `pub use <crate_or_mod> as <alias>` and glob submodule re-export redirects."""
    if not module_aliases or not rest:
        return target_root, base, rest, False
    cur_root = target_root
    cur_mod = base
    rem = list(rest)
    ever_jumped = False
    for _ in range(8):
        jumped = False
        prefix: Tuple[str, ...] = cur_mod
        for idx, seg in enumerate(rem):
            alias_target = module_aliases.get((cur_root, prefix, seg))
            if alias_target is not None:
                cur_root, cur_mod = alias_target
                rem = rem[idx + 1 :]
                jumped = True
                ever_jumped = True
                break
            prefix = prefix + (seg,)
        if not jumped:
            break
    return cur_root, cur_mod, rem, ever_jumped


def _build_rust_index(
    all_files: List[str],
    file_map: Dict[str, str],
) -> _RustCorpusIndex:
    """PASS 1.5 (Rust R1): Build crate-relative module, symbol, re-export, and Cargo package indexes."""
    rust_file_module: Dict[str, Tuple[str, Tuple[str, ...]]] = {}
    rust_module_index: Dict[Tuple[str, Tuple[str, ...]], str] = {}
    rust_symbol_index: Dict[Tuple[str, Tuple[str, ...], str], str] = {}
    rust_top_modules: Dict[str, Set[str]] = {}
    rust_package_lib: Dict[str, str] = {}
    rust_external_deps: Dict[str, Set[str]] = {}
    rust_file_decls: Dict[str, Set[str]] = {}
    rust_prod_body_tokens: Dict[str, Set[str]] = {}
    rust_reexports: List[Tuple[str, Tuple[str, ...], str, Optional[str], bool]] = []
    rust_all_uses: List[Tuple[str, Tuple[str, ...], str, Optional[str], bool]] = []
    manifest_cache: Dict[str, Tuple[str, str, Set[str]]] = {}

    for _fp in all_files:
        if not _fp.endswith(".rs"):
            continue
        _content = file_map.get(_fp, "")
        _root, _modpath = _rust_module_path_of(_fp, all_files)
        rust_file_module[_fp] = (_root, _modpath)
        rust_module_index.setdefault((_root, _modpath), _fp)
        if _modpath:
            rust_top_modules.setdefault(_root, set()).add(_modpath[0])
        _decls = set(_rust_top_level_names(_content))
        rust_file_decls[_fp] = _decls
        _clean_prod = _rust_strip_cfg_test_and_imports(_rust_strip_comments_and_strings(_content))
        rust_prod_body_tokens[_fp] = set(_RUST_IDENT_TOKEN_REGEX.findall(_clean_prod))
        for _name in _decls:
            rust_symbol_index.setdefault((_root, _modpath, _name), _fp)
        # Rust `#[macro_export] macro_rules!` macros are exported at the crate root `()`.
        for _mname in _rust_macro_export_names(_content):
            rust_symbol_index.setdefault((_root, (), _mname), _fp)
        # Inline `mod foo { ... }` submodules and their symbols.
        _inline_mods, _inline_syms = _rust_inline_modules_and_symbols(_content)
        for _sub_path in _inline_mods:
            _full_sub = _modpath + _sub_path
            rust_module_index.setdefault((_root, _full_sub), _fp)
            if _full_sub:
                rust_top_modules.setdefault(_root, set()).add(_full_sub[0])
        for _sub_path, _sym in _inline_syms:
            rust_symbol_index.setdefault((_root, _modpath + _sub_path, _sym), _fp)
        for _rpath, _ralias, _rwild in _rust_pub_reexports(_content, include_private=False):
            rust_reexports.append((_root, _modpath, _rpath, _ralias, _rwild))
        for _rpath, _ralias, _rwild in _rust_pub_reexports(_content, include_private=True):
            rust_all_uses.append((_root, _modpath, _rpath, _ralias, _rwild))
        _lib_name, _lib_root, _ext_deps = _rust_manifest_info_for_file(_fp, manifest_cache)
        if _lib_name and _lib_root:
            rust_package_lib.setdefault(_lib_name, _lib_root)
        if _ext_deps:
            rust_external_deps.setdefault(_root, set()).update(_ext_deps)

    def _propagate(
        target_index: Dict[Tuple[str, Tuple[str, ...], str], str],
        target_aliases: Dict[Tuple[str, Tuple[str, ...], str], Tuple[str, Tuple[str, ...]]],
        items: List[Tuple[str, Tuple[str, ...], str, Optional[str], bool]],
    ) -> None:
        for _ in range(6):
            changed = False
            by_module: Dict[Tuple[str, Tuple[str, ...]], List[Tuple[str, str]]] = {}
            for (_r, _m, _sym), _def_fp in target_index.items():
                by_module.setdefault((_r, _m), []).append((_sym, _def_fp))
            child_mods: Dict[Tuple[str, Tuple[str, ...]], Dict[str, Tuple[str, Tuple[str, ...]]]] = {}
            for (_r, _m) in rust_module_index:
                if _m:
                    child_mods.setdefault((_r, _m[:-1]), {}).setdefault(_m[-1], (_r, _m))
            for (_r, _m, _aname), _dest in target_aliases.items():
                child_mods.setdefault((_r, _m), {}).setdefault(_aname, _dest)

            for own_root, own_mod, raw_path, alias, wildcard in items:
                resolved = _resolve_rust_reexport_path(
                    raw_path,
                    own_root,
                    own_mod,
                    rust_module_index,
                    rust_top_modules,
                    rust_package_lib,
                )
                if resolved is None:
                    continue
                target_root, base, rest = resolved
                target_root, base, rest, _jumped = _follow_rust_module_aliases(
                    target_root, base, rest, target_aliases
                )
                if wildcard:
                    src_mod = base + tuple(rest)
                    for _sym, _def_fp in by_module.get((target_root, src_mod), ()):
                        key = (own_root, own_mod, _sym)
                        if key not in target_index:
                            target_index[key] = _def_fp
                            changed = True
                    # Propagate child submodules re-exported via `pub use api::*;`.
                    for _cname, _cdest in child_mods.get((target_root, src_mod), {}).items():
                        akey = (own_root, own_mod, _cname)
                        if akey not in target_aliases:
                            target_aliases[akey] = _cdest
                            changed = True
                        _cfp = rust_module_index.get(_cdest)
                        if _cfp and akey not in target_index:
                            target_index[akey] = _cfp
                            changed = True
                    continue
                if not rest:
                    src_mod = base
                    src_fp = rust_module_index.get((target_root, src_mod))
                    exported_name = alias or (base[-1] if base else "")
                    mod_target = (target_root, src_mod) if src_fp is not None else None
                else:
                    full_target = base + tuple(rest)
                    src_mod = base + tuple(rest[:-1])
                    src_sym = rest[-1]
                    src_fp = rust_module_index.get((target_root, full_target))
                    mod_target = (target_root, full_target) if src_fp is not None else None
                    if src_fp is None:
                        src_fp = target_index.get((target_root, src_mod, src_sym))
                    exported_name = alias or src_sym
                if mod_target is not None and exported_name:
                    akey = (own_root, own_mod, exported_name)
                    if akey not in target_aliases:
                        target_aliases[akey] = mod_target
                        changed = True
                if src_fp and exported_name:
                    key = (own_root, own_mod, exported_name)
                    if key not in target_index:
                        target_index[key] = src_fp
                        changed = True
            if not changed:
                break

    # 1. Propagate `pub use` re-exports into `rust_symbol_index` and `rust_module_aliases`.
    rust_module_aliases: Dict[Tuple[str, Tuple[str, ...], str], Tuple[str, Tuple[str, ...]]] = {}
    _propagate(rust_symbol_index, rust_module_aliases, rust_reexports)

    # 2. Propagate top-level private `use` imports into `rust_super_symbol_index`
    # so child submodules (`use super::ActiveOp;`) resolve parent lexical scope.
    rust_super_symbol_index: Dict[Tuple[str, Tuple[str, ...], str], str] = dict(rust_symbol_index)
    rust_super_module_aliases: Dict[Tuple[str, Tuple[str, ...], str], Tuple[str, Tuple[str, ...]]] = dict(rust_module_aliases)
    _propagate(rust_super_symbol_index, rust_super_module_aliases, rust_all_uses)

    rust_module_decls: Dict[Tuple[str, Tuple[str, ...]], Set[str]] = {}
    for (_r, _m, _sym), _def_fp in rust_symbol_index.items():
        rust_module_decls.setdefault((_r, _m), set()).add(_sym)

    return _RustCorpusIndex(
        file_module=rust_file_module,
        module_index=rust_module_index,
        symbol_index=rust_symbol_index,
        super_symbol_index=rust_super_symbol_index,
        top_modules=rust_top_modules,
        package_lib=rust_package_lib,
        file_decls=rust_file_decls,
        module_decls=rust_module_decls,
        prod_body_tokens=rust_prod_body_tokens,
        bin_cache={},
        module_aliases=rust_module_aliases,
        super_module_aliases=rust_super_module_aliases,
        external_deps=rust_external_deps,
    )


def _build_node_metadata_table(
    scan_root_norm: str,
    all_files: List[str],
    all_files_set: Set[str],
    file_map: Dict[str, str],
    ignore_dirs: Set[str],
    calibration_config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Dict[str, Any]]:
    """PASS 2: Extract node classifications, test markers, and multi-source entrypoints."""
    manifest_entrypoints = _android_manifest_entrypoints(
        scan_root_norm,
        [(fp, file_map[fp]) for fp in all_files if fp.endswith(".kt")],
    )
    rust_entrypoints = _rust_manifest_entrypoints(
        scan_root_norm,
        all_files_set,
        ignore_dirs=ignore_dirs,
    )
    pkg_entrypoints = _package_json_entrypoints(
        scan_root_norm,
        all_files_set,
        ignore_dirs=ignore_dirs,
    )
    pkg_public_surface = _package_json_public_surface(
        scan_root_norm,
        all_files_set,
        ignore_dirs=ignore_dirs,
    )

    node_metadata: Dict[str, Dict[str, Any]] = {}
    for fp in all_files:
        content = file_map[fp]
        filename = os.path.basename(fp)

        base_ep = _detect_entrypoint(filename)
        manifest_ep = (
            (True, "android_manifest", 0.95)
            if fp in manifest_entrypoints
            else (False, "none", 0.0)
        )
        rust_ep = (
            (True, rust_entrypoints[fp][0], rust_entrypoints[fp][1])
            if fp in rust_entrypoints
            else (False, "none", 0.0)
        )
        pkg_ep = (
            (True, pkg_entrypoints[fp][0], pkg_entrypoints[fp][1])
            if fp in pkg_entrypoints
            else (False, "none", 0.0)
        )
        # Shell files: shebang/executable is a candidate signal
        # (annotated later), never a declared entrypoint — a dead
        # install.sh must stay readable as unproven.
        shebang_ep = (
            (True, "cli_shebang", 0.85)
            if _has_cli_shebang(content)
            and not fp.lower().endswith((".sh", ".bash"))
            else (False, "none", 0.0)
        )
        config_ep = (
            (True, "tool_config_entry", 0.75)
            if _is_tool_config_file(fp)
            else (False, "none", 0.0)
        )
        cal_ep = (False, "none", 0.0)
        cal_test = False
        cal_test_helper = False
        if calibration_config is not None:
            rel_fp = _repo_relative_path(fp, scan_root_norm)
            ep_rule = _match_entrypoint_rule(rel_fp, calibration_config)
            if ep_rule is not None:
                cal_ep = (True, f"project_calibration:{ep_rule.get('kind', 'custom')}", 0.90)
            test_rule = _match_test_path_rule(rel_fp, calibration_config)
            if test_rule is not None:
                cal_test = True
                if test_rule.get("role") == "test_helper":
                    cal_test_helper = True
        is_entrypoint, ep_kind, ep_conf = _pick_preferred_entrypoint(
            base_ep, manifest_ep, rust_ep, pkg_ep, cal_ep, shebang_ep, config_ep
        )
        is_test_node = _is_test_file(fp) or cal_test
        meta_entry: Dict[str, Any] = {
            "type": _classify_node(fp, content),
            "is_entrypoint": is_entrypoint,
            "entrypoint_kind": ep_kind,
            "entrypoint_confidence": ep_conf,
            "is_test": is_test_node,
        }
        if fp in pkg_public_surface:
            # Declared publish surface (package.json files[]): not an
            # entrypoint, not an edge — stated so orphan reporting
            # does not claim a publish-registered file is unreferenced.
            meta_entry["public_surface"] = pkg_public_surface[fp]
        if cal_test_helper:
            meta_entry["is_test_helper"] = True
        if fp.endswith(".rs") and not is_test_node and _rust_has_inline_tests(content):
            meta_entry["has_inline_tests"] = True
        node_metadata[fp] = meta_entry
    return node_metadata


def _record_resolved_edge(
    state: _ImportResolutionState,
    fp: str,
    target: str,
    nature: str,
    usages: List[str],
    resolved_targets: List[str],
) -> None:
    """Record one resolved dependency edge along with its nature and semantic usages."""
    state.edges.append((fp, target))
    state.resolved_edge_natures.setdefault((fp, target), []).append(nature)
    if usages:
        state.resolved_edge_usages.setdefault((fp, target), []).extend(usages)
    resolved_targets.append(target)


def _kotlin_variant_twin_group(
    state: _ImportResolutionState,
    pkg: str,
    member: str,
    owners: List[str],
) -> bool:
    """True when every owner is a build-variant twin of one type FQN.

    The (package, member) key must be a PascalCase type declared by
    more than one file (`fqn_index`) and every pair of owners must be
    a variant path pair (differ in exactly one segment directly under
    src/kotlin/java). Same-named extensions or same-FQN files from
    separate modules are not a variant group.
    """
    if (pkg, member) not in state.kotlin_index.fqn_index:
        return False
    return all(
        _kotlin_variant_path_pair(a, b)
        for i, a in enumerate(owners)
        for b in owners[i + 1:]
    )


_KOTLIN_COMMENT_TOKEN_REGEX = re.compile(
    r"//[^\n]*"
    r'|"""(?:[\s\S]*?"""\"*|[\s\S]*$)'
    r'|"(?:\\[^\n]|[^"\\\n])*\\?(?:"|(?=\n)|$)'
    r"|'(?:\\[^\n]|[^'\\\n])*\\?(?:'|(?=\n)|$)"
    r"|/\*"
)


def _kotlin_strip_comments_keep_strings(content: str) -> str:
    """Blank Kotlin comments (incl. nested /* /* */ */), keep strings.

    String-template interpolation is a real use site, so the template
    check needs string contents — but a template written inside a
    comment is not code and must not count.
    """
    if not content:
        return content
    out: List[str] = []
    pos = 0
    n = len(content)
    while pos < n:
        match = _KOTLIN_COMMENT_TOKEN_REGEX.search(content, pos)
        if not match:
            out.append(content[pos:])
            break
        start = match.start()
        if start > pos:
            out.append(content[pos:start])
        tok = match.group(0)
        if tok.startswith("//"):
            out.append(" " * len(tok))
            pos = match.end()
        elif tok == "/*":
            depth = 1
            cur = match.end()
            while cur < n and depth > 0:
                idx_open = content.find("/*", cur)
                idx_close = content.find("*/", cur)
                if idx_close == -1:
                    cur = n
                    break
                if idx_open != -1 and idx_open < idx_close:
                    depth += 1
                    cur = idx_open + 2
                else:
                    depth -= 1
                    cur = idx_close + 2
            span = content[start:cur]
            out.append(
                "\n".join(" " * len(line) for line in span.split("\n"))
            )
            pos = cur
        else:
            # String/char literal: kept verbatim (templates count).
            out.append(tok)
            pos = match.end()
    return "".join(out)


def _kotlin_import_name_used(
    state: _ImportResolutionState,
    fp: str,
    member: str,
    alias: Optional[str] = None,
) -> bool:
    """True when the imported name occurs in the importer body.

    A variant-twin import with no use site is a dead import, not a
    group dependency — it stays `kotlin_ambiguous` like any other
    unevidenced multi-owner import. With `import ... as TB` the name
    in scope is the alias, so the alias is what must occur. Model
    limit: a same-named local declaration in the importer body also
    matches — that can only over-claim group reference (potential,
    never certain), never invent a certain edge.
    """
    name = alias or member
    body = state.kotlin_index.stripped_map.get(fp)
    if body is None:
        body = _kotlin_strip_comments_and_strings(state.file_map.get(fp, ""))
    body = re.sub(
        r"^[ \t]*(?:package|import)\b[^\n]*",
        "",
        body,
        flags=re.MULTILINE,
    )
    if re.search(rf"\b{re.escape(name)}\b", body):
        return True
    # String templates are real use sites (`"${TermuxBuild.NAME}/bin"`)
    # but the stripped body blanks string contents; check the source
    # with comments blanked (strings kept) for template interpolation
    # of the name only, so a mere mention inside a plain string — or
    # a template written inside a comment — does not count.
    raw = re.sub(
        r"^[ \t]*(?:package|import)\b[^\n]*",
        "",
        _kotlin_strip_comments_keep_strings(state.file_map.get(fp, "")),
        flags=re.MULTILINE,
    )
    return re.search(
        rf"\$\{{[^}}]*\b{re.escape(name)}\b|\${re.escape(name)}\b",
        raw,
    ) is not None


def _record_ambiguous_variant_edges(
    state: _ImportResolutionState,
    fp: str,
    raw_import: str,
    nature: str,
    owners: List[str],
) -> None:
    """Record potential group-level edges to every variant twin.

    The import proves the variant GROUP is referenced; which twin a
    given build compiles is not statically provable, so these edges
    carry explicit ambiguous provenance and stay out of the certain
    `edges` graph (fan_in, cycles, test reachability read certain
    edges only). Per-variant liveness remains unproven.
    """
    candidates = sorted(owners)
    for target in candidates:
        state.ambiguous_edges.append({
            "source": fp,
            "target": target,
            "resolution": "ambiguous_variant_twin",
            "candidates": candidates,
            "raw_import": raw_import,
            "import_nature": nature,
        })


def _resolve_relative_import(
    state: _ImportResolutionState,
    fp: str,
    item: Dict[str, Any],
    resolved_targets: List[str],
) -> None:
    raw_import = item["raw_import"]
    nature = item.get("import_nature", "runtime")
    usages = item.get("semantic_usages", [])
    resolved_base = _resolve_import_path(fp, raw_import)
    language = item.get("language", source_language(fp))
    candidates = _candidate_targets(resolved_base, language)
    matched = next((cand for cand in candidates if cand in state.all_files_set), None)
    if matched:
        _record_resolved_edge(state, fp, matched, nature, usages, resolved_targets)
    else:
        state.unresolved_imports.append({
            "importer": fp,
            "raw_import": raw_import,
            "attempted_candidates": candidates,
        })


def _resolve_kotlin_import(
    state: _ImportResolutionState,
    fp: str,
    item: Dict[str, Any],
    resolved_targets: List[str],
) -> None:
    raw_import = item["raw_import"]
    nature = item.get("import_nature", "runtime")
    usages = item.get("semantic_usages", [])
    if item.get("wildcard"):
        state.unresolved_imports.append({
            "importer": fp,
            "raw_import": raw_import,
            "reason": "kotlin_wildcard",
        })
        return

    matched = next(
        (
            cand
            for cand in _kotlin_module_candidates(raw_import, state.kotlin_index.roots)
            if cand in state.all_files_set
        ),
        None,
    )
    if not matched:
        parts = raw_import.split(".")
        for k in range(len(parts) - 1, 0, -1):
            key = (".".join(parts[:k]), parts[k])
            owners = [
                o
                for o in state.kotlin_index.symbol_owners.get(key, [])
                if o in state.all_files_set
            ]
            if len(owners) == 1:
                matched = owners[0]
                break
            if len(owners) > 1:
                # G5b A'1 (review #4): never first-owner-wins. Vote via
                # receiver-type evidence; every voted owner is a real
                # dependency (one import name can serve extensions on
                # different receiver types), so all of them edge.
                # Only zero votes stay unresolved (not a wrong edge).
                voted = _resolve_kotlin_ambiguous_import(
                    state, fp, key[0], key[1], owners
                )
                if voted:
                    for _voted_fp in voted:
                        _record_resolved_edge(
                            state, fp, _voted_fp, nature, usages,
                            resolved_targets,
                        )
                    return
                # Variant twins of one type FQN: the group is
                # referenced, per-variant liveness is not provable.
                # Record potential group edges with explicit ambiguous
                # provenance instead of leaving every importer
                # unresolved (TermuxBuild) — but only with a real use
                # site; a dead variant import stays ambiguous, and
                # non-variant multi-owners (extension `text`) too.
                if _kotlin_variant_twin_group(
                    state, key[0], key[1], owners
                ) and _kotlin_import_name_used(
                    state, fp, key[1], item.get("alias")
                ):
                    _record_ambiguous_variant_edges(
                        state, fp, raw_import, nature, owners
                    )
                    return
                state.unresolved_imports.append({
                    "importer": fp,
                    "raw_import": raw_import,
                    "reason": "kotlin_ambiguous",
                    "candidates": sorted(owners),
                })
                return

    if matched:
        _record_resolved_edge(state, fp, matched, nature, usages, resolved_targets)
    elif _kotlin_is_generated(raw_import, state.kotlin_index.packages):
        state.external_imports.append({
            "importer": fp,
            "raw_import": raw_import,
            "reason": "kotlin_generated",
        })
    elif raw_import in state.kotlin_index.aidl_fqns:
        state.external_imports.append({
            "importer": fp,
            "raw_import": raw_import,
            "reason": "kotlin_aidl_generated",
        })
    elif state.kotlin_index.java_fqns and (
        raw_import in state.kotlin_index.java_fqns
        or any(
            ".".join(raw_import.split(".")[:k]) in state.kotlin_index.java_fqns
            for k in range(len(raw_import.split(".")) - 1, 1, -1)
        )
    ):
        state.external_imports.append({
            "importer": fp,
            "raw_import": raw_import,
            "reason": "kotlin_java_interop",
        })
    elif _kotlin_is_internal(raw_import, state.kotlin_index.packages):
        state.unresolved_imports.append({
            "importer": fp,
            "raw_import": raw_import,
            "reason": "kotlin_unresolved",
        })
    else:
        state.external_imports.append({
            "importer": fp,
            "raw_import": raw_import,
            "reason": "kotlin_external",
        })


def _resolve_rust_mod_declaration(
    state: _ImportResolutionState,
    fp: str,
    item: Dict[str, Any],
    resolved_targets: List[str],
) -> None:
    raw_import = item["raw_import"]
    nature = item.get("import_nature", "runtime")
    usages = item.get("semantic_usages", [])
    own_root, own_mod = state.rust_index.file_module.get(fp, (fp, ()))
    target_mod = own_mod + (raw_import,)
    matched = state.rust_index.module_index.get((own_root, target_mod))
    if matched is None and own_root == fp:
        mod_dir = os.path.dirname(fp)
        mod_cands = [
            _normalize_path(os.path.join(mod_dir, raw_import + ".rs")),
            _normalize_path(os.path.join(mod_dir, raw_import, "mod.rs")),
        ]
        matched = next((c for c in mod_cands if c in state.all_files_set), None)
    if matched:
        if "cfg_test_mod" in usages:
            state.cfg_test_mod_targets.add(matched)
        else:
            state.non_cfg_test_targets.add(matched)
        _record_resolved_edge(state, fp, matched, nature, usages, resolved_targets)
    else:
        mod_base = (
            _normalize_path(os.path.join(own_root, *target_mod))
            if own_root != fp
            else _normalize_path(os.path.join(os.path.dirname(fp), raw_import))
        )
        state.unresolved_imports.append({
            "importer": fp,
            "raw_import": raw_import,
            "reason": "rust_mod_unresolved",
            "attempted_candidates": [
                mod_base + ".rs",
                mod_base + "/mod.rs",
            ],
        })


def _resolve_rust_import(
    state: _ImportResolutionState,
    fp: str,
    item: Dict[str, Any],
    resolved_targets: List[str],
) -> None:
    if item.get("rust_mod"):
        _resolve_rust_mod_declaration(state, fp, item, resolved_targets)
        return

    raw_import = item["raw_import"]
    nature = item.get("import_nature", "runtime")
    usages = item.get("semantic_usages", [])
    segs = raw_import.split("::")
    own_root, own_mod = state.rust_index.file_module.get(fp, (fp, ()))
    target_root = own_root
    anchored = False
    own_package = False

    if segs[0] == "crate":
        base: Tuple[str, ...] = ()
        rest = segs[1:]
        anchored = True
    elif segs[0] == "self":
        base = own_mod
        rest = segs[1:]
        anchored = True
    elif segs[0] == "super":
        ups = 0
        while ups < len(segs) and segs[ups] == "super":
            ups += 1
        inline_depth = int(item.get("inline_mod_depth") or 0)
        net_ups = ups - inline_depth
        if net_ups <= 0:
            if net_ups == 0:
                base = own_mod
                rest = segs[ups:]
                anchored = True
            else:
                return
        else:
            base = own_mod[: max(0, len(own_mod) - net_ups)]
            rest = segs[ups:]
            anchored = True
    elif segs[0] in RUST_STDLIB_CRATES:
        state.external_imports.append({
            "importer": fp,
            "raw_import": raw_import,
            "reason": "rust_stdlib",
        })
        return
    elif segs[0] in state.rust_index.package_lib:
        target_root = state.rust_index.package_lib[segs[0]]
        base = ()
        rest = segs[1:]
        own_package = True
    elif own_mod and (own_root, own_mod + (segs[0],)) in state.rust_index.module_index:
        base = own_mod
        rest = segs
        own_package = True
    elif own_mod and segs[0] in state.rust_index.external_deps.get(own_root, set()):
        state.external_imports.append({
            "importer": fp,
            "raw_import": raw_import,
            "reason": "rust_external",
        })
        return
    else:
        base = ()
        rest = segs

    eff_root, eff_base, eff_rest, alias_jumped = _follow_rust_module_aliases(
        target_root, base, rest, state.rust_index.module_aliases
    )
    if not alias_jumped and segs[0] == "super":
        eff_root, eff_base, eff_rest, alias_jumped = _follow_rust_module_aliases(
            target_root, base, rest, state.rust_index.super_module_aliases
        )

    full = eff_base + tuple(eff_rest)
    matched = None
    if eff_rest:
        matched = state.rust_index.module_index.get((eff_root, full))
    elif anchored or own_package or alias_jumped:
        matched = state.rust_index.module_index.get((eff_root, eff_base))
    if not matched and eff_rest and not item.get("wildcard"):
        matched = state.rust_index.symbol_index.get(
            (eff_root, eff_base + tuple(eff_rest[:-1]), eff_rest[-1])
        )
        if not matched and segs[0] == "super":
            matched = state.rust_index.super_symbol_index.get(
                (eff_root, eff_base + tuple(eff_rest[:-1]), eff_rest[-1])
            )
    if matched == fp:
        return
    if matched:
        if item.get("cfg_test"):
            pass
        else:
            state.non_cfg_test_targets.add(matched)
            if item.get("wildcard"):
                tgt_mod = state.rust_index.file_module.get(matched, (eff_root, ()))
                tgt_decls = state.rust_index.module_decls.get(tgt_mod) or state.rust_index.file_decls.get(matched, set())
                src_tokens = state.rust_index.prod_body_tokens.get(fp, set())
                used_syms = tgt_decls & src_tokens
                is_parent_child_wild = (
                    not item.get("pub_reexport")
                    and own_root == tgt_mod[0]
                    and len(tgt_mod[1]) == len(own_mod) + 1
                    and tgt_mod[1][:-1] == own_mod
                )
                if used_syms:
                    usages = sorted(set(usages) | {"rust_body_ref"})
                elif is_parent_child_wild:
                    usages = ["rust_facade_reexport"]
        _record_resolved_edge(state, fp, matched, nature, usages, resolved_targets)
    elif (
        not anchored
        and segs[0] not in state.rust_index.package_lib
        and segs[0] in state.rust_index.external_deps.get(own_root, set())
    ):
        state.external_imports.append({
            "importer": fp,
            "raw_import": raw_import,
            "reason": "rust_external",
        })
    elif anchored or own_package or (
        rest and rest[0] in state.rust_index.top_modules.get(target_root, set())
    ):
        state.unresolved_imports.append({
            "importer": fp,
            "raw_import": raw_import,
            "reason": "rust_glob" if item.get("wildcard") else "rust_unresolved",
        })
    else:
        state.external_imports.append({
            "importer": fp,
            "raw_import": raw_import,
            "reason": "rust_external",
        })


def _resolve_python_import(
    state: _ImportResolutionState,
    fp: str,
    item: Dict[str, Any],
    resolved_targets: List[str],
) -> None:
    raw_import = item["raw_import"]
    nature = item.get("import_nature", "runtime")
    usages = item.get("semantic_usages", [])
    python_roots = [state.scan_root_norm]
    src_root = (
        _normalize_path(os.path.join(state.scan_root_norm, "src"))
        if state.scan_root_norm not in ("", ".")
        else "src"
    )
    if src_root not in python_roots:
        python_roots.append(src_root)
    python_candidates = python_module_candidates(raw_import, python_roots)
    matched = next((cand for cand in python_candidates if cand in state.all_files_set), None)
    if matched:
        _record_resolved_edge(state, fp, matched, nature, usages, resolved_targets)
    else:
        state.external_imports.append({"importer": fp, "raw_import": raw_import})


def _resolve_alias_import(
    state: _ImportResolutionState,
    fp: str,
    item: Dict[str, Any],
    resolved_targets: List[str],
) -> None:
    raw_import = item["raw_import"]
    nature = item.get("import_nature", "runtime")
    usages = item.get("semantic_usages", [])
    alias_bases = _alias_candidates(raw_import, state.alias_rules) if state.alias_rules else []
    if not alias_bases:
        state.external_imports.append({
            "importer": fp,
            "raw_import": raw_import,
        })
        return

    attempted_candidates: List[str] = []
    matched = None
    for alias_base in alias_bases:
        candidates = _candidate_targets(alias_base)
        attempted_candidates.extend(candidates)
        for cand in candidates:
            if cand in state.all_files_set:
                matched = cand
                break
        if matched:
            break

    if matched:
        _record_resolved_edge(state, fp, matched, nature, usages, resolved_targets)
    else:
        state.unresolved_imports.append({
            "importer": fp,
            "raw_import": raw_import,
            "reason": "alias_candidate_not_found",
            "attempted_candidates": attempted_candidates,
        })


def _resolve_shell_import(
    state: _ImportResolutionState,
    fp: str,
    item: Dict[str, Any],
    resolved_targets: List[str],
) -> None:
    """Resolve one certain script_reference; dynamic paths stay candidates.

    Shell resolves relative paths against the process cwd, which a
    static graph cannot know: try the referencing script's directory
    first (the ``source``/dirname convention), then the scan root
    (the repo-root cwd convention). Dynamic-basename items record
    nothing here — ``_shell_dynamic_ambiguous_edges`` labels them
    after certain edges are known.
    """
    if item.get("shell_dynamic_basename"):
        return
    raw_import = item["raw_import"]
    nature = item.get("import_nature", "script_reference")
    usages = item.get("semantic_usages", [])
    candidates = [
        _normalize_path(os.path.join(os.path.dirname(fp), raw_import)),
        _normalize_path(os.path.join(state.scan_root_norm, raw_import)),
    ]
    matched = next(
        (c for c in candidates if c in state.all_files_set and c != fp),
        None,
    )
    if matched:
        _record_resolved_edge(state, fp, matched, nature, usages, resolved_targets)
    else:
        state.unresolved_imports.append({
            "importer": fp,
            "raw_import": raw_import,
            "reason": "shell_reference_not_found",
            "attempted_candidates": candidates,
        })


_LANGUAGE_IMPORT_RESOLVERS: Dict[
    str,
    Callable[[_ImportResolutionState, str, Dict[str, Any], List[str]], None],
] = {
    "kotlin": _resolve_kotlin_import,
    "rust": _resolve_rust_import,
    "python": _resolve_python_import,
    "shell": _resolve_shell_import,
}


_KOTLIN_DOT_MEMBER_REGEX = re.compile(r"\.([A-Za-z_][\w]*)")
_KOTLIN_SCOPE_FN_REGEX = re.compile(
    r"([\w.?]+)\.(let|run|also|apply)\s*\{"
    r"|with\s*\(([\w.]+)\)\s*\{"
)

_KOTLIN_IT_BINDERS = frozenset({"let", "also"})
_KOTLIN_THIS_BINDERS = frozenset({"run", "apply", "with"})
_KOTLIN_EXPLICIT_PARAM_REGEX = re.compile(
    r"\s*(?:[A-Za-z_][\w]*|\([^)]*\))\s*->"
)


def _kotlin_enclosing_scope_receiver(
    body: str, use_offset: int, binder: str
) -> Optional[str]:
    """Receiver of the lexically enclosing scope function for `it`/`this`.

    Walks scope calls from nearest to farthest (bounded window) and
    takes the first whose block still encloses the use (brace depth > 0
    from its `{`), whose binder matches (`it` <- let/also,
    `this` <- run/apply/with), and whose lambda has no explicit
    parameter (an explicit `x ->` means `it` belongs to an outer scope).
    """
    want = _KOTLIN_IT_BINDERS if binder == "it" else _KOTLIN_THIS_BINDERS
    window_start = max(0, use_offset - 2000)
    scope_text = body[window_start:use_offset]
    for match in reversed(list(_KOTLIN_SCOPE_FN_REGEX.finditer(scope_text))):
        fn = match.group(2) or "with"
        if fn not in want:
            continue
        brace_pos = window_start + match.end() - 1
        depth = 0
        for ch in body[brace_pos:use_offset]:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
        if depth <= 0:
            continue
        if _KOTLIN_EXPLICIT_PARAM_REGEX.match(body, brace_pos + 1):
            continue
        recv = match.group(1) or match.group(3)
        if recv:
            return recv
    return None


def _kotlin_dot_member_uses(body: str) -> List[Tuple[str, str, int]]:
    """List (member, receiver_expr, dot_offset) for every `.member` use.

    The receiver expression is recovered by walking backwards from the
    dot with paren-depth tracking, so `Modifier.fillMaxSize()` survives
    as one expression while `a, b).member` stops at the comma. Package
    and import lines must already be stripped from `body`.
    """
    uses: List[Tuple[str, str, int]] = []
    for match in _KOTLIN_DOT_MEMBER_REGEX.finditer(body):
        member = match.group(1)
        pos = match.start() - 1
        depth = 0
        start = pos + 1
        while pos >= 0:
            ch = body[pos]
            if ch == ")":
                depth += 1
            elif ch == "(":
                depth -= 1
                if depth < 0:
                    break
            elif ch in " \t\r\n,":
                if depth == 0:
                    break
            elif ch.isalnum() or ch in "_.?<>":
                pass
            else:
                break
            start = pos
            pos -= 1
        receiver = body[start:match.start()].strip()
        uses.append((member, receiver, match.start()))
    return uses


def _kotlin_member_return(
    state: _ImportResolutionState,
    pkg: str,
    recv_type: str,
    member: str,
) -> Tuple[bool, Optional[str]]:
    """(exists, return_type) for a class member of the receiver type.

    Package-scoped first, then the unique-owner global fallback, trying
    the full dotted receiver name before its last segment. Kotlin
    members win over same-named extensions, so callers suppress the
    extension edge when this reports exists=True.
    """
    index = state.kotlin_index
    for cand in (recv_type, recv_type.rsplit(".", 1)[-1]):
        key = (pkg, cand, member)
        if key in index.member_index:
            return True, index.member_index[key]
    for cand in (recv_type, recv_type.rsplit(".", 1)[-1]):
        key = (cand, member)
        if key in index.member_index_global:
            return True, index.member_index_global[key]
    return False, None


def _kotlin_receiver_type(
    expr: str,
    member: str,
    pkg: str,
    state: _ImportResolutionState,
    body: str,
    use_offset: int,
    local_types: Dict[str, str],
    depth: int = 0,
) -> Optional[str]:
    """Resolve the receiver type of a `.member` use, or None (fail closed).

    Evidence, in order:
    (a) literal type: the first segment is a capitalized name equal to a
        declared receiver for `member`, and every later segment is a call
        (`Modifier`, `Modifier.fillMaxSize()`).
    (b) property type: the last segment is a property whose declared type
        is unique — package-scoped first, then global.
    (c) local type: a single-segment receiver declared as `val`/`var`/
        param in the using file.
    (e) scope-function chain: `it` inside `?.let { }` / `also` (or
        `this` inside `run` / `apply` / `with(...)`) resolves to the
        lexically enclosing scope call's receiver type (recursed once):
        binder kind must match, an explicit lambda parameter
        (`{ x ->`) binds neither, and the use must sit inside the
        scope block (brace depth).
    A receiver ending in a call whose root is not a known receiver type
    has an unknowable return type and resolves to None.
    """
    expr = expr.strip().rstrip("?")
    if not expr:
        return None
    segments = [s for s in expr.split(".") if s]
    if not segments:
        return None
    index = state.kotlin_index
    receivers = {
        recv
        for (p, recv, m) in index.ext_index
        if p == pkg and m == member
    }
    first = re.sub(r"<[^>]*>$", "", segments[0]).rstrip("?")
    if first and first[0].isupper() and first in receivers:
        rest = segments[1:]
        if all("(" in seg for seg in rest):
            # Review #1: break the chain when local evidence says an
            # intermediate call changes the type (its declared return
            # type is known and differs from the first segment).
            # Unknown or SDK calls keep the builder-pattern heuristic.
            for seg in rest:
                callee = re.match(r"([A-Za-z_][\w]*)\s*\(", seg)
                if not callee:
                    continue
                exists, ret = _kotlin_member_return(
                    state, pkg, first, callee.group(1)
                )
                if exists and ret is not None and ret != first:
                    return None
            return first
    if len(segments) == 1 and segments[0] in ("it", "this"):
        if depth > 0:
            return None
        # Review #3: lexical scope, not nearest text. `it` binds only
        # to let/also, `this` only to run/apply/with; a scope lambda
        # with an explicit parameter (`{ x ->`) binds neither; and the
        # use must sit inside the scope block (brace depth > 0), so a
        # closed or sibling scope never matches.
        scope_recv = _kotlin_enclosing_scope_receiver(
            body, use_offset, segments[0]
        )
        if scope_recv:
            return _kotlin_receiver_type(
                scope_recv, member, pkg, state, body,
                use_offset, local_types, depth + 1,
            )
        return None
    last = segments[-1].rstrip("?")
    if "(" in last or ")" in last:
        return None
    if len(segments) == 1 and last in local_types:
        return local_types[last]
    prop_types = index.prop_types_pkg.get((pkg, last))
    if prop_types is not None and len(prop_types) == 1:
        return next(iter(prop_types))
    global_types = index.prop_types_global.get(last)
    if global_types is not None and len(global_types) == 1:
        return next(iter(global_types))
    return None


def _resolve_kotlin_ambiguous_import(
    state: _ImportResolutionState,
    fp: str,
    pkg: str,
    member: str,
    owners: List[str],
) -> List[str]:
    """Resolve a multi-owner Kotlin import via receiver-type evidence.

    Every `.member` use site in the importing file votes for the owner
    whose extension declaration matches the receiver type. Returns the
    sorted voted owners — possibly several, because one import name can
    serve same-named extensions on different receiver types, and each
    voted owner is a real dependency. No resolvable use site returns []
    (unresolved) — never first-owner-wins.
    """
    body = state.kotlin_index.stripped_map.get(fp)
    if body is None:
        body = _kotlin_strip_comments_and_strings(state.file_map.get(fp, ""))
    body = re.sub(
        r"^[ \t]*(?:package|import)\b[^\n]*",
        "",
        body,
        flags=re.MULTILINE,
    )
    local_types = _kotlin_local_declared_types(body)
    votes: Set[str] = set()
    for use_member, receiver, dot_offset in _kotlin_dot_member_uses(body):
        if use_member != member:
            continue
        recv_type = _kotlin_receiver_type(
            receiver, member, pkg, state, body, dot_offset, local_types
        )
        if recv_type is None:
            continue
        owner = state.kotlin_index.ext_index.get((pkg, recv_type, member))
        if owner is not None and owner in owners:
            # Review #1: a class member of the receiver type wins over
            # the extension — this use site is not evidence for it.
            exists, _ret = _kotlin_member_return(
                state, pkg, recv_type, member
            )
            if not exists:
                votes.add(owner)
    return sorted(votes)


def _resolve_kotlin_extension_edges(
    state: _ImportResolutionState,
    fp: str,
    file_map: Dict[str, str],
    resolved_targets: List[str],
) -> None:
    """PASS 3b (G5b A'2): Resolve Kotlin extension member uses in-package.

    A `.member` use edges to the file declaring extension
    `(receiver, member)` when the receiver type is evidenced and the
    (package, receiver, member) owner is unique. Name-only attribution
    is forbidden: an ambiguous or unevidenced member gets no edge.
    """
    pkg = state.kotlin_index.file_packages.get(fp, "")
    if not pkg:
        return
    body_kt = state.kotlin_index.stripped_map.get(fp)
    if body_kt is None:
        body_kt = _kotlin_strip_comments_and_strings(file_map.get(fp, ""))
    body_kt = re.sub(
        r"^[ \t]*(?:package|import)\b[^\n]*",
        "",
        body_kt,
        flags=re.MULTILINE,
    )
    local_types = _kotlin_local_declared_types(body_kt)
    explicit_set = set(resolved_targets)
    targets: Set[str] = set()
    for member, receiver, dot_offset in _kotlin_dot_member_uses(body_kt):
        recv_type = _kotlin_receiver_type(
            receiver, member, pkg, state, body_kt, dot_offset, local_types
        )
        if recv_type is None:
            continue
        owner = state.kotlin_index.ext_index.get((pkg, recv_type, member))
        if owner is None or owner == fp or owner in explicit_set:
            continue
        # Review #1: a class member of the receiver type wins over an
        # extension of the same name — never edge to the extension.
        exists, _ret = _kotlin_member_return(state, pkg, recv_type, member)
        if exists:
            continue
        targets.add(owner)
    for target_fp in sorted(targets):
        _record_resolved_edge(
            state,
            fp,
            target_fp,
            "same_package",
            ["extension_ref"],
            resolved_targets,
        )


def _resolve_kotlin_same_package_edges(
    state: _ImportResolutionState,
    fp: str,
    file_map: Dict[str, str],
    resolved_targets: List[str],
) -> None:
    """PASS 3b: Resolve implicit Kotlin same-package symbol references."""
    pkg = state.kotlin_index.file_packages.get(fp, "")
    pkg_entries = state.kotlin_index.same_pkg_index.get(pkg)
    if not (pkg and pkg_entries):
        return
    body_kt = state.kotlin_index.stripped_map.get(fp)
    if body_kt is None:
        body_kt = _kotlin_strip_comments_and_strings(file_map.get(fp, ""))
    body_kt = re.sub(
        r"^[ \t]*(?:package|import)\b[^\n]*",
        "",
        body_kt,
        flags=re.MULTILINE,
    )
    tokens = set(
        re.findall(r"(?<!::)(?<![.\w])[A-Za-z_][A-Za-z0-9_]*\b", body_kt)
    )
    fun_call_tokens = set(
        re.findall(r"(?<!::)(?<![.\w])([A-Za-z_][A-Za-z0-9_]*)\s*\(", body_kt)
    )
    explicit_set = set(resolved_targets)
    same_pkg_targets: Set[str] = set()
    for sym, target_fp, kind in pkg_entries:
        if target_fp == fp or target_fp in explicit_set:
            continue
        if sym not in tokens:
            continue
        if kind == "fun" and sym not in fun_call_tokens:
            continue
        same_pkg_targets.add(target_fp)
    for target_fp in sorted(same_pkg_targets):
        _record_resolved_edge(
            state,
            fp,
            target_fp,
            "same_package",
            ["same_package_ref"],
            resolved_targets,
        )


def _rust_manifest_bins_for_file(
    file_path: str,
    state: _ImportResolutionState,
) -> Dict[str, str]:
    """Return `{bin_name: normalized_bin_file_path}` for nearest Cargo.toml."""
    directory = os.path.dirname(file_path)
    while True:
        fs_dir = os.path.abspath(directory) if directory else os.getcwd()
        manifest = os.path.join(fs_dir, "Cargo.toml")
        cached = state.rust_index.bin_cache.get(manifest)
        if cached is not None:
            return cached
        if os.path.isfile(manifest):
            try:
                with open(manifest, encoding="utf-8", errors="ignore") as f:
                    text = f.read()
            except OSError:
                state.rust_index.bin_cache[manifest] = {}
                return {}
            parsed = _rust_cargo_targets(text)
            bin_map: Dict[str, str] = {}
            pkg_name = str(parsed.get("package_name") or "")
            autobins = bool(parsed.get("autobins", True))
            main_rel = _normalize_path(os.path.join(directory, "src/main.rs")) if directory else "src/main.rs"
            for entry in parsed.get("bins", ()):
                bname = str(entry.get("name") or "")
                bpath = str(entry.get("path") or "")
                if bname:
                    if not bpath:
                        bpath = "src/main.rs" if bname == pkg_name else f"src/bin/{bname}.rs"
                    full = _normalize_path(os.path.join(directory, bpath)) if directory else _normalize_path(bpath)
                    if full in state.all_files_set:
                        bin_map[bname] = full
            if autobins and pkg_name and pkg_name not in bin_map and main_rel in state.all_files_set:
                bin_map[pkg_name] = main_rel
            state.rust_index.bin_cache[manifest] = bin_map
            return bin_map
        if not directory:
            return {}
        parent = os.path.dirname(directory)
        if parent == directory:
            return {}
        directory = parent


def _resolve_rust_cargo_bin_edges(
    state: _ImportResolutionState,
    fp: str,
    file_map: Dict[str, str],
    resolved_targets: List[str],
) -> None:
    """Resolve `env!("CARGO_BIN_EXE_<bin>")` in Rust integration tests to binary targets."""
    content = file_map.get(fp, "")
    if "CARGO_BIN_EXE_" not in content:
        return
    bin_refs = _rust_cargo_bin_exe_refs(content)
    if not bin_refs:
        return
    bin_map = _rust_manifest_bins_for_file(fp, state)
    existing = set(resolved_targets)
    for bname in bin_refs:
        target = bin_map.get(bname)
        if target and target != fp and target not in existing:
            state.non_cfg_test_targets.add(target)
            _record_resolved_edge(
                state,
                fp,
                target,
                "runtime",
                [f"cargo_bin_exe({bname})"],
                resolved_targets,
            )
            existing.add(target)


def _resolve_corpus_imports(
    all_files: List[str],
    file_map: Dict[str, str],
    file_imports: Dict[str, List[Dict[str, Any]]],
    state: _ImportResolutionState,
) -> Dict[str, List[str]]:
    """PASS 3: Resolve imports across all discovered files via extensible language dispatch."""
    resolved_imports: Dict[str, List[str]] = {}
    for fp in all_files:
        resolved_targets: List[str] = []
        for item in file_imports.get(fp, []):
            raw_import = item["raw_import"]
            language = item.get("language", source_language(fp))
            if raw_import.startswith(".") and language != "shell":
                _resolve_relative_import(state, fp, item, resolved_targets)
                continue
            resolver = _LANGUAGE_IMPORT_RESOLVERS.get(language, _resolve_alias_import)
            resolver(state, fp, item, resolved_targets)

        if fp.endswith(".kt"):
            _resolve_kotlin_same_package_edges(state, fp, file_map, resolved_targets)
            _resolve_kotlin_extension_edges(state, fp, file_map, resolved_targets)
        elif fp.endswith(".rs"):
            _resolve_rust_cargo_bin_edges(state, fp, file_map, resolved_targets)
        resolved_imports[fp] = resolved_targets
    return resolved_imports


def _kotlin_variant_path_pair(a: str, b: str) -> bool:
    """True when two files are plausibly build variants of one FQN.

    Same length, identical segments except exactly one, and that
    segment sits directly under a source-set root (`src`, `kotlin`,
    or `java`): Gradle layout src/debug vs src/release, or a
    simplified kotlin/<variant> layout. Separate modules differ in a
    module segment, not under a source-set root, so they are not
    variants of each other.
    """
    sa = a.replace(os.sep, "/").split("/")
    sb = b.replace(os.sep, "/").split("/")
    if len(sa) != len(sb):
        return False
    diffs = [i for i, (x, y) in enumerate(zip(sa, sb)) if x != y]
    if len(diffs) != 1:
        return False
    i = diffs[0]
    return i > 0 and sa[i - 1] in ("src", "kotlin", "java")


def _annotate_variant_shadows(
    node_metadata: Dict[str, Dict[str, Any]],
    kotlin_index: _KotlinCorpusIndex,
) -> None:
    """PASS 4b (G5b B1): Mark build-variant shadows on node metadata.

    A file whose (package, top-level type) FQN is also declared by a
    LIVE file (fan_in > 0 or entrypoint) is a variant shadow of that
    file, not an orphan — but only when the two paths are a variant
    pair (review #2): same module, differing in exactly one segment
    under a source-set root. When every twin is itself unreferenced,
    none is marked — all stay orphans (fail closed).
    """
    for (_pkg, _typename), owners in kotlin_index.fqn_index.items():
        live = sorted(
            o for o in owners
            if o in node_metadata
            and (node_metadata[o].get("fan_in", 0) > 0
                 or node_metadata[o].get("is_entrypoint"))
        )
        if not live:
            continue
        for owner in owners:
            if owner in live or owner not in node_metadata:
                continue
            twin = next(
                (l for l in live if _kotlin_variant_path_pair(owner, l)),
                None,
            )
            if twin is not None:
                node_metadata[owner]["variant_shadow_of"] = twin


def _annotate_ambiguous_variant_groups(
    node_metadata: Dict[str, Dict[str, Any]],
    ambiguous_edges: List[Dict[str, Any]],
) -> None:
    """Mark files referenced only through ambiguous edges.

    `fan_in` stays certain-edges-only; the potential reference is
    explicit metadata so orphan/test/cycle consumers can report the
    file as potentially referenced while liveness stays unproven.
    Variant-twin and dynamic-import-basename edges annotate separate
    fields; `fan_in_ambiguous` counts distinct importers across both.
    """
    referenced_by: Dict[str, Set[str]] = {}
    variant_by: Dict[str, Set[str]] = {}
    variant_candidates: Dict[str, List[str]] = {}
    dynamic_by: Dict[str, Set[str]] = {}
    dynamic_candidates: Dict[str, List[str]] = {}
    dynamic_reasons: Dict[str, Set[str]] = {}
    shell_by: Dict[str, Set[str]] = {}
    shell_candidates: Dict[str, List[str]] = {}
    for edge in ambiguous_edges:
        target = edge["target"]
        referenced_by.setdefault(target, set()).add(edge["source"])
        if edge.get("resolution") == "ambiguous_shell_dynamic_path":
            shell_by.setdefault(target, set()).add(edge["source"])
            shell_candidates[target] = list(edge["candidates"])
        elif edge.get("resolution") == "ambiguous_dynamic_import_basename":
            dynamic_by.setdefault(target, set()).add(edge["source"])
            dynamic_candidates[target] = list(edge["candidates"])
            if edge.get("reason"):
                dynamic_reasons.setdefault(target, set()).add(
                    edge["reason"]
                )
        else:
            variant_by.setdefault(target, set()).add(edge["source"])
            variant_candidates[target] = list(edge["candidates"])
    for target, importers in referenced_by.items():
        meta = node_metadata.get(target)
        if meta is None:
            continue
        meta["fan_in_ambiguous"] = len(importers)
        if target in variant_by:
            meta["variant_group_candidates"] = variant_candidates[target]
            meta["variant_group_referenced_by"] = sorted(variant_by[target])
        if target in dynamic_by:
            meta["dynamic_import_candidates"] = dynamic_candidates[target]
            meta["dynamic_import_referenced_by"] = sorted(dynamic_by[target])
            meta["dynamic_import_reasons"] = sorted(
                dynamic_reasons.get(target, set())
            )
        if target in shell_by:
            meta["shell_dynamic_candidates"] = shell_candidates[target]
            meta["shell_dynamic_referenced_by"] = sorted(shell_by[target])


_JS_FILE_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
                       ".mts", ".cts")


def _dynamic_import_ambiguous_edges(
    all_files: List[str],
    file_map: Dict[str, str],
    certain_edges: List[Tuple[str, str]],
) -> List[Dict[str, Any]]:
    """Ambiguous candidate edges from dynamic-import basename literals.

    ``import(path.join(dir, 'node.mjs'))`` proves a same-named module
    is loaded from a computed directory, not which same-named file.
    Every in-repo file with that basename is a labeled candidate in
    `ambiguous_edges`, outside the certain graph — even a single
    candidate, because the computed directory may point outside the
    repo. Targets already certain-edge targets of the same source
    are not re-recorded as ambiguous. Each edge carries its
    evidence `reason`: `dynamic_import` (literal inside an
    import(...) — a load is proven) versus
    `path_composition_only` (bare path.join/resolve — a composed
    path, possibly only an existence check, weaker).
    """
    by_basename: Dict[str, List[str]] = {}
    for fp in all_files:
        by_basename.setdefault(os.path.basename(fp), []).append(fp)
    certain = set(certain_edges)
    edges: List[Dict[str, Any]] = []
    for fp in all_files:
        if not fp.lower().endswith(_JS_FILE_EXTENSIONS):
            continue
        for basename, reason in _dynamic_import_basename_refs(
            file_map[fp]
        ):
            candidates = sorted(
                c for c in by_basename.get(basename, []) if c != fp
            )
            candidates = [
                c for c in candidates if (fp, c) not in certain
            ]
            for target in candidates:
                edges.append({
                    "source": fp,
                    "target": target,
                    "resolution": "ambiguous_dynamic_import_basename",
                    "reason": reason,
                    "candidates": candidates,
                    "raw_import": basename,
                    "import_nature": "runtime",
                })
    return edges


_SHELL_FILE_EXTENSIONS = (".sh", ".bash")


def _shell_dynamic_ambiguous_edges(
    all_files: List[str],
    file_map: Dict[str, str],
    certain_edges: List[Tuple[str, str]],
) -> List[Dict[str, Any]]:
    """Ambiguous candidate edges from computed shell script paths.

    ``bash "$DIR/helper.sh"`` proves a same-named script runs from a
    computed directory, not which same-named file. Every in-repo
    file with that basename is a labeled candidate in
    `ambiguous_edges`, outside the certain graph — even a single
    candidate, because the computed directory may point outside the
    repo. Targets already certain-edge targets of the same source
    are not re-recorded as ambiguous.
    """
    by_basename: Dict[str, List[str]] = {}
    for fp in all_files:
        by_basename.setdefault(os.path.basename(fp), []).append(fp)
    certain = set(certain_edges)
    edges: List[Dict[str, Any]] = []
    for fp in all_files:
        if not fp.lower().endswith(_SHELL_FILE_EXTENSIONS):
            continue
        basenames = {
            item["shell_dynamic_basename"]
            for item in _parse_shell_references(file_map[fp])
            if item.get("shell_dynamic_basename")
        }
        for basename in sorted(basenames):
            candidates = sorted(
                c for c in by_basename.get(basename, []) if c != fp
            )
            candidates = [
                c for c in candidates if (fp, c) not in certain
            ]
            for target in candidates:
                edges.append({
                    "source": fp,
                    "target": target,
                    "resolution": "ambiguous_shell_dynamic_path",
                    "reason": "dynamic_shell_path",
                    "candidates": candidates,
                    "raw_import": basename,
                    "import_nature": "script_reference",
                })
    return edges


def _annotate_entrypoint_candidates(
    all_files: List[str],
    file_map: Dict[str, str],
    node_metadata: Dict[str, Dict[str, Any]],
) -> None:
    """Mark unreferenced JS/TS files carrying a CLI content signal.

    Only fan_in=0 non-entrypoint non-test files: an imported file's
    argv read or top-level call is library behavior. The result is a
    declared candidate class, not an entrypoint claim. Shell files
    join with their own signal: shebang and/or executable bit.
    """
    for fp in all_files:
        is_shell = fp.lower().endswith(_SHELL_FILE_EXTENSIONS)
        if not is_shell and not fp.lower().endswith(_JS_FILE_EXTENSIONS):
            continue
        meta = node_metadata[fp]
        if (
            meta.get("fan_in", 0) != 0
            or meta.get("is_entrypoint")
            or meta.get("is_test")
        ):
            continue
        if is_shell:
            reason = _shell_entrypoint_candidate(
                file_map[fp], os.access(fp, os.X_OK)
            )
        else:
            reason = _cli_entrypoint_candidate(file_map[fp])
        if reason:
            meta["entrypoint_candidate"] = reason


def _finalize_edge_metadata(
    raw_edges: List[Tuple[str, str]],
    resolved_edge_natures: Dict[Tuple[str, str], List[str]],
    resolved_edge_usages: Dict[Tuple[str, str], List[str]],
) -> Tuple[List[Tuple[str, str]], Dict[str, str], List[Dict[str, Any]]]:
    """Deduplicate edges and aggregate edge_natures and semantic edge_details."""
    edges = sorted(set(raw_edges))
    edge_natures: Dict[str, str] = {}
    for edge in edges:
        u, v = edge
        natures = resolved_edge_natures.get(edge, [])
        if "runtime" in natures:
            nature = "runtime"
        elif "script_reference" in natures:
            nature = "script_reference"
        elif "type_only" in natures:
            nature = "type_only"
        elif "same_package" in natures:
            nature = "same_package"
        else:
            nature = "runtime"
        edge_natures[f"{u} -> {v}"] = nature

    edge_details = [
        {
            "source": u,
            "target": v,
            "import_nature": edge_natures.get(f"{u} -> {v}", "runtime"),
            # Every nature seen on this edge before aggregation, so a
            # value+type importer is not flattened to plain runtime.
            "import_natures": sorted(set(resolved_edge_natures.get((u, v), [])))
            or [edge_natures.get(f"{u} -> {v}", "runtime")],
            "semantic_usages": sorted(set(resolved_edge_usages.get((u, v), []))),
        }
        for u, v in edges
    ]
    return edges, edge_natures, edge_details


def _compute_degree_metrics(
    all_files: List[str],
    edges: List[Tuple[str, str]],
    node_metadata: Dict[str, Dict[str, Any]],
) -> None:
    """PASS 4: Populate fan_in and fan_out on each node's metadata entry."""
    fan_in: Dict[str, int] = {}
    fan_out: Dict[str, int] = {}
    for src, tgt in edges:
        fan_out[src] = fan_out.get(src, 0) + 1
        fan_in[tgt] = fan_in.get(tgt, 0) + 1
    for fp in all_files:
        node_metadata[fp]["fan_in"] = fan_in.get(fp, 0)
        node_metadata[fp]["fan_out"] = fan_out.get(fp, 0)


def _extract_corpus_type_shapes(
    all_files: List[str],
    file_map: Dict[str, str],
    derived_facts: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Dict[str, List[str]]]:
    """PASS 6: Two-pass type/interface shape extraction with cross-file inheritance.

    Per-file raw shapes/inheritance come from derived facts (cached
    or computed here); both passes are then pure propagation over
    those facts, identical to re-extracting with known shapes.
    """
    type_shapes: Dict[str, Dict[str, List[str]]] = {}
    known_global_shapes: Dict[str, Set[str]] = {}
    raw_by_file: Dict[str, Tuple[Dict[str, Set[str]], Dict[str, List[str]]]] = {}

    for fp in all_files:
        facts = (derived_facts or {}).get(fp)
        if facts is None:
            facts = derived_file_facts(file_map[fp], fp)
        raw = {
            name: set(props)
            for name, props in (facts.get("type_shapes") or {}).items()
        }
        if not raw:
            continue
        inheritance = {
            name: list(parents)
            for name, parents in (facts.get("type_inheritance") or {}).items()
        }
        raw_by_file[fp] = (raw, inheritance)
        for sname, sprops in _propagate_type_shapes(raw, inheritance).items():
            if sname not in known_global_shapes:
                known_global_shapes[sname] = set(sprops)
            else:
                known_global_shapes[sname].update(sprops)

    for fp, (raw, inheritance) in raw_by_file.items():
        shapes = _propagate_type_shapes(raw, inheritance, known_global_shapes)
        if shapes:
            type_shapes[fp] = {
                name: sorted(props) for name, props in shapes.items()
            }
    return type_shapes


def _coverage_block(
    *,
    scan_root_norm: str,
    accounting: Optional[Dict[str, Any]],
    collect_facts: Dict[str, Any],
    excluded_by_calibration: List[str],
    graph_files: List[str],
    ignore_dirs: Set[str],
) -> Dict[str, Any]:
    """Assemble the coverage accounting block for one graph build.

    Invariant: files_discovered = files_analyzed + files_excluded +
    files_failed. ``files_discovered`` is the candidate count from
    discovery accounting when available (filesystem or cache caller),
    so the invariant is a real check, not a definition. A snapshot
    supplied without accounting synthesizes the candidate count from
    its own keys and declares the unsupported-extension count
    unknown instead of inventing it.
    """
    excluded: Dict[str, List[str]] = {}
    failed: Dict[str, List[str]] = {}

    def _merge(target: Dict[str, List[str]], source: Any) -> None:
        if not isinstance(source, dict):
            return
        for reason, paths in source.items():
            if isinstance(paths, list) and paths:
                target.setdefault(str(reason), []).extend(str(p) for p in paths)

    if accounting:
        _merge(excluded, accounting.get("excluded"))
        _merge(failed, accounting.get("failed"))
    _merge(excluded, collect_facts.get("excluded"))
    _merge(failed, collect_facts.get("failed"))
    if collect_facts.get("read_failed"):
        failed.setdefault("read_failed", []).extend(collect_facts["read_failed"])
    if excluded_by_calibration:
        excluded.setdefault("calibration_exclude_paths", []).extend(
            excluded_by_calibration
        )
    # A file can match several reasons, within one category or across
    # both (e.g. calibration-excluded and parse-failed). Category
    # totals count each file once: excluded wins over failed, and
    # analyzed excludes both, so the three categories are disjoint
    # and the invariant survives overlap. Per-reason counts stay
    # multi-label (a file appears under every reason it matched), so
    # they may sum above the category total — declared in definition.
    if collect_facts.get("parse_failed"):
        failed.setdefault("parse_failed", []).extend(collect_facts["parse_failed"])
    excluded_paths = {p for paths in excluded.values() for p in paths}
    failed = {
        reason: [p for p in paths if p not in excluded_paths]
        for reason, paths in failed.items()
    }
    failed_paths = {p for paths in failed.values() for p in paths}

    graph_set = set(graph_files)
    analyzed = len(graph_set - excluded_paths - failed_paths)
    files_excluded = len(excluded_paths)
    files_failed = len(failed_paths)
    if accounting and isinstance(accounting.get("candidate_files"), int):
        discovered = int(accounting["candidate_files"])
        accounting_available = True
    else:
        discovered = analyzed + files_excluded + files_failed
        accounting_available = False

    def _by_reason(source: Dict[str, List[str]]) -> Dict[str, Any]:
        return {
            reason: {
                "count": len(sorted(set(paths))),
                "examples": [
                    _repo_relative_path(p, scan_root_norm)
                    for p in sorted(set(paths))[:_COVERAGE_EXAMPLE_LIMIT]
                ],
            }
            for reason, paths in sorted(source.items())
            if paths
        }

    if accounting:
        unsupported: Dict[str, Any] = {
            "count": int(accounting.get("unsupported_extension_count", 0)),
            "examples": [
                _repo_relative_path(p, scan_root_norm)
                for p in accounting.get("unsupported_extension_examples", [])
            ],
        }
    else:
        unsupported = {"count": None, "examples": []}

    return {
        "definition": (
            "files_discovered counts candidate files outside ignored "
            "and dot-prefixed directories whose name ends with a "
            "supported source extension; files_analyzed entered the "
            "graph and were read (Python parse failures are counted "
            "as failed, not analyzed — the file remains a graph node, "
            "its edges may be empty; failed is a coverage count, not "
            "removal from the graph); unsupported-extension files "
            "are outside files_discovered and counted separately. "
            "A file matching several reasons is counted once in its "
            "category total (excluded wins over failed); per-reason "
            "counts are multi-label and may sum above the total. "
            "Invariant: files_discovered = files_analyzed + "
            "files_excluded + files_failed, checked in "
            "invariant_holds (formal check 2026-12-21: it stands "
            "on candidate_files equalling the partitioned union, "
            "so it is verified here, not assumed)."
        ),
        # None when discovered was synthesized from the sum: there
        # is no independent accounting to verify against.
        "invariant_holds": (
            discovered == analyzed + files_excluded + files_failed
            if accounting_available else None
        ),
        "accounting_available": accounting_available,
        "ignore_dirs": sorted(
            (accounting or {}).get("ignore_dirs") or ignore_dirs
        ),
        "dot_dirs_pruned": True,
        "files_discovered": discovered,
        "files_analyzed": analyzed,
        "files_excluded": files_excluded,
        "files_failed": files_failed,
        "excluded_by_reason": _by_reason(excluded),
        "failed_by_reason": _by_reason(failed),
        "unsupported_extension": unsupported,
        "parse_failure_detection": (
            "python_ast_only; other languages use heuristic regex "
            "extraction with no parse-failure signal, so a malformed "
            "non-Python file can still count as analyzed"
        ),
    }


def build_shared_graph(
    scan_root: str = ".",
    ignore_dirs: Optional[Set[str]] = None,
    _file_snapshot: Optional[Dict[str, Dict[str, Any]]] = None,
    include_tool_source: bool = False,
    _calibration_discovered_paths: Optional[Sequence[str]] = None,
    _coverage_accounting: Optional[Dict[str, Any]] = None,
    _calibration_excluded_paths: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """
    Bangun SharedGraph dari satu discovery pass atau snapshot tervalidasi.

    Discovery filesystem tetap terpusat di modul ini. Semua analyzer
    mengonsumsi output fungsi ini dan tidak melakukan scan sendiri.
    """
    if ignore_dirs is None:
        ignore_dirs = set(DEFAULT_IGNORE_DIRS)
    else:
        ignore_dirs = set(ignore_dirs)

    scan_root_norm = _normalize_path(scan_root)
    calibration_state = _load_project_calibration(scan_root)
    cal_config = (
        calibration_state.get("config")
        if calibration_state and calibration_state.get("valid")
        else None
    )
    if cal_config:
        ignore_dirs = ignore_dirs | set(cal_config.get("ignore_dirs", []))

    alias_rules = _load_alias_rules([scan_root_norm, "."])
    if cal_config and cal_config.get("import_aliases"):
        cal_aliases = _calibration_alias_rules(cal_config, scan_root_norm)
        alias_rules = sorted(
            cal_aliases + alias_rules,
            key=lambda rule: (
                len(rule.get("prefix", rule.get("pattern", ""))),
                rule.get("source", ""),
            ),
            reverse=True,
        )

    all_files, file_map, file_imports, collect_facts = _collect_corpus_sources(
        scan_root, ignore_dirs, _file_snapshot, include_tool_source
    )
    pre_exclude_files = list(all_files)
    excluded_by_calibration: List[str] = []
    if cal_config and cal_config.get("exclude_paths"):
        all_files, excluded_by_calibration = _filter_excluded_paths(
            all_files, scan_root_norm, cal_config
        )
        for ex_fp in excluded_by_calibration:
            file_map.pop(ex_fp, None)
            file_imports.pop(ex_fp, None)
    if _calibration_excluded_paths:
        # Cache caller pre-filtered these before the snapshot, so
        # they never reach the filter above; without merging them
        # here, calibration.excluded_count read 0 on the cached path
        # while mode=off reported the real count (grill falsifier:
        # hit graph identical to off, calibration change included).
        seen_excluded = set(excluded_by_calibration)
        for ex_fp in _calibration_excluded_paths:
            if ex_fp not in seen_excluded:
                excluded_by_calibration.append(ex_fp)
                seen_excluded.add(ex_fp)
    all_files_set = set(all_files)

    derived_facts = {
        fp: record["derived_facts"]
        for fp, record in (_file_snapshot or {}).items()
        if isinstance(record, dict)
        and isinstance(record.get("derived_facts"), dict)
    }
    kotlin_index = _build_kotlin_index(
        all_files,
        file_map,
        scan_root_norm=scan_root_norm,
        ignore_dirs=ignore_dirs,
        derived_facts=derived_facts,
    )
    rust_index = _build_rust_index(all_files, file_map)

    node_metadata = _build_node_metadata_table(
        scan_root_norm,
        all_files,
        all_files_set,
        file_map,
        ignore_dirs,
        calibration_config=cal_config,
    )

    resolution_state = _ImportResolutionState(
        scan_root_norm=scan_root_norm,
        all_files_set=all_files_set,
        file_map=file_map,
        alias_rules=alias_rules,
        kotlin_index=kotlin_index,
        rust_index=rust_index,
        edges=[],
        ambiguous_edges=[],
        unresolved_imports=[],
        external_imports=[],
        resolved_edge_natures={},
        resolved_edge_usages={},
        cfg_test_mod_targets=set(),
        non_cfg_test_targets=set(),
    )
    resolved_imports = _resolve_corpus_imports(
        all_files, file_map, file_imports, resolution_state
    )
    for _cfg_tgt in resolution_state.cfg_test_mod_targets - resolution_state.non_cfg_test_targets:
        if _cfg_tgt in node_metadata:
            node_metadata[_cfg_tgt]["is_test"] = True
            node_metadata[_cfg_tgt].pop("has_inline_tests", None)
    edges, edge_natures, edge_details = _finalize_edge_metadata(
        resolution_state.edges,
        resolution_state.resolved_edge_natures,
        resolution_state.resolved_edge_usages,
    )

    _compute_degree_metrics(all_files, edges, node_metadata)
    resolution_state.ambiguous_edges.extend(
        _dynamic_import_ambiguous_edges(all_files, file_map, edges)
    )
    resolution_state.ambiguous_edges.extend(
        _shell_dynamic_ambiguous_edges(all_files, file_map, edges)
    )
    _annotate_variant_shadows(node_metadata, kotlin_index)
    _annotate_ambiguous_variant_groups(
        node_metadata, resolution_state.ambiguous_edges
    )
    _annotate_entrypoint_candidates(all_files, file_map, node_metadata)
    # B2 config class: separate accounting outside the code
    # invariant. A literal Makefile/config reference to a shell
    # script raises it from entrypoint candidate to referenced
    # (closes the B1 limit); code counts do not move.
    _code_texts = {
        _repo_relative_path(fp, scan_root_norm): file_map[fp]
        for fp in all_files
    }
    _shell_rels = {
        _repo_relative_path(fp, scan_root_norm)
        for fp in all_files
        if fp.endswith((".sh", ".bash"))
    }
    config_coverage = _build_config_coverage(
        scan_root, ignore_dirs, _code_texts, _shell_rels
    )
    for fp in all_files:
        _hits = config_coverage["shell_references"].get(
            _repo_relative_path(fp, scan_root_norm)
        )
        if _hits:
            node_metadata[fp]["config_referenced_by"] = _hits
    boundaries, file_to_boundary = _detect_boundaries(all_files, scan_root)
    type_shapes = _extract_corpus_type_shapes(all_files, file_map, derived_facts)

    result = {
        "schema_version": SCHEMA_VERSION,
        "scan_root": scan_root_norm,
        "scan_timestamp": (
            datetime.datetime.now(datetime.timezone.utc)
            .isoformat()
            .replace("+00:00", "Z")
        ),

        # Core topology
        "vertices": sorted(all_files),
        "edges": edges,
        "edge_natures": edge_natures,
        "edge_details": edge_details,
        "file_map": file_map,
        "node_metadata": node_metadata,

        # Import resolution
        "resolved_imports": resolved_imports,
        # Potential group-level dependencies (variant twins), kept out
        # of the certain `edges` graph; resolution is explicit.
        "ambiguous_edges": sorted(
            resolution_state.ambiguous_edges,
            key=lambda e: (e["source"], e["target"], e["raw_import"]),
        ),
        "unresolved_imports": resolution_state.unresolved_imports,
        "external_imports": resolution_state.external_imports,

        # Boundaries
        "boundaries": boundaries,
        "file_to_boundary": file_to_boundary,

        # Type shapes
        "type_shapes": type_shapes,

        # Summary
        "summary": {
            "total_files": len(all_files),
            "total_edges": len(edges),
            "runtime_edge_count": sum(1 for (u, v) in edges if edge_natures.get(f"{u} -> {v}", "runtime") == "runtime"),
            "type_only_edge_count": sum(1 for (u, v) in edges if edge_natures.get(f"{u} -> {v}", "runtime") == "type_only"),
            "same_package_edge_count": sum(1 for (u, v) in edges if edge_natures.get(f"{u} -> {v}", "runtime") == "same_package"),
            "script_reference_edge_count": sum(1 for (u, v) in edges if edge_natures.get(f"{u} -> {v}", "runtime") == "script_reference"),
            "total_boundaries": len(boundaries),
            "total_type_shapes": sum(len(v) for v in type_shapes.values()),
            "total_unresolved": len(resolution_state.unresolved_imports),
            "ambiguous_edge_count": len(resolution_state.ambiguous_edges),
            "total_external": len(resolution_state.external_imports),
            "alias_rules_count": len(alias_rules),
            "entrypoint_count": sum(
                1 for m in node_metadata.values() if m.get("is_entrypoint")
            ),
            "test_file_count": sum(
                1 for m in node_metadata.values() if m.get("is_test")
            ),
        },
    }
    result["coverage"] = _coverage_block(
        scan_root_norm=scan_root_norm,
        accounting=_coverage_accounting or collect_facts.get("accounting"),
        collect_facts=collect_facts,
        excluded_by_calibration=excluded_by_calibration,
        graph_files=all_files,
        ignore_dirs=ignore_dirs,
    )
    result["coverage"]["config"] = config_coverage
    if calibration_state is not None:
        if cal_config is not None:
            audit_source_paths = (
                list(_calibration_discovered_paths)
                if _calibration_discovered_paths is not None
                else pre_exclude_files
            )
            audit_rels = [_repo_relative_path(fp, scan_root_norm) for fp in audit_source_paths]
            audit = _audit_calibration_rules(cal_config, audit_rels, scan_root=scan_root_norm)
            result["calibration"] = {
                "schema_version": calibration_state["config"]["schema_version"],
                "present": True,
                "valid": True,
                "path": calibration_state["path"],
                "digest": calibration_state["digest"],
                "counts": audit["counts"],
                "matched_files": audit["matched_files"],
                "stale_rules": audit["stale_rules"],
                "stale_count": audit["stale_count"],
                "excluded_count": len(excluded_by_calibration),
                "suppress_findings": cal_config.get("suppress_findings", []),
                "policy_rules": cal_config.get("policy_rules", []),
            }
        else:
            result["calibration"] = {
                "present": True,
                "valid": False,
                "path": calibration_state.get("path"),
                "digest": calibration_state.get("digest"),
                "error": calibration_state.get("error"),
            }
    if include_tool_source:
        result["source_ownership_policy"] = {
            "tool_source_included": True,
            "default_global_scan_excludes_tool_implementation": True,
            "experimental_python_enabled": True,
        }
    return result


if __name__ == "__main__":
    import sys
    root = sys.argv[1] if len(sys.argv) > 1 else "."
    graph = build_shared_graph(root)
    # Jangan print file_map (terlalu besar), hapus untuk output
    output = {k: v for k, v in graph.items() if k != "file_map"}
    print(json.dumps(output, indent=2))
