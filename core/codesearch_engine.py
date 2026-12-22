"""codesearch-go as PLW's tree-sitter engine (codesearch-engine-v1).

PLW has no tree-sitter: its Python parsing is stdlib ``ast.parse`` and
its JS/TS parsing is the hand-written ``js_structural_v2`` frontend,
which PLW itself declares is not a full parser, and its topology
outline is regex.  codesearch-go already carries a real tree-sitter
engine (gotreesitter v0.55.1, pure Go, no cgo) with AST chunking for
Go, Rust, Python, JS, TS, TSX and JSX, plus structural queries
(``--defs-only``, ``--callers``, ``--related``).

Contract
--------
* Read-only.  Nothing is written into the target root.  codesearch
  keeps its own gob index cache under the cache dir (G9): by default
  PLW's own cache root (``cache_path("codebase", "codesearch")``),
  overridable with ``--cache-dir`` or ``CODESEARCH_CACHE_DIR``.
  The engine's standalone default (``$HOME/.cache/codesearch-go``)
  is only used when the engine runs without PLW.
* Subprocess only, list argv, no shell.  stdout is parsed as JSON;
  codesearch writes its proof lines and summaries to stderr, so
  stdout stays machine-readable.
* Fail-closed.  A missing binary, an unparsable version, a schema
  not listed in ``SUPPORTED_SCHEMAS`` (known-good ``go15``), a timeout,
  a non-zero exit, or an unparsable JSON response all raise
  ``EngineError``.  No partial result is ever presented as success.
* Discovery.  Explicit path, then the ``CODESEARCH_BIN``
  environment variable, then ``PATH`` — where the engine is looked
  up under each of ``PATH_CANDIDATES`` in order (``codesearch``,
  then ``codesearch-go``, then ``codesearch-go-linux-x86_64``), so
  a release-asset binary works without a symlink or env var (F1).
  The engine is an external binary supplied by the agent harness,
  like any other external tool: it is never bundled into the PLW
  executable and there is no fallback to a build-machine path.
* Authority.  codesearch ``--callers`` is name-based (callee
  normalised to its trailing identifier), not type-resolved.  Its
  rows are leads: PLW must still read the cited file before
  treating a call as proven.  That is stated in every envelope as
  ``authority_note``.
* Version contract (G13).  The adapter accepts exactly the schemas
  listed in ``SUPPORTED_SCHEMAS``; the engine's schema is reported
  by ``codesearch --version``.  What each schema guarantees is
  written in ``codesearch-go/ENGINE_CONTRACT.md``.  A mismatch is
  reported with its direction (engine newer vs older), and the CI
  script ``scripts/check_engine_contract.sh`` fails the build when
  the engine's ``schemaV`` and this module's ``KNOWN_SCHEMA``
  disagree — so the mismatch is caught at push time, not at
  runtime.
* Digest pin (G2).  The binary itself is verified by SHA256, not
  just its self-reported ``--version`` line: ``version_info``
  rejects any binary whose digest is not in
  ``PINNED_ENGINE_DIGESTS`` (rejection order: parse → schema →
  digest, so an unsupported newer engine still fails with the schema message).
  The pin covers the reproducible ``build.sh`` output (same source
  + toolchain = byte-identical, ``built=unknown``) and the v0.2.5
  release asset.  An unpinned binary can only run with the
  explicit opt-out ``CODESEARCH_ALLOW_UNPINNED=1``, which is
  recorded in every envelope as ``pinned: false`` — never silent.
* Limit (F3).  ``--limit`` is enforced by the adapter, not the
  engine — except ``search``, where it is passed through to the
  engine's own ``--limit``.  ``run_query`` and
  ``run_batch_query`` slice every row list (``hits``/``calls``/
  ``related``, and every ``grouped`` list in a batch) to at most
  ``limit`` rows; ``summary.total`` is the count before slicing
  and ``summary.shown`` the count after, so a caller can tell a
  truncated answer from a complete one.  A negative limit is
  rejected (fail-closed).
* Graph-miss cross-check.  ``callers`` answers (single and batch)
  carry ``graph_miss``: word-boundary name occurrences from the
  engine's own ``--all`` search that no call row covers, labeled
  unverified candidates (never edges), capped with total/method
  stated; generic/short names are skipped with the reason declared,
  and a failed cross-check is declared ``unavailable`` rather than
  silently absent.  On by default; ``--no-graph-miss`` opts out and
  the answer declares the cross-check disabled instead of omitting
  it.  ``definition_occurrences_excluded`` counts only occurrences
  the common definition pattern matched — not a complete definition
  census.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from core.runtime_paths import cache_path
except ImportError:  # type: ignore
    from runtime_paths import cache_path  # type: ignore

CODESEARCH_ENGINE_VERSION = "codesearch-engine-v1"
SCHEMA_VERSION = "plw-codesearch-engine-v1"
KNOWN_SCHEMA = "go16"
# G13: the adapter accepts exactly these schemas. The value names the
# contract each schema implements (see ENGINE_CONTRACT.md); a schema
# bump means a new entry here AND a new contract section, plus the
# black-box suite and the G9/G13 battery re-run — never a bare
# constant change.
SUPPORTED_SCHEMAS = {
    "go9": "plw-codesearch-engine-v1",
    "go10": "plw-codesearch-engine-v1",
    "go11": "plw-codesearch-engine-v1",
    "go12": "plw-codesearch-engine-v1",
    "go13": "plw-codesearch-engine-v1",
    "go14": "plw-codesearch-engine-v1",
    "go15": "plw-codesearch-engine-v1",
    "go16": "plw-codesearch-engine-v1",
}
# G2: digest pin. Keys are SHA256 hex digests of engine binaries PLW
# trusts, values name what each digest is. A binary whose digest is
# not listed here is refused by version_info unless the explicit
# opt-out CODESEARCH_ALLOW_UNPINNED=1 is set (recorded as
# pinned: false, never silent). The pin only works because build.sh
# builds reproducibly (-trimpath, no wall-clock build date): the same
# source + toolchain is byte-identical, so the digest is computable
# locally before pushing. Rotating the pin: rebuild with build.sh,
# take the sha256, REPLACE the reproducible-build line here IN THE
# SAME COMMIT as the engine change; the CI pin check fails the build
# otherwise. The reproducible-build line tracks the current engine
# source — an older build is no longer the shipped engine, so its
# digest leaves the pin (the fail-closed doctor then refuses it
# unless the opt-out is set). Release-asset lines stay: the v0.2.5
# entry pins the published release asset (verified against its
# published .sha256), so an old released engine keeps working.
PINNED_ENGINE_DIGESTS = {
    # Multi-language AST/callers/related calibration (2026-11-21, go16):
    # Go 1-arg generic calls + type_alias/interface method_elem, TS abstract
    # class/method, Rust macro_rules!/macro_invocation, JS/TS export * as NS
    # + comment/multiline/type/default exports, wasm_bindgen qualified query.
    # Supersedes b47b9f9f…. The v0.2.5 release-asset stays.
    "4ace319063b87e3c120ad5d971ea2aa12e0a3c94f009550ca48193982bdb78b3":
        "go16 914305a51a89 (reproducible build.sh, -s -w, -mod=vendor)",
    "f8bab7d8306d3e0af5be2db061672af597826328c8baa57f8fc041650d447c4a":
        "go9 8c5d6ffe8685 (v0.2.5 release asset)",
}
ALLOW_UNPINNED_ENV = "CODESEARCH_ALLOW_UNPINNED"
# F1: PATH lookup tries these names in order. The release asset is
# named codesearch-go-linux-x86_64 (and users commonly rename it to
# codesearch-go); the bare name codesearch stays first so existing
# setups keep working. Explicit paths and CODESEARCH_BIN name an
# exact file and are never expanded to candidates.
PATH_CANDIDATES = ("codesearch", "codesearch-go", "codesearch-go-linux-x86_64")
DEFAULT_TIMEOUT_S = 120

# Track 4 (K5 follow-up): one engine call must stay well under
# DEFAULT_TIMEOUT_S. A defs batch costs ~65ms per name on a slow CPU
# (measured 2026-11-13, warm index: 100 names 8s, 500 names 56s,
# 1880 names 123s — past the 120s timeout), so run_batch_query
# splits a large batch into chunks of at most this many names.
# Each chunk is one engine call; the per-chunk envelopes are merged
# below. The bound is per call, so it holds as the tree grows —
# raising the timeout instead would weaken the fail-closed bound
# for every engine call and break again on the next growth step.
BATCH_CHUNK_SIZE = 500
VERSION_TIMEOUT_S = 10
PROBE_TIMEOUT_S = 5
INDEX_TIMEOUT_S = 120

TREE_SITTER_LANGUAGES = ["go", "rust", "python", "javascript", "typescript", "tsx", "jsx", "kotlin"]

AUTHORITY_NOTE = (
    "codesearch --callers/--related is name-based (trailing identifier), "
    "not type-resolved. Rows are leads: read the cited file before treating "
    "a call or relation as proven. Topology is not causality; candidate is not patch."
)

_VERSION_RE = re.compile(
    r"schema=(?P<schema>\S+)\s+commit=(?P<commit>\S+)"
    r"(?:\s+built=(?P<built>\S+))?(?:\s+go=(?P<go>\S+))?"
)
_SCHEMA_NUM_RE = re.compile(r"^go(\d+)$")


def _schema_number(schema: Any) -> Optional[int]:
    """Extract numeric schema generation from labels like ``go11``."""
    match = _SCHEMA_NUM_RE.match(str(schema or ""))
    return int(match.group(1)) if match else None


def _supports_cached_structural(engine: Dict[str, Any]) -> bool:
    """Whether ``engine`` accepts ``--cached`` on structural queries (go11+)."""
    schema_num = _schema_number(engine.get("schema"))
    return (
        bool(engine.get("cache_dir_supported"))
        and schema_num is not None
        and schema_num >= 11
    )


class EngineError(Exception):
    """Fail-closed engine failure: nothing usable was produced."""


def default_cache_dir() -> Path:
    """Where the engine's gob index lives under PLW's control (G9).

    PLW's own cache root (``PLW_CACHE_HOME`` / ``PLW_HOME`` / XDG /
    ``$HOME/.cache``), segment ``codebase/codesearch`` — the same root
    the graph cache uses, so the index is state PLW owns, not a hidden
    directory the engine chose on its own.
    """
    return Path(cache_path("codebase", "codesearch"))


def resolve_cache_dir(explicit: Optional[str] = None) -> Path:
    """Cache-dir precedence (G9): explicit flag > CODESEARCH_CACHE_DIR
    env > PLW default. The resolved dir is passed to the engine with
    ``--cache-dir`` on every invocation, so the engine never falls
    back to its standalone default while running under PLW.
    """
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = os.environ.get("CODESEARCH_CACHE_DIR")
    if env:
        return Path(env).expanduser().resolve()
    return default_cache_dir()


def discover_codesearch(explicit: Optional[str] = None) -> Tuple[Path, str]:
    """Find the codesearch binary. Returns (path, discovered_via)."""
    if explicit:
        path = Path(explicit)
        if not path.is_file():
            raise EngineError(f"codesearch binary not found at explicit path: {explicit}")
        return path, "explicit"
    env = os.environ.get("CODESEARCH_BIN")
    if env:
        path = Path(env)
        if not path.is_file():
            raise EngineError(f"codesearch binary not found at CODESEARCH_BIN: {env}")
        return path, "CODESEARCH_BIN"
    for name in PATH_CANDIDATES:
        on_path = shutil.which(name)
        if on_path:
            return Path(on_path), "PATH"
    raise EngineError(
        "codesearch binary not found: set CODESEARCH_BIN or put it on PATH "
        f"(looked for {', '.join(repr(n) for n in PATH_CANDIDATES)}; "
        "the engine is supplied by the agent harness, not bundled with PLW)"
    )


_DIGEST_CACHE: Dict[Tuple[str, int, int], Optional[str]] = {}


def _engine_digest(binary: Path) -> Optional[str]:
    """SHA256 hex digest of the engine binary file (G2).

    Cached per process by (path, mtime_ns, size): the binary is
    ~36 MB and version_info runs on every engine call, so hashing
    it every time would be pure waste. Returns None when the file
    cannot be read (e.g. executable without read permission) —
    callers treat that as unpinned, never as pinned.
    """
    # Track 4 (H3): accept a str path too — a str has no .stat(),
    # and the audit showed _engine_digest('/usr/local/bin/codesearch')
    # crashing with AttributeError instead of hashing the file.
    binary = Path(binary)
    try:
        st = binary.stat()
    except OSError:
        return None
    key = (str(binary), st.st_mtime_ns, st.st_size)
    if key in _DIGEST_CACHE:
        return _DIGEST_CACHE[key]
    try:
        h = hashlib.sha256()
        with open(binary, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        digest = h.hexdigest()
    except OSError:
        digest = None
    _DIGEST_CACHE[key] = digest
    return digest


def version_info(binary: Path) -> Dict[str, Any]:
    """Run `codesearch --version` and parse it. Fail-closed on anything odd.

    Rejection order (G2/G13): unparsable output → schema mismatch →
    digest not pinned. The schema check comes first so an unsupported
    schema still fails with the schema message (G9 W5), and the digest
    check is what closes G2: a binary that merely *claims* a supported
    schema — a stub printing a pinned commit included — is refused unless
    its bytes match a pinned digest or the explicit opt-out is set.
    """
    try:
        proc = subprocess.run(
            [str(binary), "--version"],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=VERSION_TIMEOUT_S,
            shell=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise EngineError(f"codesearch --version failed to run: {exc}") from exc
    if proc.returncode != 0:
        raise EngineError(
            f"codesearch --version exited {proc.returncode}: "
            f"{proc.stderr.strip()[:300]}"
        )
    match = _VERSION_RE.search(proc.stdout)
    if not match:
        raise EngineError(
            f"codesearch --version output unparsable: {proc.stdout.strip()[:300]!r}"
        )
    info: Dict[str, Any] = {"raw": proc.stdout.strip(), **match.groupdict()}
    if info["schema"] not in SUPPORTED_SCHEMAS:
        # G13: say which direction the mismatch goes, when the label
        # carries a number (go<N>). A newer engine means this PLW build
        # is behind; an older engine means the binary is stale. An
        # unnumbered label falls back to the generic message.
        direction = ""
        got = _schema_number(info["schema"])
        known = _schema_number(KNOWN_SCHEMA)
        if got is not None and known is not None:
            if got > known:
                direction = (
                    f" (engine is newer than this PLW build: {info['schema']!r} > "
                    f"{KNOWN_SCHEMA!r}; upgrade PLW or pin the engine)"
                )
            else:
                direction = (
                    f" (engine is older than this PLW build: {info['schema']!r} < "
                    f"{KNOWN_SCHEMA!r}; rebuild the engine)"
                )
        raise EngineError(
            f"codesearch index schema {info['schema']!r} is not the known-good "
            f"{KNOWN_SCHEMA!r}; refusing to use this engine build{direction}"
        )
    # G2: digest pin. The --version line is self-reported — a stub can
    # print any commit, including a pinned one — so the bytes are what
    # is trusted. An unpinned binary runs only with the explicit
    # opt-out, and that fact is recorded on the returned info.
    digest = _engine_digest(binary)
    info["digest"] = digest
    if digest is not None and digest in PINNED_ENGINE_DIGESTS:
        info["pinned"] = True
        info["pin_label"] = PINNED_ENGINE_DIGESTS[digest]
        return info
    if os.environ.get(ALLOW_UNPINNED_ENV) == "1":
        info["pinned"] = False
        info["pin_warning"] = (
            "engine binary digest is not pinned "
            f"({(digest or 'unreadable')[:12]}...); running only because "
            f"{ALLOW_UNPINNED_ENV}=1 is set"
        )
        return info
    raise EngineError(
        "codesearch binary digest "
        f"{(digest or 'unreadable')[:12]}... is not pinned; refusing to use "
        "this engine build (a stub or a build from other sources has this "
        "digest). Rebuild the engine with codesearch-go/build.sh and add "
        f"its digest to PINNED_ENGINE_DIGESTS, or set {ALLOW_UNPINNED_ENV}=1 "
        "to run an unpinned engine explicitly"
    )


def _cache_dir_supported(binary: Path, cache_dir: Path) -> bool:
    """Probe whether the engine accepts --cache-dir (G9).

    Runs ``--version`` with the flag: new engines answer 0, engines
    that predate the flag exit non-zero. Never raises: any failure —
    non-zero exit, timeout, or spawn error — means 'not supported',
    and the engine is used without the flag (its pre-G9 behaviour).
    The query itself still fail-closes if the engine is genuinely
    broken. Raising here would break minimal engines that only answer
    a bare ``--version`` (the G6 V6 stub: ``$1`` is ``--cache-dir``,
    not ``--version``) and timeout stubs (G6 V7: the probe would burn
    the full version timeout before the query ever runs).
    """
    try:
        proc = subprocess.run(
            [str(binary), "--cache-dir", str(cache_dir), "--version"],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=PROBE_TIMEOUT_S,
            shell=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


def engine_status(
    binary: Path,
    discovered_via: str,
    cache_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Provenance block carried by every envelope.

    Also resolves the cache dir (G9) and probes whether the engine
    accepts --cache-dir. Old engines (before G9) do not: they keep
    answering queries with their standalone default location, exactly
    as before G9 — the index commands are the only thing that
    requires the new engine.
    """
    resolved_cache = resolve_cache_dir(cache_dir)
    info = version_info(binary)
    return {
        "name": "codesearch-go",
        "binary": str(binary),
        "discovered_via": discovered_via,
        "version": info,
        "schema": info["schema"],
        "pinned": info.get("pinned", False),
        "engine_digest": (info.get("digest") or "")[:12] or None,
        "pin_label": info.get("pin_label"),
        # Track 4 (H3): forward the opt-out warning — version_info sets
        # it, but this dict used to drop it, so doctor_status never saw it.
        "pin_warning": info.get("pin_warning"),
        "tree_sitter_ready": True,
        "tree_sitter_languages": list(TREE_SITTER_LANGUAGES),
        "tree_sitter_library": "gotreesitter v0.55.1 (pure Go, no cgo)",
        "cache_dir": str(resolved_cache),
        "cache_dir_supported": _cache_dir_supported(binary, resolved_cache),
    }


