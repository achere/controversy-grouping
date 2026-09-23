"""Unit cover for the deterministic scorer. Standard library only.

Run from tune/:  uv run python -m unittest test_score -v
"""
import os
import tempfile
import unittest

from score import CuratedError, read_curated, read_clusters, score, write_clusters

# g1 = {1,2,3}, g2 = {4} standalone, g3 = {5,6}, g4 = {7} standalone
CURATED = {1: "g1", 2: "g1", 3: "g1", 4: "g2", 5: "g3", 6: "g3", 7: "g4"}


def keys(result):
    return [i["key"] for i in result["items"]]


class TestScore(unittest.TestCase):

    def test_identical_partition_is_perfect(self):
        pred = {1: 10, 2: 10, 3: 10, 4: 11, 5: 12, 6: 12, 7: 13}
        r = score(CURATED, pred, 0)
        self.assertEqual((r["precision"], r["recall"]), (1.0, 1.0))
        self.assertEqual(r["over_merged_pairs"], 0)
        self.assertTrue(r["feasible"])
        self.assertEqual(r["items"], [])
        self.assertEqual((r["curated_pairs"], r["predicted_pairs"], r["true_pairs"]), (4, 4, 4))

    def test_pure_split_is_feasible_with_lower_recall(self):
        pred = {1: 10, 2: 10, 3: 10, 4: 11, 5: 12, 6: 14, 7: 13}
        r = score(CURATED, pred, 0)
        self.assertEqual(r["precision"], 1.0)
        self.assertEqual(r["recall"], 0.75)
        self.assertTrue(r["feasible"])
        self.assertEqual(keys(r), ["split:g3"])
        self.assertEqual(r["items"][0]["pairs"], 1)
        self.assertEqual(r["items"][0]["clusters"], [[5], [6]])

    def test_pure_over_merge_is_infeasible_at_n0(self):
        pred = {1: 10, 2: 10, 3: 10, 4: 10, 5: 12, 6: 12, 7: 13}
        r = score(CURATED, pred, 0)
        self.assertEqual(r["over_merged_pairs"], 3)
        self.assertEqual(r["precision"], 4 / 7)
        self.assertFalse(r["feasible"])
        self.assertEqual(keys(r), ["over:g1|g2"])
        self.assertEqual(r["items"][0]["groups"], {"g1": [1, 2, 3], "g2": [4]})

    def test_tolerance_n_makes_small_over_merge_feasible(self):
        pred = {1: 10, 2: 10, 3: 10, 4: 10, 5: 12, 6: 12, 7: 13}
        self.assertTrue(score(CURATED, pred, 3)["feasible"])

    def test_split_and_over_merge_together(self):
        pred = {1: 10, 2: 10, 3: 11, 4: 11, 5: 12, 6: 12, 7: 13}
        r = score(CURATED, pred, 0)
        self.assertEqual(keys(r), ["split:g1", "over:g1|g2"])
        self.assertEqual(r["items"][0]["pairs"], 2)
        self.assertEqual(r["items"][1]["pairs"], 1)

    def test_three_group_blob_yields_three_pair_items(self):
        pred = {1: 10, 2: 10, 3: 10, 4: 10, 5: 10, 6: 10, 7: 13}
        r = score(CURATED, pred, 0)
        overs = sorted(k for k in keys(r) if k.startswith("over:"))
        self.assertEqual(overs, ["over:g1|g2", "over:g1|g3", "over:g2|g3"])
        by_key = {i["key"]: i["pairs"] for i in r["items"]}
        self.assertEqual(by_key["over:g1|g3"], 6)
        self.assertEqual(r["over_merged_pairs"], 3 + 6 + 2)

    def test_keys_stable_when_cluster_ids_relabelled(self):
        a = {1: 10, 2: 10, 3: 10, 4: 10, 5: 12, 6: 14, 7: 13}
        b = {1: 99, 2: 99, 3: 99, 4: 99, 5: 7, 6: 8, 7: 3}
        self.assertEqual(score(CURATED, a, 0)["items"], score(CURATED, b, 0)["items"])

    def test_unassigned_ids_are_standalones(self):
        pred = {1: 10, 2: 10, 3: None, 4: 11, 5: 12, 6: 12, 7: 13}
        del pred[7]
        r = score(CURATED, pred, 0)
        self.assertEqual(r["unassigned"], [3, 7])
        self.assertEqual(keys(r), ["split:g1"])
        self.assertEqual(r["items"][0]["pairs"], 2)

    def test_unknown_ids_reported_and_ignored(self):
        pred = {1: 10, 2: 10, 3: 10, 4: 11, 5: 12, 6: 12, 7: 13, 99: 10}
        r = score(CURATED, pred, 0)
        self.assertEqual(r["unknown"], [99])
        self.assertEqual(r["over_merged_pairs"], 0)

    def test_nothing_merged_has_precision_one(self):
        pred = {i: i for i in CURATED}
        r = score(CURATED, pred, 0)
        self.assertEqual(r["precision"], 1.0)
        self.assertEqual(r["recall"], 0.0)

    def test_all_standalone_curated_has_recall_one(self):
        cur = {1: "a", 2: "b"}
        self.assertEqual(score(cur, {1: 1, 2: 2}, 0)["recall"], 1.0)


class TestIO(unittest.TestCase):

    def write(self, text):
        fd, path = tempfile.mkstemp(suffix=".csv")
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        self.addCleanup(os.unlink, path)
        return path

    def test_read_curated(self):
        path = self.write("controversy_id,curated_group\n1,a\n2,a\n3,b\n")
        self.assertEqual(read_curated(path), {1: "a", 2: "a", 3: "b"})

    def test_read_curated_tolerates_excel_bom_and_spaces(self):
        path = self.write("﻿controversy_id , curated_group\n1, a \n2,a\n")
        self.assertEqual(read_curated(path), {1: "a", 2: "a"})

    def test_read_curated_skips_blank_excel_rows(self):
        path = self.write("controversy_id,curated_group\r\n1,a\r\n,\r\n,,\r\n2,a\r\n")
        self.assertEqual(read_curated(path), {1: "a", 2: "a"})

    def test_non_integer_id_is_a_curated_error_with_line(self):
        path = self.write("controversy_id,curated_group\n1,a\nabc,b\n")
        with self.assertRaisesRegex(CuratedError, "line 3"):
            read_curated(path)

    def test_duplicate_curated_id_rejected(self):
        path = self.write("controversy_id,curated_group\n1,a\n1,b\n")
        with self.assertRaisesRegex(CuratedError, "more than once"):
            read_curated(path)

    def test_bad_header_rejected(self):
        path = self.write("id,group\n1,a\n")
        with self.assertRaisesRegex(CuratedError, "header"):
            read_curated(path)

    def test_empty_group_rejected(self):
        path = self.write("controversy_id,curated_group\n1,\n")
        with self.assertRaisesRegex(CuratedError, "empty"):
            read_curated(path)

    def test_clusters_round_trip_with_null(self):
        path = self.write("")
        write_clusters(path, {2: None, 1: 10})
        self.assertEqual(read_clusters(path), {1: 10, 2: None})


if __name__ == "__main__":
    unittest.main()
