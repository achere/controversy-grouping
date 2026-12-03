"""Tuning-database access for the harness. The harness resets cluster state
before every run, so every entry point re-checks that this really is a tuning
database prepared by tune/prepare.sh for this business group (spec §6.6)."""
import json
import os

import psycopg

# Every table the pipeline and the harness name without a schema.
TABLES = ("controversies", "controversy_embeddings", "controversy_edges", "controversy_clusters",
          "pipeline_runs", "analyses_controversies", "tuning_marker")


class PreflightError(RuntimeError):
    pass


def check_tables_in_current_schema(conn):
    """Refuse unless every table resolves to current_schema(), so an
    unqualified UPDATE or TRUNCATE can't fall through the search path into
    another schema (explainer scratch schemas, spec 2026-12-03 §4). With
    TUNING_SCHEMA set, current_schema() must also be that schema."""
    schema = conn.execute("SELECT current_schema()").fetchone()[0]
    want = os.environ.get("TUNING_SCHEMA")
    if want and schema != want:
        raise PreflightError(f"current schema is {schema}, but TUNING_SCHEMA is {want}: refusing to touch it")
    for t in TABLES:
        row = conn.execute("SELECT n.nspname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                           "WHERE c.oid = to_regclass(%s)", (t,)).fetchone()
        if row is None or row[0] != schema:
            raise PreflightError(f"table {t} resolves to {row[0] if row else 'nothing'}, not the current "
                                 f"schema {schema}: refusing to touch it")


def _check(conn, bg):
    if not conn.execute("SELECT to_regclass('tuning_marker') IS NOT NULL").fetchone()[0]:
        raise PreflightError("no tuning_marker table: not a tuning database prepared by "
                             "tune/prepare.sh — refusing to touch it")
    check_tables_in_current_schema(conn)
    marked = [r[0] for r in conn.execute("SELECT bg_rmpm_id FROM tuning_marker")]
    if marked != [bg]:
        raise PreflightError(f"tuning_marker says {marked}, config says {bg}")
    bgs = [r[0] for r in conn.execute("SELECT DISTINCT bg_rmpm_id FROM controversies ORDER BY 1")]
    if bgs != [bg]:
        raise PreflightError(f"controversies holds business groups {bgs}, expected only {bg}")


def preflight(url, bg):
    with psycopg.connect(url) as conn:
        _check(conn, bg)


def reset(url, bg):
    """Clear cluster state before a run. Returns the newest pipeline_runs.run_id
    (None if there is none) so the caller can avoid minting a colliding one."""
    with psycopg.connect(url) as conn:
        _check(conn, bg)
        conn.execute("UPDATE controversies SET cluster_id = NULL")
        conn.execute("TRUNCATE analyses_controversies")
        return conn.execute("SELECT MAX(run_id) FROM pipeline_runs").fetchone()[0]


def export_clusters(url, bg):
    with psycopg.connect(url) as conn:
        return dict(conn.execute(
            "SELECT id, cluster_id FROM controversies WHERE bg_rmpm_id = %s", (bg,)).fetchall())


def snapshot_texts(url, bg, path):
    with psycopg.connect(url) as conn, open(path, "w") as f:
        for cid, title, body in conn.execute(
                "SELECT id, title, body FROM controversies WHERE bg_rmpm_id = %s ORDER BY id", (bg,)):
            f.write(json.dumps({"id": cid, "title": title, "body": body}) + "\n")
