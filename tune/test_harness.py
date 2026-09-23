"""The harness loop against a fake pipeline (no database, no LLM).
Run from tune/:  uv run python -m unittest test_harness -v"""
import json
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

import session as s
from harness import Harness

TUNE = Path(__file__).resolve().parent
STUB = [sys.executable, str(TUNE / "testdata" / "stub_evaluator.py")]


def fake_pipeline(calls):
    """Mirrors the e2e geometry: 504 is ~0.80 from 501-503, 506 ~0.90 from 505."""
    def run(env, rd):
        calls.append(dict(env))
        t = float(env.get("SIM_THRESHOLD", "0.6"))
        c = {501: 1, 502: 1, 503: 1, 504: 2, 505: 3, 506: 4, 507: 5}
        if t < 0.9:
            c[506] = 3
        if t < 0.8:
            c[504] = 1
        return c
    return run


def make(cmd=STUB, **overrides):
    d = Path(tempfile.mkdtemp())
    (d / "params").mkdir()
    shutil.copy(TUNE / "testdata" / "curated_fixture.csv", d / "curated.csv")
    cfg = {"curated_csv": "curated.csv", "bg_rmpm_id": 500, "max_runs": 10,
           "objective": {"epsilon": 0.001, "patience": 2},
           "bounds": {"SIM_THRESHOLD": {"type": "float", "min": 0.3, "max": 0.95}},
           "fixed": {"LEIDEN_SEED": 42},
           "evaluator": {"cmd": cmd, "timeout_s": 30}}
    cfg.update(overrides)
    (d / "config.json").write_text(json.dumps(cfg))
    return d


def seed(d, n=1, sim=0.95):
    s.atomic_write(s.params_path(d, n), json.dumps({"SIM_THRESHOLD": sim}))


def run_to_end(d, pipeline, max_steps=2000):
    h = Harness(d, pipeline, poll_s=0.01)
    for _ in range(max_steps):
        if not h.step():
            return h
        time.sleep(0.01)
    raise AssertionError("harness did not finish")


