"""Coverage manifest: discovered = analyzed + excluded + failed, honestly.

The block exists so "no findings" cannot read the same as "the file
was never seen" or "clean because suppressed". Definitions are
declared in the block itself; these tests pin the invariant, the
per-reason accounting, analyzers_not_run, suppressions_applied, the
partial-status behavior change, and cache-hit identity.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.kernel.inspection import _coverage_summary, kernel_analyze
from core.shared_graph import _coverage_block, build_shared_graph


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _mixed_repo(root: Path) -> None:
    _write(root, "src/a.ts", "export const a = 1;\n")
    _write(root, "src/b.ts", "import { a } from './a';\nexport const b = a;\n")
    _write(root, "src/lonely.ts", "export const lonely = 1;\n")
    _write(root, "src/excluded.ts", "export const ex = 1;\n")
    _write(root, "src/types.d.ts", "declare const x: number;\n")
    _write(root, "broken.py", "def broken(:\n")
    _write(root, "notes.md", "# hi\n")
    _write(root, "node_modules/x.ts", "export const x = 1;\n")
    _write(root, ".hidden/y.ts", "export const y = 1;\n")
    os.symlink(root / "nope.ts", root / "ghost.ts")
    _write(root, ".plw/calibration.json", json.dumps({
        "schema_version": "plw-project-calibration-v1",
        "exclude_paths": [{
            "pattern": "src/excluded.ts",
            "reason": "generated stub excluded for test",
        }],
        "suppress_findings": [{
            "analyzer": "topo.orphan",
            "file_pattern": "src/lonely.ts",
            "reason": "lonely file is a declared entry shim",
        }],
    }))


class CoverageManifestTests(unittest.TestCase):
    def test_mixed_fixture_counts_and_invariant(self) -> None:
        with tempfile.TemporaryDirectory(prefix="plw_cov_") as tmp:
            root = Path(tmp)
            _mixed_repo(root)
            res = kernel_analyze(str(root), output_mode="summary")
            summary = res["unified_summary"]
            cov = summary["coverage"]

            # Candidates: a, b, lonely, excluded, types.d.ts,
            # broken.py, ghost.ts. node_modules/.hidden pruned before
            # counting (declared), notes.md outside the definition.
            self.assertEqual(cov["files_discovered"], 7)
            self.assertEqual(cov["files_analyzed"], 3)
            self.assertEqual(cov["files_excluded"], 2)
            self.assertEqual(cov["files_failed"], 2)
            self.assertEqual(
                cov["files_discovered"],
                cov["files_analyzed"] + cov["files_excluded"] + cov["files_failed"],
            )
            self.assertTrue(cov["accounting_available"])
            self.assertIn("node_modules", cov["ignore_dirs"])
            self.assertTrue(cov["dot_dirs_pruned"])
            self.assertEqual(
                cov["excluded_by_reason"]["declaration_file"]["examples"],
                ["src/types.d.ts"],
            )
            self.assertEqual(
                cov["excluded_by_reason"]["calibration_exclude_paths"]["count"], 1
            )
            self.assertEqual(
                cov["failed_by_reason"]["parse_failed"]["examples"], ["broken.py"]
            )
            self.assertEqual(
                cov["failed_by_reason"]["stat_failed"]["examples"], ["ghost.ts"]
            )
            self.assertEqual(cov["unsupported_extension"]["count"], 1)
            self.assertEqual(cov["unsupported_extension"]["examples"], ["notes.md"])
            self.assertIn("python_ast_only", cov["parse_failure_detection"])
            # Parse-failed file stays a graph node; failed is only
            # the coverage count. Declared in the definition.
            self.assertIn("remains a graph node", cov["definition"])
            self.assertIn("edges may be empty", cov["definition"])
            # Behavior change: failed files make status partial even
            # though every analyzer succeeded.
            self.assertEqual(summary["analysis_status"], "partial")
            self.assertEqual(summary["analyzers_failed"], 0)

    def test_analyzers_not_run_and_suppressions_applied(self) -> None:
        with tempfile.TemporaryDirectory(prefix="plw_cov_") as tmp:
            root = Path(tmp)
            _mixed_repo(root)
            res = kernel_analyze(str(root), output_mode="summary")
            cov = res["unified_summary"]["coverage"]

            not_run = {e["analyzer"]: e["reason"] for e in cov["analyzers_not_run"]}
            for perf in ("perf.async", "perf.cache", "perf.deopt", "perf.gc"):
                self.assertEqual(not_run[perf], "not_requested_opt_in")
            self.assertNotIn("topo.orphan", not_run)

            applied = cov["suppressions_applied"]
            self.assertEqual(applied["count"], 1)
            self.assertEqual(applied["total"], 1)
            self.assertEqual(applied["items_returned"], 1)
            self.assertFalse(applied["truncated"])
            item = applied["items"][0]
            self.assertEqual(item["analyzer"], "topo.orphan")
            self.assertEqual(item["file_pattern"], "src/lonely.ts")
            self.assertEqual(item["file"], "src/lonely.ts")
            self.assertEqual(item["type"], "unreferenced_file")
            self.assertIn("rule_type", item)

    def test_unknown_analyzer_is_listed_not_vanished(self) -> None:
        with tempfile.TemporaryDirectory(prefix="plw_cov_") as tmp:
            root = Path(tmp)
            _write(root, "src/a.ts", "export const a = 1;\n")
            res = kernel_analyze(
                str(root),
                analyzer_names=["topo.orphan", "nope.missing"],
                output_mode="summary",
            )
            cov = res["unified_summary"]["coverage"]
            not_run = {e["analyzer"]: e["reason"] for e in cov["analyzers_not_run"]}
            self.assertEqual(not_run["nope.missing"], "unknown_analyzer")
            self.assertEqual(not_run["topo.circular"], "not_requested")
            self.assertNotIn("topo.orphan", not_run)
            # No suppression: empty list surface, not absent.
            self.assertEqual(cov["suppressions_applied"]["count"], 0)
            self.assertEqual(cov["suppressions_applied"]["items_returned"], 0)
            self.assertEqual(cov["suppressions_applied"]["items"], [])

    def test_clean_repo_complete_and_invariant(self) -> None:
        with tempfile.TemporaryDirectory(prefix="plw_cov_") as tmp:
            root = Path(tmp)
            _write(root, "src/a.ts", "export const a = 1;\n")
            _write(root, "src/b.ts", "import { a } from './a';\nexport const b = a;\n")
            res = kernel_analyze(str(root), output_mode="summary")
            summary = res["unified_summary"]
            cov = summary["coverage"]
            self.assertEqual(summary["analysis_status"], "complete")
            self.assertEqual(cov["files_discovered"], 2)
            self.assertEqual(cov["files_analyzed"], 2)
            self.assertEqual(cov["files_excluded"], 0)
            self.assertEqual(cov["files_failed"], 0)
            self.assertEqual(cov["unsupported_extension"]["count"], 0)

    def test_cache_hit_coverage_identical(self) -> None:
        from core.kernel import runtime as kernel_rt

        prev_mode = kernel_rt._ACTIVE_GRAPH_CACHE_MODE
        kernel_rt._set_graph_cache_mode("auto")
        try:
            with tempfile.TemporaryDirectory(prefix="plw_cov_") as tmp:
                root = Path(tmp)
                _mixed_repo(root)
                first = kernel_analyze(str(root), output_mode="summary")
                second = kernel_analyze(str(root), output_mode="summary")
                self.assertEqual(
                    first["unified_summary"]["coverage"],
                    second["unified_summary"]["coverage"],
                )
                self.assertEqual(second["graph_cache"].get("status"), "hit")
        finally:
            kernel_rt._set_graph_cache_mode(prev_mode)

    def test_overlapping_reasons_counted_once_per_category(self) -> None:
        # types.d.ts matches two excluded reasons; ghost.ts matches
        # two failed reasons; broken.py is calibration-excluded AND
        # parse-failed (excluded wins) while still a graph node.
        root = "/repo"
        cov = _coverage_block(
            scan_root_norm=root,
            accounting={
                "candidate_files": 4,
                "excluded": {"declaration_file": [f"{root}/src/types.d.ts"]},
                "failed": {"stat_failed": [f"{root}/ghost.ts"]},
                "unsupported_extension_count": 0,
                "unsupported_extension_examples": [],
                "ignore_dirs": ["node_modules"],
            },
            collect_facts={
                "excluded": {},
                "failed": {},
                "read_failed": [f"{root}/ghost.ts"],
                "parse_failed": [f"{root}/broken.py"],
            },
            excluded_by_calibration=[
                f"{root}/src/types.d.ts",
                f"{root}/broken.py",
            ],
            graph_files=[f"{root}/src/a.ts", f"{root}/broken.py"],
            ignore_dirs={"node_modules"},
        )
        self.assertEqual(cov["files_discovered"], 4)
        self.assertEqual(cov["files_analyzed"], 1)
        self.assertEqual(cov["files_excluded"], 2)
        self.assertEqual(cov["files_failed"], 1)
        self.assertEqual(
            cov["files_discovered"],
            cov["files_analyzed"] + cov["files_excluded"] + cov["files_failed"],
        )
        # Per-reason counts stay multi-label, declared in definition.
        self.assertEqual(cov["excluded_by_reason"]["declaration_file"]["count"], 1)
        self.assertEqual(
            cov["excluded_by_reason"]["calibration_exclude_paths"]["count"], 2
        )
        self.assertEqual(cov["failed_by_reason"]["stat_failed"]["count"], 1)
        self.assertEqual(cov["failed_by_reason"]["read_failed"]["count"], 1)
        self.assertNotIn("parse_failed", cov["failed_by_reason"])
        self.assertIn("multi-label", cov["definition"])

    def test_suppressions_applied_truncation_labels(self) -> None:
        entries = [
            {
                "analyzer": "topo.orphan",
                "rule_type": "suppress_findings",
                "file_pattern": f"src/f{i}.ts",
                "type": "unreferenced_file",
                "target": f"src/f{i}.ts",
            }
            for i in range(101)
        ]
        cov = _coverage_summary(
            {"coverage": {"files_discovered": 0}},
            {"results": {"topo.orphan": {"summary": {
                "calibrated_suppressed": entries,
            }}}, "errors": {}},
            None,
        )
        applied = cov["suppressions_applied"]
        self.assertEqual(applied["count"], 101)
        self.assertEqual(applied["total"], 101)
        self.assertEqual(applied["items_returned"], 100)
        self.assertEqual(len(applied["items"]), 100)
        self.assertTrue(applied["truncated"])

    def test_read_failure_counted_failed(self) -> None:
        with tempfile.TemporaryDirectory(prefix="plw_cov_") as tmp:
            root = Path(tmp)
            _write(root, "src/a.ts", "export const a = 1;\n")
            _write(root, "src/b.ts", "export const b = 2;\n")
            real_read = None
            import core.shared_graph as sg

            real_read = sg._read_file

            def flaky(path: str):
                if path.endswith("b.ts"):
                    return None
                return real_read(path)

            with mock.patch.object(sg, "_read_file", flaky):
                graph = build_shared_graph(str(root))
            cov = graph["coverage"]
            self.assertEqual(cov["files_discovered"], 2)
            self.assertEqual(cov["files_analyzed"], 1)
            self.assertEqual(cov["files_failed"], 1)
            self.assertEqual(
                cov["failed_by_reason"]["read_failed"]["examples"], ["src/b.ts"]
            )


class InvariantHoldsTests(unittest.TestCase):
    """Formal check 2026-12-21: invariant verified, not assumed."""

    def test_consistent_accounting_holds(self) -> None:
        block = _coverage_block(
            scan_root_norm="/r",
            accounting={
                "candidate_files": 3,
                "excluded": {"r": ["/r/2"]},
                "failed": {"r": ["/r/2", "/r/3"]},
            },
            collect_facts={},
            excluded_by_calibration=[],
            graph_files=["/r/1"],
            ignore_dirs=set(),
        )
        self.assertTrue(block["invariant_holds"])

    def test_inconsistent_candidate_is_visible(self) -> None:
        block = _coverage_block(
            scan_root_norm="/r",
            accounting={
                "candidate_files": 5,
                "excluded": {},
                "failed": {},
            },
            collect_facts={},
            excluded_by_calibration=[],
            graph_files=["/r/1"],
            ignore_dirs=set(),
        )
        self.assertFalse(block["invariant_holds"])
        summary = _coverage_summary(
            {"coverage": block, "summary": {"total_files": 1}},
            {"results": {}, "errors": {}},
            None,
        )
        self.assertEqual(len(summary["warnings"]), 1)
        self.assertIn("coverage invariant broken", summary["warnings"][0])

    def test_config_invariant_and_healthy_graph(self) -> None:
        with tempfile.TemporaryDirectory(prefix="plw_cov_") as tmp:
            root = Path(tmp)
            _mixed_repo(root)
            graph = build_shared_graph(str(root))
            self.assertTrue(graph["coverage"]["invariant_holds"])
            self.assertTrue(
                graph["coverage"]["config"]["invariant_holds"])
            summary = _coverage_summary(
                graph, {"results": {}, "errors": {}}, None)
            self.assertEqual(summary["warnings"], [])


if __name__ == "__main__":
    unittest.main()
