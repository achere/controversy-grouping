"""Tuning-database access for the harness. The harness resets cluster state
before every run, so every entry point re-checks that this really is a tuning
database prepared by tune/prepare.sh for this business group (spec §6.6)."""
import json

import psycopg


class PreflightError(RuntimeError):
    pass


def _check(conn, bg):
    if not conn.execute("SELECT to_regclass('tuning_marker') IS NOT NULL").fetchone()[0]:
        raise PreflightError("no tuning_marker table: not a tuning database prepared by "
                             "tune/prepare.sh — refusing to touch it")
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
