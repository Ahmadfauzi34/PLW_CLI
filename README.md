# PLW — Proof Lattice Workbench

PLW is a standalone codebase reference-machine and agent tooling CLI. It is designed to analyze a target repository without copying the PLW source tree into that repository.

Current binary target: **Linux x86_64**.

## Install

Download either the combined dual-binary bundle or individual release assets:

- `plw-bundle-linux-x86_64.tar.gz` (recommended: contains executable `plw` + `codesearch-go`)
- `plw-bundle-linux-x86_64.tar.gz.sha256`
- `plw-linux-x86_64`
- `plw-linux-x86_64.sha256`
- `codesearch-go-linux-x86_64` (paired tree-sitter engine binary)
- `codesearch-go-linux-x86_64.sha256`

Verify and install in one step using the bundle:

```bash
sha256sum --check plw-bundle-linux-x86_64.tar.gz.sha256
sudo tar -xzf plw-bundle-linux-x86_64.tar.gz -C /usr/local/bin
```

Or install the individual binaries:

```bash
sha256sum --check plw-linux-x86_64.sha256
sha256sum --check codesearch-go-linux-x86_64.sha256
chmod +x plw-linux-x86_64 codesearch-go-linux-x86_64
sudo install plw-linux-x86_64 /usr/local/bin/plw
sudo install codesearch-go-linux-x86_64 /usr/local/bin/codesearch-go
```

Check the embedded version and the portable interface:

```bash
plw --version
plw doctor /path/to/project --json
```

In `doctor`, `ready` means the portable interface and target root are usable.
Check `readiness.stable_target_topology_ready` separately: stable source topology
currently covers `.ts`, `.tsx`, `.js`, and `.jsx`. `readiness.action_readiness`
is `NOT_ASSESSED`; doctor does not authorize an action.

For `plw work`, `work_status: "ready"` means only that its bounded reference
pack is ready. Read `readiness.action` and `readiness.task_postcondition` before
interpreting any task status. `plw version --json` returns the version without
requiring a target repository.

Start with `plw doctor [root]`; then branch by question — map questions go to `plw topology`/`plw ast`, code-change tasks go to `plw agent orient --task TASK`.

```bash
plw doctor /path/to/project --json
plw topology /path/to/project --json          # map question
plw agent orient /path/to/project \
  --task "describe the change or investigation" \
  --json                                      # code-change task
```

The binary is self-describing. It can enumerate capability contracts and read the exact embedded skill handoff without a neighboring PLW source or skill directory:

```bash
plw capability list --json
plw capability describe topology --json
plw skill list --json
plw skill show topology --json
```

Direct expert commands remain available:

```bash
plw topology /path/to/project --json
plw impact src/example.ts /path/to/project --json
plw simplify /path/to/project --json
plw candidate select "task with a candidate symbol or structural constraints" /path/to/project --json
plw candidate capability-match "task with a candidate symbol or structural constraints" /path/to/project --json
```

Candidate selection and internal candidate-capability matching are read-only
provenance surfaces. They do not grant authorization or execution authority,
and the bounded mutation capability remains outside public capability discovery.
See [docs/CANDIDATE_SELECTION_PROVENANCE.md](docs/CANDIDATE_SELECTION_PROVENANCE.md).

Portable-agent commands are discovery/orientation surfaces only. They do not grant runtime execution, source mutation, external-repository mutation, or truth authority.

## What PLW provides

PLW currently exposes several bounded analysis surfaces:

- **Topology / impact** — codebase structure, dependencies, entrypoints, boundaries, consumers.
- **Simplification** — mechanically witnessed simplification candidates; never automatic source mutation.
- **UI mapping** — rendered geometry, overlap, clipping, viewport and ownership mapping.
- **UI bug analysis** — cross-domain diagnosis from rendered symptom to bounded structural candidates.
- **Browserless Angular UI discovery** — `plw ui static "Sign in" /path/to/app --json`
  finds template controls, component owners and declared styles from exact source;
  it reports ambiguous matches and missing runtime geometry explicitly.
  `plw agent orient /path/to/app --task "Sign in navigation link" --json`
  includes a bounded `ui_source_handoff`; narrow ambiguous declarations with
  `--ui-selector` and pass a verified component hint to `plw work --target`.
- **Runtime reproduction** — Chromium/CDP exact-scenario reproduction.
- **Causal isolation / bounded fix verification** — counterfactual support and post-fix recapture without equating symptom removal with global proof.

Authority boundaries are strict and live in one home: see
[AGENTS.md](AGENTS.md) (candidate ≠ patch, topology ≠ causality,
orientation ≠ execution authority, and the rest).

## Codesearch engine (tree-sitter)

PLW analysis of Go, Rust, Python, JavaScript, and TypeScript uses an
external tree-sitter engine binary, `codesearch-go`. It is **paired
with the PLW binary, never bundled inside it**: the agent harness
supplies it, and PLW discovers it via an explicit path,
`CODESEARCH_BIN`, or `PATH`.

