"""A postgres dataset's scratch schema (spec 2026-12-03 §4): the search path
that points the pipeline's unqualified SQL at it, and where a name resolves."""
import os

import psycopg

import dataset


def url():
    v = os.environ.get("EXPLAINER_SCRATCH_URL")
    if not v:
        raise SystemExit("EXPLAINER_SCRATCH_URL is not set (see explainer/PICKING.md, Setup)")
    return v


def vector_schema(conn):
    row = conn.execute("SELECT extnamespace::regnamespace::text FROM pg_extension "
                       "WHERE extname = 'vector'").fetchone()
    if row is None:
        raise SystemExit("pgvector is not installed in the scratch database")
    return row[0]


def pgoptions(name):
    """PGOPTIONS for every connection to the dataset's scratch schema: its
    tables first, then pgvector's schema for the vector type and operators."""
    with psycopg.connect(url()) as conn:
        vec = vector_schema(conn)
    return f"-c search_path={dataset.scratch_schema(name)},{vec}"


def resolves_to(conn, name):
    """The schema an unqualified relation name resolves to, or None."""
    row = conn.execute("SELECT n.nspname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                       "WHERE c.oid = to_regclass(%s)", (name,)).fetchone()
    return row[0] if row else None
