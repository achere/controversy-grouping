"""Validation of demo.json, the one contract between the sweep and the
renderers (spec §6, changed by spec 2026-12-03 §7). The renderers call
validate() before they draw."""

TOP = ("meta", "wording", "events", "headlines", "similarity", "grid", "runs", "presets",
       "compare", "examples")
HEADLINE = ("id", "event", "label", "headline", "model_text", "model_title", "x", "y")
WORDING = ("record", "records", "subject", "grouped_by")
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
    _need(isinstance(doc["meta"].get("embed_dimensions"), int), "meta lacks 'embed_dimensions' (slide 3 states it)")
    for k in WORDING:
        _need(k in doc["wording"], f"wording lacks {k!r}")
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
    for name in ("anchor", "close", "far"):
        i = doc["compare"].get(name)
        _need(isinstance(i, int) and 0 <= i < n, f"compare.{name} must be a headline index")
    if "discussion" in doc:
        disc = doc["discussion"]
        _need(len(disc["pair"]) == 2 and all(0 <= i < n for i in disc["pair"]), "discussion pair out of range")
        _need(0 <= disc["together"] <= disc["panel"], "discussion: together must be between 0 and the panel size")
