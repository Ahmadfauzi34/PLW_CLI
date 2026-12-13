"""Shape-signature canonicalization 2026-12-13: props are a set, so
order/duplicates carry no meaning. Canonicalization is enforced at
the two consumer boundaries (isomorphism grouping, correlation
normalization) instead of relying on the upstream producer's sorted
convention, plus dedup for shape_signature in the observation_id
subject.

Falsifiers from rencana-kanonikalisasi-2026-12-13.md.
"""

import unittest

from codebase.hott_analyzers import analyze_isomorphism
from core.kernel.inspection import _detect_cross_analyzer_correlations
from core.observation_schema import observation_id


class GroupingCanonicalizationTests(unittest.TestCase):
    def test_reversed_props_group_into_one_entry(self):
        # Direct non-canonical input: before the fix this produced
        # zero entries — the isomorphism vanished, not just a
        # different representation.
        out = analyze_isomorphism({
            "type_shapes": {
                "a/x.ts": {"User": ["id", "name", "total"]},
                "b/y.ts": {"UserDTO": ["total", "name", "id"]},
            }
        })
        self.assertEqual(len(out["findings"]), 1)
        entry = out["findings"][0]
        self.assertEqual(entry["shape_signature"], ["id", "name", "total"])
        self.assertEqual(entry["properties"], ["id", "name", "total"])
        self.assertEqual(entry["member_count"], 2)
        self.assertEqual(entry["pair_count"], 1)
        self.assertEqual(out["summary"]["isomorphic_signature_count"], 1)

    def test_duplicate_props_group_and_publish_unique(self):
        out = analyze_isomorphism({
            "type_shapes": {
                "a/x.ts": {"User": ["id", "id", "name"]},
                "b/y.ts": {"UserDTO": ["name", "id"]},
            }
        })
        self.assertEqual(len(out["findings"]), 1)
        entry = out["findings"][0]
        self.assertEqual(entry["shape_signature"], ["id", "name"])
        self.assertEqual(entry["property_count"], 2)
        self.assertEqual(entry["member_count"], 2)

    def test_unhashable_props_do_not_crash(self):
        # Foreign graph with unhashable props: set() raises, and the
        # old tuple(props) key is itself unhashable, so grouping
        # falls back to str() coercion instead of crashing.
        out = analyze_isomorphism({
            "type_shapes": {
                "a/x.ts": {"User": [["id"], ["name"]]},
                "b/y.ts": {"UserDTO": [["name"], ["id"]]},
            }
        })
        self.assertEqual(len(out["findings"]), 1)
        entry = out["findings"][0]
        self.assertEqual(
            entry["shape_signature"], ["['id']", "['name']"]
        )
        self.assertEqual(entry["member_count"], 2)

    def test_mixed_type_props_do_not_crash(self):
        # sorted() over mixed int/str raises TypeError; non-string
        # props coerce via str(), matching the cache boundary.
        out = analyze_isomorphism({
            "type_shapes": {
                "a/x.ts": {"User": [1, "id"]},
                "b/y.ts": {"UserDTO": ["id", "1"]},
            }
        })
        self.assertEqual(len(out["findings"]), 1)
        self.assertEqual(
            out["findings"][0]["shape_signature"], ["1", "id"]
        )


