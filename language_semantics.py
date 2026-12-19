"""Shared source-language semantics for the portable PLW kernel.

The module centralizes path/import resolution that used to be duplicated across
``core.shared_graph`` and ``codebase.file_scanner``.  It also provides the
minimal Python AST frontend needed for PLW to map its own implementation.

It is deliberately stdlib-only and does not perform code execution.
"""

from __future__ import annotations

import ast
import functools
import json
import os
import re
import xml.etree.ElementTree as ET
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

JS_SOURCE_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts")
PYTHON_SOURCE_EXTENSIONS = (".py",)
# K5: Kotlin joins the DEFAULT source contract (unlike Python, there is no
# self-host hazard: PLW itself has no .kt files). Gradle scripts (.kts) stay
# out on purpose — they are build configuration, not app source.
KOTLIN_SOURCE_EXTENSIONS = (".kt",)
# R1: Rust joins the DEFAULT source contract on the same argument (PLW
# itself has no .rs files). Build scripts (build.rs) are ordinary source:
# they live in the crate like any module, so they stay in.
RUST_SOURCE_EXTENSIONS = (".rs",)
# B1 (Graphify grill): shell scripts are a source class — real
# entrypoints that reference each other (source/bash/exec/path call).
# They join discovery/coverage like any source file; their edges are
# `script_reference`, never imports, and an unreferenced executable or
# shebang shell file is an entrypoint_candidate, not a proven
# entrypoint and not a blind orphan. JSON/YAML config stays out
# (separate grill: config is referenced, not code).
SHELL_SOURCE_EXTENSIONS = (".sh", ".bash")
SOURCE_EXTENSIONS = (
    JS_SOURCE_EXTENSIONS
    + PYTHON_SOURCE_EXTENSIONS
    + KOTLIN_SOURCE_EXTENSIONS
    + RUST_SOURCE_EXTENSIONS
    + SHELL_SOURCE_EXTENSIONS
)
# Legacy alias retained for callers that still import EXPERIMENTAL_SOURCE_EXTENSIONS.
EXPERIMENTAL_SOURCE_EXTENSIONS = SOURCE_EXTENSIONS
JS_RESOLUTION_EXTENSIONS = JS_SOURCE_EXTENSIONS
PYTHON_RESOLUTION_EXTENSIONS = PYTHON_SOURCE_EXTENSIONS
KOTLIN_RESOLUTION_EXTENSIONS = KOTLIN_SOURCE_EXTENSIONS

# TypeScript ESM: source files import the compiled name (`./framing.js`)
# while the file on disk is the `.ts` source (G3a). One-directional — a
# `.ts` literal never maps back to `.js`.
_TS_COMPILED_TO_SOURCE_EXTENSIONS = {
    ".js": ".ts",
    ".jsx": ".tsx",
    ".mjs": ".mts",
    ".cjs": ".cts",
}


_TOOL_IMPLEMENTATION_ROOT = os.path.abspath(os.path.dirname(__file__))

def is_tool_implementation_path(path: str) -> bool:
    """Return True when *path* belongs to this PLW implementation tree.

    The experimental Python frontend is intentionally capable of mapping PLW
    itself, but ordinary/global scans must not silently absorb the tool
    implementation into the user's corpus.  Self-hosting callers opt in
    explicitly at the graph/analyzer boundary.
    """
    candidate = os.path.abspath(str(path))
    try:
        return os.path.commonpath([candidate, _TOOL_IMPLEMENTATION_ROOT]) == _TOOL_IMPLEMENTATION_ROOT
    except ValueError:
        return False

_EXPLICIT_INTERNAL_CORPUS_ROOTS = (
    os.path.join(_TOOL_IMPLEMENTATION_ROOT, "fixtures_min"),
)

def _is_within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([os.path.abspath(path), os.path.abspath(root)]) == os.path.abspath(root)
    except ValueError:
        return False

def source_path_allowed(
    path: str,
    *,
    include_tool_source: bool = False,
    scan_root: Optional[str] = None,
) -> bool:
    """Apply the product/self-host ownership boundary to one source path.

    Internal fixture corpora remain scannable when they are the explicit scan
    root.  This keeps regression/demo targets usable without letting a broad
    repository scan absorb PLW's own implementation.
    """
    if include_tool_source or not is_tool_implementation_path(path):
        return True
    if scan_root:
        scan_abs = os.path.abspath(str(scan_root))
        if any(_is_within(scan_abs, corpus_root) for corpus_root in _EXPLICIT_INTERNAL_CORPUS_ROOTS):
            return True
    return False


@functools.lru_cache(maxsize=32768)
def normalize_path(value: str) -> str:
    """Normalize a path spelling; pure, so bounded-memoized (perf A1).

    One warm topology run called this 220k times for 12.9k distinct
    arguments (profile 2026-12-18); the bound caps memory in long
    processes at a few MB of short strings.
    """
    normalized = os.path.normpath(value).replace("\\", "/")
    if normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized


def source_language(path: str) -> str:
    p = str(path)
    if p.endswith(PYTHON_SOURCE_EXTENSIONS):
        return "python"
    if p.endswith(KOTLIN_SOURCE_EXTENSIONS):
        return "kotlin"
    if p.endswith(RUST_SOURCE_EXTENSIONS):
        return "rust"
    if p.endswith(SHELL_SOURCE_EXTENSIONS):
        return "shell"
    return "javascript"


def source_extensions(*, include_python: bool = False) -> tuple[str, ...]:
    """Return the active source-extension contract.

    Stable/default callers see the TS/JS + Kotlin + Rust boundary (Kotlin
    joined the default in K5, Rust in R1; .kts Gradle scripts stay out).
    Python is exposed only through an explicit experimental/self-host path.
    The experimental set is the stable boundary plus Python; it never drops
    a stable extension.
    """
    return EXPERIMENTAL_SOURCE_EXTENSIONS if include_python else SOURCE_EXTENSIONS


DECLARATION_FILE_EXTENSIONS = (".d.ts", ".d.mts", ".d.cts")
_MINIFIED_ASSET_EXTENSIONS = (".min.js", ".min.mjs", ".min.cjs", ".min.css")
_GENERATED_HEADER_MARKERS = (
    "/* @ts-self-types=",
    "@generated",
    "Code generated",
    "DO NOT EDIT",
    "Generated by ",
    "auto-generated",
    "Auto-generated",
    "this.__wbg_ptr",
    "wasm.__wbg_",
    "__wbindgen_",
)


def is_declaration_file(filename: str) -> bool:
    return str(filename).lower().endswith(DECLARATION_FILE_EXTENSIONS)


def is_generated_or_vendored_asset(rel_path: str, content: str = "") -> bool:
    """Return True for declaration files, static public assets, minified bundles, and generated glue.

    Deliberately excludes bare ``"wasm-bindgen"`` so hand-written adapter wrappers
    that mention wasm-bindgen in JSDoc comments (for example ``node.mjs``) remain
    in scope.
    """
    norm = normalize_path(str(rel_path)).lstrip("./")
    lower = norm.lower()
    if is_declaration_file(lower):
        return True
    if lower == "public/assets" or lower.startswith("public/assets/") or "/public/assets/" in lower:
        return True
    if lower.endswith(_MINIFIED_ASSET_EXTENSIONS):
        return True
    if content:
        if lower.endswith(".py"):
            py_markers = ("@generated", "Code generated", "DO NOT EDIT", "Generated by ", "auto-generated", "Auto-generated")
            for line in content.splitlines()[:25]:
                stripped = line.strip()
                if stripped.startswith("#") and any(marker in stripped for marker in py_markers):
                    return True
        else:
            head = content[:8192]
            if any(marker in head for marker in _GENERATED_HEADER_MARKERS):
                return True
    return False


def is_source_file(filename: str, *, include_python: bool = False) -> bool:
    if is_declaration_file(filename):
        return False
    return filename.endswith(source_extensions(include_python=include_python))


_JS_COMMENT_REGEX = re.compile(r"//[^\n]*|/\*[\s\S]*?\*/")


def _replace_js_comment(match: re.Match[str]) -> str:
    text = match.group(0)
    if text.startswith("/*"):
        nl_count = text.count("\n")
        return ("\n" * nl_count) if nl_count else " "
    return ""


def strip_js_comments(content: str) -> str:
    return _JS_COMMENT_REGEX.sub(_replace_js_comment, content)


def classify_js_import_nature(stmt: str) -> str:
    stmt_clean = " ".join(stmt.strip().split())
    if re.search(r"^(?:import|export)\s+type\b", stmt_clean):
        return "type_only"
    brace_match = re.search(r"\{([^}]+)\}", stmt_clean)
    if brace_match:
        raw_items = brace_match.group(1).split(",")
        specifiers = [s.strip() for s in raw_items if s.strip()]
        if specifiers and all(re.match(r"^type\s+[A-Za-z0-9_$]", s) for s in specifiers):
            return "type_only"
    return "runtime"


def resolve_relative_import_path(base_file: str, import_path: str) -> str:
    """Resolve slash-form relative imports against an importer path.

    Python relative imports are normalized to ``./foo`` / ``../foo`` by the
    AST frontend before reaching this helper.
    """
    if not import_path.startswith("."):
        return normalize_path(import_path)

    base_dir = os.path.dirname(base_file)
    parts = base_dir.split("/") if base_dir else []
    for segment in import_path.split("/"):
        if segment == "..":
            if parts:
                parts.pop()
        elif segment and segment != ".":
            parts.append(segment)
    return normalize_path("/".join(parts))


def candidate_targets(resolved_base: str, language: str = "javascript") -> List[str]:
    candidates: List[str] = []
    seen: Set[str] = set()

    def add(candidate: str) -> None:
        candidate = normalize_path(candidate)
        if candidate and candidate not in seen:
            seen.add(candidate)
            candidates.append(candidate)

    add(resolved_base)

    if language == "python":
        if not resolved_base.endswith(PYTHON_RESOLUTION_EXTENSIONS):
            add(resolved_base + ".py")
            add(f"{resolved_base}/__init__.py")
        return candidates

    if language == "kotlin":
        # Kotlin has no barrel/index files: only <base>.kt (K5).
        if not resolved_base.endswith(KOTLIN_RESOLUTION_EXTENSIONS):
            add(resolved_base + ".kt")
        return candidates

    if language == "shell":
        # Script references name the file literally; no extension
        # probing (an extensionless sourced lib is not a graph node).
        return candidates

    if not any(resolved_base.endswith(ext) for ext in JS_RESOLUTION_EXTENSIONS):
        for ext in JS_RESOLUTION_EXTENSIONS:
            add(resolved_base + ext)
        for ext in JS_RESOLUTION_EXTENSIONS:
            add(f"{resolved_base}/index{ext}")
    else:
        # G3a: a base that already carries a JS extension is imported by
        # its compiled name; the source on disk may be the TS twin.
        # The literal path stays first (added above), so a real `.js`
        # file next to the `.ts` source still wins.
        for compiled, source in _TS_COMPILED_TO_SOURCE_EXTENSIONS.items():
            if resolved_base.endswith(compiled):
                add(resolved_base[: -len(compiled)] + source)
                break
    return candidates


def python_module_candidates(raw_import: str, roots: Iterable[str]) -> List[str]:
    """Return workspace-anchored candidates for an absolute Python module."""
    candidates: List[str] = []
    seen: Set[str] = set()

    def add(candidate: str) -> None:
        candidate = normalize_path(candidate)
        if candidate and candidate not in seen:
            seen.add(candidate)
            candidates.append(candidate)

    for candidate in candidate_targets(raw_import, "python"):
        add(candidate)
    if not os.path.isabs(raw_import):
        for root in roots:
            root_norm = normalize_path(str(root) or ".")
            if root_norm in ("", "."):
                continue
            anchored = normalize_path(os.path.join(root_norm, raw_import))
            for candidate in candidate_targets(anchored, "python"):
                add(candidate)
    return candidates

def strip_jsonc_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"(^\s*)//.*", r"\1", text, flags=re.M)
    return re.sub(r",(\s*[}\]])", r"\1", text)


def load_alias_rules(roots: Iterable[str]) -> List[Dict[str, Any]]:
    """Read TS/JS compilerOptions.paths aliases from nearby config files."""
    roots = list(roots)
    config_candidates: List[str] = []
    seen_configs: Set[str] = set()
    search_dirs: List[str] = []

    for root in roots + ["."]:
        curr = normalize_path(root) if root else "."
        while curr:
            if curr not in search_dirs:
                search_dirs.append(curr)
            if curr in (".", ""):
                break
            parent = normalize_path(os.path.dirname(curr))
            if parent == curr:
                break
            curr = parent
    if "." not in search_dirs:
        search_dirs.append(".")

    config_names = (
        "tsconfig.json",
        "jsconfig.json",
        "tsconfig.base.json",
        "tsconfig.app.json",
    )
    for directory in search_dirs:
        for config_name in config_names:
            cfg = normalize_path(os.path.join(directory, config_name))
            if cfg not in seen_configs:
                seen_configs.add(cfg)
                config_candidates.append(cfg)

    rules: List[Dict[str, Any]] = []
    for cfg in config_candidates:
        if not os.path.isfile(cfg):
            continue
        try:
            with open(cfg, "r", encoding="utf-8", errors="ignore") as handle:
                data = json.loads(strip_jsonc_comments(handle.read()))
        except Exception:
            continue

        compiler_options = data.get("compilerOptions", {}) or {}
        base_url = compiler_options.get("baseUrl")
        paths = compiler_options.get("paths", {}) or {}
        if not paths:
            continue

        config_dir = os.path.dirname(cfg) or "."
        alias_base = normalize_path(os.path.join(config_dir, base_url)) if base_url else normalize_path(config_dir)

        for pattern, targets in paths.items():
            if not isinstance(targets, list):
                continue
            for target in targets:
                if not isinstance(target, str):
                    continue
                if pattern.endswith("/*"):
                    prefix = pattern[:-1]
                    target_base = target[:-1] if target.endswith("/*") else target
                    full_base = normalize_path(os.path.join(alias_base, target_base)) if alias_base and alias_base != "." else normalize_path(target_base)
                    rules.append({
                        "type": "wildcard",
                        "prefix": prefix,
                        "base": full_base,
                        "source": cfg,
                    })
                else:
                    full_target = normalize_path(os.path.join(alias_base, target)) if alias_base and alias_base != "." else normalize_path(target)
                    rules.append({
                        "type": "exact",
                        "pattern": pattern,
                        "target": full_target,
                        "source": cfg,
                    })

    rules.sort(
        key=lambda rule: (
            len(rule.get("prefix", rule.get("pattern", ""))),
            rule.get("source", ""),
        ),
        reverse=True,
    )
    return rules


