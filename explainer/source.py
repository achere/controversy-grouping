"""Read access to a dataset's source (spec 2026-12-03 §4): the copy of the
production data for a postgres dataset, the HLGD tuning database for HLGD.
Every source connection is read-only."""
import json
import os
from pathlib import Path

import numpy as np
import psycopg
from psycopg import sql

POOL = Path(__file__).resolve().parent / ".cache" / "pool.json"


def _need(var):
    v = os.environ.get(var)
    if not v:
        raise SystemExit(f"{var} is not set (see explainer/PICKING.md, Setup)")
    return v


def connect(sel):
    """A read-only connection to the selection's source. Postgres: the
    database in EXPLAINER_SOURCE_URL, with the search path on
    EXPLAINER_SOURCE_SCHEMA. HLGD: TUNING_DATABASE_URL, which build.sh sets."""
    if sel["source"]["kind"] == "postgres":
        conn = psycopg.connect(_need("EXPLAINER_SOURCE_URL"))
        conn.read_only = True
        conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(_need("EXPLAINER_SOURCE_SCHEMA"))))
        return conn
    conn = psycopg.connect(_need("TUNING_DATABASE_URL"))
    conn.read_only = True
    return conn


def fetch(conn, ids):
    """(rows, vectors) for the ids found. rows: id -> {bg_rmpm_id, title, body,
    bg_rmpm_name, embedded, embedding (text), content_hash, updated_at,
    emb_bg_rmpm_id}; vectors: id -> numpy array, for embedded ids only."""
    rows, vecs = {}, {}
    for (cid, bg, title, body, name, emb, chash, updated, emb_bg) in conn.execute(
            "SELECT c.id, c.bg_rmpm_id, c.title, c.body, c.bg_rmpm_name, e.embedding::text, "
            "e.content_hash, e.updated_at, e.bg_rmpm_id "
            "FROM controversies c LEFT JOIN controversy_embeddings e ON e.controversy_id = c.id "
            "WHERE c.id = ANY(%s)", (list(ids),)).fetchall():
        rows[cid] = {"bg_rmpm_id": bg, "title": title, "body": body or "", "bg_rmpm_name": name,
                     "embedded": emb is not None, "embedding": emb, "content_hash": chash,
                     "updated_at": updated, "emb_bg_rmpm_id": emb_bg}
        if emb is not None:
            vecs[cid] = np.array(json.loads(emb), dtype=float)
    return rows, vecs


def similarity(vectors):
    """Cosine similarity matrix, or None when any vector is missing."""
    if any(v is None for v in vectors):
        return None
    m = np.array(vectors, dtype=float)
    m /= np.linalg.norm(m, axis=1, keepdims=True)
    return m @ m.T


def hlgd_panel_groups():
    """HLGD id -> the panel's global_group, from the pool cache seed.py writes."""
    if not POOL.exists():
        raise SystemExit(f"{POOL} is missing: run `explainer/build.sh pool` first")
    return {r["id"]: r["global_group"] for r in json.loads(POOL.read_text())}