def doctor_status(
    explicit: Optional[str] = None,
    root: Optional[Path] = None,
    cache_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Engine availability for `plw doctor`. Never raises.

    With a root, also probes the index (G9): where it lives and
    whether it exists for that root. Without a root (portable-agent
    doctor, topology layer) the index probe is skipped — the engine
    is a per-root state, and doctor without a target has none.
    """
    resolved_cache = resolve_cache_dir(cache_dir)
    try:
        binary, discovered_via = discover_codesearch(explicit)
        status = engine_status(binary, discovered_via, cache_dir)
        out: Dict[str, Any] = {
            "available": True,
            "tree_sitter_ready": True,
            "binary": str(binary),
            "discovered_via": discovered_via,
            "schema": status["schema"],
            "commit": status["version"].get("commit"),
            "pinned": status["pinned"],
            "engine_digest": status["engine_digest"],
            "pin_label": status["pin_label"],
            # Track 4 (H3): the opt-out warning, None when pinned.
            "pin_warning": status.get("pin_warning"),
            "languages": list(TREE_SITTER_LANGUAGES),
            "cache_dir": str(resolved_cache),
            "cache_dir_supported": status["cache_dir_supported"],
        }
        if root is not None:
            out["index"] = _probe_index(binary, root, status)
        return out
    except EngineError as exc:
        out = {
            "available": False,
            "tree_sitter_ready": False,
            "binary": None,
            "discovered_via": None,
            "schema": None,
            "commit": None,
            "languages": list(TREE_SITTER_LANGUAGES),
            "cache_dir": str(resolved_cache),
            "reason": str(exc),
        }
        # G13: when the failure is a schema mismatch, report both
        # sides instead of hiding the engine's schema behind None.
        # The message already carries them; the fields make them
        # machine-readable for doctor consumers.
        match = re.search(r"schema '([^']+)' is not the known-good '([^']+)'", str(exc))
        if match:
            out["engine_schema"] = match.group(1)
            out["known_schema"] = match.group(2)
        return out


def _probe_index(
    binary: Path, root: Path, engine: Dict[str, Any],
) -> Dict[str, Any]:
    """Best-effort index summary for doctor (G9). Never raises: a
    probe failure is reported as an error field, not an exception,
    because doctor must not fail over a cache it does not own.
    An engine that predates index management reports that plainly
    instead of a probe error."""
    if not engine.get("cache_dir_supported"):
        return {"error": "engine predates index management (--index-status needs a newer codesearch-go build)"}
    try:
        result = _run_codesearch(
            binary, root, ["--index-status"], INDEX_TIMEOUT_S,
            Path(str(engine["cache_dir"])), True,
        )
        return {
            "exists": bool(result.get("exists")),
            "schema": result.get("schema"),
            "files": result.get("files"),
            "chunks": result.get("chunks"),
            "size_bytes": result.get("size_bytes"),
            "stale": result.get("stale"),
            "index_path": result.get("index_path"),
        }
    except EngineError as exc:
        return {"error": str(exc)}


def _run_codesearch(
    binary: Path, root: Path, argv: List[str], timeout_s: int,
    cache_dir: Optional[Path] = None,
    cache_dir_supported: bool = True,
) -> Dict[str, Any]:
    """Run one codesearch invocation, parse stdout JSON, fail-closed.

    The cache dir is passed explicitly with ``--cache-dir`` (G9) when
    the engine supports it, so the engine never falls back to its
    standalone default while running under PLW. Old engines get the
    flag omitted — they keep their pre-G9 behaviour for queries; the
    index commands check support before calling and refuse plainly.
    """
    if not root.is_dir():
        raise EngineError(f"root is not a directory: {root}")
    cmd = [str(binary), "--root", str(root)]
    if cache_dir_supported and cache_dir is not None:
        cmd += ["--cache-dir", str(cache_dir)]
    cmd += [*argv, "--json"]
    try:
        proc = subprocess.run(
            cmd,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout_s,
            shell=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise EngineError(
            f"codesearch timed out after {timeout_s}s: {' '.join(cmd)}"
        ) from exc
    except OSError as exc:
        raise EngineError(f"codesearch failed to run: {exc}") from exc
    if proc.returncode != 0:
        raise EngineError(
            f"codesearch exited {proc.returncode}: "
            f"{(proc.stderr or proc.stdout).strip()[:500]}"
        )
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise EngineError(
            f"codesearch stdout is not JSON ({exc}): {proc.stdout[:300]!r}"
        ) from exc


def envelope(mode: str, root: Path, query: Any, engine: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
    total = result.get("total")
    if total is None and isinstance(result.get("calls"), list):
        total = len(result["calls"])
    if total is None and isinstance(result.get("related"), list):
        total = len(result["related"])
    env: Dict[str, Any] = {
        "ok": True,
        "schema_version": SCHEMA_VERSION,
        "mode": mode,
        "root": str(root),
        "query": query,
        "engine": engine,
        "engine_result": result,
        "summary": {
            "total": total,
            "shown": result.get("shown"),
        },
        "authority_note": AUTHORITY_NOTE,
    }
    if mode == "callers" and total == 0:
        query_str = ", ".join(query) if isinstance(query, (list, tuple)) else str(query)
        env["fallback_hint"] = (
            f"No direct function calls to '{query_str}()' were found (callee name matches trailing identifier). "
            f"If '{query_str}' is an instance/object/namespace whose methods are called (e.g. {query_str}.next()), "
            f"try: plw ast search \"{query_str}\" (finds all occurrences) or plw ast related {query_str} (finds definitions and re-exports)."
        )
    elif mode == "defs" and total == 0:
        query_str = ", ".join(query) if isinstance(query, (list, tuple)) else str(query)
        env["fallback_hint"] = (
            f"No direct function/class/method definitions found for '{query_str}'. "
            f"If '{query_str}' is an exported variable/const/instance (e.g. export const {query_str} = ...), "
            f"try: plw ast related {query_str} (finds variable declarations & re-export chains) or plw ast search \"{query_str}\"."
        )
    return env


def error_envelope(mode: str, root: str, query: str, error: str) -> Dict[str, Any]:
    return {
        "ok": False,
        "schema_version": SCHEMA_VERSION,
        "mode": mode,
        "root": root,
        "query": query,
        "engine": None,
        "engine_result": None,
        "summary": {"total": None, "shown": None},
        "error": error,
        "authority_note": AUTHORITY_NOTE,
    }


# -- Graph-miss cross-check (callers answer point) --------------------
#
# `--callers` is structural: it only sees call expressions the AST
# recognises. Method references (`::ownsDraft`), callback values,
# JSX/decorator uses and dynamic dispatch leave no call row, so a
# zero/low caller count can read as "unused" when the name plainly
# occurs. At the answer point we therefore cross-check name
# occurrences with the engine's own search (`--all`, full snippets)
# and report occurrences that no call row covers as *unverified
# candidates* — never as edges. Generic names are skipped with the
# reason declared (occurrence lists for `update` are noise, not
# boundary honesty), and the candidate list is capped with the total
# stated, so truncation is never silent.

GRAPH_MISS_CAP = 20
GRAPH_MISS_GENERIC_NAMES = frozenset({
    "add", "apply", "build", "call", "check", "close", "create",
    "data", "delete", "error", "format", "get", "handle", "init",
    "load", "main", "make", "name", "new", "open", "parse",
    "process", "read", "remove", "render", "result", "run", "save",
    "set", "setup", "start", "stop", "test", "update", "value",
    "write",
})
# Framework lifecycle names (lowercased trailing name): expanding
# them in affected/path walks name collisions across unrelated
# classes (every Activity has an onCreate), not impact. They are
# still discovered as nodes/endpoints; only expansion is skipped,
# declared in skipped_generic_expansion like generic names.
LIFECYCLE_GENERIC_NAMES = frozenset({
    # Android / JVM
    "oncreate", "ondestroy", "onstart", "onstop", "onresume",
    "onpause", "onrestart", "onactivityresult", "oncreateview",
    "onviewcreated", "ondestroyview", "onattach", "ondetach",
    "onsaveinstancestate", "onnewintent", "onconfigurationchanged",
    # iOS / Swift / ObjC
    "viewdidload", "viewwillappear", "viewdidappear",
    "viewwilldisappear", "viewdiddisappear", "deinit",
    "applicationdidfinishlaunching",
    # React / Angular / Vue
    "componentdidmount", "componentwillunmount",
    "componentdidupdate", "ngoninit", "ngondestroy",
    "ngonchanges", "ngafterviewinit", "mounted", "unmounted",
    "beforemount", "beforeunmount",
    # Python / test frameworks
    "__init__", "setup", "teardown", "setup_method",
    "teardown_method", "setup_class", "teardown_class",
    "constructor",
})
GRAPH_MISS_METHOD = (
    "engine search --all (full snippets) word-boundary occurrences of "
    "the trailing name, minus lines already covered by call rows and "
    "definition lines matched by the common definition pattern "
    "(definition_occurrences_excluded counts only those pattern "
    "matches, not every definition); candidates are unverified, "
    "not edges"
)
GRAPH_MISS_DEFINITION_NOTE = (
    "definition_occurrences_excluded counts only occurrences the "
    "common definition pattern detected (func/function/fun/def/class/"
    "interface/struct/enum/trait/impl + name); it is not a complete "
    "definition census — definition shapes the pattern misses stay "
    "in the candidate list"
)


def _graph_miss_for_name(
    binary: Path, root: Path, name: str,
    call_rows: List[Dict[str, Any]], timeout_s: int,
    cache_dir: Optional[Path], cache_dir_supported: bool,
) -> Dict[str, Any]:
    base = _callee_base(name)
    entry: Dict[str, Any] = {"name": name, "trailing_name": base}
    if len(base) < 4 or base.lower() in GRAPH_MISS_GENERIC_NAMES:
        entry.update({
            "status": "skipped",
            "reason": (
                f"generic/short name '{base}': occurrence cross-check "
                "would be noise; use plw ast search for occurrences"
            ),
            "candidates": [], "total_candidates": 0,
        })
        return entry
    started = time.monotonic()
    try:
        search = _run_codesearch(
            binary, root, ["--all", "--snip", "100000", base],
            timeout_s, cache_dir, cache_dir_supported,
        )
    except EngineError as exc:
        entry.update({
            "status": "unavailable", "error": str(exc),
            "candidates": [], "total_candidates": 0,
        })
        return entry
    covered = {
        (str(r.get("path")), r.get("line"))
        for r in call_rows if isinstance(r, dict)
    }
    word = re.compile(
        r"(?<![A-Za-z0-9_$])" + re.escape(base) + r"(?![A-Za-z0-9_$])"
    )
    definition = re.compile(
        r"\b(?:func|function|fun|def|class|interface|struct|enum|trait|impl)\s+"
        # Optional qualified receiver: `fun AppNavigator.pickModels(`
        r"(?:[A-Za-z_$][\w$<>\[\], ]*\.)?"
        + re.escape(base) + r"\b"
    )
    seen: Dict[Tuple[str, int], Dict[str, Any]] = {}
    definitions_excluded = 0
    for hit in search.get("hits") or []:
        if not isinstance(hit, dict):
            continue
        path = str(hit.get("path") or "")
        start = hit.get("start")
        snippet = hit.get("snippet")
        if not path or not isinstance(start, int) or not isinstance(snippet, str):
            continue
        for offset, text in enumerate(snippet.split("\n")):
            if not word.search(text):
                continue
            line_no = start + offset
            key = (path, line_no)
            if key in covered or key in seen:
                continue
            if definition.search(text):
                definitions_excluded += 1
                seen[key] = {}
                continue
            if re.search(re.escape(base) + r"\s*\(", text):
                kind = "call_shaped"
            elif "::" + base in text or re.search(
                r"(?<![A-Za-z0-9_$])" + re.escape(base) + r"\s*[,)\]}]",
                text,
            ):
                kind = "reference_shaped"
            else:
                kind = "mention"
            seen[key] = {
                "path": path, "line": line_no, "kind": kind,
                "text": text.strip()[:200],
                "verification": "unverified_candidate",
            }
    candidates = [c for c in seen.values() if c]
    rank = {"call_shaped": 0, "reference_shaped": 1, "mention": 2}
    candidates.sort(key=lambda c: (rank[c["kind"]], c["path"], c["line"]))
    # Per-kind totals over ALL candidates (pre-cap), so a truncated
    # list still states its composition — the shown slice alone
    # would hide how many of each kind the cap cut.
    counts_by_kind = {kind: 0 for kind in rank}
    for cand in candidates:
        counts_by_kind[cand["kind"]] += 1
    entry.update({
        "status": "checked",
        "total_candidates": len(candidates),
        "candidate_counts_by_kind": counts_by_kind,
        "shown": min(len(candidates), GRAPH_MISS_CAP),
        "cap": GRAPH_MISS_CAP,
        "truncated": len(candidates) > GRAPH_MISS_CAP,
        "definition_occurrences_excluded": definitions_excluded,
        "definition_occurrences_excluded_note": GRAPH_MISS_DEFINITION_NOTE,
        "candidates": candidates[:GRAPH_MISS_CAP],
        "elapsed_ms": round((time.monotonic() - started) * 1000),
    })
    return entry


def _attach_graph_miss(
    out: Dict[str, Any], binary: Path, root: Path,
    calls_by_name: Dict[str, List[Dict[str, Any]]], timeout_s: int,
    engine: Dict[str, Any], enabled: bool = True,
) -> None:
    if not enabled:
        # Opted out via --no-graph-miss: declare it in the answer
        # rather than omitting graph_miss, so a reader never mistakes
        # "not checked" for "checked, nothing missed".
        out["graph_miss"] = {
            "method": GRAPH_MISS_METHOD,
            "status": "disabled",
            "authority": (
                "cross-check disabled (--no-graph-miss or an "
                "internal query that did not opt in); name "
                "occurrences were not checked against the callers "
                "graph, so absence of candidates proves nothing"
            ),
            "by_name": {
                name: {
                    "name": name,
                    "trailing_name": _callee_base(name),
                    "status": "disabled",
                    "reason": (
                        "disabled (--no-graph-miss or internal "
                        "query); occurrences not cross-checked"
                    ),
                    "candidates": [], "total_candidates": 0,
                }
                for name in calls_by_name
            },
        }
        return
    cache_dir = Path(str(engine["cache_dir"])) if engine.get("cache_dir") else None
    out["graph_miss"] = {
        "method": GRAPH_MISS_METHOD,
        "authority": (
            "candidates are name occurrences the structural callers "
            "graph did not cover; unverified, not call edges — read "
            "the cited line before claiming a use"
        ),
        "by_name": {
            name: _graph_miss_for_name(
                binary, root, name, rows, timeout_s,
                cache_dir, bool(engine.get("cache_dir_supported")),
            )
            for name, rows in calls_by_name.items()
        },
    }


def doctor_envelope(root: Path, explicit: Optional[str] = None, cache_dir: Optional[str] = None) -> Dict[str, Any]:
    """Availability envelope for `plw ast doctor`. Never raises."""
    status = doctor_status(explicit, root=root, cache_dir=cache_dir)
    result: Dict[str, Any] = {
        "ok": bool(status.get("available")),
        "schema_version": SCHEMA_VERSION,
        "mode": "doctor",
        "root": str(root),
        "query": "",
        "engine": status,
        "engine_result": {"tree_sitter_ready": bool(status.get("tree_sitter_ready"))},
        "summary": {"total": None, "shown": None},
        "authority_note": AUTHORITY_NOTE,
    }
    if not status.get("available"):
        result["error"] = str(status.get("reason") or "codesearch engine unavailable")
    return result


def _apply_limit(result: Dict[str, Any], mode: str, limit: Optional[int]) -> Tuple[Optional[int], Optional[int]]:
    """Slice the row list of a single-query engine result in place (F3).

    Returns (total, shown): total = rows before slicing, shown = rows
    after. The engine is never asked to slice defs/callers/related:
    PLW owns its CLI contract, and slicing here keeps the engine
    untouched. ``search`` is the exception — its limit is passed to
    the engine (see run_query) — so this helper leaves it alone.
    """
    if limit is None:
        return None, None
    key = {"defs": "hits", "callers": "calls", "related": "related"}.get(mode)
    if key is None:
        return None, None
    rows = result.get(key)
    if not isinstance(rows, list):
        return None, None
    total = len(rows)
    result[key] = rows[:limit]
    return total, len(result[key])


def _apply_batch_limit(
    result: Dict[str, Any], mode: str,
    grouped: Dict[str, List[Dict[str, Any]]], limit: Optional[int],
) -> Tuple[Optional[int], Optional[int]]:
    """Slice every row list of a batch result in place (F3): the flat
    list in the engine result and every per-symbol list in ``grouped``.

    Returns (total, shown) over all grouped rows, same semantics as
    _apply_limit. The fallback path assembles ``grouped`` first, so
    one slice here covers both the batch and the fallback shape.
    """
    if limit is None:
        return None, None
    total = sum(len(rows) for rows in grouped.values())
    for name in grouped:
        grouped[name] = grouped[name][:limit]
    if mode == "defs":
        for entry in result.get("queries") or []:
            if isinstance(entry, dict) and isinstance(entry.get("hits"), list):
                entry["hits"] = entry["hits"][:limit]
    else:
        # The flat list is the union of the per-symbol rows, so it is
        # filtered per symbol — not cut to ``limit`` total. A plain
        # [:limit] here would leave the flat list (3 rows) disagreeing
        # with grouped (3 rows per symbol), and a caller reading
        # engine_result would see a different answer than one reading
        # grouped. Non-dict rows are dropped, as in the grouping above.
        key = "calls" if mode == "callers" else "related"
        field = "callee" if mode == "callers" else "symbol"
        rows = result.get(key)
        if isinstance(rows, list):
            kept: Dict[str, int] = {}
            out_rows: List[Dict[str, Any]] = []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                owner = row.get(field)
                if mode == "callers":
                    owner = _callee_base(owner)
                count = kept.get(str(owner), 0)
                if count < limit:
                    out_rows.append(row)
                    kept[str(owner)] = count + 1
            result[key] = out_rows
    shown = sum(len(rows) for rows in grouped.values())
    return total, shown


def run_query(
    mode: str,
    root: Path,
    query: str,
    binary: Path,
    discovered_via: str,
    timeout_s: int,
    limit: Optional[int] = None,
    cache_dir: Optional[str] = None,
    graph_miss: bool = False,
) -> Dict[str, Any]:
    """One engine query end to end: engine check, then the structural call.

    ``graph_miss`` defaults off: the per-name occurrence cross-check
    is an answer-surface cost, opted into explicitly by the
    ``ast callers`` CLI only. Internal consumers (topology,
    affected, path) must not pay it per symbol.
    """
    if limit is not None and limit < 0:
        raise EngineError("limit must be >= 0")
    engine = engine_status(binary, discovered_via, cache_dir)
    if mode == "defs":
        argv = ["--defs-only", query]
    elif mode == "callers":
        argv = ["--callers", query]
        if _supports_cached_structural(engine):
            argv.append("--cached")
    elif mode == "related":
        argv = ["--related", query]
        if _supports_cached_structural(engine):
            argv.append("--cached")
    elif mode == "search":
        argv = [query]
        if limit is not None:
            argv = ["--limit", str(limit), query]
    else:
        raise EngineError(f"unknown mode: {mode}")
    result = _run_codesearch(
        binary, root, argv, timeout_s,
        Path(str(engine["cache_dir"])), bool(engine["cache_dir_supported"]),
    )
    # Capture call rows before limit slicing: a sliced-out call row
    # must not reappear as a graph-miss candidate.
    call_rows = list(result.get("calls") or []) if mode == "callers" else []
    total, shown = _apply_limit(result, mode, limit)
    out = envelope(mode, root, query, engine, result)
    if total is not None:
        out["summary"]["total"] = total
        out["summary"]["shown"] = shown
    if mode == "callers":
        _attach_graph_miss(
            out, binary, root, {query: call_rows}, timeout_s, engine,
            enabled=graph_miss,
        )
    return out


def run_index_command(
    operation: str,
    root: Path,
    binary: Path,
    discovered_via: str,
    timeout_s: int,
    cache_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """One index command end to end (G9): status, warm, or clean.

    The engine check runs first; an engine that predates index
    management is refused here with a plain message (fail-closed),
    instead of letting the unknown flag surface as a generic exit-2
    error. The envelope is the ``run_query`` envelope with
    ``mode: "index"`` and an ``"operation"`` key, so callers read the
    status JSON from ``engine_result`` exactly as they read query
    results.
    """
    if operation not in ("status", "warm", "clean"):
        raise EngineError(f"unknown index operation: {operation}")
    engine = engine_status(binary, discovered_via, cache_dir)
    if not engine["cache_dir_supported"]:
        raise EngineError(
            "codesearch engine predates index management "
            f"(--index-{operation} needs a newer codesearch-go build)"
        )
    result = _run_codesearch(
        binary, root, [f"--index-{operation}"], timeout_s,
        Path(str(engine["cache_dir"])), True,
    )
    out = envelope("index", root, operation, engine, result)
    out["operation"] = operation
    return out


def _callee_base(expr: Any) -> str:
    """Trailing identifier of a callee expression, mirroring the engine's
    calleeBase (callers.go): cut at the first '<' or '[', replace '::'
    with '.', return the last non-empty dot segment, or ''.

    The engine's call rows carry the full callee expression
    (``a.Run``), not the queried trailing name (``Run``), so batch
    grouping must reduce it the same way the engine matches it —
    grouping on the raw ``callee`` would strand qualified calls under
    keys no query ever asked for (found by the dup-fixture smoke:
    ``a.Run``/``b.Run`` rows never reached ``grouped["Run"]``).
    """
    if not isinstance(expr, str):
        return ""
    value = expr
    for sep in ("<", "["):
        idx = value.find(sep)
        if idx >= 0:
            value = value[:idx]
    value = value.replace("::", ".")
    for part in reversed(value.split(".")):
        if part:
            return part
    return ""


def _is_generic_expansion_name(name: str) -> bool:
    """Short, generic, or framework-lifecycle trailing name: its
    caller list is name collisions, not impact, so affected/path
    do not expand it (declared in skipped_generic_expansion)."""
    base = _callee_base(name)
    return (len(base) < 4
            or base.lower() in GRAPH_MISS_GENERIC_NAMES
            or base.lower() in LIFECYCLE_GENERIC_NAMES)


def run_batch_query(
    mode: str,
    root: Path,
    queries: List[str],
    binary: Path,
    discovered_via: str,
    timeout_s: int,
    cache_dir: Optional[str] = None,
    limit: Optional[int] = None,
    graph_miss: bool = False,
) -> Dict[str, Any]:
    """Many engine queries in one scan (G8).

    ``defs`` uses the engine's positional-query batch (one index build,
    envelope ``{"queries": [{query, total, hits}]}``).  ``callers`` and
    ``related`` use the comma-joined flag value: one AST scan (reusing
    the synced gob cache via ``--cached`` when engine schema >= go11),
    one flat envelope carrying a ``"batch": true`` marker, each row
    carrying its symbol (``callee`` for calls, ``symbol`` for related).

    The result envelope is the ``run_query`` envelope plus two keys:
    ``"batch_mode"`` (``"batch"`` or ``"fallback"``) and ``"grouped"``
    (``{name: rows}`` — hits for defs, calls for callers, related rows
    for related), so callers read per-symbol results without regrouping.

    Old engines (before batch) answer a comma-joined ``--callers``
    value as one never-matching name and return zero rows with exit 0
    — a silent empty result.  The ``batch`` marker tells the two apart:
    a multi-name request whose envelope lacks the marker means an old
    engine, and this function falls back to one ``run_query`` per name
    (correct, just slow) instead of presenting the empty batch as truth.

    ``limit`` (F3) slices every row list — flat and grouped — to at
    most that many rows per list; ``summary.total`` is the count
    before slicing and ``summary.shown`` the count after.

    A batch larger than ``BATCH_CHUNK_SIZE`` names is split into
    chunks (Track 4, K5 follow-up): one engine call per chunk, the
    per-chunk envelopes merged — ``result["queries"]`` concatenated
    for defs (a one-name chunk answers with flat ``"hits"``, which
    is re-wrapped as one queries entry so ``_apply_batch_limit``
    sees every name), the flat row list concatenated for callers
    and related. ``batch_mode`` stays ``"batch"`` when every chunk
    answered as a batch; one chunk answering as an old engine flips
    the whole result to ``"fallback"`` and the per-name rebuild
    below covers all names.
    """
    if limit is not None and limit < 0:
        raise EngineError("limit must be >= 0")
    if mode not in ("defs", "callers", "related"):
        raise EngineError(f"run_batch_query does not support mode: {mode}")
    names = list(dict.fromkeys(q for q in queries if q))
    if not names:
        raise EngineError("run_batch_query requires at least one query")
    engine = engine_status(binary, discovered_via, cache_dir)
    use_cached = _supports_cached_structural(engine)
    batch_mode = "batch"
    grouped: Dict[str, List[Dict[str, Any]]] = {name: [] for name in names}
    result: Dict[str, Any] = {}
    chunks = [names[i:i + BATCH_CHUNK_SIZE]
              for i in range(0, len(names), BATCH_CHUNK_SIZE)]
    for chunk in chunks:
        if mode == "defs":
            argv = ["--defs-only", *chunk]
        elif mode == "callers":
            argv = ["--callers", ",".join(chunk)]
            if use_cached:
                argv.append("--cached")
        else:
            argv = ["--related", ",".join(chunk)]
            if use_cached:
                argv.append("--cached")
        chunk_result = _run_codesearch(
            binary, root, argv, timeout_s,
            Path(str(engine["cache_dir"])), bool(engine["cache_dir_supported"]),
        )
        if mode == "defs":
            per_query = chunk_result.get("queries")
            if isinstance(per_query, list):
                result.setdefault("queries", []).extend(per_query)
                for entry in per_query:
                    if isinstance(entry, dict) and entry.get("query") in grouped:
                        grouped[entry["query"]] = list(entry.get("hits") or [])
            elif len(chunk) == 1 and isinstance(chunk_result.get("hits"), list):
                hits = list(chunk_result["hits"])
                result.setdefault("queries", []).append(
                    {"query": chunk[0], "total": len(hits), "hits": hits})
                grouped[chunk[0]] = hits
            else:
                batch_mode = "fallback"
        else:
            key = "calls" if mode == "callers" else "related"
            field = "callee" if mode == "callers" else "symbol"
            if len(chunk) > 1 and not chunk_result.get("batch"):
                batch_mode = "fallback"
            else:
                result.setdefault(key, []).extend(chunk_result.get(key) or [])
                if len(chunk) > 1:
                    result["batch"] = bool(result.get("batch", True)
                                           and chunk_result.get("batch"))
                # Callers rows carry the full callee expression; reduce it
                # to its base and fan the row out to every requested query
                # with that base, so `pkg.Foo` receives its rows instead of
                # stranding them under an orphan `Foo` key (H2). The engine
                # matches by trailing identifier, so one row may fan out to
                # several queries sharing a base (`pkg.Foo`, `other.Foo`).
                base_to_queries: Dict[str, List[str]] = {}
                if mode == "callers":
                    for name in chunk:
                        base_to_queries.setdefault(_callee_base(name), []).append(name)
                for row in chunk_result.get(key) or []:
                    if not isinstance(row, dict):
                        continue
                    owner = row.get(field)
                    if mode == "callers":
                        owner = _callee_base(owner)
                        targets = base_to_queries.get(owner)
                        if targets:
                            for target in targets:
                                grouped[target].append(row)
                            continue
                    if owner in grouped:
                        grouped[owner].append(row)
                    else:
                        grouped.setdefault(str(owner), []).append(row)
    if batch_mode == "fallback":
        # The engine predates batch: rebuild the batch result from one
        # run_query per name, so the envelope keeps exactly the shape a
        # batch engine would have returned (the equivalence W1/W2 prove
        # for batch engines). batch_mode records that it was assembled.
        merged: Dict[str, Any] = {"query": ",".join(names)}
        if mode == "defs":
            merged["queries"] = []
            for name in names:
                # graph_miss=False: the batch attaches the cross-check
                # once below; per-name singles would search twice
                # (and must not search at all when opted out).
                single = run_query(mode, root, name, binary, discovered_via, timeout_s, None, cache_dir, graph_miss=False)
                hits = list(single["engine_result"].get("hits") or [])
                grouped[name] = hits
                merged["queries"].append(
                    {"query": name, "total": len(hits), "hits": hits})
        else:
            key = "calls" if mode == "callers" else "related"
            rows: List[Dict[str, Any]] = []
            for name in names:
                # graph_miss=False: the batch attaches the cross-check
                # once below; per-name singles would search twice
                # (and must not search at all when opted out).
                single = run_query(mode, root, name, binary, discovered_via, timeout_s, None, cache_dir, graph_miss=False)
                batch_rows = list(single["engine_result"].get(key) or [])
                grouped[name] = batch_rows
                rows.extend(batch_rows)
            merged[key] = rows
            merged["total"] = len(rows)
        result = merged
    # Pre-limit grouped rows for the graph-miss cross-check (see
    # run_query: sliced-out rows must not become candidates).
    pre_limit_grouped = (
        {name: list(rows) for name, rows in grouped.items()}
        if mode == "callers" else {}
    )
    total, shown = _apply_batch_limit(result, mode, grouped, limit)
    out = envelope(mode, root, names, engine, result)
    out["batch_mode"] = batch_mode
    out["grouped"] = grouped
    out["summary"]["total"] = total if total is not None else sum(len(rows) for rows in grouped.values())
    if shown is not None:
        out["summary"]["shown"] = shown
    if mode == "callers":
        _attach_graph_miss(
            out, binary, root,
            {name: pre_limit_grouped.get(name, []) for name in names},
            timeout_s, engine, enabled=graph_miss,
        )
    return out


# -- Affected (A1 symbol graph, transitive callers) -------------------
#
# `ast affected <root> X [--depth N]` answers "what is affected if X
# changes" by walking the engine's structural callers graph backwards
# (callers of X, callers of those callers, ...) bounded by depth and a
# node cap. No new store: each level is one batch --callers scan plus
# one batch --defs scan (the defs count feeds edge resolution).
#
# Edge resolution is labeled, never implied:
#   single_definition
#             callee matches the target as written (verbatim,
#             including bare==bare) AND exactly one definition of
#             the target is visible to the engine. That is all it
#             means: one visible definition, NOT proof the call
#             points at that symbol (an unseen receiver type or a
#             definition outside the scanned tree can still make
#             the edge land elsewhere).
#   qualified callee carries a qualifier the target does not
#             (`navigator.pickModels` for `pickModels`) and the
#             target has exactly one visible definition — the
#             receiver type is unproven, so the edge may land on
#             a same-named member of another type.
#   name_only the target has zero or several visible definitions,
#             the callee is bare while the target was qualified, or
#             both are qualified with different qualifiers — only
#             the trailing name matched, so the edge may land on a
#             different symbol that shares the name.
# Certainty: `certain` for a node with an all-single_definition
# path to the query within the depth bound over observed edges
# (formal check 2026-12-22 — certainty is path existence, not
# certainty of the shortest discovery path; node depth stays the
# shortest discovery distance). Otherwise `potential`. Caller names that
# are generic/short or framework lifecycle names (onCreate and
# kin) are not expanded (their caller lists are name collisions,
# not impact); the skipped names are declared. Unknown enclosing
# caller ("-") sites are terminal, counted, never expanded.
#
# Visit semantics reconcile: `edges` carries exactly one edge per
# discovered node (the edge that discovered it, replaced if a
# certain upgrade — same-level or deeper certain path — applies), so
# counts_by_resolution sums to the node count and total =
# certain + potential. Edges observed during expansion that add
# no node — to an already-visited name (cycle/collision) or from
# an unknown caller — go to `observed_edges_no_node` with their
# own counts, outside the totals: the collision boundary stays
# visible without reading as impact that is not in the answer.
#
# Edge kinds: the engine produces call edges only. It does not
# produce inherits/implements edges for any of its tree-sitter
# languages, so affected does not claim them — the coverage block
# states that per answer instead of assuming uniformity.

AFFECTED_DEFAULT_DEPTH = 2
AFFECTED_MAX_DEPTH = 10
AFFECTED_DEFAULT_CAP = 200
AFFECTED_METHOD = (
    "transitive structural callers (engine --callers, one batch scan "
    "per depth level; batch --defs per level for target definition "
    "counts); name-based, not type-resolved; graph_miss occurrence "
    "cross-check is not run here — use plw ast callers for the "
    "occurrence boundary of a single name"
)
AFFECTED_AUTHORITY = (
    "affected nodes are name-based call-graph leads: "
    "single_definition means exactly one definition of the target "
    "is visible to the engine, not proof the call points at that "
    "symbol; a node marked potential was reached through a "
    "qualified edge (receiver type unproven) or a name_only edge "
    "and may be a different symbol sharing the name; certain is "
    "a node with an all-single_definition path to the query "
    "within the depth bound over observed edges (node depth is "
    "the shortest discovery distance, which may be shorter "
    "than its certain path); "
    "edges in observed_edges_no_node were seen during expansion "
    "but added no node (already-visited name or unknown caller) "
    "and are not counted in the totals; generic and framework "
    "lifecycle caller names are not expanded (declared); read "
    "the cited call site before claiming impact"
)
AFFECTED_RESOLUTION_DEFINITIONS = {
    "single_definition": (
        "callee as written matches the target and exactly one "
        "definition of the target is visible; not proof the call "
        "points at that symbol"),
    "qualified": (
        "callee carries a qualifier the target does not and the "
        "target has one visible definition; receiver type "
        "unproven, so the node is potential"),
    "name_only": (
        "zero/several visible definitions, or only the trailing "
        "name matched; the node is potential"),
}


def _edge_resolution(callee: Any, target: str, defs_count: int) -> str:
    callee_str = callee if isinstance(callee, str) else ""
    if defs_count != 1:
        return "name_only"
    if callee_str == target:
        return "single_definition"
    target_qualified = "." in target or "::" in target
    callee_qualified = "." in callee_str or "::" in callee_str
    if callee_qualified and not target_qualified:
        return "qualified"
    if target_qualified and not callee_qualified:
        return "name_only"
    # Both qualified but not verbatim (different qualifier): only the
    # trailing name is proven to match.
    return "name_only"


def _affected_edge_sort_key(edge: Dict[str, Any]) -> Tuple[str, ...]:
    """Stable representative ordering for equal-depth, equally-certain edges."""
    return tuple(str(edge.get(key) or "") for key in (
        "to", "from", "path", "line", "callee", "text",
    ))


def run_affected(
    root: Path,
    query: str,
    binary: Path,
    discovered_via: str,
    timeout_s: int,
    depth: int = AFFECTED_DEFAULT_DEPTH,
    limit: Optional[int] = None,
    cache_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Transitive callers of ``query`` bounded by depth and node cap."""
    if depth < 1 or depth > AFFECTED_MAX_DEPTH:
        raise EngineError(
            f"depth must be between 1 and {AFFECTED_MAX_DEPTH}")
    cap = AFFECTED_DEFAULT_CAP if limit is None else limit
    if cap < 0:
        raise EngineError("limit must be >= 0")
    started = time.monotonic()
    engine = engine_status(binary, discovered_via, cache_dir)
    nodes: List[Dict[str, Any]] = []
    edges: List[Dict[str, Any]] = []
    observed_edges: List[Dict[str, Any]] = []
    # symbol -> index into nodes/edges (one node edge per node)
    node_index: Dict[str, int] = {}
    # symbol -> (depth, certainty) of its shallowest discovery
    visited: Dict[str, Tuple[int, str]] = {query: (0, "certain")}
    frontier: List[str] = [query]
    # path of names from query to each frontier symbol (for potential)
    paths: Dict[str, List[str]] = {query: [query]}
    skipped_generic: List[str] = []
    unknown_caller_sites = 0
    total_discovered = 0
    truncated = False
    depth_reached = 0
    levels: List[Dict[str, Any]] = []
    for level in range(1, depth + 1):
        if not frontier:
            break
        expandable = []
        for name in frontier:
            if level > 1 and _is_generic_expansion_name(name):
                if name not in skipped_generic:
                    skipped_generic.append(name)
            else:
                expandable.append(name)
        if not expandable:
            break
        callers_out = run_batch_query(
            "callers", root, expandable, binary, discovered_via,
            timeout_s, cache_dir, None, graph_miss=False)
        defs_out = run_batch_query(
            "defs", root, expandable, binary, discovered_via,
            timeout_s, cache_dir, None, graph_miss=False)
        grouped_calls = callers_out.get("grouped") or {}
        grouped_defs = defs_out.get("grouped") or {}
        next_frontier: List[str] = []
        level_nodes = 0
        for target in expandable:
            defs_count = len({
                (str(h.get("path")), h.get("start"))
                for h in grouped_defs.get(target) or []
                if isinstance(h, dict)
            })
            for row in grouped_calls.get(target) or []:
                if not isinstance(row, dict):
                    continue
                caller = row.get("caller")
                caller_name = caller if isinstance(caller, str) else ""
                resolution = _edge_resolution(
                    row.get("callee"), target, defs_count)
                parent_certainty = visited.get(target, (0, "certain"))[1]
                certainty = (
                    "potential"
                    if resolution != "single_definition"
                    or parent_certainty == "potential"
                    else "certain"
                )
                edge = {
                    "from": caller_name or "-",
                    "to": target,
                    "callee": row.get("callee"),
                    "kind": "calls",
                    "resolution": resolution,
                    "target_defs": defs_count,
                    "depth": level,
                    "path": row.get("path"),
                    "line": row.get("line"),
                    "text": str(row.get("text") or "").strip()[:200],
                }
                if not caller_name or caller_name == "-":
                    unknown_caller_sites += 1
                    observed_edges.append(
                        {**edge, "observed_reason": "unknown_caller"})
                    continue
                if caller_name in visited:
                    prior_depth, prior_certainty = visited[caller_name]
                    if (prior_depth == level and caller_name in node_index
                            and prior_certainty == "potential"
                            and certainty == "certain"):
                        # A certain path upgrades a same-level potential
                        # discovery, independent of parent processing order.
                        idx = node_index[caller_name]
                        observed_edges.append(
                            {**edges[idx],
                             "observed_reason": "already_visited"})
                        edges[idx] = edge
                        visited[caller_name] = (level, certainty)
                        paths[caller_name] = (
                            paths.get(target, [target]) + [caller_name])
                        nodes[idx].update({
                            "certainty": certainty,
                            "via": target,
                            "resolution": resolution,
                            "path": row.get("path"),
                            "line": row.get("line"),
                            "impact_path": paths[caller_name],
                        })
                    elif (prior_depth == level and caller_name in node_index
                          and prior_certainty == "certain"
                          and certainty == "certain"):
                        # Multiple equally-certain parents can reach the
                        # same node at the same depth. Pick a stable
                        # representative edge rather than whichever batch
                        # happens to be processed first; retain the other
                        # edge as observed collision evidence.
                        idx = node_index[caller_name]
                        if (_affected_edge_sort_key(edge)
                                < _affected_edge_sort_key(edges[idx])):
                            observed_edges.append(
                                {**edges[idx],
                                 "observed_reason": "already_visited"})
                            edges[idx] = edge
                            paths[caller_name] = (
                                paths.get(target, [target]) + [caller_name])
                            nodes[idx].update({
                                "via": target,
                                "resolution": resolution,
                                "path": row.get("path"),
                                "line": row.get("line"),
                                "impact_path": paths[caller_name],
                            })
                        else:
                            observed_edges.append(
                                {**edge,
                                 "observed_reason": "already_visited"})
                    else:
                        # Already discovered (shallower, same level
                        # without upgrade, or the query itself, a
                        # cycle): the edge is collision evidence,
                        # kept separate from node edges and totals.
                        observed_edges.append(
                            {**edge,
                             "observed_reason": "already_visited"})
                    continue
                total_discovered += 1
                if len(nodes) >= cap:
                    truncated = True
                    continue
                visited[caller_name] = (level, certainty)
                paths[caller_name] = paths.get(target, [target]) + [caller_name]
                node_index[caller_name] = len(nodes)
                nodes.append({
                    "symbol": caller_name,
                    "depth": level,
                    "certainty": certainty,
                    "via": target,
                    "resolution": resolution,
                    "path": row.get("path"),
                    "line": row.get("line"),
                    "impact_path": paths[caller_name],
                })
                edges.append(edge)
                level_nodes += 1
                next_frontier.append(caller_name)
        depth_reached = level
        levels.append({
            "depth": level,
            "expanded": expandable,
            "nodes": level_nodes,
        })
        frontier = next_frontier
        if truncated:
            break
    # Certainty is existence of an all-single-definition path
    # within depth, not certainty of the shortest discovery path
    # (formal check 2026-12-22: a deeper certain rediscovery did
    # not upgrade a potential node, and descendants inherited the
    # stale label). Second BFS over the certain edges actually
    # observed (node + observed edges); generic-skipped and
    # cap-truncated branches were never observed, so a certain
    # path through them remains unclaimed, as declared.
    certain_callers: Dict[str, List[Dict[str, Any]]] = {}
    for edge in edges + observed_edges:
        if edge["resolution"] == "single_definition" \
                and edge["from"] not in ("", "-"):
            certain_callers.setdefault(edge["to"], []).append(edge)
    for target_edges in certain_callers.values():
        target_edges.sort(key=_affected_edge_sort_key)
    certain_path: Dict[str, List[str]] = {query: [query]}
    certain_via: Dict[str, Dict[str, Any]] = {}
    certain_frontier = [query]
    for _level in range(1, depth + 1):
        next_certain: List[str] = []
        for target in certain_frontier:
            for edge in certain_callers.get(target, []):
                caller = edge["from"]
                if caller in certain_path:
                    continue
                certain_path[caller] = certain_path[target] + [caller]
                certain_via[caller] = edge
                next_certain.append(caller)
        certain_frontier = next_certain
        if not certain_frontier:
            break
    for node in nodes:
        if node["certainty"] == "potential" \
                and node["symbol"] in certain_path:
            via_edge = certain_via[node["symbol"]]
            node["certainty"] = "certain"
            node["via"] = via_edge["to"]
            node["resolution"] = "single_definition"
            node["path"] = via_edge.get("path")
            node["line"] = via_edge.get("line")
            node["impact_path"] = certain_path[node["symbol"]]
            if node["symbol"] in visited:
                visited[node["symbol"]] = (
                    visited[node["symbol"]][0], "certain")
            idx = node_index.get(node["symbol"])
            if idx is not None and edges[idx] is not via_edge:
                if via_edge in observed_edges:
                    observed_edges.remove(via_edge)
                observed_edges.append(
                    {**edges[idx],
                     "observed_reason": "already_visited"})
                edges[idx] = {
                    k: v for k, v in via_edge.items()
                    if k != "observed_reason"}
    counts_by_certainty = {"certain": 0, "potential": 0}
    for node in nodes:
        counts_by_certainty[node["certainty"]] += 1
    counts_by_resolution = {"single_definition": 0, "qualified": 0,
                            "name_only": 0}
    for edge in edges:
        counts_by_resolution[edge["resolution"]] += 1
    observed_counts = {"single_definition": 0, "qualified": 0,
                       "name_only": 0}
    for edge in observed_edges:
        observed_counts[edge["resolution"]] += 1
    result: Dict[str, Any] = {
        "query": query,
        "depth_requested": depth,
        "depth_reached": depth_reached,
        "cap": cap,
        "truncated": truncated,
        "total_discovered": total_discovered,
        "nodes": nodes,
        "edges": edges,
        "observed_edges_no_node": observed_edges,
        "observed_edge_count": len(observed_edges),
        "observed_counts_by_resolution": observed_counts,
        "levels": levels,
        "counts_by_certainty": counts_by_certainty,
        "counts_by_resolution": counts_by_resolution,
        "resolution_definitions": AFFECTED_RESOLUTION_DEFINITIONS,
        "skipped_generic_expansion": skipped_generic,
        "unknown_caller_sites": unknown_caller_sites,
        "edge_kind_coverage": _edge_kind_coverage(),
        "method": AFFECTED_METHOD,
        "elapsed_ms": round((time.monotonic() - started) * 1000),
    }
    out = envelope("affected", root, query, engine, result)
    out["summary"] = {"total": total_discovered, "shown": len(nodes)}
    out["authority_note"] = AFFECTED_AUTHORITY + " " + AUTHORITY_NOTE
    if not nodes:
        out["fallback_hint"] = (
            f"No structural callers of '{query}' within depth {depth}; "
            "method references/callbacks leave no call edge — check "
            f"the occurrence boundary with: plw ast callers {query}"
        )
    return out