class CorrelationCanonicalizationTests(unittest.TestCase):
    def test_legacy_reversed_and_aggregated_merge_one_bucket(self):
        # Same shape in three boundaries: one aggregated entry
        # (sorted signature, members a+b) and one legacy pair entry
        # (reversed properties, members a+c). Before the fix these
        # landed in two buckets: 2 correlations, b-c missing.
        aggregated = {
            "type": "structural_isomorphism",
            "file": "a/x.ts",
            "files": ["a/x.ts", "b/y.ts"],
            "shape_signature": ["id", "name"],
            "properties": ["id", "name"],
            "members": [
                {"name": "User", "file": "a/x.ts"},
                {"name": "UserDTO", "file": "b/y.ts"},
            ],
            "member_count": 2,
            "pair_count": 1,
            "isomorphism_confidence": 0.95,
        }
        legacy = {
            "type": "structural_isomorphism",
            "file": "a/x.ts",
            "file_b": "c/z.ts",
            "space_a": {"name": "User", "properties": ["name", "id"]},
            "space_b": {"name": "UserView", "properties": ["name", "id"]},
            "isomorphism_confidence": 0.95,
        }
        graph = {
            "node_metadata": {},
            "file_to_boundary": {
                "a/x.ts": "a", "b/y.ts": "b", "c/z.ts": "c",
            },
        }
        correlations = _detect_cross_analyzer_correlations(
            graph,
            {"results": {"hott.isomorphism": {
                "findings": [], "inventory": [aggregated, legacy],
            }}},
        )
        iso = [c for c in correlations
               if c["type"] == "boundary_isomorphism"]
        self.assertEqual(len(iso), 3)
        self.assertEqual(
            {(c["boundary_a"], c["boundary_b"]) for c in iso},
            {("a", "b"), ("a", "c"), ("b", "c")},
        )
        self.assertTrue(all(c["member_count"] == 3 for c in iso))
        self.assertTrue(
            all(c["shape_signature"] == ["id", "name"] for c in iso)
        )

    def test_published_signature_sorted_regardless_of_entry_order(self):
        def legacy_entry(file_a, name_a, file_b, name_b, props):
            return {
                "type": "structural_isomorphism",
                "file": file_a,
                "file_b": file_b,
                "space_a": {"name": name_a, "properties": props},
                "space_b": {"name": name_b, "properties": props},
                "isomorphism_confidence": 0.95,
            }

        entries = [
            legacy_entry("a/x.ts", "X", "b/y.ts", "Y", ["name", "id"]),
            legacy_entry("a/x.ts", "X", "c/z.ts", "Z", ["id", "name"]),
        ]
        graph = {
            "node_metadata": {},
            "file_to_boundary": {
                "a/x.ts": "a", "b/y.ts": "b", "c/z.ts": "c",
            },
        }
        for ordered in (entries, list(reversed(entries))):
            correlations = _detect_cross_analyzer_correlations(
                graph,
                {"results": {"hott.isomorphism": {
                    "findings": [], "inventory": ordered,
                }}},
            )
            iso = [c for c in correlations
                   if c["type"] == "boundary_isomorphism"]
            self.assertEqual(len(iso), 3)
            self.assertTrue(
                all(c["shape_signature"] == ["id", "name"] for c in iso)
            )

    def test_non_string_props_coerce_and_merge(self):
        # Deliberate str() coercion at the cache boundary: a legacy
        # entry with a non-string prop (1) merges with the aggregated
        # entry carrying its string form ("1") instead of crashing
        # or splitting the shape.
        aggregated = {
            "type": "structural_isomorphism",
            "file": "a/x.ts",
            "files": ["a/x.ts", "b/y.ts"],
            "shape_signature": ["1", "id"],
            "properties": ["1", "id"],
            "members": [
                {"name": "User", "file": "a/x.ts"},
                {"name": "UserDTO", "file": "b/y.ts"},
            ],
            "member_count": 2,
            "pair_count": 1,
            "isomorphism_confidence": 0.95,
        }
        legacy = {
            "type": "structural_isomorphism",
            "file": "a/x.ts",
            "file_b": "c/z.ts",
            "space_a": {"name": "User", "properties": [1, "id"]},
            "space_b": {"name": "UserView", "properties": [1, "id"]},
            "isomorphism_confidence": 0.95,
        }
        graph = {
            "node_metadata": {},
            "file_to_boundary": {
                "a/x.ts": "a", "b/y.ts": "b", "c/z.ts": "c",
            },
        }
        correlations = _detect_cross_analyzer_correlations(
            graph,
            {"results": {"hott.isomorphism": {
                "findings": [], "inventory": [aggregated, legacy],
            }}},
        )
        iso = [c for c in correlations
               if c["type"] == "boundary_isomorphism"]
        self.assertEqual(len(iso), 3)
        self.assertTrue(all(c["member_count"] == 3 for c in iso))
        self.assertTrue(
            all(c["shape_signature"] == ["1", "id"] for c in iso)
        )

class ObservationIdCanonicalizationTests(unittest.TestCase):
    def _iso(self, signature):
        return {
            "type": "structural_isomorphism",
            "file": "a/x.ts",
            "files": ["a/x.ts", "b/y.ts"],
            "shape_signature": signature,
        }

    def test_duplicate_signature_shares_canonical_id(self):
        self.assertEqual(
            observation_id(
                "hott.isomorphism", self._iso(["id", "id", "name"])
            ),
            observation_id("hott.isomorphism", self._iso(["name", "id"])),
        )

    def test_mixed_type_signature_coerces_and_shares_id(self):
        # [1, "id"] crashed the old fallback (sorted() re-raised the
        # mixed-type TypeError). Coercion matches the grouping and
        # correlation boundaries: 1 and "1" are one identity.
        self.assertEqual(
            observation_id("hott.isomorphism", self._iso([1, "id"])),
            observation_id("hott.isomorphism", self._iso(["id", "1"])),
        )

    def test_unhashable_duplicate_signature_shares_deduped_id(self):
        self.assertEqual(
            observation_id(
                "hott.isomorphism",
                self._iso([["id"], ["id"], ["name"]]),
            ),
            observation_id(
                "hott.isomorphism", self._iso([["name"], ["id"]])
            ),
        )

    def test_dict_valued_prop_is_not_supported_identity(self):
        # Contract limit, declared: props are property names. A
        # dict-valued foreign prop coerces via str(), whose repr is
        # insertion-order sensitive, so permuted dicts do not share
        # an id. Locked so the limit is a decision, not a surprise.
        self.assertNotEqual(
            observation_id(
                "hott.isomorphism",
                self._iso([{"a": 1, "b": 2}, "id"]),
            ),
            observation_id(
                "hott.isomorphism",
                self._iso([{"b": 2, "a": 1}, "id"]),
            ),
        )

    def test_normal_path_ids_do_not_move(self):
        # Ids computed from the pre-fix code: sorted-unique signature
        # and a type without the new fields hash identically.
        self.assertEqual(
            observation_id(
                "hott.isomorphism", self._iso(["id", "name"])
            ),
            "obs:407d5aa3f2f852372aca753f07b46ee4100ce51b8f0cd6106c2270b1015c898e",
        )
        self.assertEqual(
            observation_id(
                "topo.orphan",
                {"type": "unreferenced_file", "file": "src/a.ts"},
            ),
            "obs:84128221dd022cdca5d6f8cb5748029cb314b9def65a478df4bcd68854273563",
        )


if __name__ == "__main__":
    unittest.main()
