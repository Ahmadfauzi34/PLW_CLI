# Capsule provenance archive

One-time archive recorded at capsule refactor stage 2 (2026-12-14), when the
runtime capsule (`runtime_source/plw-runtime-src.tar.gz`) and the 20 stacked
overlay patches (`runtime_overlay/`) were deleted and the tracked runtime
source became the only source of truth. This document preserves where the
tracked tree came from; it is not a build input. The full capsule, patches,
and manifest fixture remain in git history before the stage-2 commit
(stage 0+1 merged as PR #53, merge commit `c22b457`).

- Capsule: `runtime_source/plw-runtime-src.tar.gz`, sha256 `8847c999756832bab5b03db18969cb96c65c360c3bb8908b239658eaf8af729b` (baked v0.2.41 baseline, 162 files)
- Manifest fixture: `runtime_source/MANIFEST.json`, format_version 1, 192 files (path/type/mode/sha256 tree identity over core/codebase/fullstack/memory/ui/bridge/context/skills + 4 root files); CI proved tracked tree == capsule+overlay reconstruction byte-for-byte before stage 2
- The manifest fixture and its verifier (`scripts/runtime_tree_manifest.py`) were deleted with the capsule: with no reconstruction left to compare against, a frozen manifest would only forbid legitimate source edits. Provenance lives here and in git history instead.

## Overlays in application order

| # | Overlay | Patch sha256 | Files touched in final tree |
|---|---------|--------------|------------------------------|
| 1 | `plw_cli_modular_v1` | `ef7d29ee7925a59f24627286fc36f7719c24a3cb708a6143719fb15d2c901cf2` | `core/cli/__init__.py`, `core/cli/action_cmds.py`, `core/cli/agent_cmds.py`, `core/cli/analysis_cmds.py`, `core/cli/ast_cmds.py`, `core/cli/common.py`, `core/cli/help_text.py`, `core/cli/memory_cmds.py`, `core/cli/topology_cmds.py`, `core/cli/ui_cmds.py`, `core/cli/umbrella_cmds.py`, `core/cli/validation_cmds.py`, `plw_cli.py` |
| 2 | `engine_pin_v16` | `e31bc014faf6020211375da357eb00852982d360709f0326f3b4e2da59966f54` | `core/codesearch_engine.py` |
| 3 | `solid_architecture_v3` | `bb31ed910d9483992855441070685928257ffc4742bc43feb4da4cca6b7d7642` | `core/kernel/__init__.py`, `core/kernel/cli_dispatch.py`, `core/kernel/context_pack.py`, `core/kernel/inspection.py`, `core/kernel/memory_ops.py`, `core/kernel/receipts.py`, `core/kernel/runtime.py`, `core/kernel/task_chain.py`, `core/kernel/work_policy.py`, `core/simplification/__init__.py`, `core/simplification/adjudication.py`, `core/simplification/brace_frontend.py`, `core/simplification/common.py`, `core/simplification/js_frontend.py`, `core/simplification/python_frontend.py`, `core/simplification_analyzer.py`, `hott_kernel.py` |
| 4 | `engine_state_v8` | `adeb84ba40d7ef54d7fe3f3ff31888e9dca0df23e942b0bea7dd337242a5d98c` | `core/codesearch_engine.py` |
| 5 | `engine_pin_v17` | `f984f4087d7adb464f1daf6b5df68d9e5df44ce4c6c2abe2f7f1b49aab4355d2` | `core/codesearch_engine.py` |
| 6 | `calibration_py_topo_v1` | `2a939d7991780e9031808da8bcfa1272159ed6281c5894666c4cdedefd46c969` | `core/shared_graph.py`, `core/simplification/python_frontend.py`, `core/topology_engine.py` |
| 7 | `kotlin_extension_attribution_v1` | `0ba084208d505d7e888ab2c541a00a1995f80eab9f0237436e9e6184c9f0b17e` | `core/analyzer_registry.py`, `core/shared_graph.py`, `language_semantics.py` |
| 8 | `calibration_rust_kt_topo_v1` | `c352d93f27b844661656b35a4c769ab2991dbb3134a35d1f3a3c62f80d3c01e5` | `codebase/cycle_break.py`, `codebase/hott_analyzers.py`, `codebase/performance_analyzers.py`, `codebase/topology_analyzers.py`, `core/shared_graph.py`, `core/target_topology.py`, `language_semantics.py` |
| 9 | `project_calibration_v1` | `a308ffd1cb5c7af9cbb1fba0fb9f6872b5fdd6192c7100087e0edc675057147f` | `codebase/topology_analyzers.py`, `core/analyzer_registry.py`, `core/cli/__init__.py`, `core/cli/analysis_cmds.py`, `core/cli/calibration_cmds.py`, `core/cli/help_text.py`, `core/cli/topology_cmds.py`, `core/graph_cache.py`, `core/kernel/inspection.py`, `core/portable_agent.py`, `core/project_calibration.py`, `core/semantic_affordance.py`, `core/shared_graph.py`, `core/target_topology.py`, `language_semantics.py`, `plw_cli.py` |
| 10 | `project_calibration_v2` | `a3d7fdf8835e147e8d33b9c57f51690e8c61a65714e7a97ed8cace2e95cb7306` | `core/cli/calibration_cmds.py`, `core/project_calibration.py` |
| 11 | `project_calibration_v3` | `32ec8350c25e5c923f4d1700a742e74fba43234dcdca1a7146276605f3486293` | `core/cli/calibration_cmds.py`, `core/cli/common.py`, `core/cli/help_text.py`, `core/kernel/inspection.py`, `core/portable_agent.py` |
| 12 | `calibration_signal_kt_rs_v1` | `fde4914cdcaed2a3e52e28b17ce02dc6c9ad26f06478ea4c39bb7d565ce56a28` | `core/shared_graph.py`, `core/simplification/adjudication.py`, `core/simplification/brace_frontend.py`, `core/simplification_analyzer.py`, `language_semantics.py` |
| 13 | `neutral_presentation_v1` | `a53031b3d57d498b3be4b4484cc8d91d1af8d0e124832c65d2398052127f7f4e` | `core/cli/analysis_cmds.py` |
| 14 | `observation_schema_v1` | `3133b86821e955945dc9e0b4c3f27be04e61ada805f314e77362fddddff2256e` | `bridge/xanalyze.py`, `core/analyzer_registry.py`, `core/context_optimizer.py`, `core/kernel/inspection.py`, `core/observation_schema.py` |
| 15 | `kotlin_variant_twin_v1` | `96cc26e7e9cf0d39db87a01fa7cc6344dec1aa02d0a5ae5dcc24eec51cf6900c` | `codebase/topology_analyzers.py`, `core/analyzer_registry.py`, `core/kernel/inspection.py`, `core/project_calibration.py`, `core/shared_graph.py` |
| 16 | `observation_surface_v1` | `ac9ebf2b4e8c54ec05e524ff5cbd44bc3b7b27a0d5e393afb5e467b7d78cb3e3` | `bridge/xanalyze.py`, `codebase/__init__.py`, `codebase/hott_analyzers.py`, `codebase/topology_analyzers.py`, `core/adaptive_work.py`, `core/analyzer_registry.py`, `core/cli/analysis_cmds.py`, `core/kernel/inspection.py`, `core/kernel/memory_ops.py`, `core/observation_schema.py`, `core/project_calibration.py`, `core/synthesizer.py`, `hott_kernel.py` |
| 17 | `policy_severity_removal_v1` | `4c3950e73d92cc1bb1ad485c962b304883ea43c64957c44961266bf52f6fda60` | `bridge/xanalyze.py`, `bridge/xsteer.py`, `codebase/hott_analyzers.py`, `codebase/performance_analyzers.py`, `codebase/topology_analyzers.py`, `core/adaptive_work.py`, `core/analyzer_registry.py`, `core/cli/analysis_cmds.py`, `core/cli/help_text.py`, `core/kernel/inspection.py`, `core/kernel/memory_ops.py`, `core/kernel/work_policy.py`, `core/observation_schema.py`, `core/project_calibration.py`, `core/shared_graph.py`, `core/synthesizer.py`, `hott_kernel.py` |
| 18 | `review_fixes_v1` | `7f84472a4bee73b5ecd33bcb3e52db57c26e64edbec46f3ea359ab3b1ced2752` | `codebase/hott_analyzers.py`, `core/cli/calibration_cmds.py`, `core/cli/help_text.py`, `core/kernel/inspection.py`, `core/project_calibration.py` |
| 19 | `observation_id_collision_v1` | `b60b24b05d9d0057b508d2cca92f0dbfce4bc78f86b03708c44c80eb19d29c22` | `core/cli/calibration_cmds.py`, `core/observation_schema.py` |
| 20 | `shape_signature_canonical_v1` | `3d931310e2c7df00a4518c0b02d64e0f535eed1ae850bd318461b3f9828ce5d3` | `codebase/hott_analyzers.py`, `core/kernel/inspection.py`, `core/observation_schema.py` |

Blame for runtime source lines starts at the stage-1 import commit;
pre-import history of a change is the overlay that introduced it above,
recoverable from git history.
