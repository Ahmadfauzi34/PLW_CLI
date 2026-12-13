# Runtime Overlays

Verified, deterministic runtime patches applied on top of `runtime_source/plw-runtime-src.tar.gz` by `scripts/apply_runtime_overlays.sh`.

## Baked Capsule Checkpoint (`v0.2.41`)

All **95** historical overlays accumulated through `v0.2.41` (base commit `dc15d8e`) were baked into a fresh, deterministic base capsule with verified byte-for-byte parity across all **162** unpacked runtime files:

- **Previous base capsule SHA-256** (149 files): `58084d32ea5afe395d57ad876e171942ede6473647c5222952d6448392c743fa`
- **Current baked base capsule SHA-256** (162 files): `8847c999756832bab5b03db18969cb96c65c360c3bb8908b239658eaf8af729b`
- **Active incremental overlays**: `20`
  - `plw_cli_modular_v1` (`ef7d29ee7925a59f24627286fc36f7719c24a3cb708a6143719fb15d2c901cf2`): decomposes `plw_cli.py` (6,014 -> 391 lines) into 10 acyclic domain modules + `common.py` + `help_text.py` under `core/cli/`, preserving 100% backward-compatible re-exports on `plw_cli`, declarative `_CLI_COMMAND_DISPATCH` parity (184 aliases), and `cyclic_sccs == 0`.
  - `engine_pin_v16` (`e31bc014faf6020211375da357eb00852982d360709f0326f3b4e2da59966f54`): rotates reproducible `go15` engine binary digest in `core/codesearch_engine.py` to `b47b9f9f1ca432f161af8fa09bd8d6350755aab5acb65d9987a9f81e1f6d9487` (`commit=2c99d505c774`) after splitting `codesearch-go/related.go` per language (`related.go`, `related_jsts.go`, `related_kotlin.go`, `related_rust.go`, `related_jni.go`).
  - `solid_architecture_v3` (`bb31ed910d9483992855441070685928257ffc4742bc43feb4da4cca6b7d7642`): decomposes `hott_kernel.py` (5,783 -> 311 lines) into 8 acyclic modules under `core/kernel/` separating core inspection (`inspection.py`) from work/policy orchestration (`work_policy.py`, `context_pack.py`, `task_chain.py`, `receipts.py`), memory/fibration (`memory_ops.py`), runtime (`runtime.py`), and CLI dispatch (`cli_dispatch.py`); and decomposes `core/simplification_analyzer.py` (3,448 -> 549 lines) into 5 acyclic modules under `core/simplification/` (`common.py`, `js_frontend.py`, `brace_frontend.py`, `python_frontend.py`, `adjudication.py`), preserving 100% symbol re-export parity and `cyclic_sccs == 0`.
  - `engine_state_v8` (`adeb84ba40d7ef54d7fe3f3ff31888e9dca0df23e942b0bea7dd337242a5d98c`): bumps `KNOWN_SCHEMA` to `"go16"` and registers `"go16": "plw-codesearch-engine-v1"` in `SUPPORTED_SCHEMAS` in `core/codesearch_engine.py`.
  - `engine_pin_v17` (`f984f4087d7adb464f1daf6b5df68d9e5df44ce4c6c2abe2f7f1b49aab4355d2`): rotates reproducible `go16` engine binary digest in `core/codesearch_engine.py` to `4ace319063b87e3c120ad5d971ea2aa12e0a3c94f009550ca48193982bdb78b3` (`commit=914305a51a89`) after multi-language AST/callers/related calibration.
  - `calibration_py_topo_v1` (`2a939d7991780e9031808da8bcfa1272159ed6281c5894666c4cdedefd46c969`): calibrates Python topology/graph/simplification analyzers — stops leaking `semantic_usages` metadata tags (`rust_use`, `rust_mod`) into engine candidate queries, suppresses `TYPE_CHECKING`/`annotations` stdlib noise, adds Go generic/grouped-type, Python `async def`, TS `abstract class`, and full Rust modifier/`macro_rules!` candidate extraction in `core/topology_engine.py`, adds generic calls and union/cast/multi-generic types in `core/shared_graph.py`, and supports PEP 526 `ast.AnnAssign` terminal temporaries in `core/simplification/python_frontend.py`.
  - `kotlin_extension_attribution_v1` (`0ba084208d505d7e888ab2c541a00a1995f80eab9f0237436e9e6184c9f0b17e`): resolves Kotlin extension members by receiver type (`_kotlin_receiver_type`, `_kotlin_member_return`), resolves multi-owner imports via receiver-type voting (`kotlin_ambiguous` when unevidenced), and suppresses live build-variant shadow orphans (`variant_shadow_suppressed`).
  - `calibration_rust_kt_topo_v1` (`c352d93f27b844661656b35a4c769ab2991dbb3134a35d1f3a3c62f80d3c01e5`): calibrates `topology`, `cycle-break`, and `check` for Rust + Kotlin — adds Layer-0 `non_cyclic_rust_edges`, `#[cfg(test)]` inline block/use/mod stripping, `rust_facade_reexport` filtering, `env!("CARGO_BIN_EXE_<bin>")` resolution, inline `#[cfg(test)]` reachability & `tests.rs`/`test.rs` parity, Rust/Kotlin `cycle-break` symbol extraction, and test-helper `isolated_test` suppression.
  - `project_calibration_v1` (`a308ffd1cb5c7af9cbb1fba0fb9f6872b5fdd6192c7100087e0edc675057147f`): adds project-scoped recursive minor calibration (`.plw/calibration.json` + `plw calibrate <status|init|add|remove|prune|suggest>`): supports project-local `ignore_dirs`, `exclude_paths`, custom `entrypoints` (e.g., JNI/FFI bridges and tooling), `test_paths` (`test`/`test_helper`), `import_aliases`, bounded non-invariant `suppress_findings` (strictly forbidding `topo.circular` and `hott.*`), `style_preferences.simplify_ignore_patterns`, read-only candidate suggestions, stale rule pruning, transparent suppressed accounting, graph/analyzer cache invalidation, and `plw doctor` validation.
  - `project_calibration_v2` (`a3d7fdf8835e147e8d33b9c57f51690e8c61a65714e7a97ed8cace2e95cb7306`): adds optional `review_hints` in `plw calibrate suggest` for calibrated JNI/FFI bridge entrypoints (`jni_bridge`, `ffi_entry`, `ffi_bridge`, `jni_entry`, `native_bridge`) hitting `topo.test_reachability` (`high_influence_without_test_path`), respects existing bounded suppressions in `suggest`, and renders copy-paste-safe shell-quoted commands via `shlex.join`.
  - `project_calibration_v3` (`32ec8350c25e5c923f4d1700a742e74fba43234dcdca1a7146276605f3486293`): surfaces stale calibration rules instead of staying silent — `plw calibrate status` (human) lists each stale rule, `plw calibrate status --fail-on-stale` exits 2 as an opt-in CI gate (default status stays informational), `plw doctor` warns per stale rule (top-level `warnings` + `project_calibration.stale_rules`) while `ready` stays a portable-interface + target-root verdict, and `plw check --json` carries `calibration_stale_count` in `unified_summary`.
  - `calibration_signal_kt_rs_v1` (`fde4914cdcaed2a3e52e28b17ce02dc6c9ad26f06478ea4c39bb7d565ce56a28`): calibrates Kotlin/Android and Rust graph performance and precision against Signal-Android and libsignal — fixes O(M^2) `kotlin_member_global` construction and O(C*E) `_proof_surface` `Path.resolve()` hang, excludes Rust PascalCase constructors / trait impls / FFI exports from `rs_direct_forwarding_wrapper`, guards Android/JVM SDK namespaces, extends generated Android class detection (`BuildConfig`/`BR`/`databinding.*`) and same-repo `.java` interop (`kotlin_java_interop`), resolves Rust crate-alias & glob submodule re-exports, crate-root globs, `#[macro_export]`, `#[proc_macro_derive]`, inline `mod {}` blocks, and Cargo-declared shadowed external crates, and recognizes PascalCase/hyphenated `*Test.ts`/`*-test.ts` test files.
  - `neutral_presentation_v1` (`a53031b3d57d498b3be4b4484cc8d91d1af8d0e124832c65d2398052127f7f4e`): human `plw check` output stops issuing a verdict — the `PASS` / `ISSUES FOUND` framing in `_format_check_output` is replaced by a neutral map summary (files/edges/entrypoints/test files, observation total with inventory kinds included, and the count of observations marked high in legacy severity listed with their evidence). JSON output and analyzer semantics are unchanged; this is presentation only, stage 1 of the reference-machine-not-judge refactor.
  - `observation_schema_v1` (`3133b86821e955945dc9e0b4c3f27be04e61ada805f314e77362fddddff2256e`): additive observation schema (stage 2) — every finding gains `evidence` (witness keys), `model` (per-analyzer measurement descriptor, only when absent), `confidence` (static-import-graph basis + unresolved import count), `attention` (transitional mechanical mapping from legacy severity with stated reason), and `policy` (null until a project-declared rule states a verdict); legacy severity untouched. Consumers migrated: `bridge/xanalyze.py` filters/importance and `core/context_optimizer.py` ranking signal read attention (low findings drop signal 1/3 to 0).
  - `kotlin_variant_twin_v1` (`96cc26e7e9cf0d39db87a01fa7cc6344dec1aa02d0a5ae5dcc24eec51cf6900c`): Kotlin build-variant twin resolution — a multi-owner type import whose owners are variant twins of one FQN (path differs in exactly one segment under `src`/`kotlin`/`java`) with a real use site records potential group edges (`ambiguous_edges`, `resolution: ambiguous_variant_twin` + candidates) kept out of the certain `edges` graph; dead imports and non-variant multi-owners (extension `text`) stay `kotlin_ambiguous` with no edge. Orphan lists group-referenced twins as `potential_unproven`, test-reachability reports the group as `group_potential` (per-variant still unreachable), cross-variant SCCs surface as labeled `potential_cycles` (never runtime cycle findings; a union SCC extending a certain cycle is `potential_extension_of_certain_cycle` with `certain_cycle_files`), and a suppression rule that matches zero findings in a run counts as stale in `check` (`matched_zero_findings`; overlapping rules that match but lose to an earlier rule are not stale). Use-site evidence checks the import alias when present (`import ... as TB`); a string template inside a comment is not a use site. Model limit: a same-named local declaration in the importer body also matches the use-site check — that can only over-claim group reference (potential, never a certain edge).
  - `observation_surface_v1` (`ac9ebf2b4e8c54ec05e524ff5cbd44bc3b7b27a0d5e393afb5e467b7d78cb3e3`): stage-3 observation reclassification — inventory kinds (entrypoint, diamond info, hub, isomorphism, mergeable, manifold invariants, testless component) leave `findings` for an `inventory` surface; `topo.risk` is replaced by `topo.reach`, a per-file dependency-reach inventory (fan_in production/test split, entrypoint, test path) with distribution/hub summary and `reach_delta`; attention derives from declared combination rules instead of legacy severity; circular and circular-boundary observations dedup to one per SCC; `boundary_violation` renames to `direct_cross_boundary_import` with a one-release `type_aliases`; topological health score deleted; check/synthesize schema bumps to `4.0.0-kernel` because `total_findings` no longer counts inventory/reach. Legacy `topo.risk` suppression rules read stale (`matched_zero_findings`).
  - `policy_severity_removal_v1` (`4c3950e73d92cc1bb1ad485c962b304883ea43c64957c44961266bf52f6fda60`): stage-4 declarative policy + severity removal — project verdicts live only in `policy_rules` declared in `.plw/calibration.json` (fail-closed validation; matched observations carry `policy: {rule_id, verdict: fail|warn, reason}`, fail raises strong attention, `plw check --fail-on-policy` exits 2 on a fail verdict or invalid calibration, without the flag check never fails on observations); legacy analyzer `severity` is removed from producers, enrichment, envelopes (`findings_by_severity` gone), correlations, and consumers (xanalyze dedup categories renamed `strong_or_cycle_observation`/`combination_observation` — old memories go stale via namespace reconciliation); attention discriminates via policy and baseline delta (`plw check --baseline <check.json>` raises new observations to strong), unclassified types claim no attention, guarded perf patterns read none from their measured guard fact; `testless_component` islands of >=3 files are notable observations (singletons stay inventory); correlations rename `entrypoint_high_risk`→`entrypoint_hub` and `change_risk_without_test_path`→`reach_without_test_path` with one-release `type_aliases`; diamond classification reads the measured `mutable_convergence` fact; check/synthesize schema bumps to `5.0.0-kernel`.
  - `review_fixes_v1` (`7f84472a4bee73b5ecd33bcb3e52db57c26e64edbec46f3ea359ab3b1ced2752`): review fixes after stage 4 — rule matching honors declared `type_aliases` in both suppression and policy matching, so legacy rules (`boundary_violation`, `entrypoint_high_risk`, `change_risk_without_test_path`) keep matching instead of reading stale; suppression staleness no longer judges known-but-not-run analyzers (opt-in `perf.*`, partial `--analyzers`), same guard as policy staleness, while removed analyzers (`topo.risk`) stay stale; `hott.isomorphism` aggregates per shape signature (one inventory entry with `members`, `member_count`, `pair_count`; `space_a`/`space_b`/`file_b` pair entries gone) instead of one entry per isomorphic pair, and the `boundary_isomorphism` correlation reads the aggregated inventory, emitting one correlation per (signature, boundary pair); calibration audit covers `policy_rules` file patterns at file level (`matched_zero_source_files`, prunable), so `calibrate status` and `check` agree on file-level staleness and check counts a dead-pattern policy rule once. Known-but-not-run suppression staleness (opt-in `perf.*` by default) is never judged by a default `check`: it surfaces only via `plw calibrate status` (file level) or a run that executes the analyzer (`plw check --include-perf`, match level) — stated in CLI help so the guard cannot hide it silently. Legacy-cache isomorphism entries normalize per signature with max confidence (order-independent), and audit `matched_files` counts distinct files per section (union over rules; semantics labeled in output).
  - `observation_id_collision_v1` (`b60b24b05d9d0057b508d2cca92f0dbfce4bc78f86b03708c44c80eb19d29c22`): observation identity + correlation attention fixes — `observation_id` subject now includes `shape_signature`, `boundary_a`, `boundary_b`, so aggregated isomorphism entries and `boundary_isomorphism` correlations with distinct shapes sharing files/boundaries no longer collide on one id (subject keys enter only when present, so ids of types without these fields do not move and existing baselines stay valid); evidence carries `shape_signature`/`member_count`/`pair_count`. `boundary_isomorphism` gets a declared attention rule instead of `unclassified_observation`: cross-boundary is notable (`isomorphic_shape_across_boundaries`), same-boundary is none inventory (`isomorphic_shape_same_boundary_inventory`), policy can still raise either. Human `plw calibrate status` stale labels name the policy `rule_id` alongside the pattern.
  - `shape_signature_canonical_v1` (`3d931310e2c7df00a4518c0b02d64e0f535eed1ae850bd318461b3f9828ce5d3`): shape-signature canonicalization enforced at the consumer boundaries instead of relying on the upstream producer's sorted convention — `analyze_isomorphism` groups by `tuple(sorted(set(props)))` so unsorted/duplicate property input no longer makes an isomorphism vanish and the published `shape_signature` is always canonical; `boundary_isomorphism` correlation normalization buckets by `tuple(sorted({str(p) for p in props}))` and publishes properties from that key, so an aggregated entry and a legacy-cache entry with reversed properties for the same shape merge into one bucket instead of splitting correlations and publishing first-seen order; the `observation_id` subject dedups `shape_signature` specifically (props are a set; other lists keep their order/duplicates) with the same `str()` coercion, so a foreign entry with duplicate, mixed-type, or unhashable props shares the canonical shape's id instead of crashing or splitting identity (dict-valued props are not a supported identity: `str()` repr is insertion-order sensitive). Normal-path input is already sorted-unique, so grouping, buckets, published signatures, and ids do not move.
