# Changelog

This file records user-facing changes in published PLW releases. Development work may exist on `main` before it appears here as a release.

## Unreleased

### Added
- `plw importers <file> [root] [--json]`: reverse file edges from the existing graph — certain importers as `file:line` (type-only/same-package natures labeled; value+type to the same target labeled `mixed` with `import_natures` listed), ambiguous candidates (variant twins, dynamic-import basenames) listed separately with resolution/reason, never merged into the certain list; unknown file and zero importers stated plainly. The line is a heuristic evidence pointer (`line_evidence: heuristic_pointer`, specifier-matched before bare stem), not full precision. Its `schema_version` is `3.0.0-kernel`, the targeted-query family shared with impact/outline/brief; `5.0.0-kernel` is the `plw check` observation surface. `plw check` now carries `unified_summary.type_only_cyclic_sccs` and one human summary line when nonzero (import-type cycles, no runtime cycle, not a finding; detail stays in `plw topology`). Findings/inventory/observation_id do not move.

### Changed
- Help teaching surface: `plw --help` is now a map + pointers (1,939 → 537 words) instead of a manual; command detail lives in `plw <command> --help`, which now teaches standalone for doctor/check/topology/ast/agent/calibrate (arguments, output reading, coverage and orphan classes for check). One canonical first step everywhere (`plw --help`, AGENTS.md, README.md): doctor first, then branch — map questions to topology/ast, code-change tasks to agent orient; the orient-first absolute is gone. Authority boundaries have one home (AGENTS.md; README points). Doctor's next-step line branches on readiness instead of always naming orient; human `plw check` prints a coverage line; `agent_tool.py --help` prints usage instead of waiting on stdin; unknown-mode errors point at `plw --help`. Contract change in doctor JSON: `agent.first_contact` now names `plw doctor <root> --json` (was agent orient), with `map_question_first_contact`/`code_change_task_first_contact` carrying the branch; the old `direct_structural_first_contact` key remains as a one-release alias of `map_question_first_contact`. `agent_tool.py` capabilities state the same canonical doctor→branch first step. No observation change.

