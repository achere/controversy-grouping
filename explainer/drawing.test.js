// Checks the dataset's demo.json the way the playground and the deck draw it.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const DIR = path.resolve(process.env.EXPLAINER_DATASET_DIR || path.join(__dirname, "datasets", "hlgd"));
const demo = JSON.parse(fs.readFileSync(path.join(DIR, "demo.json"), "utf8"));
const { MAP, mapPoint, paddedHull, inside } = require("./geometry.js");

const P = demo.headlines.map(mapPoint);
const runs = new Map(demo.runs.map((r) => [r.t + "," + r.r, r]));

// Headlines whose dot an outline of another group covers, for one run.
function covered(run) {
  const out = [];
  const members = new Map();
  run.groups.forEach((g, i) => members.set(g, [...(members.get(g) || []), i]));
  for (const [g, idx] of members) {
    const hull = paddedHull(idx.map((i) => P[i]), MAP.pad, 20);
    run.groups.forEach((h, i) => { if (h !== g && inside(hull, P[i])) out.push(i); });
  }
  return out;
}

for (const [name, p] of Object.entries(demo.presets)) {
  test(`${name}: no group outline covers a headline of another group`, () => {
    assert.deepEqual(covered(runs.get(p.t + "," + p.r)), []);
  });
}

test("dots and labels stay inside the map", () => {
  for (const [x, y] of P) {
    assert.ok(x - MAP.pad >= 0 && x + MAP.labelWidth <= MAP.w, `x ${x}`);
    assert.ok(y - MAP.pad >= 0 && y + MAP.pad <= MAP.h, `y ${y}`);
  }
});

test("report: runs where an outline covers another group's headline", () => {
  const bad = demo.runs.filter((r) => covered(r).length);
  console.log(`# ${bad.length} of ${demo.runs.length} runs: ${bad.map((r) => r.t + "," + r.r).join(" ")}`);
});
