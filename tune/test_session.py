"""Unit cover for session-directory helpers. Standard library only.

Run from tune/:  uv run python -m unittest test_session -v
"""
import json
import tempfile
import unittest
from pathlib import Path

import session as s

CONFIG = {
    "curated_csv": "curated.csv",
    "bg_rmpm_id": 500,
    "max_runs": 5,
    "objective": {"epsilon": 0.01, "patience": 2},
    "bounds": {
        "KNN_K": {"type": "int", "min": 5, "max": 100},
        "SIM_THRESHOLD": {"type": "float", "min": 0.3, "max": 0.95},
    },
    "fixed": {"LEIDEN_SEED": 42},
    "evaluator": {"cmd": ["true"]},
}


def make_session(config=CONFIG):
    d = Path(tempfile.mkdtemp())
    (d / "params").mkdir()
    (d / "config.json").write_text(json.dumps(config))
    return d


def scored(session, n, params, recall, feasible, items=()):
    s.atomic_write(s.params_path(session, n), json.dumps(params))
    s.atomic_write(s.run_dir(session, n) / "metrics.json", json.dumps({
        "precision": 1.0, "recall": recall, "over_merged_pairs": 0 if feasible else 3,
        "feasible": feasible, "items": list(items)}))


class TestConfigAndParams(unittest.TestCase):

    def test_defaults_filled(self):
        cfg = s.load_config(make_session({k: v for k, v in CONFIG.items()
                                          if k not in ("max_runs", "objective", "fixed")}))
        self.assertEqual(cfg["max_over_merged_pairs"], 0)
        self.assertEqual(cfg["max_runs"], 40)
        self.assertEqual(cfg["objective"], {"epsilon": 0.005, "patience": 5})
        self.assertEqual(cfg["review_cap"], 20)

    def test_missing_required_key(self):
        bad = dict(CONFIG); del bad["bounds"]
        with self.assertRaisesRegex(s.ConfigError, "bounds"):
            s.load_config(make_session(bad))

    def test_knob_both_tunable_and_fixed_rejected(self):
        bad = dict(CONFIG, fixed={"KNN_K": 25})
        with self.assertRaisesRegex(s.ConfigError, "both"):
            s.load_config(make_session(bad))

    def test_validate_params_types_and_metadata(self):
        cfg = s.load_config(make_session())
        out = s.validate_params({"KNN_K": 25.0, "SIM_THRESHOLD": 0.8, "rationale": "x"}, cfg)
        self.assertEqual(out, {"KNN_K": 25, "SIM_THRESHOLD": 0.8})
        self.assertIsInstance(out["KNN_K"], int)

    def test_validate_params_rejections(self):
        cfg = s.load_config(make_session())
        for params, msg in [({"KNN_K": 2}, "outside"), ({"KNN_K": 2.5}, "integer"),
                            ({"FOO": 1}, "not a tunable"), ({"LEIDEN_SEED": 1}, "fixed"),
                            ({"SIM_THRESHOLD": "0.8"}, "not a number"), ({"KNN_K": True}, "not a number")]:
            with self.subTest(params=params), self.assertRaisesRegex(s.ParamError, msg):
                s.validate_params(params, cfg)

    def test_effective_env_includes_fixed(self):
        cfg = s.load_config(make_session())
        self.assertEqual(s.effective_env({"KNN_K": 25}, cfg), {"LEIDEN_SEED": "42", "KNN_K": "25"})


class TestRunsAndHistory(unittest.TestCase):

    def test_list_params_ignores_tmp_and_junk(self):
        d = make_session()
        for name in ("0001.json", "0003.json", "0002.json.tmp", "notes.txt"):
            (d / "params" / name).write_text("{}")
        self.assertEqual(s.list_params(d), [1, 3])
        self.assertEqual(s.next_param_number(d), 4)

    def test_write_new_params_never_overwrites(self):
        d = make_session()
        s.atomic_write(s.params_path(d, 1), "{}")
        real = s.next_param_number
        s.next_param_number = lambda session, _calls=[]: (_calls.append(1), 1 if len(_calls) == 1 else real(session))[1]
        try:
            n = s.write_new_params(d, {"KNN_K": 25})
        finally:
            s.next_param_number = real
        self.assertEqual(n, 2)
        self.assertEqual(s.read_json(s.params_path(d, 1)), {})
        self.assertEqual(s.read_json(s.params_path(d, 2)), {"KNN_K": 25})
        self.assertEqual(sorted(p.name for p in (d / "params").iterdir()), ["0001.json", "0002.json"])

    def test_status_and_history(self):
        d = make_session()
        scored(d, 1, {"KNN_K": 25}, 0.5, True)
        s.atomic_write(s.params_path(d, 2), "not json")
        s.atomic_write(s.run_dir(d, 2) / "failed.txt", "invalid params: boom\n")
        s.atomic_write(s.params_path(d, 3), "{}")
        self.assertEqual([s.run_status(d, n) for n in (1, 2, 3)], ["scored", "failed", "pending"])
        rows = s.history(d)
        self.assertEqual([r["run"] for r in rows], [1, 2])
        self.assertEqual(rows[1]["params"], {})
        self.assertIn("boom", rows[1]["failed"])

    def test_find_duplicate(self):
        d = make_session(); cfg = s.load_config(d)
        s.atomic_write(s.params_path(d, 1), json.dumps({"KNN_K": 25, "rationale": "a"}))
        s.atomic_write(s.params_path(d, 2), json.dumps({"KNN_K": 25.0}))
        self.assertEqual(s.find_duplicate(d, {"KNN_K": 25}, cfg), 1)
        self.assertIsNone(s.find_duplicate(d, {"KNN_K": 25}, cfg, before=1))
        self.assertEqual(s.find_duplicate(d, {"KNN_K": 25}, cfg, before=2), 1)
        self.assertIsNone(s.find_duplicate(d, {"KNN_K": 26}, cfg))


