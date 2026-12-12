"""Stage 2 observation schema: additive fields + consumer migration."""

import unittest

from core.observation_schema import attention_level, enrich_findings


def _result(findings):
    return {"analyzer": "topo.risk", "findings": findings, "summary": {}}


class ObservationSchemaTests(unittest.TestCase):
    def test_enrichment_is_additive_and_maps_attention_mechanically(self):
        finding = {
            "type": "change_risk",
            "severity": "medium",
            "file": "src/a.py",
            "fan_in": 4,
            "reasons": ["high_fan_in"],
            "observation": "File 'src/a.py': change risk.",
        }
        out = enrich_findings(
            "topo.risk",
            _result([finding]),
            {"unresolved_imports": [{"importer": "src/b.py"}]},
        )
        enriched = out["findings"][0]
        # Legacy fields untouched.
        for key, value in finding.items():
            self.assertEqual(enriched[key], value)
        self.assertEqual(
            enriched["evidence"],
            {"file": "src/a.py", "fan_in": 4, "reasons": ["high_fan_in"]},
        )
        self.assertEqual(enriched["model"]["name"], "dependency_reach_scoring")
        self.assertEqual(
            enriched["confidence"],
            {"basis": "static_import_graph", "unresolved_import_count": 1},
        )
        self.assertEqual(
            enriched["attention"],
            {"level": "notable", "reasons": ["legacy_severity:medium"]},
        )
        self.assertIsNone(enriched["policy"])

    def test_attention_mapping_covers_all_legacy_severities(self):
        cases = {
            "critical": "strong",
            "high": "strong",
            "error": "strong",
            "medium": "notable",
            "low": "none",
            "info": "none",
        }
        for severity, level in cases.items():
            out = enrich_findings(
                "topo.circular",
                _result([{"type": "circular_dependency", "severity": severity}]),
                {},
            )
            self.assertEqual(out["findings"][0]["attention"]["level"], level)
            self.assertEqual(attention_level(out["findings"][0]), level)
            # Unenriched findings fall back to the same mapping.
            self.assertEqual(attention_level({"severity": severity}), level)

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
        err = {"error": "boom", "analyzer": "topo.risk"}
        self.assertIs(enrich_findings("topo.risk", err, {}), err)
        empty = _result([])
        self.assertIs(enrich_findings("topo.risk", empty, {}), empty)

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

    def test_correlations_are_enriched(self):
        from core.observation_schema import enrich_correlations

        corr = [
            {
                "type": "orphan_with_issues",
                "severity": "high",
                "file": "a.py",
                "observation": "Orphan file 'a.py' has high/medium finding.",
            }
        ]
        out = enrich_correlations(corr, {"unresolved_imports": []})
        self.assertEqual(out[0]["attention"]["level"], "strong")
        self.assertEqual(out[0]["model"]["name"], "cross_analyzer_correlation")
        self.assertEqual(out[0]["evidence"], {"file": "a.py"})
        self.assertIsNone(out[0]["policy"])
        self.assertEqual(enrich_correlations([], {}), [])

    def test_xanalyze_filter_equivalence(self):
        from bridge.xanalyze import filter_findings_for_memory

        raw = {
            "topo.circular": _result(
                [{"type": "circular_dependency", "severity": "high", "file": "a.py"}]
            ),
            "topo.risk": _result(
                [
                    {"type": "change_risk", "severity": "medium", "file": "b.py"},
                    {"type": "change_risk", "severity": "low", "file": "c.py"},
                    {"type": "other", "severity": "medium", "file": "d.py"},
                ]
            ),
        }
        enriched = {
            name: enrich_findings(name, result, {})
            for name, result in raw.items()
        }
        before = filter_findings_for_memory(raw, [])
        after = filter_findings_for_memory(enriched, [])
        key = lambda items: sorted(
            (i["source_analyzer"], i["finding_type"], i["file"], i["category"])
            for i in items
        )
        self.assertEqual(key(before), key(after))
        self.assertEqual(
            sorted(i["attention"] for i in after), ["notable", "strong"]
        )


if __name__ == "__main__":
    unittest.main()
