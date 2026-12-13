# PLW agent entrypoint

PLW is a standalone codebase reference machine for software agents.

For an unfamiliar target repository, do not begin by guessing a PLW command from task wording. Use the target-first entrypoint:

```bash
plw doctor /path/to/repo
plw agent orient /path/to/repo --task "<task>" --json
```

In doctor output, `ready` covers the portable interface and target root;
`readiness.stable_target_topology_ready` is a separate source support check.
In `plw work`, `work_status: ready` describes the reference pack only. The
`readiness.action` and `readiness.task_postcondition` fields must be read before
any action or outcome claim. `plw --version` reports the embedded build version.

The orientation order is:

```text
target topology
→ target resolution
→ evidence-need derivation
→ capability candidates
→ exact skill handoff
```

When a capability is justified, inspect its contract and embedded skill directly from the binary:

```bash
plw capability describe <command> --json
plw skill show <command> --json
```

For an Angular UI question without a browser snapshot, use `plw ui static
"<visible text or control>" /path/to/repo --json`. A source match establishes
only a template declaration; inspect `decision`, `unresolved_templates`, and
`authority` before claiming an element rendered or a layout issue exists.
`plw capability describe ui-static --json` and `plw skill show ui-static --json`
expose its self-contained contract.
`plw agent orient` also emits `ui_source_handoff` when an Angular component is
present. An ambiguous match has no target hint; narrow it with
`--ui-selector <grounded-selector>`, inspect `next_ui_static_argv`, then pass the
verified `source_target_hint.component_file` explicitly to `plw work`. The
handoff is a source declaration hint and does not change graph target resolution.

Authority boundaries are strict:

```text
candidate ≠ patch
topology ≠ causality
geometry ≠ behavior
runtime reproduction ≠ root-cause proof
orientation ≠ execution authority
```

Portable-agent discovery commands are read-only with respect to target source. Any effectful validation or mutation path has its own explicit authorization and proof boundaries.

## Runtime source authority

The runtime source (`core/`, `codebase/`, `fullstack/`, `memory/`,
`ui/`, `bridge/`, `context/`, `skills/`, `plw_cli.py`, `agent_tool.py`,
`hott_kernel.py`, `language_semantics.py`) is ordinary tracked source
and the only source of truth. Changes are direct edits with tests in
normal commits; CI builds and smokes the binary from this source
(`scripts/check_operation_plan_preflight.py` runs before the build).
There is no capsule or overlay mechanism anymore (removed in capsule
refactor stage 2, 2026-12-14; provenance in
`docs/capsule-provenance.md`).