def alias_candidates(raw_import: str, alias_rules: List[Dict[str, Any]]) -> List[str]:
    candidates: List[str] = []
    seen: Set[str] = set()
    for rule in alias_rules:
        candidate: Optional[str] = None
        if rule.get("type") == "exact" and raw_import == rule.get("pattern"):
            candidate = rule.get("target")
        elif rule.get("type") == "wildcard":
            prefix = rule.get("prefix", "")
            if prefix and raw_import.startswith(prefix):
                rest = raw_import[len(prefix):]
                base = rule.get("base", "")
                candidate = normalize_path(os.path.join(base, rest)) if base else normalize_path(rest)
        if candidate and candidate not in seen:
            seen.add(candidate)
            candidates.append(candidate)
    return candidates


def _python_relative_module(level: int, module: Optional[str]) -> str:
    # Preserve an explicit relative marker; normalize_path intentionally strips
    # ``./`` and therefore must not be used for the semantic identity here.
    prefix = "../" * max(0, level - 1) + "./"
    suffix = (module or "").replace(".", "/")
    return prefix + suffix if suffix else prefix


def is_python_type_checking_guard(test: ast.AST) -> bool:
    if isinstance(test, ast.Name):
        return test.id == "TYPE_CHECKING"
    if isinstance(test, ast.Attribute):
        return test.attr == "TYPE_CHECKING"
    return False


_is_python_type_checking_guard = is_python_type_checking_guard


def python_parse_failed(content: str) -> bool:
    """True when the Python AST frontend cannot parse *content*.

    ``parse_python_imports`` swallows SyntaxError into an empty import
    list, so without this probe a broken .py file reads exactly like a
    file with no imports. Coverage accounting uses it to count
    parse_failed honestly; other languages use heuristic regex
    extraction, which has no equivalent failure signal.
    """
    try:
        ast.parse(content)
    except (SyntaxError, ValueError):
        return True
    return False


def parse_python_imports(content: str) -> List[Dict[str, Any]]:
    """Parse Python imports using the stdlib AST without executing the file."""
    try:
        tree = ast.parse(content)
    except (SyntaxError, ValueError):
        return []

    results: List[Dict[str, Any]] = []

    def _visit(node: ast.AST, in_type_checking: bool) -> None:
        if isinstance(node, ast.If):
            guarded = in_type_checking or is_python_type_checking_guard(node.test)
            for child in node.body:
                _visit(child, guarded)
            for child in node.orelse:
                _visit(child, in_type_checking)
            return

        nature = "type_only" if in_type_checking else "runtime"
        if isinstance(node, ast.Import):
            for alias in node.names:
                results.append({
                    "raw_import": alias.name.replace(".", "/"),
                    "import_nature": nature,
                    "statement": f"import {alias.name}",
                    "symbols": [alias.asname or alias.name.split(".")[0]],
                    "semantic_usages": [],
                    "language": "python",
                    "is_relative": False,
                })
            return
        if isinstance(node, ast.ImportFrom):
            if node.level:
                module_base = _python_relative_module(node.level, node.module)
                if node.module:
                    raw_imports = [module_base]
                else:
                    raw_imports = [
                        module_base.rstrip("/") + "/" + alias.name.replace(".", "/")
                        for alias in node.names
                        if alias.name != "*"
                    ]
                if not raw_imports:
                    raw_imports = [module_base]
            else:
                module = (node.module or "").replace(".", "/")
                # ``from pkg import submodule`` may resolve either pkg/__init__.py
                # or pkg/submodule.py. Emit the package first and submodules as
                # additional candidates so graph construction can pick what exists.
                raw_imports = [module] if module else []
                if module:
                    for alias in node.names:
                        if alias.name != "*":
                            raw_imports.append(f"{module}/{alias.name.replace('.', '/')}")

            for raw_import in dict.fromkeys(raw_imports):
                if not raw_import:
                    continue
                results.append({
                    "raw_import": raw_import,
                    "import_nature": nature,
                    "statement": f"from {'.' * node.level}{node.module or ''} import ...",
                    "symbols": [alias.asname or alias.name for alias in node.names],
                    "semantic_usages": [],
                    "language": "python",
                    "is_relative": bool(node.level),
                })
            return

        for child in ast.iter_child_nodes(node):
            _visit(child, in_type_checking)

    _visit(tree, False)
    return results


# ---------------------------------------------------------------------------
# Kotlin frontend (K5/K6). Stdlib-only, regex-based — mirroring the Python
# frontend above. Kotlin imports are fully-qualified names, never relative
# paths and never quoted: `import a.b.C`, `import a.b.C as D`,
# `import a.b.*` (wildcard; 0 occurrences in the measured OOPBoT corpus).
# ---------------------------------------------------------------------------

KOTLIN_PACKAGE_REGEX = re.compile(r"^package\s+([\w.]+)\s*$", re.MULTILINE)

KOTLIN_IMPORT_REGEX = re.compile(
    r"^import\s+([\w.]+?)(\.\*)?(?:\s+as\s+(\w+))?\s*$", re.MULTILINE
)

# Top-level declarations only: anchored at column 0, so indented members
# inside a class/object body never match. Tolerates same-line annotations,
# modifiers (incl. `external` for JNI bridges), type parameters and
# extension receivers (`val Context.appGraph`, `fun <T> Context.foo`).
_KOTLIN_DECL_MODIFIERS = (
    r"(?:public|internal|private|protected|open|abstract|data|sealed|final|"
    r"expect|actual|inline|value|external|crossinline|noinline|tailrec|"
    r"suspend|operator|infix|lateinit|const|companion|annotation)\s+"
)
KOTLIN_DECL_REGEX = re.compile(
    r"^(?:@[\w.]+(?:\([^)]*\))?\s+)*"
    + r"(?:" + _KOTLIN_DECL_MODIFIERS + r")*"
    r"(?:class|interface|object|fun|val|var|typealias|enum)\s+"
    r"(?:(?:class|interface)\s+)?(?:<[^>]*>\s+)?(?:[\w]+(?:<[^>]*>)?\??\.)?([A-Za-z_][\w]*)",
    re.MULTILINE,
)


_KOTLIN_STDLIB_COMMON_FUNS = frozenset({
    "run", "let", "apply", "also", "with", "get", "set", "add", "map",
    "filter", "listOf", "setOf", "mapOf", "emptyList", "emptyMap",
    "emptySet", "mutableListOf", "mutableMapOf", "mutableSetOf",
    "println", "print", "todo", "TODO", "check", "require", "error",
    "lazy", "main", "equals", "hashCode", "toString", "compareTo",
    "iterator", "contains", "forEach", "isEmpty",
})

_KOTLIN_SAME_PKG_DECL_REGEX = re.compile(
    r"^(?:@[\w.]+(?:\([^)]*\))?\s+)*"
    r"(?P<mods>(?:" + _KOTLIN_DECL_MODIFIERS + r")*)"
    r"(?P<kw>class|interface|object|fun|val|var|typealias|enum)"
    r"(?:\s+(?:class|interface))?\s+"
    r"(?:<[^>]*>\s+)?"
    r"(?P<recv>(?:[\w]+(?:<[^>]*>)?\??\.)+)?"
    r"(?P<name>[A-Za-z_][\w]*)",
    re.MULTILINE,
)


_KOTLIN_STRIP_TOKEN_REGEX = re.compile(
    r"//[^\n]*"
    r'|"""(?:[\s\S]*?"""\"*|[\s\S]*$)'
    r'|"(?:\\[^\n]|[^"\\\n])*\\?(?:"|(?=\n)|$)'
    r"|'(?:\\[^\n]|[^'\\\n])*\\?(?:'|(?=\n)|$)"
    r"|/\*"
)


def kotlin_strip_comments_and_strings(content: str) -> str:
    """Strip Kotlin comments (incl. nested /* /* */ */) and string/char literals.

    Preserves exact newline count so line numbers never shift and avoids false
    token matches inside comments, KDoc, raw strings, and string literals.
    """
    if not content:
        return content
    out: List[str] = []
    pos = 0
    n = len(content)
    while pos < n:
        match = _KOTLIN_STRIP_TOKEN_REGEX.search(content, pos)
        if not match:
            out.append(content[pos:])
            break
        start = match.start()
        if start > pos:
            out.append(content[pos:start])
        tok = match.group(0)
        if tok == "/*":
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
            if "\n" in span:
                out.append("\n".join(" " * len(line) for line in span.split("\n")))
            else:
                out.append(" " * len(span))
            pos = cur
        else:
            if "\n" in tok:
                out.append("\n".join(" " * len(line) for line in tok.split("\n")))
            else:
                out.append(" " * len(tok))
            pos = match.end()
    return "".join(out)


def kotlin_package_of(content: str) -> str:
    """Return the declared `package a.b.c` of a Kotlin file, or ""."""
    match = KOTLIN_PACKAGE_REGEX.search(strip_js_comments(content))
    return match.group(1) if match else ""


def kotlin_top_level_names(content: str) -> List[str]:
    """Return top-level declaration names of a Kotlin file.

    Column-0 anchor keeps class members out; annotation/modifier/receiver
    tolerant so extension properties (`val Context.appGraph`) are indexed.
    A declaration inside a function body that happens to sit at column 0
    (unindented code) is indexed too — accepted noise, the resolver tries
    FQN-as-path first and this index only second.
    """
    return KOTLIN_DECL_REGEX.findall(strip_js_comments(content))


def kotlin_same_package_declarations(
    content: str,
    _stripped: Optional[str] = None,
) -> Dict[str, str]:
    """Extract non-private top-level Kotlin declarations safe for same-package linking.

    Returns {symbol_name: kind} with kind in {"pascal", "const", "fun"}:
    - Excludes file-`private` top-level declarations (visibility boundary in Kotlin).
    - Excludes extension declarations (`Modifier.onUnhandledTap`) which require dot syntax.
    - Requires len(name) >= 3; types/vals must start uppercase; common stdlib fun names dropped.
    """
    clean = _stripped if _stripped is not None else kotlin_strip_comments_and_strings(content)
    decls: Dict[str, str] = {}
    for match in _KOTLIN_SAME_PKG_DECL_REGEX.finditer(clean):
        mods = set((match.group("mods") or "").split())
        if "private" in mods:
            continue
        if match.group("recv"):
            continue
        kw = match.group("kw")
        name = match.group("name")
        if len(name) < 3:
            continue
        if kw in ("class", "interface", "object", "typealias", "enum"):
            if name[0].isupper():
                decls.setdefault(name, "pascal")
        elif kw in ("val", "var"):
            if name[0].isupper():
                decls.setdefault(name, "const")
        elif kw == "fun":
            if name not in _KOTLIN_STDLIB_COMMON_FUNS:
                decls.setdefault(name, "fun")
    return decls


_KOTLIN_PROP_TYPE_REGEX = re.compile(
    r"\b(?:val|var)\s+([A-Za-z_][\w]*)\s*:\s*"
    r"([A-Za-z_][\w]*(?:\.[A-Za-z_][\w]*)*)",
)

# Function params carry no val/var: `item: TimelineItem.User`.
_KOTLIN_PARAM_TYPE_REGEX = re.compile(
    r"([A-Za-z_][\w]*)\s*:\s*([A-Za-z_][\w]*(?:\.[A-Za-z_][\w]*)*)",
)


def _kotlin_class_ctor_param_spans(clean: str) -> List[str]:
    """Return the raw text inside each class constructor header's parens.

    Scans `class Name(` headers with a paren-depth walk (defaults may
    contain nested parens, e.g. `= System.currentTimeMillis()`), so a
    naive `[^)]*` match would stop early. Only `class` headers are
    scanned: constructor `val`/`var` params ARE the properties, while a
    plain param (`cause: Throwable?`) is not accessible via dot syntax
    and must never enter a property-type index.
    """
    spans: List[str] = []
    for match in re.finditer(
        r"(?:^|\s)(?:data\s+|sealed\s+|open\s+|abstract\s+|internal\s+|"
        r"public\s+|private\s+|protected\s+|enum\s+)*class\s+[\w]+\s*\(",
        clean,
        re.MULTILINE,
    ):
        start = match.end() - 1  # the opening paren
        depth = 0
        pos = start
        while pos < len(clean):
            ch = clean[pos]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    spans.append(clean[start + 1:pos])
                    break
            pos += 1
    return spans


def kotlin_constructor_property_types(
    content: str,
    _stripped: Optional[str] = None,
) -> Dict[str, Set[str]]:
    """Map property name -> set of declared base types (constructor only).

    Collects ONLY `val`/`var` constructor params: `val cause: ErrorCause`
    is a property, `cause: Throwable?` (plain param) is not. The base
    type strips generics and nullability (`List<Foo>` -> `List`,
    `AppNotice?` -> `AppNotice`). A name maps to several types when
    different classes declare the same property with different types;
    callers must treat that as ambiguous (fail closed).
    """
    clean = _stripped if _stripped is not None else kotlin_strip_comments_and_strings(content)
    props: Dict[str, Set[str]] = {}
    for span in _kotlin_class_ctor_param_spans(clean):
        for match in _KOTLIN_PROP_TYPE_REGEX.finditer(span):
            props.setdefault(match.group(1), set()).add(match.group(2))
    return props


def kotlin_extension_declarations(
    content: str,
    _stripped: Optional[str] = None,
) -> Dict[Tuple[str, str], str]:
    """Extract non-private top-level Kotlin extension declarations.

    Returns {(receiver, member): kind} with kind in {"ext_fun", "ext_val"}:
    the receiver is the full dotted base type (`TimelineItem.ToolCall`,
    `JSONArray?` -> `JSONArray`, `List<TimelineItem>` -> `List`). Same
    guards as `kotlin_same_package_declarations`: private excluded,
    len(name) >= 3. Unlike same-package declarations, extensions REQUIRE
    dot syntax, so they are indexed separately and resolved only with
    receiver-type evidence — never by name alone.
    """
    clean = _stripped if _stripped is not None else kotlin_strip_comments_and_strings(content)
    decls: Dict[Tuple[str, str], str] = {}
    for match in _KOTLIN_SAME_PKG_DECL_REGEX.finditer(clean):
        mods = set((match.group("mods") or "").split())
        if "private" in mods:
            continue
        recv = match.group("recv")
        if not recv:
            continue
        kw = match.group("kw")
        name = match.group("name")
        if len(name) < 3:
            continue
        receiver = ".".join(
            re.sub(r"<.*$", "", seg).rstrip("?")
            for seg in recv.rstrip(".").split(".")
        )
        if not receiver or not receiver[0].isupper():
            continue
        kind = "ext_fun" if kw == "fun" else "ext_val"
        decls.setdefault((receiver, name), kind)
    return decls


