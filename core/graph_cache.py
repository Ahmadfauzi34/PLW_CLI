"""
Persistent SharedGraph snapshot cache.

The cache avoids reopening unchanged source files and repeating their import
parsing across CLI invocations. Filesystem discovery still runs once so
additions, mutations, and deletions can be invalidated at file granularity.

Security note: cache records contain source text. The default cache lives under
the portable tool directory and is written with owner-only permissions where
the platform supports chmod.
"""

import datetime
import functools
import hashlib
import inspect
import json
import marshal
import os
import re
import sys
import tempfile
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import language_semantics as _language_semantics
from language_semantics import normalize_path as _normalize_path
from core.project_calibration import (
    filter_excluded_paths as _filter_excluded_paths,
    load_project_calibration as _load_project_calibration,
)
from core.runtime_paths import cache_path

try:
    from core.shared_graph import (
        DEFAULT_IGNORE_DIRS,
        IMPORT_REGEX,
        SCHEMA_VERSION as SHARED_GRAPH_SCHEMA_VERSION,
        _read_file,
        _strip_comments,
        parse_imports_with_nature,
        build_shared_graph,
        derived_file_facts,
        discover_source_files,
        discover_source_files_with_coverage,
        graph_content_signature,
    )
except ImportError:
    from shared_graph import (  # type: ignore
        DEFAULT_IGNORE_DIRS,
        IMPORT_REGEX,
        SCHEMA_VERSION as SHARED_GRAPH_SCHEMA_VERSION,
        _read_file,
        _strip_comments,
        parse_imports_with_nature,
        build_shared_graph,
        derived_file_facts,
        discover_source_files,
        discover_source_files_with_coverage,
        graph_content_signature,
    )


# v3: shell source class joins discovery (B1) — caches written
# without .sh/.bash vertices must not be read as complete.
# v5: records carry full parse_items (perf B0), not only raw import
# strings, so a cache hit no longer re-parses every file.
# v6: records also carry derived_facts (perf B remainder): per-file
# Kotlin index facts + raw type shapes, pure in (content, path).
CACHE_SCHEMA_VERSION = "shared-graph-cache-v6"
LEGACY_CACHE_SCHEMA_VERSIONS = ("shared-graph-cache-v1",)


def _module_producer_payload(module: Any, read_source: bool = True) -> bytes:
    """Bytes that change whenever a producer module's behavior can.

    Source bytes when readable; otherwise (frozen PyInstaller binary,
    where .py files do not exist on disk) marshal of every function
    defined in the module plus its pattern/constant globals — the
    same fallback get_analyzer_engine_signature uses. A constant
    fallback would make the parser version identical across releases
    and let a later release read stale parse_items, which is the
    exact failure the grill condition exists to kill.
    """
    if read_source:
        source_path = inspect.getsourcefile(module) if module else None
        if source_path and os.path.isfile(source_path):
            with open(source_path, "rb") as handle:
                return handle.read()
    digest = hashlib.sha256()
    digest.update(repr(tuple(sys.version_info[:3])).encode("utf-8"))
    namespace = vars(module) if module is not None else {}
    for name in sorted(namespace):
        value = namespace[name]
        if inspect.isfunction(value) and value.__module__ == module.__name__:
            digest.update(name.encode("utf-8"))
            digest.update(b"\0")
            digest.update(_normalized_code_bytes(value.__code__, module.__name__))
        elif isinstance(value, re.Pattern):
            digest.update(name.encode("utf-8"))
            digest.update(b"\0")
            digest.update(value.pattern.encode("utf-8"))
            digest.update(str(value.flags).encode("utf-8"))
        elif (
            isinstance(value, (tuple, frozenset))
            and not name.startswith("__")
            and "/" not in repr(value)
            and "\\" not in repr(value)
        ):
            digest.update(name.encode("utf-8"))
            digest.update(b"\0")
            # sorted: frozenset repr order follows the per-process
            # hash seed and would change the identity every run.
            digest.update(repr(sorted(value, key=repr)).encode("utf-8"))
        elif (
            isinstance(value, str)
            and not name.startswith("__")
            and len(value) <= 128
            and "/" not in value
            and "\\" not in value
        ):
            # Short identifier-like constants only. Path-valued
            # globals (tool root under a PyInstaller temp dir)
            # change every run and would make the cache identity
            # unstable — always-miss in the frozen binary.
            digest.update(name.encode("utf-8"))
            digest.update(b"\0")
            digest.update(value.encode("utf-8"))
    return digest.digest()


