"""Fixed 2-D positions for the demo headlines: classical MDS on cosine
distance, then a deterministic pass that moves overlapping labels apart.
Positions are in the unit box; the renderers scale them.

    layout.py datasets/hlgd/demo.json    # recompute x/y in place (no sweep needed)
"""
import itertools
import json
import sys

import numpy as np

# A label's footprint in unit-box coordinates, matching geometry.js MAP: the
# longest label (~330 map units) over the 620-unit x span, and one row
# (~38 units, room for two padded group outlines) over the 540-unit y span.
LABEL_BOX = (0.55, 0.07)
PRESET_WEIGHT = 1000


def groupings_of(runs, presets):
    """Every run's grouping, the presets' weighted so they are never drawn badly."""
    at = {(p["t"], p["r"]) for p in presets.values()}
    return [(PRESET_WEIGHT if (r["t"], r["r"]) in at else 1, r["groups"]) for r in runs]


def mds_positions(sim):
    """Classical MDS of distance 1 - sim into 2-D, each axis scaled to [0, 1].
    Axis signs are fixed (headline 0 on the low side) so reruns match."""
    d2 = (1.0 - np.asarray(sim, dtype=float)) ** 2
    n = len(d2)
    j = np.eye(n) - np.ones((n, n)) / n
    b = -0.5 * j @ d2 @ j
    vals, vecs = np.linalg.eigh(b)
    top = np.argsort(vals)[::-1][:2]
    xy = vecs[:, top] * np.sqrt(np.clip(vals[top], 0, None))
    for a in range(2):
        if xy[0, a] > 0:
            xy[:, a] = -xy[:, a]
        span = xy[:, a].max() - xy[:, a].min()
        xy[:, a] = (xy[:, a] - xy[:, a].min()) / (span or 1.0)
    return [(float(x), float(y)) for x, y in xy]


def place(sim, events, groupings=()):
    """Final positions. Each event sits at the MDS centre of its headlines,
    which keeps the distances between events meaningful; its headlines stack
    in one column. Headlines are packed top-down in order of their event's
    centre, each dropped below any label box it would overlap, so two
    events' stacks never interleave.

    groupings: (weight, groups) pairs, groups[i] = group of headline i. Within
    each column the order is the one that most often keeps a group's members
    next to each other, so a group's outline does not cover a non-member."""
    raw = mds_positions(sim)
    cent = {}
    for e in dict.fromkeys(events):
        members = [raw[i] for i, ev in enumerate(events) if ev == e]
        cent[e] = (sum(p[0] for p in members) / len(members), sum(p[1] for p in members) / len(members))
    rank = {}
    for e in cent:
        members = sorted((i for i, ev in enumerate(events) if ev == e), key=lambda i: (raw[i][1], i))
        best = min(itertools.permutations(members), key=lambda perm: _split_cost(perm, groupings))
        rank.update({i: k for k, i in enumerate(best)})
    order = sorted(range(len(events)), key=lambda i: (cent[events[i]][1], events[i], rank[i]))
    packed = pack([cent[events[i]] for i in order], LABEL_BOX)
    pos = [None] * len(events)
    for k, i in enumerate(order):
        pos[i] = packed[k]
    return pos


def _split_cost(column, groupings):
    """Weighted count of groups whose members in this column are not adjacent.
    min() keeps the first (MDS-ordered) permutation on a tie."""
    cost = 0
    for weight, groups in groupings:
        seen = [groups[i] for i in column]
        for g in set(seen):
            at = [k for k, x in enumerate(seen) if x == g]
            if at[-1] - at[0] + 1 != len(at):
                cost += weight
    return cost


def pack(starts, box):
    """Place points in the given order, each dropped below any already-placed
    label box (w, h) it would overlap."""
    w, h = box
    placed = []
    for x, y in starts:
        clash = True
        while clash:
            clash = False
            for px, py in placed:
                if abs(px - x) < w and abs(py - y) < h - 1e-9:  # tolerance: see regression test
                    y, clash = py + h, True
        placed.append((x, y))
    return placed


if __name__ == "__main__":
    path = sys.argv[1]
    demo = json.loads(open(path).read())
    events = [h["event"] for h in demo["headlines"]]
    for h, (x, y) in zip(demo["headlines"], place(demo["similarity"], events, groupings_of(demo["runs"], demo["presets"]))):
        h["x"], h["y"] = round(x, 4), round(y, 4)
    open(path, "w").write(json.dumps(demo, indent=1))
    print(f"re-laid out {len(demo['headlines'])} headlines in {path}")
