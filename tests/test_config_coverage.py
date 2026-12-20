"""B2 config class: separate invariant, layered referenced classes."""

import json
import os
import tempfile
import unittest

from core.config_coverage import (
    build_config_coverage,
    _token_index,
    _TOKEN_HITS_PER_FILE_LIMIT,
    _TOKEN_HITS_TOTAL_LIMIT,
)
from core.shared_graph import build_shared_graph, DEFAULT_IGNORE_DIRS
from core.analyzer_registry import analyze_orphan


def _write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


class ConfigCoverageTests(unittest.TestCase):
    def _fixture(self, root):
        _write(root, "package.json", '{"name":"x"}\n')
        _write(root, "tsconfig.json", "{}\n")
        _write(root, "package-lock.json", "{}\n")
        _write(root, "Makefile", "run:\n\tbash scripts/deploy.sh\n")
        _write(root, ".github/workflows/ci.yml", "jobs: {}\n")
        _write(root, "config/app.yaml", "key: value\n")
        _write(root, "config/dead.toml", "x = 1\n")
        _write(root, "tests/fixtures/sample.json", "{}\n")
        _write(root, "build/gen.json", "{}\n")
        _write(root, "node_modules/dep/package.json", "{}\n")
        _write(root, "main.py", "open('config/app.yaml')\n")
        _write(root, "scripts/deploy.sh", "#!/bin/bash\necho hi\n")
        os.chmod(os.path.join(root, "scripts/deploy.sh"), 0o755)

    def test_invariant_and_classes(self):
        with tempfile.TemporaryDirectory() as root:
            self._fixture(root)
            block = build_config_coverage(
                root, set(DEFAULT_IGNORE_DIRS),
                {"main.py": "open('config/app.yaml')\n"},
                {"scripts/deploy.sh"},
            )
            self.assertEqual(
                block["discovered"],
                block["platform_convention"] + block["literal_referenced"]
                + block["unreferenced"] + block["excluded_lockfile"],
            )
            by_file = {i["file"]: i for i in block["items"]}
            self.assertEqual(by_file["package.json"]["class"], "platform_convention")
            self.assertEqual(by_file[".github/workflows/ci.yml"]["subclass"], "platform")
            self.assertEqual(by_file["Makefile"]["class"], "platform_convention")
            self.assertEqual(by_file["package-lock.json"]["class"], "excluded_lockfile")
            self.assertEqual(by_file["package-lock.json"]["reason"],
                             "excluded_config:lockfile")
            self.assertEqual(by_file["config/app.yaml"]["class"], "literal_referenced")
            self.assertEqual(
                by_file["config/app.yaml"]["referenced_by"][0]["line_evidence"],
                "heuristic_pointer",
            )
            # Full relative path mentioned: stronger evidence class.
            self.assertEqual(
                by_file["config/app.yaml"]["referenced_by"][0]["match_kind"],
                "path",
            )
            self.assertEqual(
                block["shell_references"]["scripts/deploy.sh"][0]["match_kind"],
                "path",
            )
            self.assertEqual(by_file["config/dead.toml"]["class"], "unreferenced_config")
            self.assertIn("test_fixture", by_file["tests/fixtures/sample.json"]["tags"])
            self.assertIn("generated_like", by_file["build/gen.json"]["tags"])
            self.assertNotIn("node_modules/dep/package.json", by_file)
            # Makefile -> shell literal reference (closes B1 limit).
            self.assertIn("scripts/deploy.sh", block["shell_references"])
            self.assertEqual(
                block["shell_references"]["scripts/deploy.sh"][0]["file"],
                "Makefile",
            )


    def test_platform_build_convention_patterns(self):
        with tempfile.TemporaryDirectory() as root:
            for rel in (
                "angular.json", ".postcssrc", ".postcssrc.json",
                ".postcssrc.js", "detekt.yml", "detekt-formatting.yml",
                "gradle.properties", "gradle/module.properties",
                "android/gradle/wrapper/gradle-wrapper.properties",
                "gradle/gradle-daemon-jvm.properties",
                "app/src/main/res/resources.properties",
                "host/.oxlintrc.json", "pnpm-workspace.yaml",
                "config/resources.properties",
                "gradle-wrapper.properties",
                "app/src/main/res/other.properties",
            ):
                _write(root, rel, "{}\n")
            block = build_config_coverage(
                root, set(DEFAULT_IGNORE_DIRS), {}, set(),
            )
            by_file = {item["file"]: item for item in block["items"]}
            expected = {
                "angular.json": "build:angular",
                ".postcssrc": "build:postcss",
                ".postcssrc.json": "build:postcss",
                ".postcssrc.js": "build:postcss",
                "detekt.yml": "build:detekt",
                "detekt-formatting.yml": "build:detekt",
                "gradle.properties": "build:gradle",
                "android/gradle/wrapper/gradle-wrapper.properties":
                    "build:gradle",
                "gradle/gradle-daemon-jvm.properties": "build:gradle",
                "app/src/main/res/resources.properties":
                    "build:android",
                "host/.oxlintrc.json": "build:oxlint",
                "pnpm-workspace.yaml": "build:pnpm",
            }
            for rel, referenced_by in expected.items():
                with self.subTest(file=rel):
                    self.assertEqual(
                        by_file[rel]["class"], "platform_convention")
                    self.assertEqual(
                        by_file[rel]["subclass"], "build")
                    self.assertEqual(
                        by_file[rel]["referenced_by"], referenced_by)
            # .properties is discoverable, but not every such file is a
            # Gradle convention.
            self.assertEqual(by_file["gradle/module.properties"]["class"],
                             "unreferenced_config")
            # Generic basenames are path-anchored: resources.properties
            # only counts under res/, gradle-wrapper.properties only
            # under gradle/wrapper/. Outside those anchors they
            # classify honestly, not as platform conventions.
            for rel in (
                "config/resources.properties",
                "gradle-wrapper.properties",
                "app/src/main/res/other.properties",
            ):
                with self.subTest(file=rel):
                    self.assertEqual(by_file[rel]["class"],
                                     "unreferenced_config")
            # The declared definition names the same patterns the
            # code recognizes.
            for pattern in (
                "gradle-daemon-jvm.properties",
                "gradle/wrapper/gradle-wrapper.properties",
                "res/resources.properties",
                ".oxlintrc.json",
                "pnpm-workspace.yaml",
            ):
                self.assertIn(pattern, block["definition"])
            self.assertEqual(
                block["discovered"],
                block["platform_convention"] + block["literal_referenced"]
                + block["unreferenced"] + block["excluded_lockfile"],
            )

    def test_graph_code_numbers_unmoved_and_shell_referenced(self):
        with tempfile.TemporaryDirectory() as root:
            self._fixture(root)
            graph = build_shared_graph(root)
            cov = graph["coverage"]
            self.assertEqual(
                cov["files_discovered"],
                cov["files_analyzed"] + cov["files_excluded"] + cov["files_failed"],
            )
            self.assertIn("config", cov)
            # Config files are not graph nodes.
            self.assertFalse(any(f.endswith(".yaml") for f in graph["vertices"]))
            result = analyze_orphan(graph)
            types = {(i["type"], i["file"]) for i in result["inventory"]}
            self.assertTrue(any(t == "config_referenced" and f.endswith("deploy.sh")
                                for t, f in types))
            self.assertFalse(any(t == "entrypoint_candidate" and f.endswith("deploy.sh")
                                 for t, f in types))
            self.assertIn(("unreferenced_config", "config/dead.toml"), types)
            self.assertFalse(any(f["file"].endswith(".toml")
                                 for f in result["findings"]))

    def test_config_to_config_literal(self):
        with tempfile.TemporaryDirectory() as root:
            _write(root, "a.yaml", "include: b.yaml\n")
            _write(root, "b.yaml", "x: 1\n")
            block = build_config_coverage(root, set(DEFAULT_IGNORE_DIRS), {}, set())
            by_file = {i["file"]: i for i in block["items"]}
            self.assertEqual(by_file["b.yaml"]["class"], "literal_referenced")
            # Bare name only: weaker evidence class, labeled as such.
            self.assertEqual(
                by_file["b.yaml"]["referenced_by"][0]["match_kind"],
                "basename_only",
            )

    def test_generic_basename_needs_path_match(self):
        with tempfile.TemporaryDirectory() as root:
            _write(root, "cfg/config.json", "{}\n")
            _write(root, "cfg/settings.yaml", "x: 1\n")
            _write(root, "index.json", "{}\n")
            _write(root, "data/model.json", "{}\n")
            _write(root, "cfg/specific.yaml", "x: 1\n")
            _write(root, "deep/nested/thing.yaml", "x: 1\n")
            _write(root, "Makefile", "run:\n\tbash main.sh\n")
            code = (
                "open('config.json')\n"          # bare generic: no
                "open('cfg/settings.yaml')\n"    # path generic: yes
                "open('./index.json')\n"         # ./path generic: yes
                "open('model.json')\n"           # bare generic: no
                "open('specific.yaml')\n"        # bare specific: yes
                "open('nested/thing.yaml')\n"    # suffix path: yes
                "open('./specific.yaml')\n"      # ./bare specific: basename
            )
            block = build_config_coverage(
                root, set(DEFAULT_IGNORE_DIRS),
                {"main.py": code}, {"scripts/main.sh"},
            )
            by_file = {i["file"]: i for i in block["items"]}
            self.assertEqual(by_file["cfg/config.json"]["class"],
                             "unreferenced_config")
            self.assertEqual(by_file["data/model.json"]["class"],
                             "unreferenced_config")
            self.assertEqual(by_file["cfg/settings.yaml"]["class"],
                             "literal_referenced")
            self.assertEqual(
                by_file["cfg/settings.yaml"]["referenced_by"][0]["match_kind"],
                "path",
            )
            self.assertEqual(by_file["index.json"]["class"],
                             "literal_referenced")
            self.assertEqual(
                by_file["index.json"]["referenced_by"][0]["match_kind"],
                "path",
            )
            self.assertEqual(
                [h["match_kind"]
                 for h in by_file["cfg/specific.yaml"]["referenced_by"]],
                ["basename_only", "basename_only"],
            )
            self.assertEqual(
                by_file["deep/nested/thing.yaml"]["referenced_by"][0]["match_kind"],
                "path",
            )
            # Same rule for shell references: bare generic main.sh in
            # the Makefile does not raise scripts/main.sh.
            self.assertNotIn("scripts/main.sh", block["shell_references"])


    def test_self_mentions_do_not_crowd_out_referrer(self):
        # Review 0.2.60 repro, exact: a/custom.json mentions itself
        # on 6 lines; src/main.ts mentions the bare basename. The
        # old index capped storage at 5 before self-exclude, so the
        # bucket held only self-hits and the file read unreferenced.
        with tempfile.TemporaryDirectory() as root:
            _write(root, "a/custom.json",
                   "".join('{"self": "custom.json"}\n' for _ in range(6)))
            block = build_config_coverage(
                root, set(DEFAULT_IGNORE_DIRS),
                {"src/main.ts": "load('custom.json')\n"}, set(),
            )
            by_file = {i["file"]: i for i in block["items"]}
            self.assertEqual(by_file["a/custom.json"]["class"],
                             "literal_referenced")
            self.assertEqual(
                [h["file"] for h in by_file["a/custom.json"]["referenced_by"]],
                ["src/main.ts"],
            )
            self.assertEqual(
                by_file["a/custom.json"]["referenced_by"][0]["match_kind"],
                "basename_only",
            )

    def test_self_mentions_path_reference_still_survives(self):
        # The path-shaped reference was never broken (different
        # token); pin it so the storage change cannot regress it.
        with tempfile.TemporaryDirectory() as root:
            _write(root, "a/custom.json",
                   "".join('{"self": "custom.json"}\n' for _ in range(6)))
            block = build_config_coverage(
                root, set(DEFAULT_IGNORE_DIRS),
                {"src/main.ts": "load('../a/custom.json')\n"}, set(),
            )
            by_file = {i["file"]: i for i in block["items"]}
            self.assertEqual(by_file["a/custom.json"]["class"],
                             "literal_referenced")
            self.assertEqual(
                by_file["a/custom.json"]["referenced_by"][0]["file"],
                "src/main.ts",
            )
            self.assertEqual(
                by_file["a/custom.json"]["referenced_by"][0]["match_kind"],
                "path",
            )

    def test_token_index_storage_bounded(self):
        # Memory bound declared: per file per token, and per token
        # total, regardless of mention count.
        texts = {
            f"f{i:03d}.ts": "x = 'custom.json'\n" * 10
            for i in range(100)
        }
        hits = _token_index(texts)["custom.json"]
        self.assertLessEqual(len(hits), _TOKEN_HITS_TOTAL_LIMIT)
        per_file = {}
        for path, _lineno in hits:
            per_file[path] = per_file.get(path, 0) + 1
        self.assertTrue(
            all(n <= _TOKEN_HITS_PER_FILE_LIMIT for n in per_file.values())
        )
        # Diversity survives the bound: many files represented, not
        # one file filling the bucket.
        self.assertGreater(len(per_file), 10)

    def test_bucket_truncated_marker_common_token(self):
        # Review note: a common token mentioned by >64 eligible
        # hits drops mentions at the storage cap. The config whose
        # consulted token truncated carries bucket_truncated, so
        # incomplete evidence (and a possibly-false unreferenced
        # reading) stays visible instead of silent.
        with tempfile.TemporaryDirectory() as root:
            _write(root, "a/custom.json", "{}\n")
            code = {
                f"src/f{i:03d}.ts": "load('custom.json')\n" * 2
                for i in range(40)  # 80 eligible hits, cap 64
            }
            block = build_config_coverage(
                root, set(DEFAULT_IGNORE_DIRS), code, set(),
            )
            by_file = {i["file"]: i for i in block["items"]}
            self.assertEqual(by_file["a/custom.json"]["class"],
                             "literal_referenced")
            self.assertTrue(by_file["a/custom.json"]["bucket_truncated"])
            self.assertEqual(block["bucket_truncated_count"], 1)
            self.assertIn("bucket_truncated", block["definition"])

    def test_bucket_not_truncated_at_exact_cap_or_generic_bare(self):
        with tempfile.TemporaryDirectory() as root:
            _write(root, "a/custom.json", "{}\n")
            _write(root, "cfg/config.json", "{}\n")
            code = {
                # Exactly 64 eligible hits: bucket full, nothing
                # dropped, no marker.
                **{f"src/f{i:03d}.ts": "load('custom.json')\n" * 2
                   for i in range(32)},
                # Generic bare token truncates, but a bare generic
                # name is never consulted for cfg/config.json, so
                # no counted evidence was lost: no marker, and the
                # unreferenced reading stands unmarked.
                **{f"src/g{i:03d}.ts": "load('config.json')\n" * 2
                   for i in range(40)},
            }
            block = build_config_coverage(
                root, set(DEFAULT_IGNORE_DIRS), code, set(),
            )
            by_file = {i["file"]: i for i in block["items"]}
            self.assertNotIn("bucket_truncated", by_file["a/custom.json"])
            self.assertEqual(by_file["cfg/config.json"]["class"],
                             "unreferenced_config")
            self.assertNotIn("bucket_truncated", by_file["cfg/config.json"])
            self.assertEqual(block["bucket_truncated_count"], 0)