### Added
- Orphan false positives, risky group: a basename literal composed into a dynamic import path (`import(path.join(dir, 'node.mjs'))`) now records labeled ambiguous candidate edges (`ambiguous_edges`, `resolution: ambiguous_dynamic_import_basename`, candidate list) outside the certain graph — even a single same-named candidate stays `potential_unproven` in `topo.orphan`'s `dynamic_import_candidates`, `fan_in` remains certain-only, and the same basename string outside an `import()`/`path.join`/`path.resolve` expression records nothing. An unreferenced JS/TS file carrying a CLI content signal — top-level `process.argv` with a usage string or main guard (`cli_argv`), or a locally defined function invoked at top level in a file with no exports (`top_level_main_call`) — moves from `unreferenced_file` to a declared `entrypoint_candidate` inventory class, never an entrypoint claim; `process.argv` read inside a function stays library code and the file stays an orphan, and `scripts/` location alone is not a signal. Ambiguous edges and `dynamic_import_candidates` carry the evidence `reason`: `dynamic_import` (literal inside an `import(...)`, a load is proven) versus the weaker `path_composition_only` (bare `path.join`/`path.resolve`, possibly only an existence check). CommonJS `module.exports`/`exports.` counts as exports for `top_level_main_call`, so a CJS library with an init call stays an orphan.
- Orphan false positives, safe group: `new Worker(new URL('<relative>', import.meta.url))` literals now resolve as certain edges with extension probing (the Angular/Vite worker idiom, often extensionless); absolute/scheme literals never edge, a bare `new URL(...)` asset reference outside Worker construction never edges, and a worker URL naming a missing file reads unresolved. `package.json` `exports`/`bin`/`main` in subdirectories are declared entrypoints. `package.json` `files[]` is a publish list, not an entrypoint: listed source files with no in-repo importer move from `unreferenced_file` findings to a `public_surface` inventory class (reason `package_files`, observation stating no in-repo importer and unproven external liveness), so dead code that merely ships stays readable instead of hidden. Directory and glob `files[]` entries follow npm semantics (`*` does not cross `/`, `**` does, `!` negations apply in order so a later positive entry re-includes). `observation_surface` gains `inventory_counts` by type alongside `inventory_count`, so `public_surface` rows are countable in the envelope.
- Coverage manifest: `unified_summary.coverage` in check/analyze/synthesize output accounts for every candidate file — `files_discovered = files_analyzed + files_excluded + files_failed` (invariant), with the definition declared in the block (candidates are supported-extension files outside ignored/dot-prefixed directories; unsupported-extension files are counted separately with capped examples, never silently unseen). A file matching several reasons is counted once in its category total (excluded wins over failed; per-reason counts are multi-label and may sum above the total). Excluded/failed carry per-reason counts with capped examples (`declaration_file`, `tool_source_boundary`, `calibration_exclude_paths`; `stat_failed`, `read_failed`, `parse_failed` — parse failure detection is Python-AST-only and declared as such, other languages use heuristic regex extraction with no failure signal). `analyzers_not_run` lists registry − run − failed with reasons (`not_requested`, `not_requested_opt_in` for `perf.*`, `unknown_analyzer` for requested names the registry does not know). `suppressions_applied` names the rule identity (analyzer + rule_type + file_pattern) and file for each suppressed observation, capped with declared count/total (full total) and `items_returned` (items actually carried), always present even when empty. Coverage is identical on graph/analyzer cache hit. Schema stays `5.0.0-kernel`; findings/inventory/observation_id do not move. **Behavior change (not purely additive):** `analysis_status` is now `partial` when discovered files failed to read/parse, even if every analyzer succeeded — `complete` no longer covers files the analysis never saw.
- Capsule refactor stage 2: the capsule mechanism is deleted — `runtime_source/` (tarball + manifest fixture), `runtime_overlay/` (20 patches), unpack/apply scripts, the tree-manifest oracle and its CI job are gone; CI builds and tests directly from the tracked runtime source, with the operation-plan preflight preserved as `scripts/check_operation_plan_preflight.py`. The manifest verifier was deleted with the capsule (no reconstruction left to compare against; a frozen manifest would only forbid legitimate edits). One-time provenance (capsule digest, overlay order/digests, overlay→file mapping) is archived in `docs/capsule-provenance.md`; capsule and patches remain in git history. No behavior, schema, observation_id, or output change.
- Capsule refactor stages 0+1: the runtime source (192 files, previously reconstructible only from the capsule tarball plus 20 stacked overlay patches) is now tracked in git byte-for-byte, proven by a tree-identity manifest oracle (`scripts/runtime_tree_manifest.py`, fixture `runtime_source/MANIFEST.json` recording path/type/mode/sha256 per file with capsule and overlay provenance). CI verifies both the tracked tree and a fresh capsule+overlay unpack against the fixture and that unpack leaves the tracked tree unchanged. No behavior, schema, observation_id, or output change; the build still runs from the unpack until stage 2 removes the capsule mechanism, and logic edits are frozen until then.
- Shape-signature canonicalization at the consumer boundaries: a type's property list is a set, so order and duplicates carry no meaning, but canonical form was previously only an upstream producer convention. `hott.isomorphism` grouping now keys on the sorted-unique property set, so unsorted input no longer makes an isomorphism vanish and the published `shape_signature` is always canonical; `boundary_isomorphism` correlation normalization buckets aggregated and legacy-cache entries by the same canonical key and publishes properties from it, so a legacy entry with reversed properties merges with the aggregated entry for the same shape instead of splitting into a second bucket with missing correlations and first-seen-order representation. The `observation_id` subject dedups `shape_signature` specifically (other lists keep order/duplicates), so a foreign entry with duplicate props shares the canonical shape's id. Foreign unhashable/mixed-type props fall back to deliberate `str()` coercion at all three boundaries (grouping, correlation bucket, `observation_id` subject) instead of crashing grouping, splitting a shape, or crashing identity; dict-valued props are not a supported identity (`str()` repr is insertion-order sensitive), since props are property names. Normal-path input is already sorted-unique: grouping, buckets, published signatures, ids, and corpus counts do not move (OOPBoT findings 48, inventory 2356, one correlation).
- Observation identity collision fix: `observation_id` now includes `shape_signature`, `boundary_a`, and `boundary_b` in its subject when present, so aggregated `hott.isomorphism` inventory entries and `boundary_isomorphism` correlations with distinct shapes sharing the same files/boundaries no longer collide on one id (consumers delta-ing inventory/correlations by `observation_id` were swallowing the second observation as a duplicate). Ids of types without these fields do not move, so existing `--baseline` files stay valid; evidence now also carries `shape_signature`/`member_count`/`pair_count`. `boundary_isomorphism` attention is a declared rule instead of `unclassified_observation`: cross-boundary notable (`isomorphic_shape_across_boundaries`), same-boundary none inventory (`isomorphic_shape_same_boundary_inventory`); policy rules can still raise either. Human `plw calibrate status` stale labels name the policy `rule_id` next to the pattern. On the OOPBoT characterization corpus counts are unchanged (findings 48, inventory 2356, one same-boundary correlation, now attention none with a stated reason).
- Review fixes after stage 4: rule matching honors declared `type_aliases`, so project rules written against legacy type names (`boundary_violation`, `entrypoint_high_risk`, `change_risk_without_test_path`) keep matching in both `suppress_findings` and `policy_rules` instead of reading stale. Suppression staleness no longer judges rules naming a known analyzer that did not run (opt-in `perf.*` on a default check, partial `--analyzers` selections) — the same guard policy staleness already had; rules naming a removed analyzer (`topo.risk`) still read stale. `hott.isomorphism` inventory entries aggregate per shape signature: one entry per identical property set carrying `members`, `member_count`, and `pair_count` (`space_a`/`space_b`/`file_b` per-pair entries are gone; `isomorphic_pair_count` still totals pairs, `isomorphic_signature_count` counts entries), so large same-shape families no longer produce combinatorial inventory/cache payloads. The `boundary_isomorphism` cross-analyzer correlation reads that aggregated inventory again (it had silently stopped forming when isomorphism moved to inventory in stage 3), bounded to one correlation per signature and boundary pair. Calibration audit now covers `policy_rules` file patterns: a pattern matching zero source files reads stale in `plw calibrate status` (`matched_zero_source_files`, removable via `calibrate prune`), agreeing with `check` on file-level staleness; match-level policy staleness (pattern matches files, zero items) remains check-only, and check counts a dead-pattern policy rule once. On the OOPBoT characterization corpus: findings stay 48, isomorphism inventory 6 pair entries -> 1 aggregated entry (4 members, 6 pairs), inventory total 2361 -> 2356, one `boundary_isomorphism` correlation forms again. Stale `perf.*` suppressions surface only via `calibrate status` (file level) or `check --include-perf` (match level), never a default check — stated in CLI help. Audit `matched_files` counts distinct files per section, with the semantics labeled in output.
- Declarative project policy + severity removal (stage 4, schema `5.0.0-kernel`): verdicts exist only where a project declares them — `policy_rules` in `.plw/calibration.json` (`{id, analyzer?, type?, file_pattern?, verdict: fail|warn, reason}`, fail-closed validation). A matched observation carries `policy: {rule_id, verdict, reason}`; `fail` raises strong attention. `plw check --fail-on-policy` exits 2 on a fail verdict (or present-but-invalid calibration); without the flag, check never fails on observations, and `unified_summary.policy` always states how many rules were declared so no-policy never reads as a pass. Legacy analyzer `severity` is removed from the whole observation surface (producers, enrichment, `findings_by_severity`, correlations, xanalyze/context consumers); attention discriminates through policy and baseline delta (`plw check --baseline <previous check.json>` raises observations new vs baseline to strong with `delta:new_vs_baseline`, reach change summarized), unclassified observation types claim no attention, and guarded perf patterns (bounded retry / CLI context) read attention none from their measured guard fact. `testless_component` islands of 3+ files become notable observations (singletons stay inventory); correlations rename `entrypoint_high_risk`→`entrypoint_hub` and `change_risk_without_test_path`→`reach_without_test_path` (`type_aliases` for one release); xanalyze memory dedup categories rename `high_severity_finding`→`strong_or_cycle_observation` and `critical_medium_finding`→`combination_observation` — memories stored under the old categories do not dedup into the new ones and go stale through the existing namespace reconciliation. On the characterization corpora without policy: OOPBoT findings stay 48 notable / 0 strong (inventory 2361, stale 2), PLW-self 50 notable / 0 strong; zero `severity` keys in check/topology JSON. A declared policy rule matching zero items reads stale (`matched_zero_items` in `unified_summary.policy.stale_rules`, counted in `calibration_stale_count`; overlapping rules judged by matching, not winning; known-but-not-run analyzers not judged), and policy verdicts are split by surface (`matched_findings`/`matched_inventory`/`matched_correlations`, `fail_*`/`warn_*`) — an inventory fail verdict gates `--fail-on-policy` like a finding verdict, visibly distinct in the summary; baseline-delta strong attention never gates.
- Observation surface reclassification (stage 3, schema `4.0.0-kernel`): inventory kinds (entrypoints, diamond dependencies, hubs, structural isomorphisms, mergeable imports, manifold invariants, testless components) no longer count as findings — they move to an `inventory` surface, and `total_findings` now counts observations only (not comparable with earlier totals; `unified_summary.observation_surface` states the meaning and per-type/attention counts). `topo.risk` per-file change-risk findings are replaced by `topo.reach`: a dependency-reach inventory for every file (fan_in split production/test, fan_out, entrypoint, static test path) in `check --json` (`reach`) and `topology --json`, with fan distribution, full hub list, explicit `orphan_files`, and a `reach_delta` helper for base→head change. `attention` now derives from declared combination rules (entrypoint∧hub, no-test-path, SCC) instead of mapping legacy severity; existing SCCs are notable, strong is reserved for combinations (delta-based strong needs a baseline, derivable from the new stable `observation_id`). Circular and circular-boundary observations dedup to one per SCC with a witness cycle. `boundary_violation` renames to `direct_cross_boundary_import` (`type_aliases: ["boundary_violation"]` for one release). The topological health score is deleted from synthesize/synthesizer/xanalyze. Legacy `topo.risk` calibration suppressions now read stale in `check` (`matched_zero_findings`). On the characterization corpora: OOPBoT head PR #94 findings 2301 → 48, PLW-self 625 → 50, exactly the predicted inventory/risk/dedup delta.
- Kotlin build-variant twin resolution: a multi-owner type import whose owners are variant twins of one FQN (e.g. `src/debug` vs `src/release` `TermuxBuild`) with a real use site now records potential group-level edges (`ambiguous_edges` with `resolution: ambiguous_variant_twin` and the candidate list) instead of leaving every importer `kotlin_ambiguous` unresolved. The ambiguous edges stay out of the certain `edges` graph — `fan_in`, cycle detection, and test reachability still read certain edges only; twins gain `fan_in_ambiguous` metadata, orphan reports them as `potential_unproven` instead of unreferenced, test reachability reports the group as `group_potential`, and cross-variant SCCs surface as labeled `potential_cycles`, never runtime cycle findings. Dead imports (no use site) and non-variant multi-owners (same-named extensions) stay `kotlin_ambiguous` with no edge. A calibration suppression rule that matches zero findings in a `check` run now counts as stale (`calibration_stale_count`, reason `matched_zero_findings`; overlapping rules that match but lose to an earlier rule are not stale), so orphan suppressions written for variant twins surface for pruning once the group is referenced. Aliased imports (`import ... as TB`) count the alias as the use-site name, a string template inside a comment is not a use site, and a union SCC extending a certain cycle is labeled `potential_extension_of_certain_cycle` instead of claiming the whole component is not single-build.
- Additive observation schema on every finding (stage 2): `evidence` (witness keys), `model` (per-analyzer measurement descriptor with stated limits), `confidence` (static-import-graph basis + unresolved import count), `attention` (`strong`/`notable`/`none`, transitional mechanical mapping from legacy severity with the reason stated), and `policy` (null until a project-declared rule states a verdict). Legacy severity is unchanged. Memory filtering (`xanalyze`) and context ranking now read `attention`; low findings no longer contribute ranking signal.
- Human `plw check` output no longer issues a verdict: the `PASS` / `ISSUES FOUND` framing is replaced by a neutral map summary (files/edges/entrypoints/test files, observation total with inventory kinds included, and observations marked high in legacy severity listed with their evidence). JSON output and analyzer semantics are unchanged.
- Stale calibration rules are now surfaced instead of silent: `plw calibrate status` lists each stale rule (human output, previously count-only), `plw calibrate status --fail-on-stale` exits 2 as an opt-in CI gate (default status stays informational, exit 0), `plw doctor` warns per stale rule while `ready` stays a portable-interface + target-root verdict, and `plw check --json` carries `calibration_stale_count` in `unified_summary`.
- Kotlin/Android & Rust calibration (`calibration_signal_kt_rs_v1`): fixes O(M^2) `kotlin_member_global` regression in `core/shared_graph.py` and O(C*E) `Path.resolve()` hang in `_proof_surface` via precomputed graph indexing; eliminates Rust forwarding-wrapper false positives on PascalCase constructors, trait impls, and FFI/bridge entrypoints; classifies Android/JVM SDK namespaces, `BuildConfig`/`BR`/`databinding.*`, and same-repo `.java` interop (`kotlin_java_interop`) cleanly; resolves Rust crate-alias re-exports, glob submodule re-exports, crate-root globs, `#[macro_export]`, `#[proc_macro_derive]`, inline `mod {}` blocks, and Cargo-declared shadowed external crates; recognizes PascalCase/hyphenated `*Test.ts`/`*-test.ts` test files.
- `plw calibrate suggest` now emits dedicated optional `review_hints` for calibrated JNI/FFI bridge entrypoints (`jni_bridge`, `ffi_entry`, `ffi_bridge`, `jni_entry`, `native_bridge`) reported by `topo.test_reachability` (`high_influence_without_test_path`) without auto-silencing them, filters already-suppressed findings out of suggestions, and formats suggested CLI commands with `shlex.join`.
- Project-scoped recursive minor calibration (`.plw/calibration.json` + `plw calibrate <status|init|add|remove|prune|suggest>`): project-local overrides for `ignore_dirs`, `exclude_paths`, custom `entrypoints` (JNI/FFI bridges, tooling scripts), `test_paths` (`test` / `test_helper`), `import_aliases`, `style_preferences.simplify_ignore_patterns`, and bounded non-invariant `suppress_findings` with fail-closed validation (forbids `topo.circular` and `hott.*`), read-only candidate discovery (`suggest`), stale rule `prune`, transparent `calibrated_suppressed` accounting, cache invalidation, and `plw doctor` checks.
- Rust & Android Kotlin `topology`, `cycle-break`, and `check` calibration: Layer-0 `non_cyclic_rust_edges`, `#[cfg(test)]` block/import/module isolation, `rust_facade_reexport` filtering, `env!("CARGO_BIN_EXE_<bin>")` target resolution, inline `#[cfg(test)]` reachability & `tests.rs`/`test.rs` test classification, Kotlin extension/top-level cycle symbol extraction, and test-helper `isolated_test` suppression.

