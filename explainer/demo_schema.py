"""Validation of demo.json, the one contract between the sweep and the
renderers (spec §6). The renderers call validate() before they draw."""

TOP = ("meta", "events", "headlines", "similarity", "grid", "runs", "presets",
       "slide_pairs", "examples", "discussion")
HEADLINE = ("id", "event", "label", "headline", "model_text", "outlet", "date", "x", "y")
SCORE = ("over_merged_pairs", "missed_pairs", "predicted_clusters", "curated_groups",
         "curated_pairs", "precision", "recall")


class SchemaError(ValueError):
    pass


def _need(cond, msg):
    if not cond:
        raise SchemaError(msg)


def validate(doc):
    for k in TOP:
        _need(k in doc, f"missing top-level key {k!r}")
    events = {e["key"] for e in doc["events"]}
    hs = doc["headlines"]
    n = len(hs)
    for i, h in enumerate(hs):
        for k in HEADLINE:
            _need(k in h, f"headline {i} lacks {k!r}")
        _need(h["event"] in events, f"headline {i} has unknown event {h['event']!r}")

    sim = doc["similarity"]
    _need(len(sim) == n and all(len(row) == n for row in sim), "similarity must be n x n")

    nt, nr = len(doc["grid"]["sim_threshold"]), len(doc["grid"]["leiden_resolution"])
    keys = [(r["t"], r["r"]) for r in doc["runs"]]
    want = {(t, r) for t in range(nt) for r in range(nr)}
    _need(len(keys) == len(set(keys)) and set(keys) == want,
          "runs must hold exactly one run per grid point")
    for r in doc["runs"]:
        _need(len(r["groups"]) == n, f"run {r['t'], r['r']}: groups must cover all {n} headlines")
        for e in r["edges"]:
            _need(0 <= e[0] < n and 0 <= e[1] < n, f"run {r['t'], r['r']}: edge {e} out of range")
        for k in SCORE:
            _need(k in r["score"], f"run {r['t'], r['r']}: score lacks {k!r}")

    for name in ("strict", "balanced", "loose"):
        p = doc["presets"].get(name)
        _need(p is not None and (p["t"], p["r"]) in want, f"preset {name!r} names no grid point")
    for name in ("close", "far"):
        pair = doc["slide_pairs"][name]
        _need(len(pair) == 2 and all(0 <= i < n for i in pair), f"slide pair {name!r} out of range")
    disc = doc["discussion"]
    _need(len(disc["pair"]) == 2 and all(0 <= i < n for i in disc["pair"]), "discussion pair out of range")
    _need(0 <= disc["together"] <= disc["panel"], "discussion: together must be between 0 and the panel size")