_KOTLIN_TYPE_HEADER_REGEX = re.compile(
    r"(?:^|\s)(?:(?:data|sealed|open|abstract|internal|public|private|protected|enum|annotation|value|inner)\s+)*"
    r"(?:class|interface)\s+([A-Za-z_][\w]*)",
    re.MULTILINE,
)

_KOTLIN_OBJECT_HEADER_REGEX = re.compile(
    r"(?:^|\s)object\s+([A-Za-z_][\w]*)",
    re.MULTILINE,
)

_KOTLIN_MEMBER_FUN_REGEX = re.compile(
    r"\bfun\s+([A-Za-z_][\w]*)\s*(?:<[^>]*>\s*)?\((?:[^()]|\([^()]*\))*\)\s*"
    r"(?::\s*([A-Za-z_][\w]*(?:\.[A-Za-z_][\w]*)*))?",
)

_KOTLIN_TOP_LEVEL_KEYWORDS = (
    "fun", "val", "var", "class", "object", "interface", "import", "package",
)


def _kotlin_type_spans(clean: str) -> List[Tuple[str, int, Optional[str], Optional[int], Optional[int]]]:
    """Spans of every class/interface/object header in stripped source.

    Returns (name, header_start, ctor_param_span, body_start, body_end);
    body bounds are None when the type has no body block. The body
    search stops at a new top-level declaration, so a body-less
    `class Foo` never swallows the next function's body as its own.
    """
    headers: List[Tuple[int, str, int]] = []
    for match in _KOTLIN_TYPE_HEADER_REGEX.finditer(clean):
        headers.append((match.start(), match.group(1), match.end()))
    for match in _KOTLIN_OBJECT_HEADER_REGEX.finditer(clean):
        before = clean[max(0, match.start() - 12):match.start()]
        if before.rstrip().endswith("companion"):
            continue
        headers.append((match.start(), match.group(1), match.end()))
    headers.sort()
    spans: List[Tuple[str, int, Optional[str], Optional[int], Optional[int]]] = []
    for header_start, name, hend in headers:
        pos = hend
        # Skip type parameters `<...>` (nesting-aware).
        while pos < len(clean) and clean[pos] in " \t":
            pos += 1
        if pos < len(clean) and clean[pos] == "<":
            depth = 0
            while pos < len(clean):
                if clean[pos] == "<":
                    depth += 1
                elif clean[pos] == ">":
                    depth -= 1
                    if depth == 0:
                        pos += 1
                        break
                pos += 1
        # Constructor paren span, if present.
        ctor_span: Optional[str] = None
        while pos < len(clean) and clean[pos] in " \t":
            pos += 1
        if pos < len(clean) and clean[pos] == "(":
            start = pos
            depth = 0
            while pos < len(clean):
                if clean[pos] == "(":
                    depth += 1
                elif clean[pos] == ")":
                    depth -= 1
                    if depth == 0:
                        ctor_span = clean[start + 1:pos]
                        pos += 1
                        break
                pos += 1
        # Body `{` at paren depth 0, bounded, stopping at a new
        # top-level declaration.
        body_start: Optional[int] = None
        body_end: Optional[int] = None
        depth = 0
        limit = min(len(clean), pos + 2000)
        while pos < limit:
            ch = clean[pos]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif ch == "{" and depth == 0:
                body_start = pos
                break
            elif ch == "\n" and depth == 0:
                rest = clean[pos + 1:pos + 40].lstrip()
                if any(
                    rest == kw or rest.startswith(kw + " ")
                    or rest.startswith(kw + "(")
                    for kw in _KOTLIN_TOP_LEVEL_KEYWORDS
                ):
                    break
            pos += 1
        if body_start is not None:
            depth = 0
            pos = body_start
            while pos < len(clean):
                ch = clean[pos]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        body_end = pos + 1
                        break
                pos += 1
        spans.append((name, header_start, ctor_span, body_start, body_end))
    return spans


def kotlin_class_members(
    content: str,
    _stripped: Optional[str] = None,
) -> Dict[Tuple[str, str], Optional[str]]:
    """Map (type, member) -> declared return/property type (or None).

    Members of a class/interface/object body at brace depth 1 (direct
    members only): `fun name(...): Ret` gives the base return type,
    `val`/`var name: Type` gives the property type, a `fun` without a
    declared return gives None (member exists, return unknown).
    Constructor `val`/`var` params count as members too
    (`data class User(val text: String)` -> `User.text`).
    Nested types are blanked out of the enclosing body, so a nested
    class's members never leak to its outer type. Companion-object
    members are NOT indexed (their receiver is `Foo.Companion`, not
    `Foo`). Conflicting known return types for one member collapse to
    None — existence is certain, the return is not.
    """
    clean = _stripped if _stripped is not None else kotlin_strip_comments_and_strings(content)
    members: Dict[Tuple[str, str], Optional[str]] = {}

    def _add(type_name: str, member: str, ret: Optional[str]) -> None:
        key = (type_name, member)
        if key not in members:
            members[key] = ret
        elif members[key] is None:
            members[key] = ret
        elif ret is not None and members[key] != ret:
            members[key] = None

    spans = _kotlin_type_spans(clean)
    for name, header_start, ctor_span, body_start, body_end in spans:
        if ctor_span:
            for match in _KOTLIN_PROP_TYPE_REGEX.finditer(ctor_span):
                _add(name, match.group(1), match.group(2))
        if body_start is None or body_end is None:
            continue
        blanked = list(clean[body_start:body_end])
        for _n2, h2, _c2, bs2, be2 in spans:
            if bs2 is None or be2 is None:
                continue
            if body_start < bs2 < body_end:
                for i in range(h2 - body_start, be2 - body_start):
                    if 0 <= i < len(blanked):
                        blanked[i] = " "
        depth = 0
        depth1: List[str] = []
        for ch in blanked:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            elif depth == 1:
                depth1.append(ch)
        own = "".join(depth1)
        for match in _KOTLIN_MEMBER_FUN_REGEX.finditer(own):
            _add(name, match.group(1), match.group(2))
        for match in _KOTLIN_PROP_TYPE_REGEX.finditer(own):
            _add(name, match.group(1), match.group(2))
    return members


_KOTLIN_INFERRED_TYPE_METHODS = {
    "optJSONArray": "JSONArray",
    "getJSONArray": "JSONArray",
    "optJSONObject": "JSONObject",
    "getJSONObject": "JSONObject",
    "optString": "String",
    "getString": "String",
    "optInt": "Int",
    "getInt": "Int",
    "optLong": "Long",
    "getLong": "Long",
    "optDouble": "Double",
    "getDouble": "Double",
    "optBoolean": "Boolean",
    "getBoolean": "Boolean",
    "listOf": "List",
    "mutableListOf": "List",
    "mapOf": "Map",
    "mutableMapOf": "Map",
    "setOf": "Set",
    "mutableSetOf": "Set",
}

_KOTLIN_INFERRED_INIT_REGEX = re.compile(
    r"\b(?:val|var)\s+([A-Za-z_][\w]*)\s*=\s*([^\n;]+)",
)


def _kotlin_infer_init_type(init: str) -> Optional[str]:
    """Infer a type from a `val x = <init>` initializer, or None.

    Sound patterns only: a constructor call `Type(...)`, a cast
    `expr as Type` / `as? Type`, or a call to a method whose return
    type is in a small table of stable APIs (org.json accessors,
    stdlib collection factories). Anything else is unknown — an
    inferred wrong type would be worse than no evidence.
    """
    init = init.strip()
    cast = re.search(r"\bas\??\s+([A-Za-z_][\w]*)\s*$", init)
    if cast:
        return cast.group(1)
    ctor = re.match(r"((?:[A-Z][A-Za-z0-9_]*\.)*[A-Z][A-Za-z0-9_]*)\s*\(", init)
    if ctor:
        return ctor.group(1)
    call = re.search(r"([A-Za-z_][\w]*)\s*\(", init)
    if call:
        return _KOTLIN_INFERRED_TYPE_METHODS.get(call.group(1))
    return None


def kotlin_local_declared_types(
    content: str,
    _stripped: Optional[str] = None,
) -> Dict[str, str]:
    """Map a file's own declared names -> their declared base types.

    Covers `val`/`var name: Type` anywhere in the file, `name: Type`
    params of `fun` headers, and `val`/`var name = <init>` where the
    initializer's type is inferable (constructor call, cast, or a
    tabled method such as `optJSONArray` -> `JSONArray`). First
    declaration wins; a name declared with two different types is
    dropped (ambiguous). Used only as receiver-type evidence for
    extension resolution in the same file.
    """
    clean = _stripped if _stripped is not None else kotlin_strip_comments_and_strings(content)
    types: Dict[str, str] = {}
    ambiguous: Set[str] = set()

    def _add(name: str, typ: str) -> None:
        if name in ambiguous:
            return
        if name in types and types[name] != typ:
            del types[name]
            ambiguous.add(name)
        else:
            types[name] = typ

    for match in _KOTLIN_PROP_TYPE_REGEX.finditer(clean):
        _add(match.group(1), match.group(2))
    for match in re.finditer(
        r"\bfun\s+[\w.]+\s*(?:<[^>]*>\s*)?\(([^)]*)\)", clean
    ):
        for param in _KOTLIN_PARAM_TYPE_REGEX.finditer(match.group(1)):
            _add(param.group(1), param.group(2))
    for match in _KOTLIN_INFERRED_INIT_REGEX.finditer(clean):
        if match.group(1) in types or match.group(1) in ambiguous:
            continue
        inferred = _kotlin_infer_init_type(match.group(2))
        if inferred:
            _add(match.group(1), inferred)
    return types


def kotlin_source_root(file_path: str, package: str) -> str:
    """Derive the source root from a file path + its declared package (K5).

    E.g. `src/main/kotlin/io/jeph/pipkin/host/Foo.kt` +
    `io.jeph.pipkin.host` -> `src/main/kotlin`. Returns "" when the path
    does not end with the package path. Works per file, so multi-module
    layouts need no configuration.
    """
    if not package:
        return ""
    suffix = package.replace(".", "/") + "/" + os.path.basename(file_path)
    norm = normalize_path(file_path)
    if norm.endswith("/" + suffix):
        return norm[: -len(suffix) - 1] or "."
    if norm == suffix:
        return "."
    return ""


# G5a: Android entrypoints from the manifest. The basename entrypoint
# rules never match a Kotlin class name, so manifest-declared
# Activities/Services/etc. were reported orphan.
_ANDROID_MANIFEST_COMPONENT_TAGS = (
    "application",
    "activity",
    "service",
    "receiver",
    "provider",
)
_ANDROID_NS = "http://schemas.android.com/apk/res/android"
# Generated merged manifests live under build/ — never source truth.
_ANDROID_MANIFEST_SKIP_DIRS = frozenset({
    ".git", "node_modules", "build", "dist", ".gradle", "out",
})


def _android_manifest_names(content: str) -> List[str]:
    """Component class names declared in one AndroidManifest.xml.

    Only application/activity/service/receiver/provider count:
    activity-alias names are manifest-only aliases, not classes, and
    must never resolve to a file. Returns raw android:name values
    (relative `.Foo`, qualified `pkg.Foo`, or bare `Foo`).
    """
    try:
        root = ET.fromstring(content)
    except ET.ParseError:
        return []
    names: List[str] = []
    for element in root.iter():
        tag = element.tag.rsplit("}", 1)[-1]
        if tag not in _ANDROID_MANIFEST_COMPONENT_TAGS:
            continue
        name = element.get(f"{{{_ANDROID_NS}}}name") or element.get("name") or ""
        if name:
            names.append(name)
    return names


def android_manifest_entrypoints(
    root: str, kt_files: Iterable[Tuple[str, str]]
) -> Set[str]:
    """Files declared as Android components in AndroidManifest.xml files.

    Resolution is name-only against the Kotlin top-level index, unique
    match required: a relative name (`.host.Foo`) resolves by simple
    name; a fully-qualified name (`pkg.Foo`) additionally requires the
    file's declared package to match. Ambiguous (same simple name in
    two packages), missing, `$`-nested, or unparseable names resolve to
    nothing — fail-closed, never a guessed entrypoint.
    """
    by_name: Dict[str, List[Tuple[str, str]]] = {}
    for path, content in kt_files:
        package = kotlin_package_of(content)
        for name in kotlin_top_level_names(content):
            by_name.setdefault(name, []).append((normalize_path(path), package))

    entrypoints: Set[str] = set()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _ANDROID_MANIFEST_SKIP_DIRS)
        for filename in sorted(filenames):
            if filename != "AndroidManifest.xml":
                continue
            try:
                with open(
                    os.path.join(dirpath, filename),
                    encoding="utf-8",
                    errors="ignore",
                ) as fh:
                    content = fh.read()
            except OSError:
                continue
            for raw in _android_manifest_names(content):
                if "$" in raw:
                    continue
                simple = raw.rsplit(".", 1)[-1]
                candidates = by_name.get(simple, [])
                if len(candidates) == 1:
                    entrypoints.add(candidates[0][0])
                elif len(candidates) > 1 and not raw.startswith(".") and "." in raw:
                    package = raw.rsplit(".", 1)[0]
                    matched = [p for p, pkg in candidates if pkg == package]
                    if len(matched) == 1:
                        entrypoints.add(matched[0])
    return entrypoints


def parse_kotlin_imports(content: str) -> List[Dict[str, Any]]:
    """Parse Kotlin imports. Kotlin has no `import type`: every import is
    runtime (K6), so `import_nature` is always "runtime"."""
    clean = strip_js_comments(content)
    results: List[Dict[str, Any]] = []
    for match in KOTLIN_IMPORT_REGEX.finditer(clean):
        fqn, wildcard, alias = match.group(1), bool(match.group(2)), match.group(3)
        symbol = alias or fqn.rsplit(".", 1)[-1]
        results.append({
            "raw_import": fqn,
            "import_nature": "runtime",
            "statement": match.group(0).strip(),
            "symbols": [symbol],
            "semantic_usages": [],
            "language": "kotlin",
            "is_relative": False,
            "alias": alias,
            "wildcard": wildcard,
        })
    return results


