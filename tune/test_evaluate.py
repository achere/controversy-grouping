"""Exercises evaluate.sh end to end with a fake LLM backend.
Run from tune/:  uv run python -m unittest test_evaluate -v"""
import json
import os
import subprocess
import unittest
from pathlib import Path

import session as s
from test_session import make_session, scored

TUNE = Path(__file__).resolve().parent
REPO = TUNE.parent


class TestEvaluateSh(unittest.TestCase):

    def run_eval(self, d, reply_text):
        env = dict(os.environ, LLM="tune/testdata/fake_llm.sh", MODEL="m", FAKE_LLM_REPLY=reply_text)
        return subprocess.run([str(TUNE / "evaluate.sh"), str(s.run_dir(d, 1))],
                              cwd=REPO, env=env, capture_output=True, text=True)

    def test_good_reply_writes_params_with_label(self):
        d = make_session()
        scored(d, 1, {"SIM_THRESHOLD": 0.9}, 0.75, True)
        r = self.run_eval(d, json.dumps({"reviews": [], "next_params": {"SIM_THRESHOLD": 0.8},
                                         "stop": False, "rationale": "go"}))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(s.read_json(s.params_path(d, 2))["proposed_by"], "fake_llm:m")

    def test_bad_reply_fails(self):
        d = make_session()
        scored(d, 1, {"SIM_THRESHOLD": 0.9}, 0.75, True)
        r = self.run_eval(d, "I refuse")
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue((s.run_dir(d, 1) / "evaluator_error.txt").exists())

    def test_missing_llm_env_fails(self):
        d = make_session()
        scored(d, 1, {"SIM_THRESHOLD": 0.9}, 0.75, True)
        env = {k: v for k, v in os.environ.items() if k != "LLM"}
        r = subprocess.run([str(TUNE / "evaluate.sh"), str(s.run_dir(d, 1))],
                           cwd=REPO, env=env, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("LLM", r.stderr)


if __name__ == "__main__":
    unittest.main()