class CandidateIndexEquivalenceTests(unittest.TestCase):
    """A2 candidate prefilter must not change consulted evidence.

    The candidate index restricted to consulted tokens equals the
    full index restricted the same way — index buckets, truncation
    set, and _literal_hits output — on adversarial synthetic texts
    (suffix paths, ../ and / prefixes, trailing dots, generic
    basenames, config-to-config, bucket exactly at and over cap).
    """

    RELS = {
        "a/custom.json", "cfg/config.json", "android/host/tsconfig.json",
        "scripts/deploy.sh", "Makefile", ".postcssrc.json",
    }

    def _texts(self):
        texts = {
            "src/main.ts": (
                "load('a/custom.json')\nload('./a/custom.json')\n"
                "load('../a/custom.json')\nload('/a/custom.json')\n"
                "load('custom.json')\nload('./custom.json')\n"
                "see host/tsconfig.json and tsconfig.json.\n"
                "run scripts/deploy.sh then ./deploy.sh\n"
                "bare Makefile and ./Makefile\n"
                "config.json cfg/config.json ./cfg/config.json\n"
                ".postcssrc.json noise token.with.dots a/b/c.py\n"
            ),
            "a/custom.json": "self custom.json a/custom.json\n" * 6,
            "cfg/other.yaml": "ref: ../scripts/deploy.sh\n",
        }
        # Bucket over cap for one candidate, exactly at cap for
        # another: truncation accounting must agree.
        for i in range(40):
            texts[f"src/g{i:03d}.ts"] = "load('custom.json')\n" * 2
        for i in range(32):
            texts[f"src/h{i:03d}.ts"] = "load('deploy.sh')\n" * 2
        return texts

    def test_candidate_index_equals_full_index_on_consulted(self):
        from core.config_coverage import (
            _candidate_tokens, _literal_hits,
            _token_index_with_truncation,
        )
        texts = self._texts()
        candidates = _candidate_tokens(self.RELS)
        full, full_trunc = _token_index_with_truncation(texts)
        cand, cand_trunc = _token_index_with_truncation(texts, candidates)
        self.assertEqual(
            cand, {t: h for t, h in full.items() if t in candidates}
        )
        self.assertEqual(cand_trunc, full_trunc & candidates)
        for rel in self.RELS:
            self.assertEqual(
                _literal_hits(rel, cand, exclude={rel}),
                _literal_hits(rel, full, exclude={rel}),
                rel,
            )


if __name__ == "__main__":
    unittest.main()