- Kotlin extension members now resolve by receiver type (`Modifier.onUnhandledTap`, `ErrorCause.text`, `JSONArray.text`): a member name shared by two files no longer attributes to the first declaring file, an ambiguous import without receiver evidence stays unresolved (`kotlin_ambiguous`), and a build-variant file shadowed by a live twin leaves the orphan list (`variant_shadow`).
- Review hardening for the same mechanism: a multi-owner import edges to every owner evidenced by use sites; a class member wins over a same-named extension and a chain whose intermediate call is known to change the type gets no edge; `it`/`this` resolve from the lexically enclosing scope function (explicit lambda parameters bind neither); variant shadows require a variant-path pair, so same-FQN files from separate modules stay orphans.
- Codesearch tree-sitter engine (`codesearch-go`, paired binary, never
  bundled): `plw ast defs|callers|related|search` across Go, Rust,
  Python, JavaScript, and TypeScript, with a fail-closed schema gate
  and SHA-256 digest pin (see `docs/CODESEARCH_ENGINE.md`).
- Engine symbol layer for `plw topology` and `plw impact`: AST-verified
  definition nodes plus name-based lead call/relation edges, kept apart
  from the import graph, with an explicit unavailable block when the
  engine is absent.
- Batch engine queries: comma-separated `--callers`/`--related` names
  and multi-query `--defs-only` in one scan, with per-symbol fallback
  on pre-batch engines.
