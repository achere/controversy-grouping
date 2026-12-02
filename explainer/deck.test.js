// Checks the built out/deck.pptx and out/playground.html (spec §9, §10, §12).
// Run after `build.sh render`.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const JSZip = require(require.resolve("jszip", { paths: [require.resolve("pptxgenjs")] }));

const OUT = path.join(__dirname, "out");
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
const text = (xml) => [...xml.matchAll(/<a:t>([^<]*)<\/a:t>/g)].map((m) => m[1]).join(" ");
const shapes = (xml) => [...xml.matchAll(/<p:sp>[\s\S]*?<\/p:sp>/g)].map((m) => m[0]);

test("the deck has eight slides", async () => {
  assert.equal(slideNames(await deck()).length, 8);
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
  assert.equal(notes.length, 8);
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
