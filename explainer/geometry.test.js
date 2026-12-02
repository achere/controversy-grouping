const test = require("node:test");
const assert = require("node:assert/strict");
const { convexHull, paddedHull, mistakes } = require("./geometry.js");

test("convex hull keeps the corners and drops inner and collinear points", () => {
  const pts = [[0, 0], [2, 0], [1, 0], [2, 2], [0, 2], [1, 1]];
  // Counter-clockwise from the lowest-leftmost point.
  assert.deepEqual(convexHull(pts), [[0, 0], [2, 0], [2, 2], [0, 2]]);
});

test("padded hull of one point is a ring around it at the padding radius", () => {
  const hull = paddedHull([[5, 5]], 2, 8);
  assert.equal(hull.length, 8);
  for (const [x, y] of hull) assert.ok(Math.abs(Math.hypot(x - 5, y - 5) - 2) < 1e-9);
});

test("padded hull keeps every member at least the inner radius inside it", () => {
  const members = [[0, 0], [10, 0], [5, 6]];
  const r = 3, n = 16;
  const hull = paddedHull(members, r, n);
  const inner = r * Math.cos(Math.PI / n);
  for (const [px, py] of members) {
    for (let i = 0; i < hull.length; i++) {
      const [ax, ay] = hull[i], [bx, by] = hull[(i + 1) % hull.length];
      // Distance from the member to the edge's line, positive when inside (CCW hull).
      const d = ((bx - ax) * (py - ay) - (by - ay) * (px - ax)) / Math.hypot(bx - ax, by - ay);
      assert.ok(d >= inner - 1e-9, `member ${px},${py} is ${d} from an edge`);
    }
  }
});

test("mistakes: a group holding two events is mixed", () => {
  // headline -> event: a a b c c ; groups: a+b together, c split in two
  const m = mistakes([0, 0, 0, 1, 2], ["a", "a", "b", "c", "c"]);
  assert.deepEqual(m.mixedGroups, [0]);
});

test("mistakes: an event spread over groups is split, with its parts listed by group", () => {
  const m = mistakes([0, 0, 0, 1, 2], ["a", "a", "b", "c", "c"]);
  assert.deepEqual(m.splitEvents, [{ event: "c", parts: [[3], [4]] }]);
});

test("mistakes: a clean grouping has none", () => {
  const m = mistakes([0, 0, 1], ["a", "a", "b"]);
  assert.deepEqual(m, { mixedGroups: [], splitEvents: [] });
});

test("inside: a point in a counter-clockwise polygon is inside, one past an edge is not", () => {
  const { inside } = require("./geometry.js");
  const square = [[0, 0], [4, 0], [4, 4], [0, 4]];
  assert.equal(inside(square, [2, 2]), true);
  assert.equal(inside(square, [5, 2]), false);
  assert.equal(inside(square, [2, -0.1]), false);
});

test("mapPoint puts the unit box inside the map and keeps the label column on the right", () => {
  const { MAP, mapPoint } = require("./geometry.js");
  const [x0, y0] = mapPoint({ x: 0, y: 0 }), [x1, y1] = mapPoint({ x: 1, y: 1 });
  assert.ok(x0 >= MAP.pad && y0 >= MAP.pad);
  assert.ok(x1 + MAP.labelWidth <= MAP.w && y1 + MAP.pad <= MAP.h);
});
