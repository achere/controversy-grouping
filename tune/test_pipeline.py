"""Run from tune/:  uv run python -m unittest test_pipeline -v"""
import unittest

from pipeline import pipeline_env, seconds_until_fresh_run_id


class TestPipelineEnv(unittest.TestCase):

    def test_scrubs_managed_keys_and_overrides_database_url(self):
        base = {"PATH": "/bin", "KNN_K": "50", "DATABASE_URL": "postgres://prod",
                "VIRTUAL_ENV": "/x/tune/.venv", "LEIDEN_SEED": "7"}
        out = pipeline_env(base, {"SIM_THRESHOLD": "0.8", "LEIDEN_SEED": "42"},
                           "postgres://tuning", {"KNN_K", "SIM_THRESHOLD", "LEIDEN_SEED"})
        self.assertEqual(out, {"PATH": "/bin", "SIM_THRESHOLD": "0.8", "LEIDEN_SEED": "42",
                               "DATABASE_URL": "postgres://tuning"})


class TestFreshRunId(unittest.TestCase):
    """ingest mints run_id = unix seconds; a stage started in the same second as
    the previous run collides on pipeline_runs' primary key."""

    def test_waits_past_the_newest_run_id(self):
        self.assertAlmostEqual(seconds_until_fresh_run_id(1000, now=1000.3), 0.7)
        self.assertAlmostEqual(seconds_until_fresh_run_id(1000, now=999.9), 1.1)

    def test_no_wait_when_clock_already_past(self):
        self.assertEqual(seconds_until_fresh_run_id(1000, now=1001.0), 0)
        self.assertEqual(seconds_until_fresh_run_id(None, now=5.0), 0)


if __name__ == "__main__":
    unittest.main()
