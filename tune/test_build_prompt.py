"""Run from tune/:  uv run python -m unittest test_build_prompt -v"""
import json
import unittest

import session as s
from build_prompt import build_prompt
from test_session import make_session, scored

ITEM = {"key": "over:g1|g2", "kind": "over_merge", "pairs": 3,
        "groups": {"g1": [1], "g2": [4]}}


class TestBuildPrompt(unittest.TestCase):

    def setUp(self):
        self.d = make_session()
        (self.d / "controversies.jsonl").write_text(
            json.dumps({"id": 1, "title": "Oil spill", "body": "x" * 900 + "\nmore"}) + "\n"
            + json.dumps({"id": 4, "title": "Bonus row", "body": "pay"}) + "\n")
        scored(self.d, 1, {"SIM_THRESHOLD": 0.75}, 1.0, False, [ITEM])

    def test_contains_goal_bounds_history_and_item(self):
        p = build_prompt(self.d, 1)
        self.assertIn("over_merged_pairs ≤ 0", p)
        self.assertIn("SIM_THRESHOLD: float in [0.3, 0.95]", p)
        self.assertIn("LEIDEN_SEED=42", p)
        self.assertIn("| 0001 |", p)
        self.assertIn("### over:g1|g2", p)
        self.assertIn("[1] Oil spill", p)
        self.assertIn("x" * 500, p)                 # body truncated to 500 chars
        self.assertNotIn("x" * 501, p)
        self.assertIn('"next_params"', p)

    def test_reviewed_items_move_to_digest(self):
        s.append_reviews(self.d, [{"key": "over:g1|g2", "kind": "over_merge",
                                   "verdict": "unrelated", "reason": "different events"}])
        p = build_prompt(self.d, 1)
        self.assertNotIn("### over:g1|g2", p)
        self.assertIn("over:g1|g2: unrelated — different events", p)

    def test_failed_run_and_retry_reason(self):
        s.atomic_write(s.params_path(self.d, 2), json.dumps({"KNN_K": 5}))
        s.atomic_write(s.run_dir(self.d, 2) / "failed.txt", "pipeline failed: exit 1\n")
        p = build_prompt(self.d, 2, retry_reason="that parameter set was already run as 0001")
        self.assertIn("This run failed", p)
        self.assertIn("pipeline failed: exit 1", p)
        self.assertIn("already run as 0001", p)


if __name__ == "__main__":
    unittest.main()
