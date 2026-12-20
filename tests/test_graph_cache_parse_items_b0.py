#!/usr/bin/env python3
"""Perf B0: parse_items in graph cache records (grill 2026-12-20).

A cache hit used to re-run parse_imports_with_nature for every file
because records stored only raw import strings. Records now carry
the full parse items (a pure function of content+path) under cache
schema v5, and the parser version is hashed from the producing
modules' source — never a hand-maintained string.

Falsifier from the grill: cache-hit graph identical to --cache-mode
off except scan_timestamp/cache metrics, including a partial hit
after touching one file and after changing calibration.
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
import unittest
from unittest import mock

import core.graph_cache as gc


def _write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def _strip_volatile(obj):
    if isinstance(obj, dict):
        return {
            k: _strip_volatile(v)
            for k, v in obj.items()
            if k not in ("scan_timestamp", "cache", "timestamp")
        }
    if isinstance(obj, list):
        return [_strip_volatile(v) for v in obj]
    return obj


class GraphCacheParseItemsB0Tests(unittest.TestCase):
    def _fixture(self, root):
        _write(root, "a.py", "import os\nfrom b import thing\n\nprint(thing)\n")
        _write(root, "b.py", "thing = 1\n")
        _write(root, "src/main.ts",
               "import { helper } from './helper';\nhelper();\n")
        _write(root, "src/helper.ts", "export function helper() {}\n")
        _write(root, "Main.kt",
               "package com.example\nimport com.example.Helper\n"
               "class Main { val h = Helper() }\n")
        _write(root, "Helper.kt", "package com.example\nclass Helper\n")
        _write(root, "lib.rs", "mod inner;\npub use inner::Thing;\n")
        _write(root, "inner.rs", "pub struct Thing;\n")

    def test_hit_graph_identical_to_off_and_no_reparse(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "repo")
            cache_dir = os.path.join(tmp, "cache")
            self._fixture(root)
            first = gc.build_cached_shared_graph(root, cache_dir=cache_dir)
            self.assertEqual(first["cache"]["status"], "miss")

            with mock.patch.object(
                gc, "parse_imports_with_nature",
                wraps=gc.parse_imports_with_nature,
            ) as parse_spy:
                hit = gc.build_cached_shared_graph(root, cache_dir=cache_dir)
            self.assertEqual(hit["cache"]["status"], "hit")
            self.assertEqual(hit["cache"]["files_read"], 0)
            parse_spy.assert_not_called()

            off = gc.build_cached_shared_graph(
                root, cache_dir=cache_dir, mode="off")
            self.assertEqual(_strip_volatile(hit), _strip_volatile(off))

    def test_partial_hit_after_touching_one_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "repo")
            cache_dir = os.path.join(tmp, "cache")
            self._fixture(root)
            gc.build_cached_shared_graph(root, cache_dir=cache_dir)
            _write(root, "b.py", "thing = 2\nother = 3\n")
            partial = gc.build_cached_shared_graph(root, cache_dir=cache_dir)
            self.assertEqual(partial["cache"]["status"], "partial")
            self.assertEqual(partial["cache"]["files_read"], 1)
            off = gc.build_cached_shared_graph(
                root, cache_dir=cache_dir, mode="off")
            self.assertEqual(_strip_volatile(partial), _strip_volatile(off))

    def test_calibration_change_still_identical(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "repo")
            cache_dir = os.path.join(tmp, "cache")
            self._fixture(root)
            gc.build_cached_shared_graph(root, cache_dir=cache_dir)
            _write(root, ".plw/calibration.json", json.dumps({
                "schema_version": "plw-project-calibration-v1",
                "ignore_dirs": [],
                "exclude_paths": [{
                    "pattern": "inner.rs",
                    "reason": "grill falsifier: calibration changes graph identity",
                }],
                "rules": [],
            }))
            after = gc.build_cached_shared_graph(root, cache_dir=cache_dir)
            off = gc.build_cached_shared_graph(
                root, cache_dir=cache_dir, mode="off")
            self.assertEqual(_strip_volatile(after), _strip_volatile(off))

    def test_parser_version_hashed_from_producer_source(self):
        self.assertEqual(gc.CACHE_SCHEMA_VERSION, "shared-graph-cache-v6")
        digest = gc._producer_source_digest()
        self.assertEqual(len(digest), 16)
        int(digest, 16)  # hex
        self.assertIn(digest, gc.STABLE_PARSER_VERSION)
        self.assertIn(digest, gc.EXPERIMENTAL_PARSER_VERSION)
        self.assertNotEqual(
            gc.STABLE_PARSER_VERSION, gc.EXPERIMENTAL_PARSER_VERSION)
        # Stable across calls (memoized), so cache identity is stable.
        self.assertEqual(gc._producer_source_digest(), digest)

    def test_digest_sensitive_when_source_unavailable(self):
        # Frozen-binary path: no readable .py, so the payload must
        # come from marshalled code and change when producer code
        # changes — a constant fallback would let a later release
        # read stale parse_items.
        import types

        def make_module(body_value):
            module = types.ModuleType("fake_producer")
            code = compile(
                f"def parse(x):\n    return x + {body_value}\n",
                "fake_producer.py", "exec",
            )
            exec(code, module.__dict__)
            module.__dict__["parse"].__module__ = "fake_producer"
            return module

        payload_a = gc._module_producer_payload(make_module(1), read_source=False)
        payload_b = gc._module_producer_payload(make_module(2), read_source=False)
        payload_a2 = gc._module_producer_payload(make_module(1), read_source=False)
        self.assertNotEqual(payload_a, payload_b)
        self.assertEqual(payload_a, payload_a2)
        # Real producer modules take the fallback path deterministically.
        import language_semantics
        self.assertEqual(
            gc._module_producer_payload(language_semantics, read_source=False),
            gc._module_producer_payload(language_semantics, read_source=False),
        )

    def test_digest_stable_across_frozen_temp_paths(self):
        # PyInstaller onefile extracts to a fresh temp dir per run:
        # co_filename and path-valued globals vary, and hashing them
        # raw made every binary run a cache miss (CI smoke case 6).
        import types

        def make_module(filename, tool_root):
            module = types.ModuleType("fake_producer")
            code = compile(
                "def parse(x):\n    return x + 1\n", filename, "exec",
            )
            exec(code, module.__dict__)
            module.__dict__["parse"].__module__ = "fake_producer"
            module.__dict__["_TOOL_ROOT"] = tool_root
            module.__dict__["_CORPUS_ROOTS"] = (tool_root + "/fixtures",)
            return module

        a = make_module("/tmp/_MEIaaa/fake_producer.py", "/tmp/_MEIaaa")
        b = make_module("/tmp/_MEIbbb/fake_producer.py", "/tmp/_MEIbbb")
        self.assertEqual(
            gc._module_producer_payload(a, read_source=False),
            gc._module_producer_payload(b, read_source=False),
        )

    def test_old_schema_payload_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "repo")
            cache_dir = os.path.join(tmp, "cache")
            self._fixture(root)
            gc.build_cached_shared_graph(root, cache_dir=cache_dir)
            # Downgrade the payload schema in place: next load must
            # recover (rebuild), never read v4-shaped records.
            for name in os.listdir(cache_dir):
                path = os.path.join(cache_dir, name)
                with open(path, encoding="utf-8") as handle:
                    payload = json.load(handle)
                payload["cache_schema_version"] = "shared-graph-cache-v4"
                with open(path, "w", encoding="utf-8") as handle:
                    json.dump(payload, handle)
            rebuilt = gc.build_cached_shared_graph(root, cache_dir=cache_dir)
            self.assertEqual(rebuilt["cache"]["status"], "recovered")
            off = gc.build_cached_shared_graph(
                root, cache_dir=cache_dir, mode="off")
            self.assertEqual(_strip_volatile(rebuilt), _strip_volatile(off))

    def test_record_validation_rejects_bad_parse_items(self):
        record = {
            "stat": {"size": 1, "mtime_ns": 1, "ctime_ns": 1},
            "content": "x",
            "imports": [],
            "parse_items": [{"raw_import": 42}],
            "content_sha256": gc._content_hash("x"),
        }
        self.assertFalse(gc._validate_record(record))
        good = copy.deepcopy(record)
        good["parse_items"] = [{
            "raw_import": "os", "import_nature": "runtime",
            "symbols": [], "semantic_usages": [],
        }]
        good["derived_facts"] = {
            "type_shapes": {}, "type_inheritance": {}, "kotlin": None,
        }
        good["record_integrity_sha256"] = gc._record_integrity_hash(good)
        self.assertTrue(gc._validate_record(good))
        # Derived facts are integrity-bound the same way.
        ghost_facts = copy.deepcopy(good)
        ghost_facts["derived_facts"]["type_shapes"]["Ghost"] = ["x"]
        self.assertFalse(gc._validate_record(ghost_facts))
        bad_facts = copy.deepcopy(good)
        bad_facts["derived_facts"]["kotlin"] = {"package": 7}
        bad_facts["record_integrity_sha256"] = gc._record_integrity_hash(
            bad_facts)
        self.assertFalse(gc._validate_record(bad_facts))
        # Faithfulness binding: editing parse facts without the
        # integrity hash invalidates the record (formal 2026-12-21).
        ghost = copy.deepcopy(good)
        ghost["parse_items"][0]["raw_import"] = "ghost_module"
        self.assertFalse(gc._validate_record(ghost))
        # Typed fields downstream assumes must not slip through with
        # wrong types from a corrupt payload.
        for key, bad_value in (
            ("inline_mod_depth", "deep"),
            ("wildcard", "yes"),
            ("import_nature", 7),
            ("alias", 3),
        ):
            bad = copy.deepcopy(good)
            bad["parse_items"][0][key] = bad_value
            bad["record_integrity_sha256"] = gc._record_integrity_hash(bad)
            self.assertFalse(gc._validate_record(bad), key)

    def _tamper_cache(self, cache_dir, mutate):
        for name in os.listdir(cache_dir):
            path = os.path.join(cache_dir, name)
            with open(path, encoding="utf-8") as handle:
                payload = json.load(handle)
            mutate(payload)
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(payload, handle)

    def test_tampered_parse_items_never_reaches_graph(self):
        # Formal falsifier 2026-12-21: shape-valid ghost import in a
        # cached record (content/hash/stat untouched) was returned
        # in the graph for exactly one run.
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "repo")
            cache_dir = os.path.join(tmp, "cache")
            self._fixture(root)
            gc.build_cached_shared_graph(root, cache_dir=cache_dir)

            def ghost(payload):
                for path, record in payload["files"].items():
                    if path.endswith("b.py"):
                        record["parse_items"] = [{
                            "raw_import": "ghost_module",
                            "import_nature": "runtime",
                            "symbols": [], "semantic_usages": [],
                        }]
                        record["imports"] = ["ghost_module"]

            self._tamper_cache(cache_dir, ghost)
            recovered = gc.build_cached_shared_graph(root, cache_dir=cache_dir)
            self.assertEqual(recovered["cache"]["status"], "recovered")
            self.assertNotIn("ghost_module", json.dumps(recovered))
            off = gc.build_cached_shared_graph(
                root, cache_dir=cache_dir, mode="off")
            self.assertEqual(_strip_volatile(recovered), _strip_volatile(off))
            # And the next run is a clean hit again.
            hit = gc.build_cached_shared_graph(root, cache_dir=cache_dir)
            self.assertEqual(hit["cache"]["status"], "hit")

    def test_signature_mismatch_rebuilds_before_return(self):
        # Second layer: even a record whose integrity hash was
        # recomputed after tampering cannot survive a pure hit whose
        # graph signature no longer matches the stored one. (On a
        # partial run no signature comparison exists; that residue
        # is documented in _record_integrity_hash.)
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "repo")
            cache_dir = os.path.join(tmp, "cache")
            self._fixture(root)
            gc.build_cached_shared_graph(root, cache_dir=cache_dir)

            def ghost_signed(payload):
                for path, record in payload["files"].items():
                    if path.endswith("b.py"):
                        record["parse_items"] = [{
                            "raw_import": "ghost_module",
                            "import_nature": "runtime",
                            "symbols": [], "semantic_usages": [],
                        }]
                        record["imports"] = ["ghost_module"]
                        record["record_integrity_sha256"] = (
                            gc._record_integrity_hash(record))

            self._tamper_cache(cache_dir, ghost_signed)
            recovered = gc.build_cached_shared_graph(root, cache_dir=cache_dir)
            self.assertEqual(recovered["cache"]["status"], "recovered")
            self.assertEqual(
                recovered["cache"]["recovery_reason"],
                "cache_graph_signature_mismatch")
            self.assertNotIn("ghost_module", json.dumps(recovered))
            off = gc.build_cached_shared_graph(
                root, cache_dir=cache_dir, mode="off")
            self.assertEqual(_strip_volatile(recovered), _strip_volatile(off))


class DerivedFactsBTests(unittest.TestCase):
    """Perf B remainder: Kotlin/type-shape facts in cache records."""

    def _fixture(self, root):
        _write(root, "Main.kt",
               "package com.example\n"
               "class Main { fun greet(): String = Helper().name() }\n")
        _write(root, "Helper.kt",
               "package com.example\n"
               "class Helper { fun name(): String = \"x\" }\n")
        _write(root, "shapes.ts",
               "interface Base { id: number }\n"
               "interface User extends Base { name: string }\n"
               "type Admin = User & { role: string };\n")

    def test_hit_reuses_derived_facts_without_rederiving(self):
        with tempfile.TemporaryDirectory() as root, \
                tempfile.TemporaryDirectory() as cache_dir:
            self._fixture(root)
            first = gc.build_cached_shared_graph(root, cache_dir=cache_dir)
            with mock.patch(
                "core.shared_graph.derived_file_facts",
                wraps=gc.derived_file_facts,
            ) as spy, mock.patch(
                "core.graph_cache.derived_file_facts",
                wraps=gc.derived_file_facts,
            ) as spy_cache:
                hit = gc.build_cached_shared_graph(root, cache_dir=cache_dir)
            self.assertEqual(hit["cache"]["status"], "hit")
            self.assertEqual(spy.call_count + spy_cache.call_count, 0)
            off = gc.build_cached_shared_graph(
                root, cache_dir=cache_dir, mode="off")
            self.assertEqual(_strip_volatile(hit), _strip_volatile(off))
            self.assertEqual(
                _strip_volatile(first), _strip_volatile(off))

    def test_partial_hit_and_calibration_change_identical(self):
        with tempfile.TemporaryDirectory() as root, \
                tempfile.TemporaryDirectory() as cache_dir:
            self._fixture(root)
            gc.build_cached_shared_graph(root, cache_dir=cache_dir)
            _write(root, "Helper.kt",
                   "package com.example\n"
                   "class Helper { fun name(): String = \"y\" "
                   "fun extra(): Int = 1 }\n")
            partial = gc.build_cached_shared_graph(root, cache_dir=cache_dir)
            self.assertEqual(partial["cache"]["status"], "partial")
            off = gc.build_cached_shared_graph(
                root, cache_dir=cache_dir, mode="off")
            self.assertEqual(_strip_volatile(partial), _strip_volatile(off))


if __name__ == "__main__":
    unittest.main()
