"""Stage 4: declarative policy + severity removal.

Falsifiers from rencana-tahap4-2026-12-13.md: no verdict without a
project-declared policy rule; a fail verdict gates only via
--fail-on-policy; invalid policy fails closed; baseline delta raises
new observations to strong; unknown types claim no attention.
"""

import json
import os
import tempfile
import unittest
from pathlib import Path

from core.observation_schema import enrich_findings
from core.project_calibration import (
    match_policy_rule,
    validate_calibration_payload,
)


def _graph(rules):
    return {
        "unresolved_imports": [],
        "scan_root": ".",
        "calibration": {"valid": True, "policy_rules": rules},
    }


CYCLE_RULE = {
    "id": "no-runtime-cycles",
    "analyzer": "topo.circular",
    "type": "circular_dependency",
    "file_pattern": "",
    "verdict": "fail",
    "reason": "runtime cycles break module init order",
}


class PolicyValidationTests(unittest.TestCase):
    def test_valid_policy_rules_canonicalize(self):
        config = validate_calibration_payload({"policy_rules": [CYCLE_RULE]})
        self.assertEqual(config["policy_rules"][0]["id"], "no-runtime-cycles")

    def test_invalid_policy_fails_closed(self):
        bad_payloads = [
            [{"id": "x", "verdict": "fail", "reason": "long enough reason"}],
            [{"id": "x", "type": "circular_dependency",
              "verdict": "block", "reason": "long enough reason"}],
            [{"id": "Bad Id", "type": "circular_dependency",
              "verdict": "fail", "reason": "long enough reason"}],
            [{"id": "x", "type": "circular_dependency",
              "verdict": "fail", "reason": "short"}],
            [CYCLE_RULE, CYCLE_RULE],
            [{"id": "x", "type": "circular_dependency",
              "file_pattern": "../escape", "verdict": "warn",
              "reason": "long enough reason"}],
        ]
        for payload in bad_payloads:
            with self.assertRaises(ValueError, msg=str(payload)):
                validate_calibration_payload({"policy_rules": payload})