- **Full per-overlay history & patches**: preserved in Git history at commit `dc15d8e` (`v0.2.41`).

## Adding a Future Incremental Overlay

1. Create `runtime_overlay/<overlay_name>/change.patch` (unified diff `-p1` against the unpacked runtime tree) and `runtime_overlay/<overlay_name>/PATCH_SHA256` (`sha256sum change.patch`).
2. Register `apply_reviewable_overlay "<overlay_name>"` in `scripts/apply_runtime_overlays.sh` plus targeted post-apply `grep` sanity checks.
3. Note: `scripts/check_engine_contract.sh` automatically resolves `core/codesearch_engine.py` from the verified capsule plus any active overlays touching `core/codesearch_engine.py`, so future `engine_state_*` / `engine_pin_*` overlays work without editing `check_engine_contract.sh`.

## Baked Overlays Manifest (`v0.2.41`, 95 overlays in application order)

| # | Format | Overlay Name |
|---:|---|---|
| 1 | `b64` | `js_ts_v2` |
| 2 | `b64` | `portable_agent_v1` |
| 3 | `b64` | `validation_runtime_cli_v1` |
| 4 | `b64` | `portable_topology_scope_v1` |
| 5 | `b64` | `candidate_selection_v1` |
| 6 | `b64` | `shared_graph_determinism_v1` |
| 7 | `b64` | `candidate_agent_handoff_v1` |
| 8 | `b64` | `candidate_affordance_projection_v1` |
| 9 | `b64` | `operation_contract_reference_v1` |
| 10 | `b64` | `operation_plan_preflight_v1` |
| 11 | `b64` | `operation_plan_preflight_repair_v1` |
| 12 | `reviewable` | `invocation_snapshot_v1` |
| 13 | `reviewable` | `readiness_version_v1` |
| 14 | `reviewable` | `browserless_ui_reference_v1` |
| 15 | `reviewable` | `ui_source_precision_v1` |
| 16 | `reviewable` | `ui_render_conditions_v1` |
| 17 | `reviewable` | `ui_style_reference_v1` |
| 18 | `reviewable` | `ui_agent_handoff_v1` |
| 19 | `reviewable` | `codesearch_engine_v1` |
| 20 | `reviewable` | `codesearch_engine_v2` |
| 21 | `reviewable` | `topology_engine_v1` |
| 22 | `reviewable` | `batch_engine_v1` |
| 23 | `reviewable` | `engine_state_v1` |
| 24 | `reviewable` | `engine_pin_v1` |
| 25 | `reviewable` | `engine_pin_v2` |
| 26 | `reviewable` | `engine_pin_v3` |
| 27 | `reviewable` | `engine_pin_v4` |
| 28 | `reviewable` | `engine_pin_v5` |
| 29 | `reviewable` | `engine_pin_v6` |
| 30 | `reviewable` | `engine_state_v2` |
| 31 | `reviewable` | `engine_pin_v7` |
| 32 | `reviewable` | `engine_pin_v8` |
| 33 | `reviewable` | `discovery_v1` |
| 34 | `reviewable` | `limit_v1` |
| 35 | `reviewable` | `brokenpipe_v1` |
| 36 | `reviewable` | `topology_honesty_v1` |
| 37 | `reviewable` | `kotlin_topology_v1` |
| 38 | `reviewable` | `agent_friendly_v1` |
| 39 | `reviewable` | `root_flag_v1` |
| 40 | `reviewable` | `receipt_bias_v1` |
| 41 | `reviewable` | `namespace_alias_v1` |
| 42 | `reviewable` | `namespace_alias_help_v1` |
| 43 | `reviewable` | `registry_alias_hint_v1` |
| 44 | `reviewable` | `help_exit_codes_v1` |
| 45 | `reviewable` | `ast_help_root_first_v1` |
| 46 | `reviewable` | `orient_engine_answer_v1` |
| 47 | `reviewable` | `doctor_ready_scope_v1` |
| 48 | `reviewable` | `describe_alias_human_v1` |
| 49 | `reviewable` | `describe_group_op_alias_v1` |
| 50 | `reviewable` | `describe_first_contact_v1` |
| 51 | `reviewable` | `topology_files_scope_v1` |
| 52 | `reviewable` | `ledger_memory_disambiguation_v1` |
| 53 | `reviewable` | `doctor_engine_required_note_v1` |
| 54 | `reviewable` | `rust_topology_v1` |
| 55 | `reviewable` | `engine_answer_bridge_v1` |
| 56 | `reviewable` | `silent_wrong_answers_v1` |
| 57 | `reviewable` | `remove_install_v1` |
| 58 | `reviewable` | `parser_fail_closed_v1` |
| 59 | `reviewable` | `adapter_build_v1` |
| 60 | `reviewable` | `simplify_surface_v1` |
| 61 | `reviewable` | `simplify_rs_kt_v1` |
| 62 | `reviewable` | `deopt_lang_gate_v1` |
| 63 | `reviewable` | `ts_js_ext_map_v1` |
| 64 | `reviewable` | `kotlin_label_v1` |
| 65 | `reviewable` | `android_manifest_entrypoint_v1` |
| 66 | `reviewable` | `check_fair_envelope_v1` |
| 67 | `reviewable` | `simplify_precision_v1` |
| 68 | `reviewable` | `topology_engine_v2` |
| 69 | `reviewable` | `engine_state_v3` |
| 70 | `reviewable` | `engine_pin_v9` |
| 71 | `reviewable` | `engine_pin_v10` |
| 72 | `reviewable` | `engine_pin_v11` |
| 73 | `reviewable` | `engine_state_v4` |
| 74 | `reviewable` | `engine_pin_v12` |
| 75 | `reviewable` | `topology_resolution_v1` |
| 76 | `reviewable` | `check_signal_hardening_v1` |
| 77 | `reviewable` | `receipt_lease_hardening_v1` |
| 78 | `reviewable` | `mermaid_graph_v1` |
| 79 | `reviewable` | `product_polish_v1` |
| 80 | `reviewable` | `agent_ux_hardening_v1` |
| 81 | `reviewable` | `agent_ux_hardening_v2` |
| 82 | `reviewable` | `python_topology_v1` |
| 83 | `reviewable` | `solid_architecture_v1` |
| 84 | `reviewable` | `solid_architecture_v2` |
| 85 | `reviewable` | `calibration_ux_consolidated_v1` |
| 86 | `reviewable` | `topo_circular_opt_v1` |
| 87 | `reviewable` | `kotlin_rust_calibration_v1` |
| 88 | `reviewable` | `rust_mod_cycle_calibration_v1` |
| 89 | `reviewable` | `engine_state_v5` |
| 90 | `reviewable` | `engine_pin_v13` |
| 91 | `reviewable` | `engine_state_v6` |
| 92 | `reviewable` | `engine_pin_v14` |
| 93 | `reviewable` | `type_only_downstream_consistency_v1` |
| 94 | `reviewable` | `engine_state_v7` |
| 95 | `reviewable` | `engine_pin_v15` |
