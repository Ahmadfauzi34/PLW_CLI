"""Review fixes 2026-12-13 (round 2): observation_id collisions for
aggregated isomorphism entries/correlations, explicit
boundary_isomorphism attention, calibrate status rule_id label.

Falsifiers from rencana-perbaikan-id-2026-12-13.md.
"""

import io
import unittest
from contextlib import redirect_stdout

from core.cli.calibration_cmds import _emit_calibration_result
from core.observation_schema import enrich_correlations, enrich_findings, observation_id


def _graph():
    return {"unresolved_imports": [], "scan_root": ".", "calibration": {"valid": True}}


def _iso(signature):
    return {
        "type": "structural_isomorphism",
        "file": "a/x.ts",
        "files": ["a/x.ts", "b/y.ts"],
        "shape_signature": signature,
        "properties": signature,
        "members": [
            {"name": "User", "file": "a/x.ts"},
            {"name": "UserDTO", "file": "b/y.ts"},
        ],
        "member_count": 2,
        "pair_count": 1,
    }


def _corr(signature, boundary_a="a", boundary_b="b"):
    return {
        "type": "boundary_isomorphism",
        "file": "a/x.ts",
        "file_b": "b/y.ts",
        "boundary_a": boundary_a,
        "boundary_b": boundary_b,
        "shape_signature": signature,
        "member_count": 2,
        "pair_count": 1,
    }


class ObservationIdCollisionTests(unittest.TestCase):
    def test_distinct_signatures_same_files_get_distinct_ids(self):
        a = observation_id("hott.isomorphism", _iso(["id", "name"]))
        b = observation_id("hott.isomorphism", _iso(["currency", "total"]))
        self.assertNotEqual(a, b)

    def test_distinct_signatures_same_boundary_pair_get_distinct_ids(self):
        a = observation_id("cross_analyzer", _corr(["id", "name"]))
        b = observation_id("cross_analyzer", _corr(["currency", "total"]))
        self.assertNotEqual(a, b)

    def test_same_signature_distinct_boundary_pairs_get_distinct_ids(self):
        a = observation_id("cross_analyzer", _corr(["id", "name"], "a", "b"))
        b = observation_id("cross_analyzer", _corr(["id", "name"], "a", "c"))
        self.assertNotEqual(a, b)

    def test_ids_without_new_fields_do_not_move(self):
        # Ids computed from the pre-fix code for types carrying none
        # of shape_signature/boundary_a/boundary_b: subject keys enter
        # only when present, so existing baselines stay valid.
        self.assertEqual(
            observation_id(
                "topo.orphan", {"type": "unreferenced_file", "file": "src/a.ts"}
            ),
            "obs:84128221dd022cdca5d6f8cb5748029cb314b9def65a478df4bcd68854273563",
        )
        self.assertEqual(
            observation_id(
                "topo.circular",
                {
                    "type": "circular_dependency",
                    "files": ["src/a.ts", "src/b.ts"],
                    "cycle": ["src/a.ts", "src/b.ts"],
                },
            ),
            "obs:10e92108a06240e95e52162bafb4979b310ee4455f918cd9d11396d735a38bc9",
        )
        self.assertEqual(
            observation_id(
                "topo.reach",
                {"type": "dependency_reach", "file": "src/a.ts", "fan_in": 3},
            ),
            "obs:43e45fd0f4be42228d02c93c4093dc119a0d0ed08969c07709892691cb89a90b",
        )

    def test_enriched_inventory_ids_distinct_and_evidence_carries_shape(self):
        result = enrich_findings(
            "hott.isomorphism",
            {"findings": [_iso(["id", "name"]), _iso(["currency", "total"])]},
            _graph(),
        )
        inventory = result["inventory"]
        self.assertEqual(len(inventory), 2)
        self.assertNotEqual(
            inventory[0]["observation_id"], inventory[1]["observation_id"]
        )
        for row in inventory:
            self.assertEqual(row["evidence"]["shape_signature"], row["shape_signature"])
            self.assertEqual(row["evidence"]["member_count"], 2)
            self.assertEqual(row["evidence"]["pair_count"], 1)


class BoundaryIsomorphismAttentionTests(unittest.TestCase):
    def test_cross_boundary_is_notable_with_declared_reason(self):
        rows = enrich_correlations([_corr(["id", "name"], "a", "b")], _graph())
        self.assertEqual(rows[0]["attention"]["level"], "notable")
        self.assertEqual(
            rows[0]["attention"]["reasons"],
            ["isomorphic_shape_across_boundaries"],
        )

    def test_same_boundary_is_none_inventory_reason_not_unclassified(self):
        rows = enrich_correlations(
            [_corr(["id", "name"], "android", "android")], _graph()
        )
        self.assertEqual(rows[0]["attention"]["level"], "none")
        self.assertEqual(
            rows[0]["attention"]["reasons"],
            ["isomorphic_shape_same_boundary_inventory"],
        )


class CalibrateStatusRuleIdLabelTests(unittest.TestCase):
    def test_stale_policy_text_names_rule_id(self):
        payload = {
            "status": "ok",
            "stale_count": 1,
            "stale_rules": [{
                "section": "policy_rules",
                "rule_id": "no-dead-pattern",
                "file_pattern": "nope/**",
                "reason": "matched_zero_source_files",
            }],
        }
        out = io.StringIO()
        with redirect_stdout(out):
            _emit_calibration_result(payload, as_json=False, title="PLW Calibrate")
        text = out.getvalue()
        self.assertIn("no-dead-pattern", text)
        self.assertIn("nope/**", text)
        self.assertIn("matched_zero_source_files", text)


if __name__ == "__main__":
    unittest.main()
