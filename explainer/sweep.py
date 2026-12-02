#!/usr/bin/env python3
"""Run the real graph + cluster stages over the knob grid for the 15 demo
headlines and write data/demo.json (spec §5 step 3, §6, §7, §11).

Usage: sweep.py TUNING_URL     (after `seed.py --selection` and tune/prepare.sh)
Env:   EMBED_MODEL (default gemini-embedding-001), STEPS (default 12)
"""
import json
import os
import sys
from pathlib import Path

import numpy as np
import psycopg

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.append(str(REPO / "tune"))

import pipeline  # noqa: E402  (tune/)
from score import score  # noqa: E402  (tune/)

from demo_schema import validate  # noqa: E402
from grid import (BuildCheckError, check_presets, examples, find_trap, grid_values,  # noqa: E402
                  pick_presets, renumber)
from layout import groupings_of, place  # noqa: E402
from hlgd import panel_agreement  # noqa: E402
from strip import clean, content_hash, parse_input_version  # noqa: E402

SELECTION = HERE / "selection.json"
POOL = HERE / ".cache" / "pool.json"
RUNS_DIR = HERE / ".cache" / "runs"
OUT = HERE / "data" / "demo.json"
BG = 1
KNN_K, SEED, DIMS = 25, 42, 1536
MANAGED = {"SIM_THRESHOLD", "LEIDEN_RESOLUTION", "KNN_K", "LEIDEN_SEED"}
SCORE_KEYS = ("over_merged_pairs", "predicted_clusters", "curated_groups", "curated_pairs",
              "precision", "recall")


def load_rows(url, ids):
    with psycopg.connect(url) as conn:
        rows = {r[0]: r[1:] for r in conn.execute(
            "SELECT c.id, c.title, c.bg_rmpm_name, e.embedding::text, e.content_hash, e.updated_at "
            "FROM controversies c LEFT JOIN controversy_embeddings e ON e.controversy_id = c.id "
            "WHERE c.id = ANY(%s)", (ids,)).fetchall()}
    missing = [i for i in ids if i not in rows or rows[i][2] is None]
    if missing:
        raise BuildCheckError(f"check 1: headlines without an embedding: {missing} "
                              "(re-run `build.sh sweep`; embedding is incremental)")
    return rows


def read_edges(url, index):
    with psycopg.connect(url) as conn:
        return sorted([index[s], index[d], round(float(w), 4)] for s, d, w in conn.execute(
            "SELECT src_id, dst_id, weight FROM controversy_edges WHERE bg_rmpm_id = %s", (BG,)))


