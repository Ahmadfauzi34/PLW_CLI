"""Top-level help text for the PLW CLI entrypoint."""

PLW_CLI_HELP_TEXT = """PLW — Proof Logic Working & HoTT Kernel CLI
Usage:
  Start here — new to PLW? Read top to bottom, then run:
    plw doctor [root]                     -> readiness check
    plw topology [root]                   -> map of the codebase
    plw ast <defs|callers|related|search> [root] [query]  -> where things are defined / who calls them
    plw agent orient [root] --task TASK   -> task entrypoint (orientation only, no execution)
  Task pipeline, in order — each step reads the previous step's receipt:
    orient -> resolve-target -> evidence-needs -> capability-match -> candidate select
    (semantic route is the predictive side-branch: use it when a name stays opaque after topology.)
  Receipts: every stage issues a receipt and names the next stage — pass it with --receipt <json|@file> to the next stage; a stage checks task, stage order and root, and refuses a mismatched receipt. Entry stages (orient, work) take no receipt.
  Namespace aliases (same commands, grouped names; canonical names unchanged):
    plw lease validation|execution — validation-lease / action-lease
    plw proof obligations|postcondition — validation-coverage / postcondition-proof
    plw ledger lineage|accountability|chain|memory|model|reconcile — lineage / accountability / accountability-chain / transition-memory / transition-model / reconcile-outcomes
  Argument order: write the query/target first, root second (e.g. plw context <query> [root]).
    Every command that takes [root] also accepts --root DIR; the flag wins over the positional.
    plw ast is the exception: two positionals are root-first (root, then query); one positional is the query unless it names a directory; --root DIR is always explicit.

1. Orientation & fast mapping
  plw doctor [root] [--json]
      -> Verifies standalone binary/embedded skill readiness; Chromium is optional for static capabilities
  plw ast <defs|callers|related|search|doctor> [root] [query] [--root DIR] [--binary PATH] [--timeout N] [--limit N] [--json]
      -> Tree-sitter structural queries via the codesearch-go engine (external binary, fail-closed); two positionals are always root-first, a single positional is the query unless it names a directory, and --root DIR is explicit; callers are name-based leads, not proof
  plw agent orient [root] --task TASK [--target file] [--goal GOAL] [--depth DEPTH] [--frame-only] [--full-engine] [--full-engine-edges] [--json]
      -> Official target-first agent entrypoint; orientation only, no runtime/source mutation authority
  plw chain <task> [root] [--target file] [--with-candidates] [--goal GOAL] [--depth DEPTH] [--frame-only] [--json]
      -> Single-process task pipeline (orient -> resolve-target -> evidence-needs -> capability-match) with HMAC receipt chaining
  plw capability list [--json]
  plw capability describe <command> [--json]
      -> Self-describing semantic capability registry embedded in the executable
  plw skill list [--json]
  plw skill show <command-or-skill-path> [--json]
      -> Lists or reads exact version-aligned embedded skill contracts
  plw topology [root] [--top N] [--cache-mode auto|refresh|off] [--compact|--no-engine] [--full-edges] [--full-engine] [--full-engine-edges] [--json]
      -> First-contact target-codebase map: file→import→file graph, hubs, entrypoints/tests, SCCs, unresolved/external imports
  plw mermaid [root] [--depth 1|2|3|4] [--focus PATH] [--direction LR|TD] [--max-nodes N] [--include-tests] [--out FILE] [--json]
      -> Multi-depth Mermaid architecture & dependency graph (L1 subsystems, L2 modules, L3 hubs/cycles, L4 file symbols+blast radius) with progressive zoom hints
  plw cycle-break [root] [--target FILE] [--output full|summary] [--json]
      -> Prescriptive cycle-break advisories and Feedback Arc Set cut plan for circular dependencies
  plw resolve-target <task> [root] [--target file] [--top N] [--neighbors N] [--json]
      -> Grounds task to graph nodes; ambiguity/unresolved blocks specialized routing
  plw evidence-needs <task> [root] [--target file] [--json]
      -> Derives known/unknown/technical evidence requirements from grounded target; selects no capability
      -> Resolves task-relevant graph nodes and structural neighborhoods; text similarity never proves ownership
  plw capability-match <task> [root] [--target file] [--json]
      -> Matches machine-readable evidence classes to capability contracts; projects candidates but executes nothing
  plw operation-plan resolve <plan.json|-> [--json]
      -> Resolves one declarative plan against public operation contracts; compiles reference argv but executes nothing
  plw candidate select <task> [root] [--json]
      -> Binds task selection to a complete simplification candidate-set snapshot; unresolved evidence stays ambiguous
  plw candidate capability-match <task> [root] [--json]
      -> Selects and matches source facts to an internal contract in one snapshot; no authorization or execution
  plw work <task> [root] [--target file] [--goal GOAL] [--depth DEPTH] [--frame-only] [--full-engine] [--full-engine-edges]
      -> Task work on the same graph; returns target_orientation + target_resolution before specialized capability semantics
  plw semantic describe <command> [--json]
  plw semantic route <task> [--goal GOAL] [--json]
      -> Read-only predictive semantics: canonical technical anchors, information gain, and exact skill handoff
  plw context <query> [root] [--target file] [--budget N] [--detail outline|source] [--output prompt|summary|full] [--cache-mode MODE] [--json]
      -> Generates budget-bounded prompt context with Kan Extension imputation
  plw transitions <query> [root] [--target file] [--budget N] [--lineage sha256:id] [--json]
      -> Compiles valid proof-gap transitions; never executes them
  plw kan <file_or_query> [root] [--mode lan|ran|both] [--cache-mode MODE] [--json]
      -> Imputes expected imports, callers, and conventions for new/isolated files

2. Analysis, quality & context
  plw check [root] [--analyzers a,b] [--limit N] [--all] [--compact] [--json] [--fail-on-policy] [--baseline check.json]
      -> Structural observation map (topo.* + hott.* by default; --include-perf opts into coding-pattern heuristics); no built-in severity or verdict — verdicts only from project policy_rules in .plw/calibration.json; --fail-on-policy exits 2 on a fail verdict; --baseline raises new observations to strong attention. Stale suppressions for analyzers that did not run (opt-in perf.* by default) are not judged here: they surface only via plw calibrate status (file level) or a run that actually executes the analyzer (--include-perf)
  plw calibrate <status|init|add|remove|prune|suggest> [root] [--kind K] [--pattern PAT] [--reason TEXT] [--dry-run] [--json] [--fail-on-stale]
      -> Project-scoped recursive minor calibration (.plw/calibration.json: entrypoints, test helpers, aliases, ignore_dirs, bounded suppressions); --fail-on-stale (status only) exits 2 when any rule matches zero source files. This is also where stale perf.* suppressions surface at file level, since default plw check does not run perf.* and never judges their staleness; match-level staleness needs plw check --include-perf
  plw steer [root] [--json]
      -> Cross-domain architectural steering guidance
  plw simplify [root] [--reference stable-root] [--json]
      -> Structural simplification candidates (duplicate bodies, forwarding wrappers, redundant branches); read-only candidate generation, never a patch
  plw brief <file> [root] [--output full|summary] [--json]
      -> Brief profile of a single file
  plw impact <file> [root] [--output full|summary] [--json]
      -> Downstream impact analysis
  plw outline <file> [root] [--json]
      -> File symbols and exports outline
  plw compact-output [--command CMD] [--kind KIND] [--budget N] [--lineage sha256:id] [--json]
      -> Conservatively compacts stdin from Linux commands; never executes them
  plw recover-output <sha256:id>
      -> Restores exact raw command output from the content-addressed recovery store
  plw attest-runtime <sha256:output-id> --exit-code N --command CMD --claim runtime_test_result|runtime_behavior [--root .] [--target file]
      -> Binds exact runtime output to a truth scope + graph snapshot; never executes the command
  plw output-telemetry [--json]
      -> Summarizes recovery/repeat/over-budget behavior; never auto-mutates policy
  plw transition-memory [--json]
      -> Shows project-scoped transition outcome experience; never truth evidence
  plw transition-model [--state-class sha256:...] [--json]
  plw q-values [--state-class sha256:...] [--json]

3. UI & framework
  plw angular-anchors [root] [--file FILE] [--selector SELECTOR] [--no-resources] [--json]
  plw ui static <query> [root] [--selector SELECTOR] [--max-candidates N] [--json]
  plw ui map <snapshot.json> [root] [--min-gap PX] [--json]
  plw ui inspect <snapshot.json> <ui-id> [root] [--json]
  plw ui scenarios <snapshot1.json> <snapshot2.json> [...] [--root ROOT] [--json]
  plw ui diff <baseline.json> <candidate.json> [--root ROOT] [--baseline-root ROOT] [--json]
  plw ui hunt <candidate.json> [--baseline baseline.json] [--root ROOT] [--runtime-reference FILE] [--json]
  plw ui diagnose <candidate.json> [--baseline baseline.json] [--root ROOT] [--runtime-reference FILE] [--json]
  plw ui reproduce <diagnosis.json> --root ROOT (--url URL | --html-file FILE) [--candidate-id ID] [--setup-js FILE] [--out FILE] [--json]
  plw ui capture-script [root] --revision REV
  plw ui-reference <snapshot.json> [root] [--no-resources] [--json]
  plw runtime-ui-reference <lease-id> <snapshot.json> [root] [--store-dir DIR] [--no-resources] [--json]
      -> Binds one UI reference to verified capture provenance without executing runtime
  plw geometric-impact <snapshot.json> [root] [--focus UI_ID] [--constraints query.json] [--proximity PX] [--lease-id ID --store-dir DIR] [--no-resources] [--json]
      -> Evaluates explicit geometric constraints and projects selected UI owners to bounded topology impact; read-only

4. Governance, lease & proof (advanced)
  Stage order — each stage reads the previous stage's receipt; never skip a stage:
    relevance -> execution lease -> execution attempt -> adapter dispatch -> geometric impact -> scenario evidence -> proof coverage -> validation-request -> validation-authorization -> validation-lease -> execution-backed coverage -> postcondition -> fullstack
  plw validation-plan <snapshot.json> [root] [--scenario-catalog catalog.json] [--max-scenarios N] [--focus UI_ID] [--constraints query.json] [--lease-id ID --store-dir DIR] [--json]
      -> Plans a bounded recoverable validation scenario set from geometric impact; never executes renders/tests
  plw validation-evidence <plan.json> <evidence.json> [--store-dir DIR] [--json]
      -> Binds external evidence to exact validation scenarios and separates verified receipts from exact content provenance
  plw validation-coverage <plan.json> <evidence.json> <obligations.json> [--store-dir DIR] [--json]
      -> Checks proof coverage: plan + evidence + obligations in, coverage verdict out; run after validation-evidence
  plw validation-coverage execution-backed <execution-binding.json> <obligations.json> [--json]
      -> Re-derives proof obligations read-only from scenario or execution-backed evidence; complete coverage is still not postcondition proof
  plw postcondition-proof <execution-binding.json> <coverage.json> <obligations.json> <postcondition-spec.json> --current-revision REV [--json]
      -> Scoped postcondition assembly; no source mutation attestation, stable promotion, or truth commit
  plw fullstack-state <root> <execution-binding.json> <proof.json> <fullstack-spec.json> --current-revision REV [--geometry-impact FILE] [--ui-reference FILE] [--json]
      -> Composes separate topology/geometry/correspondence/behavior/postcondition authorities; no graph merge or truth commit
  plw validation-request <plan.json> <evidence.json> <obligations.json> --validator-id ID --executor-id ID [--store-dir DIR] [--json]
      -> Re-derives proof coverage and emits REQUESTED work without authorization or dispatch
  plw validation-authorization <plan.json> <evidence.json> <obligations.json> <assertion.json> --request-id ID --validator-id ID --executor-id ID [--store-dir DIR] [--json]
      -> Verifies a host-issued principal grant and binds it to one exact validation request; still no lease or dispatch
  plw validation-lease acquire <plan.json> <evidence.json> <obligations.json> <assertion.json> --request-id ID --validator-id ID --executor-id ID --idempotency-key KEY [--lease-ttl-seconds N] [--store-dir DIR] --allow-state-change [--json]
      -> Atomically consumes one exact authorization binding into one short-lived validation lease; no attempt or dispatch occurs
  plw validation-lease status <sha256:lease-id> [--request-id ID] [--executor-id ID] [--store-dir DIR] [--json]
      -> Reads one validation lease state; inspection never regrants
  plw validation-attempt register <lease-id> --attempt-key KEY --validator-id ID --executor-id ID --allow-state-change [--store-dir DIR] [--json]
      -> Registers one attempt under a validation lease; no execution happens
  plw validation-attempt status <lease-id> [--request-id ID] [--executor-id ID] [--store-dir DIR] [--json]
      -> Reads one validation attempt state; an attempt without a terminal observation stays unresolved
  plw validation-dispatch prepare <attempt-id> --dispatch-key KEY --validator-id ID --executor-id ID --allow-state-change [--store-dir DIR] [--json]
      -> Prepares one dispatch for a validation attempt; does not invoke an executor
  plw validation-dispatch status <attempt-id> [--request-id ID] [--executor-id ID] [--store-dir DIR] [--json]
      -> Reads one validation dispatch state
  plw validation-runtime claim <dispatch-intent-id> --runtime-key KEY --allow-state-change [--store-dir DIR] [--json]
      -> Claims runtime work for one dispatch intent; the claim alone proves no execution
  plw validation-runtime observe <dispatch-intent-id> --dispatch-state STATE --reconciliation-state STATE [--terminal-status STATUS] [--observation-kind KIND] --observation-json JSON [--evidence-id sha256:...]... --allow-state-change [--store-dir DIR] [--json]
      -> Records one runtime observation for a dispatch intent
  plw validation-runtime status <dispatch-intent-id> [--store-dir DIR] [--json]
      -> Reads a validation lease without regranting attempt or dispatch authority
  plw action-lease acquire [--store-dir DIR] --allow-state-change [--json]
      -> Atomically consumes one authorization/freshness nonce pair for one allowlisted executor; reads the full chain bundle from stdin
  plw action-lease status <sha256:lease-id> [--json]
      -> Verifies lease state read-only; inspection never regrants executor-start authority
  plw action-outcome register [--store-dir DIR] --allow-state-change [--json]
      -> Claims one exact execution lease handoff into a durable attempt record; does not prove external execution started
  plw action-outcome record [--store-dir DIR] --allow-state-change [--json]
      -> Records one terminal executor observation as SUCCEEDED, FAILED, or INDETERMINATE without settling postconditions
  plw action-outcome status <sha256:lease-id> [--json]
      -> Reads attempt/outcome state; a registered attempt without terminal receipt remains unresolved
  plw action-adapter prepare [--store-dir DIR] --allow-state-change [--json]
      -> Persists one dispatch intent for an exact unresolved attempt; does not invoke a concrete adapter
  plw action-adapter observe [--store-dir DIR] --allow-state-change [--json]
      -> Records one adapter observation and forwards terminal observations into the attempt ledger without proving postconditions
  plw action-adapter status <sha256:lease-id> [--json]
      -> Reads dispatch/observation bridge state; missing observation remains unresolved
  plw reconcile-outcomes [--record] [--json]
  plw lineage <sha256:id> [--json]
      -> Traces explicit parent-linked decision ancestry; never infers semantic causality
  plw accountability <sha256:decision-id> [--json]
      -> Audits who filtered/compacted evidence, the resulting evidence debt, and recovery duty
  plw accountability-chain <sha256:decision-id> [--limit N] [--json]
      -> Verifies and summarizes relevance -> delivery accountability without raw prompt/source

5. Other
  plw memory <subcommand> [...]
      -> Episodic/semantic memory operations; use `plw memory get <id>` for exact debt recovery
  plw fiber <subcommand> [...]
      -> Fiber and parallel transport operations
  plw <hott_kernel command> [...]
      -> Passthrough to all standard HoTT Kernel modes
"""