def kotlin_module_candidates(raw_import: str, roots: Iterable[str]) -> List[str]:
    """Return FQN-as-path candidates under each Kotlin source root (K5).

    Pure in (raw_import, roots) and called ~6.4x per distinct pair in
    one warm run (profile 2026-12-18), so the computation is memoized
    on the roots tuple; the cached tuple is copied on return because
    the List return type lets callers mutate what they receive.
    """
    return list(_kotlin_module_candidates_cached(
        raw_import, tuple(str(root) for root in roots)
    ))


@functools.lru_cache(maxsize=16384)
def _kotlin_module_candidates_cached(
    raw_import: str, roots: Tuple[str, ...]
) -> Tuple[str, ...]:
    candidates: List[str] = []
    seen: Set[str] = set()

    def add(candidate: str) -> None:
        candidate = normalize_path(candidate)
        if candidate and candidate not in seen:
            seen.add(candidate)
            candidates.append(candidate)

    rel = raw_import.replace(".", "/")
    for root in roots:
        root_norm = normalize_path(root or ".")
        if root_norm in ("", "."):
            continue
        for candidate in candidate_targets(
            normalize_path(os.path.join(root_norm, rel)), "kotlin"
        ):
            add(candidate)
    return tuple(candidates)


_KOTLIN_EXTERNAL_SDK_ROOTS = frozenset({
    "android", "androidx", "java", "javax", "kotlin", "kotlinx", "dalvik",
})
_KOTLIN_EXTERNAL_SDK_PREFIXES = ("org.w3c.", "org.xml.", "org.json.")


def kotlin_is_internal_import(raw_import: str, packages: Iterable[str]) -> bool:
    """True when a dotted prefix of the FQN is a package declared in the corpus.

    Standard JVM/Android SDK root namespaces are always treated as external
    when an import did not resolve to an actual corpus file (so a single compat
    shim or lint test stub under `android.*`/`androidx.*` never poisons every
    unresolved SDK import into `kotlin_unresolved`).
    """
    parts = raw_import.split(".")
    if not parts or parts[0] in _KOTLIN_EXTERNAL_SDK_ROOTS or raw_import.startswith(_KOTLIN_EXTERNAL_SDK_PREFIXES):
        return False
    pkg_set = packages if isinstance(packages, (set, frozenset)) else set(packages)
    return any(".".join(parts[:k]) in pkg_set for k in range(1, len(parts)))


_KOTLIN_TEST_RESOURCE_PATH_RE = re.compile(
    r"/(?:src/)?(?:test|androidtest)/resources/", re.IGNORECASE
)


def is_kotlin_test_resource_path(path: str) -> bool:
    """True for lint/test fixture files under `/(src/)?(test|androidTest)/resources/`."""
    norm = "/" + path.replace("\\", "/").lstrip("/")
    return bool(_KOTLIN_TEST_RESOURCE_PATH_RE.search(norm))


def _kotlin_pkg_matches_or_parent(prefix: str, pkg_set: Set[str]) -> bool:
    if not prefix:
        return False
    if prefix in pkg_set:
        return True
    if "." not in prefix:
        return False
    needle = prefix + "."
    return any(p.startswith(needle) for p in pkg_set)


def kotlin_is_generated_import(raw_import: str, packages: Iterable[str]) -> bool:
    """True for Android generated classes (`<pkg>.R`, `<pkg>.BuildConfig`,
    `<pkg>.BR`, `<pkg>.databinding.<Binding>`) that have no `.kt` source file
    in the corpus and must not count as unresolved (K5)."""
    pkg_set = packages if isinstance(packages, (set, frozenset)) else set(packages)
    for suffix in (".R", ".BuildConfig", ".BR"):
        if raw_import.endswith(suffix):
            return _kotlin_pkg_matches_or_parent(raw_import[:-len(suffix)], pkg_set)
    if ".databinding." in raw_import:
        prefix, tail = raw_import.split(".databinding.", 1)
        if tail and "." not in tail:
            return _kotlin_pkg_matches_or_parent(prefix, pkg_set)
    return False


_AIDL_PACKAGE_REGEX = re.compile(r"^\s*package\s+([\w.]+)\s*;", re.MULTILINE)


def kotlin_companion_fqns(
    scan_root: str,
    ignore_dirs: Optional[Set[str]] = None,
) -> Tuple[Set[str], Set[str]]:
    """Return `(aidl_fqns, java_fqns)` discovered in a single walk under `scan_root`.

    `aidl_fqns` are generated Java/Kotlin FQNs backed by `.aidl` interfaces.
    `java_fqns` are top-level FQNs backed by same-repo `.java` files so hybrid
    Kotlin/Java projects classify Java interop imports honestly instead of
    flagging them as `kotlin_unresolved`.
    """
    if not scan_root or not os.path.isdir(scan_root):
        return set(), set()
    ignored = set(_DEFAULT_MANIFEST_SKIP_DIRS)
    if ignore_dirs:
        ignored.update(ignore_dirs)
    aidl_fqns: Set[str] = set()
    java_fqns: Set[str] = set()
    for dirpath, dirnames, filenames in os.walk(scan_root):
        dirnames[:] = sorted(
            d for d in dirnames if d not in ignored and not d.startswith(".")
        )
        for filename in sorted(filenames):
            is_aidl = filename.endswith(".aidl")
            is_java = not is_aidl and filename.endswith(".java")
            if not is_aidl and not is_java:
                continue
            stem = filename[:-5]
            if not stem or (is_java and stem in ("package-info", "module-info")):
                continue
            full = os.path.join(dirpath, filename)
            norm = normalize_path(full)
            if is_kotlin_test_resource_path(norm):
                continue
            pkg = ""
            try:
                with open(full, "r", encoding="utf-8", errors="ignore") as fh:
                    text = fh.read() if is_aidl else fh.read(4096)
                m = _AIDL_PACKAGE_REGEX.search(strip_js_comments(text))
                if m:
                    pkg = m.group(1)
            except OSError:
                pass
            if not pkg:
                marker = "/aidl/" if is_aidl else "/java/"
                if marker in norm:
                    rel_dir = os.path.dirname(norm.split(marker, 1)[1])
                    if rel_dir:
                        pkg = rel_dir.replace("/", ".")
            if pkg:
                if is_aidl:
                    aidl_fqns.add(f"{pkg}.{stem}")
                else:
                    java_fqns.add(f"{pkg}.{stem}")
    return aidl_fqns, java_fqns


def kotlin_aidl_fqns(
    scan_root: str,
    ignore_dirs: Optional[Set[str]] = None,
) -> Set[str]:
    """Return generated Java/Kotlin FQNs backed by `.aidl` interface files under scan_root."""
    aidl_fqns, _java_fqns = kotlin_companion_fqns(scan_root, ignore_dirs=ignore_dirs)
    return aidl_fqns


# ---------------------------------------------------------------------------
# Rust frontend (R1). Stdlib-only, regex + small recursive descent — mirroring
# the Kotlin frontend above. Rust has two import mechanisms:
#   `use a::b::C;`, `use a::{B, C as D};`, `use a::b::*;` (glob),
#   `use a::b as c;`, `use crate::...;`, `use self::...;`, `use super::...;`
#   `mod foo;` / `pub mod foo;` (a file edge: foo.rs or foo/mod.rs)
# Every import is runtime: Rust has no `import type`, and a `mod`
# declaration is a file edge. `use` statements are matched with optional
# leading whitespace, so uses inside function bodies and inline `mod`
# blocks are captured too; `mod` is anchored at column 0 (rustfmt puts
# top-level `mod` there) so a `mod inner;` inside an inline `mod outer`
# block — whose file is outer/inner.rs, not inner.rs — never becomes a
# wrong edge. `mod` is emitted with its bare name plus a `rust_mod`
# marker: the graph resolves it in the Rust branch against sibling files
# (`<name>.rs`, then `<name>/mod.rs` next to the declaring file) — NOT
# through the relative-import branch, because a Rust `mod` is relative to
# the declaring *module's* directory (`mod bar;` in `src/foo.rs` is
# `src/foo/bar.rs`, while `./bar` from that file would wrongly mean
# `src/bar.rs`).
# Accepted noise (same class as the Kotlin frontend's): `strip_js_comments`
# is not string-aware, so a `//` inside a string literal can hide a `use`
# on the same line; nested block comments are not stripped either. The
# resolver is name-based, not visibility-checked: a `use` of a private
# item still resolves to the declaring file (an edge, not a proof the
# import compiles) — the same honesty boundary as the engine's
# name-based callers.
# ---------------------------------------------------------------------------

RUST_STDLIB_CRATES = ("std", "core", "alloc")

# One `use ... ;` statement; DOTALL so rustfmt's multi-line groups match.
# `[^;]+` stops at the statement's own semicolon (a `use` never contains
# one inside its braces).
RUST_USE_STATEMENT_REGEX = re.compile(
    r"^[ \t]*(?:pub(?:\([^)]*\))?\s+)?use\s+([^;]+);",
    re.MULTILINE | re.DOTALL,
)

RUST_PUB_USE_STATEMENT_REGEX = re.compile(
    r"^[ \t]*pub(?:\([^)]*\))?\s+use\s+([^;]+);",
    re.MULTILINE | re.DOTALL,
)

# Top-level `mod` only: column-0 anchored (see the header comment).
RUST_MOD_REGEX = re.compile(
    r"^(?:pub(?:\([^)]*\))?\s+)?mod\s+([A-Za-z_][\w]*)\s*;",
    re.MULTILINE,
)

# Top-level declarations only: anchored at column 0, so indented members
# inside an `impl` block or an inline `mod` block never match. Tolerates
# `pub(...)` visibility and the `async`/`unsafe`/`const`/`extern "..."`/
# `default` modifiers (repeatable, any order). `impl` has no name and is
# skipped; items inside an inline `mod` block are NOT indexed (accepted
# limitation: a `use` of such an item classifies as rust_unresolved, not
# as a wrong edge).
RUST_DECL_REGEX = re.compile(
    r"^(?:macro_rules!\s+([A-Za-z_][\w]*)|"
    r"(?:pub(?:\([^)]*\))?\s+)?"
    r"(?:async\s+|unsafe\s+|const\s+|extern\s+\"[^\"]*\"\s+|default\s+)*"
    r"(?:fn|struct|enum|union|trait|type|const|static|mod)\s+([A-Za-z_][\w]*))",
    re.MULTILINE,
)

_RUST_PATH_SEGMENT_REGEX = re.compile(r"^[A-Za-z_][\w]*$")

RUST_CRATE_BIN_DIRS = ("bin", "examples", "tests", "benches")


_RUST_PROC_MACRO_DERIVE_REGEX = re.compile(
    r"#\[\s*proc_macro_derive\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)"
)
_RUST_MACRO_EXPORT_REGEX = re.compile(
    r"#\[\s*macro_export\b[^\]]*\]\s*(?:#\[[^\]]*\]\s*)*macro_rules!\s*([A-Za-z_][A-Za-z0-9_]*)"
)
_RUST_INLINE_MOD_HEAD_REGEX = re.compile(
    r"(?:^|[;}\s])(?:pub(?:\s*\([^)]*\))?\s+)?mod\s+([A-Za-z_][A-Za-z0-9_]*)\s*$"
)
_RUST_INDENTED_DECL_REGEX = re.compile(
    r"^[ \t]*(?:macro_rules!\s+([A-Za-z_][\w]*)|"
    r"(?:pub(?:\([^)]*\))?\s+)?(?:async\s+|unsafe\s+|const\s+|extern(?:\s+\"[^\"]*\")?\s+|default\s+)*"
    r"(?:fn|struct|enum|union|trait|type|const|static|mod)\s+([A-Za-z_][\w]*))",
    re.MULTILINE,
)


def rust_top_level_names(content: str) -> List[str]:
    """Return top-level declaration names of a Rust file (R1), including proc_macro_derive exports."""
    stripped = strip_js_comments(content)
    names: List[str] = []
    for macro_name, decl_name in RUST_DECL_REGEX.findall(stripped):
        name = macro_name or decl_name
        if name:
            names.append(name)
    for derive_name in _RUST_PROC_MACRO_DERIVE_REGEX.findall(stripped):
        if derive_name:
            names.append(derive_name)
    return names


def rust_macro_export_names(content: str) -> List[str]:
    """Return `#[macro_export] macro_rules!` names, which Rust exports at the crate root."""
    clean = _rust_strip_comments_and_strings(content)
    return _RUST_MACRO_EXPORT_REGEX.findall(clean)


def rust_inline_modules_and_symbols(
    content: str,
) -> Tuple[List[Tuple[str, ...]], List[Tuple[Tuple[str, ...], str]]]:
    """Extract inline `mod name { ... }` submodules and their declared symbols.

    Scans brace-balanced blocks at module scope so `mod` tokens inside
    function bodies or `macro_rules!` templates are ignored.
    """
    clean = _rust_strip_comments_and_strings(content)
    inline_mods: List[Tuple[str, ...]] = []
    inline_syms: List[Tuple[Tuple[str, ...], str]] = []

    def _walk(start: int, end: int, prefix: Tuple[str, ...]) -> None:
        i = start
        stmt_start = start
        depth0_parts: List[str] = []
        chunk_start = start
        while i < end:
            ch = clean[i]
            if ch == ";":
                stmt_start = i + 1
                i += 1
                continue
            if ch == "{":
                depth0_parts.append(clean[chunk_start:i])
                depth0_parts.append("{}")
                depth = 1
                j = i + 1
                while j < end and depth > 0:
                    c2 = clean[j]
                    if c2 == "{":
                        depth += 1
                    elif c2 == "}":
                        depth -= 1
                    j += 1
                if depth != 0:
                    chunk_start = end
                    break
                close_pos = j - 1
                head = clean[stmt_start:i]
                m = _RUST_INLINE_MOD_HEAD_REGEX.search(head)
                if m and "macro_rules!" not in head:
                    sub_path = prefix + (m.group(1),)
                    inline_mods.append(sub_path)
                    _walk(i + 1, close_pos, sub_path)
                i = j
                stmt_start = j
                chunk_start = j
                continue
            i += 1
        if chunk_start < end:
            depth0_parts.append(clean[chunk_start:end])
        if prefix:
            depth0_text = "".join(depth0_parts)
            for macro_name, decl_name in _RUST_INDENTED_DECL_REGEX.findall(depth0_text):
                name = macro_name or decl_name
                if name:
                    inline_syms.append((prefix, name))

    _walk(0, len(clean), ())
    return inline_mods, inline_syms


