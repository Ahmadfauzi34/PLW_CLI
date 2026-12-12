"""Stage 3 falsifiers: reach surface, SCC dedup, correlations, stale
suppression, health removal, and PR #93/#94/#99 delta replays as
fixtures (full base/head clones for those PRs are not in this repo)."""

import unittest


def _graph(vertices, edges, metadata=None, **extra):
    meta = {}
    for v in vertices:
        meta[v] = {
            "fan_in": sum(1 for _, t in edges if t == v),
            "fan_out": sum(1 for s, _ in edges if s == v),
            "is_entrypoint": False,
            "is_test": False,
        }
    for v, overrides in (metadata or {}).items():
        meta[v].update(overrides)
    graph = {
        "vertices": vertices,
        "edges": [list(e) for e in edges],
        "edge_natures": {},
        "node_metadata": meta,
        "file_map": {},
        "unresolved_imports": [],
    }
    graph.update(extra)
    return graph


class ReachSurfaceTests(unittest.TestCase):
    def test_reach_rows_all_files_with_production_test_split(self):
        from codebase.topology_analyzers import analyze_reach
        from core.observation_schema import enrich_findings

        graph = _graph(
            ["a.py", "b.py", "test_a.py"],
            [("a.py", "b.py"), ("test_a.py", "a.py")],
            {"a.py": {"is_entrypoint": True}, "test_a.py": {"is_test": True}},
        )
        out = enrich_findings("topo.reach", analyze_reach(graph), graph)
        self.assertEqual(out["findings"], [])
        rows = {r["file"]: r for r in out["inventory"]}
        self.assertEqual(set(rows), {"a.py", "b.py", "test_a.py"})
        self.assertEqual(rows["a.py"]["fan_in_test"], 1)
        self.assertEqual(rows["a.py"]["fan_in_production"], 0)
        self.assertTrue(rows["b.py"]["has_test_path"])
        self.assertEqual(out["summary"]["total_files"], 3)
        self.assertIn("fan_in_distribution", out["summary"])

    def test_replay_pr93_new_isolated_entrypoint_and_pr99_fan_in_jump(self):
        from codebase.topology_analyzers import reach_delta, reach_rows

        # PR #93 shape: new JNI entrypoint, fan_in 0 / fan_out 0.
        before = reach_rows(_graph(["main.py"], []))
        after = reach_rows(_graph(
            ["main.py", "bridge.py"], [],
            {"bridge.py": {"is_entrypoint": True}},
        ))
        delta = reach_delta(before, after)
        self.assertEqual(delta["new_isolated_entrypoints"], ["bridge.py"])

        # PR #99 shape: MainThreadCheck fan_in 3 -> 4, no risk finding.
        verts = ["check.py", "a.py", "b.py", "c.py", "d.py"]
        before = reach_rows(_graph(
            verts, [("a.py", "check.py"), ("b.py", "check.py"),
                    ("c.py", "check.py")]))
        after = reach_rows(_graph(
            verts, [("a.py", "check.py"), ("b.py", "check.py"),
                    ("c.py", "check.py"), ("d.py", "check.py")]))
        delta = reach_delta(before, after)
        changed = {d["file"]: d for d in delta["changed"]}
        self.assertEqual(changed["check.py"]["fan_in_before"], 3)
        self.assertEqual(changed["check.py"]["fan_in_after"], 4)

    def test_replay_pr94_test_path_severed(self):
        from codebase.topology_analyzers import analyze_test_reachability, reach_delta, reach_rows

        # ElapsedTextTest -> StreamRows -> Markdown -> CodeBox; PR #94
        # removed the StreamRows -> Markdown import.
        verts = ["test_elapsed.py", "stream.py", "markdown.py", "codebox.py"]
        meta = {"test_elapsed.py": {"is_test": True}}
        before_edges = [("test_elapsed.py", "stream.py"),
                        ("stream.py", "markdown.py"),
                        ("markdown.py", "codebox.py")]
        after_edges = [("test_elapsed.py", "stream.py"),
                       ("markdown.py", "codebox.py")]
        before = _graph(verts, before_edges, meta)
        after = _graph(verts, after_edges, meta)
        delta = reach_delta(reach_rows(before), reach_rows(after))
        self.assertEqual(
            sorted(delta["test_path_lost"]), ["codebox.py", "markdown.py"]
        )
        findings = analyze_test_reachability(after)["findings"]
        no_path = {
            f["file"] for f in findings
            if f["type"] == "high_influence_without_test_path"
        }
        # markdown fan_in 0 after severing: the delta surface, not the
        # absolute finding list, is what shows the break.
        self.assertNotIn("markdown.py", no_path)