# -- Path (A2 symbol graph, shortest call path) -----------------------
#
# `ast path <root> A B [--depth N]` answers "how does A reach B":
# the shortest chain A -> ... -> B over the engine's structural
# call edges (A calls ... calls B). The walk itself runs backwards
# from B over --callers batches (the only direction the engine
# produces), one batch --callers plus one batch --defs per BFS
# level, no new store. Direction is declared in the answer:
# edges read caller -> callee, A first, B last.
#
# Same resolution labels as affected: a path through any
# qualified or name_only edge is `potential`, not a proven call
# chain; `certain` only when every edge is single_definition.
# Among shortest paths the BFS prefers a certain one when it can
# see it at the same depth. One shortest path is returned, with
# `equal_length_alternatives` counting the other distinct
# equal-length symbol chains the expanded BFS actually saw
# (duplicate call sites on the same caller->callee pair are not
# distinct chains); unexpanded generic/truncated branches may
# hide more, and longer paths are not counted. When the
# expansion cap truncates the frontier the claim drops to
# "shortest found within expansion cap" in status and authority.
# No path within the depth/expansion bounds is an
# honest answer with the bounds stated, not proof of no relation:
# method references leave no call edge. Generic/short intermediate
# names are not expanded (declared); endpoints are always queried
# as asked. inherits/implements are not produced by the engine
# and not claimed, as in affected.