def _split_rust_use_group(body: str) -> List[str]:
    """Split a `{...}` group body on top-level commas (R1)."""
    parts: List[str] = []
    depth = 0
    current: List[str] = []
    for ch in body:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(ch)
    tail = "".join(current).strip()
    if tail:
        parts.append(tail)
    return [p.strip() for p in parts if p.strip()]


def _is_valid_rust_path(path: str) -> bool:
    return bool(path) and all(
        _RUST_PATH_SEGMENT_REGEX.match(seg) for seg in path.split("::")
    )


def _expand_rust_use_spec(spec: str, prefix: str = "") -> List[Any]:
    """Expand one `use` spec into (path, alias, wildcard) triples (R1).

    Handles `a::b`, `a::b as c`, `a::b::*`, and `{...}` groups at any
    depth (`use a::{b::{c, d}, e};` -> `a::b::c`, `a::b::d`, `a::e`).
    Malformed members are dropped, never emitted as garbage paths.
    """
    spec = " ".join(spec.split())
    results: List[Any] = []
    brace = spec.find("::{")
    if brace != -1:
        base = spec[:brace].strip()
        full_base = f"{prefix}{base}" if prefix else base
        depth = 0
        end = -1
        for i in range(brace + 2, len(spec)):
            if spec[i] == "{":
                depth += 1
            elif spec[i] == "}":
                depth -= 1
                if depth == 0:
                    end = i
                    break
        if end == -1 or not _is_valid_rust_path(full_base):
            return []
        body = spec[brace + 3 : end]
        for member in _split_rust_use_group(body):
            results.extend(_expand_rust_use_spec(member, prefix=full_base + "::"))
        return results
    alias: Optional[str] = None
    if " as " in spec:
        spec, alias = spec.rsplit(" as ", 1)
        spec, alias = spec.strip(), alias.strip()
    wildcard = spec.endswith("::*")
    path = spec[:-3] if wildcard else spec
    # `self` refers to the module the group opens, not a child named
    # `self`: `use crate::foo::{self, bar}` imports `crate::foo`
    # itself (H4). The group recursion passes the base as `prefix`
    # (with a trailing "::"), so strip it back to the base. A bare
    # `self` with no group prefix is malformed — drop it.
    if path == "self":
        base = prefix[:-2] if prefix.endswith("::") else prefix
        if not base or not _is_valid_rust_path(base):
            return []
        return [(base, alias, False)]
    full = f"{prefix}{path}" if prefix else path
    if not _is_valid_rust_path(full):
        return []
    if alias and not _RUST_PATH_SEGMENT_REGEX.match(alias):
        return []
    return [(full, alias, wildcard)]


_RUST_STRIP_TOKEN_REGEX = re.compile(
    r"//[^\n]*"
    r'|/\*'
    r'|r(#+)"[\s\S]*?"\1'
    r'|"(?:\\.|[^"\\\n])*"'
)


# Perf A1: the same file content is stripped ~5.8x per warm run
# (profile 2026-12-18). The cache is char-bounded, not entry-bounded:
# keys are whole file contents, so an unbounded cache would retain
# source + stripped text for the life of a long process. Accounting
# counts content chars; real retention is roughly twice the cap
# (key + stripped value, more for non-ASCII), still bounded.
# Clearing on overflow (instead of LRU eviction) keeps the bound
# trivially true; a run's working set is one corpus, far under it.
_RUST_STRIP_CACHE_MAX_BYTES = 32 * 1024 * 1024
_RUST_STRIP_CACHE_MAX_ITEM_BYTES = 4 * 1024 * 1024
_rust_strip_cache: Dict[str, str] = {}
_rust_strip_cache_bytes = 0


def _rust_strip_comments_and_strings(content: str) -> str:
    """Replace Rust comments and string literals with spaces (preserving offsets and newlines)."""
    global _rust_strip_cache_bytes
    if not content:
        return content
    cached = _rust_strip_cache.get(content)
    if cached is not None:
        return cached
    result = _rust_strip_comments_and_strings_uncached(content)
    size = len(content)
    if size <= _RUST_STRIP_CACHE_MAX_ITEM_BYTES:
        if _rust_strip_cache_bytes + size > _RUST_STRIP_CACHE_MAX_BYTES:
            _rust_strip_cache.clear()
            _rust_strip_cache_bytes = 0
        _rust_strip_cache[content] = result
        _rust_strip_cache_bytes += size
    return result


def _rust_strip_comments_and_strings_uncached(content: str) -> str:
    out: List[str] = []
    pos = 0
    n = len(content)
    while pos < n:
        match = _RUST_STRIP_TOKEN_REGEX.search(content, pos)
        if not match:
            out.append(content[pos:])
            break
        start = match.start()
        if start > pos:
            out.append(content[pos:start])
        tok = match.group(0)
        if tok == "/*":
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
            out.append("\n".join(" " * len(line) for line in span.split("\n")) if "\n" in span else " " * len(span))
            pos = cur
        else:
            out.append("\n".join(" " * len(line) for line in tok.split("\n")) if "\n" in tok else " " * len(tok))
            pos = match.end()
    return "".join(out)


_RUST_INLINE_MOD_OPEN_REGEX = re.compile(r"(?:^|[;\s{}])mod\s+[A-Za-z_][\w]*\s*$")
_RUST_CFG_TEST_ATTR_REGEX = re.compile(r"#\[\s*cfg\s*\(\s*test\s*\)\s*\]")
_RUST_TEST_ATTR_REGEX = re.compile(r"#\[\s*(?:[A-Za-z_][\w]*::)*test\b")
_RUST_CARGO_BIN_EXE_REGEX = re.compile(
    r'\b(?:option_env|env)!\s*\(\s*"CARGO_BIN_EXE_([A-Za-z0-9_-]+)"\s*\)'
)
_RUST_PUB_USE_PREFIX_REGEX = re.compile(r"^[ \t]*pub(?:\([^)]*\))?\s+use\b")


def _rust_has_cfg_test_attr(clean: str, pos: int) -> bool:
    """Return True if immediately preceding attribute list includes `#[cfg(test)]`."""
    prefix = clean[:pos].rstrip()
    while prefix.endswith("]"):
        lb = prefix.rfind("#[")
        if lb == -1:
            break
        attr_text = prefix[lb:]
        if _RUST_CFG_TEST_ATTR_REGEX.search(attr_text):
            return True
        prefix = prefix[:lb].rstrip()
    return False


def _blank_preserve_newlines(segment: str) -> str:
    if "\n" not in segment:
        return " " * len(segment)
    return "\n".join(" " * len(line) for line in segment.split("\n"))


def rust_strip_cfg_test_blocks(clean: str) -> str:
    """Blank out `#[cfg(test)]`-annotated items and `mod ... { ... }` blocks while preserving newlines."""
    if "#[" not in clean:
        return clean
    out = list(clean)
    n = len(clean)
    for match in _RUST_CFG_TEST_ATTR_REGEX.finditer(clean):
        pos = match.end()
        while pos < n:
            while pos < n and clean[pos].isspace():
                pos += 1
            if clean.startswith("#[", pos):
                rb = clean.find("]", pos)
                if rb == -1:
                    break
                pos = rb + 1
            else:
                break
        depth = 0
        bracket_depth = 0
        paren_depth = 0
        end_pos = pos
        while end_pos < n:
            ch = clean[end_pos]
            if ch == "{":
                depth += 1
            elif ch == "}":
                if depth > 0:
                    depth -= 1
                    if depth == 0 and bracket_depth == 0 and paren_depth == 0:
                        end_pos += 1
                        break
            elif ch == "[":
                bracket_depth += 1
            elif ch == "]" and bracket_depth > 0:
                bracket_depth -= 1
            elif ch == "(":
                paren_depth += 1
            elif ch == ")" and paren_depth > 0:
                paren_depth -= 1
            elif ch == ";" and depth == 0 and bracket_depth == 0 and paren_depth == 0:
                end_pos += 1
                break
            end_pos += 1
        for k in range(match.start(), min(end_pos, n)):
            if out[k] != "\n":
                out[k] = " "
    return "".join(out)


def rust_strip_cfg_test_and_imports(clean: str) -> str:
    """Strip `#[cfg(test)]` blocks plus `use`/`mod` declarations from comment/string-stripped Rust code."""
    prod = rust_strip_cfg_test_blocks(clean)
    prod = RUST_USE_STATEMENT_REGEX.sub(lambda m: _blank_preserve_newlines(m.group(0)), prod)
    prod = RUST_MOD_REGEX.sub(lambda m: _blank_preserve_newlines(m.group(0)), prod)
    return prod


def rust_has_inline_tests(content: str) -> bool:
    """Return True when a Rust file defines inline `#[cfg(test)]` tests (`#[test]`)."""
    stripped = _rust_strip_comments_and_strings(content)
    return bool(_RUST_CFG_TEST_ATTR_REGEX.search(stripped) and _RUST_TEST_ATTR_REGEX.search(stripped))


_NON_CYCLIC_RUST_USAGES = frozenset({
    "rust_mod",
    "rust_pub_reexport",
    "rust_facade_reexport",
    "cfg_test_mod",
    "cfg_test_use",
})


def non_cyclic_rust_edges(shared_graph: Dict[str, Any]) -> Set[Tuple[str, str]]:
    """Return Rust structural/facade/test edges excluded from directed cycle detection."""
    excluded: Set[Tuple[str, str]] = set()
    for ed in shared_graph.get("edge_details") or ():
        if not isinstance(ed, dict):
            continue
        usages = set(ed.get("semantic_usages") or ())
        if not usages:
            continue
        if "cfg_test_mod" in usages or usages <= _NON_CYCLIC_RUST_USAGES:
            excluded.add((str(ed.get("source", "")), str(ed.get("target", ""))))
    return excluded


def rust_cargo_bin_exe_refs(content: str) -> List[str]:
    """Extract Cargo binary target names referenced via `env!("CARGO_BIN_EXE_<bin>")`."""
    stripped = strip_js_comments(content)
    return sorted(set(_RUST_CARGO_BIN_EXE_REGEX.findall(stripped)))


def parse_rust_imports(content: str) -> List[Dict[str, Any]]:
    """Parse Rust `use` + `mod` statements (R1), tracking `#[cfg(test)]` and `pub use` re-exports."""
    clean = _rust_strip_comments_and_strings(content)
    results: List[Dict[str, Any]] = []
    scan_pos = 0
    brace_depth = 0
    mod_depths: List[int] = []
    cfg_test_mod_depths: List[int] = []
    for match in RUST_USE_STATEMENT_REGEX.finditer(clean):
        target_pos = match.start()
        while scan_pos < target_pos:
            ch = clean[scan_pos]
            if ch == "{":
                brace_depth += 1
                ctx = clean[max(0, scan_pos - 64) : scan_pos]
                mod_match = _RUST_INLINE_MOD_OPEN_REGEX.search(ctx)
                if mod_match:
                    mod_depths.append(brace_depth)
                    mod_kw_pos = max(0, scan_pos - 64) + mod_match.start()
                    kw_m = re.search(r"\bmod\b", clean[mod_kw_pos:scan_pos])
                    mod_idx = (mod_kw_pos + kw_m.start()) if kw_m else -1
                    if mod_idx != -1 and _rust_has_cfg_test_attr(clean, mod_idx):
                        cfg_test_mod_depths.append(brace_depth)
            elif ch == "}" and brace_depth > 0:
                if mod_depths and mod_depths[-1] == brace_depth:
                    mod_depths.pop()
                if cfg_test_mod_depths and cfg_test_mod_depths[-1] == brace_depth:
                    cfg_test_mod_depths.pop()
                brace_depth -= 1
            scan_pos += 1
        inline_mod_depth = len(mod_depths)
        is_cfg_test = bool(cfg_test_mod_depths) or _rust_has_cfg_test_attr(clean, match.start())
        is_pub = bool(_RUST_PUB_USE_PREFIX_REGEX.match(match.group(0)))
        if is_cfg_test:
            init_usages = ["cfg_test_use"]
        elif is_pub:
            init_usages = ["rust_pub_reexport"]
        else:
            init_usages = ["rust_use"]
        for path, alias, wildcard in _expand_rust_use_spec(match.group(1)):
            symbol = alias or path.rsplit("::", 1)[-1]
            results.append({
                "raw_import": path,
                "import_nature": "runtime",
                "statement": match.group(0).strip(),
                "symbols": [symbol],
                "semantic_usages": list(init_usages),
                "language": "rust",
                "is_relative": False,
                "alias": alias,
                "wildcard": wildcard,
                "inline_mod_depth": inline_mod_depth,
                "cfg_test": is_cfg_test,
                "pub_reexport": is_pub,
            })
    clean_prod = rust_strip_cfg_test_and_imports(clean)
    for match in RUST_MOD_REGEX.finditer(clean):
        name = match.group(1)
        cfg_test = _rust_has_cfg_test_attr(clean, match.start())
        if cfg_test:
            usages = ["cfg_test_mod", "rust_mod"]
        elif re.search(rf"(?:(?<![\w.:])|\bself::){re.escape(name)}\s*::", clean_prod):
            usages = ["rust_mod", "rust_path_ref"]
        else:
            usages = ["rust_mod"]
        results.append({
            "raw_import": name,
            "import_nature": "runtime",
            "statement": match.group(0).strip(),
            "symbols": [name],
            "semantic_usages": usages,
            "language": "rust",
            "is_relative": False,
            "alias": None,
            "wildcard": False,
            "rust_mod": True,
            "cfg_test": cfg_test,
        })
    return results


def rust_pub_reexports(content: str, include_private: bool = False) -> List[Tuple[str, Optional[str], bool]]:
    """Extract expanded `(path, alias, wildcard)` triples from top-level Rust `use` statements.

    When `include_private` is False (default), only `pub` / `pub(...)` re-exports
    visible outside the module are returned. When True, top-level private `use`
    statements (visible to child submodules via `super::`) are also included.
    """
    clean = strip_js_comments(content)
    regex = RUST_USE_STATEMENT_REGEX if include_private else RUST_PUB_USE_STATEMENT_REGEX
    results: List[Tuple[str, Optional[str], bool]] = []
    for match in regex.finditer(clean):
        if include_private:
            line_start = clean.rfind("\n", 0, match.start()) + 1
            leading = clean[line_start : match.start()]
            if leading.strip(" \t"):
                continue
            # Skip indented `use` inside functions or inline `mod tests { use super::*; }`.
            if len(leading) > 0:
                continue
        for path, alias, wildcard in _expand_rust_use_spec(match.group(1)):
            results.append((path, alias, bool(wildcard)))
    return results