class PolicyMatchingTests(unittest.TestCase):
    def test_fail_verdict_raises_strong_and_stamps_policy(self):
        finding = {
            "type": "circular_dependency",
            "cycle_nature": "runtime",
            "files": ["a.py", "b.py"],
            "severity": "high",
        }
        out = enrich_findings(
            "topo.circular",
            {"analyzer": "topo.circular", "findings": [finding], "summary": {}},
            _graph([CYCLE_RULE]),
        )
        item = out["findings"][0]
        self.assertEqual(
            item["policy"],
            {
                "rule_id": "no-runtime-cycles",
                "verdict": "fail",
                "reason": "runtime cycles break module init order",
            },
        )
        self.assertEqual(item["attention"]["level"], "strong")
        self.assertIn("policy:no-runtime-cycles", item["attention"]["reasons"])
        self.assertNotIn("severity", item)

    def test_no_policy_no_verdict(self):
        finding = {"type": "circular_dependency", "cycle_nature": "runtime"}
        out = enrich_findings(
            "topo.circular",
            {"analyzer": "topo.circular", "findings": [finding], "summary": {}},
            _graph([]),
        )
        item = out["findings"][0]
        self.assertIsNone(item["policy"])
        self.assertEqual(item["attention"]["level"], "notable")

    def test_warn_verdict_lifts_none_to_notable(self):
        rule = {
            "id": "watch-orphans", "type": "unreferenced_file",
            "analyzer": "", "file_pattern": "src/**", "verdict": "warn",
            "reason": "orphans in src need an owner decision",
        }
        matched = match_policy_rule(
            "topo.orphan",
            {"type": "unreferenced_file", "file": "src/dead.py"},
            [rule], ".",
        )
        self.assertEqual(matched["verdict"], "warn")
        self.assertIsNone(match_policy_rule(
            "topo.orphan",
            {"type": "unreferenced_file", "file": "tools/dead.py"},
            [rule], ".",
        ))

    def test_unknown_type_claims_no_attention(self):
        out = enrich_findings(
            "topo.orphan",
            {"analyzer": "topo.orphan",
             "findings": [{"type": "brand_new_signal", "file": "a.py"}],
             "summary": {}},
            _graph([]),
        )
        item = out["findings"][0]
        self.assertEqual(item["attention"]["level"], "none")
        self.assertIn(
            "unclassified_observation:brand_new_signal",
            item["attention"]["reasons"],
        )

    def test_correlation_types_all_classified(self):
        # Formal check 2026-12-22: orphan_with_issues fell to
        # unclassified none, quieter than its constituent
        # signals. Every correlation type the producer emits
        # must carry a declared attention rule.
        from core.observation_schema import enrich_correlations
        # Enumerate producer types from source so a fifth
        # correlation type fails here instead of going silent.
        import re
        from pathlib import Path as _P
        src = _P("core/kernel/inspection.py").read_text()
        region = src[src.index(
            "def _detect_cross_analyzer_correlations"):]
        produced = set(re.findall(
            r'''["']type["']\s*:\s*["']([a-z_]+)["']''', region))
        self.assertEqual(produced, {
            "boundary_isomorphism", "orphan_with_issues",
            "entrypoint_hub", "reach_without_test_path",
        })
        correlations = [
            {"type": "boundary_isomorphism", "file": "a.py",
             "file_b": "b.py", "boundary_a": "x", "boundary_b": "y"},
            {"type": "orphan_with_issues", "file": "a.py"},
            {"type": "entrypoint_hub", "file": "a.py", "fan_in": 3,
             "is_entrypoint": True},
            {"type": "reach_without_test_path", "file": "a.py",
             "fan_in": 3, "is_entrypoint": True},
        ]
        out = enrich_correlations(correlations, _graph([]))
        for item in out:
            reasons = item["attention"]["reasons"]
            self.assertFalse(
                any(r.startswith("unclassified_observation")
                    for r in reasons),
                f"{item['type']} unclassified: {reasons}",
            )
        orphan = next(i for i in out
                      if i["type"] == "orphan_with_issues")
        self.assertEqual(orphan["attention"]["level"], "notable")

    def test_testless_component_size_gate(self):
        def enrich(source_count):
            return enrich_findings(
                "topo.test_reachability",
                {"analyzer": "topo.test_reachability",
                 "findings": [{
                     "type": "testless_component",
                     "component_id": "testless_1",
                     "source_files": [f"f{i}.py" for i in range(source_count)],
                     "source_count": source_count,
                 }],
                 "summary": {}},
                _graph([]),
            )

        small = enrich(1)
        self.assertEqual(small["findings"], [])
        self.assertEqual(len(small["inventory"]), 1)
        island = enrich(3)
        self.assertEqual(len(island["findings"]), 1)
        self.assertEqual(island["findings"][0]["attention"]["level"], "notable")


