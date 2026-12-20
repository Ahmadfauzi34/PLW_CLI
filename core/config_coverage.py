"""Config coverage class (B2): build/config file inventory and references.

Config is not code: these files never enter the code graph, never
count in ``files_discovered = analyzed + excluded + failed``, and
are never orphans. They get their own coverage block with its own
invariant::

    config discovered = platform_convention + literal_referenced
                      + unreferenced + excluded_lockfile

Classification is layered, strongest evidence first:

- ``excluded_lockfile``: known lockfiles, counted with the reason
  (``excluded_config``) instead of vanishing.
- ``platform_convention``: files a platform/build tool reads by
  convention — ``package.json``, ``angular.json``, ``.postcssrc*``,
  ``detekt*.yml``, ``gradle.properties``, ``tsconfig*.json``,
  ``.oxlintrc.json``, ``pnpm-workspace.yaml``,
  ``gradle-daemon-jvm.properties``,
  ``gradle/wrapper/gradle-wrapper.properties``,
  ``res/resources.properties``, ``Makefile``, and
  ``.github/workflows/*.yml`` (platform subclass).
  ``referenced_by`` names the platform/build, not an in-repo importer.
  Generic basenames stay path-anchored: ``resources.properties``
  only counts under a ``res/`` directory (the Android resource
  convention) and ``gradle-wrapper.properties`` only under
  ``gradle/wrapper/``; elsewhere they classify honestly.
- ``literal_referenced``: the config's path or basename appears as a
  literal token in code, shell, or another config file
  (config-to-config is included; it is one token index over texts
  already read). Evidence is ``file:line`` with
  ``line_evidence: heuristic_pointer`` — a literal mention, not
  proof the file is loaded. Each hit carries ``match_kind``:
  ``path`` (full or suffix relative path mentioned — stronger) vs
  ``basename_only`` (bare name — weaker, any same-named file could
  be meant); the two are not one evidence class. A generic
  basename (``config.json``, ``settings.yaml``, ``index.json``,
  ``model.json`` and kin — see ``_GENERIC_BASENAME_STEMS``) only
  counts on a ``path`` match: a bare generic name is a role word,
  not an identity, so it never makes a file literal_referenced.
- ``unreferenced_config``: none of the above. Inventory class,
  attention none. The boundary is declared: references from outside
  the repo (CI services, editors, operators, other repos) are not
  visible here, so unreferenced is not a dead-file claim.

The token index storage cap (64 hits per token) can drop eligible
mentions of a common token. A config whose consulted token bucket
dropped hits carries ``bucket_truncated: true`` (totaled in
``bucket_truncated_count``): its ``referenced_by`` may be
incomplete, and an ``unreferenced_config`` so marked may be false
— the possibly-false reading stays visible instead of silent.

Tags (counted separately, not invariant classes): ``test_fixture``
for JSON under test directories, ``generated_like`` for paths with
a ``dist``/``build``/``out`` segment. Ignore dirs match code
discovery, with one declared exception: ``.github/workflows`` is
walked despite the dot-dir prune, because workflow YAML is the
platform subclass this class exists to account for.

A literal reference from a Makefile (or any config) to a shell
script in the graph is returned as ``shell_references`` so the
caller can raise that script from entrypoint candidate to
referenced — closing the B1 limit where a script only CI/Makefile
invokes read unreferenced.
"""

import os
import re
from typing import Any, Dict, List, Optional, Set, Tuple

CONFIG_EXTENSIONS = (".json", ".yaml", ".yml", ".toml", ".properties")
MAKEFILE_NAMES = frozenset({"Makefile", "makefile", "GNUmakefile"})
LOCKFILE_NAMES = frozenset({
    "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "Cargo.lock",
    "poetry.lock", "Pipfile.lock", "composer.lock", "Gemfile.lock",
    "flake.lock", "uv.lock",
})
_TEST_DIR_SEGMENTS = frozenset({
    "test", "tests", "__tests__", "spec", "specs", "fixtures",
    "testdata", "test-data",
})
_GENERATED_SEGMENTS = frozenset({"dist", "build", "out"})
_TOKEN_RE = re.compile(r"[A-Za-z0-9_@./+~-]+")
# Basename stems that name a role, not an identity: a bare mention
# ("config.json", "model.json") can mean any same-named file or a
# placeholder, so generic basenames need a path match to count as
# literal evidence. Exact stem only (app.config.json is specific).
_GENERIC_BASENAME_STEMS = frozenset({
    "app", "application", "base", "common", "config", "configuration",
    "data", "default", "defaults", "env", "environment", "global",
    "index", "local", "main", "manifest", "metadata", "model",
    "options", "preferences", "properties", "setting", "settings",
    "shared",
})
_ITEMS_LIMIT = 500
_REFERENCED_BY_LIMIT = 5
# Token-index storage bounds. The output cap above is applied in
# _literal_hits AFTER the self-exclude, so index storage must not
# let one file's self-mentions fill the bucket before a real
# referrer is seen (review 0.2.60: a/custom.json mentioning itself
# 6 times crowded out src/main.ts and read unreferenced). Per-file
# cap keeps any single file (self above all) to 2 stored hits per
# token; the per-token total cap keeps a common token's bucket
# bounded regardless of corpus size — memory per token is at most
# _TOKEN_HITS_TOTAL_LIMIT (file, line) pairs.
_TOKEN_HITS_PER_FILE_LIMIT = 2
_TOKEN_HITS_TOTAL_LIMIT = 64