class TestReviews(unittest.TestCase):

    def test_new_items_excludes_reviewed_and_caps(self):
        d = make_session()
        items = [{"key": k, "kind": "split", "pairs": 1, "clusters": [[1], [2]]} for k in ("a", "b", "c")]
        scored(d, 1, {}, 0.5, True, items)
        s.append_reviews(d, [{"key": "a", "verdict": "ambiguous"}])
        self.assertEqual([i["key"] for i in s.new_items(d, 1, 10)], ["b", "c"])
        self.assertEqual([i["key"] for i in s.new_items(d, 1, 1)], ["b"])

    def test_first_review_wins(self):
        d = make_session()
        s.append_reviews(d, [{"key": "a", "verdict": "unrelated"}])
        s.append_reviews(d, [{"key": "a", "verdict": "ambiguous"}])
        self.assertEqual(s.load_reviews(d)["a"]["verdict"], "unrelated")

    def test_item_ids(self):
        self.assertEqual(s.item_ids({"kind": "over_merge", "groups": {"a": [3, 1], "b": [2]}}), [1, 2, 3])
        self.assertEqual(s.item_ids({"kind": "split", "clusters": [[5], [4]]}), [4, 5])


class TestStopAndBest(unittest.TestCase):

    def rows(self, spec):
        return [{"run": i + 1, "status": "scored", "params": {},
                 "metrics": {"recall": r, "feasible": f, "over_merged_pairs": o}}
                for i, (r, f, o) in enumerate(spec)]

    def test_best_run_prefers_recall_then_fewer_over_then_earlier(self):
        rows = self.rows([(0.5, True, 0), (0.9, True, 1), (0.9, True, 0), (0.99, False, 5), (0.9, True, 0)])
        self.assertEqual(s.best_run(rows)["run"], 3)

    def test_best_run_none_when_nothing_feasible(self):
        self.assertIsNone(s.best_run(self.rows([(0.9, False, 3)])))

    def test_patience_only_counts_after_first_feasible(self):
        rows = self.rows([(0.9, False, 3)] * 4)
        self.assertIsNone(s.runs_since_improvement(rows, 0.01))
        cfg = s.load_config(make_session(dict(CONFIG, max_runs=99)))
        self.assertIsNone(s.stop_reason(rows, cfg))

    def test_converged_after_patience_runs_without_epsilon_gain(self):
        cfg = s.load_config(make_session(dict(CONFIG, max_runs=99)))
        rows = self.rows([(0.75, True, 0), (1.0, True, 0), (1.0, True, 0), (0.9, False, 3)])
        self.assertEqual(s.runs_since_improvement(rows, 0.01), 2)
        self.assertIn("converged", s.stop_reason(rows, cfg))

    def test_budget(self):
        cfg = s.load_config(make_session())
        self.assertIn("budget", s.stop_reason(self.rows([(0.1 * i, True, 0) for i in range(5)]), cfg))

    def test_failed_runs_count_toward_budget_and_patience(self):
        cfg = s.load_config(make_session())
        rows = self.rows([(0.5, True, 0)]) + [
            {"run": n, "status": "failed", "params": {}, "failed": "x"} for n in (2, 3)]
        self.assertIn("converged", s.stop_reason(rows, cfg))

    def test_history_table(self):
        cfg = s.load_config(make_session())
        rows = self.rows([(0.75, True, 0)])
        rows[0]["params"] = {"SIM_THRESHOLD": 0.9}
        rows[0]["metrics"]["precision"] = 1.0
        rows.append({"run": 2, "status": "failed", "params": {}, "failed": ""})
        table = s.history_table(rows, cfg)
        self.assertIn("| 0001 | default | 0.9 | 1.0000 | 0.7500 | 0 | yes |", table)
        self.assertIn("| 0002 | default | default | — | — | — | failed:  |", table)


class TestTexts(unittest.TestCase):

    def test_load_texts(self):
        d = make_session()
        (d / "controversies.jsonl").write_text(json.dumps({"id": 1, "title": "t", "body": "b"}) + "\n")
        self.assertEqual(s.load_texts(d), {1: {"title": "t", "body": "b"}})
        self.assertEqual(s.load_texts(make_session()), {})


if __name__ == "__main__":
    unittest.main()