def _rust_modpath_from_rel(rel: str) -> Tuple[str, ...]:
    if rel.endswith(".rs"):
        rel = rel[:-3]
    parts = tuple(p for p in rel.split("/") if p not in ("", "."))
    if parts and parts[-1] == "mod":
        parts = parts[:-1]
    return parts


def rust_module_path_of(file_path: str, all_files: Iterable[str]) -> Tuple[str, Tuple[str, ...]]:
    """Return (crate_root, module_path) for a Rust file (R1).

    Crate root determination, in order:
    1. `lib.rs` / `main.rs` -> its own directory is the root, module ().
    2. Nearest ancestor directory containing `lib.rs` or `main.rs`
       (checked against the corpus file set, not the filesystem).
    3. Standalone Cargo target directories (`bin`, `examples`, `tests`,
       `benches`): never applies to `mod.rs`, and `examples`/`tests`/`benches`
       are only standalone crates outside a `lib.rs`/`main.rs` source tree
       (so `src/foo/tests/mod.rs` and `src/foo/tests/bar.rs` stay submodules
       of `src/`, while `src/bin/tool.rs` remains a binary crate).
    4. Otherwise the file itself is a standalone crate root, module ().
    Module path: the path from the root, `.rs` stripped, `/` -> `::`,
    with a trailing `mod` segment dropped (`foo/mod.rs` is module `foo`).
    """
    norm = normalize_path(file_path)
    base = os.path.basename(norm)
    parent = os.path.dirname(norm)
    if base in ("lib.rs", "main.rs"):
        return parent or ".", ()
    files = set(normalize_path(f) for f in all_files)
    ancestors: List[str] = []
    cur = parent
    while True:
        ancestors.append(cur)
        if not cur or cur in (".", "/"):
            break
        nxt = os.path.dirname(cur)
        if nxt == cur:
            break
        cur = nxt
    matched_root: Optional[str] = None
    for ancestor in ancestors:
        prefix = (ancestor + "/") if ancestor not in ("", ".") else ""
        if prefix + "lib.rs" in files or prefix + "main.rs" in files:
            matched_root = ancestor or "."
            break
    parent_name = os.path.basename(parent)
    grandparent_root = normalize_path(os.path.dirname(parent) or ".")
    if base != "mod.rs":
        if parent_name == "bin" and (matched_root is None or grandparent_root == matched_root):
            return norm, ()
        if parent_name in ("examples", "tests", "benches") and matched_root is None:
            return norm, ()
    if matched_root is not None:
        if matched_root == ".":
            rel = norm
        else:
            rel = norm[len(matched_root) + 1 :] if norm.startswith(matched_root + "/") else norm
        return matched_root, _rust_modpath_from_rel(rel)
    return norm, ()


_RUST_TOML_SECTION_REGEX = re.compile(r"^\[(.+?)\]\s*$", re.MULTILINE)
_RUST_TOML_NAME_REGEX = re.compile(r'^name\s*=\s*"([^"]+)"', re.MULTILINE)
_RUST_TOML_PATH_REGEX = re.compile(r'^path\s*=\s*"([^"]+)"', re.MULTILINE)
_RUST_TOML_BUILD_REGEX = re.compile(r'^build\s*=\s*(?:"([^"]+)"|(false))', re.MULTILINE)
_RUST_TOML_AUTOBINS_REGEX = re.compile(r"^autobins\s*=\s*(true|false)\b", re.MULTILINE)
_RUST_TOML_CRATE_TYPE_REGEX = re.compile(r"^crate-type\s*=\s*\[([^\]]*)\]", re.MULTILINE | re.DOTALL)


def rust_cargo_targets(manifest_text: str) -> Dict[str, Any]:
    """Parse [package], [lib], and [[bin]] targets from a Cargo.toml manifest."""
    chunks: List[Tuple[str, str]] = []
    current = ""
    start = 0
    for match in _RUST_TOML_SECTION_REGEX.finditer(manifest_text):
        chunks.append((current, manifest_text[start : match.start()]))
        current = match.group(1).strip()
        start = match.end()
    chunks.append((current, manifest_text[start:]))

    package_text = ""
    for sec, body in chunks:
        if sec == "package":
            package_text = body
            break

    pkg_match = _RUST_TOML_NAME_REGEX.search(package_text)
    package = pkg_match.group(1) if pkg_match else ""
    build_match = _RUST_TOML_BUILD_REGEX.search(package_text)
    build_script: Optional[str] = "build.rs"
    if build_match:
        build_script = None if build_match.group(2) == "false" else build_match.group(1)
    autobins_match = _RUST_TOML_AUTOBINS_REGEX.search(package_text)
    autobins = (autobins_match.group(1) != "false") if autobins_match else True

    lib_declared = False
    lib_name = package.replace("-", "_") if package else ""
    lib_path = "src/lib.rs"
    crate_types: List[str] = []
    bins: List[Dict[str, str]] = []

    for sec, body in chunks:
        if sec == "lib":
            lib_declared = True
            nm = _RUST_TOML_NAME_REGEX.search(body)
            if nm:
                lib_name = nm.group(1)
            pm = _RUST_TOML_PATH_REGEX.search(body)
            if pm:
                lib_path = pm.group(1)
            ct = _RUST_TOML_CRATE_TYPE_REGEX.search(body)
            if ct:
                crate_types = re.findall(r'"([^"]+)"', ct.group(1))
        elif sec == "[bin]":
            nm = _RUST_TOML_NAME_REGEX.search(body)
            pm = _RUST_TOML_PATH_REGEX.search(body)
            bins.append({
                "name": nm.group(1) if nm else "",
                "path": pm.group(1) if pm else "",
            })

    return {
        "package_name": package,
        "lib_name": lib_name,
        "has_lib": lib_declared,
        "lib_path": lib_path,
        "crate_types": crate_types,
        "bins": bins,
        "autobins": autobins,
        "build_script": build_script,
    }


def rust_cargo_package_name(manifest_text: str) -> Tuple[str, str]:
    """Return (package_name, lib_name) from a Cargo.toml text (R1).

    The lib target name defaults to the package name with `-` -> `_`;
    an explicit `[lib] name` overrides it. Returns ("", "") when no
    `[package] name` is present.
    """
    parsed = rust_cargo_targets(manifest_text)
    if not parsed["package_name"]:
        return "", ""
    return parsed["package_name"], parsed["lib_name"]


_CARGO_DEP_SECTION_RE = re.compile(
    r"^\s*\[(?:target\.[^\]]+\.)?(?:dev-|build-)?dependencies(?:\.([A-Za-z0-9_-]+))?\]\s*$"
)
_CARGO_ANY_SECTION_RE = re.compile(r"^\s*\[")
_CARGO_DEP_KEY_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_-]*)\s*(?:=|\.)")


def rust_cargo_external_deps(manifest_text: str) -> Set[str]:
    """Return normalized crate identifiers declared in Cargo dependency sections."""
    deps: Set[str] = set()
    in_dep_table = False
    for raw_line in manifest_text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        sec_m = _CARGO_DEP_SECTION_RE.match(line)
        if sec_m:
            sub_dep = sec_m.group(1)
            if sub_dep:
                deps.add(sub_dep.replace("-", "_"))
                in_dep_table = False
            else:
                in_dep_table = True
            continue
        if _CARGO_ANY_SECTION_RE.match(line):
            in_dep_table = False
            continue
        if in_dep_table:
            key_m = _CARGO_DEP_KEY_RE.match(line)
            if key_m:
                deps.add(key_m.group(1).replace("-", "_"))
    return deps


_ENTRYPOINT_KIND_PRIORITY = {
    "android_manifest": 100,
    "ssr_bootstrap": 95,
    "browser_bootstrap": 95,
    "package_bin": 92,
    "binary_entry": 90,
    "rust_lib_crate": 88,
    "package_script": 86,
    "package_main": 85,
    "server_http": 84,
    "cli_shebang": 80,
    "app_bootstrap": 78,
    "rust_build_script": 76,
    "rust_example": 74,
    "tool_config_entry": 70,
}

_CLI_SHEBANG_REGEX = re.compile(
    r"^#!\s*(?:/usr/bin/env\s+(?:-\S+\s+)*(?:node|tsx|ts-node|bun|deno|python3?|sh|bash)|/\S+/(?:node|python3?|sh|bash))\b"
)

_TOOL_CONFIG_REGEX = re.compile(
    r"^(?:(?:vite|vitest|eslint|tailwind|postcss|next|nuxt|astro|svelte|"
    r"webpack|rollup|jest|playwright|babel|prettier|tsup|esbuild|"
    r"drizzle|prisma|turbo)\.config\.(?:js|mjs|cjs|ts|mts|cts)|"
    r"\.(?:eslint|prettier)rc\.(?:js|cjs|mjs))$"
)

_DEFAULT_MANIFEST_SKIP_DIRS = frozenset({
    ".git", "node_modules", "dist", "build", ".gradle", ".angular",
    ".next", "out", "target", "coverage", "vendor", "fixtures_min",
})


def has_cli_shebang(content: str) -> bool:
    """Return True when *content* begins with a script/CLI interpreter shebang."""
    if not content:
        return False
    first_line = content.split("\n", 1)[0].strip()
    return _CLI_SHEBANG_REGEX.match(first_line) is not None


def is_tool_config_file(file_path: str) -> bool:
    """Return True for build/linter/test tool config files (never app modules)."""
    return _TOOL_CONFIG_REGEX.match(os.path.basename(str(file_path))) is not None


def pick_preferred_entrypoint(
    *candidates: Tuple[bool, str, float],
) -> Tuple[bool, str, float]:
    """Choose the highest-priority entrypoint classification deterministically."""
    best: Tuple[int, float, str] = (-1, -1.0, "none")
    for is_ep, kind, conf in candidates:
        if not is_ep or not kind or kind == "none":
            continue
        prio = 110 if kind.startswith("project_calibration:") else _ENTRYPOINT_KIND_PRIORITY.get(kind, 50)
        score = (prio, float(conf), kind)
        if score > best:
            best = score
    if best[0] < 0:
        return False, "none", 0.0
    return True, best[2], best[1]


def _set_ep_candidate(
    table: Dict[str, Tuple[str, float]],
    file_path: str,
    kind: str,
    confidence: float,
) -> None:
    if file_path in table:
        existing_kind, existing_conf = table[file_path]
        _, chosen_kind, chosen_conf = pick_preferred_entrypoint(
            (True, existing_kind, existing_conf),
            (True, kind, confidence),
        )
        table[file_path] = (chosen_kind, chosen_conf)
    else:
        table[file_path] = (kind, confidence)


def rust_manifest_entrypoints(
    scan_root: str,
    all_files_set: Set[str],
    ignore_dirs: Optional[Set[str]] = None,
) -> Dict[str, Tuple[str, float]]:
    """Identify Rust crate library/binary/build/example entrypoints from Cargo.toml."""
    if not scan_root or not os.path.isdir(scan_root):
        return {}
    ignored = set(_DEFAULT_MANIFEST_SKIP_DIRS)
    if ignore_dirs:
        ignored.update(ignore_dirs)

    manifest_dirs: List[str] = []
    for dirpath, dirnames, filenames in os.walk(scan_root):
        dirnames[:] = sorted(
            d for d in dirnames if d not in ignored and not d.startswith(".")
        )
        if "Cargo.toml" in filenames:
            manifest_dirs.append(dirpath)

    entrypoints: Dict[str, Tuple[str, float]] = {}
    for pkg_dir in sorted(manifest_dirs):
        manifest_file = os.path.join(pkg_dir, "Cargo.toml")
        try:
            with open(manifest_file, "r", encoding="utf-8", errors="ignore") as fh:
                text = fh.read()
        except OSError:
            continue

        targets = rust_cargo_targets(text)
        pkg_norm = normalize_path(pkg_dir)

        def _join(rel_target: str) -> str:
            rel_norm = normalize_path(rel_target)
            if pkg_norm in ("", "."):
                return rel_norm
            return normalize_path(os.path.join(pkg_norm, rel_norm))

        lib_cand = _join(targets.get("lib_path") or "src/lib.rs")
        if lib_cand in all_files_set:
            _set_ep_candidate(entrypoints, lib_cand, "rust_lib_crate", 0.90)

        for bin_entry in targets.get("bins") or []:
            raw_path = bin_entry.get("path") or ""
            b_name = bin_entry.get("name") or ""
            cands: List[str] = []
            if raw_path:
                cands.append(_join(raw_path))
            else:
                if b_name:
                    cands.append(_join(f"src/bin/{b_name}.rs"))
                    cands.append(_join(f"src/bin/{b_name}/main.rs"))
                if not b_name or b_name == targets.get("package_name"):
                    cands.append(_join("src/main.rs"))
            for cand in cands:
                if cand in all_files_set:
                    _set_ep_candidate(entrypoints, cand, "binary_entry", 0.90)

        if targets.get("autobins", True):
            main_cand = _join("src/main.rs")
            if main_cand in all_files_set:
                _set_ep_candidate(entrypoints, main_cand, "binary_entry", 0.90)
            bin_prefix = _join("src/bin") + "/"
            for fp in sorted(all_files_set):
                if fp.startswith(bin_prefix) and fp.endswith(".rs"):
                    rel_bin = fp[len(bin_prefix):]
                    if "/" not in rel_bin or rel_bin.endswith("/main.rs"):
                        _set_ep_candidate(entrypoints, fp, "binary_entry", 0.90)

        build_rel = targets.get("build_script")
        if build_rel:
            build_cand = _join(build_rel)
            if build_cand in all_files_set:
                _set_ep_candidate(entrypoints, build_cand, "rust_build_script", 0.85)

        ex_prefix = _join("examples") + "/"
        for fp in sorted(all_files_set):
            if fp.startswith(ex_prefix) and fp.endswith(".rs"):
                rel_ex = fp[len(ex_prefix):]
                if "/" not in rel_ex or rel_ex.endswith("/main.rs"):
                    _set_ep_candidate(entrypoints, fp, "rust_example", 0.80)

    return entrypoints


def _collect_export_targets(value: Any) -> List[str]:
    targets: List[str] = []
    if isinstance(value, str):
        targets.append(value)
    elif isinstance(value, list):
        for item in value:
            targets.extend(_collect_export_targets(item))
    elif isinstance(value, dict):
        for k in sorted(value.keys()):
            targets.extend(_collect_export_targets(value[k]))
    return targets