- Engine index under PLW control: `plw ast index status|warm|clean`
  and index reporting in `plw doctor`.
- `plw agent orient` dynamic context: the engine-backed context matrix
  (context A/B from target languages plus engine availability).
- `plw ui static` now supplies digest-bound component/global CSS rule candidates,
  media contexts and missing-stylesheet status for Angular controls, without
  claiming an effective cascade or computed geometry.
- `plw ui static` now reports the source branch path around each Angular UI
  candidate (`@if`, `@else`, `@for`, `@empty`, structural guards, and `[hidden]`),
  excludes branch syntax from text labels, and keeps runtime activation and
  rendered presence unproven.
- `plw ui static` locates Angular template controls and their source owners
  without Chromium, binding external/inline templates to exact digests and
  distinguishing ambiguous or unreadable sources from observed UI geometry.

### Changed

- `plw ui static` attributes nested text to its interactive control instead of
  matching every layout ancestor; candidates now expose label and attribute
  match evidence, ranking policy, and top-score tie count.
- `plw doctor` and `plw work` expose separate portable-interface, stable
  topology, reference-pack, action, and task-postcondition readiness fields;
  their legacy `ready`/`work_status` values keep their bounded meaning;
- `plw --version` and `plw version --json` report the embedded build version
  without a target checkout.

