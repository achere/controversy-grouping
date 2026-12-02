import copy
import unittest

from demo_schema import SchemaError, validate


def minimal():
    """Two headlines of one event, a 1x2 grid."""
    score = {"over_merged_pairs": 0, "missed_pairs": 0, "predicted_clusters": 1,
             "curated_groups": 1, "curated_pairs": 1, "precision": 1.0, "recall": 1.0}
    return {
        "meta": {"knn_k": 25, "leiden_seed": 42},
        "events": [{"key": "pay", "name": "Pay", "color_slot": 1}],
        "headlines": [
            {"id": 1, "event": "pay", "label": "a", "headline": "A", "model_text": "A",
             "outlet": "x.com", "date": "2018-01-01", "x": 0.1, "y": 0.2},
            {"id": 2, "event": "pay", "label": "b", "headline": "B", "model_text": "B",
             "outlet": "y.com", "date": "2018-01-02", "x": 0.8, "y": 0.9},
        ],
        "similarity": [[1.0, 0.8], [0.8, 1.0]],
        "grid": {"sim_threshold": [0.9], "leiden_resolution": [0.9, 0.5]},
        "runs": [
            {"t": 0, "r": 0, "edges": [], "groups": [0, 1], "score": dict(score, missed_pairs=1,
                                                                            predicted_clusters=2, recall=0.0)},
            {"t": 0, "r": 1, "edges": [[0, 1, 0.8]], "groups": [0, 0], "score": score},
        ],
        "presets": {"strict": {"t": 0, "r": 0}, "balanced": {"t": 0, "r": 1},
                    "loose": {"t": 0, "r": 1}},
        "slide_pairs": {"close": [0, 1], "far": [0, 1]},
        "examples": {"over_merge": {"preset": "loose", "events": ["pay"]},
                     "under_merge": {"preset": "strict", "event": "pay"}},
        "discussion": {"pair": [0, 1], "together": 1, "panel": 5},
    }


class ValidateTest(unittest.TestCase):
    def test_minimal_document_is_valid(self):
        validate(minimal())

    def broken(self, mutate):
        doc = copy.deepcopy(minimal())
        mutate(doc)
        with self.assertRaises(SchemaError):
            validate(doc)

    def test_missing_top_level_key(self):
        self.broken(lambda d: d.pop("presets"))

    def test_groups_must_cover_every_headline(self):
        self.broken(lambda d: d["runs"][0].__setitem__("groups", [0]))

    def test_similarity_must_be_square_over_headlines(self):
        self.broken(lambda d: d.__setitem__("similarity", [[1.0, 0.8]]))

    def test_every_grid_point_needs_exactly_one_run(self):
        self.broken(lambda d: d["runs"].pop())

    def test_edge_endpoints_must_be_headline_indices(self):
        self.broken(lambda d: d["runs"][1].__setitem__("edges", [[0, 2, 0.8]]))

    def test_headline_event_must_be_a_known_event(self):
        self.broken(lambda d: d["headlines"][0].__setitem__("event", "nope"))

    def test_discussion_pair_must_be_headline_indices(self):
        self.broken(lambda d: d["discussion"].update(pair=[0, 2]))

    def test_discussion_count_cannot_exceed_the_panel(self):
        self.broken(lambda d: d["discussion"].update(together=6))

    def test_preset_must_name_a_grid_point(self):
        self.broken(lambda d: d["presets"].__setitem__("loose", {"t": 3, "r": 3}))


if __name__ == "__main__":
    unittest.main()