def package_json_entrypoints(
    scan_root: str,
    all_files_set: Set[str],
    ignore_dirs: Optional[Set[str]] = None,
) -> Dict[str, Tuple[str, float]]:
    """Identify JS/TS entrypoints referenced by package.json main/bin/exports/scripts."""
    if not scan_root or not os.path.isdir(scan_root):
        return {}
    ignored = set(_DEFAULT_MANIFEST_SKIP_DIRS)
    if ignore_dirs:
        ignored.update(ignore_dirs)

    manifest_dirs: List[str] = []
    for dirpath, dirnames, filenames in os.walk(scan_root):
        dirnames[:] = sorted(
            d for d in dirnames if d not in ignored and not d.startswith(".")
        )
        if "package.json" in filenames:
            manifest_dirs.append(dirpath)

    entrypoints: Dict[str, Tuple[str, float]] = {}
    for pkg_dir in sorted(manifest_dirs):
        pkg_file = os.path.join(pkg_dir, "package.json")
        try:
            with open(pkg_file, "r", encoding="utf-8", errors="ignore") as fh:
                data = json.loads(fh.read())
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        pkg_norm = normalize_path(pkg_dir)

        def _resolve_ref(raw_ref: str) -> Optional[str]:
            token = raw_ref.strip().strip('"').strip("'").rstrip(";,")
            if not token or token in (".", "..") or token.startswith("-"):
                return None
            if "*" in token or "://" in token or "node_modules/" in token:
                return None
            if "=" in token and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", token):
                token = token.split("=", 1)[1].strip().strip('"').strip("'")
                if not token:
                    return None
            rel_norm = normalize_path(token)
            joined = rel_norm if pkg_norm in ("", ".") else normalize_path(os.path.join(pkg_norm, rel_norm))
            for cand in [joined] + candidate_targets(joined, "javascript"):
                if cand in all_files_set:
                    return cand
            return None

        bin_val = data.get("bin")
        if isinstance(bin_val, str):
            matched = _resolve_ref(bin_val)
            if matched:
                _set_ep_candidate(entrypoints, matched, "package_bin", 0.95)
        elif isinstance(bin_val, dict):
            for _, target in sorted(bin_val.items()):
                if isinstance(target, str):
                    matched = _resolve_ref(target)
                    if matched:
                        _set_ep_candidate(entrypoints, matched, "package_bin", 0.95)

        for field in ("main", "module", "browser"):
            val = data.get(field)
            if isinstance(val, str):
                matched = _resolve_ref(val)
                if matched:
                    _set_ep_candidate(entrypoints, matched, "package_main", 0.90)

        for target in _collect_export_targets(data.get("exports")):
            matched = _resolve_ref(target)
            if matched:
                _set_ep_candidate(entrypoints, matched, "package_main", 0.90)

        scripts = data.get("scripts")
        if isinstance(scripts, dict):
            for _, cmd in sorted(scripts.items()):
                if not isinstance(cmd, str) or not cmd.strip():
                    continue
                for q1, q2 in re.findall(r'"([^"]+)"|\'([^\']+)\'', cmd):
                    matched = _resolve_ref(q1 or q2)
                    if matched:
                        _set_ep_candidate(entrypoints, matched, "package_script", 0.90)
                for seg in re.split(r"&&|\|\||[;|]", cmd):
                    tokens = seg.strip().split()
                    for idx in range(len(tokens)):
                        for span in (1, 2, 3):
                            if idx + span > len(tokens):
                                break
                            phrase = " ".join(tokens[idx : idx + span])
                            matched = _resolve_ref(phrase)
                            if matched:
                                _set_ep_candidate(entrypoints, matched, "package_script", 0.90)

    return entrypoints



_WORKER_URL_REGEX = re.compile(
    r"""new\s+(?:Shared)?Worker\s*\(\s*new\s+URL\(\s*["']([^"']+)["']"""
    r"""\s*,\s*import\.meta\.url\s*\)"""
)


def worker_url_imports(content: str) -> List[str]:
    """Relative module specifiers from the worker-construction idiom.

    Only ``new Worker(new URL('<lit>', import.meta.url))`` (or
    ``SharedWorker``) counts: that is the Angular/Vite idiom for a
    real reference to a sibling module, often without extension. A
    bare ``new URL('<lit>', import.meta.url)`` elsewhere is usually a
    non-module asset (image, stylesheet, data file), so it must not
    become an import edge; the indirect form (URL bound to a variable
    first, then passed to ``Worker``) is a declared miss. Only
    relative literals count — a bare name resolves against the
    importing file's directory per URL semantics, so it is normalized
    to ``./<name>``. Absolute, scheme (``https:``, ``data:``,
    ``blob:``), and protocol-relative literals are external and never
    become edges.
    """
    specifiers: List[str] = []
    for literal in _WORKER_URL_REGEX.findall(content):
        lit = literal.strip().split("?")[0].split("#")[0]
        if not lit or lit.startswith("/") or "://" in lit:
            continue
        if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", lit):
            continue
        if not lit.startswith("."):
            lit = "./" + lit
        if lit not in specifiers:
            specifiers.append(lit)
    return specifiers


def _blank_js_comments(content: str) -> str:
    """Blank // and /* */ comments, keep strings and positions."""
    out: List[str] = []
    i, n = 0, len(content)
    while i < n:
        ch = content[i]
        nxt = content[i + 1] if i + 1 < n else ""
        if ch in ("'", '"', "`"):
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                out.append(content[i])
                if content[i] == "\\" and i + 1 < n:
                    out.append(content[i + 1])
                    i += 2
                    continue
                if content[i] == quote:
                    i += 1
                    break
                i += 1
        elif ch == "/" and nxt == "/":
            while i < n and content[i] != "\n":
                out.append(" ")
                i += 1
        elif ch == "/" and nxt == "*":
            out.append("  ")
            i += 2
            while i < n and content[i:i + 2] != "*/":
                out.append("\n" if content[i] == "\n" else " ")
                i += 1
            if i < n:
                out.append("  ")
                i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


_DYNAMIC_CONTEXT_REGEX = re.compile(
    r"(?<![\w$.])(import|path\s*\.\s*(?:join|resolve))\s*\("
)
_STRING_LITERAL_REGEX = re.compile(r"""['"`]([^'"`\\]+)['"`]""")


def dynamic_import_basename_refs(content: str) -> List[Tuple[str, str]]:
    """(basename, reason) literals composed into a dynamic path.

    ``import(path.join(dir, 'node.mjs'))`` references a module whose
    directory is computed, so the literal alone cannot prove which
    same-named file loads. Only a basename literal (no path
    separator, source extension) inside an ``import(...)`` or
    ``path.join``/``path.resolve`` expression counts; the same string
    elsewhere (a constant, a log line, an existsSync check on a bare
    name) is not a reference. Callers must treat matches as
    ambiguous candidates, never certain edges.

    The reason separates evidence strength: ``dynamic_import`` when
    the literal sits inside an ``import(...)`` expression (a load is
    proven, only the directory is not), versus
    ``path_composition_only`` for a bare ``path.join``/``resolve``
    with no import around it — that proves a path is composed,
    possibly only for an existence check, a weaker existence
    reference. When both contexts contain the same literal the
    stronger reason wins.
    """
    clean = _blank_js_comments(content)
    reasons: Dict[str, str] = {}
    order: List[str] = []
    for match in _DYNAMIC_CONTEXT_REGEX.finditer(clean):
        reason = (
            "dynamic_import"
            if match.group(1) == "import"
            else "path_composition_only"
        )
        # Balanced-paren scan from the opening paren, string-aware.
        depth = 0
        i = match.end() - 1
        start = i
        while i < len(clean):
            ch = clean[i]
            if ch in ("'", '"', "`"):
                quote = ch
                i += 1
                while i < len(clean) and clean[i] != quote:
                    i += 2 if clean[i] == "\\" else 1
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        expr = clean[start:i + 1]
        for literal in _STRING_LITERAL_REGEX.findall(expr):
            lit = literal.strip()
            if (
                "/" not in lit
                and "\\" not in lit
                and lit.lower().endswith(JS_SOURCE_EXTENSIONS)
            ):
                if lit not in reasons:
                    reasons[lit] = reason
                    order.append(lit)
                elif reason == "dynamic_import":
                    reasons[lit] = reason
    return [(lit, reasons[lit]) for lit in order]


def dynamic_import_basenames(content: str) -> List[str]:
    """Basename literals only; see dynamic_import_basename_refs."""
    return [lit for lit, _ in dynamic_import_basename_refs(content)]


_SHELL_INTERPRETERS = frozenset({"bash", "sh", "zsh", "dash", "ksh", "ash"})
_SHELL_WRAPPERS = frozenset(
    {"exec", "command", "builtin", "sudo", "env", "time", "nice", "nohup"}
)
_SHELL_KEYWORDS = frozenset(
    {"if", "then", "else", "elif", "while", "until", "do", "!", "{", "}",
     "case", "esac", "for", "select", "function"}
)
_SHELL_ASSIGNMENT_REGEX = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def _shell_lex(content: str) -> Tuple[List[Tuple[str, str]], List[str]]:
    """Tokenize shell into (value, kind) plus substitution bodies.

    kind is ``word``, ``op`` (segment separator / redirection), or
    ``newline``. Comments are dropped (``#`` only at token start,
    outside quotes — ``a#b`` is a word). Quoted text stays one word
    with quotes removed, so ``echo "bash ./x.sh"`` is an echo with a
    string argument, never a reference. ``$(...)`` and backtick
    bodies are collected for recursive parsing and kept raw inside
    their word, so ``"$DIR/lib.sh"`` reads as one dynamic path.
    """
    tokens: List[Tuple[str, str]] = []
    substitutions: List[str] = []
    i, n = 0, len(content)
    word: List[str] = []

    def flush() -> None:
        if word:
            tokens.append(("".join(word), "word"))
            word.clear()

    while i < n:
        ch = content[i]
        if ch in " \t\r":
            flush()
            i += 1
        elif ch == "\n":
            flush()
            tokens.append(("\n", "newline"))
            i += 1
        elif ch == "#" and not word:
            while i < n and content[i] != "\n":
                i += 1
        elif ch == "'":
            i += 1
            while i < n and content[i] != "'":
                word.append(content[i])
                i += 1
            i += 1  # closing quote (or EOF)
        elif ch == '"':
            i += 1
            while i < n and content[i] != '"':
                if content[i] == "\\" and i + 1 < n and content[i + 1] in '$`"\\\n':
                    if content[i + 1] != "\n":
                        word.append(content[i + 1])
                    i += 2
                elif content[i] == "$" and i + 1 < n and content[i + 1] == "(":
                    body, i = _shell_consume_substitution(content, i)
                    word.append("$(" + body + ")")
                    substitutions.append(body)
                elif content[i] == "`":
                    body, i = _shell_consume_backtick(content, i)
                    word.append("`" + body + "`")
                    substitutions.append(body)
                else:
                    word.append(content[i])
                    i += 1
            i += 1
        elif ch == "\\" and i + 1 < n:
            if content[i + 1] != "\n":
                word.append(content[i + 1])
            i += 2
        elif ch == "$" and i + 1 < n and content[i + 1] == "(":
            body, i = _shell_consume_substitution(content, i)
            word.append("$(" + body + ")")
            substitutions.append(body)
        elif ch == "`":
            body, i = _shell_consume_backtick(content, i)
            word.append("`" + body + "`")
            substitutions.append(body)
        elif ch in ";&|()<>":
            flush()
            op = ch
            i += 1
            while i < n and content[i] in "&|<>":
                op += content[i]
                i += 1
            tokens.append((op, "op"))
        else:
            word.append(ch)
            i += 1
    flush()
    return tokens, substitutions


def _shell_consume_substitution(content: str, i: int) -> Tuple[str, int]:
    """Consume ``$(...)`` at *i*; return (inner body, index past ``)``)."""
    depth = 0
    start = i + 2
    i += 1  # at '('
    n = len(content)
    while i < n:
        ch = content[i]
        if ch in ("'", '"'):
            quote = ch
            i += 1
            while i < n and content[i] != quote:
                i += 2 if content[i] == "\\" and quote == '"' else 1
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return content[start:i], i + 1
        i += 1
    return content[start:], n


def _shell_consume_backtick(content: str, i: int) -> Tuple[str, int]:
    end = content.find("`", i + 1)
    if end == -1:
        return content[i + 1:], len(content)
    return content[i + 1:end], end + 1


def _shell_path_item(path: str, statement: str) -> Optional[Dict[str, Any]]:
    """Classify one command-position path token as a reference item.

    A literal relative path ending in a shell extension is a certain
    ``script_reference``. A path with a computed directory
    (``$DIR/lib.sh``, ``$(dirname "$0")/lib.sh``, globs, ``~``) but a
    literal shell basename is a dynamic candidate: the basename is
    proven, which same-named file runs is not. Absolute paths are
    external; a fully computed name (``bash "$SCRIPT"``) proves
    nothing and records nothing.
    """
    if not path or path.startswith("/"):
        return None
    basename = path.rsplit("/", 1)[-1]
    if not basename.lower().endswith(SHELL_SOURCE_EXTENSIONS):
        return None
    if any(c in path for c in "$`*?") or path.startswith("~"):
        if any(c in basename for c in "$`*?"):
            return None
        return {
            "raw_import": basename,
            "import_nature": "script_reference",
            "language": "shell",
            "statement": statement,
            "shell_dynamic_basename": basename,
            "symbols": [],
            "semantic_usages": [],
        }
    return {
        "raw_import": path,
        "import_nature": "script_reference",
        "language": "shell",
        "statement": statement,
        "symbols": [],
        "semantic_usages": [],
    }


