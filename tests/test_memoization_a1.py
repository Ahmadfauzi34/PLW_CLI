#!/usr/bin/env python3
"""Perf A1: bounded memoization of pure functions (grill 2026-12-20).

normalize_path, kotlin_module_candidates, and the Rust comment/string
stripper are pure; one warm topology run repeated them 17x/6.4x/5.8x
per distinct argument (profile 2026-12-18). The grill conditions
locked here: caches are bounded (never lru_cache(None) over whole
file contents), and kotlin candidates are copied on return so a
caller mutating its list cannot poison the cache.
"""

from __future__ import annotations

import unittest

import language_semantics as ls


class MemoizationA1Tests(unittest.TestCase):
    def test_normalize_path_values_unchanged_and_cached(self):
        cases = {
            "./a/b": "a/b",
            "a/./b": "a/b",
            "a/../b": "b",
            "a\\b": "a/b",
            ".": ".",
            "": ".",
            "/abs/path/": "/abs/path",
        }
        for raw, expected in cases.items():
            self.assertEqual(ls.normalize_path(raw), expected, raw)
            self.assertEqual(ls.normalize_path(raw), expected, raw)
        info = ls.normalize_path.cache_info()
        self.assertIsNotNone(info.maxsize)
        self.assertGreater(info.hits, 0)

    def test_kotlin_candidates_copy_on_return(self):
        roots = ["src/main/kotlin", "src/debug/kotlin"]
        first = ls.kotlin_module_candidates("com.example.Foo", roots)
        self.assertTrue(first)
        snapshot = list(first)
        first.append("POISON")
        first.clear()
        second = ls.kotlin_module_candidates("com.example.Foo", roots)
        self.assertEqual(second, snapshot)
        self.assertNotIn("POISON", second)

    def test_kotlin_candidates_root_order_matters(self):
        a = ls.kotlin_module_candidates(
            "com.example.Foo", ["r1/kotlin", "r2/kotlin"])
        b = ls.kotlin_module_candidates(
            "com.example.Foo", ["r2/kotlin", "r1/kotlin"])
        self.assertEqual(sorted(a), sorted(b))
        self.assertNotEqual(a, b)

    def test_kotlin_candidates_empty_roots(self):
        self.assertEqual(ls.kotlin_module_candidates("com.example.Foo", []), [])
        self.assertEqual(
            ls.kotlin_module_candidates("com.example.Foo", ["", "."]), [])

    def test_rust_strip_values_and_cache(self):
        src = 'fn main() { let s = "hi // not comment"; } // tail\n'
        out1 = ls._rust_strip_comments_and_strings(src)
        out2 = ls._rust_strip_comments_and_strings(src)
        self.assertEqual(out1, out2)
        self.assertEqual(len(out1), len(src))
        self.assertNotIn("hi", out1)
        self.assertNotIn("tail", out1)
        self.assertIn("fn main()", out1)
        self.assertEqual(ls._rust_strip_comments_and_strings(""), "")

    def test_rust_strip_cache_byte_bound(self):
        # Overflow clears rather than growing past the cap: after
        # feeding more than the cap in distinct contents, retained
        # bytes stay within it.
        chunk = "//" + "x" * (1024 * 1024) + "\n"
        for i in range(40):
            ls._rust_strip_comments_and_strings(chunk + f"// {i}\n")
        self.assertLessEqual(
            ls._rust_strip_cache_bytes, ls._RUST_STRIP_CACHE_MAX_BYTES)
        retained = sum(len(k) for k in ls._rust_strip_cache)
        self.assertEqual(retained, ls._rust_strip_cache_bytes)

    def test_rust_strip_oversize_item_not_cached(self):
        big = "//" + "y" * (ls._RUST_STRIP_CACHE_MAX_ITEM_BYTES + 1)
        out = ls._rust_strip_comments_and_strings(big)
        self.assertEqual(len(out), len(big))
        self.assertNotIn(big, ls._rust_strip_cache)


if __name__ == "__main__":
    unittest.main()
