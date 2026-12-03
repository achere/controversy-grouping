#!/usr/bin/env python3
"""Run the real graph + cluster stages over the knob grid for a dataset's 15
records and write its demo.json (spec 2026-12-02 §5-§7, §11; spec 2026-12-03 §7).

Usage: sweep.py DATASET   (after build.sh has seeded the scratch tables)
Env:   TUNING_DATABASE_URL (set by build.sh; for a postgres dataset with
       PGOPTIONS pointing the search path at its scratch schema),
       EMBED_MODEL, EMBED_DIMENSIONS, EMBED_MAX_TOKENS, STEPS (default 12)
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

import dataset  # noqa: E402
import selection  # noqa: E402
from check import business_group  # noqa: E402
from demo_schema import validate  # noqa: E402
from grid import (BuildCheckError, check_compare, check_presets, examples, find_trap,  # noqa: E402
                  grid_values, pick_presets, renumber)
from layout import groupings_of, place  # noqa: E402
from strip import build_input, clean, content_hash, parse_input_version  # noqa: E402

POOL = HERE / ".cache" / "pool.json"
KNN_K, SEED = 25, 42
MANAGED = {"SIM_THRESHOLD", "LEIDEN_RESOLUTION", "KNN_K", "LEIDEN_SEED"}
SCORE_KEYS = ("over_merged_pairs", "predicted_clusters", "curated_groups", "curated_pairs",
              "precision", "recall")
DEFAULT_MODEL = {"hlgd": "gemini-embedding-001", "postgres": "text-embedding-3-large"}


def load_rows(url, ids):
    with psycopg.connect(url) as conn:
        rows = {r[0]: r[1:] for r in conn.execute(
            "SELECT c.id, c.title, c.body, c.bg_rmpm_name, e.embedding::text, e.content_hash "
            "FROM controversies c LEFT JOIN controversy_embeddings e ON e.controversy_id = c.id "
            "WHERE c.id = ANY(%s)", (ids,)).fetchall()}
    missing = [i for i in ids if i not in rows or rows[i][3] is None]
    if missing:
        raise BuildCheckError(f"check 1: records without an embedding: {missing} "
                              "(HLGD: re-run `build.sh sweep`, embedding is incremental; postgres: "
                              "the source has no embedding for them, or it is stale and EMBED_API_* is not set)")
    return rows


def read_edges(url, bg, index):
    with psycopg.connect(url) as conn:
        return sorted([index[s], index[d], round(float(w), 4)] for s, d, w in conn.execute(
            "SELECT src_id, dst_id, weight FROM controversy_edges WHERE bg_rmpm_id = %s", (bg,)))


def main():
    name = sys.argv[1]
    folder = dataset.folder(name)
    sel = selection.load(folder / "selection.json")
    fmt = selection.problems(sel)
    if fmt:
        raise SystemExit("selection.json: " + "; ".join(fmt) + " (run `build.sh check` first)")
    kind = sel["source"]["kind"]
    if kind == "postgres":
        # Every scratch connection, ours and the pipeline's subprocesses
        # (which inherit the environment), resolves tables in the scratch
        # schema; tune/tuning_db refuses any other schema (spec 2026-12-03 §4).
        import scratch
        url = scratch.url()
        os.environ["PGOPTIONS"] = scratch.pgoptions(name)
        os.environ["TUNING_SCHEMA"] = dataset.scratch_schema(name)
    else:
        url = os.environ["TUNING_DATABASE_URL"]
    bg = business_group(sel)
    model = os.environ.get("EMBED_MODEL", DEFAULT_MODEL[kind])
    dims = int(os.environ.get("EMBED_DIMENSIONS", "1536"))
    max_tokens = int(os.environ.get("EMBED_MAX_TOKENS", "8191"))
    steps = int(os.environ.get("STEPS", "12"))
    runs_dir = HERE / ".cache" / "runs" / name
    pool = {r["id"]: r for r in json.loads(POOL.read_text())} if kind == "hlgd" else {}

    ids = [r["id"] for r in sel["records"]]
    index = {cid: i for i, cid in enumerate(ids)}
    events_of = [r["event"] for r in sel["records"]]
    curated = dict(zip(ids, events_of))
    roles = sel["roles"]

    rows = load_rows(url, ids)
    version = parse_input_version((REPO / "ingest/internal/embed/runner.go").read_text())
    model_text, model_title = {}, {}
    for cid in ids:
        title, body, bg_name, _, stored = rows[cid]
        model_text[cid] = build_input(title, body or "", bg_name, max_tokens)
        model_title[cid] = clean(title, bg_name or "")
        if content_hash(version, model, dims, model_text[cid]) != stored:
            raise BuildCheckError(f"check 5: model text of {cid} does not reproduce its content_hash "
                                  f"(model {model!r}, {dims} dimensions, {max_tokens} tokens: these must "
                                  "match the settings the embedding was made with)")

    vecs = np.array([json.loads(rows[cid][3]) for cid in ids], dtype=float)
    vecs /= np.linalg.norm(vecs, axis=1, keepdims=True)
    sim = vecs @ vecs.T
    values = grid_values(sim, steps)

    run_pipeline = pipeline.make_pipeline(url, bg, MANAGED)
    runs = []
    for t, thr in enumerate(values):
        for r, res in enumerate(values):
            rd = runs_dir / f"t{t:02d}_r{r:02d}"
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
            runs.append({"t": t, "r": r, "edges": read_edges(url, bg, index), "groups": groups, "score": sc})
            print(f"run t={t:2} r={r:2} threshold={thr:.3f} resolution={res:.3f} "
                  f"recall={sc['recall']:.2f} wrong={sc['over_merged_pairs']}", flush=True)

    by_key = {(x["t"], x["r"]): x for x in runs}
    presets = pick_presets(runs, steps)
    check_presets(by_key, presets)
    trap = [roles["problem"], roles["trap"]]
    if find_trap(runs, events_of, *trap) is None:
        raise BuildCheckError(f"check 4: no run puts {trap[0]} and {trap[1]} together; "
                              "pick a trap event nearer the problem event")
    c = roles["compare"]
    pair = {index[c["anchor"]], index[c["close"]]}
    check_compare(sim[index[c["anchor"]], index[c["close"]]], sim[index[c["anchor"]], index[c["far"]]],
                  {k: values[t] for k, (t, _) in presets.items()},
                  close_linked=any({a, b} == pair for a, b, _ in by_key[presets["balanced"]]["edges"]))
    event_keys = [e["key"] for e in sel["events"]]
    ex = examples(by_key[presets["loose"]], by_key[presets["strict"]], event_keys, events_of,
                  prefer=tuple(trap), prefer_under=roles["under_merge"])
    if set(ex["over_merge"]["events"]) != set(trap):
        print(f"WARN the over-merge shown at Loose is {ex['over_merge']['events']}, not the trap pair {trap}: "
              "the notes leave out wording.trap_reason", flush=True)
    if ex["under_merge"]["event"] != roles["under_merge"]:
        print(f"WARN the under-merge shown at Strict is {ex['under_merge']['event']}, "
              f"not roles.under_merge ({roles['under_merge']})", flush=True)

    preset_keys = {k: {"t": v[0], "r": v[1]} for k, v in presets.items()}
    # The stored (rounded) similarity, so `layout.py <dataset>/demo.json` reproduces these positions.
    pos = place(sim.round(4), events_of, groupings_of(runs, preset_keys))
    with psycopg.connect(url) as conn:
        embedded_at = conn.execute("SELECT max(updated_at) FROM controversy_embeddings").fetchone()[0]
    headlines = []
    for i, cid in enumerate(ids):
        h = {"id": cid, "event": events_of[i], "label": sel["records"][i]["label"],
             "headline": rows[cid][0], "model_text": model_text[cid], "model_title": model_title[cid]}
        if cid in pool:
            h["outlet"], h["date"] = pool[cid]["outlet"], pool[cid]["date"]
        h["x"], h["y"] = round(pos[i][0], 4), round(pos[i][1], 4)
        headlines.append(h)
    demo = {
        "meta": {"dataset": "HLGD 0.1, timeline 8" if kind == "hlgd" else f"business group {bg}",
                 "source": sel["source"], "company": rows[ids[0]][2], "embed_model": model,
                 "embed_dimensions": dims, "embedded_at": embedded_at.isoformat(), "knn_k": KNN_K, "leiden_seed": SEED, "steps": steps},
        "wording": sel["wording"],
        "events": [{"key": e["key"], "name": e["name"], "color_slot": e["color_slot"]} for e in sel["events"]],
        "headlines": headlines,
        "similarity": sim.round(4).tolist(),
        "grid": {"sim_threshold": values, "leiden_resolution": values},
        "runs": runs,
        "presets": preset_keys,
        "compare": {k: index[v] for k, v in c.items()},
        "examples": ex,
        "problem_event": roles["problem"],
        "trap": trap,
    }
    if "discussion" in roles:
        from hlgd import panel_agreement
        demo["discussion"] = dict(zip(("together", "panel"), panel_agreement(*(pool[x] for x in roles["discussion"]))),
                                  pair=[index[x] for x in roles["discussion"]])
    validate(demo)
    out = folder / "demo.json"
    out.write_text(json.dumps(demo, indent=1))
    for k, (t, r) in presets.items():
        s = by_key[(t, r)]["score"]
        print(f"{k:9} t={t} r={r} recall={s['recall']:.2f} wrong={s['over_merged_pairs']} "
              f"groups={s['predicted_clusters']}")
    print(f"examples: {ex}\nwrote {os.path.relpath(out)}")


if __name__ == "__main__":
    main()
