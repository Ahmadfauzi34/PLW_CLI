"""Stage 3 observation surface: inventory split + declared attention."""

import unittest

from core.observation_schema import attention_level, enrich_findings


def _result(findings, analyzer="topo.reach"):
    return {"analyzer": analyzer, "findings": findings, "summary": {}}


class ObservationSchemaTests(unittest.TestCase):
    def test_inventory_leaves_findings_and_attention_is_declared(self):
        reach = {
            "type": "dependency_reach",
            "severity": "info",
            "file": "src/a.py",
            "fan_in": 4,
            "fan_out": 1,
        }
        orphan = {
            "type": "unreferenced_file",
            "severity": "low",
            "file": "src/b.py",
            "observation": "Potentially unreferenced.",
        }
        out = enrich_findings(
            "topo.reach",
            _result([reach]),
            {"unresolved_imports": [{"importer": "src/c.py"}]},
        )
        self.assertEqual(out["findings"], [])
        row = out["inventory"][0]
        self.assertEqual(row["observation_class"], "inventory")
        self.assertEqual(row["attention"], {"level": "none", "reasons": ["inventory"]})
        self.assertEqual(row["model"]["name"], "dependency_reach_inventory")
        self.assertEqual(
            row["confidence"],
            {"basis": "static_import_graph", "unresolved_import_count": 1},
        )
        self.assertTrue(row["observation_id"].startswith("obs:"))
        self.assertIsNone(row["policy"])

        out = enrich_findings("topo.orphan", _result([orphan], "topo.orphan"), {})
        enriched = out["findings"][0]
        for key, value in orphan.items():
            if key == "severity":
                continue
            self.assertEqual(enriched[key], value)
        # Stage 4: legacy severity never reaches the surface.
        self.assertNotIn("severity", enriched)
        self.assertEqual(
            enriched["attention"],
            {"level": "notable", "reasons": ["fan_in_zero_not_entrypoint"]},
        )

    def test_attention_comes_from_rules_not_severity(self):
        cases = [
            ({"type": "circular_dependency", "severity": "high",
              "cycle_nature": "runtime"}, "notable"),
            ({"type": "circular_dependency", "severity": "high",
              "cycle_nature": "type_only", "is_type_only": True}, "none"),
            ({"type": "high_influence_without_test_path", "severity": "medium",
              "fan_in": 5, "reasons": ["is_entrypoint", "high_fan_in"]}, "strong"),
            ({"type": "high_influence_without_test_path", "severity": "medium",
              "fan_in": 2, "reasons": ["high_fan_in"]}, "notable"),
            ({"type": "entrypoint", "severity": "info"}, "none"),
            ({"type": "diamond_dependency", "mutable_convergence": False}, "none"),
            ({"type": "diamond_dependency", "mutable_convergence": True}, "notable"),
        ]
        for finding, level in cases:
            out = enrich_findings("topo.circular", _result([finding]), {})
            items = out["findings"] + out.get("inventory", [])
            self.assertEqual(items[0]["attention"]["level"], level, finding)
            self.assertNotIn(
                "legacy_severity", " ".join(items[0]["attention"]["reasons"])
            )
        # No severity fallback: unenriched items claim no attention.
        self.assertEqual(attention_level({"severity": "high"}), "none")

    def test_observation_id_stable_without_severity(self):
        base = {"type": "unreferenced_file", "file": "a.py", "severity": "low"}
        other_sev = dict(base, severity="high")
        a = enrich_findings("topo.orphan", _result([base]), {})["findings"][0]
        b = enrich_findings("topo.orphan", _result([other_sev]), {})["findings"][0]
        self.assertEqual(a["observation_id"], b["observation_id"])

    def test_existing_model_is_not_clobbered(self):
        finding = {
            "type": "high_influence_without_test_path",
            "severity": "medium",
            "model": "static_test_import_reachability",
        }
        out = enrich_findings("topo.test_reachability", _result([finding]), {})
        self.assertEqual(
            out["findings"][0]["model"], "static_test_import_reachability"
        )

    def test_error_and_empty_results_pass_through(self):
        err = {"error": "boom", "analyzer": "topo.reach"}
        self.assertIs(enrich_findings("topo.reach", err, {}), err)
        empty = _result([])
        self.assertIs(enrich_findings("topo.reach", empty, {}), empty)

    def test_perf_analyzers_have_model_and_honest_confidence_basis(self):
        out = enrich_findings(
            "perf.async",
            _result([{"type": "async_waterfall", "severity": "medium", "file": "a.ts"}]),
            {"unresolved_imports": [{"importer": "b.ts"}]},
        )
        enriched = out["findings"][0]
        self.assertEqual(
            enriched["model"]["name"], "async_waterfall_pattern_heuristic"
        )
        self.assertNotIn("confidence_basis", enriched["model"])
        self.assertEqual(
            enriched["confidence"], {"basis": "code_pattern_heuristic"}
        )
        self.assertEqual(enriched["attention"]["level"], "notable")

    def test_correlations_are_enriched(self):
        from core.observation_schema import enrich_correlations

        corr = [
            {
                "type": "entrypoint_hub",
                "severity": "high",
                "file": "a.py",
                "fan_in": 4,
                "is_entrypoint": True,
                "observation": "Entrypoint hub.",
            }
        ]
        out = enrich_correlations(corr, {"unresolved_imports": []})
        self.assertEqual(out[0]["attention"]["level"], "strong")
        self.assertEqual(out[0]["model"]["name"], "cross_analyzer_correlation")
        self.assertIsNone(out[0]["policy"])
        self.assertEqual(enrich_correlations([], {}), [])

    def test_xanalyze_storeable_stage3(self):
        from bridge.xanalyze import filter_findings_for_memory

        raw = {
            "topo.circular": _result(
                [{"type": "circular_dependency", "severity": "high",
                  "cycle_nature": "runtime", "files": ["a.py", "b.py"]}],
                "topo.circular",
            ),
            "topo.reach": _result(
                [{"type": "dependency_reach", "severity": "info",
                  "file": "b.py", "fan_in": 9}]
            ),
            "topo.test_reachability": _result(
                [{"type": "high_influence_without_test_path",
                  "severity": "medium", "file": "c.py", "fan_in": 2,
                  "reasons": ["high_fan_in"]}],
                "topo.test_reachability",
            ),
        }
        enriched = {
            name: enrich_findings(name, result, {})
            for name, result in raw.items()
        }
        storeable = filter_findings_for_memory(enriched, [])
        self.assertEqual(len(storeable), 1)
        self.assertEqual(storeable[0]["category"], "strong_or_cycle_observation")
        self.assertEqual(storeable[0]["attention"], "notable")


if __name__ == "__main__":
    unittest.main()