def _normalize(path: str) -> str:
    return path.replace(os.sep, "/")


def _is_config_name(filename: str) -> bool:
    return (
        filename.endswith(CONFIG_EXTENSIONS)
        or filename.startswith(".postcssrc")
        or filename in MAKEFILE_NAMES
        or filename in LOCKFILE_NAMES
    )


def _platform_convention(rel: str) -> Optional[Dict[str, str]]:
    """Platform/build convention class for a repo-relative path."""
    base = rel.rsplit("/", 1)[-1]
    if rel.startswith(".github/workflows/") and base.endswith((".yml", ".yaml")):
        return {"subclass": "platform", "referenced_by": "platform:github_actions"}
    if base == "package.json":
        return {"subclass": "build", "referenced_by": "build:npm"}
    if base == "angular.json":
        return {"subclass": "build", "referenced_by": "build:angular"}
    if base == "gradle.properties":
        return {"subclass": "build", "referenced_by": "build:gradle"}
    if base == "gradle-daemon-jvm.properties":
        return {"subclass": "build", "referenced_by": "build:gradle"}
    if rel == "gradle/wrapper/gradle-wrapper.properties" or rel.endswith(
        "/gradle/wrapper/gradle-wrapper.properties"
    ):
        return {"subclass": "build", "referenced_by": "build:gradle"}
    if base == ".oxlintrc.json":
        return {"subclass": "build", "referenced_by": "build:oxlint"}
    if base == "pnpm-workspace.yaml":
        return {"subclass": "build", "referenced_by": "build:pnpm"}
    parts = rel.split("/")
    if base == "resources.properties" and len(parts) >= 2 \
            and parts[-2] == "res":
        return {"subclass": "build", "referenced_by": "build:android"}
    if base.startswith(".postcssrc"):
        return {"subclass": "build", "referenced_by": "build:postcss"}
    if base.startswith("detekt") and base.endswith((".yml", ".yaml")):
        return {"subclass": "build", "referenced_by": "build:detekt"}
    if base.startswith("tsconfig") and base.endswith(".json"):
        return {"subclass": "build", "referenced_by": "build:typescript"}
    if base in MAKEFILE_NAMES:
        return {"subclass": "build", "referenced_by": "build:make"}
    return None


def discover_config_files(
    scan_root: str,
    ignore_dirs: Set[str],
) -> List[str]:
    """Config-class files under scan_root, repo-relative, sorted.

    Same ignore dirs and dot-dir prune as code discovery, except
    ``.github/workflows`` which is walked deliberately.
    """
    found: List[str] = []
    for root, dirs, files in os.walk(scan_root):
        rel_root = _normalize(os.path.relpath(root, scan_root))
        kept = []
        for directory in dirs:
            if directory in ignore_dirs:
                continue
            if directory.startswith("."):
                # Declared exception: .github/workflows only.
                if rel_root == "." and directory == ".github":
                    kept.append(directory)
                elif rel_root == ".github" and directory == "workflows":
                    kept.append(directory)
                continue
            kept.append(directory)
        dirs[:] = sorted(kept)
        for filename in sorted(files):
            if _is_config_name(filename):
                rel = filename if rel_root == "." else f"{rel_root}/{filename}"
                found.append(rel)
    return sorted(found)


def _normalize_token(token: str) -> str:
    """Canonical literal token, keeping path-ness readable.

    ``./config.json`` stays ``./config.json`` (a relative path was
    mentioned, distinct from the bare basename); leading ``../``
    segments and a leading ``/`` drop to the suffix path; a leading
    dot is kept for dotfiles (``.postcssrc.json``); trailing dots
    (sentence punctuation) drop.
    """
    token = token.rstrip(".")
    while token.startswith("../"):
        token = token[3:]
    if token.startswith("/") and not token.startswith("//"):
        token = token.lstrip("/")
    return token