class TestHarness(unittest.TestCase):

    def test_full_loop_converges_and_picks_best(self):
        d = make(); seed(d); calls = []
        run_to_end(d, fake_pipeline(calls))
        self.assertEqual([c["SIM_THRESHOLD"] for c in calls], ["0.95", "0.85", "0.75", "0.65"])
        self.assertTrue(all(c["LEIDEN_SEED"] == "42" for c in calls))
        self.assertIn("converged", (d / "STOP").read_text())
        best = s.read_json(d / "best.json")
        self.assertEqual(best["best"]["run"], 2)
        self.assertEqual(best["best"]["recall"], 1.0)
        self.assertFalse(s.read_json(s.run_dir(d, 3) / "metrics.json")["feasible"])
        self.assertTrue((d / "report.md").exists())
        self.assertIn("over:g1|g2", s.load_reviews(d))

    def test_resume_skips_scored_runs(self):
        d = make(max_runs=2); seed(d); calls = []
        run_to_end(d, fake_pipeline(calls))
        (d / "STOP").unlink(); (d / "best.json").unlink()
        d_cfg = s.read_json(d / "config.json"); d_cfg["max_runs"] = 3
        (d / "config.json").write_text(json.dumps(d_cfg))
        seed(d, 3, 0.55)
        calls2 = []
        run_to_end(d, fake_pipeline(calls2))
        self.assertEqual([c["SIM_THRESHOLD"] for c in calls2], ["0.55"])

    def test_resume_respawns_evaluator_when_no_successor(self):
        d = make(max_runs=2); seed(d); calls = []
        h = Harness(d, fake_pipeline(calls), poll_s=0.01)
        h.run_one(1)                       # scored, but no evaluator ever ran
        run_to_end(d, fake_pipeline(calls))
        self.assertEqual(s.list_params(d), [1, 2])

    def test_hand_dropped_duplicate_and_invalid_params_fail_without_running(self):
        d = make(); calls = []
        h = Harness(d, fake_pipeline(calls), poll_s=0.01)
        seed(d, 1, 0.95); h.run_one(1)
        seed(d, 2, 0.95); h.run_one(2)
        s.atomic_write(s.params_path(d, 3), "{broken")
        h.run_one(3)
        s.atomic_write(s.params_path(d, 4), json.dumps({"SIM_THRESHOLD": 0.95, "LEIDEN_SEED": 1}))
        h.run_one(4)
        self.assertEqual(len(calls), 1)
        self.assertIn("duplicate of run 0001", (s.run_dir(d, 2) / "failed.txt").read_text())
        self.assertIn("invalid params", (s.run_dir(d, 3) / "failed.txt").read_text())
        self.assertIn("fixed", (s.run_dir(d, 4) / "failed.txt").read_text())

    def test_pipeline_error_is_recorded_and_evaluator_still_runs(self):
        d = make(max_runs=2); seed(d)

        def broken(env, rd):
            raise s.PipelineError("go run exited 1")
        run_to_end(d, broken)
        self.assertIn("go run exited 1", (s.run_dir(d, 1) / "failed.txt").read_text())
        self.assertEqual(s.list_params(d), [1, 2])
        self.assertEqual(s.read_json(d / "best.json")["best"], None)

    def test_evaluator_failing_twice_stops(self):
        d = make(cmd=[sys.executable, "-c", "import sys; sys.exit(3)"]); seed(d)
        run_to_end(d, fake_pipeline([]))
        self.assertIn("evaluator failed twice on run 0001", (d / "STOP").read_text())
        self.assertEqual((s.run_dir(d, 1) / "evaluator.log").read_text().count("--- attempt"), 2)

    def test_retry_passes_reason(self):
        script = ("import os, sys; from pathlib import Path\n"
                  "rd = Path(sys.argv[1])\n"
                  "if not os.environ.get('EVALUATOR_RETRY_REASON'):\n"
                  "    (rd / 'evaluator_error.txt').write_text('bad json\\n'); sys.exit(1)\n"
                  "(rd.parent.parent / 'STOP').write_text('retried: ' + os.environ['EVALUATOR_RETRY_REASON'])\n")
        d = make(cmd=[sys.executable, "-c", script]); seed(d)
        run_to_end(d, fake_pipeline([]))
        self.assertEqual((d / "STOP").read_text(), "retried: bad json")

    def test_evaluator_exiting_zero_without_output_stops(self):
        d = make(cmd=[sys.executable, "-c", "pass"]); seed(d)
        run_to_end(d, fake_pipeline([]))
        self.assertIn("without writing", (d / "STOP").read_text())

    def test_hand_dropped_params_preempt_running_evaluator(self):
        d = make(cmd=[sys.executable, "-c", "import time; time.sleep(30)"], max_runs=5); seed(d)
        calls = []
        h = Harness(d, fake_pipeline(calls), poll_s=0.01)
        h.step()                                   # runs 0001, spawns the sleeper
        first = h.evaluator.proc
        seed(d, 2, 0.85)
        h.step()                                   # runs 0002, spawns a fresh evaluator
        self.assertIsNotNone(first.poll())         # stale evaluator was killed
        self.assertEqual(h.evaluator.n, 2)
        (d / "STOP").write_text("test\n")
        self.assertFalse(h.step())                 # finish kills the second sleeper
        self.assertEqual(len(calls), 2)

    def test_stale_evaluator_killed_before_the_hand_dropped_run_starts(self):
        """A real pipeline run takes minutes; the stale evaluator must not get
        to finish (and write a proposal) while it runs."""
        d = make(cmd=[sys.executable, "-c", "import time; time.sleep(30)"], max_runs=5); seed(d)
        seen = []
        inner = fake_pipeline([])
        alive = lambda: h.evaluator is not None and h.evaluator.proc.poll() is None  # noqa: E731
        h = Harness(d, lambda env, rd: (seen.append(alive()), inner(env, rd))[1], poll_s=0.01)
        h.step()                                   # runs 0001, spawns the sleeper
        first = h.evaluator.proc
        seed(d, 2, 0.85)
        h.step()                                   # must kill the sleeper BEFORE running 0002
        self.assertIsNotNone(first.returncode)
        self.assertEqual(seen, [False, False])     # no evaluator alive while 0002 ran
        (d / "STOP").write_text("test\n")
        h.step()

    def test_lock_prevents_two_harnesses_on_one_session(self):
        d = make(); seed(d)
        h1 = Harness(d, fake_pipeline([]), poll_s=0.01)
        h1.lock()
        with self.assertRaisesRegex(RuntimeError, "another harness"):
            Harness(d, fake_pipeline([]), poll_s=0.01).lock()
        h1.unlock()
        Harness(d, fake_pipeline([]), poll_s=0.01).lock()

    def test_interrupt_kills_the_evaluator(self):
        d = make(cmd=[sys.executable, "-c", "import time; time.sleep(30)"]); seed(d)
        h = Harness(d, fake_pipeline([]), poll_s=0.01)
        original, calls = h.step, []

        def step():
            calls.append(1)
            if len(calls) == 3:
                raise KeyboardInterrupt
            return original()
        h.step = step
        with self.assertRaises(KeyboardInterrupt):
            h.run()
        self.assertIsNotNone(h.evaluator.proc.poll())

    def test_evaluator_timeout_counts_as_failure(self):
        d = make(cmd=[sys.executable, "-c", "import time; time.sleep(30)"],
                 evaluator={"cmd": [sys.executable, "-c", "import time; time.sleep(30)"], "timeout_s": 0.2})
        seed(d)
        run_to_end(d, fake_pipeline([]))
        self.assertIn("timed out", (d / "STOP").read_text())

    def test_kill_survives_eperm_from_an_exiting_process_group(self):
        """An evaluator that just wrote STOP is mid-exit when finish() kills it;
        on macOS killpg then raises EPERM. kill() must fall back to the leader
        and reap it rather than crash finish() (no best.json, no report)."""
        import harness
        d = make(cmd=[sys.executable, "-c", "import time; time.sleep(30)"]); seed(d)
        h = Harness(d, fake_pipeline([]), poll_s=0.01)
        h.run_one(1)
        ev = harness.Evaluator(d, h.cfg, 1)
        real = harness.os.killpg

        def eperm(pid, sig):
            raise PermissionError(1, "Operation not permitted")
        harness.os.killpg = eperm
        try:
            ev.kill()
        finally:
            harness.os.killpg = real
        self.assertIsNotNone(ev.proc.returncode)

    def test_budget_stop(self):
        d = make(max_runs=1); seed(d)
        run_to_end(d, fake_pipeline([]))
        self.assertIn("budget", (d / "STOP").read_text())


if __name__ == "__main__":
    unittest.main()