PATH_DEFAULT_DEPTH = 4
PATH_MAX_DEPTH = 10
PATH_DEFAULT_CAP = 200
PATH_METHOD = (
    "BFS backwards from the target over engine --callers (two "
    "batch scans per level: --callers plus --defs for target "
    "definition counts), returning one shortest caller->callee "
    "chain from source to target and counting the other distinct "
    "equal-length symbol chains visible in the expanded frontier "
    "(equal_length_alternatives; duplicate call sites on one "
    "caller->callee pair are not distinct chains); name-based, "
    "not type-resolved; graph_miss occurrence cross-check is "
    "not run here"
)
PATH_TRUNCATED_AUTHORITY = (
    "the expansion cap truncated the BFS frontier, so the "
    "returned chain is only the shortest found within expansion "
    "cap — not a claim that no other chain exists beyond the "
    "cap; equal_length_alternatives counts only alternatives "
    "visible inside the cap"
)
PATH_AUTHORITY = (
    "the path is a name-based call-graph lead: "
    "single_definition means exactly one definition of the "
    "callee is visible to the engine, not proof the call points "
    "at that symbol; a path marked potential crosses a qualified "
    "edge (receiver type unproven) or a name_only edge and may "
    "land on a different symbol sharing the name; certain is "
    "only a path of single_definition edges; one shortest path "
    "within the expanded frontier is returned (status states "
    "the bound: unexpanded generic branches may hide a shorter "
    "path, truncated branches may hide more) and "
    "equal_length_alternatives counts the other distinct "
    "equal-length symbol chains visible in the expanded "
    "frontier (longer paths are not counted); read the cited call "
    "sites before claiming the chain"
)


