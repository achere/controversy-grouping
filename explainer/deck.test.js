// Checks the dataset's built out/deck.pptx and out/playground.html (spec §9, §10, §12).
// Run after `build.sh render`. EXPLAINER_DATASET_DIR picks the dataset (default: hlgd).
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const JSZip = require(require.resolve("jszip", { paths: [require.resolve("pptxgenjs")] }));

const DIR = path.resolve(process.env.EXPLAINER_DATASET_DIR || path.join(__dirname, "datasets", "hlgd"));
const OUT = path.join(DIR, "out");
const demo = JSON.parse(fs.readFileSync(path.join(DIR, "demo.json"), "utf8"));
const Words = require("./words.js");
const MISTAKE_COLOURS = new Set(["DC3C3D", "FBB315"]);
const LAYOUTS = new Set(["Title Slide", "Title and Content", "Section Header", "Comparison",
  "Content with Picture", "Two Mistakes"]);

let parts;
async function deck() {
  if (!parts) {
    const zip = await JSZip.loadAsync(fs.readFileSync(path.join(OUT, "deck.pptx")));
    parts = {};
    for (const name of Object.keys(zip.files)) {
      if (name.endsWith(".xml") || name.endsWith(".rels")) parts[name] = await zip.file(name).async("string");
    }
  }
  return parts;
}
const slideNames = (p) => Object.keys(p).filter((n) => /^ppt\/slides\/slide\d+\.xml$/.test(n))
  .sort((a, b) => +a.match(/(\d+)\.xml/)[1] - +b.match(/(\d+)\.xml/)[1]);
const decode = (s) => s.replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"')
  .replace(/&apos;/g, "'").replace(/&amp;/g, "&");
const text = (xml) => [...xml.matchAll(/<a:t>([^<]*)<\/a:t>/g)].map((m) => decode(m[1])).join(" ");
const shapes = (xml) => [...xml.matchAll(/<p:sp>[\s\S]*?<\/p:sp>/g)].map((m) => m[0]);

const EMU = 914400;
// A named picture shape's box in inches: {name, x, y, w, h, text}.
function boxes(xml) {
  return shapes(xml).map((sp) => {
    const name = (sp.match(/<p:cNvPr [^>]*name="([^"]*)"/) || [])[1] || "";
    const off = sp.match(/<a:off x="(-?\d+)" y="(-?\d+)"\/>/), ext = sp.match(/<a:ext cx="(\d+)" cy="(\d+)"\/>/);
    return off && ext && { name, x: off[1] / EMU, y: off[2] / EMU, w: ext[1] / EMU, h: ext[2] / EMU, text: text(sp) };
  }).filter(Boolean);
}
const slide = async (n) => (await deck())[`ppt/slides/slide${n}.xml`];

test("the deck has nine slides", async () => {
  assert.equal(slideNames(await deck()).length, 9);
});

test("slide 3: both pairs start with the anchor record, the bottom one ends with the far record", async () => {
  const t = text(await slide(3));
  const H = demo.headlines, c = demo.compare;
  assert.equal(t.split(`“${H[c.anchor].model_title}”`).length - 1, 2, t);
  assert.ok(t.includes(`“${H[c.close].model_title}”`) && t.includes(`“${H[c.far].model_title}”`), t);
});

test("slide 3: the size of the fingerprint comes from demo.json", async () => {
  const n = demo.meta.embed_dimensions.toLocaleString("en-US");
  assert.ok(text(await slide(3)).includes(`into ${n} numbers`), `slide 3 lacks "into ${n} numbers"`);
});

// With bodies the quotes are titles only, so the label must say that the model reads more.
test("slides 3 and 4: the picture label fits the data (titles only, or titles and bodies)", async () => {
  const want = Words(demo).compareLabel();
  for (const n of [3, 4]) assert.ok(text(await slide(n)).includes(want), `slide ${n} lacks "${want}"`);
  const notes = Object.entries(await deck()).find(([k]) => k === "ppt/notesSlides/notesSlide3.xml")[1];
  assert.ok(text(notes).includes(Words(demo).compareNote()), "slide 3 notes lack the compare note");
});

test("slide 4: the threshold line sits between the two bar ends, and no word touches it", async () => {
  const b = boxes(await slide(4));
  const lines = b.filter((x) => x.name.startsWith("graph:threshold:"));
  const bars = b.filter((x) => x.name.startsWith("graph:bar:"));
  assert.ok(lines.length >= 1 && bars.length === 2, `${lines.length} lines, ${bars.length} bars`);
  const lx = lines[0].x;
  for (const l of lines) assert.ok(Math.abs(l.x - lx) < 1e-6, "every threshold segment at one x");
  const ends = bars.map((x) => x.x + x.w).sort((a, b) => a - b);
  assert.ok(ends[0] < lx && lx < ends[1], `bar ends ${ends}, line ${lx}`);
  for (const word of b.filter((x) => /^(closer|farther)$/.test(x.text))) {
    assert.ok(word.x + word.w < lx || word.x > lx, `"${word.text}" spans the line`);
  }
  assert.ok(b.some((x) => x.text === "Similarity threshold"), "the line's label");
});