## 0.2.3 — 2026-09-24

### Changed

- declarative operation plans now compile positional argv after `--`, reject
  NUL/invalid-Unicode inputs, and prove CLI round trips for flag-looking tasks
  on the binary;
- candidate revision snapshots bind Git-visible dirty file and symlink bytes
  with an explicit completeness marker;
- rootless source extraction no longer attempts to restore archive ownership;
- release gating now requires Chromium/CDP reproduction and a pinned Vite
  target-first agent workflow against the built artifact;
- Linux x86_64 binary builds use a digest-pinned manylinux2014 container with
  GLIBC 2.17; CI executes the same artifact on GLIBC 2.17 and 2.31 before release.
- repository governance and support documentation are being formalized for the post-0.2.1 development line.
- boolean-guard candidates now bind to one exact source site instead of a whole-function greedy witness;
- duplicate legacy candidate IDs receive distinct candidate-instance bindings and remain ambiguous when task evidence cannot distinguish them.
- shared-graph semantic-usage ordering is canonical across Python hash seeds, keeping discovery snapshots reproducible across processes.
- exact-site v3 candidate witnesses can feed the bounded rewrite planner while preserving candidate-instance and source-span bindings;
- selection, discovery, and internal capability digests can be verified through single-use authorization and postcondition receipt issuance.
- portable-agent evidence-driven capability projection can now advertise read-only `candidate` identity discovery for `semantic_scope`, with explicit proof limits and an embedded skill handoff; task text remains excluded from capability routing.
- compact agent capability projection now carries bounded technical concepts, information role, expected information gain, and proof limits so an agent can judge why a call may be useful before invoking it without reopening the prior context-bloat failure mode.
- candidate discovery now exposes machine-readable operation contracts that separate invocation inputs, domain result states, capacity boundaries, process-failure classes, and authority; normal `RESOLVED`, `AMBIGUOUS`, `UNRESOLVED`, and capability-match states remain domain outcomes rather than process failures.

