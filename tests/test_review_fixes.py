"""Review fixes 2026-12-13: type_aliases matching, perf suppression
staleness, isomorphism aggregation + boundary correlation revival,
policy file-pattern audit.

Falsifiers from rencana-perbaikan-review-2026-12-13.md.
"""

import json
import tempfile
import unittest
from pathlib import Path

from codebase.hott_analyzers import analyze_isomorphism
from core.kernel.inspection import _detect_cross_analyzer_correlations
from core.observation_schema import enrich_findings
from core.project_calibration import (
    apply_finding_suppressions,
    audit_calibration_rules,
    policy_rule_matches,
    prune_stale_rules,
    validate_calibration_payload,
)


def _graph(rules):
    return {
        "unresolved_imports": [],
        "scan_root": ".",
        "calibration": {"valid": True, "policy_rules": rules},
    }


class TypeAliasMatchingTests(unittest.TestCase):
    def test_suppression_rule_type_alias_matches(self):
        # Mechanism test on an allowed suppression analyzer; the
        # alias-carrying producers today (hott.sheaf, correlations)
        # are policy-only surfaces.
        finding = {
            "type": "unreferenced_file",
            "type_aliases": ["legacy_orphan"],
            "file": "src/a.py",
        }
        graph = {
            "scan_root": ".",
            "calibration": {
                "valid": True,
                "suppress_findings": [{
                    "analyzer": "topo.orphan",
                    "file_pattern": "src/**",
                    "rule_type": "legacy_orphan",
                    "reason": "legacy rule from before the rename",
                }],
            },
        }
        out = apply_finding_suppressions(
            "topo.orphan",
            {"analyzer": "topo.orphan", "findings": [finding], "summary": {}},
            graph,
        )
        self.assertEqual(out["findings"], [])
        self.assertEqual(
            out["summary"]["calibration_suppression_stale_count"], 0
        )

    def test_policy_rule_type_alias_matches_and_not_stale(self):
        rule = {
            "id": "legacy-boundary",
            "analyzer": "hott.sheaf",
            "type": "boundary_violation",
            "file_pattern": "",
            "verdict": "warn",
            "reason": "legacy rule from before the rename",
        }
        finding = {
            "type": "direct_cross_boundary_import",
            "type_aliases": ["boundary_violation"],
            "file": "src/a.py",
        }
        self.assertTrue(
            policy_rule_matches(rule, "hott.sheaf", finding, ".")
        )
        out = enrich_findings(
            "hott.sheaf",
            {"analyzer": "hott.sheaf", "findings": [finding], "summary": {}},
            _graph([rule]),
        )
        self.assertEqual(
            out["findings"][0]["policy"]["rule_id"], "legacy-boundary"
        )

    def test_policy_rule_correlation_aliases_match(self):
        for current, legacy in (
            ("entrypoint_hub", "entrypoint_high_risk"),
            ("reach_without_test_path", "change_risk_without_test_path"),
        ):
            rule = {
                "id": "legacy-correlation",
                "analyzer": "cross_analyzer",
                "type": legacy,
                "file_pattern": "",
                "verdict": "warn",
                "reason": "legacy rule from before the rename",
            }
            correlation = {
                "type": current,
                "type_aliases": [legacy],
                "file": "src/a.py",
            }
            self.assertTrue(
                policy_rule_matches(
                    rule, "cross_analyzer", correlation, "."
                ),
                msg=f"{legacy} should match {current}",
            )


