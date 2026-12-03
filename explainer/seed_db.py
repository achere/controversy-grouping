#!/usr/bin/env python3
"""Seed a postgres dataset's scratch schema from the source (spec 2026-12-03 §4):
the 15 picked rows and their stored embeddings, read read-only from the copy
of production, written only to explainer_<dataset>. tune/prepare.sh is not
used: it reads public.* and copies a whole business group.

Usage: seed_db.py DATASET
Env:   EXPLAINER_SOURCE_URL, EXPLAINER_SOURCE_SCHEMA, EXPLAINER_SCRATCH_URL,
       EMBED_MODEL, EMBED_DIMENSIONS, EMBED_MAX_TOKENS, [EMBED_API_BASE_URL, EMBED_API_KEY]
"""
import os
import subprocess
import sys
from pathlib import Path

import psycopg
from psycopg import sql

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.append(str(REPO / "tune"))

import tuning_db  # noqa: E402  (tune/)

import dataset  # noqa: E402
import scratch  # noqa: E402
import selection  # noqa: E402
import source  # noqa: E402

# Never reached: with every content hash current, the embed stage calls no API.
NO_API = "http://127.0.0.1:9/no-embedding-api-set"


def go(stage, pgoptions):
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    env.update(DATABASE_URL=scratch.url(), PGOPTIONS=pgoptions)
    env.setdefault("EMBED_MODEL", "text-embedding-3-large")
    env.setdefault("EMBED_API_BASE_URL", NO_API)
    p = subprocess.run(["go", "run", "./cmd/ingest", f"-stage={stage}"], cwd=REPO / "ingest", env=env,
                       capture_output=True, text=True)
    sys.stdout.write(p.stdout + p.stderr)
    if p.returncode != 0:
        raise SystemExit(f"ingest -stage={stage} exited {p.returncode}")


def main():
    name = sys.argv[1]
    sel = selection.load(dataset.folder(name) / "selection.json")
    fmt = selection.problems(sel)
    if fmt or sel["source"]["kind"] != "postgres":
        raise SystemExit("seed_db.py needs a well-formed postgres selection: " + "; ".join(fmt))
    schema = dataset.scratch_schema(name)
    if os.environ.get("EXPLAINER_SOURCE_SCHEMA") == schema:
        raise SystemExit(f"the scratch schema {schema} is the same as EXPLAINER_SOURCE_SCHEMA: refusing")
    ids = [r["id"] for r in sel["records"]]

    with source.connect(sel) as conn:
        rows, _ = source.fetch(conn, ids)
    bad = [i for i in ids if i not in rows or not rows[i]["embedded"]]
    if bad:
        raise SystemExit(f"records missing from the source or without an embedding: {bad} "
                         "(run `build.sh check` first)")

    with psycopg.connect(scratch.url(), autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(schema)))
    opts = scratch.pgoptions(name)
    with psycopg.connect(scratch.url(), options=opts) as conn:
        current = conn.execute("SELECT current_schema()").fetchone()[0]
        if current != schema:
            raise SystemExit(f"the search path resolves to {current}, not {schema}: refusing")
        where = scratch.resolves_to(conn, "idx_embeddings_hnsw")
        if where not in (None, schema):
            raise SystemExit(f"idx_embeddings_hnsw resolves to schema {where}: the schema stage's "
                             "DROP INDEX would drop it there. Refusing.")
    go("schema", opts)

    q = lambda t: sql.Identifier(schema, t)  # noqa: E731  (every write here is schema-qualified)
    with psycopg.connect(scratch.url(), options=opts) as conn:
        conn.execute(sql.SQL("CREATE TABLE IF NOT EXISTS {} (bg_rmpm_id BIGINT NOT NULL)").format(q("tuning_marker")))
        tuning_db.check_tables_in_current_schema(conn)
        conn.execute(sql.SQL("TRUNCATE {}").format(sql.SQL(", ").join(q(t) for t in tuning_db.TABLES)))
        with conn.cursor() as cur:
            cur.executemany(
                sql.SQL("INSERT INTO {} (id, bg_rmpm_id, title, body, bg_rmpm_name) VALUES (%s, %s, %s, %s, %s)")
                .format(q("controversies")),
                [(i, rows[i]["bg_rmpm_id"], rows[i]["title"], rows[i]["body"], rows[i]["bg_rmpm_name"]) for i in ids])
            cur.executemany(
                sql.SQL("INSERT INTO {} (controversy_id, bg_rmpm_id, embedding, content_hash, updated_at) "
                        "VALUES (%s, %s, %s::vector, %s, %s)").format(q("controversy_embeddings")),
                [(i, rows[i]["emb_bg_rmpm_id"], rows[i]["embedding"], rows[i]["content_hash"], rows[i]["updated_at"])
                 for i in ids])
        conn.execute(sql.SQL("INSERT INTO {} VALUES (%s)").format(q("tuning_marker")), (sel["source"]["bg_rmpm_id"],))
    print(f"seeded {len(ids)} records and their embeddings into {schema}; checking the embeddings…", flush=True)
    go("embed", opts)


if __name__ == "__main__":
    main()