def main():
    url = sys.argv[1]
    model = os.environ.get("EMBED_MODEL", "gemini-embedding-001")
    steps = int(os.environ.get("STEPS", "12"))
    sel = json.loads(SELECTION.read_text())
    pool = {r["id"]: r for r in json.loads(POOL.read_text())}
    ids = [h["id"] for h in sel["headlines"]]
    index = {cid: i for i, cid in enumerate(ids)}

    # Correct answer: the panel's consensus group, named through each event's exemplar.
    key_of_group = {pool[e["exemplar"]]["global_group"]: e["key"] for e in sel["events"]}
    events_of = []
    for cid in ids:
        g = pool[cid]["global_group"]
        if g not in key_of_group:
            raise BuildCheckError(f"headline {cid} is in panel group {g}, which no event names")
        events_of.append(key_of_group[g])
    curated = dict(zip(ids, events_of))

    rows = load_rows(url, ids)
    version = parse_input_version((REPO / "ingest/internal/embed/runner.go").read_text())
    model_text = {}
    for cid in ids:
        title, bg_name, _, stored, _ = rows[cid]
        model_text[cid] = clean(title, bg_name)
        if content_hash(version, model, DIMS, model_text[cid] + "\n\n") != stored:
            raise BuildCheckError(f"check 5: model text of {cid} does not reproduce its content_hash")

    vecs = np.array([json.loads(rows[cid][2]) for cid in ids], dtype=float)
    vecs /= np.linalg.norm(vecs, axis=1, keepdims=True)
    sim = vecs @ vecs.T
    values = grid_values(sim, steps)

    run_pipeline = pipeline.make_pipeline(url, BG, MANAGED)
    runs = []
    for t, thr in enumerate(values):
        for r, res in enumerate(values):
            rd = RUNS_DIR / f"t{t:02d}_r{r:02d}"
            rd.mkdir(parents=True, exist_ok=True)
            env = {"SIM_THRESHOLD": str(thr), "LEIDEN_RESOLUTION": str(res),
                   "KNN_K": str(KNN_K), "LEIDEN_SEED": str(SEED)}
            clusters = run_pipeline(env, rd)
            groups = renumber([clusters.get(cid) for cid in ids])
            raw = score(curated, {cid: clusters.get(cid) for cid in ids}, 0)
            again = score(curated, dict(zip(ids, groups)), 0)
            if any(raw[k] != again[k] for k in SCORE_KEYS):
                raise BuildCheckError(f"check 2: score of run {t},{r} differs after renumbering")
            sc = {k: raw[k] for k in SCORE_KEYS}
            sc["missed_pairs"] = raw["curated_pairs"] - raw["true_pairs"]
            runs.append({"t": t, "r": r, "edges": read_edges(url, index), "groups": groups, "score": sc})
            print(f"run t={t:2} r={r:2} threshold={thr:.3f} resolution={res:.3f} "
                  f"recall={sc['recall']:.2f} wrong={sc['over_merged_pairs']}", flush=True)

    by_key = {(x["t"], x["r"]): x for x in runs}
    presets = pick_presets(runs, steps)
    check_presets(by_key, presets)
    a, b = sel["trap"]
    if find_trap(runs, events_of, a, b) is None:
        raise BuildCheckError(f"check 4: no run puts {a} and {b} together")
    event_keys = [e["key"] for e in sel["events"]]
    ex = examples(by_key[presets["loose"]], by_key[presets["strict"]], event_keys, events_of, prefer=(a, b),
                  prefer_under=sel.get("under_merge"))

    preset_keys = {k: {"t": v[0], "r": v[1]} for k, v in presets.items()}
    # The stored (rounded) similarity, so `layout.py data/demo.json` reproduces these positions.
    pos = place(sim.round(4), events_of, groupings_of(runs, preset_keys))
    with psycopg.connect(url) as conn:
        embedded_at = conn.execute("SELECT max(updated_at) FROM controversy_embeddings").fetchone()[0]
    demo = {
        "meta": {"dataset": "HLGD 0.1, timeline 8", "company": "FACEBOOK INC", "embed_model": model,
                 "embedded_at": embedded_at.isoformat(), "knn_k": KNN_K, "leiden_seed": SEED,
                 "steps": steps},
        "events": [{"key": e["key"], "name": e["name"], "color_slot": e["color_slot"]} for e in sel["events"]],
        "headlines": [
            {"id": cid, "event": events_of[i], "label": sel["headlines"][i]["label"],
             "headline": pool[cid]["headline"], "model_text": model_text[cid],
             "outlet": pool[cid]["outlet"], "date": pool[cid]["date"],
             "x": round(pos[i][0], 4), "y": round(pos[i][1], 4)}
            for i, cid in enumerate(ids)],
        "similarity": sim.round(4).tolist(),
        "grid": {"sim_threshold": values, "leiden_resolution": values},
        "runs": runs,
        "presets": preset_keys,
        "slide_pairs": {k: [index[c] for c in v] for k, v in sel["slide_pairs"].items()},
        "examples": ex,
        "discussion": dict(zip(("together", "panel"), panel_agreement(*(pool[c] for c in sel["discussion"]))),
                           pair=[index[c] for c in sel["discussion"]]),
        "problem_event": sel["problem_event"],
        "trap": sel["trap"],
    }
    validate(demo)
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(demo, indent=1))
    for k, (t, r) in presets.items():
        s = by_key[(t, r)]["score"]
        print(f"{k:9} t={t} r={r} recall={s['recall']:.2f} wrong={s['over_merged_pairs']} "
              f"groups={s['predicted_clusters']}")
    print(f"examples: {ex}\nwrote {OUT.relative_to(REPO)}")


if __name__ == "__main__":
    main()
