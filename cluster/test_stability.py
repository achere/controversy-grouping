"""Unit cover for the pure cluster-id assignment pass. Standard library only.

Run from cluster/:  uv run python -m unittest test_stability -v
"""
import unittest

from stability import assign_cluster_ids


class TestAssignClusterIds(unittest.TestCase):

    def test_no_prior_state_assigns_fresh_ids_per_community(self):
        """First-ever run: everything falls to rule 3, one id per community."""
        labels, next_id, candidates = assign_cluster_ids(
            vids=[1, 2, 3], membership=[0, 0, 1], edges=[(1, 2, 1.0)],
            prior={}, pinned_clusters=set(), next_id=100)
        self.assertEqual(labels, [100, 100, 101])
        self.assertEqual(next_id, 102)
        self.assertEqual(candidates, {})

    def test_unpinned_prior_is_ignored(self):
        """A prior cluster with no analysis attached carries no guarantee."""
        labels, next_id, candidates = assign_cluster_ids(
            vids=[1, 2], membership=[0, 0], edges=[(1, 2, 1.0)],
            prior={1: 7, 2: 7}, pinned_clusters=set(), next_id=100)
        self.assertEqual(labels, [100, 100])
        self.assertEqual(next_id, 101)
        self.assertEqual(candidates, {})

    def test_pinned_members_keep_their_cluster_id(self):
        """Rule 1: the pinned cluster's id survives instead of being reminted."""
        labels, next_id, candidates = assign_cluster_ids(
            vids=[1, 2], membership=[0, 0], edges=[(1, 2, 1.0)],
            prior={1: 7, 2: 7}, pinned_clusters={7}, next_id=100)
        self.assertEqual(labels, [7, 7])
        self.assertEqual(next_id, 100)  # no fresh id consumed
        self.assertEqual(candidates, {})

    def test_pinned_members_split_by_leiden_are_forced_back_together(self):
        """Rule 1 overrides Leiden: co-members cannot be split off."""
        labels, _, _ = assign_cluster_ids(
            vids=[1, 2, 3], membership=[0, 1, 1], edges=[],
            prior={1: 7, 2: 7, 3: 7}, pinned_clusters={7}, next_id=100)
        self.assertEqual(labels, [7, 7, 7])

    def test_new_row_near_a_pinned_cluster_gets_a_fresh_id_not_the_pin(self):
        """Rule 2 no longer auto-assigns: a pinned cluster never grows."""
        labels, next_id, candidates = assign_cluster_ids(
            vids=[1, 2, 9], membership=[0, 0, 0],
            edges=[(1, 2, 1.0), (1, 9, 0.9), (2, 9, 0.9)],
            prior={1: 7, 2: 7}, pinned_clusters={7}, next_id=100)
        self.assertEqual(labels, [7, 7, 100])
        self.assertEqual(next_id, 101)
        self.assertEqual(candidates, {9: 7})

    def test_new_row_outside_any_pinned_community_gets_a_fresh_id(self):
        """Rule 3: an addition unlike anything existing forms a new cluster."""
        labels, next_id, candidates = assign_cluster_ids(
            vids=[1, 2, 9], membership=[0, 0, 1],
            edges=[(1, 2, 1.0)],
            prior={1: 7, 2: 7}, pinned_clusters={7}, next_id=100)
        self.assertEqual(labels, [7, 7, 100])
        self.assertEqual(next_id, 101)
        self.assertEqual(candidates, {})

    def test_bridged_pinned_clusters_stay_split(self):
        """The merge conflict: pins win, both ids survive, no merge happens."""
        labels, _, _ = assign_cluster_ids(
            vids=[1, 2, 4, 5], membership=[0, 0, 0, 0],
            edges=[(1, 2, 1.0), (4, 5, 1.0), (2, 4, 0.9)],
            prior={1: 7, 2: 7, 4: 12, 5: 12},
            pinned_clusters={7, 12}, next_id=100)
        self.assertEqual(labels, [7, 7, 12, 12])

    def test_multiple_unpinned_vertices_in_one_community_share_one_fresh_id(self):
        """Not-yet-labelled vertices near a pin still cluster together."""
        labels, next_id, candidates = assign_cluster_ids(
            vids=[1, 8, 9], membership=[0, 0, 0],
            edges=[(1, 8, 0.9), (1, 9, 0.9), (8, 9, 0.9)],
            prior={1: 7}, pinned_clusters={7}, next_id=100)
        self.assertEqual(labels, [7, 100, 100])
        self.assertEqual(next_id, 101)
        self.assertEqual(candidates, {8: 7, 9: 7})

    def test_bridge_row_candidate_is_the_more_similar_pinned_cluster(self):
        """The comparison, not the tiebreak, decides: 9 is closer to 12."""
        labels, _, candidates = assign_cluster_ids(
            vids=[1, 4, 9], membership=[0, 0, 0],
            edges=[(1, 9, 0.70), (4, 9, 0.95)],
            prior={1: 7, 4: 12}, pinned_clusters={7, 12}, next_id=100)
        self.assertEqual(labels, [7, 12, 100])
        self.assertEqual(candidates, {9: 12})

    def test_candidate_uses_mean_not_total_edge_weight(self):
        """Cluster 7 has more edges; cluster 12 has the stronger ones."""
        labels, _, candidates = assign_cluster_ids(
            vids=[1, 2, 3, 4, 9], membership=[0, 0, 0, 0, 0],
            edges=[(1, 9, 0.70), (2, 9, 0.70), (3, 9, 0.70), (4, 9, 0.95)],
            prior={1: 7, 2: 7, 3: 7, 4: 12}, pinned_clusters={7, 12}, next_id=100)
        self.assertEqual(candidates[9], 12)

    def test_exact_tie_breaks_to_the_lowest_cluster_id(self):
        _, _, candidates = assign_cluster_ids(
            vids=[1, 4, 9], membership=[0, 0, 0],
            edges=[(1, 9, 0.9), (4, 9, 0.9)],
            prior={1: 12, 4: 7}, pinned_clusters={7, 12}, next_id=100)
        self.assertEqual(candidates[9], 7)

    def test_vertex_with_no_edge_into_any_pinned_cluster_breaks_to_lowest(self):
        """Reachable only indirectly: scores 0.0 against all, falls to the tiebreak."""
        _, _, candidates = assign_cluster_ids(
            vids=[1, 4, 8, 9], membership=[0, 0, 0, 0],
            edges=[(1, 8, 0.9), (4, 8, 0.9), (8, 9, 0.9)],
            prior={1: 12, 4: 7}, pinned_clusters={7, 12}, next_id=100)
        self.assertEqual(candidates[9], 7)

    def test_edge_direction_does_not_matter(self):
        """Edges are stored once as (least, greatest); both endpoints must score."""
        labels, _, candidates = assign_cluster_ids(
            vids=[9, 1], membership=[0, 0], edges=[(1, 9, 0.9)],
            prior={1: 7}, pinned_clusters={7}, next_id=100)
        self.assertEqual(labels, [100, 7])
        self.assertEqual(candidates, {9: 7})

    def test_fresh_ids_do_not_reuse_a_preserved_pinned_id(self):
        labels, next_id, _ = assign_cluster_ids(
            vids=[1, 9], membership=[0, 1], edges=[],
            prior={1: 7}, pinned_clusters={7}, next_id=100)
        self.assertEqual(labels, [7, 100])
        self.assertEqual(next_id, 101)

    def test_empty_group(self):
        labels, next_id, candidates = assign_cluster_ids(
            vids=[], membership=[], edges=[],
            prior={}, pinned_clusters=set(), next_id=100)
        self.assertEqual(labels, [])
        self.assertEqual(next_id, 100)
        self.assertEqual(candidates, {})

    def test_prior_row_whose_cluster_is_pinned_in_another_group_is_not_honoured(self):
        """pinned_clusters is per-group, so a group-hopping row falls through."""
        labels, next_id, candidates = assign_cluster_ids(
            vids=[1], membership=[0], edges=[],
            prior={1: 7}, pinned_clusters=set(), next_id=100)
        self.assertEqual(labels, [100])
        self.assertEqual(next_id, 101)
        self.assertEqual(candidates, {})


if __name__ == "__main__":
    unittest.main()