class IsomorphismAggregationTests(unittest.TestCase):
    def _graph_with_shapes(self):
        return {
            "type_shapes": {
                "a/x.ts": {"X": ["id", "name"], "Solo": ["only"]},
                "a/y.ts": {"Y": ["id", "name"]},
                "b/z.ts": {"Z": ["id", "name"]},
                "b/w.ts": {"W": ["id", "name"]},
            }
        }

    def test_one_entry_per_signature_with_members(self):
        out = analyze_isomorphism(self._graph_with_shapes())
        self.assertEqual(len(out["findings"]), 1)
        entry = out["findings"][0]
        self.assertEqual(entry["member_count"], 4)
        self.assertEqual(entry["pair_count"], 6)
        self.assertEqual(
            {(m["name"], m["file"]) for m in entry["members"]},
            {("X", "a/x.ts"), ("Y", "a/y.ts"),
             ("Z", "b/z.ts"), ("W", "b/w.ts")},
        )
        self.assertNotIn("space_a", entry)
        self.assertEqual(out["summary"]["isomorphic_pair_count"], 6)
        self.assertEqual(out["summary"]["isomorphic_signature_count"], 1)
        self.assertEqual(out["summary"]["total_shapes"], 5)

    def test_correlation_from_inventory_bounded_per_boundary_pair(self):
        raw = analyze_isomorphism(self._graph_with_shapes())
        enriched = enrich_findings(
            "hott.isomorphism", raw,
            {"unresolved_imports": [], "scan_root": "."},
        )
        # Stage 3: isomorphism lives in inventory, not findings.
        self.assertEqual(enriched["findings"], [])
        self.assertEqual(len(enriched["inventory"]), 1)
        graph = {
            "node_metadata": {},
            "file_to_boundary": {
                "a/x.ts": "a", "a/y.ts": "a",
                "b/z.ts": "b", "b/w.ts": "b",
            },
        }
        correlations = _detect_cross_analyzer_correlations(
            graph, {"results": {"hott.isomorphism": enriched}}
        )
        iso = [c for c in correlations
               if c["type"] == "boundary_isomorphism"]
        # (a,a), (a,b), (b,b): bounded per boundary pair, not 6 pairs.
        self.assertEqual(len(iso), 3)
        by_pair = {(c["boundary_a"], c["boundary_b"]): c for c in iso}
        self.assertEqual(by_pair[("a", "a")]["pair_count"], 1)
        self.assertEqual(by_pair[("a", "b")]["pair_count"], 4)
        self.assertEqual(by_pair[("b", "b")]["pair_count"], 1)
        self.assertTrue(all(c["member_count"] == 4 for c in iso))

    def test_correlation_accepts_legacy_pair_entries(self):
        legacy = {
            "findings": [],
            "inventory": [{
                "type": "structural_isomorphism",
                "file": "a/x.ts",
                "file_b": "b/z.ts",
                "space_a": {"name": "X", "properties": ["id"]},
                "space_b": {"name": "Z", "properties": ["id"]},
                "isomorphism_confidence": 0.95,
            }],
        }
        graph = {
            "node_metadata": {},
            "file_to_boundary": {"a/x.ts": "a", "b/z.ts": "b"},
        }
        correlations = _detect_cross_analyzer_correlations(
            graph, {"results": {"hott.isomorphism": legacy}}
        )
        iso = [c for c in correlations
               if c["type"] == "boundary_isomorphism"]
        self.assertEqual(len(iso), 1)
        self.assertEqual(iso[0]["pair_count"], 1)

    def test_legacy_confidence_is_max_regardless_of_entry_order(self):
        def legacy_entry(file_a, name_a, file_b, name_b, confidence):
            return {
                "type": "structural_isomorphism",
                "file": file_a,
                "file_b": file_b,
                "space_a": {"name": name_a, "properties": ["id"]},
                "space_b": {"name": name_b, "properties": ["id"]},
                "isomorphism_confidence": confidence,
            }

        entries = [
            legacy_entry("a/x.ts", "X", "b/z.ts", "Z", 0.60),
            legacy_entry("a/y.ts", "Y", "b/w.ts", "W", 0.95),
            legacy_entry("a/x.ts", "X", "b/w.ts", "W", 0.75),
        ]
        graph = {
            "node_metadata": {},
            "file_to_boundary": {
                "a/x.ts": "a", "a/y.ts": "a",
                "b/z.ts": "b", "b/w.ts": "b",
            },
        }
        results = []
        for ordered in (entries, list(reversed(entries))):
            correlations = _detect_cross_analyzer_correlations(
                graph,
                {"results": {"hott.isomorphism": {
                    "findings": [], "inventory": ordered,
                }}},
            )
            iso = [c for c in correlations
                   if c["type"] == "boundary_isomorphism"]
            results.append(
                sorted(
                    (c["boundary_a"], c["boundary_b"],
                     c["isomorphism_confidence"])
                    for c in iso
                )
            )
        self.assertEqual(results[0], results[1])
        self.assertTrue(
            all(conf == 0.95 for _, _, conf in results[0])
        )