def _edge_kind_coverage() -> Dict[str, Any]:
    return {
        "calls": "produced by engine --callers (name-based)",
        "inherits": "not produced by the engine for any "
                    "tree-sitter language; not claimed",
        "implements": "not produced by the engine for any "
                      "tree-sitter language; not claimed",
        "tree_sitter_languages": list(TREE_SITTER_LANGUAGES),
    }


def run_path(
    root: Path,
    source: str,
    target: str,
    binary: Path,
    discovered_via: str,
    timeout_s: int,
    depth: int = PATH_DEFAULT_DEPTH,
    limit: Optional[int] = None,
    cache_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Shortest call chain source -> ... -> target, bounded."""
    if depth < 1 or depth > PATH_MAX_DEPTH:
        raise EngineError(
            f"depth must be between 1 and {PATH_MAX_DEPTH}")
    cap = PATH_DEFAULT_CAP if limit is None else limit
    if cap < 0:
        raise EngineError("limit must be >= 0")
    started = time.monotonic()
    engine = engine_status(binary, discovered_via, cache_dir)
    # node -> (depth from target, certainty, parent edge to callee)
    visited: Dict[str, Tuple[int, str, Optional[Dict[str, Any]]]] = {
        target: (0, "certain", None)}
    # Distinct shortest symbol chains to the target, per node,
    # counting only edges the expanded BFS has seen: a node's
    # count is the sum over its distinct shortest-depth callee
    # neighbours (duplicate call sites to the same callee add
    # nothing). Callee counts are final before they are summed:
    # a callee's own alternatives surface one level earlier.
    shortest_chains: Dict[str, int] = {target: 1}
    shortest_parents: Dict[str, set] = {target: set()}
    frontier: List[str] = [target]
    skipped_generic: List[str] = []
    skipped_generic_depths: Dict[str, int] = {}
    unknown_caller_sites = 0
    expanded_nodes = 0
    truncated = False
    depth_reached = 0
    found: Optional[str] = source if source == target else None
    endpoint_match = "exact" if found else None
    for level in range(1, depth + 1):
        if found or not frontier:
            break
        expandable = []
        for name in frontier:
            if name != target and _is_generic_expansion_name(name):
                if name not in skipped_generic:
                    skipped_generic.append(name)
                    skipped_generic_depths[name] = visited[name][0]
            else:
                expandable.append(name)
        if not expandable:
            break
        if expanded_nodes + len(expandable) > cap:
            truncated = True
            expandable = expandable[:max(0, cap - expanded_nodes)]
            if not expandable:
                break
        expanded_nodes += len(expandable)
        callers_out = run_batch_query(
            "callers", root, expandable, binary, discovered_via,
            timeout_s, cache_dir, None, graph_miss=False)
        defs_out = run_batch_query(
            "defs", root, expandable, binary, discovered_via,
            timeout_s, cache_dir, None, graph_miss=False)
        grouped_calls = callers_out.get("grouped") or {}
        grouped_defs = defs_out.get("grouped") or {}
        next_frontier: List[str] = []
        for callee_target in expandable:
            defs_count = len({
                (str(h.get("path")), h.get("start"))
                for h in grouped_defs.get(callee_target) or []
                if isinstance(h, dict)
            })
            for row in grouped_calls.get(callee_target) or []:
                if not isinstance(row, dict):
                    continue
                caller = row.get("caller")
                caller_name = caller if isinstance(caller, str) else ""
                if not caller_name or caller_name == "-":
                    unknown_caller_sites += 1
                    continue
                resolution = _edge_resolution(
                    row.get("callee"), callee_target, defs_count)
                parent_certainty = visited[callee_target][1]
                certainty = (
                    "potential"
                    if resolution != "single_definition"
                    or parent_certainty == "potential"
                    else "certain"
                )
                edge = {
                    "from": caller_name,
                    "to": callee_target,
                    "callee": row.get("callee"),
                    "kind": "calls",
                    "resolution": resolution,
                    "target_defs": defs_count,
                    "path": row.get("path"),
                    "line": row.get("line"),
                    "text": str(row.get("text") or "").strip()[:200],
                }
                prior = visited.get(caller_name)
                if prior is not None:
                    if (prior[0] == level
                            and callee_target
                            not in shortest_parents[caller_name]):
                        shortest_parents[caller_name].add(callee_target)
                        shortest_chains[caller_name] += \
                            shortest_chains[callee_target]
                    # Same-depth rediscovery with better certainty:
                    # prefer the certain parent among shortest paths.
                    if (prior[0] == level
                            and prior[1] == "potential"
                            and certainty == "certain"):
                        visited[caller_name] = (level, certainty, edge)
                    continue
                visited[caller_name] = (level, certainty, edge)
                shortest_parents[caller_name] = {callee_target}
                shortest_chains[caller_name] = \
                    shortest_chains[callee_target]
                next_frontier.append(caller_name)
        depth_reached = level
        # Endpoint check after the whole level so a certain
        # same-depth parent for the source wins over a potential one.
        for name in next_frontier:
            if name == source:
                found, endpoint_match = name, "exact"
                break
        if not found:
            # Trailing-name endpoint: among same-base candidates at
            # this depth prefer a certain chain over a potential
            # one (certainty is still forced potential for the
            # trailing match itself) so the displayed edges are
            # the best visible, not the first processed.
            candidates = [
                name for name in next_frontier
                if _callee_base(name) == _callee_base(source)]
            if candidates:
                candidates.sort(
                    key=lambda n: visited[n][1] != "certain")
                found = candidates[0]
                endpoint_match = "trailing_name"
        frontier = next_frontier
        if truncated:
            break
    path_nodes: List[str] = []
    path_edges: List[Dict[str, Any]] = []
    certainty = None
    equal_length_alternatives: Optional[int] = None
    if found:
        if endpoint_match == "trailing_name" and found != source:
            # Every same-base node at the found depth is a visible
            # endpoint candidate; their chains are alternatives.
            total_chains = sum(
                shortest_chains[name] for name in frontier
                if _callee_base(name) == _callee_base(source)
                and visited[name][0] == visited[found][0])
        else:
            total_chains = shortest_chains[found]
        equal_length_alternatives = max(0, total_chains - 1)
    # Formal check 2026-12-22: an unexpanded generic branch
    # shallower than the found chain may hide a shorter path,
    # not only equal-length alternatives.
    # Independent review 2026-12-22: generic at depth found-1
    # can only hide an equal-length alternative; shorter needs
    # depth <= found-2. Not-found with generic skips may hide
    # the path itself.
    generic_may_hide_shorter = bool(
        found and skipped_generic_depths
        and min(skipped_generic_depths.values())
        <= visited[found][0] - 2)
    generic_may_hide_equal = bool(
        found and skipped_generic_depths
        and min(skipped_generic_depths.values())
        == visited[found][0] - 1)
    if found and truncated:
        status = "shortest_found_within_expansion_cap"
    elif generic_may_hide_shorter:
        status = "shortest_found_within_expanded_frontier"
    elif found:
        status = "shortest_found"
    elif truncated:
        status = "not_found_within_expansion_cap"
    elif skipped_generic:
        status = "not_found_within_expanded_frontier"
    else:
        status = "not_found_within_bounds"
    if found:
        node = found
        certainty = visited[node][1]
        if endpoint_match == "trailing_name" and found != source:
            certainty = "potential"
        while node != target:
            edge = visited[node][2]
            path_nodes.append(node)
            if edge is None:
                break
            path_edges.append(edge)
            node = edge["to"]
        path_nodes.append(target)
    counts_by_resolution = {"single_definition": 0, "qualified": 0,
                            "name_only": 0}
    for edge in path_edges:
        counts_by_resolution[edge["resolution"]] += 1
    result: Dict[str, Any] = {
        "source": source,
        "target": target,
        "direction": "caller -> callee (source calls ... target); "
                     "walked backwards from target over --callers",
        "found": bool(found),
        "status": status,
        "equal_length_alternatives": equal_length_alternatives,
        "equal_length_alternatives_note": (
            "distinct equal-length symbol chains visible in the "
            "expanded BFS frontier, excluding the returned chain; "
            "duplicate call sites on one caller->callee pair are "
            "not distinct chains; unexpanded generic/truncated "
            "branches may hide more; longer paths not counted"
            if found else
            "not counted: no path found within the stated bounds"),
        "path": path_nodes,
        "edges": path_edges,
        "path_length": len(path_edges),
        "certainty": certainty,
        "endpoint_match": endpoint_match,
        "depth_requested": depth,
        "depth_reached": depth_reached,
        "cap": cap,
        "expanded_nodes": expanded_nodes,
        "truncated": truncated,
        "counts_by_resolution": counts_by_resolution,
        "resolution_definitions": AFFECTED_RESOLUTION_DEFINITIONS,
        "skipped_generic_expansion": skipped_generic,
        "unknown_caller_sites": unknown_caller_sites,
        "edge_kind_coverage": _edge_kind_coverage(),
        "method": PATH_METHOD,
        "elapsed_ms": round((time.monotonic() - started) * 1000),
    }
    out = envelope("path", root, f"{source} -> {target}", engine, result)
    out["summary"] = {"total": len(path_edges),
                      "shown": len(path_edges)}
    out["authority_note"] = (
        PATH_AUTHORITY
        + ("; " + PATH_TRUNCATED_AUTHORITY if truncated else "")
        + ("; unexpanded generic branches shallower than the "
           "returned chain may hide a shorter path, so shortest "
           "is claimed only within the expanded frontier"
           if generic_may_hide_shorter else "")
        + ("; unexpanded generic branches may hide an "
           "equal-length alternative chain"
           if generic_may_hide_equal else "")
        + " " + AUTHORITY_NOTE)
    if not found:
        out["fallback_hint"] = (
            f"No call path {source} -> {target} within depth "
            f"{depth} and expansion cap {cap}"
            + (" (truncated)" if truncated else "")
            + (f"; generic branches not expanded "
               f"({', '.join(skipped_generic)}) may hide the "
               f"path itself"
               if skipped_generic else "")
            + "; that bounds the search, it does not prove no "
            "relation — method references/callbacks leave no call "
            f"edge; check occurrences with: plw ast callers {target}"
        )
    return out
