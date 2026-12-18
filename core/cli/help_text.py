"""Top-level help text for the PLW CLI entrypoint.

This is a map, not a manual: one canonical first step, the safety
sentences, one line per command group, and pointers to the surface
that teaches each command in depth (`plw <command> --help`,
`plw capability describe <command>`, `plw skill show <command>`).
Detail lives in those homes, not repeated here.
"""

CANONICAL_FIRST_STEP = (
    "Start with `plw doctor [root]`; then branch by question — "
    "map questions go to `plw topology`/`plw ast`, code-change tasks "
    "go to `plw agent orient --task TASK`."
)

PLW_CLI_HELP_TEXT = """PLW — Proof Logic Working & HoTT Kernel CLI
A standalone codebase reference machine: measured observations with
evidence, not verdicts. Read the cited file before claiming anything
PLW points at; orientation is not execution authority.

Start with `plw doctor [root]`; then branch by question — map questions go to `plw topology`/`plw ast`, code-change tasks go to `plw agent orient --task TASK`.

Argument order: query/target first, root second (plw context <query> [root]);
--root DIR always wins over the positional. plw ast is the exception:
two positionals are root-first. Detail: `plw ast --help`.
Every command below teaches itself: `plw <command> --help` for arguments
and output, `plw capability describe <command> --json` for its contract,
`plw skill show <command> --json` for the embedded skill handoff.

1. Readiness & map questions
  plw doctor [root] [--json]            readiness gate; run first
  plw topology [root] [--top N] [--json]  file→import→file map: hubs, entrypoints, cycles (SCCs), unresolved imports
  plw ast <defs|callers|affected|related|search> [root] [query] [--json]
  plw ast path <root> <A> <B> [--depth N] [--json]
                                        where symbols are defined / who calls them / transitive impact (tree-sitter engine, fail-closed)
  plw mermaid [root] [--depth 1|2|3|4]  architecture/dependency diagram, progressive zoom
  plw cycle-break [root] [--target FILE] [--json]   cycle-break advisories + feedback-arc cut plan
  plw check [root] [--analyzers a,b] [--limit N] [--all] [--compact] [--json]
                                        structural observations; read unified_summary.coverage before calling a repo clean
  plw calibrate <status|init|add|remove|prune|suggest> [root] [--json]
                                        project calibration (.plw/calibration.json); detail: `plw calibrate --help`
  plw steer [root] [--json]             cross-domain architectural steering
  plw simplify [root] [--json]          simplification candidates; never a patch
  plw brief|impact|outline <file> [root] [--json]   single-file profile / downstream impact / symbols
  plw importers <file> [root] [--json]  who imports this file (file:line; ambiguous labeled separately)

2. Code-change tasks (receipt pipeline)
  plw agent orient [root] --task TASK [--target file] [--json] [--full]
                                        task entrypoint; orientation only, issues the first receipt
  plw chain <task> [root] [--json]      whole pipeline in one process: orient → resolve-target → evidence-needs → capability-match
  plw resolve-target|evidence-needs|capability-match <task> [root] [--json]
                                        pipeline stages; each reads the previous receipt (--receipt <json|@file>), refuses a mismatched one, names the next
  plw candidate select|capability-match <task> [root] [--json]
                                        candidate selection/matching; executes nothing
  plw operation-plan resolve <plan.json|-> [--json]   declarative plan → reference argv; executes nothing
  plw work <task> [root] [--target file] [--json]     task reference pack on the same graph
  plw semantic describe <command> | semantic route <task> [--json]
                                        predictive semantics + exact skill handoff
  plw context|transitions|kan <query> [root] [--json]  bounded context / proof-gap transitions / imputed conventions

3. Self-description
  plw capability list|describe <command> [--json]   embedded capability registry
  plw skill list|show <command-or-skill-path> [--json]  version-aligned embedded skills
  plw --version [--json]

4. UI & framework
  plw ui static <query> [root] [--json]   browserless Angular template discovery
  plw ui map|inspect|scenarios|diff|hunt|diagnose|reproduce|probe-plan|isolate|fix-plan|verify-fix|capture-script [...]
                                        snapshot-based UI mapping, reproduction, fix verification; `plw ui --help`
  plw angular-anchors [root] [--json]
  plw ui-reference|runtime-ui-reference|geometric-impact|validation-plan [...] [--json]

5. Governance, lease & proof (advanced; stage order is receipt-enforced)
  relevance → execution lease → attempt → dispatch → geometric impact →
  scenario evidence → proof coverage → validation-request →
  validation-authorization → validation-lease → execution-backed
  coverage → postcondition → fullstack. Never skip a stage.
  plw validation-evidence|validation-coverage|validation-request|validation-authorization|validation-lease|validation-attempt|validation-dispatch|validation-runtime|validation-result|validation-scenario-bind [...]
  plw postcondition-proof|fullstack-state [...]
  plw action-lease|action-outcome|action-adapter [...]   executor lease/attempt/dispatch ledger
  plw lease|proof|ledger <...>          grouped aliases of the lease/proof/ledger commands above
  plw compact-output|recover-output|attest-runtime|output-telemetry|transition-memory|transition-model|q-values|reconcile-outcomes|lineage|accountability|accountability-chain [...]
                                        output recovery, runtime attestation, decision ancestry; each `--help` teaches itself

6. Other
  plw memory <subcommand> [...]         episodic/semantic memory operations
  plw fiber <subcommand> [...]          fiber and parallel transport operations
  plw <hott_kernel command> [...]       passthrough to standard HoTT Kernel modes

Check has no built-in severity or verdict: verdicts come only from
project policy_rules (`plw check --help`). Candidate ≠ patch,
topology ≠ causality, orientation ≠ execution authority.
"""