def _candidate_tokens(rels: Set[str]) -> Set[str]:
    """Every normalized token _literal_hits can consult for rels.

    Mirrors the consulted set exactly: ``./rel``, ``rel``, every
    suffix path of rel (with and without ``./``), and the bare
    basename with and without ``./``. Generic basenames are
    included: _literal_hits skips them, but shell references share
    this derivation and a generic shell name still counts there;
    storing a few extra buckets is harmless, missing one is not.
    """
    candidates: Set[str] = set()
    for rel in rels:
        parts = rel.split("/")
        for start in range(len(parts)):
            suffix = "/".join(parts[start:])
            candidates.add(suffix)
            candidates.add("./" + suffix)
    return candidates


def _token_index_with_truncation(
    texts: Dict[str, str],
    candidates: Optional[Set[str]] = None,
) -> Tuple[Dict[str, List[Tuple[str, int]]], Set[str]]:
    """Token index plus the tokens whose bucket dropped hits.

    Storage is bounded per file and per token (see the constants):
    a file mentioning a token on many lines — a config naming
    itself above all — stores at most _TOKEN_HITS_PER_FILE_LIMIT
    hits, so it cannot crowd a later real referrer out of the
    bucket before _literal_hits excludes self and caps output.

    A token is reported truncated only when an otherwise-eligible
    hit (not a duplicate, within the per-file cap) was dropped
    because the per-token total cap was already full. A bucket
    that merely reaches the cap, or a single file exceeding its
    per-file cap, is not truncation: no evidence was lost.
    """
    index: Dict[str, List[Tuple[str, int]]] = {}
    per_file: Dict[str, Dict[str, int]] = {}
    truncated: Set[str] = set()
    # Candidate prefilter (A2, grill 2026-12-20): when the consulted
    # token set is known up front, only those tokens are stored.
    # Every candidate contains its rel's basename, so a line with no
    # candidate basename cannot hold a candidate token and skips
    # findall entirely; within a surviving line, a raw token whose
    # last path segment is no candidate basename skips normalize.
    line_prefilter: Optional[re.Pattern] = None
    candidate_basenames: Set[str] = set()
    if candidates is not None:
        candidate_basenames = {
            token.rsplit("/", 1)[-1] for token in candidates
        }
        if candidate_basenames:
            line_prefilter = re.compile(
                "|".join(
                    re.escape(base)
                    for base in sorted(candidate_basenames)
                )
            )
    for path in sorted(texts):
        for lineno, line in enumerate(texts[path].splitlines(), 1):
            if line_prefilter is not None and not line_prefilter.search(line):
                continue
            for raw in _TOKEN_RE.findall(line):
                if candidates is not None:
                    last = raw.rsplit("/", 1)[-1].rstrip(".")
                    if last not in candidate_basenames:
                        continue
                token = _normalize_token(raw)
                if not token or "/" not in token and "." not in token:
                    continue
                if candidates is not None and token not in candidates:
                    continue
                hits = index.setdefault(token, [])
                counts = per_file.setdefault(token, {})
                if counts.get(path, 0) >= _TOKEN_HITS_PER_FILE_LIMIT:
                    continue
                if (path, lineno) in hits:
                    continue
                if len(hits) >= _TOKEN_HITS_TOTAL_LIMIT:
                    truncated.add(token)
                    continue
                hits.append((path, lineno))
                counts[path] = counts.get(path, 0) + 1
    return index, truncated


def _token_index(
    texts: Dict[str, str],
    candidates: Optional[Set[str]] = None,
) -> Dict[str, List[Tuple[str, int]]]:
    """Path-like literal token -> [(file, line)] over given texts."""
    index, _truncated = _token_index_with_truncation(texts, candidates)
    return index


def _bucket_truncated(rel: str, truncated: Set[str]) -> bool:
    """True when a token _literal_hits consults for rel truncated.

    Mirrors the consulted set exactly: ``./rel``, ``rel``, suffix
    paths of rel, and — for a non-generic basename only — the bare
    name and ``./name``. A generic basename's bare token is never
    consulted (it cannot count), so its truncation does not mark
    the config: no counted evidence was lost.
    """
    if not truncated:
        return False
    base = rel.rsplit("/", 1)[-1]
    consulted = {"./" + rel, rel}
    if not _is_generic_basename(base):
        consulted.add(base)
        consulted.add("./" + base)
    if consulted.intersection(truncated):
        return True
    if "/" in rel:
        for token in truncated:
            suffix = token[2:] if token.startswith("./") else token
            if suffix != rel and suffix != base and "/" in suffix \
                    and rel.endswith("/" + suffix):
                return True
    return False


