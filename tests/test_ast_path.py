#!/usr/bin/env python3
"""A2 ast path tests (symbol graph, shortest call chain).

Stub engine graph (caller -> callee):
  Gamma -> Beta -> Alpha -(nav.target)-> target   (potential chain)
  run -> target                                    (certain, direct)
  Delta -> run -> target  (generic intermediate: not expanded)
  Solo -> Middle -> Leaf                              (certain chain)
  Origin -> Left -> target, Origin -> Right -> target (equal-length
    alternatives; Left has a duplicate call site, not a 3rd chain)
  Source -> NodeA -> target, NodeB/NodeC -> target    (cap truncation
    after NodeA still finds Source: shortest within cap)
  other.Solo -> MidPot -(nav.trailTarget)-> trailTarget (potential,
    processed first)
  pkg.Solo -> MidCert -> trailTarget (certain chain; trailing-name
    endpoint Solo must prefer it, certainty still forced potential)
"""

from __future__ import annotations

import hashlib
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
            {"path": "g.kt", "line": 70, "caller": "Left",
             "callee": "target", "text": "target()"},
            {"path": "g.kt", "line": 71, "caller": "Left",
             "callee": "target", "text": "target()"},
            {"path": "h.kt", "line": 80, "caller": "Right",
             "callee": "target", "text": "target()"},
            {"path": "i.kt", "line": 90, "caller": "NodeA",
             "callee": "target", "text": "target()"},
            {"path": "i.kt", "line": 91, "caller": "NodeB",
             "callee": "target", "text": "target()"},
            {"path": "i.kt", "line": 92, "caller": "NodeC",
             "callee": "target", "text": "target()"},
        ],
        "Left": [
            {"path": "j.kt", "line": 100, "caller": "Origin",
             "callee": "Left", "text": "Left()"},
        ],
        "Right": [
            {"path": "k.kt", "line": 110, "caller": "Origin",
             "callee": "Right", "text": "Right()"},
        ],
        "NodeA": [
            {"path": "l.kt", "line": 120, "caller": "Source",
             "callee": "NodeA", "text": "NodeA()"},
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
            {"path": "d.kt", "line": 40, "caller": "Delta",
             "callee": "run", "text": "run()"},
        ],
        "Leaf": [
            {"path": "e.kt", "line": 50, "caller": "Middle",
             "callee": "Leaf", "text": "Leaf()"},
        ],
        "Middle": [
            {"path": "f.kt", "line": 60, "caller": "Solo",
             "callee": "Middle", "text": "Middle()"},
        ],
        "trailTarget": [
            {"path": "m.kt", "line": 130, "caller": "MidPot",
             "callee": "nav.trailTarget", "text": "nav.trailTarget()"},
            {"path": "m.kt", "line": 131, "caller": "MidCert",
             "callee": "trailTarget", "text": "trailTarget()"},
        ],
        "MidPot": [
            {"path": "n.kt", "line": 140, "caller": "other.Solo",
             "callee": "MidPot", "text": "MidPot()"},
        ],
        "MidCert": [
            {"path": "o.kt", "line": 150, "caller": "pkg.Solo",
             "callee": "MidCert", "text": "MidCert()"},
        ],
    }
    DEFS = {"target": 1, "Alpha": 2, "Beta": 1, "run": 1,
            "Gamma": 1, "Delta": 1, "Leaf": 1, "Middle": 1, "Solo": 1,
            "Left": 1, "Right": 1, "Origin": 1, "NodeA": 1,
            "NodeB": 1, "NodeC": 1, "Source": 1,
            "trailTarget": 1, "MidPot": 1, "MidCert": 1}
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


