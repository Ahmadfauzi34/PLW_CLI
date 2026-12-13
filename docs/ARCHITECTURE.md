# PLW architecture

PLW separates codebase discovery, structural reasoning, runtime evidence, and distribution.

## Runtime layers

```text
target codebase
    ↓
SharedGraph / source inventory
    ↓
domain analyzers
    ├─ topology / impact
    ├─ simplify
    ├─ UI geometry/correspondence
    └─ runtime reproduction
    ↓
bounded evidence / candidate output
```

The analyzers do not gain authority merely because they share a graph.

Examples:

```text
Topology ≠ Geometry
Geometry ≠ Correspondence
Correspondence ≠ Behavior
Candidate ≠ Patch
Runtime reproduction ≠ Root-cause proof
```

## Distribution repository

The runtime source is ordinary tracked source in this repository.

```text
tracked runtime source (core/, codebase/, ..., plw_cli.py)
    ↓
operation-plan preflight + binary-safety checks
    ↓
PyInstaller one-file build
    ↓
standalone binary smoke tests
```

The released executable does not need the source tree at runtime.

## Runtime state

Mutable state and cache must remain outside the analyzed target by default:

```text
PLW_HOME
XDG_STATE_HOME/plw
XDG_CACHE_HOME/plw
~/.local/state/plw
~/.cache/plw
```

## Browser-backed commands

Chromium/Chrome is an external optional runtime dependency. Browser-backed commands must fail closed when execution cannot be established. Chromium is not bundled into the PLW executable.

## Source normalization

Done 2026-12-14 (capsule refactor stages 0–2): the runtime was
normalized from a capsule tarball plus 20 overlay patches into
ordinary browsable Git source, proven byte-for-byte against the
reconstruction before the capsule was deleted. Provenance:
docs/capsule-provenance.md. Binary and validation contracts were
preserved unchanged.
