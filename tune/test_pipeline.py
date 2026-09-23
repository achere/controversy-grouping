"""Run from tune/:  uv run python -m unittest test_pipeline -v"""
import unittest

from pipeline import pipeline_env


class TestPipelineEnv(unittest.TestCase):

    def test_scrubs_managed_keys_and_overrides_database_url(self):
        base = {"PATH": "/bin", "KNN_K": "50", "DATABASE_URL": "postgres://prod",
                "VIRTUAL_ENV": "/x/tune/.venv", "LEIDEN_SEED": "7"}
        out = pipeline_env(base, {"SIM_THRESHOLD": "0.8", "LEIDEN_SEED": "42"},
                           "postgres://tuning", {"KNN_K", "SIM_THRESHOLD", "LEIDEN_SEED"})
        self.assertEqual(out, {"PATH": "/bin", "SIM_THRESHOLD": "0.8", "LEIDEN_SEED": "42",
                               "DATABASE_URL": "postgres://tuning"})


if __name__ == "__main__":
    unittest.main()
