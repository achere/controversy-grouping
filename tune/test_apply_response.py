"""Run from tune/:  uv run python -m unittest test_apply_response -v"""
import json
import subprocess
import sys
import unittest
from pathlib import Path

import session as s
from apply_response import ResponseError, apply, extract_json
from test_session import make_session, scored

ITEMS = [{"key": "over:g1|g2", "kind": "over_merge", "pairs": 3, "groups": {"g1": [1], "g2": [4]}},
         {"key": "split:g3", "kind": "split", "pairs": 1, "clusters": [[5], [6]]}]


def reply(**kw):
    body = {"reviews": [], "next_params": {"SIM_THRESHOLD": 0.8}, "stop": False, "rationale": "r"}
    body.update(kw)
    return json.dumps(body)


class TestExtract(unittest.TestCase):

    def test_bare_prose_and_fence(self):
        self.assertEqual(extract_json('{"a": {"b": 1}}'), {"a": {"b": 1}})
        self.assertEqual(extract_json('Sure! {"a": {"b": 1}} Hope it helps.'), {"a": {"b": 1}})
        self.assertEqual(extract_json('Here:\n```json\n{"a": {"b": 1}}\n```\nDone'), {"a": {"b": 1}})

    def test_shapes_llms_actually_produce(self):
        want = {"stop": True, "next_params": None}
        body = json.dumps(want)
        for text in (f"```JSON\n{body}\n```",
                     f"```python\nprint(1)\n```\nThen:\n```json\n{body}\n```",
                     f"I considered {{alternatives}} first. {body}",
                     f"{body}\nNote: {{see above}}",
                     json.dumps({"stop": True, "next_params": None, "rationale": "a ``` b"})):
            with self.subTest(text=text):
                self.assertEqual({k: extract_json(text)[k] for k in want}, want)

    def test_garbage(self):
        for text in ("no json here", "{not json}", "[1, 2]"):
            with self.subTest(text=text), self.assertRaises(ResponseError):
                extract_json(text)


class TestApply(unittest.TestCase):

    def setUp(self):
        self.d = make_session()
        scored(self.d, 1, {"SIM_THRESHOLD": 0.9}, 0.75, True, ITEMS)

    def test_writes_next_params_and_reviews(self):
        out = apply(self.d, 1, reply(reviews=[
            {"key": "over:g1|g2", "verdict": "unrelated", "reason": "different events"}]), "pi:m")
        self.assertEqual(out, "params:0002")
        p = s.read_json(s.params_path(self.d, 2))
        self.assertEqual(p, {"SIM_THRESHOLD": 0.8, "rationale": "r", "proposed_by": "pi:m"})
        r = s.load_reviews(self.d)["over:g1|g2"]
        self.assertEqual((r["kind"], r["first_seen_run"], r["controversy_ids"]), ("over_merge", 1, [1, 4]))

    def test_stop(self):
        self.assertEqual(apply(self.d, 1, reply(next_params=None, stop=True, rationale="done"), "x"), "stop")
        self.assertEqual((self.d / "STOP").read_text(), "evaluator: done\n")

    def test_rejections_write_nothing(self):
        cases = [
            (reply(reviews=[{"key": "over:zz|yy", "verdict": "unrelated", "reason": "x"}]), "not one of"),
            (reply(reviews=[{"key": "split:g3", "verdict": "unrelated", "reason": "x"}]), "verdict"),
            (reply(reviews=[{"key": "split:g3", "verdict": "should_merge", "reason": ""}]), "reason"),
            (reply(next_params={"SIM_THRESHOLD": 2.0}), "outside"),
            (reply(next_params={"LEIDEN_SEED": 1}), "fixed"),
            (reply(next_params={"rationale": "x"}), "parameter names"),
            (reply(next_params=None, stop=False), "exactly one"),
            (reply(stop=True), "exactly one"),
            (reply(next_params={"SIM_THRESHOLD": 0.9}), "already run as 0001"),
        ]
        for text, msg in cases:
            with self.subTest(msg=msg), self.assertRaisesRegex(ResponseError, msg):
                apply(self.d, 1, text, "x")
        self.assertEqual(s.list_params(self.d), [1])
        self.assertEqual(s.load_reviews(self.d), {})
        self.assertFalse((self.d / "STOP").exists())

    def test_superseded_run_is_rejected(self):
        """A stale evaluator (its run is no longer the latest params file) must
        not write a proposal or STOP."""
        s.atomic_write(s.params_path(self.d, 2), json.dumps({"SIM_THRESHOLD": 0.7}))
        with self.assertRaisesRegex(ResponseError, "superseded"):
            apply(self.d, 1, reply(next_params=None, stop=True), "x")
        self.assertFalse((self.d / "STOP").exists())
        self.assertEqual(s.list_params(self.d), [1, 2])

    def test_duplicate_review_in_one_reply_kept_once(self):
        rv = {"key": "split:g3", "verdict": "should_merge", "reason": "same"}
        apply(self.d, 1, reply(reviews=[rv, dict(rv, verdict="ambiguous")]), "x")
        lines = (self.d / "reviews.jsonl").read_text().splitlines()
        self.assertEqual(len(lines), 1)

    def test_failed_run_accepts_params_without_reviews(self):
        s.atomic_write(s.params_path(self.d, 2), json.dumps({"KNN_K": 5}))
        s.atomic_write(s.run_dir(self.d, 2) / "failed.txt", "pipeline failed\n")
        self.assertEqual(apply(self.d, 2, reply(), "x"), "params:0003")

    def test_cli_writes_error_file_and_exits_1(self):
        rd = s.run_dir(self.d, 1)
        here = Path(__file__).resolve().parent
        r = subprocess.run([sys.executable, str(here / "apply_response.py"), str(rd)],
                           input="nonsense", text=True, capture_output=True)
        self.assertEqual(r.returncode, 1)
        self.assertTrue((rd / "evaluator_error.txt").read_text().startswith("no JSON object"))
        r = subprocess.run([sys.executable, str(here / "apply_response.py"), str(rd)],
                           input=reply(), text=True, capture_output=True, env={"PROPOSED_BY": "t", "PATH": ""})
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "params:0002"))
        self.assertFalse((rd / "evaluator_error.txt").exists())


if __name__ == "__main__":
    unittest.main()