def _normalized_code_bytes(code: Any, module_name: str) -> bytes:
    """Marshal a code object with run-varying parts erased.

    co_filename inside a PyInstaller onefile points into a fresh
    temp extraction dir per run, and frozenset constants marshal in
    hash-seed order; hashing either raw would change the parser
    version on every invocation (cache always miss in the binary).
    """
    return marshal.dumps(_normalized_code(code, module_name))


def _normalized_constant(constant: Any, module_name: str) -> Any:
    if inspect.iscode(constant):
        return _normalized_code(constant, module_name)
    if isinstance(constant, frozenset):
        return ("__frozenset__", tuple(sorted(constant, key=repr)))
    if isinstance(constant, tuple):
        return tuple(_normalized_constant(item, module_name) for item in constant)
    return constant


def _normalized_code(code: Any, module_name: str) -> Any:
    constants = tuple(
        _normalized_constant(constant, module_name)
        for constant in code.co_consts
    )
    return code.replace(co_filename=module_name, co_consts=constants)


@functools.lru_cache(maxsize=1)
def _producer_source_digest() -> str:
    """Hash the modules that produce cached parse_items.

    The parser version must change whenever the producing code does;
    a hand-maintained version string is exactly how cached analyzer
    inventory went stale before analyzer schema v9 (grill condition,
    2026-12-20). Same pattern as get_analyzer_engine_signature.
    """
    digest = hashlib.sha256()
    digest.update(CACHE_SCHEMA_VERSION.encode("utf-8"))
    digest.update(SHARED_GRAPH_SCHEMA_VERSION.encode("utf-8"))
    for module in (_language_semantics, inspect.getmodule(parse_imports_with_nature)):
        digest.update(str(getattr(module, "__name__", "")).encode("utf-8"))
        digest.update(b"\0")
        digest.update(_module_producer_payload(module))
    return digest.hexdigest()[:16]


def _parser_version(include_tool_source: bool) -> str:
    scope = "selfhost" if include_tool_source else "stable"
    return f"imports-v5-derived-facts-{scope}-{_producer_source_digest()}"


STABLE_PARSER_VERSION = _parser_version(False)
EXPERIMENTAL_PARSER_VERSION = _parser_version(True)
PARSER_VERSION = STABLE_PARSER_VERSION
CACHE_MODES = ("auto", "refresh", "off")

_TOOL_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_GRAPH_CACHE_DIR = str(cache_path("codebase", "graph"))
STAT_TRUST_BOUNDARY = (
    "Unchanged means size, mtime_ns, and ctime_ns are identical. Filesystems "
    "that preserve all three values after a content mutation require "
    "--cache-mode refresh."
)


