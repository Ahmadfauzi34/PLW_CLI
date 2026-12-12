"""Kotlin variant-twin resolver: group-level potential edges.

Grill tahap 3 falsifiers: a multi-owner import whose owners are
build-variant twins of one type FQN (TermuxBuild) edges to the group
with explicit ambiguous provenance; a dead extension import
(DeadImport `text`) and a dead variant import stay `kotlin_ambiguous`
with no edge; per-variant liveness/test-reachability stays unproven;
a cross-variant cycle is potential, never a runtime cycle; an orphan
suppression written for the twins goes stale once it suppresses zero
findings.
"""

import json
import tempfile
import unittest
from pathlib import Path

from codebase.topology_analyzers import (
    analyze_circular,
    analyze_test_reachability,
)
from core.analyzer_registry import analyze_orphan
from core.project_calibration import apply_finding_suppressions
from core.shared_graph import build_shared_graph


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


class VariantTwinResolverTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name) / "repo"
        # OOPBoT layout: package path does not mirror the file path, so
        # module candidates miss and symbol owners decide.
        for variant, value in (("debug", "true"), ("release", "false")):
            _write(
                self.repo
                / f"app/src/{variant}/kotlin/core/platform/TermuxBuild.kt",
                "package app.oopbot.core.platform\n"
                f"object TermuxBuild {{ const val IS_TERMUX = {value} }}\n",
            )
        _write(
            self.repo / "app/src/main/kotlin/ui/Label.kt",
            "package app.oopbot.ui\n"
            "import app.oopbot.core.platform.TermuxBuild\n"
            'fun label(): String = if (TermuxBuild.IS_TERMUX) "t" else "f"\n',
        )
        _write(
            self.repo / "app/src/main/kotlin/ui/DeadVariantImport.kt",
            "package app.oopbot.ui\n"
            "import app.oopbot.core.platform.TermuxBuild\n"
            "fun dead(): Int = 1\n",
        )
        _write(
            self.repo / "app/src/main/kotlin/ui/TemplateUse.kt",
            "package app.oopbot.ui\n"
            "import app.oopbot.core.platform.TermuxBuild\n"
            'fun path(): String = "${TermuxBuild.IS_TERMUX}/bin"\n',
        )
        _write(
            self.repo / "app/src/main/kotlin/ui/StringMention.kt",
            "package app.oopbot.ui\n"
            "import app.oopbot.core.platform.TermuxBuild\n"
            'fun mention(): String = "TermuxBuild"\n',
        )
        _write(
            self.repo / "app/src/main/kotlin/ui/AliasUse.kt",
            "package app.oopbot.ui\n"
            "import app.oopbot.core.platform.TermuxBuild as TB\n"
            'fun aliasLabel(): String = if (TB.IS_TERMUX) "t" else "f"\n',
        )
        _write(
            self.repo / "app/src/main/kotlin/ui/CommentTemplate.kt",
            "package app.oopbot.ui\n"
            "import app.oopbot.core.platform.TermuxBuild\n"
            '// fun path(): String = "${TermuxBuild.IS_TERMUX}/bin"\n'
            "/* nested /* ${TermuxBuild.IS_TERMUX} */ still comment */\n"
            "fun commentOnly(): Int = 1\n",
        )
        _write(
            self.repo / "app/src/test/kotlin/ui/LabelTest.kt",
            "package app.oopbot.ui\n"
            "import app.oopbot.core.platform.TermuxBuild\n"
            "class LabelTest { fun t(): Boolean = TermuxBuild.IS_TERMUX }\n",
        )
        # Dead extension import: `text` shared by two non-variant files,
        # use site is a class member.
        _write(
            self.repo / "app/src/main/kotlin/com/example/Models.kt",
            "package com.example\n"
            "class User(val text: String)\n"
            "class Notice\n"
            "class JSONArray\n",
        )
        _write(
            self.repo / "app/src/main/kotlin/com/example/TimelineText.kt",
            "package com.example\n"
            "val Notice.text: Int get() = 1\n",
        )
        _write(
            self.repo / "app/src/main/kotlin/com/example/MessageContent.kt",
            "package com.example\n"
            'fun JSONArray.text(): String = "j"\n',
        )
        _write(
            self.repo / "app/src/main/kotlin/com/example/ui/DeadImport.kt",
            "package com.example.ui\n"
            "import com.example.text\n"
            "import com.example.User\n"
            "fun show(user: User) { println(user.text) }\n",
        )
        self.graph = build_shared_graph(str(self.repo))

        def _p(rel: str) -> str:
            return str((self.repo / rel).resolve())

        self.tb_debug = _p(
            "app/src/debug/kotlin/core/platform/TermuxBuild.kt"
        )
        self.tb_release = _p(
            "app/src/release/kotlin/core/platform/TermuxBuild.kt"
        )
        self.label = _p("app/src/main/kotlin/ui/Label.kt")
        self.dead_variant = _p("app/src/main/kotlin/ui/DeadVariantImport.kt")
        self.template_use = _p("app/src/main/kotlin/ui/TemplateUse.kt")
        self.string_mention = _p("app/src/main/kotlin/ui/StringMention.kt")
        self.alias_use = _p("app/src/main/kotlin/ui/AliasUse.kt")
        self.comment_template = _p(
            "app/src/main/kotlin/ui/CommentTemplate.kt"
        )
        self.label_test = _p("app/src/test/kotlin/ui/LabelTest.kt")
        self.dead_import = _p("app/src/main/kotlin/com/example/ui/DeadImport.kt")
        self.timeline_text = _p(
            "app/src/main/kotlin/com/example/TimelineText.kt"
        )
        self.message_content = _p(
            "app/src/main/kotlin/com/example/MessageContent.kt"
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_variant_group_referenced_with_ambiguous_provenance(self):
        amb = [
            e for e in self.graph["ambiguous_edges"]
            if e["source"] == self.label
        ]
        self.assertEqual(
            {e["target"] for e in amb}, {self.tb_debug, self.tb_release}
        )
        for edge in amb:
            self.assertEqual(edge["resolution"], "ambiguous_variant_twin")
            self.assertEqual(
                set(edge["candidates"]), {self.tb_debug, self.tb_release}
            )
        # Not unresolved, and no certain edge invented.
        self.assertFalse(any(
            u.get("importer") == self.label
            for u in self.graph["unresolved_imports"]
        ))
        self.assertNotIn((self.label, self.tb_debug), self.graph["edges"])
        self.assertNotIn((self.label, self.tb_release), self.graph["edges"])
        # fan_in stays certain-only; ambiguous reference is explicit.
        for twin in (self.tb_debug, self.tb_release):
            meta = self.graph["node_metadata"][twin]
            self.assertEqual(meta["fan_in"], 0)
            self.assertEqual(meta["fan_in_ambiguous"], 4)
            self.assertNotIn("variant_shadow_of", meta)

    def test_dead_imports_stay_ambiguous_without_edge(self):
        unresolved = {
            u["importer"]: u
            for u in self.graph["unresolved_imports"]
            if u.get("reason") == "kotlin_ambiguous"
        }
        # Extension `text`: non-variant multi-owner.
        self.assertIn(self.dead_import, unresolved)
        self.assertEqual(
            set(unresolved[self.dead_import]["candidates"]),
            {self.timeline_text, self.message_content},
        )
        # Variant import with no use site: dead, not a group dependency.
        # A plain string mention is not a use site either, and neither
        # is a string template written inside a comment.
        self.assertIn(self.dead_variant, unresolved)
        self.assertIn(self.string_mention, unresolved)
        self.assertIn(self.comment_template, unresolved)
        # String-template interpolation IS a use site.
        self.assertEqual(
            {e["target"] for e in self.graph["ambiguous_edges"]
             if e["source"] == self.template_use},
            {self.tb_debug, self.tb_release},
        )
        for source in (self.dead_import, self.dead_variant,
                       self.string_mention, self.comment_template):
            self.assertFalse(any(
                e["source"] == source
                for e in self.graph["ambiguous_edges"]
            ))
            self.assertFalse(any(
                src == source for src, _ in self.graph["edges"]
                if _ in (self.timeline_text, self.message_content,
                         self.tb_debug, self.tb_release)
            ))

    def test_aliased_variant_import_uses_alias_as_use_site(self):
        # `import ...TermuxBuild as TB` with TB in the body is a real
        # group reference; the member name itself never occurs.
        self.assertEqual(
            {e["target"] for e in self.graph["ambiguous_edges"]
             if e["source"] == self.alias_use},
            {self.tb_debug, self.tb_release},
        )
        self.assertFalse(any(
            u.get("importer") == self.alias_use
            for u in self.graph["unresolved_imports"]
        ))

    def test_orphan_lists_group_as_potential_unproven(self):
        orphans = analyze_orphan(self.graph)
        orphan_files = {f["file"] for f in orphans["findings"]}
        self.assertNotIn(self.tb_debug, orphan_files)
        self.assertNotIn(self.tb_release, orphan_files)
        referenced = {
            entry["file"]: entry
            for entry in orphans["summary"]["variant_group_referenced"]
        }
        self.assertEqual(set(referenced), {self.tb_debug, self.tb_release})
        for entry in referenced.values():
            self.assertEqual(entry["status"], "potential_unproven")
            self.assertEqual(
                set(entry["candidates"]),
                {self.tb_debug, self.tb_release},
            )
            self.assertIn(self.label, entry["referenced_by"])
        # Neither twin is clean-live: no shadow suppression either.
        self.assertEqual(
            orphans["summary"]["variant_shadow_suppressed"], []
        )

    def test_test_reachability_is_group_level_only(self):
        result = analyze_test_reachability(self.graph)
        groups = result["variant_group_test_reachable"]
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["status"], "group_potential")
        self.assertEqual(
            set(groups[0]["candidates"]),
            {self.tb_debug, self.tb_release},
        )
        self.assertEqual(groups[0]["witness"]["test"], self.label_test)
        # Per-variant: still unreachable in the certain graph.
        self.assertIn(self.tb_debug, result["unreachable_sources"])
        self.assertIn(self.tb_release, result["unreachable_sources"])

    def test_cross_variant_cycle_is_potential_not_runtime(self):
        repo = Path(self._tmp.name) / "cycle_repo"
        for variant in ("debug", "release"):
            _write(
                repo / f"app/src/{variant}/kotlin/core/platform/TermuxBuild.kt",
                "package app.oopbot.core.platform\n"
                "import app.oopbot.ui.label\n"
                "object TermuxBuild { fun name(): String = label() }\n",
            )
        _write(
            repo / "app/src/main/kotlin/ui/Label.kt",
            "package app.oopbot.ui\n"
            "import app.oopbot.core.platform.TermuxBuild\n"
            "fun label(): String = TermuxBuild.name()\n",
        )
        graph = build_shared_graph(str(repo))
        circular = analyze_circular(graph)
        self.assertEqual(circular["findings"], [])
        self.assertEqual(circular["summary"]["runtime_cycles"], 0)
        potential = circular["summary"]["potential_cycles"]
        self.assertEqual(len(potential), 1)
        self.assertEqual(potential[0]["resolution"], "ambiguous_variant_twin")
        self.assertEqual(
            potential[0]["status"], "potential_not_single_build"
        )
        self.assertEqual(len(potential[0]["files"]), 3)

    def test_twin_orphan_suppression_goes_stale(self):
        # Calibration written for the old behavior: suppress the orphan
        # finding of each twin. The finding no longer occurs, so both
        # rules suppress zero findings and must surface as stale.
        _write(
            self.repo / ".plw/calibration.json",
            json.dumps({
                "schema_version": "plw-project-calibration-v1",
                "ignore_dirs": [],
                "exclude_paths": [],
                "entrypoints": [],
                "test_paths": [],
                "import_aliases": [],
                "suppress_findings": [
                    {
                        "analyzer": "topo.orphan",
                        "file_pattern": (
                            "app/src/debug/kotlin/core/platform/"
                            "TermuxBuild.kt"
                        ),
                        "rule_type": "unreferenced_file",
                        "reason": "variant twin fan_in reads 0",
                        "added_by": "agent",
                    },
                    {
                        "analyzer": "topo.orphan",
                        "file_pattern": (
                            "app/src/release/kotlin/core/platform/"
                            "TermuxBuild.kt"
                        ),
                        "rule_type": "unreferenced_file",
                        "reason": "variant twin fan_in reads 0",
                        "added_by": "agent",
                    },
                ],
            }),
        )
        graph = build_shared_graph(str(self.repo))
        # File-match audit alone does not flag them: files still exist.
        self.assertEqual(graph["calibration"]["stale_count"], 0)
        result = apply_finding_suppressions(
            "topo.orphan", analyze_orphan(graph), graph
        )
        stale = result["summary"]["calibration_suppression_stale_rules"]
        self.assertEqual(len(stale), 2)
        self.assertTrue(all(
            rule["reason"] == "matched_zero_findings" for rule in stale
        ))
        self.assertEqual(
            result["summary"]["calibration_suppression_stale_count"], 2
        )
        self.assertEqual(
            result["summary"]["calibrated_suppressed_count"], 0
        )


    def test_overlapping_suppression_rules_are_not_stale(self):
        # Both rules match the same finding; the first suppresses it.
        # The second suppressed zero but matched one — relevant, not
        # stale. A third rule matching nothing is stale.
        graph = {
            "scan_root": str(self.repo),
            "calibration": {
                "valid": True,
                "suppress_findings": [
                    {
                        "analyzer": "topo.orphan",
                        "file_pattern": "src/A.kt",
                        "rule_type": "unreferenced_file",
                        "reason": "exact rule written first",
                    },
                    {
                        "analyzer": "topo.orphan",
                        "file_pattern": "src/*.kt",
                        "rule_type": "unreferenced_file",
                        "reason": "overlapping glob rule",
                    },
                    {
                        "analyzer": "topo.orphan",
                        "file_pattern": "src/Gone.kt",
                        "rule_type": "unreferenced_file",
                        "reason": "matches no finding at all",
                    },
                ],
            },
        }
        result = apply_finding_suppressions(
            "topo.orphan",
            {
                "findings": [{
                    "type": "unreferenced_file",
                    "severity": "low",
                    "file": str(self.repo / "src/A.kt"),
                }],
                "summary": {},
            },
            graph,
        )
        self.assertEqual(result["findings"], [])
        self.assertEqual(
            result["summary"]["calibrated_suppressed_count"], 1
        )
        stale = result["summary"]["calibration_suppression_stale_rules"]
        self.assertEqual(
            [rule["file_pattern"] for rule in stale], ["src/Gone.kt"]
        )
        self.assertEqual(stale[0]["reason"], "matched_zero_findings")

    def test_union_scc_extending_certain_cycle_is_labeled(self):
        # Certain cycle A<->B; ambiguous Label->twins plus certain
        # twin->A and B->Label grow the union SCC around it. The
        # certain cycle stays a finding; the union entry must not
        # claim the whole component is not single-build.
        repo = Path(self._tmp.name) / "extend_repo"
        for variant in ("debug", "release"):
            _write(
                repo / f"app/src/{variant}/kotlin/core/platform/TermuxBuild.kt",
                "package app.oopbot.core.platform\n"
                "import app.oopbot.core.A\n"
                "object TermuxBuild { fun name(): String = A.name() }\n",
            )
        _write(
            repo / "app/src/main/kotlin/ui/Label.kt",
            "package app.oopbot.ui\n"
            "import app.oopbot.core.platform.TermuxBuild\n"
            "fun label(): String = TermuxBuild.name()\n",
        )
        _write(
            repo / "app/src/main/kotlin/core/A.kt",
            "package app.oopbot.core\n"
            "import app.oopbot.core.B\n"
            "object A { fun name(): String = B.name() }\n",
        )
        _write(
            repo / "app/src/main/kotlin/core/B.kt",
            "package app.oopbot.core\n"
            "import app.oopbot.core.A\n"
            "import app.oopbot.ui.label\n"
            "object B { fun name(): String = A.name() + label() }\n",
        )
        graph = build_shared_graph(str(repo))
        circular = analyze_circular(graph)
        # The certain A<->B cycle is still a runtime finding.
        self.assertGreaterEqual(circular["summary"]["runtime_cycles"], 1)
        potential = circular["summary"]["potential_cycles"]
        self.assertEqual(len(potential), 1)
        self.assertEqual(
            potential[0]["status"],
            "potential_extension_of_certain_cycle",
        )
        a_path = str((repo / "app/src/main/kotlin/core/A.kt").resolve())
        b_path = str((repo / "app/src/main/kotlin/core/B.kt").resolve())
        self.assertEqual(
            [set(files) for files in potential[0]["certain_cycle_files"]],
            [{a_path, b_path}],
        )
        self.assertEqual(len(potential[0]["files"]), 5)


if __name__ == "__main__":
    unittest.main()