```bash
plw ast defs /path/to/project Greet --json
plw ast callers /path/to/project Greet --json
plw ast related /path/to/project Greet --json
plw ast search /path/to/project "Greet" --json
plw ast index /path/to/project status --json
plw ast doctor /path/to/project --json
plw doctor /path/to/project --json
```

What the engine adds:

- **Definitions, callers, relations, search** — AST-verified
  definitions plus name-based call/relation rows across Go, Rust,
  Python, JS, TS, TSX, and JSX (`plw ast`).
- **Topology symbol layer** — `plw topology` gains AST-verified
  definition nodes and name-based lead edges, kept apart from the
  import graph; without the engine the output is identical plus an
  explicit unavailable block.
- **Batch queries** — comma-separated `--callers`/`--related` names
  and multi-query `--defs-only` in one scan.
- **Index under PLW control** — the engine's search index lives under
  PLW's cache root (`plw ast index status|warm|clean`); `plw doctor`
  reports where it lives.
- **Digest pin** — the engine binary is accepted only when its SHA-256
  matches a pinned digest (reproducible `codesearch-go/build.sh`
  output, plus the v0.2.5 release asset). Anything else is refused
  unless `CODESEARCH_ALLOW_UNPINNED=1` is set explicitly, which is
  recorded as `pinned: false`.

Engine rows are leads, not proof: `--callers`/`--related` match on
the trailing identifier, not on types. Read the cited file before
treating a call or relation as proven. See
[docs/CODESEARCH_ENGINE.md](docs/CODESEARCH_ENGINE.md) and the
machine-checked contract in
[codesearch-go/ENGINE_CONTRACT.md](codesearch-go/ENGINE_CONTRACT.md).

## TypeScript / JavaScript simplification

The current JS-family frontend is **`js_structural_v2`**, shared across:

```text
.ts
.tsx
.js
.jsx
```

It currently provides seven conservative rule families:

1. try/catch identical terminal return;
2. terminal literal temporary;
3. direct forwarding wrapper;
4. exact function-body duplication;
5. redundant `else` after a terminal branch;
6. boolean guard return;
7. terminal expression temporary.

Example:

```bash
plw simplify ./frontend --json
```

Expected frontend metadata:

```text
semantic_frontend = python_ast+js_structural_v2
ts_js_rule_count  = 7
```

See [docs/SIMPLIFY_JS_TS.md](docs/SIMPLIFY_JS_TS.md) for rule boundaries and deferred cases.

## Browser-backed commands

Static topology, impact, simplification, UI snapshot mapping and geometry analysis do not require an embedded browser.

Commands that execute rendered scenarios use an externally installed Chromium/Chrome executable. Chromium is intentionally **not bundled** in the PLW binary.

## Runtime state

PLW must not intentionally place mutable state in the analyzed target repository.

Runtime state/cache resolve through PLW/XDG locations such as:

```text
PLW_HOME
XDG_STATE_HOME/plw
XDG_CACHE_HOME/plw
~/.local/state/plw
~/.cache/plw
```

## Repository layout

```text
.github/workflows/      CI / binary release
docs/                   user + architecture documentation
core/ codebase/ fullstack/ memory/ ui/ bridge/ context/ skills/
                        tracked runtime source (plw_cli.py at root)
codesearch-go/          tree-sitter engine source (paired binary)
scripts/                build, safety and standalone smoke checks
VERSION                 next development version
```

The runtime source is ordinary tracked source; CI builds the single executable directly from it. Released users receive that executable; target repositories do not need the source tree. (Until 2026-12 the source was reconstructed from a capsule tarball plus overlay patches — see docs/capsule-provenance.md.)

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [BINARY_DISTRIBUTION.md](BINARY_DISTRIBUTION.md).

## CI release contract

A release binary must pass from the **built executable**, not only from Python source:

1. operation-plan preflight on the tracked source;
2. binary-safety guard;
3. source smoke;
4. one-file binary build;
5. standalone topology/impact smoke;
6. standalone portable-agent smoke;
7. standalone JS/TS/TSX/JSX simplification smoke;
8. standalone UI static analysis;
9. argv round-trip and dirty Git-visible byte binding from the built binary;
10. required Chromium/CDP proof from a separate job;
11. pinned Vite target-first agent flow consuming the same binary artifact;
12. target-repository pollution checks;
13. SHA-256 verification before release publication;
14. paired codesearch engine smoke (defs/callers/related/search,
    orient dynamic context, topology layer, batch, index state, and
    the schema + digest-pin contract check) from the exact release
    artifacts.

Pull requests produce temporary Actions artifacts. On `main`, a final semantic version in `VERSION` publishes exactly one validated GitHub Release from the same CI run; `*-dev` versions do not publish. Tag-triggered release remains available as a fallback.

## Project policies

- [Contributing](CONTRIBUTING.md)
- [Security](SECURITY.md)
- [Support](SUPPORT.md)
- [Changelog](CHANGELOG.md)

A repository license has not been selected by this governance change; licensing should be decided explicitly by the repository owner rather than inferred from distribution or source visibility.
