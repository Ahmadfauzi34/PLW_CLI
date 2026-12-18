#!/usr/bin/env python3
"""Graph-miss cross-check tests (PR2 Graphify steal).

`ast callers` is structural; occurrences it cannot see (method
references, callback values) must surface at the answer point as
unverified candidates — capped, method stated, generic names skipped
with the reason declared. Stub engine: --callers returns one covered
row; plain search (--all) returns chunk hits whose snippets carry
the occurrences.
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
    if os.environ.get("STUB_ARGS_LOG"):
        with open(os.environ["STUB_ARGS_LOG"], "a", encoding="utf-8") as f:
            f.write(json.dumps(args) + "\\n")
    if "--callers" in args:
        names = args[args.index("--callers") + 1].split(",")
        rows = [{"path": "a.kt", "line": 3, "caller": "main",
                 "callee": n} for n in names if n]
        out = {"total": len(rows), "shown": len(rows), "calls": rows}
        if os.environ.get("STUB_BATCH") == "1":
            out["batch"] = True
        print(json.dumps(out))
        sys.exit(0)
    # plain search (--all): last positional before --json is the name
    name = [a for a in args if not a.startswith("--")][-1]
    if os.environ.get("STUB_SEARCH_FAIL") == "1":
        print("search exploded", file=sys.stderr)
        sys.exit(2)
    if name == "SpecificThing":
        snippet = "\\n".join(f"SpecificThing() // {i}" for i in range(30))
        hits = [{"path": "b.kt", "start": 1, "end": 30, "score": 1.0,
                 "snippet": snippet}]
    else:
        snippet = "\\n".join([
            "package a",                                  # 1
            f"fun {name}(x: Int) = x > 0",                # 2 definition
            f"val ok = {name}(1)",                        # 3 covered call row
            f"val kept = stack.none(::{name})",           # 4 reference
            f"register({name})",                          # 5 reference-shaped
            f"// TODO: rename {name} later",              # 6 mention
            f"val other = {name}Extra(1)",                # 7 word boundary: no
            f"fun AppNavigator.{name}(id: String) {{}}",  # 8 extension def
        ])
        # Overlapping second chunk repeats lines 4-7: dedupe must hold.
        overlap = "\\n".join(snippet.split("\\n")[3:])
        hits = [
            {"path": "a.kt", "start": 1, "end": 8, "score": 1.0,
             "snippet": snippet},
            {"path": "a.kt", "start": 4, "end": 8, "score": 0.5,
             "snippet": overlap},
        ]
    print(json.dumps({"total": len(hits), "shown": len(hits), "hits": hits}))
    """
)


class GraphMissTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.fixture = self.root / "target"
        self.fixture.mkdir()
        (self.fixture / "a.kt").write_text("package a\n")
        self.env_patch = mock.patch.dict(os.environ, {}, clear=False)
        self.env_patch.start()
        for key in ("CODESEARCH_BIN", "CODESEARCH_CACHE_DIR",
                    "CODESEARCH_ALLOW_UNPINNED", "STUB_BATCH",
                    "STUB_SEARCH_FAIL", "STUB_ARGS_LOG"):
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

    def callers(self, name="ownsDraft", **kwargs):
        # Answer-surface opt-in, as ast_cmds does: run_query defaults
        # graph_miss off so internal consumers never pay per symbol.
        kwargs.setdefault("graph_miss", True)
        return ce.run_query("callers", self.fixture, name, self.stub,
                            "explicit", 30, **kwargs)

    def test_missed_occurrences_are_unverified_candidates(self):
        out = self.callers()
        gm = out["graph_miss"]
        self.assertIn("unverified", gm["authority"])
        self.assertIn("--all", gm["method"])
        entry = gm["by_name"]["ownsDraft"]
        self.assertEqual(entry["status"], "checked")
        # Covered call (line 3), definition (2) and word-boundary
        # non-match (7) excluded; overlap deduped.
        self.assertEqual(
            [(c["line"], c["kind"]) for c in entry["candidates"]],
            [(4, "reference_shaped"), (5, "reference_shaped"),
             (6, "mention")],
        )
        self.assertTrue(all(
            c["verification"] == "unverified_candidate"
            for c in entry["candidates"]))
        self.assertEqual(entry["total_candidates"], 3)
        self.assertEqual(entry["candidate_counts_by_kind"], {
            "call_shaped": 0, "reference_shaped": 2, "mention": 1})
        self.assertFalse(entry["truncated"])
        self.assertEqual(entry["definition_occurrences_excluded"], 2)
        # Labeled pattern-only, not a complete definition census.
        note = entry["definition_occurrences_excluded_note"]
        self.assertIn("common definition pattern", note)
        self.assertIn("not a complete", note)
        self.assertIn("common definition pattern", gm["method"])
        # Call rows themselves do not move.
        self.assertEqual(out["summary"]["total"], 1)

    def test_generic_name_skipped_declared_no_search(self):
        log = self.root / "args.log"
        os.environ["STUB_ARGS_LOG"] = str(log)
        out = self.callers("update")
        entry = out["graph_miss"]["by_name"]["update"]
        self.assertEqual(entry["status"], "skipped")
        self.assertIn("generic", entry["reason"])
        self.assertEqual(entry["candidates"], [])
        invocations = [json.loads(ln) for ln in
                       log.read_text().splitlines() if ln.strip()]
        self.assertFalse(any("--all" in a for a in invocations),
                         invocations)

    def test_cap_states_total_and_truncation(self):
        out = self.callers("SpecificThing")
        entry = out["graph_miss"]["by_name"]["SpecificThing"]
        self.assertEqual(entry["total_candidates"], 30)
        self.assertEqual(entry["shown"], ce.GRAPH_MISS_CAP)
        self.assertEqual(len(entry["candidates"]), ce.GRAPH_MISS_CAP)
        self.assertTrue(entry["truncated"])
        # Composition survives truncation: pre-cap per-kind totals.
        self.assertEqual(entry["candidate_counts_by_kind"], {
            "call_shaped": 30, "reference_shaped": 0, "mention": 0})
        self.assertEqual(
            sum(entry["candidate_counts_by_kind"].values()),
            entry["total_candidates"])

    def test_no_graph_miss_declared_disabled_no_search(self):
        log = self.root / "args.log"
        os.environ["STUB_ARGS_LOG"] = str(log)
        out = self.callers(graph_miss=False)
        gm = out["graph_miss"]
        self.assertEqual(gm["status"], "disabled")
        self.assertIn("--no-graph-miss", gm["authority"])
        entry = gm["by_name"]["ownsDraft"]
        self.assertEqual(entry["status"], "disabled")
        self.assertIn("--no-graph-miss", entry["reason"])
        self.assertEqual(entry["candidates"], [])
        invocations = [json.loads(ln) for ln in
                       log.read_text().splitlines() if ln.strip()]
        self.assertFalse(any("--all" in a for a in invocations),
                         invocations)
        # Batch opt-out declares per name too.
        os.environ["STUB_BATCH"] = "1"
        out = ce.run_batch_query(
            "callers", self.fixture, ["ownsDraft", "update"],
            self.stub, "explicit", 30, graph_miss=False)
        by_name = out["graph_miss"]["by_name"]
        self.assertEqual(by_name["ownsDraft"]["status"], "disabled")
        self.assertEqual(by_name["update"]["status"], "disabled")

    def test_default_internal_query_does_not_pay_crosscheck(self):
        # No opt-in: disabled declared, no occurrence search run.
        log = self.root / "args.log"
        os.environ["STUB_ARGS_LOG"] = str(log)
        out = ce.run_query("callers", self.fixture, "ownsDraft",
                           self.stub, "explicit", 30)
        self.assertEqual(out["graph_miss"]["status"], "disabled")
        os.environ["STUB_BATCH"] = "1"
        out = ce.run_batch_query(
            "callers", self.fixture, ["ownsDraft"],
            self.stub, "explicit", 30)
        self.assertEqual(
            out["graph_miss"]["by_name"]["ownsDraft"]["status"],
            "disabled")
        invocations = [json.loads(ln) for ln in
                       log.read_text().splitlines() if ln.strip()]
        self.assertFalse(any("--all" in a for a in invocations),
                         invocations)

    def test_ast_help_states_opt_out_and_definition_label(self):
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
        self.assertIn("--no-graph-miss", text)
        self.assertIn("on by default", text)
        self.assertIn("common definition pattern", text)

    def test_failed_crosscheck_declared_unavailable(self):
        os.environ["STUB_SEARCH_FAIL"] = "1"
        out = self.callers()
        self.assertTrue(out["ok"])  # answer stands, boundary declared
        entry = out["graph_miss"]["by_name"]["ownsDraft"]
        self.assertEqual(entry["status"], "unavailable")
        self.assertIn("search exploded", entry["error"])

    def test_batch_callers_crosschecks_each_name(self):
        os.environ["STUB_BATCH"] = "1"
        out = ce.run_batch_query(
            "callers", self.fixture, ["ownsDraft", "update"],
            self.stub, "explicit", 30, graph_miss=True)
        by_name = out["graph_miss"]["by_name"]
        self.assertEqual(by_name["ownsDraft"]["status"], "checked")
        self.assertEqual(by_name["ownsDraft"]["total_candidates"], 3)
        self.assertEqual(by_name["update"]["status"], "skipped")

    def test_limit_sliced_call_row_not_a_candidate(self):
        # limit=0 slices the only call row out of the answer; its
        # line must not reappear as a graph-miss candidate.
        out = self.callers(limit=0)
        self.assertEqual(out["engine_result"]["calls"], [])
        lines = [c["line"] for c in
                 out["graph_miss"]["by_name"]["ownsDraft"]["candidates"]]
        self.assertNotIn(3, lines)


if __name__ == "__main__":
    unittest.main()