def parse_shell_references(content: str, _depth: int = 0) -> List[Dict[str, Any]]:
    """Script references from shell command position only.

    ``source``/``.``, an interpreter invocation (``bash x.sh``,
    flags skipped, ``-c`` bodies parsed recursively), wrappers
    (``exec``/``sudo``/``env``/…), and direct path invocation
    (``./x.sh``) are references. The same text in a comment, a
    string argument (``echo "./x.sh"``), or an assignment
    (``X=./x.sh``) is not — only command position counts. Declared
    limits: extensionless sourced libs are not graph nodes, heredoc
    bodies are not blanked, and a fully computed script name records
    nothing.
    """
    if _depth > 3 or not content:
        return []
    tokens, substitutions = _shell_lex(content)
    items: List[Dict[str, Any]] = []
    seen: Set[Tuple[str, str, bool]] = set()

    def add(item: Optional[Dict[str, Any]]) -> None:
        if item is None:
            return
        key = (
            item["statement"],
            item["raw_import"],
            "shell_dynamic_basename" in item,
        )
        if key not in seen:
            seen.add(key)
            items.append(item)

    segments: List[List[str]] = [[]]
    skip_next = False
    for value, kind in tokens:
        if kind == "newline" or (kind == "op" and value not in (">", ">>", "<", "<<", ">&", "<&")):
            segments.append([])
            skip_next = False
        elif kind == "op":
            skip_next = True  # redirection target is not a command
        elif skip_next:
            skip_next = False
        else:
            segments[-1].append(value)

    for segment in segments:
        words = list(segment)
        while words and (
            words[0] in _SHELL_KEYWORDS
            or _SHELL_ASSIGNMENT_REGEX.match(words[0])
        ):
            words.pop(0)
        while words and os.path.basename(words[0]) in _SHELL_WRAPPERS:
            words.pop(0)
            while words and (
                words[0].startswith("-")
                or _SHELL_ASSIGNMENT_REGEX.match(words[0])
            ):
                flag = words.pop(0)
                if flag in ("-u", "-g") and words:
                    words.pop(0)
            while words and words[0] in _SHELL_KEYWORDS:
                words.pop(0)
        if not words:
            continue
        command = words[0]
        base = os.path.basename(command)
        args = words[1:]
        if base in ("source", "."):
            target = next((a for a in args if not a.startswith("-")), None)
            if target:
                add(_shell_path_item(target, "source"))
        elif base in _SHELL_INTERPRETERS:
            idx = 0
            while idx < len(args):
                arg = args[idx]
                if arg == "-c" and idx + 1 < len(args):
                    for sub in parse_shell_references(args[idx + 1], _depth + 1):
                        add(sub)
                    break
                if arg.startswith("-"):
                    idx += 1
                    continue
                add(_shell_path_item(arg, "interpreter"))
                break
        elif "/" in command:
            add(_shell_path_item(command, "path_call"))
        elif command.lower().endswith(SHELL_SOURCE_EXTENSIONS):
            # Bare name invocation resolves through PATH, not the
            # repo: candidate only, never a certain edge.
            item = _shell_path_item(command, "path_call")
            if item is not None and "shell_dynamic_basename" not in item:
                item = dict(item)
                item["shell_dynamic_basename"] = command
            add(item)

    for body in substitutions:
        for sub in parse_shell_references(body, _depth + 1):
            add(sub)
    return items


def shell_entrypoint_candidate(content: str, executable: bool) -> Optional[str]:
    """Declared shell-entrypoint signal, or None.

    A shell shebang and/or the executable bit say the file is meant
    to be run directly — weaker than a declared entrypoint
    (package.json bin, calibration), so callers report a
    *candidate*. Neither signal means an unreferenced shell file
    stays an honest orphan.
    """
    first_line = content.split("\n", 1)[0].strip() if content else ""
    shebang = bool(
        re.match(r"^#!\s*(?:/usr/bin/env\s+(?:-\S+\s+)*|/\S+/)", first_line)
        and re.search(r"\b(?:sh|bash|zsh|dash|ksh|ash)\b", first_line)
    )
    if shebang and executable:
        return "shell_shebang_executable"
    if shebang:
        return "shell_shebang"
    if executable:
        return "shell_executable"
    return None


def _mask_js_strings_and_comments(content: str) -> str:
    """Blank string/comment contents, keep code and positions."""
    clean = _blank_js_comments(content)
    out: List[str] = []
    i, n = 0, len(clean)
    while i < n:
        ch = clean[i]
        if ch in ("'", '"', "`"):
            quote = ch
            out.append(quote)
            i += 1
            while i < n:
                if clean[i] == "\\" and i + 1 < n:
                    out.append("  ")
                    i += 2
                    continue
                if clean[i] == quote:
                    out.append(quote)
                    i += 1
                    break
                out.append("\n" if clean[i] == "\n" else " ")
                i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


_USAGE_STRING_REGEX = re.compile(r"""['"`][^'"`]*\busage\s*:""", re.IGNORECASE)
_MAIN_GUARD_REGEX = re.compile(
    r"require\.main\s*===?\s*module"
    r"|import\.meta\.url\s*===?"
    r"|process\.argv\[1\]"
)
_DEFINED_FN_REGEX = re.compile(
    r"^(?:export\s+)?(?:async\s+)?function\s+(\w+)"
    r"|^(?:export\s+)?(?:const|let|var)\s+(\w+)\s*=\s*"
    r"(?:async\s+)?(?:function\b|\([^)]*\)\s*=>|\w+\s*=>)",
    re.MULTILINE,
)
_TOP_CALL_REGEX = re.compile(r"^\s*(?:await\s+|void\s+)?(\w+)\s*\(")


def cli_entrypoint_candidate(content: str) -> Optional[str]:
    """Declared CLI-entrypoint signal, or None.

    Two content signals, both weaker than a declared entrypoint
    (shebang, package.json, manifest), so callers report a
    *candidate*, never certainty:

    - ``cli_argv``: ``process.argv`` read at top level (brace depth
      zero — inside a function it is library code) together with a
      usage string or a main guard.
    - ``top_level_main_call``: a locally defined function invoked at
      top level in a file with no exports — running the file is the
      point (``trainRL().catch(console.error)``). A file that
      exports (ESM ``export`` or CommonJS ``module.exports`` /
      ``exports.``) is a library with an init call, not this signal.

    Directory location (``scripts/``) is deliberately not a signal.
    Brace depth is a heuristic over masked strings/comments; regex
    literals containing braces can skew it, which is why the result
    is a candidate class rather than an entrypoint claim.
    """
    masked = _mask_js_strings_and_comments(content)
    depth = 0
    argv_top_level = False
    defined = {
        m.group(1) or m.group(2) for m in _DEFINED_FN_REGEX.finditer(masked)
    }
    has_exports = bool(re.search(
        r"^export\b"
        r"|^\s*(?:module\s*\.\s*exports|exports\s*(?:\.|\[|=))",
        masked, re.MULTILINE,
    ))
    top_call = False
    for line in masked.split("\n"):
        if depth == 0:
            if "process.argv" in line:
                argv_top_level = True
            call = _TOP_CALL_REGEX.match(line)
            if (
                call
                and call.group(1) in defined
                and not re.match(
                    r"^\s*(?:async\s+)?function\b", line
                )
            ):
                top_call = True
        depth += line.count("{") - line.count("}")
        if depth < 0:
            depth = 0
    if argv_top_level and (
        _USAGE_STRING_REGEX.search(content)
        or _MAIN_GUARD_REGEX.search(masked)
    ):
        return "cli_argv"
    if top_call and not has_exports:
        return "top_level_main_call"
    return None


def _package_json_dirs(
    scan_root: str, ignore_dirs: Optional[Set[str]]
) -> List[str]:
    ignored = set(_DEFAULT_MANIFEST_SKIP_DIRS)
    if ignore_dirs:
        ignored.update(ignore_dirs)
    manifest_dirs: List[str] = []
    for dirpath, dirnames, filenames in os.walk(scan_root):
        dirnames[:] = sorted(
            d for d in dirnames if d not in ignored and not d.startswith(".")
        )
        if "package.json" in filenames:
            manifest_dirs.append(dirpath)
    return sorted(manifest_dirs)


def _npm_glob_regex(pattern: str) -> "re.Pattern[str]":
    return re.compile("^(?:" + _npm_glob_body(pattern) + ")$")


def _npm_glob_body(pattern: str) -> str:
    """Translate an npm ``files[]`` glob to a regex (minimatch subset).

    ``*`` and ``?`` do not cross ``/``; ``**`` does (``**/`` also
    matches zero directories). Character classes and ``{a,b}``
    alternation are supported. Declared simplifications versus full
    minimatch: no extglob (``+(...)`` etc.), no backslash escaping,
    and ``*`` matches leading dots.
    """
    out: List[str] = []
    i, n = 0, len(pattern)
    while i < n:
        ch = pattern[i]
        if ch == "*":
            if pattern.startswith("**/", i):
                out.append("(?:.*/)?")
                i += 3
            elif pattern.startswith("/**", i) and i + 3 == n:
                out.append("(?:/.*)?")
                i += 3
            elif pattern.startswith("**", i):
                out.append(".*")
                i += 2
            else:
                out.append("[^/]*")
                i += 1
        elif ch == "?":
            out.append("[^/]")
            i += 1
        elif ch == "[":
            j = i + 1
            if j < n and pattern[j] in "!^":
                j += 1
            if j < n and pattern[j] == "]":
                j += 1
            while j < n and pattern[j] != "]":
                j += 1
            if j >= n:
                out.append(re.escape(ch))
                i += 1
            else:
                body = pattern[i + 1:j]
                if body.startswith("!"):
                    body = "^" + body[1:]
                out.append("[" + body.replace("\\", "\\\\") + "]")
                i = j + 1
        elif ch == "{":
            depth, j = 1, i + 1
            while j < n and depth:
                if pattern[j] == "{":
                    depth += 1
                elif pattern[j] == "}":
                    depth -= 1
                j += 1
            if depth:
                out.append(re.escape(ch))
                i += 1
            else:
                inner = pattern[i + 1:j - 1]
                parts, depth2, start = [], 0, 0
                for k, c in enumerate(inner):
                    if c == "{":
                        depth2 += 1
                    elif c == "}":
                        depth2 -= 1
                    elif c == "," and depth2 == 0:
                        parts.append(inner[start:k])
                        start = k + 1
                parts.append(inner[start:])
                out.append(
                    "(?:"
                    + "|".join(_npm_glob_body(p) for p in parts)
                    + ")"
                )
                i = j
        else:
            out.append(re.escape(ch))
            i += 1
    return "".join(out)


def _npm_files_match(rel: str, pattern: str) -> bool:
    """True when npm ``files[]`` entry ``pattern`` covers ``rel``.

    An entry naming a directory covers everything under it, so a
    match on any ancestor directory of ``rel`` also counts.
    """
    regex = _npm_glob_regex(pattern)
    if regex.match(rel):
        return True
    parts = rel.split("/")
    return any(
        regex.match("/".join(parts[:k])) for k in range(1, len(parts))
    )


def package_json_public_surface(
    scan_root: str,
    all_files_set: Set[str],
    ignore_dirs: Optional[Set[str]] = None,
) -> Dict[str, str]:
    """Source files declared publishable via package.json ``files[]``.

    ``files[]`` is a publish list, not an entrypoint declaration: a
    listed file may be dead code that merely ships. It is therefore
    NOT an entrypoint and NOT an edge — it is a declared public
    surface (reason ``package_files``) so the orphan surface can
    state "no in-repo importer, registered for publish" instead of
    claiming the file is unreferenced. Entries may name a file, a
    directory (everything under it), or a glob, matched with npm
    semantics: ``*`` does not cross ``/`` (``**`` does), and ``!``
    entries exclude in order — a later positive entry re-includes
    what an earlier negation removed.
    """
    if not scan_root or not os.path.isdir(scan_root):
        return {}
    surface: Dict[str, str] = {}
    for pkg_dir in _package_json_dirs(scan_root, ignore_dirs):
        try:
            with open(
                os.path.join(pkg_dir, "package.json"),
                "r", encoding="utf-8", errors="ignore",
            ) as fh:
                data = json.loads(fh.read())
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        files_val = data.get("files")
        if not isinstance(files_val, list):
            continue
        pkg_norm = normalize_path(pkg_dir)

        def _rel(fp: str) -> Optional[str]:
            if pkg_norm in ("", "."):
                return fp
            prefix = pkg_norm + "/"
            return fp[len(prefix):] if fp.startswith(prefix) else None

        included: Set[str] = set()
        for entry in files_val:
            if not isinstance(entry, str) or not entry.strip():
                continue
            raw = entry.strip()
            negated = raw.startswith("!")
            pattern = normalize_path(raw[1:] if negated else raw)
            if not pattern or pattern.startswith("../"):
                continue
            # Ordered, per npm: each entry adds to or removes from
            # the running set, so "!x" followed by "x" re-includes x.
            for fp in all_files_set:
                rel = _rel(fp)
                if rel is None:
                    continue
                if _npm_files_match(rel, pattern):
                    if negated:
                        included.discard(fp)
                    else:
                        included.add(fp)
        for fp in sorted(included):
            surface.setdefault(fp, "package_files")
    return surface


__all__ = [
    "DECLARATION_FILE_EXTENSIONS",
    "JS_RESOLUTION_EXTENSIONS",
    "JS_SOURCE_EXTENSIONS",
    "KOTLIN_RESOLUTION_EXTENSIONS",
    "KOTLIN_SOURCE_EXTENSIONS",
    "PYTHON_RESOLUTION_EXTENSIONS",
    "PYTHON_SOURCE_EXTENSIONS",
    "RUST_SOURCE_EXTENSIONS",
    "RUST_STDLIB_CRATES",
    "SHELL_SOURCE_EXTENSIONS",
    "SOURCE_EXTENSIONS",
    "EXPERIMENTAL_SOURCE_EXTENSIONS",
    "android_manifest_entrypoints",
    "has_cli_shebang",
    "is_declaration_file",
    "is_generated_or_vendored_asset",
    "is_python_type_checking_guard",
    "is_tool_config_file",
    "is_tool_implementation_path",
    "source_path_allowed",
    "source_extensions",
    "alias_candidates",
    "candidate_targets",
    "classify_js_import_nature",
    "is_source_file",
    "load_alias_rules",
    "non_cyclic_rust_edges",
    "normalize_path",
    "package_json_entrypoints",
    "package_json_public_surface",
    "worker_url_imports",
    "dynamic_import_basenames",
    "dynamic_import_basename_refs",
    "cli_entrypoint_candidate",
    "parse_python_imports",
    "python_parse_failed",
    "pick_preferred_entrypoint",
    "kotlin_aidl_fqns",
    "kotlin_is_generated_import",
    "kotlin_is_internal_import",
    "kotlin_module_candidates",
    "kotlin_package_of",
    "kotlin_same_package_declarations",
    "kotlin_source_root",
    "kotlin_strip_comments_and_strings",
    "kotlin_top_level_names",
    "parse_kotlin_imports",
    "parse_rust_imports",
    "parse_shell_references",
    "shell_entrypoint_candidate",
    "python_module_candidates",
    "resolve_relative_import_path",
    "rust_cargo_bin_exe_refs",
    "rust_cargo_package_name",
    "rust_cargo_targets",
    "rust_has_inline_tests",
    "rust_manifest_entrypoints",
    "rust_module_path_of",
    "rust_pub_reexports",
    "rust_strip_cfg_test_and_imports",
    "rust_strip_cfg_test_blocks",
    "rust_top_level_names",
    "source_language",
    "strip_js_comments",
    "strip_jsonc_comments",
]