class PolicyAuditTests(unittest.TestCase):
    def _config(self):
        return validate_calibration_payload({
            "policy_rules": [
                {
                    "id": "dead-pattern",
                    "type": "circular_dependency",
                    "file_pattern": "nope/**",
                    "verdict": "fail",
                    "reason": "pattern matches no source files",
                },
                {
                    "id": "live-pattern",
                    "type": "circular_dependency",
                    "file_pattern": "src/**",
                    "verdict": "warn",
                    "reason": "pattern matches source files",
                },
                {
                    "id": "no-pattern",
                    "type": "circular_dependency",
                    "verdict": "warn",
                    "reason": "no file pattern to audit",
                },
            ],
        })

    def test_dead_policy_file_pattern_is_stale_in_audit(self):
        audit = audit_calibration_rules(
            self._config(), ["src/a.py", "src/b.py"], scan_root="."
        )
        policy_stale = [
            s for s in audit["stale_rules"]
            if s["section"] == "policy_rules"
        ]
        self.assertEqual(len(policy_stale), 1)
        self.assertEqual(policy_stale[0]["rule_id"], "dead-pattern")
        self.assertEqual(
            policy_stale[0]["reason"], "matched_zero_source_files"
        )
        self.assertEqual(audit["stale_count"], 1)
        self.assertEqual(audit["matched_files"]["policy_rules"], 2)

    def test_matched_files_counts_distinct_files_per_section(self):
        # Overlapping patterns in one section must not double-count
        # a file: matched_files is the union over rules, for
        # policy_rules exactly as for the pattern sections.
        config = validate_calibration_payload({
            "entrypoints": [
                {"pattern": "src/**", "reason": "all of src"},
                {"pattern": "src/a.py", "reason": "overlaps src/**"},
            ],
            "policy_rules": [
                {
                    "id": "all-src", "type": "circular_dependency",
                    "file_pattern": "src/**", "verdict": "warn",
                    "reason": "pattern matches source files",
                },
                {
                    "id": "one-file", "type": "circular_dependency",
                    "file_pattern": "src/a.py", "verdict": "warn",
                    "reason": "overlaps src/**",
                },
            ],
        })
        audit = audit_calibration_rules(
            config, ["src/a.py", "src/b.py"], scan_root="."
        )
        self.assertEqual(audit["matched_files"]["entrypoints"], 2)
        self.assertEqual(audit["matched_files"]["policy_rules"], 2)
        self.assertIn(
            "distinct source files", audit["matched_files_semantics"]
        )

    def test_dead_ignore_dir_is_stale_and_pruned(self):
        # Formal check 2026-12-23: ignore_dirs was counted but
        # never audited; a renamed directory left a dead rule.
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "vendor").mkdir()
            config = validate_calibration_payload(
                {"ignore_dirs": ["vendor", "gone-dir"]})
            audit = audit_calibration_rules(
                config, ["src/a.py"], scan_root=tmp)
            stale = [s for s in audit["stale_rules"]
                     if s["section"] == "ignore_dirs"]
            self.assertEqual(len(stale), 1)
            self.assertEqual(stale[0]["pattern"], "gone-dir")
            self.assertEqual(stale[0]["reason"], "ignore_dir_absent")
            pruned, removed = prune_stale_rules(
                config, ["src/a.py"], scan_root=tmp)
            self.assertEqual(pruned["ignore_dirs"], ["vendor"])
            self.assertEqual(len(removed), 1)

    def test_declared_node_modules_present_not_stale(self):
        # Independent review PR #84: match before pruning the
        # descent, else declared node_modules/.git read absent.
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "node_modules").mkdir()
            Path(tmp, ".git").mkdir()
            config = validate_calibration_payload(
                {"ignore_dirs": ["node_modules", ".git", "gone"]})
            audit = audit_calibration_rules(
                config, ["src/a.py"], scan_root=tmp)
            stale = [s["pattern"] for s in audit["stale_rules"]
                     if s["section"] == "ignore_dirs"]
            self.assertEqual(stale, ["gone"])
            self.assertEqual(
                audit["matched_files"]["ignore_dirs"], 2)

    def test_prune_removes_dead_policy_rule(self):
        pruned, removed = prune_stale_rules(
            self._config(), ["src/a.py", "src/b.py"], scan_root="."
        )
        self.assertEqual(
            [r["id"] for r in pruned["policy_rules"]],
            ["live-pattern", "no-pattern"],
        )
        self.assertEqual(len(removed), 1)