### Added

- `plw candidate select` with revision, shared-graph, candidate-set, and selection digests;
- `plw candidate capability-match` for read-only internal contract matching after resolved selection;
- fail-closed ambiguity, exact source-symbol/path rationale, and standalone regression coverage.
- a public read-only `candidate` semantic capability and `skills/candidate-selection-provenance-workflow.md`, so agents can discover why/when candidate identity evidence may be useful without exposing the internal mutation capability.
- generic `plw-operation-contract-v1` reference records for `candidate.select.v1` and `candidate.capability-match.v1`, recoverable through `plw capability describe candidate --json`; compact agent orientation advertises only contract availability/count to keep planning metadata bounded.

### Release validation

- standalone executable, operation-plan and dirty snapshot smoke tests;
- ELF bootloader GLIBC ceiling plus actual topology execution on CentOS 7
  (GLIBC 2.17) and Ubuntu 20.04 (GLIBC 2.31);
- required Chrome/CDP UI test and pinned Vite agent workflow;
- target cleanliness and artifact SHA-256 checks.

### Authority

Candidate selection and internal capability matching grant no authorization, execution, mutation, correctness, or evidence-acceptance authority. The public `candidate` semantic handoff is descriptive/read-only and does not automatically run selection. Semantic affordance projection is information-only, bounded for context, and remains non-recommendatory. Operation contracts describe how an operation can be invoked and interpreted but do not authorize or automatically execute it. The bounded mutation capability remains outside public capability discovery.

