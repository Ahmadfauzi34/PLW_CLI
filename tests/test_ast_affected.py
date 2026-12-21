#!/usr/bin/env python3
"""A1 ast affected tests (symbol graph, transitive callers).

Stub engine graph:
  target <- Alpha   (callee nav.target, target has 1 def: qualified,
                     receiver type unproven, Alpha potential)
  target <- run     (generic caller: node, never expanded)
  target <- -       (unknown enclosing caller: terminal, counted)
  Alpha  <- Beta    (Alpha has 2 defs: name_only, Beta potential)
  Beta   <- Gamma   (single_definition edge, potential propagates)
  run    <- ShouldNotAppear (generic expansion is skipped)
  orderTarget <- ParentPot (qualified, potential)
  orderTarget <- ParentCert (single_definition, certain)
  ParentPot/ParentCert <- Shared (same-level upgrade: Shared is
    certain regardless of parent processing order)
  tieTarget <- ParentCert/ParentCertAlt <- Shared (same-certainty
    representative edge is stable across parent processing order)
  lifeTarget <- onCreate <- ShouldNotAppearLife (lifecycle name
    discovered as node, never expanded)
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

import core.codesearch_engine as ce

STUB_SOURCE = textwrap.dedent(
    """\
    #!/usr/bin/env python3
    import json, os, sys
    args = sys.argv[1:]
    if "--version" in args:
        print("codesearch schema=go16 commit=abc123def456 built=unknown go=go1.27.3")
        sys.exit(0)
    CALLS = {
        "target": [
            {"path": "a.kt", "line": 10, "caller": "Alpha",
             "callee": "nav.target", "text": "nav.target()"},
            {"path": "a.kt", "line": 11, "caller": "run",
             "callee": "target", "text": "target()"},
            {"path": "a.kt", "line": 12, "caller": "-",
             "callee": "target", "text": "target()"},
        ],
        "Alpha": [
            {"path": "b.kt", "line": 20, "caller": "Beta",
             "callee": "Alpha", "text": "Alpha()"},
        ],
        "Beta": [
            {"path": "c.kt", "line": 30, "caller": "Gamma",
             "callee": "Beta", "text": "Beta()"},
        ],
        "run": [
            {"path": "d.kt", "line": 40, "caller": "ShouldNotAppear",
             "callee": "run", "text": "run()"},
        ],
        "orderTarget": [
            {"path": "e.kt", "line": 50, "caller": "ParentPot",
             "callee": "nav.orderTarget", "text": "nav.orderTarget()"},
            {"path": "e.kt", "line": 51, "caller": "ParentCert",
             "callee": "orderTarget", "text": "orderTarget()"},
        ],
        "tieTarget": [
            {"path": "e.kt", "line": 55, "caller": "ParentCert",
             "callee": "tieTarget", "text": "tieTarget()"},
            {"path": "e.kt", "line": 56, "caller": "ParentCertAlt",
             "callee": "tieTarget", "text": "tieTarget()"},
        ],
        "ParentPot": [
            {"path": "f.kt", "line": 60, "caller": "Shared",
             "callee": "ParentPot", "text": "ParentPot()"},
        ],
        "ParentCert": [
            {"path": "g.kt", "line": 70, "caller": "Shared",
             "callee": "ParentCert", "text": "ParentCert()"},
        ],
        "ParentCertAlt": [
            {"path": "h.kt", "line": 75, "caller": "Shared",
             "callee": "ParentCertAlt", "text": "ParentCertAlt()"},
        ],
        "deepTarget": [
            {"path": "j.kt", "line": 100, "caller": "DeepX",
             "callee": "nav.deepTarget", "text": "nav.deepTarget()"},
            {"path": "j.kt", "line": 101, "caller": "DeepY",
             "callee": "deepTarget", "text": "deepTarget()"},
        ],
        "DeepY": [
            {"path": "k.kt", "line": 110, "caller": "DeepX",
             "callee": "DeepY", "text": "DeepY()"},
        ],
        "DeepX": [
            {"path": "l.kt", "line": 120, "caller": "DeepChild",
             "callee": "DeepX", "text": "DeepX()"},
        ],
        "lifeTarget": [
            {"path": "h.kt", "line": 80, "caller": "onCreate",
             "callee": "lifeTarget", "text": "lifeTarget()"},
        ],
        "onCreate": [
            {"path": "i.kt", "line": 90,
             "caller": "ShouldNotAppearLife",
             "callee": "onCreate", "text": "super.onCreate()"},
        ],
    }
    if os.environ.get("AFFECTED_ORDER") == "reverse":
        CALLS["orderTarget"] = list(reversed(CALLS["orderTarget"]))
        CALLS["tieTarget"] = list(reversed(CALLS["tieTarget"]))
    DEFS = {"target": 1, "Alpha": 2, "Beta": 1, "run": 1, "Gamma": 1,
            "orderTarget": 1, "ParentPot": 1, "ParentCert": 1,
            "ParentCertAlt": 1, "tieTarget": 1, "Shared": 1,
            "lifeTarget": 1, "onCreate": 5, "deepTarget": 1,
            "DeepX": 1, "DeepY": 1, "DeepChild": 1}
    if "--callers" in args:
        names = args[args.index("--callers") + 1].split(",")
        rows = [dict(r) for n in names for r in CALLS.get(n, [])]
        print(json.dumps({"total": len(rows), "shown": len(rows),
                          "calls": rows, "batch": True}))
        sys.exit(0)
    if "--defs-only" in args:
        names = [a for a in args[args.index("--defs-only") + 1:]
                 if not a.startswith("--")]
        queries = []
        for n in names:
            hits = [{"path": f"{n}.kt", "start": i + 1, "end": i + 1,
                     "score": 1.0, "snippet": n}
                    for i in range(DEFS.get(n, 0))]
            queries.append({"query": n, "total": len(hits), "hits": hits})
        print(json.dumps({"queries": queries}))
        sys.exit(0)
    print(json.dumps({"total": 0, "shown": 0, "hits": []}))
    """
)


class AffectedTestCase(unittest.TestCase):
    def test_affected_edge_sort_key_distinguishes_parent(self):
        shared = {"from": "Shared", "path": "same.kt", "line": 42,
                  "callee": "Parent()", "text": "Parent()"}
        first = {**shared, "to": "ParentA"}
        second = {**shared, "to": "ParentB"}
        self.assertNotEqual(ce._affected_edge_sort_key(first),
                            ce._affected_edge_sort_key(second))
        self.assertLess(ce._affected_edge_sort_key(first),
                        ce._affected_edge_sort_key(second))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.fixture = self.root / "target"
        self.fixture.mkdir()
        (self.fixture / "a.kt").write_text("package a\n")
        self.env_patch = mock.patch.dict(os.environ, {}, clear=False)
        self.env_patch.start()
        for key in ("CODESEARCH_BIN", "CODESEARCH_CACHE_DIR",
                    "CODESEARCH_ALLOW_UNPINNED"):
            os.environ.pop(key, None)
        self.home = self.root / "home"
        self.home.mkdir()
        os.environ["HOME"] = str(self.home)
        for key in ("XDG_CACHE_HOME", "PLW_CACHE_HOME", "PLW_HOME"):
            os.environ.pop(key, None)
        self.stub = self.root / "stub.py"
        self.stub.write_text(STUB_SOURCE)
        self.stub.chmod(self.stub.stat().st_mode
                        | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        digest = hashlib.sha256(self.stub.read_bytes()).hexdigest()
        self.pin = mock.patch.dict(
            ce.PINNED_ENGINE_DIGESTS, {digest: "test stub"})
        self.pin.start()

    def tearDown(self):
        self.pin.stop()
        self.env_patch.stop()
        self.tmp.cleanup()

    def affected(self, query="target", **kwargs):
        return ce.run_affected(self.fixture, query, self.stub,
                               "explicit", 30, **kwargs)

    def test_transitive_nodes_resolution_and_potential(self):
        out = self.affected(depth=3)
        self.assertTrue(out["ok"])
        self.assertEqual(out["mode"], "affected")
        eng = out["engine_result"]
        nodes = {n["symbol"]: n for n in eng["nodes"]}
        self.assertEqual(set(nodes),
                         {"Alpha", "run", "Beta", "Gamma"})
        self.assertNotIn("ShouldNotAppear", nodes)
        self.assertEqual(nodes["Alpha"]["depth"], 1)
        self.assertEqual(nodes["Alpha"]["resolution"], "qualified")
        # Qualified: receiver type unproven, so potential even
        # though the target has exactly one visible definition.
        self.assertEqual(nodes["Alpha"]["certainty"], "potential")
        self.assertEqual(nodes["Beta"]["depth"], 2)
        self.assertEqual(nodes["Beta"]["resolution"], "name_only")
        self.assertEqual(nodes["Beta"]["certainty"], "potential")
        # Single-definition edge, but potential propagates
        # through Beta (and Alpha's qualified edge before it).
        self.assertEqual(nodes["Gamma"]["resolution"],
                         "single_definition")
        self.assertEqual(nodes["Gamma"]["certainty"], "potential")
        self.assertEqual(nodes["Gamma"]["impact_path"],
                         ["target", "Alpha", "Beta", "Gamma"])
        # Only `run` is certain: bare callee, one visible
        # definition, no qualifier problem on its path.
        self.assertEqual(nodes["run"]["resolution"],
                         "single_definition")
        self.assertEqual(nodes["run"]["certainty"], "certain")
        self.assertEqual(eng["counts_by_certainty"],
                         {"certain": 1, "potential": 3})
        self.assertEqual(
            eng["counts_by_resolution"],
            # One edge per node: run + Gamma single_definition,
            # Alpha qualified, Beta name_only. The unknown-caller
            # edge adds no node and is observed separately.
            {"single_definition": 2, "qualified": 1,
             "name_only": 1})
        # Reconciliation: totals and edge counts describe nodes.
        self.assertEqual(
            sum(eng["counts_by_certainty"].values()),
            len(eng["nodes"]))
        self.assertEqual(
            sum(eng["counts_by_resolution"].values()),
            len(eng["nodes"]))
        self.assertEqual(len(eng["edges"]), len(eng["nodes"]))
        self.assertEqual(eng["observed_edge_count"], 1)
        self.assertEqual(
            eng["observed_counts_by_resolution"],
            {"single_definition": 1, "qualified": 0,
             "name_only": 0})
        self.assertEqual(
            eng["observed_edges_no_node"][0]["observed_reason"],
            "unknown_caller")
        # single_definition is defined in the answer itself: one
        # visible definition, not proof of the call target.
        self.assertIn("not proof",
                      eng["resolution_definitions"]
                      ["single_definition"])
        self.assertIn("single_definition means exactly one",
                      out["authority_note"])
        self.assertIn("not proof the call points",
                      out["authority_note"])
        self.assertEqual(eng["unknown_caller_sites"], 1)
        self.assertEqual(eng["skipped_generic_expansion"], ["run"])
        self.assertFalse(eng["truncated"])
        self.assertEqual(out["summary"],
                         {"total": 4, "shown": 4})
        # Edge kinds declared, not assumed.
        coverage = eng["edge_kind_coverage"]
        self.assertIn("not produced", coverage["inherits"])
        self.assertIn("not produced", coverage["implements"])
        self.assertIn("potential", out["authority_note"])

    def test_depth_bounds_walk(self):
        out = self.affected(depth=1)
        eng = out["engine_result"]
        self.assertEqual({n["symbol"] for n in eng["nodes"]},
                         {"Alpha", "run"})
        self.assertEqual(eng["depth_reached"], 1)

    def test_default_depth_is_two(self):
        out = self.affected()
        eng = out["engine_result"]
        self.assertEqual(eng["depth_requested"], 2)
        self.assertEqual(ce.AFFECTED_DEFAULT_DEPTH, 2)
        # Gamma sits at depth 3: only an explicit --depth reaches it.
        self.assertNotIn("Gamma",
                         {n["symbol"] for n in eng["nodes"]})

    def test_cap_truncates_and_declares(self):
        out = self.affected(depth=3, limit=1)
        eng = out["engine_result"]
        self.assertEqual(len(eng["nodes"]), 1)
        self.assertTrue(eng["truncated"])
        self.assertGreater(eng["total_discovered"], 1)
        self.assertEqual(out["summary"]["shown"], 1)

    def test_depth_validation_fail_closed(self):
        with self.assertRaises(ce.EngineError):
            self.affected(depth=0)
        with self.assertRaises(ce.EngineError):
            self.affected(depth=ce.AFFECTED_MAX_DEPTH + 1)

    def test_no_callers_states_boundary(self):
        out = self.affected(query="Gamma", depth=2)
        eng = out["engine_result"]
        self.assertEqual(eng["nodes"], [])
        self.assertIn("ast callers", out["fallback_hint"])

    def test_same_level_upgrade_order_independent(self):
        # Shared is reached through a potential parent and a
        # certain parent at the same depth: certainty, via, and
        # counts must be identical in both processing orders.
        results = []
        for order in ("forward", "reverse"):
            with mock.patch.dict(os.environ,
                                 {"AFFECTED_ORDER": order}):
                out = self.affected(query="orderTarget", depth=2)
            eng = out["engine_result"]
            nodes = {n["symbol"]: n for n in eng["nodes"]}
            self.assertEqual(nodes["Shared"]["certainty"], "certain")
            self.assertEqual(nodes["Shared"]["via"], "ParentCert")
            self.assertEqual(eng["counts_by_certainty"],
                             {"certain": 2, "potential": 1})
            self.assertEqual(
                sum(eng["counts_by_resolution"].values()),
                len(eng["nodes"]))
            # The displaced/duplicate Shared edge is observed,
            # outside the totals, in both orders.
            self.assertEqual(eng["observed_edge_count"], 1)
            self.assertEqual(
                eng["observed_edges_no_node"][0]["from"], "Shared")
            results.append((
                eng["counts_by_certainty"],
                eng["counts_by_resolution"],
                eng["observed_counts_by_resolution"],
                nodes["Shared"]["certainty"],
                nodes["Shared"]["via"],
            ))
        self.assertEqual(results[0], results[1])
    def test_same_level_certain_parent_tie_break_is_order_independent(self):
        # Two certain parents reach Shared at the same depth. The
        # representative edge must be stable even when batch order flips.
        results = []
        for order in ("forward", "reverse"):
            with mock.patch.dict(os.environ, {"AFFECTED_ORDER": order}):
                out = self.affected(query="tieTarget", depth=2)
            eng = out["engine_result"]
            nodes = {n["symbol"]: n for n in eng["nodes"]}
            shared = nodes["Shared"]
            self.assertEqual(shared["certainty"], "certain")
            self.assertEqual(shared["via"], "ParentCert")
            self.assertEqual(shared["path"], "g.kt")
            self.assertEqual(shared["line"], 70)
            self.assertEqual(shared["impact_path"],
                             ["tieTarget", "ParentCert", "Shared"])
            self.assertEqual(eng["observed_edge_count"], 1)
            results.append((
                shared["via"], shared["path"], shared["line"],
                shared["impact_path"], eng["observed_edge_count"],
                eng["counts_by_certainty"], eng["counts_by_resolution"],
            ))
        self.assertEqual(results[0], results[1])

    def test_affected_disables_graph_miss_cross_check(self):
        with mock.patch.object(
                ce, "run_batch_query", wraps=ce.run_batch_query) as batch:
            out = self.affected(depth=2)
        self.assertTrue(out["ok"])
        self.assertTrue(batch.call_args_list)
        self.assertTrue(all(
            call.kwargs.get("graph_miss") is False
            for call in batch.call_args_list
        ))

    def test_lifecycle_name_not_expanded_declared(self):
        out = self.affected(query="lifeTarget", depth=3)
        eng = out["engine_result"]
        self.assertEqual({n["symbol"] for n in eng["nodes"]},
                         {"onCreate"})
        self.assertEqual(eng["skipped_generic_expansion"],
                         ["onCreate"])
        self.assertEqual(eng["observed_edge_count"], 0)
        self.assertEqual(
            sum(eng["counts_by_resolution"].values()),
            len(eng["nodes"]))

    def test_deeper_certain_path_upgrades(self):
        # Formal check 2026-12-22: DeepX is potential at depth 1
        # but has an all-single-definition path DeepX->DeepY->
        # deepTarget within depth; DeepChild inherits through it.
        out = self.affected(query="deepTarget", depth=3)
        nodes = {n["symbol"]: n
                 for n in out["engine_result"]["nodes"]}
        self.assertEqual(nodes["DeepX"]["certainty"], "certain")
        self.assertEqual(nodes["DeepX"]["depth"], 1)
        self.assertEqual(nodes["DeepX"]["impact_path"],
                         ["deepTarget", "DeepY", "DeepX"])
        self.assertEqual(nodes["DeepChild"]["certainty"], "certain")

    def test_ast_help_teaches_affected(self):
        import io
        from contextlib import redirect_stdout

        import plw_cli
        buf = io.StringIO()
        try:
            with redirect_stdout(buf):
                plw_cli.cmd_ast(["--help"])
        except SystemExit as exc:
            self.assertEqual(exc.code, 0)
        text = " ".join(buf.getvalue().split())
        self.assertIn("affected", text)
        self.assertIn("--depth", text)
        self.assertIn("name_only", text)
        self.assertIn("single_definition", text)
        self.assertIn("not proof", text)
        self.assertIn("default 2", text)
        self.assertIn("potential", text)
        self.assertIn("inherits/implements", text)
        self.assertIn("observed_edges_no_node", text)
        self.assertIn("onCreate", text)


if __name__ == "__main__":
    unittest.main()