class SuppressionStaleGuardTests(unittest.TestCase):
    """End-to-end through cmd_check: known-but-not-run analyzers."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "a.py").write_text("import b\n", encoding="utf-8")
        (self.root / "b.py").write_text("import a\n", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def _check(self, *extra):
        import io
        from contextlib import redirect_stdout

        from core.cli.analysis_cmds import cmd_check

        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cmd_check([str(self.root), "--all", "--json", *extra])
        return code, json.loads(buf.getvalue())

    def _write_calibration(self, payload):
        cal_dir = self.root / ".plw"
        cal_dir.mkdir(exist_ok=True)
        (cal_dir / "calibration.json").write_text(
            json.dumps(payload), encoding="utf-8"
        )

    def test_perf_suppression_not_stale_on_default_check(self):
        self._write_calibration({
            "suppress_findings": [
                {
                    "analyzer": "perf.async",
                    "file_pattern": "a.py",
                    "rule_type": "",
                    "reason": "opt-in analyzer suppression stays valid",
                },
                {
                    "analyzer": "topo.risk",
                    "file_pattern": "a.py",
                    "rule_type": "",
                    "reason": "removed analyzer stays stale",
                },
            ],
        })
        code, out = self._check()
        self.assertEqual(code, 0)
        stale = out["unified_summary"][
            "calibration_suppression_stale_rules"
        ]
        self.assertEqual([s["analyzer"] for s in stale], ["topo.risk"])
        self.assertEqual(out["unified_summary"]["calibration_stale_count"], 1)

    def test_partial_analyzers_selection_not_judged(self):
        self._write_calibration({
            "suppress_findings": [{
                "analyzer": "topo.orphan",
                "file_pattern": "a.py",
                "rule_type": "",
                "reason": "analyzer excluded by partial selection",
            }],
        })
        code, out = self._check("--analyzers", "topo.circular")
        self.assertEqual(code, 0)
        self.assertEqual(
            out["unified_summary"]["calibration_suppression_stale_rules"],
            [],
        )

    def test_dead_policy_pattern_counted_once_in_check(self):
        self._write_calibration({
            "policy_rules": [{
                "id": "dead-pattern",
                "type": "circular_dependency",
                "file_pattern": "nope/**",
                "verdict": "fail",
                "reason": "pattern matches no source files",
            }],
        })
        code, out = self._check()
        self.assertEqual(code, 0)
        summary = out["unified_summary"]
        # File-level (graph audit) and match-level (policy summary)
        # name the same rule; the stale total counts it once.
        self.assertEqual(summary["calibration_stale_count"], 1)
        self.assertEqual(summary["calibration_policy_stale_rules"], [])
        self.assertEqual(summary["policy"]["stale_count"], 1)

    def test_help_states_perf_suppression_stale_visibility(self):
        # The known-but-not-run guard hides perf.* suppression
        # staleness from a default check forever; help must say
        # where it does surface instead of leaving it silent.
        # Home is now the subcommand help (calibrate/check), not the
        # top-level map (help teaching-surface refactor).
        import io
        from contextlib import redirect_stdout

        import plw_cli

        for cmd in (plw_cli.cmd_calibrate, plw_cli.cmd_check):
            buf = io.StringIO()
            with redirect_stdout(buf), self.assertRaises(SystemExit) as ctx:
                cmd(["--help"])
            self.assertEqual(ctx.exception.code, 0)
            text = " ".join(buf.getvalue().split())
            self.assertIn("plw calibrate status (file level)", text)
            self.assertIn("--include-perf", text)
            self.assertIn("never judges their staleness", text)


if __name__ == "__main__":
    unittest.main()
