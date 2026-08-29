"""DEV ONLY. Cover for the fake embedder's mix support and the derived fixture
geometry. Standard library only — no venv needed.

Run from the repo root:  python3 -m unittest discover -s scripts -v
"""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fake_embed_server import vector_for


def dot(u, v):
    return sum(a * b for a, b in zip(u, v))


class TestVectorFor(unittest.TestCase):

    def test_deterministic(self):
        self.assertEqual(vector_for("spill"), vector_for("spill"))

    def test_unit_length(self):
        self.assertAlmostEqual(dot(vector_for("spill"), vector_for("spill")), 1.0, places=6)

    def test_surrounding_whitespace_is_ignored(self):
        """A row with an empty body embeds "spill\\n\\n"; it must match "spill"."""
        self.assertEqual(vector_for("spill\n\n"), vector_for("spill"))

    def test_distinct_tokens_are_near_orthogonal(self):
        self.assertLess(abs(dot(vector_for("spill"), vector_for("bonus"))), 0.2)

    def test_mix_is_unit_length(self):
        v = vector_for("0.6*spill|MIX|0.8*bonus")
        self.assertAlmostEqual(dot(v, v), 1.0, places=6)

    def test_mix_leans_toward_the_heavier_part(self):
        v = vector_for("0.9*spill|MIX|0.1*bonus")
        self.assertGreater(dot(v, vector_for("spill")), dot(v, vector_for("bonus")))

    def test_mix_reproduces_the_requested_cosines(self):
        """Near-orthogonal parts, so cos to each part is its normalized weight."""
        wa, wb = 0.6, 0.8
        v = vector_for(f"{wa}*spill|MIX|{wb}*bonus")
        self.assertAlmostEqual(dot(v, vector_for("spill")), wa, delta=0.1)
        self.assertAlmostEqual(dot(v, vector_for("bonus")), wb, delta=0.1)

    def test_mix_part_without_a_weight_defaults_to_one(self):
        self.assertEqual(vector_for("spill|MIX|bonus"), vector_for("1*spill|MIX|1*bonus"))

    def test_mix_parts_tolerate_surrounding_whitespace(self):
        self.assertEqual(vector_for(" 0.6*spill |MIX| 0.8*bonus \n\n"),
                         vector_for("0.6*spill|MIX|0.8*bonus"))


from bridge_geometry import BIAS, derive


class TestDerive(unittest.TestCase):

    def test_infeasible_threshold_returns_none(self):
        self.assertIsNone(derive(0.9, 1536))

    def test_bias_is_not_the_midpoint(self):
        """A midpoint bridge is equidistant, so rule 2 would hit its tiebreak."""
        self.assertNotEqual(BIAS, 0.5)

    def test_b_sits_below_the_cutoff_so_a_and_b_are_two_clusters_on_day_one(self):
        for t in (0.5, 0.6, 0.7, 0.8):
            with self.subTest(threshold=t):
                self.assertLess(derive(t, 1536)["cos_ab"], t)

    def test_geometry_holds_against_the_real_embedder(self):
        """The whole point: both bridge edges must exist, A and B must not link,
        and the bridge must be strictly closer to A so rule 2 is decisive."""
        for t in (0.5, 0.6, 0.7, 0.8):
            with self.subTest(threshold=t):
                d = derive(t, 1536)
                a = vector_for("spill")
                b = vector_for(d["b_title"])
                br = vector_for(d["bridge_title"])
                self.assertLess(dot(a, b), t, "A and B must not link on day 1")
                self.assertGreaterEqual(dot(br, a), t, "bridge->A edge must exist")
                self.assertGreaterEqual(dot(br, b), t, "bridge->B edge must exist")
                self.assertGreater(dot(br, a), dot(br, b), "bridge must favour A")

    def test_titles_are_mix_expressions_over_the_fixture_tokens(self):
        d = derive(0.6, 1536)
        for title in (d["b_title"], d["bridge_title"]):
            self.assertIn("|MIX|", title)
            self.assertIn("spill", title)
            self.assertIn("bonus", title)


if __name__ == "__main__":
    unittest.main()
