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
    import json, sys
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
    }
    DEFS = {"target": 1, "Alpha": 2, "Beta": 1, "run": 1, "Gamma": 1}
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
            # 3 single_definition edges: run, the unknown-caller
            # site, and Gamma.
            {"single_definition": 3, "qualified": 1,
             "name_only": 1})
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


if __name__ == "__main__":
    unittest.main()
