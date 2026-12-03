"""Scratch-schema guards (spec 2026-12-03 §4, §11), against the local compose
Postgres; skipped when it is not reachable. The stand-in "copy" of production
lives in public, next to pgvector: the layout where a missing scratch table
would fall back to the copy's tables."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import psycopg
from psycopg import sql

import dataset
from strip import build_input, content_hash, parse_input_version

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.append(str(REPO / "tune"))
import tuning_db  # noqa: E402

PG = os.environ.get("EXPLAINER_PG", "postgres://postgres:postgres@localhost:5432")
DB = "explainer_guard_test"
URL = f"{PG}/{DB}?sslmode=disable"
NAME = "guard_test"  # dataset name -> scratch schema explainer_guard_test
SCHEMA = dataset.scratch_schema(NAME)
MODEL, DIMS = "test-embed-model", 1536
ROWS = [  # id, title, body; business group 7, "ACME CORP"
    (11, "Acme refinery blast injures 12", "Acme said the fire at its Texas refinery is out."),
    (12, "Explosion at Acme's Texas plant", "Workers were hurt in a blast at the plant."),
    (13, "Acme CEO bonus doubles", ""),
]


def reachable():
    try:
        with psycopg.connect(f"{PG}/postgres?sslmode=disable", connect_timeout=2):
            return True
    except psycopg.OperationalError:
        return False


def go_schema(url, pgoptions=None):
    env = dict(os.environ, DATABASE_URL=url)
    env.pop("PGOPTIONS", None)
    if pgoptions:
        env["PGOPTIONS"] = pgoptions
    subprocess.run(["go", "run", "./cmd/ingest", "-stage=schema"], cwd=REPO / "ingest", env=env,
                   check=True, capture_output=True)


@unittest.skipUnless(reachable(), "local Postgres not reachable (podman compose up -d)")
class ScratchSchemaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with psycopg.connect(f"{PG}/postgres?sslmode=disable", autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(DB)))
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(DB)))
        go_schema(URL)  # the copy: production's tables in public
        version = parse_input_version((REPO / "ingest/internal/embed/runner.go").read_text())
        with psycopg.connect(URL) as conn:
            for cid, title, body in ROWS:
                conn.execute("INSERT INTO controversies (id, bg_rmpm_id, title, body, bg_rmpm_name, cluster_id) "
                             "VALUES (%s, 7, %s, %s, 'ACME CORP', %s)", (cid, title, body, 900 + cid))
                h = content_hash(version, MODEL, DIMS, build_input(title, body, "ACME CORP", 8191))
                vec = [0.0] * DIMS
                vec[cid % DIMS] = 1.0
                conn.execute("INSERT INTO controversy_embeddings (controversy_id, bg_rmpm_id, embedding, content_hash) "
                             "VALUES (%s, 7, %s::vector, %s)", (cid, json.dumps(vec), h))
            conn.execute("INSERT INTO controversies (id, bg_rmpm_id, title, body, bg_rmpm_name, cluster_id) "
                         "VALUES (99, 8, 'Other group', '', 'OTHER INC', 5)")
            conn.execute("INSERT INTO analyses_controversies VALUES (1, 11), (1, 12)")
        cls.tmp = tempfile.TemporaryDirectory()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        with psycopg.connect(URL, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(SCHEMA)))
            conn.execute("DROP INDEX IF EXISTS public.idx_embeddings_hnsw")
        self.before = self.copy_state()

    def copy_state(self):
        with psycopg.connect(URL) as conn:
            return {
                "rows": conn.execute("SELECT id, cluster_id FROM public.controversies ORDER BY id").fetchall(),
                "pins": conn.execute("SELECT * FROM public.analyses_controversies ORDER BY 2").fetchall(),
                "emb": conn.execute("SELECT count(*) FROM public.controversy_embeddings").fetchone()[0],
                "indexes": conn.execute("SELECT indexname FROM pg_indexes WHERE schemaname = 'public' "
                                        "ORDER BY 1").fetchall(),
            }

    def seed(self, source_schema="public"):
        folder = dataset.folder(NAME)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "selection.json").write_text(json.dumps({
            "source": {"kind": "postgres", "bg_rmpm_id": 7},
            "wording": {"record": "controversy", "records": "controversies", "subject": "Acme",
                        "grouped_by": "our team"},
            "events": [{"key": "blast", "name": "Blast", "color_slot": 1},
                       {"key": "bonus", "name": "Bonus", "color_slot": 2}],
            "records": [{"id": 11, "event": "blast", "label": "Blast"},
                        {"id": 12, "event": "blast", "label": "Explosion"},
                        {"id": 13, "event": "bonus", "label": "Bonus"}],
            "roles": {"problem": "blast", "trap": "bonus", "under_merge": "bonus",
                      "compare": {"anchor": 11, "close": 12, "far": 13}},
        }))
        env = {k: v for k, v in os.environ.items() if k not in ("PGOPTIONS", "EMBED_API_KEY", "VIRTUAL_ENV")}
        env.update(EXPLAINER_SOURCE_URL=URL, EXPLAINER_SOURCE_SCHEMA=source_schema, EXPLAINER_SCRATCH_URL=URL,
                   EMBED_MODEL=MODEL, EMBED_DIMENSIONS=str(DIMS), EMBED_MAX_TOKENS="8191")
        env.pop("EMBED_API_BASE_URL", None)
        return subprocess.run([sys.executable, str(HERE / "seed_db.py"), NAME], env=env, cwd=HERE,
                              capture_output=True, text=True)

    def tearDown(self):
        folder = dataset.folder(NAME)
        (folder / "selection.json").unlink(missing_ok=True)
        if folder.exists():
            folder.rmdir()

    def scratch(self, sql_text):
        with psycopg.connect(URL) as conn:
            return conn.execute(sql_text).fetchall()

    def test_full_seed_fills_the_scratch_schema_and_leaves_the_copy_alone(self):
        p = self.seed()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.scratch(f"SELECT id, bg_rmpm_id, body FROM {SCHEMA}.controversies ORDER BY id"),
                         [(11, 7, ROWS[0][2]), (12, 7, ROWS[1][2]), (13, 7, "")])
        self.assertEqual(self.scratch(f"SELECT count(*) FROM {SCHEMA}.controversy_embeddings"), [(3,)])
        self.assertEqual(self.scratch(f"SELECT bg_rmpm_id FROM {SCHEMA}.tuning_marker"), [(7,)])
        self.assertEqual(self.copy_state(), self.before)

    def test_go_embed_stage_finds_every_copied_embedding_current(self):
        # The copied content hashes were made by strip.build_input: the Go embed
        # stage re-computes them with buildInput and must find nothing to embed
        # (it has no API to call). This proves the Python copy exact for bodies.
        p = self.seed()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("0 embedded, 3 unchanged", p.stdout + p.stderr)

    def test_refuses_a_scratch_schema_named_like_the_source_schema(self):
        p = self.seed(source_schema=SCHEMA)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("same", p.stdout + p.stderr)

    def test_refuses_when_the_drop_index_would_reach_the_copy(self):
        with psycopg.connect(URL, autocommit=True) as conn:
            conn.execute("CREATE INDEX idx_embeddings_hnsw ON public.controversy_embeddings (bg_rmpm_id)")
        self.before = self.copy_state()
        p = self.seed()
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("idx_embeddings_hnsw", p.stdout + p.stderr)
        self.assertEqual(self.copy_state(), self.before)

    def test_tuning_check_refuses_a_table_outside_the_scratch_schema(self):
        self.assertEqual(self.seed().returncode, 0)
        with psycopg.connect(URL, autocommit=True) as conn:
            conn.execute(f"DROP TABLE {SCHEMA}.analyses_controversies")
        opts = f"-c search_path={SCHEMA},public"
        with psycopg.connect(URL, options=opts) as conn:
            with self.assertRaisesRegex(tuning_db.PreflightError, "analyses_controversies"):
                tuning_db._check(conn, 7)
        self.assertEqual(self.copy_state(), self.before)

    def test_tuning_check_refuses_another_schema_than_expected(self):
        self.assertEqual(self.seed().returncode, 0)
        os.environ["TUNING_SCHEMA"] = "explainer_other"
        try:
            with psycopg.connect(URL, options=f"-c search_path={SCHEMA},public") as conn:
                with self.assertRaisesRegex(tuning_db.PreflightError, "explainer_other"):
                    tuning_db._check(conn, 7)
        finally:
            del os.environ["TUNING_SCHEMA"]

    def test_tuning_check_still_passes_on_its_own_scratch_schema(self):
        self.assertEqual(self.seed().returncode, 0)
        with psycopg.connect(URL, options=f"-c search_path={SCHEMA},public") as conn:
            tuning_db._check(conn, 7)


if __name__ == "__main__":
    unittest.main()