def _utc_now() -> str:
    return (
        datetime.datetime.now(datetime.timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )



def _normalized_ignore_dirs(ignore_dirs: Optional[Iterable[str]]) -> List[str]:
    values = DEFAULT_IGNORE_DIRS if ignore_dirs is None else ignore_dirs
    return sorted({str(value) for value in values})


def _cache_identity(
    scan_root: str,
    ignore_dirs: Optional[Iterable[str]],
    cache_schema_version: str = CACHE_SCHEMA_VERSION,
    include_tool_source: bool = False,
) -> Dict[str, Any]:
    return {
        "root_absolute": _normalize_path(os.path.abspath(scan_root)),
        "graph_scan_root": _normalize_path(scan_root),
        "ignore_dirs": _normalized_ignore_dirs(ignore_dirs),
        "parser_version": EXPERIMENTAL_PARSER_VERSION if include_tool_source else STABLE_PARSER_VERSION,
        "cache_schema_version": cache_schema_version,
        **({"include_tool_source": True} if include_tool_source else {}),
    }


def _cache_key(identity: Dict[str, Any]) -> str:
    payload = json.dumps(identity, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


def _cache_location(
    scan_root: str,
    ignore_dirs: Optional[Iterable[str]],
    cache_dir: Optional[str],
    include_tool_source: bool = False,
) -> Tuple[Dict[str, Any], str, str]:
    identity = _cache_identity(scan_root, ignore_dirs, include_tool_source=include_tool_source)
    key = _cache_key(identity)
    directory = os.path.abspath(cache_dir or DEFAULT_GRAPH_CACHE_DIR)
    return identity, key, os.path.join(directory, f"shared_graph_{key}.json")


def _legacy_cache_paths(
    scan_root: str,
    ignore_dirs: Optional[Iterable[str]],
    cache_dir: Optional[str],
    include_tool_source: bool = False,
) -> List[str]:
    directory = os.path.abspath(cache_dir or DEFAULT_GRAPH_CACHE_DIR)
    paths = []
    for schema_version in LEGACY_CACHE_SCHEMA_VERSIONS:
        identity = _cache_identity(
            scan_root,
            ignore_dirs,
            cache_schema_version=schema_version,
            include_tool_source=include_tool_source,
        )
        paths.append(
            os.path.join(directory, f"shared_graph_{_cache_key(identity)}.json")
        )
    return paths


def _remove_legacy_entries(
    scan_root: str,
    ignore_dirs: Optional[Iterable[str]],
    cache_dir: Optional[str],
    include_tool_source: bool = False,
) -> List[str]:
    removed = []
    for path in _legacy_cache_paths(scan_root, ignore_dirs, cache_dir, include_tool_source=include_tool_source):
        if not os.path.exists(path):
            continue
        try:
            os.unlink(path)
            removed.append(_display_cache_path(path))
        except OSError:
            pass
    return removed


def _display_cache_path(cache_path: str) -> str:
    absolute = os.path.abspath(cache_path)
    try:
        relative = os.path.relpath(absolute, _TOOL_ROOT)
    except ValueError:
        return _normalize_path(absolute)
    if relative != ".." and not relative.startswith(f"..{os.sep}"):
        return _normalize_path(relative)
    return _normalize_path(absolute)


def _content_hash(content: str) -> str:
    return f"sha256:{hashlib.sha256(content.encode('utf-8')).hexdigest()}"


def _valid_stat(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and all(
            isinstance(value.get(key), int)
            for key in ("size", "mtime_ns", "ctime_ns")
        )
    )


_PARSE_ITEM_STR_FIELDS = (
    "raw_import", "import_nature", "statement", "language",
    "shell_dynamic_basename",
)
_PARSE_ITEM_BOOL_FIELDS = (
    "is_relative", "wildcard", "cfg_test", "pub_reexport", "rust_mod",
)


def _valid_parse_items(value: Any) -> bool:
    """Reject malformed cached parse facts so _load_cache recovers.

    Every field downstream code reads with a typed assumption is
    checked; a corrupt payload must produce a cache rebuild, never
    a crash mid-resolution.
    """
    if not isinstance(value, list):
        return False
    for item in value:
        if not isinstance(item, dict):
            return False
        if not isinstance(item.get("raw_import"), str):
            return False
        for key in _PARSE_ITEM_STR_FIELDS:
            if key in item and not isinstance(item[key], str):
                return False
        for key in _PARSE_ITEM_BOOL_FIELDS:
            if key in item and not isinstance(item[key], bool):
                return False
        if "alias" in item and item["alias"] is not None and not isinstance(
            item["alias"], str
        ):
            return False
        if "inline_mod_depth" in item and not isinstance(
            item["inline_mod_depth"], int
        ):
            return False
        for key in ("symbols", "semantic_usages"):
            entries = item.get(key, [])
            if not isinstance(entries, list) or not all(
                isinstance(entry, str) for entry in entries
            ):
                return False
    return True


def _valid_derived_facts(value: Any) -> bool:
    """Shape gate for cached per-file derived facts (perf B)."""
    if not isinstance(value, dict):
        return False
    for key in ("type_shapes", "type_inheritance"):
        section = value.get(key)
        if not isinstance(section, dict):
            return False
        for name, entries in section.items():
            if not isinstance(name, str) or not isinstance(entries, list):
                return False
            if not all(isinstance(entry, str) for entry in entries):
                return False
    kotlin = value.get("kotlin")
    if kotlin is None:
        return True
    if not isinstance(kotlin, dict):
        return False
    if not isinstance(kotlin.get("package"), str):
        return False
    if not isinstance(kotlin.get("top_names"), list) or not all(
        isinstance(name, str) for name in kotlin["top_names"]
    ):
        return False
    if not isinstance(kotlin.get("same_pkg"), dict) or not all(
        isinstance(k, str) and isinstance(v, str)
        for k, v in kotlin["same_pkg"].items()
    ):
        return False
    if not isinstance(kotlin.get("prop_types"), dict) or not all(
        isinstance(k, str)
        and isinstance(v, list)
        and all(isinstance(t, str) for t in v)
        for k, v in kotlin["prop_types"].items()
    ):
        return False
    # Producer shape: extension rows are all strings; member rows
    # are [type, member, return-or-None] — only the return may be
    # None (member exists, return type unknown).
    for key, nullable_last in (("extensions", False), ("members", True)):
        rows = kotlin.get(key)
        if not isinstance(rows, list):
            return False
        for row in rows:
            if not isinstance(row, list) or len(row) != 3:
                return False
            if not all(isinstance(entry, str) for entry in row[:2]):
                return False
            if not (
                isinstance(row[2], str)
                or (nullable_last and row[2] is None)
            ):
                return False
    return True


def _record_integrity_hash(record: Dict[str, Any]) -> str:
    """Bind derived parse facts to the content they were parsed from.

    Formal cache-equivalence check (2026-12-21): warm == cold only
    if each record is faithful, parse_items == parse(content), and
    nothing guarded that. Shape validation alone let a tampered or
    partially corrupted parse_items through for one wrong graph.
    This hash makes any later edit to content, imports, or
    parse_items detectable at load, in hit and partial runs alike,
    without re-parsing (which would erase the B0 saving). Residue,
    stated plainly: an editor who recomputes this hash after
    tampering is only caught by the signature check on a pure hit;
    on a partial run the signature legitimately changes, so no
    comparison exists. That editor is outside the stated threat
    model (owner-only cache; corruption and writer bugs do not
    recompute hashes).
    """
    payload = json.dumps(
        {
            "content_sha256": record.get("content_sha256"),
            "imports": record.get("imports"),
            "parse_items": record.get("parse_items"),
            "derived_facts": record.get("derived_facts"),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _validate_record(record: Any) -> bool:
    if not isinstance(record, dict):
        return False
    content = record.get("content")
    imports = record.get("imports")
    if not isinstance(content, str) or not isinstance(imports, list):
        return False
    if not all(isinstance(value, str) for value in imports):
        return False
    if not _valid_parse_items(record.get("parse_items")):
        return False
    if not _valid_derived_facts(record.get("derived_facts")):
        return False
    if not _valid_stat(record.get("stat")):
        return False
    if record.get("content_sha256") != _content_hash(content):
        return False
    return record.get("record_integrity_sha256") == _record_integrity_hash(record)


def _load_cache(
    cache_path: str,
    identity: Dict[str, Any],
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if not os.path.exists(cache_path):
        return None, None
    try:
        with open(cache_path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except Exception as exc:
        return None, f"cache_read_error:{type(exc).__name__}"

    if not isinstance(payload, dict):
        return None, "cache_payload_not_object"
    if payload.get("cache_schema_version") != CACHE_SCHEMA_VERSION:
        return None, "cache_schema_mismatch"
    if payload.get("parser_version") != PARSER_VERSION:
        return None, "parser_version_mismatch"
    if payload.get("identity") != identity:
        return None, "cache_identity_mismatch"
    records = payload.get("files")
    if not isinstance(records, dict):
        return None, "cache_files_not_object"
    if not isinstance(payload.get("graph_content_signature"), str):
        return None, "cache_graph_signature_missing"
    if not all(
        isinstance(path, str) and _validate_record(record)
        for path, record in records.items()
    ):
        return None, "cache_record_invalid"
    return payload, None


def _stat_fingerprint(path: str) -> Optional[Dict[str, int]]:
    try:
        value = os.stat(path)
    except OSError:
        return None
    return {
        "size": int(value.st_size),
        "mtime_ns": int(value.st_mtime_ns),
        "ctime_ns": int(value.st_ctime_ns),
    }


def _read_record(
    path: str,
    discovered_stat: Dict[str, int],
) -> Optional[Dict[str, Any]]:
    """Read a stable-enough file snapshot, retrying once if stat changes."""
    expected_stat = discovered_stat
    content: Optional[str] = None
    final_stat: Optional[Dict[str, int]] = None
    for _ in range(2):
        content = _read_file(path)
        if content is None:
            return None
        final_stat = _stat_fingerprint(path)
        if final_stat is None:
            return None
        if final_stat == expected_stat:
            break
        expected_stat = final_stat

    if content is None or final_stat is None:
        return None
    parse_items = parse_imports_with_nature(content, path)
    imports = [
        str(item.get("raw_import", ""))
        for item in parse_items
        if item.get("raw_import")
    ]
    record = {
        "stat": final_stat,
        "content": content,
        "imports": imports,
        "parse_items": parse_items,
        "derived_facts": derived_file_facts(content, path),
        "content_sha256": _content_hash(content),
    }
    record["record_integrity_sha256"] = _record_integrity_hash(record)
    return record


def _write_cache(
    cache_path: str,
    identity: Dict[str, Any],
    records: Dict[str, Dict[str, Any]],
    created_at: Optional[str],
    graph_signature: str,
) -> Optional[str]:
    directory = os.path.dirname(cache_path)
    temporary_path: Optional[str] = None
    try:
        os.makedirs(directory, mode=0o700, exist_ok=True)
        payload = {
            "cache_schema_version": CACHE_SCHEMA_VERSION,
            "parser_version": PARSER_VERSION,
            "identity": identity,
            "created_at": created_at or _utc_now(),
            "updated_at": _utc_now(),
            "contains_source_content": True,
            "stat_trust_boundary": STAT_TRUST_BOUNDARY,
            "graph_content_signature": graph_signature,
            "files": dict(sorted(records.items())),
        }
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=directory,
            prefix=".shared_graph_",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary_path = handle.name
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(temporary_path, 0o600)
        except OSError:
            pass
        os.replace(temporary_path, cache_path)
        temporary_path = None
        try:
            os.chmod(cache_path, 0o600)
        except OSError:
            pass
        return None
    except Exception as exc:
        return f"cache_write_error:{type(exc).__name__}"
    finally:
        if temporary_path and os.path.exists(temporary_path):
            try:
                os.unlink(temporary_path)
            except OSError:
                pass


def _metrics_base(
    mode: str,
    key: str,
    cache_path: str,
    discovered_count: int,
) -> Dict[str, Any]:
    return {
        "mode": mode,
        "status": "miss",
        "cache_key": key,
        "cache_path": _display_cache_path(cache_path),
        "files_discovered": discovered_count,
        "files_reused": 0,
        "files_read": 0,
        "files_added": 0,
        "files_changed": 0,
        "files_deleted": 0,
        "read_failures": [],
        "hit_ratio": 0.0,
        "contains_source_content": True,
        "stat_trust_boundary": STAT_TRUST_BOUNDARY,
    }


def build_cached_shared_graph(
    scan_root: str = ".",
    ignore_dirs: Optional[Iterable[str]] = None,
    cache_dir: Optional[str] = None,
    mode: str = "auto",
    include_tool_source: bool = False,
) -> Dict[str, Any]:
    """Build SharedGraph with persistent file-level snapshot reuse."""
    normalized_mode = str(mode).strip().lower()
    if normalized_mode not in CACHE_MODES:
        raise ValueError(
            f"Unsupported graph cache mode: {mode}. Expected one of: {', '.join(CACHE_MODES)}"
        )

    ignored: Set[str] = set(_normalized_ignore_dirs(ignore_dirs))
    cal_state = _load_project_calibration(scan_root)
    cal_config = cal_state.get("config") if cal_state and cal_state.get("valid") else None
    if cal_config:
        ignored |= set(cal_config.get("ignore_dirs", []))
    identity, key, cache_path = _cache_location(scan_root, ignored, cache_dir, include_tool_source=include_tool_source)

    if normalized_mode == "off":
        graph = build_shared_graph(scan_root, ignore_dirs=ignored, include_tool_source=include_tool_source)
        metrics = _metrics_base(
            normalized_mode,
            key,
            cache_path,
            graph.get("summary", {}).get("total_files", 0),
        )
        metrics.update({
            "status": "disabled",
            "files_read": graph.get("summary", {}).get("total_files", 0),
            "graph_content_signature": graph_content_signature(graph),
        })
        graph["cache"] = metrics
        return graph

    raw_discovered, coverage_accounting = discover_source_files_with_coverage(
        scan_root, ignored, include_tool_source=include_tool_source
    )
    all_discovered_paths = list(raw_discovered.keys())
    calibration_excluded_paths: List[str] = []
    if cal_config and cal_config.get("exclude_paths"):
        kept_paths, calibration_excluded_paths = _filter_excluded_paths(all_discovered_paths, scan_root, cal_config)
        discovered = {p: raw_discovered[p] for p in kept_paths}
        # Not merged into coverage_accounting here: build_shared_graph
        # merges _calibration_excluded_paths into coverage and the
        # calibration block exactly once, matching mode=off.
    else:
        discovered = raw_discovered
    cached_payload, load_error = _load_cache(cache_path, identity)
    cached_records: Dict[str, Dict[str, Any]] = (
        cached_payload.get("files", {}) if cached_payload else {}
    )
    metrics = _metrics_base(normalized_mode, key, cache_path, len(discovered))
    if load_error:
        metrics["recovery_reason"] = load_error

    records: Dict[str, Dict[str, Any]] = {}
    for path, stat in discovered.items():
        cached_record = cached_records.get(path)
        may_reuse = (
            normalized_mode == "auto"
            and cached_record is not None
            and cached_record.get("stat") == stat
        )
        if may_reuse:
            records[path] = cached_record
            metrics["files_reused"] += 1
            continue

        record = _read_record(path, stat)
        if record is None:
            metrics["read_failures"].append(path)
            continue
        records[path] = record
        metrics["files_read"] += 1
        if path in cached_records:
            metrics["files_changed"] += 1
        else:
            metrics["files_added"] += 1

    deleted = sorted(set(cached_records) - set(discovered))
    metrics["files_deleted"] = len(deleted)
    if deleted:
        metrics["deleted_paths"] = deleted

    if normalized_mode == "refresh":
        status = "refreshed"
    elif load_error:
        status = "recovered"
    elif cached_payload is None:
        status = "miss"
    elif metrics["files_read"] == 0 and metrics["files_deleted"] == 0:
        status = "hit"
    else:
        status = "partial"
    metrics["status"] = status
    if not discovered and status == "hit":
        metrics["hit_ratio"] = 1.0
    else:
        metrics["hit_ratio"] = round(
            metrics["files_reused"] / max(1, len(discovered)),
            4,
        )

    snapshot = {
        path: {
            "content": record["content"],
            "imports": record["imports"],
            "parse_items": record["parse_items"],
            "derived_facts": record["derived_facts"],
        }
        for path, record in records.items()
    }
    if metrics["read_failures"]:
        # Read-failed files are never cached, so every run re-attempts
        # and re-reports them: coverage is identical on cache hit.
        coverage_accounting["failed"].setdefault("read_failed", []).extend(
            metrics["read_failures"]
        )
    graph = build_shared_graph(
        scan_root,
        ignore_dirs=ignored,
        _file_snapshot=snapshot,
        include_tool_source=include_tool_source,
        _calibration_discovered_paths=all_discovered_paths if cal_config else None,
        _coverage_accounting=coverage_accounting,
        _calibration_excluded_paths=calibration_excluded_paths,
    )
    signature = graph_content_signature(graph)
    metrics["graph_content_signature"] = signature
    if (
        status == "hit"
        and cached_payload is not None
        and cached_payload.get("graph_content_signature") != signature
    ):
        # A hit whose graph no longer matches the stored signature
        # means the snapshot was not faithful (formal check
        # 2026-12-21: ghost import returned for one run). Relabeling
        # is not recovery — discard the snapshot and rebuild from
        # files before returning anything.
        rebuilt = build_cached_shared_graph(
            scan_root,
            ignore_dirs=ignored,
            cache_dir=cache_dir,
            mode="refresh",
            include_tool_source=include_tool_source,
        )
        rebuilt_metrics = rebuilt.get("cache", {})
        if rebuilt_metrics.get("status") != "write_failed":
            rebuilt_metrics["status"] = "recovered"
        rebuilt_metrics["recovery_reason"] = "cache_graph_signature_mismatch"
        rebuilt["cache"] = rebuilt_metrics
        return rebuilt

    should_write = status != "hit" or bool(metrics["read_failures"])
    if should_write:
        write_error = _write_cache(
            cache_path,
            identity,
            records,
            cached_payload.get("created_at") if cached_payload else None,
            signature,
        )
        if write_error:
            metrics["status_before_write"] = metrics["status"]
            metrics["status"] = "write_failed"
            metrics["write_error"] = write_error
        else:
            legacy_removed = _remove_legacy_entries(
                scan_root,
                ignored,
                cache_dir,
                include_tool_source=include_tool_source,
            )
            if legacy_removed:
                metrics["legacy_entries_removed"] = legacy_removed

    graph["cache"] = metrics
    return graph


def get_graph_cache_status(
    scan_root: str = ".",
    ignore_dirs: Optional[Iterable[str]] = None,
    cache_dir: Optional[str] = None,
    include_tool_source: bool = False,
) -> Dict[str, Any]:
    """Inspect cache freshness using stat metadata without reading sources."""
    ignored: Set[str] = set(_normalized_ignore_dirs(ignore_dirs))
    cal_state = _load_project_calibration(scan_root)
    cal_config = cal_state.get("config") if cal_state and cal_state.get("valid") else None
    if cal_config:
        ignored |= set(cal_config.get("ignore_dirs", []))
    identity, key, cache_path = _cache_location(scan_root, ignored, cache_dir, include_tool_source=include_tool_source)
    raw_discovered = discover_source_files(scan_root, ignored, include_tool_source=include_tool_source)
    if cal_config and cal_config.get("exclude_paths"):
        kept_paths, _ = _filter_excluded_paths(raw_discovered.keys(), scan_root, cal_config)
        discovered = {p: raw_discovered[p] for p in kept_paths}
    else:
        discovered = raw_discovered
    cached_payload, load_error = _load_cache(cache_path, identity)
    result: Dict[str, Any] = {
        "cache_key": key,
        "cache_path": _display_cache_path(cache_path),
        "files_discovered": len(discovered),
        "contains_source_content": True,
        "stat_trust_boundary": STAT_TRUST_BOUNDARY,
    }
    if load_error:
        result.update({"status": "corrupt", "reason": load_error})
        return result
    if cached_payload is None:
        legacy_paths = [
            _display_cache_path(path)
            for path in _legacy_cache_paths(scan_root, ignored, cache_dir, include_tool_source=include_tool_source)
            if os.path.exists(path)
        ]
        result.update({
            "status": "missing",
            "files_reusable": 0,
            "files_added": len(discovered),
            "files_changed": 0,
            "files_deleted": 0,
        })
        if legacy_paths:
            result["legacy_entries_found"] = legacy_paths
        return result

    records = cached_payload.get("files", {})
    reusable = sum(
        1
        for path, stat in discovered.items()
        if path in records and records[path].get("stat") == stat
    )
    added = sum(1 for path in discovered if path not in records)
    changed = sum(
        1
        for path, stat in discovered.items()
        if path in records and records[path].get("stat") != stat
    )
    deleted = len(set(records) - set(discovered))
    status = "valid" if not (added or changed or deleted) else "stale"
    result.update({
        "status": status,
        "files_reusable": reusable,
        "files_added": added,
        "files_changed": changed,
        "files_deleted": deleted,
        "created_at": cached_payload.get("created_at"),
        "updated_at": cached_payload.get("updated_at"),
        "graph_content_signature": cached_payload.get("graph_content_signature"),
    })
    return result


def clear_graph_cache(
    scan_root: str = ".",
    ignore_dirs: Optional[Iterable[str]] = None,
    cache_dir: Optional[str] = None,
    include_tool_source: bool = False,
) -> Dict[str, Any]:
    """Delete only the cache entry associated with one root/configuration."""
    ignored: Set[str] = set(_normalized_ignore_dirs(ignore_dirs))
    cal_state = _load_project_calibration(scan_root)
    cal_config = cal_state.get("config") if cal_state and cal_state.get("valid") else None
    if cal_config:
        ignored |= set(cal_config.get("ignore_dirs", []))
    identity, key, cache_path = _cache_location(scan_root, ignored, cache_dir, include_tool_source=include_tool_source)
    del identity  # Key calculation is the only identity use needed here.
    paths = [cache_path, *_legacy_cache_paths(scan_root, ignored, cache_dir, include_tool_source=include_tool_source)]
    existing_paths = [path for path in paths if os.path.exists(path)]
    removed_paths = []
    for path in existing_paths:
        try:
            os.unlink(path)
            removed_paths.append(_display_cache_path(path))
        except OSError as exc:
            return {
                "status": "clear_failed",
                "cache_key": key,
                "cache_path": _display_cache_path(path),
                "removed": bool(removed_paths),
                "removed_paths": removed_paths,
                "error": f"cache_clear_error:{type(exc).__name__}",
            }
    return {
        "status": "cleared" if removed_paths else "already_missing",
        "cache_key": key,
        "cache_path": _display_cache_path(cache_path),
        "removed": bool(removed_paths),
        "removed_paths": removed_paths,
    }


__all__ = [
    "CACHE_MODES",
    "CACHE_SCHEMA_VERSION",
    "LEGACY_CACHE_SCHEMA_VERSIONS",
    "DEFAULT_GRAPH_CACHE_DIR",
    "PARSER_VERSION",
    "STAT_TRUST_BOUNDARY",
    "build_cached_shared_graph",
    "clear_graph_cache",
    "get_graph_cache_status",
]