## 0.2.1 — 2026-09-23

### Added

- official standalone portable-agent surface;
- `plw doctor <target>` readiness checks;
- `plw agent orient <target> --task "..." --json` target-first orientation;
- embedded capability discovery from the binary;
- embedded skill discovery and exact skill lookup from the binary;
- root `AGENTS.md` and `SKILL.md` first-contact contracts;
- fresh-HOME standalone portable-agent smoke with target-cleanliness proof.

### Release validation

- standalone binary build and binary-safety checks;
- topology/impact smoke;
- portable-agent doctor/orient/embedded-skill smoke;
- JS/TS/TSX/JSX simplification smoke;
- UI static and Chromium/CDP runtime smoke;
- SHA-256 verification before publication.

### Authority

Portable-agent discovery/orientation remains advisory and read-only with respect to target source. This release does not grant generic mutation, automatic patching, external-repository mutation, stable-promotion, or truth authority.

## 0.2.0 — 2026-09-23

### Added

- standalone Linux x86_64 binary release path;
- JS/TS Structural Simplification V2 frontend for `.ts`, `.tsx`, `.js`, and `.jsx`;
- seven conservative JS/TS simplification rule families;
- binary/runtime safety cleanup and standalone smoke coverage;
- published release binary plus SHA-256 checksum.

### Notes

Simplification output is candidate evidence, not automatic patch authority or behavioral-equivalence proof.