class DedupAndRenameTests(unittest.TestCase):
    def test_sheaf_circular_boundary_one_per_scc_and_rename_alias(self):
        from codebase.hott_analyzers import analyze_sheaf

        graph = _graph(
            ["a/x.ts", "b/y.ts", "c/z.ts", "a/index.ts"],
            [("a/x.ts", "b/y.ts"), ("b/y.ts", "a/x.ts"),
             ("b/y.ts", "c/z.ts"), ("c/z.ts", "b/y.ts")],
            boundaries={
                "a": {"barrel": "a/index.ts", "files": ["a/x.ts", "a/index.ts"]},
                "b": {"barrel": None, "files": ["b/y.ts"]},
                "c": {"barrel": None, "files": ["c/z.ts"]},
            },
            file_to_boundary={"a/x.ts": "a", "b/y.ts": "b", "c/z.ts": "c",
                              "a/index.ts": "a"},
            resolved_imports={
                "a/x.ts": ["b/y.ts"],
                "b/y.ts": ["a/x.ts", "c/z.ts"],
                "c/z.ts": ["b/y.ts"],
            },
        )
        out = analyze_sheaf(graph)
        circular = [f for f in out["findings"] if f["type"] == "circular_boundary"]
        self.assertEqual(len(circular), 1)
        self.assertEqual(circular[0]["boundaries"], ["a", "b", "c"])
        direct = [
            f for f in out["findings"]
            if f["type"] == "direct_cross_boundary_import"
        ]
        self.assertTrue(direct)
        self.assertEqual(direct[0]["type_aliases"], ["boundary_violation"])
        self.assertNotIn("violation", direct[0]["observation"].lower())
        self.assertEqual(
            out["summary"]["by_type"]["boundary_violation"], len(direct)
        )


class CorrelationAndHealthTests(unittest.TestCase):
    def test_correlations_derived_from_graph_facts(self):
        from core.kernel.inspection import _detect_cross_analyzer_correlations
        from core.observation_schema import enrich_correlations

        verts = ["ep.py", "hub.py", "a.py", "b.py", "c.py"]
        edges = [("a.py", "ep.py"), ("b.py", "ep.py"), ("c.py", "ep.py"),
                 ("a.py", "hub.py"), ("b.py", "hub.py"), ("c.py", "hub.py")]
        graph = _graph(verts, edges, {"ep.py": {"is_entrypoint": True}})
        analyzer_output = {"results": {
            "topo.orphan": {"findings": []},
            "topo.test_reachability": {
                "findings": [], "unreachable_sources": ["ep.py", "hub.py"],
            },
        }}
        corr = enrich_correlations(
            _detect_cross_analyzer_correlations(graph, analyzer_output), graph
        )
        by_type = {}
        for c in corr:
            by_type.setdefault(c["type"], []).append(c)
        self.assertEqual(len(by_type["entrypoint_high_risk"]), 1)
        self.assertEqual(
            by_type["entrypoint_high_risk"][0]["attention"]["level"], "strong"
        )
        reach_corr = {
            c["file"]: c for c in by_type["change_risk_without_test_path"]
        }
        self.assertEqual(reach_corr["ep.py"]["attention"]["level"], "strong")
        self.assertEqual(reach_corr["hub.py"]["attention"]["level"], "notable")
        self.assertNotIn("risk_score", reach_corr["hub.py"])

    def test_health_score_surface_gone(self):
        import core.kernel.inspection as inspection
        import core.synthesizer as synthesizer

        self.assertFalse(hasattr(inspection, "_compute_topological_health_score"))
        out = synthesizer.synthesize_topological_integrity(
            ".",
            shared_graph={"summary": {"total_files": 1}},
            analyzer_output={"results": {}},
        )
        self.assertNotIn("topological_health_score", out)
        self.assertNotIn("topological_health_score", out["unified_summary"])
        self.assertEqual(out["schema_version"], "4.0.0-kernel")