def _is_generic_basename(base: str) -> bool:
    stem = base.lstrip(".").rsplit(".", 1)[0].lower()
    return stem in _GENERIC_BASENAME_STEMS


def _literal_hits(
    rel: str,
    index: Dict[str, List[Tuple[str, int]]],
    *,
    exclude: Set[str],
) -> List[Dict[str, Any]]:
    """Literal mentions of a path/basename, labeled by match kind.

    ``match_kind: path`` — the full relative path, ``./`` + path, or
    a suffix path (``host/tsconfig.json`` for
    ``android/host/tsconfig.json``) was mentioned.
    ``match_kind: basename_only`` — only the bare name; weaker
    evidence, and for a generic basename it does not count at all.
    A line mentioning both keeps the stronger ``path`` label.
    """
    base = rel.rsplit("/", 1)[-1]
    generic = _is_generic_basename(base)
    best: Dict[Tuple[str, int], str] = {}

    def record(hits: List[Tuple[str, int]], kind: str) -> None:
        for path, lineno in hits:
            if path in exclude:
                continue
            if best.get((path, lineno)) != "path":
                best[(path, lineno)] = kind

    record(index.get("./" + rel, []), "path")
    if "/" in rel:
        record(index.get(rel, []), "path")
        # Suffix-path mentions via token scan of index keys —
        # bounded by distinct tokens.
        for token, hits in index.items():
            suffix = token[2:] if token.startswith("./") else token
            if suffix != rel and suffix != base and "/" in suffix \
                    and rel.endswith("/" + suffix):
                record(hits, "path")
    if not generic:
        record(index.get(base, []), "basename_only")
        # "./specific.yaml" for cfg/specific.yaml: a ./-prefixed bare
        # name is still only a basename mention (for a root file it
        # is ./rel, already recorded as path above and not downgraded).
        record(index.get("./" + base, []), "basename_only")
    out: List[Dict[str, Any]] = []
    for (path, lineno), kind in sorted(best.items()):
        out.append({
            "file": path,
            "line": lineno,
            "line_evidence": "heuristic_pointer",
            "match_kind": kind,
        })
        if len(out) >= _REFERENCED_BY_LIMIT:
            break
    return out


