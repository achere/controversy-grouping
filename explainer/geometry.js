// Shared by the playground (inlined into the page) and the deck builder (require):
// group outlines and the two kinds of mistakes, so both draw them the same way.
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.Geometry = factory();
})(typeof self !== "undefined" ? self : this, function () {
  const cross = (o, a, b) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);

  // The headline map, in its own units (the playground's SVG viewBox; the deck
  // scales it). Unit-box positions come from layout.py, whose LABEL_BOX is
  // labelWidth / xs wide and one row (> 2 * pad) tall.
  const MAP = { w: 1000, h: 640, x0: 30, xs: 620, y0: 30, ys: 540,
                pad: 16, dot: 9, font: 21, labelGap: 22, labelWidth: 345 };
  const mapPoint = (h) => [MAP.x0 + h.x * MAP.xs, MAP.y0 + h.y * MAP.ys];

  // Point in a convex polygon wound the way convexHull winds it.
  function inside(poly, p) {
    for (let i = 0; i < poly.length; i++) {
      if (cross(poly[i], poly[(i + 1) % poly.length], p) < 0) return false;
    }
    return true;
  }

  // Andrew's monotone chain; counter-clockwise (y up), collinear points dropped.
  function convexHull(points) {
    const pts = points.map((p) => [p[0], p[1]]).sort((a, b) => a[0] - b[0] || a[1] - b[1]);
    if (pts.length < 3) return pts;
    const half = (list) => {
      const out = [];
      for (const p of list) {
        while (out.length >= 2 && cross(out[out.length - 2], out[out.length - 1], p) <= 0) out.pop();
        out.push(p);
      }
      out.pop();
      return out;
    };
    return half(pts).concat(half(pts.slice().reverse()));
  }

  // Hull of the members grown by `radius`: each member is sampled as an n-gon.
  function paddedHull(points, radius, n = 16) {
    const ring = [];
    for (const [x, y] of points) {
      for (let k = 0; k < n; k++) {
        const a = (2 * Math.PI * k) / n;
        ring.push([x + radius * Math.cos(a), y + radius * Math.sin(a)]);
      }
    }
    return convexHull(ring);
  }

  // groups[i] = group found for headline i; events[i] = its correct event.
  function mistakes(groups, events) {
    const eventsIn = new Map();
    groups.forEach((g, i) => {
      if (!eventsIn.has(g)) eventsIn.set(g, new Set());
      eventsIn.get(g).add(events[i]);
    });
    const mixedGroups = [...eventsIn].filter(([, s]) => s.size > 1).map(([g]) => g).sort((a, b) => a - b);

    const partsOf = new Map();
    events.forEach((e, i) => {
      if (!partsOf.has(e)) partsOf.set(e, new Map());
      const parts = partsOf.get(e);
      if (!parts.has(groups[i])) parts.set(groups[i], []);
      parts.get(groups[i]).push(i);
    });
    const splitEvents = [];
    for (const [event, parts] of partsOf) {
      if (parts.size > 1) {
        splitEvents.push({ event, parts: [...parts].sort((a, b) => a[0] - b[0]).map(([, idx]) => idx) });
      }
    }
    return { mixedGroups, splitEvents };
  }

  return { MAP, mapPoint, convexHull, paddedHull, inside, mistakes };
});