class StaleSuppressionTests(unittest.TestCase):
    def test_topo_risk_suppression_reads_stale_in_check(self):
        # Legacy rule for the removed analyzer: validation still
        # accepts it, check reports it matched_zero_findings.
        from core.project_calibration import ALLOWED_SUPPRESS_ANALYZERS

        self.assertIn("topo.risk", ALLOWED_SUPPRESS_ANALYZERS)


class ReviewClosureTests(unittest.TestCase):
    def test_inventory_reach_rows_enriched_like_other_inventory(self):
        # Review note 3: reach rows handed over in result["inventory"]
        # (topology surface) must carry the same observation schema
        # as inventory split out of findings, with stable ids.
        from codebase.topology_analyzers import analyze_reach, reach_rows
        from core.observation_schema import enrich_findings

        graph = _graph(["a.py", "b.py"], [("a.py", "b.py")])
        via_inventory = enrich_findings(
            "topo.reach",
            {"findings": [], "inventory": reach_rows(graph)},
            graph,
        )["inventory"]
        via_findings = enrich_findings(
            "topo.reach", analyze_reach(graph), graph
        )["inventory"]
        self.assertEqual(len(via_inventory), 2)
        for row in via_inventory:
            self.assertTrue(row["observation_id"].startswith("obs:"))
            self.assertEqual(row["observation_class"], "inventory")
            self.assertEqual(row["attention"]["level"], "none")
            self.assertIn("model", row)
            self.assertIn("confidence", row)
            self.assertIsNone(row["policy"])
        self.assertEqual(
            {r["file"]: r["observation_id"] for r in via_inventory},
            {r["file"]: r["observation_id"] for r in via_findings},
        )

    def test_truncated_scc_labeled_component_not_witness(self):
        # Review note 4: enumeration truncated before any cycle of
        # this SCC was listed -> component label, no fake witness
        # path, no claimed runtime/type-only nature.
        from unittest import mock

        from codebase.topology_analyzers import analyze_circular
        from core.observation_schema import enrich_findings

        graph = _graph(
            ["a.py", "b.py", "c.py"],
            [("a.py", "b.py"), ("b.py", "c.py"), ("c.py", "a.py")],
        )
        truncated_meta = {
            "cycles": [],
            "cyclic_sccs": [],
            "files_in_cycles": ["a.py", "b.py", "c.py"],
            "truncated": True,
        }
        with mock.patch(
            "codebase.cycle_break.find_directed_cycles_with_metadata",
            return_value=truncated_meta,
        ):
            out = analyze_circular(graph)
        self.assertEqual(len(out["findings"]), 1)
        finding = out["findings"][0]
        self.assertEqual(finding["witness_kind"], "component")
        self.assertEqual(finding["component"], ["a.py", "b.py", "c.py"])
        self.assertEqual(finding["cycle"], [])
        self.assertEqual(finding["cycle_length"], 0)
        self.assertEqual(
            finding["cycle_nature"], "unknown_enumeration_truncated"
        )
        self.assertNotIn("witness:", finding["observation"])
        enriched = enrich_findings("topo.circular", out, graph)
        self.assertEqual(
            enriched["findings"][0]["attention"]["reasons"],
            ["cyclic_scc_enumeration_truncated"],
        )

    def test_real_cycle_witness_kind_cycle(self):
        from codebase.topology_analyzers import analyze_circular

        graph = _graph(
            ["a.py", "b.py"], [("a.py", "b.py"), ("b.py", "a.py")]
        )
        out = analyze_circular(graph)
        self.assertEqual(len(out["findings"]), 1)
        finding = out["findings"][0]
        self.assertEqual(finding["witness_kind"], "cycle")
        self.assertEqual(finding["cycle"][0], finding["cycle"][-1])
        self.assertIn("witness:", finding["observation"])


if __name__ == "__main__":
    unittest.main()