test("slide 6: the A-B-C chain drawing is gone", async () => {
  const xml = await slide(6);
  assert.ok(!text(xml).includes("not alike"));
  assert.ok(!boxes(xml).some((x) => x.name.startsWith("graph:chain-gap")));
});

test("playground: no trade-off chart, event list, table view or groups-found tile", () => {
  const page = fs.readFileSync(path.join(OUT, "playground.html"), "utf8");
  for (const gone of ['id="trade"', 'id="legend"', 'id="table-view"', "Every setting we tried", "Show as table",
    'id="s-groups"', "groups found (correct"]) {
    assert.ok(!page.includes(gone), gone);
  }
});

test("playground: the kept-apart marks are solid", () => {
  assert.ok(!fs.readFileSync(path.join(OUT, "playground.html"), "utf8").includes("stroke-dasharray"));
});

test("no fixed colour except the two mistake colours, outside the theme", async () => {
  const p = await deck();
  for (const [name, xml] of Object.entries(p)) {
    if (name.startsWith("ppt/theme/")) continue;
    for (const m of xml.matchAll(/<a:srgbClr val="([^"]*)"/g)) {
      assert.ok(MISTAKE_COLOURS.has(m[1].toUpperCase()), `${name} has fixed colour ${m[1]}`);
    }
  }
});

test("text outside placeholders is only labels in the graph pictures", async () => {
  const p = await deck();
  for (const name of slideNames(p)) {
    for (const sp of shapes(p[name])) {
      if (!text(sp).trim() || sp.includes("<p:ph")) continue;
      const shapeName = (sp.match(/<p:cNvPr [^>]*name="([^"]*)"/) || [])[1];
      assert.ok(shapeName && shapeName.startsWith("graph:"), `${name}: text "${text(sp).slice(0, 40)}" in shape ${shapeName}`);
    }
  }
});

test("every slide uses a named standard-style layout", async () => {
  const p = await deck();
  for (const name of slideNames(p)) {
    const rels = p[name.replace("slides/", "slides/_rels/") + ".rels"];
    const layout = rels.match(/Target="\.\.\/slideLayouts\/(slideLayout\d+\.xml)"/)[1];
    const layoutName = p["ppt/slideLayouts/" + layout].match(/<p:cSld name="([^"]*)"/)[1];
    assert.ok(LAYOUTS.has(layoutName), `${name} uses layout ${layoutName}`);
  }
});

test("every slide has speaker notes", async () => {
  const p = await deck();
  const notes = Object.keys(p).filter((n) => /^ppt\/notesSlides\/notesSlide\d+\.xml$/.test(n));
  assert.equal(notes.length, 9);
  for (const n of notes) assert.ok(text(p[n]).length > 80, `${n} has no talking points`);
});

test("no knob values in the deck: no numbers like 0.6", async () => {
  const p = await deck();
  for (const [name, xml] of Object.entries(p)) {
    if (!/^ppt\/(slides|notesSlides|charts)\//.test(name)) continue;
    const hit = text(xml).match(/(^|[^\d$.,])0\.\d/);
    assert.equal(hit, null, `${name}: ${hit && hit.input.slice(Math.max(0, hit.index - 30), hit.index + 30)}`);
  }
});

test("the stand-in model is named nowhere in the materials", async () => {
  const p = await deck();
  const page = fs.readFileSync(path.join(OUT, "playground.html"), "utf8");
  for (const [name, body] of [...Object.entries(p), ["playground.html", page]]) {
    const hit = body.match(/gemini|freellm|stand-in/i);
    assert.equal(hit && body.slice(Math.max(0, hit.index - 40), hit.index + 40), null, name);
  }
});

// Only on the non-HLGD fixture (build.sh render sets EXPLAINER_FIXTURE=1): no
// HLGD wording may leak into a real build (spec 2026-12-03 §11).
const LEAKS = /HLGD|panel|Facebook|Zuckerberg|headline|outlet/i;
test("fixture: no HLGD wording in the slides, the notes or the page", { skip: !process.env.EXPLAINER_FIXTURE }, async () => {
  const p = await deck();
  for (const [name, xml] of Object.entries(p)) {
    if (!/^ppt\/(slides|notesSlides|charts)\/[^/]*\.xml$/.test(name)) continue;
    const hit = text(xml).match(LEAKS);
    assert.equal(hit && text(xml).slice(Math.max(0, hit.index - 40), hit.index + 40), null, name);
  }
  const page = fs.readFileSync(path.join(OUT, "playground.html"), "utf8")
    .replace(/<script>[\s\S]*?<\/script>/g, "").replace(/<style>[\s\S]*?<\/style>/g, "").replace(/<[^>]*>/g, " ");
  assert.equal((page.match(LEAKS) || [null])[0], null, "static page text");
  for (const phrase of Words(demo).phrases()) assert.equal((phrase.match(LEAKS) || [null])[0], null, phrase);
});