class CheckGateAndDeltaTests(unittest.TestCase):
    """End-to-end through cmd_check on a tiny fixture project."""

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

    def _write_policy(self, rules):
        cal_dir = self.root / ".plw"
        cal_dir.mkdir(exist_ok=True)
        (cal_dir / "calibration.json").write_text(
            json.dumps({"policy_rules": rules}), encoding="utf-8"
        )

    def test_no_policy_no_verdict_exit_zero(self):
        code, out = self._check()
        self.assertEqual(code, 0)
        self.assertNotIn('"severity"', json.dumps(out))
        self.assertEqual(
            out["unified_summary"]["policy"],
            {"rules_declared": 0, "matched": 0, "matched_findings": 0,
             "matched_inventory": 0, "matched_correlations": 0,
             "verdicts": {"fail": 0, "warn": 0},
             "fail_findings": 0, "fail_inventory": 0,
             "fail_correlations": 0, "warn_findings": 0,
             "warn_inventory": 0, "warn_correlations": 0,
             "stale_count": 0, "stale_fail_count": 0, "stale_rules": []},
        )
        code, _ = self._check("--fail-on-policy")
        self.assertEqual(code, 0)

    def test_fail_policy_gates_only_with_flag(self):
        self._write_policy([CYCLE_RULE])
        code, out = self._check()
        self.assertEqual(code, 0)
        self.assertEqual(
            out["unified_summary"]["policy"]["verdicts"]["fail"], 1
        )
        strong = [
            f for f in out["findings"]
            if (f.get("attention") or {}).get("level") == "strong"
        ]
        self.assertEqual(len(strong), 1)
        self.assertEqual(strong[0]["policy"]["rule_id"], "no-runtime-cycles")
        code, _ = self._check("--fail-on-policy")
        self.assertEqual(code, 2)

    def test_invalid_policy_fails_closed_with_flag(self):
        self._write_policy([{"id": "x", "verdict": "fail",
                             "reason": "long enough reason"}])
        code, out = self._check()
        self.assertEqual(code, 0)
        self.assertFalse(out["unified_summary"]["calibration_valid"])
        code, _ = self._check("--fail-on-policy")
        self.assertEqual(code, 2)

    def test_baseline_delta_raises_new_observation(self):
        code, first = self._check()
        self.assertEqual(code, 0)
        baseline_path = self.root / "baseline.json"
        baseline_path.write_text(json.dumps(first), encoding="utf-8")
        # Same tree vs its own baseline: nothing new, nothing strong.
        code, same = self._check("--baseline", str(baseline_path))
        self.assertEqual(same["delta"]["new_observations"], 0)
        # Empty baseline: the cycle is new -> strong via delta.
        empty_path = self.root / "empty.json"
        empty_path.write_text(
            json.dumps({"findings": [], "reach": []}), encoding="utf-8"
        )
        code, delta_out = self._check("--baseline", str(empty_path))
        self.assertGreaterEqual(delta_out["delta"]["new_observations"], 1)
        strong = [
            f for f in delta_out["findings"]
            if (f.get("attention") or {}).get("level") == "strong"
        ]
        self.assertTrue(
            any(
                "delta:new_vs_baseline" in f["attention"]["reasons"]
                for f in strong
            )
        )

    def test_typo_policy_rule_is_stale_matched_rule_is_not(self):
        typo = dict(CYCLE_RULE, id="typo-rule", analyzer="topo.cirular")
        self._write_policy([CYCLE_RULE, typo])
        code, out = self._check()
        self.assertEqual(code, 0)
        policy = out["unified_summary"]["policy"]
        self.assertEqual(policy["stale_count"], 1)
        self.assertEqual(policy["stale_rules"][0]["rule_id"], "typo-rule")
        self.assertEqual(
            policy["stale_rules"][0]["reason"], "matched_zero_items"
        )
        # Policy staleness joins the calibration stale accounting.
        self.assertEqual(out["unified_summary"]["calibration_stale_count"], 1)
        self.assertEqual(
            out["unified_summary"]["calibration_policy_stale_rules"][0][
                "rule_id"
            ],
            "typo-rule",
        )

    def test_overlapping_policy_rules_are_not_stale(self):
        # Second rule matches the same cycle but loses verdict
        # assignment; staleness is judged by matching, not winning.
        overlap = dict(CYCLE_RULE, id="also-no-cycles", verdict="warn")
        self._write_policy([CYCLE_RULE, overlap])
        code, out = self._check()
        policy = out["unified_summary"]["policy"]
        self.assertEqual(policy["stale_count"], 0)
        self.assertEqual(policy["matched_findings"], 1)
        self.assertEqual(policy["fail_findings"], 1)

    def test_warn_declared_before_fail_still_gates(self):
        # Formal policy check 2026-12-21: first-match let an earlier
        # warn swallow an identical-selector fail (exit 0). The
        # strongest verdict wins regardless of declaration order.
        warn_first = dict(CYCLE_RULE, id="warn-cycles", verdict="warn")
        self._write_policy([warn_first, CYCLE_RULE])
        code, out = self._check("--fail-on-policy")
        self.assertEqual(code, 2)
        policy = out["unified_summary"]["policy"]
        self.assertEqual(policy["fail_findings"], 1)
        self.assertEqual(policy["verdicts"], {"fail": 1, "warn": 0})

    def test_stale_fail_rule_gates_fail_on_policy(self):
        # A fail rule that can never match (typo analyzer) produced
        # no verdict and exited 0; fail-closed means it gates.
        typo = dict(CYCLE_RULE, id="typo-rule", analyzer="topo.cirular")
        self._write_policy([typo])
        code, out = self._check("--fail-on-policy")
        self.assertEqual(code, 2)
        self.assertEqual(
            out["unified_summary"]["calibration_policy_stale_fail_count"], 1
        )
        # Without the flag, check still never fails on observations.
        code, _ = self._check()
        self.assertEqual(code, 0)

    def test_dead_file_pattern_fail_rule_gates(self):
        # File-level staleness: pattern matches zero source files.
        # Judged from paths alone, so even a known analyzer that did
        # not run gates when its fail rule's pattern is dead.
        dead = dict(
            CYCLE_RULE, id="dead-pattern", file_pattern="nope/**/*.py",
        )
        self._write_policy([dead])
        code, out = self._check("--fail-on-policy")
        self.assertEqual(code, 2)
        self.assertEqual(
            out["unified_summary"]["calibration_policy_stale_fail_count"], 1
        )

    def test_stale_warn_rule_does_not_gate(self):
        typo_warn = dict(
            CYCLE_RULE, id="typo-warn", analyzer="topo.cirular",
            verdict="warn",
        )
        self._write_policy([typo_warn])
        code, out = self._check("--fail-on-policy")
        self.assertEqual(code, 0)
        self.assertEqual(
            out["unified_summary"]["calibration_policy_stale_fail_count"], 0
        )

    def test_inventory_verdict_split_and_gates(self):
        # A rule matching inventory (dependency_reach rows) raises
        # those rows and gates --fail-on-policy -- the project
        # declared it -- but the summary split keeps it distinct
        # from observation verdicts.
        rule = {
            "id": "no-reach-rows", "type": "dependency_reach",
            "analyzer": "", "file_pattern": "", "verdict": "fail",
            "reason": "declared inventory gate for the split test",
        }
        self._write_policy([rule])
        code, out = self._check()
        self.assertEqual(code, 0)
        policy = out["unified_summary"]["policy"]
        self.assertEqual(policy["matched_findings"], 0)
        self.assertEqual(policy["fail_findings"], 0)
        self.assertGreater(policy["matched_inventory"], 0)
        self.assertEqual(
            policy["fail_inventory"], policy["matched_inventory"]
        )
        self.assertEqual(policy["stale_count"], 0)
        code, _ = self._check("--fail-on-policy")
        self.assertEqual(code, 2)

    def test_baseline_strong_does_not_gate_fail_on_policy(self):
        # Delta raises strong attention; without a policy verdict the
        # --fail-on-policy exit code stays 0.
        empty_path = self.root / "empty.json"
        empty_path.write_text(
            json.dumps({"findings": [], "reach": []}), encoding="utf-8"
        )
        code, out = self._check(
            "--baseline", str(empty_path), "--fail-on-policy"
        )
        self.assertEqual(code, 0)
        strong = [
            f for f in out["findings"]
            if (f.get("attention") or {}).get("level") == "strong"
        ]
        self.assertTrue(strong)
        self.assertEqual(
            out["unified_summary"]["policy"]["verdicts"]["fail"], 0
        )


if __name__ == "__main__":
    unittest.main()