def build_config_coverage(
    scan_root: str,
    ignore_dirs: Set[str],
    code_texts: Dict[str, str],
    shell_rel_paths: Set[str],
) -> Dict[str, Any]:
    """Classify config files; return the coverage.config block.

    ``code_texts`` maps repo-relative code/shell paths to content
    (already read for the graph). Config contents are read here for
    config-to-config literal references — one token index over both,
    declared in the definition. ``shell_rel_paths`` are graph shell
    files; literal references to them from config files (Makefile
    above all) come back as ``shell_references``.
    """
    rel_files = discover_config_files(scan_root, ignore_dirs)

    config_texts: Dict[str, str] = {}
    for rel in rel_files:
        try:
            with open(os.path.join(scan_root, rel), encoding="utf-8",
                      errors="ignore") as handle:
                config_texts[rel] = handle.read()
        except OSError:
            config_texts[rel] = ""

    texts = dict(code_texts)
    texts.update(config_texts)
    index, truncated_tokens = _token_index_with_truncation(
        texts, _candidate_tokens(set(rel_files))
    )

    items: List[Dict[str, Any]] = []
    counts = {
        "platform_convention": 0,
        "literal_referenced": 0,
        "unreferenced": 0,
        "excluded_lockfile": 0,
    }
    test_fixture = 0
    generated_like = 0
    bucket_truncated_count = 0
    for rel in rel_files:
        base = rel.rsplit("/", 1)[-1]
        segments = rel.split("/")[:-1]
        tags: List[str] = []
        if base.endswith(".json") and _TEST_DIR_SEGMENTS.intersection(segments):
            tags.append("test_fixture")
            test_fixture += 1
        if _GENERATED_SEGMENTS.intersection(segments):
            tags.append("generated_like")
            generated_like += 1
        item: Dict[str, Any] = {"file": rel}
        if tags:
            item["tags"] = tags
        if base in LOCKFILE_NAMES:
            item["class"] = "excluded_lockfile"
            item["reason"] = "excluded_config:lockfile"
            counts["excluded_lockfile"] += 1
        else:
            platform = _platform_convention(rel)
            if platform:
                item["class"] = "platform_convention"
                item["subclass"] = platform["subclass"]
                item["referenced_by"] = platform["referenced_by"]
                counts["platform_convention"] += 1
            else:
                hits = _literal_hits(rel, index, exclude={rel})
                if hits:
                    item["class"] = "literal_referenced"
                    item["referenced_by"] = hits
                    counts["literal_referenced"] += 1
                else:
                    item["class"] = "unreferenced_config"
                    counts["unreferenced"] += 1
                if _bucket_truncated(rel, truncated_tokens):
                    # Evidence search hit the storage cap: the
                    # referenced_by list may be incomplete, and an
                    # unreferenced reading may be false. Mark it
                    # rather than letting the cap decide silently.
                    item["bucket_truncated"] = True
                    bucket_truncated_count += 1
        items.append(item)

    # Makefile/config literal references to graph shell scripts:
    # raises a shell entrypoint candidate to referenced (B1 limit).
    shell_references: Dict[str, List[Dict[str, Any]]] = {}
    config_index = _token_index(
        config_texts, _candidate_tokens(set(shell_rel_paths))
    )
    for rel in sorted(shell_rel_paths):
        hits = _literal_hits(rel, config_index, exclude=set())
        if hits:
            shell_references[rel] = hits

    discovered = len(rel_files)
    return {
        "definition": (
            "config files (.json/.yaml/.yml/.toml/.properties, "
            ".postcssrc*, Makefile, .github/workflows/*.yml) are not "
            "code: outside the "
            "files_discovered invariant, never graph nodes, never "
            "orphans. Own invariant: discovered = "
            "platform_convention + literal_referenced + "
            "unreferenced + excluded_lockfile. platform_convention "
            "is read by a platform/build tool by convention "
            "(package.json, angular.json, .postcssrc*, detekt*.yml, "
            "gradle.properties, gradle-daemon-jvm.properties, "
            "gradle/wrapper/gradle-wrapper.properties, "
            "res/resources.properties, .oxlintrc.json, "
            "pnpm-workspace.yaml, tsconfig*.json, Makefile, "
            "workflow YAML; resources.properties only counts "
            "under res/ and gradle-wrapper.properties only under "
            "gradle/wrapper/); literal_referenced means the "
            "path/basename "
            "appears as a literal token in code, shell, or another "
            "config file (config-to-config included; file:line is "
            "a heuristic pointer, not proof of loading; each hit "
            "is labeled match_kind path — full/suffix relative "
            "path mentioned, stronger — or basename_only — bare "
            "name, weaker; a generic basename such as config.json, "
            "settings.yaml, index.json, or model.json only counts "
            "on a path match, a bare generic name never makes a "
            "file literal_referenced; self-mentions never count "
            "and cannot crowd out a real referrer — the token "
            "index stores at most 2 hits per file per token and "
            "64 hits per token, and referenced_by is capped at 5 "
            "only after self is excluded; a config whose consulted "
            "token bucket dropped hits at the 64 cap carries "
            "bucket_truncated: true, totaled in "
            "bucket_truncated_count — its referenced_by may be "
            "incomplete and an unreferenced_config so marked may "
            "be false); "
            "unreferenced_config has neither — references from "
            "outside the repo (CI services, editors, operators) "
            "are not visible, so it is inventory at attention "
            "none, not a dead-file claim. Lockfiles are excluded "
            "with reason excluded_config:lockfile. test_fixture "
            "(JSON under test dirs) and generated_like "
            "(dist/build/out segment) are tags counted separately, "
            "not invariant classes. Ignore dirs match code "
            "discovery except .github/workflows, walked "
            "deliberately."
        ),
        "discovered": discovered,
        "invariant_holds": discovered == (
            counts["platform_convention"]
            + counts["literal_referenced"]
            + counts["unreferenced"]
            + counts["excluded_lockfile"]
        ),
        "platform_convention": counts["platform_convention"],
        "literal_referenced": counts["literal_referenced"],
        "unreferenced": counts["unreferenced"],
        "excluded_lockfile": counts["excluded_lockfile"],
        "excluded_config": counts["excluded_lockfile"],
        "test_fixture": test_fixture,
        "generated_like": generated_like,
        "bucket_truncated_count": bucket_truncated_count,
        "items": items[:_ITEMS_LIMIT],
        "items_returned": min(len(items), _ITEMS_LIMIT),
        "items_truncated": len(items) > _ITEMS_LIMIT,
        "shell_references": shell_references,
    }
