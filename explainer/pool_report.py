#!/usr/bin/env python3
"""Similarity report over the embedded candidate pool, to choose the 15 demo
headlines by hand (spec §5 step 2). Writes .cache/pool_similarity.json.

Usage: pool_report.py TUNING_URL
"""
import json
import sys
from pathlib import Path

import numpy as np
import psycopg

HERE = Path(__file__).resolve().parent
POOL = HERE / ".cache" / "pool.json"
OUT = HERE / ".cache" / "pool_similarity.json"

# Planned roles (spec §3): event key -> a phrase from one of its headlines.
PLANNED = {
    "violated": "violated data privacy laws say UK lawmakers",
    "apology": "apologise to EU lawmakers over data leak",
    "pay": "2017 pay rose 54 percent",
    "regulation": "calls for regulation of the internet",
    "livestream": "live-stream EU parliament hearing",
    "gangsters": "digital gangsters",
    "facial": "facial recognition consent",
}


def load_vectors(url):
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            "SELECT controversy_id, embedding::text FROM controversy_embeddings "
            "ORDER BY controversy_id").fetchall()
    ids = [r[0] for r in rows]
    vecs = np.array([json.loads(r[1]) for r in rows], dtype=float)
    vecs /= np.linalg.norm(vecs, axis=1, keepdims=True)
    return ids, vecs @ vecs.T


def main():
    ids, sim = load_vectors(sys.argv[1])
    OUT.write_text(json.dumps({"ids": ids, "similarity": sim.round(4).tolist()}))
    pool = {r["id"]: r for r in json.loads(POOL.read_text())}
    idx = {cid: i for i, cid in enumerate(ids)}
    print(f"{len(ids)} embedded of {len(pool)} in the pool")

    groups = {}
    for key, phrase in PLANNED.items():
        g = next(r["global_group"] for r in pool.values() if phrase.lower() in r["headline"].lower())
        groups[key] = [cid for cid, r in pool.items() if r["global_group"] == g and cid in idx]

    for key, members in groups.items():
        print(f"\n## {key}: {len(members)} headlines")
        for cid in members:
            others = [sim[idx[cid], idx[o]] for o in members if o != cid]
            mean = f"{np.mean(others):.3f}" if others else "  -  "
            print(f"  {cid:5} mean-in-event {mean}  {pool[cid]['outlet'][:18]:18} {pool[cid]['headline'][:80]}")

    print("\n## max / mean similarity between planned events")
    keys = list(groups)
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            block = sim[np.ix_([idx[c] for c in groups[a]], [idx[c] for c in groups[b]])]
            print(f"  {a:10} x {b:10} max {block.max():.3f} mean {block.mean():.3f}")


if __name__ == "__main__":
    main()
