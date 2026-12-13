#!/usr/bin/env python3
"""Tree-identity oracle for the PLW runtime source tree.

Stage 0 of the capsule refactor (see CHANGELOG): the runtime source
historically existed only as a capsule tarball plus stacked overlay
patches, reconstructed by scripts/unpack_runtime_source.sh. This
script records the identity of the reconstructed tree -- path, type,
mode, and content digest for every file -- so the tracked source
(stage 1) can be proven byte-identical to the unpack result, and any
later drift fails loudly instead of silently.

Definition of the runtime tree (explicit allowlist, not "everything
in the checkout"): the directories and root files below. Build
artifacts are outside the definition: __pycache__/ directories and
*.pyc/*.pyo files produced by py_compile during unpack are excluded,
as are timestamps (not part of source identity). Modes are normalized
to the executable bit (0644 vs 0755): overlay-created files take their
permission bits from the unpacking process umask, and git stores only
the executable bit, so exact bits are environment noise, not identity.
Everything else
under the allowlist counts, including non-Python files (skills/*.md)
and empty files.

Usage:
    python3 scripts/runtime_tree_manifest.py generate [--root DIR] [--out FILE]
    python3 scripts/runtime_tree_manifest.py verify   [--root DIR] [--manifest FILE]

generate writes the manifest JSON (default: stdout). verify compares
the tree at --root against a committed fixture manifest (default:
runtime_source/MANIFEST.json) and exits 1 listing every missing,
extra, changed, or mode/type-changed entry; exit 0 means the tree is
identical to the fixture. The fixture header records provenance
(capsule digest, ordered overlay list with patch digests, format
version); verify compares entries only, because a changed capsule or
overlay necessarily changes the reconstructed entries it must match.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path

FORMAT_VERSION = 1

RUNTIME_DIRS = (
    "core",
    "codebase",
    "fullstack",
    "memory",
    "ui",
    "bridge",
    "context",
    "skills",
)
RUNTIME_ROOT_FILES = (
    "plw_cli.py",
    "agent_tool.py",
    "hott_kernel.py",
    "language_semantics.py",
)

EXCLUDED_DIR_NAMES = frozenset({"__pycache__"})
EXCLUDED_SUFFIXES = (".pyc", ".pyo")

DEFAULT_MANIFEST = "runtime_source/MANIFEST.json"
CAPSULE_PATH = "runtime_source/plw-runtime-src.tar.gz"
APPLY_SCRIPT = "scripts/apply_runtime_overlays.sh"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _entry(root: Path, path: Path) -> dict:
    rel = path.relative_to(root).as_posix()
    info = path.lstat()
    mode = "0755" if info.st_mode & 0o111 else "0644"
    if stat.S_ISLNK(info.st_mode):
        target = os.readlink(path)
        return {
            "path": rel,
            "type": "symlink",
            "mode": mode,
            "link_target": target,
            "sha256": hashlib.sha256(target.encode("utf-8")).hexdigest(),
        }
    return {
        "path": rel,
        "type": "file",
        "mode": mode,
        "sha256": _sha256_file(path),
    }


def collect_entries(
    root: Path,
    dirs: tuple[str, ...] = RUNTIME_DIRS,
    root_files: tuple[str, ...] = RUNTIME_ROOT_FILES,
) -> list[dict]:
    """Identity entries for every file in the runtime tree at root."""
    root = root.resolve()
    entries: list[dict] = []
    for name in root_files:
        path = root / name
        if path.is_symlink() or path.is_file():
            entries.append(_entry(root, path))
    for name in dirs:
        base = root / name
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(
                d for d in dirnames if d not in EXCLUDED_DIR_NAMES
            )
            # Symlinked directories are entries, not traversal targets.
            for dirname in list(dirnames):
                if (Path(dirpath) / dirname).is_symlink():
                    entries.append(_entry(root, Path(dirpath) / dirname))
                    dirnames.remove(dirname)
            for filename in sorted(filenames):
                if filename.endswith(EXCLUDED_SUFFIXES):
                    continue
                entries.append(_entry(root, Path(dirpath) / filename))
    entries.sort(key=lambda entry: entry["path"])
    return entries


def provenance(root: Path) -> dict:
    """Where the reconstructed tree came from, recorded in the header."""
    capsule = root / CAPSULE_PATH
    overlays = []
    apply_script = root / APPLY_SCRIPT
    if apply_script.is_file():
        names = re.findall(
            r'^apply_reviewable_overlay "([^"]+)"',
            apply_script.read_text(encoding="utf-8"),
            flags=re.MULTILINE,
        )
        for name in names:
            patch = root / "runtime_overlay" / name / "change.patch"
            overlays.append(
                {
                    "name": name,
                    "patch_sha256": _sha256_file(patch) if patch.is_file() else None,
                }
            )
    return {
        "capsule": CAPSULE_PATH,
        "capsule_sha256": _sha256_file(capsule) if capsule.is_file() else None,
        "overlays": overlays,
    }


def build_manifest(root: Path) -> dict:
    entries = collect_entries(root)
    return {
        "format_version": FORMAT_VERSION,
        "definition": {
            "dirs": list(RUNTIME_DIRS),
            "root_files": list(RUNTIME_ROOT_FILES),
            "excluded_dir_names": sorted(EXCLUDED_DIR_NAMES),
            "excluded_suffixes": list(EXCLUDED_SUFFIXES),
        },
        "provenance": provenance(root),
        "file_count": len(entries),
        "entries": entries,
    }


def compare_entries(expected: list[dict], actual: list[dict]) -> list[str]:
    """Human-readable differences; empty list means identical trees."""
    problems: list[str] = []
    expected_by_path = {entry["path"]: entry for entry in expected}
    actual_by_path = {entry["path"]: entry for entry in actual}
    for path in sorted(expected_by_path.keys() - actual_by_path.keys()):
        problems.append(f"missing: {path}")
    for path in sorted(actual_by_path.keys() - expected_by_path.keys()):
        problems.append(f"extra: {path}")
    for path in sorted(expected_by_path.keys() & actual_by_path.keys()):
        want, got = expected_by_path[path], actual_by_path[path]
        if want["type"] != got["type"]:
            problems.append(
                f"type changed: {path} ({want['type']} -> {got['type']})"
            )
        elif want["sha256"] != got["sha256"]:
            problems.append(f"content changed: {path}")
        if want["mode"] != got["mode"]:
            problems.append(
                f"mode changed: {path} ({want['mode']} -> {got['mode']})"
            )
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate", help="write manifest JSON for a tree")
    gen.add_argument("--root", default=".")
    gen.add_argument("--out", default=None, help="output file (default stdout)")
    ver = sub.add_parser("verify", help="compare a tree against a fixture")
    ver.add_argument("--root", default=".")
    ver.add_argument("--manifest", default=DEFAULT_MANIFEST)
    args = parser.parse_args(argv)

    root = Path(args.root)
    if args.command == "generate":
        text = json.dumps(build_manifest(root), indent=1, sort_keys=True) + "\n"
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
            print(f"RUNTIME_TREE_MANIFEST: wrote {args.out}")
        else:
            sys.stdout.write(text)
        return 0

    manifest_path = Path(args.manifest)
    if not manifest_path.is_absolute():
        manifest_path = root / manifest_path
    fixture = json.loads(manifest_path.read_text(encoding="utf-8"))
    if fixture.get("format_version") != FORMAT_VERSION:
        print(
            f"RUNTIME_TREE_MANIFEST: FAIL unsupported format_version "
            f"{fixture.get('format_version')!r} (expected {FORMAT_VERSION})",
            file=sys.stderr,
        )
        return 1
    problems = compare_entries(fixture["entries"], collect_entries(root))
    if problems:
        print(
            f"RUNTIME_TREE_MANIFEST: FAIL {len(problems)} difference(s) "
            f"vs {args.manifest}",
            file=sys.stderr,
        )
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    print(
        f"RUNTIME_TREE_MANIFEST: PASS {fixture['file_count']} files "
        f"identical to {args.manifest}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
