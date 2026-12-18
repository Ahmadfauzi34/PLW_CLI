#!/usr/bin/env python3
"""Topology perf regression: internal engine batches opt out of graph-miss.

The graph-miss cross-check is a per-name occurrence search for the
`ast callers` answer surface. The topology engine layer queries up
to 300 symbols in one batch; when run_batch_query attached the
cross-check by default, topology paid that search per symbol and
timed out (>180s on a 554-file corpus, review 0.2.59). Internal
batch consumers must not pay it. The default is now off in
run_query/run_batch_query; only the ast callers answer surface
opts in explicitly (unless --no-graph-miss).
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import core.codesearch_engine as ce
import core.topology_engine as te
from core.cli.topology_cmds import _topology_cache_line


class TopologyPerfTestCase(unittest.TestCase):
    def test_internal_batches_disable_graph_miss(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text(
                "class SpecificThing:\n    pass\n\n"
                "def main():\n    return SpecificThing()\n",
                encoding="utf-8",
            )
            calls = []

            def fake_batch(mode, root_path, names, binary, via, timeout_s,
                           **kwargs):
                calls.append((mode, kwargs.get("graph_miss")))
                if mode == "defs":
                    grouped = {
                        name: [{"path": "a.py", "start": 2, "kind": "sig"}]
                        for name in names
                    }
                else:
                    grouped = {name: [] for name in names}
                return {"batch_mode": "batch", "grouped": grouped}

            status = {
                "available": True,
                "binary": "/bin/true",
                "discovered_via": "test",
                "schema": "go16",
                "commit": "abc123",
            }
            with mock.patch.object(te, "doctor_status", return_value=status), \
                    mock.patch.object(te, "run_batch_query", fake_batch):
                layer = te.build_engine_layer(
                    str(root), None, cache_mode="off",
                )
            self.assertTrue(layer.get("available"), layer)
            modes = [mode for mode, _ in calls]
            self.assertIn("defs", modes)
            self.assertIn("callers", modes)
            self.assertIn("related", modes)
            for mode, graph_miss in calls:
                self.assertIs(
                    graph_miss, False,
                    f"internal {mode} batch must opt out of graph-miss",
                )


    def test_graph_miss_defaults_off_internal(self) -> None:
        import inspect
        for fn in (ce.run_query, ce.run_batch_query):
            self.assertIs(
                inspect.signature(fn).parameters["graph_miss"].default,
                False, fn.__name__)

    def test_ast_callers_surface_opts_in(self) -> None:
        # Answer surface still pays: cmd_ast callers passes
        # graph_miss=True; --no-graph-miss and other operations don't.
        import io
        from contextlib import redirect_stdout

        import plw_cli
        seen = []

        def fake_query(mode, root, query, binary, via, timeout_s,
                       limit=None, cache_dir=None, graph_miss=False):
            seen.append((mode, graph_miss))
            return {"ok": True, "mode": mode, "engine": {},
                    "summary": {"total": 0, "shown": 0},
                    "engine_result": {"calls": []}}

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(ce, "discover_codesearch",
                                  return_value=(Path("/bin/true"), "test")), \
                mock.patch.object(ce, "run_query", fake_query), \
                redirect_stdout(io.StringIO()):
            plw_cli.cmd_ast(["callers", tmp, "ownsDraft"])
            plw_cli.cmd_ast(["callers", tmp, "ownsDraft",
                             "--no-graph-miss"])
            plw_cli.cmd_ast(["defs", tmp, "ownsDraft"])
        self.assertEqual(seen, [("callers", True),
                                ("callers", False),
                                ("defs", False)])

    def test_topology_help_and_cache_line_declare_cold(self) -> None:
        import io
        from contextlib import redirect_stdout

        import plw_cli
        buf = io.StringIO()
        try:
            with redirect_stdout(buf):
                plw_cli.cmd_topology(["--help"])
        except SystemExit as exc:
            self.assertEqual(exc.code, 0)
        text = " ".join(buf.getvalue().split())
        self.assertIn("cold run", text)
        self.assertIn("cache hit/miss", text)
        cold = _topology_cache_line(
            {"available": True, "coverage": {"cache_status": "miss"}},
            "auto", 39.0)
        self.assertIn("cold run", cold)
        self.assertIn("39.0s", cold)
        warm = _topology_cache_line(
            {"available": True, "coverage": {"cache_status": "hit"}},
            "auto", 6.0)
        self.assertIn("cache: hit", warm)


if __name__ == "__main__":
    unittest.main()
