"""Fixed 2-D positions for the demo headlines: classical MDS on cosine
distance, then a deterministic pass that moves overlapping labels apart.
Positions are in the unit box; the renderers scale them."""
import numpy as np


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


def separate(points, box, iters=500):
    """Move points apart until no two label boxes (w, h) overlap, pushing
    along the axis that needs the smaller move. Stays inside [0, 1]."""
    w, h = box
    pts = [list(p) for p in points]
    for _ in range(iters):
        moved = False
        for i in range(len(pts)):
            for k in range(i + 1, len(pts)):
                dx, dy = pts[k][0] - pts[i][0], pts[k][1] - pts[i][1]
                ox, oy = w - abs(dx), h - abs(dy)
                if ox <= 0 or oy <= 0:
                    continue
                moved = True
                if ox / w < oy / h:
                    step, axis, sign = ox / 2 + 1e-6, 0, (1 if dx >= 0 else -1)
                else:
                    step, axis, sign = oy / 2 + 1e-6, 1, (1 if dy >= 0 else -1)
                pts[i][axis] -= sign * step
                pts[k][axis] += sign * step
                for p in (pts[i], pts[k]):
                    p[axis] = min(1.0, max(0.0, p[axis]))
        if not moved:
            break
    return [tuple(p) for p in pts]
