"""Pure rules for the knob grid, the presets and the build checks
(spec §7 and §11). No database, no I/O."""
import math
from collections import Counter

import numpy as np


class BuildCheckError(RuntimeError):
    """A planned behaviour did not occur; fix the selection, never the results."""


def _pairs(n):
    return n * (n - 1) // 2


def grid_values(sim, steps):
    """Knob values from strictest (above the largest similarity: nothing links)
    to loosest (5th percentile of the pair similarities), rounded to 0.005."""
    a = np.asarray(sim, dtype=float)
    off = a[np.triu_indices(len(a), k=1)]
    lo = math.floor(np.percentile(off, 5) * 100 + 1e-9) / 100
    hi = round(off.max() + 0.01, 10)
    return [round(v * 200) / 200 for v in np.linspace(hi, lo, steps)]


def renumber(cluster_ids):
    """Cluster ids -> 0..n-1 in order of first appearance; an unassigned (None)
    headline is its own group."""
    seen, out = {}, []
    for i, c in enumerate(cluster_ids):
        key = ("u", i) if c is None else ("c", c)
        out.append(seen.setdefault(key, len(seen)))
    return out


def _tie_key(steps):
    c = (steps - 1) / 2
    return lambda r: (math.hypot(r["t"] - c, r["r"] - c), r["t"], r["r"])


def pick_presets(runs, steps):
    """Strict, Balanced and Loose as (t, r) grid keys (spec §7)."""
    tie = _tie_key(steps)
    clean = [r for r in runs if r["score"]["over_merged_pairs"] == 0 and r["score"]["recall"] > 0]
    full = [r for r in runs if r["score"]["recall"] >= 1.0 - 1e-12]
    if not clean:
        raise BuildCheckError("no run finds a duplicate without a wrong merge")
    if not full:
        raise BuildCheckError("no run finds every duplicate pair; widen the grid")
    best = max(r["score"]["recall"] for r in clean)
    least = min(r["score"]["recall"] for r in clean)
    fewest = min(r["score"]["over_merged_pairs"] for r in full)
    pick = lambda rs: (lambda r: (r["t"], r["r"]))(min(rs, key=tie))
    return {
        "strict": pick([r for r in clean if r["score"]["recall"] == least]),
        "balanced": pick([r for r in clean if r["score"]["recall"] == best]),
        "loose": pick([r for r in full if r["score"]["over_merged_pairs"] == fewest]),
    }


def check_presets(runs_by_key, presets):
    """Build check 3: three different runs, rising recall, and finding every
    duplicate costs at least one wrong merge."""
    s, b, l = (runs_by_key[presets[k]]["score"] for k in ("strict", "balanced", "loose"))
    if len({presets["strict"], presets["balanced"], presets["loose"]}) != 3:
        raise BuildCheckError(f"presets are not three different runs: {presets}")
    if not s["recall"] < b["recall"] <= l["recall"]:
        raise BuildCheckError(f"recall must rise strict < balanced <= loose: "
                              f"{s['recall']}, {b['recall']}, {l['recall']}")
    if l["over_merged_pairs"] <= 0:
        raise BuildCheckError("loose has no wrong merges: the demo shows no trade-off")


def check_compare(close, far, thresholds, *, close_linked):
    """Build check 6 (spec 2026-12-03 §7): on the threshold slide the line sits
    at Balanced. The anchor-close similarity must pass it, and the pair must be
    an edge at Balanced (KNN_K can drop a pair that passes); the anchor-far
    similarity must stay below every preset's line, so no setting links it."""
    if not close > thresholds["balanced"]:
        raise BuildCheckError(f"check 6: the close pair ({close:.3f}) does not pass the Balanced threshold "
                              f"({thresholds['balanced']:.3f}); pick a closer roles.compare.close")
    if not close_linked:
        raise BuildCheckError("check 6: the close pair passes the Balanced threshold but is not an edge at "
                              "Balanced (KNN_K dropped it); pick another roles.compare.close")
    lowest = min(thresholds.values())
    if not far < lowest:
        raise BuildCheckError(f"check 6: the far pair ({far:.3f}) is not below every preset threshold "
                              f"(lowest {lowest:.3f}); pick a farther roles.compare.far")


def _group_events(groups, headline_events):
    by_group = {}
    for g, ev in zip(groups, headline_events):
        by_group.setdefault(g, Counter())[ev] += 1
    return by_group


def find_trap(runs, headline_events, a, b):
    """Build check 4: the first run whose groups put events a and b together."""
    for r in runs:
        if any(c[a] and c[b] for c in _group_events(r["groups"], headline_events).values()):
            return (r["t"], r["r"])
    return None


def examples(loose, strict, events, headline_events, prefer=("apology", "livestream"), prefer_under=None):
    """The over-merge shown at Loose and the under-merge shown at Strict (spec §7).
    prefer_under wins a tie for most missed pairs, never against an event that
    misses more."""
    order = {e: i for i, e in enumerate(events)}
    mixed = []
    for g, c in sorted(_group_events(loose["groups"], headline_events).items()):
        evs = sorted(c, key=order.get)
        over = sum(c[x] * c[y] for i, x in enumerate(evs) for y in evs[i + 1:])
        if over:
            mixed.append((all(p in c for p in prefer), over, -g, evs))
    if not mixed:
        raise BuildCheckError("loose has no mixed group")
    over_events = max(mixed)[3]

    in_group = Counter(zip(strict["groups"], headline_events))
    size = Counter(headline_events)
    missed = {e: _pairs(size[e]) - sum(_pairs(n) for (g, ev), n in in_group.items() if ev == e)
              for e in events}
    worst = max(missed.values())
    if worst == 0:
        raise BuildCheckError("strict splits no event")
    under_event = prefer_under if missed.get(prefer_under) == worst else next(e for e in events if missed[e] == worst)
    return {"over_merge": {"preset": "loose", "events": over_events},
            "under_merge": {"preset": "strict", "event": under_event}}