class PathTestCase(unittest.TestCase):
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

    def path(self, source, target, **kwargs):
        return ce.run_path(self.fixture, source, target, self.stub,
                           "explicit", 30, **kwargs)

    def test_potential_chain_direction_and_labels(self):
        out = self.path("Gamma", "target")
        self.assertTrue(out["ok"])
        self.assertEqual(out["mode"], "path")
        eng = out["engine_result"]
        self.assertTrue(eng["found"])
        # Direction caller -> callee, source first, target last,
        # even though the walk ran backwards from the target.
        self.assertEqual(eng["path"],
                         ["Gamma", "Beta", "Alpha", "target"])
        self.assertEqual(eng["path_length"], 3)
        self.assertEqual(
            [e["resolution"] for e in eng["edges"]],
            ["single_definition", "name_only", "qualified"])
        # Qualified + name_only edges: potential, not proven.
        self.assertEqual(eng["certainty"], "potential")
        self.assertEqual(eng["endpoint_match"], "exact")
        self.assertIn("caller -> callee", eng["direction"])
        self.assertIn("not proof", out["authority_note"])
        self.assertIn("not produced",
                      eng["edge_kind_coverage"]["inherits"])
        self.assertIn("elapsed_ms", eng)
        # Formal check 2026-12-22: generic `run` skipped at
        # depth 1 may hide a shorter chain, so shortest is
        # claimed only within the expanded frontier.
        self.assertEqual(
            eng["status"],
            "shortest_found_within_expanded_frontier")
        self.assertEqual(eng["equal_length_alternatives"], 0)

    def test_certain_chain(self):
        out = self.path("Solo", "Leaf")
        eng = out["engine_result"]
        self.assertEqual(eng["path"], ["Solo", "Middle", "Leaf"])
        self.assertEqual(eng["certainty"], "certain")
        self.assertEqual(
            eng["counts_by_resolution"],
            {"single_definition": 2, "qualified": 0,
             "name_only": 0})

    def test_no_path_states_bounds(self):
        out = self.path("Gamma", "Leaf", depth=3)
        eng = out["engine_result"]
        self.assertFalse(eng["found"])
        self.assertEqual(eng["path"], [])
        self.assertIsNone(eng["certainty"])
        self.assertEqual(eng["status"], "not_found_within_bounds")
        self.assertIsNone(eng["equal_length_alternatives"])
        self.assertIn("not counted",
                      eng["equal_length_alternatives_note"])
        self.assertIn("within depth 3", out["fallback_hint"])
        self.assertIn("does not prove no relation",
                      out["fallback_hint"])

    def test_depth_bound_and_validation(self):
        out = self.path("Gamma", "target", depth=2)
        self.assertFalse(out["engine_result"]["found"])
        with self.assertRaises(ce.EngineError):
            self.path("Gamma", "target", depth=0)
        with self.assertRaises(ce.EngineError):
            self.path("Gamma", "target",
                      depth=ce.PATH_MAX_DEPTH + 1)

    def test_generic_intermediate_not_expanded_declared(self):
        out = self.path("Delta", "target")
        eng = out["engine_result"]
        self.assertFalse(eng["found"])
        self.assertEqual(eng["skipped_generic_expansion"], ["run"])
        # Independent review 2026-12-22: not-found must declare
        # the generic skip may hide the path itself.
        self.assertEqual(
            eng["status"], "not_found_within_expanded_frontier")
        self.assertIn("may hide the path itself",
                      out["fallback_hint"])

    def test_generic_at_found_minus_one_only_hides_equal(self):
        # Origin found at depth 2; generic run skipped at
        # depth 1 can only hide an equal-length alternative.
        out = self.path("Origin", "target")
        eng = out["engine_result"]
        self.assertEqual(eng["status"], "shortest_found")
        self.assertIn("equal-length alternative",
                      out["authority_note"])

    def test_cap_truncates_and_declares(self):
        out = self.path("Gamma", "target", limit=1)
        eng = out["engine_result"]
        self.assertTrue(eng["truncated"])
        self.assertFalse(eng["found"])
        self.assertEqual(eng["status"],
                         "not_found_within_expansion_cap")

    def test_equal_length_alternatives_counted_visible(self):
        # Origin -> Left -> target and Origin -> Right -> target;
        # Left's duplicate call site is not a third chain.
        out = self.path("Origin", "target")
        eng = out["engine_result"]
        self.assertTrue(eng["found"])
        self.assertEqual(eng["path_length"], 2)
        self.assertEqual(eng["equal_length_alternatives"], 1)
        self.assertIn("visible in the expanded",
                      eng["equal_length_alternatives_note"])

    def test_truncated_found_drops_to_within_cap_claim(self):
        # Level 1 expands target (frontier Alpha, run, Left, Right,
        # NodeA, NodeB, NodeC in discovery order); cap 6 lets level 2
        # expand through NodeA and truncates before NodeB/NodeC, and
        # Source is found in the expanded slice.
        out = self.path("Source", "target", limit=6)
        eng = out["engine_result"]
        self.assertTrue(eng["found"])
        self.assertTrue(eng["truncated"])
        self.assertEqual(eng["path"], ["Source", "NodeA", "target"])
        self.assertEqual(eng["status"],
                         "shortest_found_within_expansion_cap")
        self.assertIn("shortest found within expansion cap",
                      out["authority_note"])
        # Alternatives counted only inside the cap.
        self.assertEqual(eng["equal_length_alternatives"], 0)

    def test_trailing_name_prefers_certain_chain(self):
        # other.Solo (potential chain) is processed before
        # pkg.Solo (certain chain); the displayed chain must be
        # the certain one, certainty still forced potential by
        # the trailing-name endpoint match itself.
        out = self.path("Solo", "trailTarget")
        eng = out["engine_result"]
        self.assertTrue(eng["found"])
        self.assertEqual(eng["endpoint_match"], "trailing_name")
        self.assertEqual(eng["path"],
                         ["pkg.Solo", "MidCert", "trailTarget"])
        self.assertEqual(
            [e["resolution"] for e in eng["edges"]],
            ["single_definition", "single_definition"])
        self.assertEqual(eng["certainty"], "potential")

    def test_default_depth_is_four(self):
        self.assertEqual(ce.PATH_DEFAULT_DEPTH, 4)

    def test_same_symbol_trivial_path(self):
        out = self.path("target", "target")
        eng = out["engine_result"]
        self.assertTrue(eng["found"])
        self.assertEqual(eng["path"], ["target"])
        self.assertEqual(eng["path_length"], 0)

    def test_ast_help_teaches_path(self):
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
        self.assertIn("ast path <root> A B", text)
        self.assertIn("potential", text)
        self.assertIn("not a proven chain", text)
        self.assertIn("default depth 4", text)
        self.assertIn("two batch scans per BFS level", text)
        self.assertIn("shortest found within expansion cap", text)
        self.assertIn("equal_length_alternatives", text)


if __name__ == "__main__":
    unittest.main()
