"""Run from tune/:  uv run python -m unittest test_summarize -v"""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

import session as s
from summarize import render_report
from test_session import make_session, scored

TUNE = Path(__file__).resolve().parent
ITEM = {"key": "over:g1|g2", "kind": "over_merge", "pairs": 3, "groups": {"g1": [1], "g2": [4]}}
SPLIT = {"key": "split:g3", "kind": "split", "pairs": 1, "clusters": [[5], [6]]}


class TestSummarize(unittest.TestCase):

    def setUp(self):
        self.d = make_session()
        (self.d / "controversies.jsonl").write_text(
            json.dumps({"id": 1, "title": "Oil spill", "body": ""}) + "\n"
            + json.dumps({"id": 4, "title": "Spill cleanup bonus", "body": ""}) + "\n")
        scored(self.d, 1, {"SIM_THRESHOLD": 0.85}, 1.0, True, [SPLIT])
        scored(self.d, 2, {"SIM_THRESHOLD": 0.75}, 1.0, False, [ITEM, SPLIT])
        scored(self.d, 3, {"SIM_THRESHOLD": 0.65}, 1.0, False, [ITEM])
        s.append_reviews(self.d, [
            {"key": "over:g1|g2", "kind": "over_merge", "verdict": "curator_missed",
             "reason": "cleanup bonus is part of the spill story", "controversy_ids": [1, 4]},
            {"key": "split:g3", "kind": "split", "verdict": "should_merge",
             "reason": "same event", "controversy_ids": [5, 6]}])
        (self.d / "STOP").write_text("converged: …\n")

    def test_deterministic_sections(self):
        r = render_report(self.d, None)
        self.assertIn("## Winner", r)
        self.assertIn("run 0001", r)
        self.assertIn("converged", r)
        contention = r.split("## Points of contention")[1].split("## Known pipeline weaknesses")[0]
        self.assertIn("over:g1|g2 — curator_missed (seen in 2 runs)", contention)
        self.assertIn("Spill cleanup bonus", contention)
        weaknesses = r.split("## Known pipeline weaknesses")[1]
        self.assertIn("split:g3 — should_merge (seen in 2 runs)", weaknesses)
        self.assertIn("(LLM summary unavailable)", r)

    def test_no_feasible_run(self):
        d = make_session()
        scored(d, 1, {}, 1.0, False)
        self.assertIn("No feasible run", render_report(d, None))

    def test_cli_with_failing_llm_still_writes_report(self):
        env = dict(os.environ, LLM="/bin/false")
        r = subprocess.run([sys.executable, str(TUNE / "summarize.py"), str(self.d)],
                           env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("(LLM summary unavailable)", (self.d / "report.md").read_text())

    def test_cli_with_llm_includes_prose(self):
        env = dict(os.environ, LLM=str(TUNE / "testdata" / "fake_llm.sh"), FAKE_LLM_REPLY="- theme one")
        subprocess.run([sys.executable, str(TUNE / "summarize.py"), str(self.d)], env=env, check=True)
        self.assertIn("- theme one", (self.d / "report.md").read_text())


if __name__ == "__main__":
    unittest.main()
