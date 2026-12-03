#!/usr/bin/env node
// data/demo.json -> out/deck.pptx (spec §9). Plain on purpose, so a company
// template can replace the look: theme fonts and colours only, named layouts
// with placeholders, pictures as native shapes, a native scatter chart.
// Every number on a slide comes from demo.json (spec §10).
const fs = require("fs");
const path = require("path");
const pptxgen = require("pptxgenjs");
const JSZip = require(require.resolve("jszip", { paths: [require.resolve("pptxgenjs")] }));
const G = require("./geometry.js");
const Words = require("./words.js");
const DIR = path.resolve(process.env.EXPLAINER_DATASET_DIR || path.join(__dirname, "datasets", "hlgd"));
const demo = JSON.parse(fs.readFileSync(path.join(DIR, "demo.json"), "utf8"));

const OUT = path.join(DIR, "out", "deck.pptx");
const { MAP } = G;
const H = demo.headlines;
const EV = Object.fromEntries(demo.events.map((e) => [e.key, e]));
const run = (preset) => demo.runs.find((r) => r.t === demo.presets[preset].t && r.r === demo.presets[preset].r);
const RUN = { strict: run("strict"), balanced: run("balanced"), loose: run("loose") };
const CAP = 30; // the trade-off chart's top; outcomes above it are named in a note

// Theme: events take accents 1-6 (colour slots 1-6) and lt2 (slot 0).
const THEME = {
  name: "Plain",
  headFontFace: "Calibri",
  bodyFontFace: "Calibri",
  colors: {
    dk1: "191919", lt1: "FFFFFF", dk2: "5C5C5C", lt2: "C4C4C4",
    accent1: "338CED", accent2: "EE7FAC", accent3: "00A888",
    accent4: "4D4D4D", accent5: "6A4CE2", accent6: "E76624",
    hlink: "1F6FC5", folHlink: "6A4CE2",
  },
};
// The only fixed colours: the two kinds of mistake (spec §9).
const RED = "DC3C3D", AMBER = "FBB315";

const pres = new pptxgen();
pres.layout = "LAYOUT_WIDE"; // 13.333 x 7.5 in
pres.theme = { headFontFace: THEME.headFontFace, bodyFontFace: THEME.bodyFontFace };
pres.title = "Grouping duplicate controversies";
const C = pres.SchemeColor;
const eventColour = (key) => (EV[key].color_slot ? C["accent" + EV[key].color_slot] : C.background2);

// ---------- Words and numbers from the data ----------
// Dataset wording (source line, nouns, optional dates and outlets) comes from words.js.
const lang = Words(demo);
const SOURCE = lang.sourceLine();
const score = (p) => RUN[p].score;
const total = score("strict").curated_pairs;
const nEvents = demo.events.length;
const quote = (s) => `“${s}”`;
const listJoin = (xs) => (xs.length < 2 ? xs.join("") : xs.slice(0, -1).join(", ") + " and " + xs[xs.length - 1]);
const words = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"];
const say = (n) => words[n] || String(n);
const Say = (n) => say(n)[0].toUpperCase() + say(n).slice(1);
// An event's name for running text: quoted, without the "(May 2018)" tail.
const evName = (k) => quote(lang.eventName(k));
const recs = (n) => lang.noun(n);

// ---------- Layouts ----------
const W = 13.333, M = 0.6;
const ph = (name, type, o) => ({ placeholder: { options: { name, type, ...o }, text: "" } });
const TITLE = () => ph("title", "title", { x: M, y: 0.35, w: W - 2 * M, h: 0.95, fontSize: 30, bold: true, color: C.text1, valign: "middle", align: "left" });
const SOURCE_PH = () => ph("source", "body", { x: M, y: 6.95, w: W - 2 * M - 0.8, h: 0.35, fontSize: 11, color: C.text2, valign: "middle" });
const NUM = () => ({ x: W - M - 0.6, y: 6.95, w: 0.6, h: 0.35, fontSize: 11, color: C.text2, align: "right" });
const BG = () => ({ color: C.background1 });
const PIC = { x: 5.45, y: 1.45, w: W - M - 5.45, h: 5.3 }; // picture area of "Content with Picture"

pres.defineSlideMaster({ title: "Title Slide", background: BG(), objects: [
  ph("title", "title", { x: M, y: 2.0, w: W - 2 * M, h: 1.7, fontSize: 40, bold: true, color: C.text1, valign: "bottom", align: "left" }),
  ph("subtitle", "body", { x: M, y: 3.9, w: W - 2 * M, h: 1.0, fontSize: 24, color: C.text2, valign: "top" }),
] });
pres.defineSlideMaster({ title: "Title and Content", background: BG(), slideNumber: NUM(), objects: [
  TITLE(),
  ph("body", "body", { x: M, y: 1.5, w: W - 2 * M, h: 5.25, fontSize: 20, color: C.text1, valign: "top" }),
  SOURCE_PH(),
] });
pres.defineSlideMaster({ title: "Content with Picture", background: BG(), slideNumber: NUM(), objects: [
  TITLE(),
  ph("body", "body", { x: M, y: 1.5, w: 4.55, h: 3.75, fontSize: 18, color: C.text1, valign: "top" }),
  SOURCE_PH(),
] });
pres.defineSlideMaster({ title: "Section Header", background: BG(), slideNumber: NUM(), objects: [
  ph("title", "title", { x: M, y: 1.9, w: W - 2 * M, h: 1.3, fontSize: 40, bold: true, color: C.text1, valign: "bottom", align: "left" }),
  ph("body", "body", { x: M, y: 3.3, w: W - 2 * M, h: 0.9, fontSize: 24, color: C.text2, valign: "top" }),
  SOURCE_PH(),
] });
pres.defineSlideMaster({ title: "Two Mistakes", background: BG(), slideNumber: NUM(), objects: [
  TITLE(),
  ph("over", "body", { x: M, y: 1.5, w: 3.75, h: 2.5, fontSize: 16, color: C.text1, valign: "top" }),
  ph("under", "body", { x: M, y: 4.25, w: 3.75, h: 2.5, fontSize: 16, color: C.text1, valign: "top" }),
  ph("chart", "chart", { x: 8.55, y: 1.5, w: W - M - 8.55, h: 4.6, color: C.text1 }),
  ph("note", "body", { x: 8.55, y: 6.15, w: W - M - 8.55, h: 0.65, fontSize: 12, color: C.text2, valign: "top" }),
  SOURCE_PH(),
] });
pres.defineSlideMaster({ title: "Comparison", background: BG(), slideNumber: NUM(), objects: [
  TITLE(),
  ph("leftHead", "body", { x: M + 0.6, y: 1.5, w: 5.3, h: 0.55, fontSize: 22, bold: true, color: C.text1, valign: "middle" }),
  ph("leftBody", "body", { x: M + 0.6, y: 2.1, w: 5.3, h: 1.6, fontSize: 18, color: C.text1, valign: "top" }),
  ph("rightHead", "body", { x: 7.3, y: 1.5, w: 5.4, h: 0.55, fontSize: 22, bold: true, color: C.text1, valign: "middle" }),
  ph("rightBody", "body", { x: 7.3, y: 2.1, w: 5.4, h: 1.6, fontSize: 18, color: C.text1, valign: "top" }),
  ph("discussion", "body", { x: M, y: 4.0, w: W - 2 * M, h: 2.75, fontSize: 18, color: C.text1, valign: "top" }),
  SOURCE_PH(),
] });

// ---------- Text helpers ----------
// A paragraph list for a placeholder: strings, or [text, options] pairs.
function paras(items) {
  return items.map((it, i) => {
    const [text, o] = Array.isArray(it) ? it : [it, {}];
    return { text, options: { bullet: false, paraSpaceAfter: 8, ...o, breakLine: i < items.length - 1 } };
  });
}
const small = (text) => [text, { fontSize: 13, color: C.text2 }];
const bold = (text, o = {}) => [text, { bold: true, ...o }];

// ---------- Pictures as native shapes ----------
let shapeCount = 0;
const gname = (kind) => `graph:${kind}:${++shapeCount}`;

function line(slide, a, b, lineOpts, kind = "link") {
  slide.addShape(pres.shapes.LINE, {
    x: Math.min(a[0], b[0]), y: Math.min(a[1], b[1]), w: Math.abs(b[0] - a[0]), h: Math.abs(b[1] - a[1]),
    flipV: (b[0] - a[0]) * (b[1] - a[1]) < 0, line: lineOpts, objectName: gname(kind),
  });
}

// A path in slide inches as a custom shape. pts: [[x, y], ...] or {q: [cx, cy], to: [x, y]}.
function curve(slide, pts, { close = false, fill, line: lineOpts, kind }) {
  const all = pts.flatMap((p) => (Array.isArray(p) ? [p] : [p.q, p.to]));
  const bx = Math.min(...all.map((p) => p[0])), by = Math.min(...all.map((p) => p[1]));
  const w = Math.max(...all.map((p) => p[0])) - bx, h = Math.max(...all.map((p) => p[1])) - by;
  const points = pts.map((p) => (Array.isArray(p)
    ? { x: p[0] - bx, y: p[1] - by }
    : { x: p.to[0] - bx, y: p.to[1] - by, curve: { type: "quadratic", x1: p.q[0] - bx, y1: p.q[1] - by } }));
  if (close) points.push({ close: true });
  slide.addShape(pres.shapes.CUSTOM_GEOMETRY, { x: bx, y: by, w, h, points, fill, line: lineOpts, objectName: gname(kind) });
}

function dot(slide, [x, y], r, colour, kind = "dot") {
  slide.addShape(pres.shapes.OVAL, { x: x - r, y: y - r, w: 2 * r, h: 2 * r, fill: { color: colour },
    line: { color: C.text1, width: 0.5, transparency: 55 }, objectName: gname(kind) });
}

function label(slide, text, x, y, w, h, o = {}) {
  slide.addText(text, { x, y, w, h, fontSize: 12, color: C.text1, margin: 0, valign: "middle", isTextBox: true,
    wrap: false, fit: "none", objectName: gname("label"), ...o });
}

// The headline map (the playground's drawing), fitted into box (inches).
// o.only: headline indices to draw; o.links / o.outlines / o.mistakes: layers.
function drawMap(slide, box, runObj, o = {}) {
  const idx = o.only || H.map((_, i) => i);
  const P = H.map(G.mapPoint);
  const arcRoom = MAP.pad + 22 + 8;
  const minX = Math.min(...idx.map((i) => P[i][0])) - (o.mistakes ? arcRoom : MAP.pad + 2);
  const maxX = Math.max(...idx.map((i) => P[i][0])) + MAP.labelWidth;
  const minY = Math.min(...idx.map((i) => P[i][1])) - MAP.pad - 2;
  const maxY = Math.max(...idx.map((i) => P[i][1])) + MAP.pad + 2;
  let s = Math.min(box.w / (maxX - minX), box.h / (maxY - minY));
  if (o.maxFont) s = Math.min(s, o.maxFont / 72 / MAP.font);
  const X = (u) => box.x + (u - minX) * s, Y = (u) => box.y + (u - minY) * s;
  const at = (i) => [X(P[i][0]), Y(P[i][1])];
  const keep = new Set(idx);
  const m = G.mistakes(runObj.groups, H.map((h) => h.event));
  const mixed = new Set(m.mixedGroups);
  const minW = Math.min(...demo.grid.sim_threshold);

  if (o.outlines) {
    const members = new Map();
    for (const i of idx) members.set(runObj.groups[i], [...(members.get(runObj.groups[i]) || []), i]);
    for (const [g, ms] of members) {
      const bad = o.mistakes && mixed.has(g);
      const hull = G.paddedHull(ms.map((i) => P[i]), MAP.pad, 20).map(([x, y]) => [X(x), Y(y)]);
      curve(slide, hull, { close: true, kind: bad ? "mixed-group" : "group",
        fill: bad ? { color: RED, transparency: 90 } : { color: C.text1, transparency: 96 },
        line: bad ? { color: RED, width: 2.5 } : { color: C.text1, width: 1, transparency: 45 } });
    }
  }
  if (o.links) {
    for (const [a, b, w] of runObj.edges) {
      if (!keep.has(a) || !keep.has(b)) continue;
      line(slide, at(a), at(b), { color: C.text1, width: 0.75 + 2.75 * (w - minW) / (1 - minW), transparency: 50 });
    }
  }
  if (o.mistakes) {
    for (const sp of m.splitEvents) {
      if (!sp.parts.flat().every((i) => keep.has(i))) continue;
      const parts = sp.parts.slice().sort((a, b) => Math.min(...a.map((i) => P[i][1])) - Math.min(...b.map((i) => P[i][1])));
      for (let k = 1; k < parts.length; k++) {
        let best = null;
        for (const a of parts[k - 1]) for (const b of parts[k]) {
          const d = Math.hypot(P[a][0] - P[b][0], P[a][1] - P[b][1]);
          if (!best || d < best[2]) best = [a, b, d];
        }
        const [a, b, d] = best;
        // Same bow as the playground: the curve peaks at half the control offset.
        const cx = Math.min(P[a][0], P[b][0]) - Math.max(2 * (MAP.pad + 22), d * 0.6), cy = (P[a][1] + P[b][1]) / 2;
        const pts = [at(a), { q: [X(cx), Y(cy)], to: at(b) }];
        curve(slide, pts, { kind: "split", line: { color: C.text1, width: 4.5 } });
        curve(slide, pts, { kind: "split", line: { color: AMBER, width: 3 } });
      }
    }
  }
  const r = MAP.dot * s, rowH = 37 * s, fontPt = Math.round(MAP.font * s * 72 * 10) / 10;
  for (const i of idx) dot(slide, at(i), r, eventColour(H[i].event));
  for (const i of idx) {
    const [x, y] = at(i);
    label(slide, H[i].label, x + MAP.labelGap * s, y - rowH / 2, (MAP.labelWidth - MAP.labelGap) * s, rowH, { fontSize: fontPt });
  }
}

// ---------- Slides ----------
const sec = (title) => pres.addSection({ title });
const add = (masterName, sectionTitle) => pres.addSlide({ masterName, sectionTitle });

// 1. Title
sec("Opening");
let s = add("Title Slide", "Opening");
s.addText("Grouping duplicate controversies", { placeholder: "title" });
s.addText(paras(["How it works, and one choice we need from you"]), { placeholder: "subtitle" });
s.addNotes([
  "We record controversies about companies, and the same controversy is often recorded several times, in different words.",
  "We built a system that groups these duplicates automatically.",
  "In the next few minutes: how it works in three steps, what its two settings do, and one decision we need from you:",
  "when the system gets it wrong, which kind of mistake is less bad for us?",
].join(" "));

// 2. The problem
const prob = H.filter((h) => h.event === demo.problem_event);
const outlets = lang.hasOutlets() ? new Set(prob.map((h) => h.outlet)).size : null;
const probDate = lang.eventDate(demo.problem_event);
s = add("Content with Picture", "Opening");
s.addText(`The problem: one event, recorded ${say(prob.length)} times`, { placeholder: "title" });
s.addText(paras([
  ...prob.map((h) => [h.headline, { bullet: true, paraSpaceAfter: 2 }]),
  [`${outlets ? `${Say(outlets)} outlet${outlets === 1 ? "" : "s"}, different` : "Different"} words, one event. We want one group per event.`,
    { paraSpaceBefore: 10 }],
  [`Picture: our demo set, ${H.length} ${recs(H.length)}. Each colour is one of the ${nEvents} events, as grouped by ${lang.groupedBy()}.`,
    { paraSpaceBefore: 6 }],
]), { placeholder: "body" });
s.addText(SOURCE, { placeholder: "source" });
drawMap(s, PIC, RUN.balanced, { maxFont: 13 });
s.addNotes([
  `Here is one event: ${evName(demo.problem_event)}${probDate ? `, ${probDate}` : ""}.`,
  outlets
    ? `${Say(outlets)} outlet${outlets === 1 ? "" : "s"} reported it in ${say(prob.length)} different ways.`
    : `It was recorded ${say(prob.length)} times, in different words.`,
  `A person sees at once that it is one event. Comparing words would not: the ${recs(2)} share few of them.`,
  `We want the system to put these ${say(prob.length)} in one group.`,
  `On the right is the demo set for today: ${H.length} ${demo.wording.records_described || recs(2)} about ${lang.subject()}.`,
  `${lang.GroupedBy()} grouped them into ${nEvents} events; that is our correct answer, and each colour is one event.`,
  "The set is small and chosen to show the behaviour. It does not measure how often the system is wrong in production.",
].join(" "));

// Slides 3 and 4 draw the same two pairs: the anchor with its close partner on
// top, the anchor with its far partner below. With `threshold`, slide 4 adds
// the red line at that similarity across both bars.
const cmp = demo.compare;
const simClose = demo.similarity[cmp.anchor][cmp.close], simFar = demo.similarity[cmp.anchor][cmp.far];
function comparePicture(slide, threshold) {
  const x0 = PIC.x + 0.1, wBar = PIC.w - 0.6, wordW = 0.95;
  const lineX = threshold == null ? null : x0 + wBar * threshold;
  const barGap = threshold == null ? 0.98 : 1.25; // room for the line's label above the top bar
  label(slide, lang.compareLabel(), x0, PIC.y, wBar, 0.4, { fontSize: 14, color: C.text2 });
  const pair = (y, a, b, sim, caption, word) => {
    for (const [k, i] of [[0, a], [1, b]]) {
      dot(slide, [x0 + 0.12, y + 0.22 + k * 0.42], 0.09, eventColour(H[i].event));
      label(slide, quote(H[i].model_title), x0 + 0.32, y + k * 0.42, wBar - 0.3, 0.44, { fontSize: 15 });
    }
    const by = y + barGap, end = x0 + wBar * sim;
    slide.addShape(pres.shapes.RECTANGLE, { x: x0, y: by, w: wBar, h: 0.3, fill: { color: C.text1, transparency: 92 }, line: { type: "none" }, objectName: gname("bar-track") });
    slide.addShape(pres.shapes.RECTANGLE, { x: x0, y: by, w: wBar * sim, h: 0.3, fill: { color: C.text2 }, line: { type: "none" }, objectName: gname("bar") });
    // The word goes after the bar's end, unless it would touch the line: then inside the bar's end.
    const inside = lineX != null && end + 0.1 < lineX + 0.05 && end + 0.1 + wordW > lineX - 0.05;
    label(slide, word, inside ? end - 0.1 - wordW : end + 0.1, by - 0.02, wordW, 0.34,
      { fontSize: 14, bold: true, align: inside ? "right" : "left", color: inside ? C.background1 : C.text1 });
    label(slide, caption, x0, by + 0.36, wBar, 0.36, { fontSize: 14, color: C.text2 });
    return by;
  };
  const [topY, bottomY] = threshold == null ? [PIC.y + 0.6, PIC.y + 3.0] : [PIC.y + 0.5, PIC.y + 2.75];
  const top = pair(topY, cmp.anchor, cmp.close, simClose,
    threshold == null ? "Same event, different words: close fingerprints" : "Passes the threshold: linked", "closer");
  const bottom = pair(bottomY, cmp.anchor, cmp.far, simFar,
    threshold == null ? lang.farCaption() : "Stays below the threshold: not linked", "farther");
  if (lineX != null) {
    for (const by of [top, bottom]) line(slide, [lineX, by - 0.12], [lineX, by + 0.42], { color: RED, width: 3 }, "threshold");
    label(slide, "Similarity threshold", lineX - 1.0, top - 0.4, 2.0, 0.28, { fontSize: 14, bold: true, color: RED, align: "center" });
  }
  label(slide, "Bar length: how similar the two fingerprints are", x0, PIC.y + 4.85, wBar, 0.35, { fontSize: 12, color: C.text2, italic: true });
}

// 3. Step 1: meaning
const dims = demo.meta.embed_dimensions.toLocaleString("en-US");
sec("How it works");
s = add("Content with Picture", "How it works");
s.addText("Step 1: the model reads meaning", { placeholder: "title" });
s.addText(paras([
  [`A language model turns each record into ${dims} numbers: a fingerprint of its meaning.`, { bullet: true }],
  ["Same meaning gives close fingerprints, even in different words.", { bullet: true }],
  ["We remove the company’s own name first, so two stories don’t look alike just because both name the company.", { bullet: true }],
  small("Technical name: text-embedding-3-large"),
]), { placeholder: "body" });
s.addText(SOURCE, { placeholder: "source" });
comparePicture(s, null);
s.addNotes([
  `Step 1. A language model reads each record and turns it into a list of ${dims} numbers. Think of it as a fingerprint of the meaning.`,
  "Records that mean the same thing get similar fingerprints, even when the words differ.",
  "Top pair: the same event in different words, so the fingerprints are close.",
  `Bottom pair: the same first ${recs(1)}, against one from a different event${demo.wording.far_reason ? `; ${demo.wording.far_reason}` : ""}. Their fingerprints are farther apart.`,
  `Before the model reads a record, we remove the company's own name. Otherwise every ${lang.subject()} story would look alike just because it says ${lang.subject()}.`,
  lang.compareNote(),
  "The model we use in production is text-embedding-3-large.",
].join(" "));

// 4. Knob 1: the similarity threshold, on slide 3's pairs
const bal = RUN.balanced;
const balThreshold = demo.grid.sim_threshold[demo.presets.balanced.t];
s = add("Content with Picture", "How it works");
s.addText("Knob 1: the similarity threshold", { placeholder: "title" });
s.addText(paras([
  [`Two ${recs(2)} are linked only when their similarity passes the threshold.`, { bullet: true }],
  [`Stricter: the line moves right, so fewer ${recs(2)} link.`, { bullet: true }],
  [`Looser: the line moves left, so more ${recs(2)} link.`, { bullet: true }],
  ["Picture: the line at the balanced setting.", { paraSpaceBefore: 6 }],
  small("Technical name: SIM_THRESHOLD"),
]), { placeholder: "body" });
s.addText(SOURCE, { placeholder: "source" });
comparePicture(s, balThreshold);
s.addNotes([
  "The first knob is the similarity threshold: the red line.",
  "Two records are linked only when the bar of their similarity passes the line.",
  "These are the same two pairs as on the previous slide.",
  "The top pair, the same event in different words, passes the line at the balanced setting, so the two are linked.",
  "The bottom pair, two different events, stays below the line at every preset setting, so it is never linked.",
  "Turning the knob moves the line. Stricter moves it right: fewer links, and some duplicates stay apart.",
  "Looser moves it left: more links, and some records that are only alike get linked too.",
].join(" "));

// 5. Step 2: links
const crossLinks = bal.edges.filter(([a, b]) => H[a].event !== H[b].event).length;
s = add("Content with Picture", "How it works");
s.addText("Step 2: link close matches", { placeholder: "title" });
s.addText(paras([
  ["Compare fingerprints only within the same business group.", { bullet: true }],
  ["Keep a link only when two records pass the similarity threshold. This is knob 1.", { bullet: true }],
  ["Compare each record only with its closest matches. This keeps the job fast across 200,000 records.", { bullet: true }],
  ["Picture: the links kept at the balanced setting. A thicker line means more similar.", { paraSpaceBefore: 6 }],
  small("Technical names: similarity threshold = SIM_THRESHOLD; closest matches = KNN_K"),
]), { placeholder: "body" });
s.addText(SOURCE, { placeholder: "source" });
drawMap(s, PIC, bal, { links: true, maxFont: 13 });
s.addNotes([
  "Step 2. We compare the fingerprints and keep a link between two records only when they are close enough.",
  "That threshold is the first knob: how similar two records must be to link.",
  "Records are compared only within their own business group, so two companies' controversies never meet.",
  "And each record is compared only with its closest matches, not with every other record. That keeps the job fast across 200,000 records.",
  "The picture shows the links kept at the balanced setting. Thicker lines mean more similar.",
  crossLinks
    ? `Most links stay inside an event, but ${say(crossLinks)} cross${crossLinks === 1 ? "es" : ""} between events. Step 3 deals with that.`
    : "At this setting every link stays inside an event. Looser settings add links between events, which step 3 has to handle.",
].join(" "));

// 6. Step 3: groups
const balMistakes = G.mistakes(bal.groups, H.map((h) => h.event));
s = add("Content with Picture", "How it works");
s.addText("Step 3: cut the links into tight groups", { placeholder: "title" });
s.addText(paras([
  ["Links can chain: A is like B, B is like C, yet A and C are different events.", { bullet: true }],
  ["So we look for tight groups, where members link to each other, not only through a chain.", { bullet: true }],
  ["How tight a group must be is knob 2.", { bullet: true }],
  [`Picture: ${bal.score.predicted_clusters} groups at the balanced setting. The correct answer has ${bal.score.curated_groups}.`, { paraSpaceBefore: 6 }],
  small("Technical names: Leiden clustering; tightness = LEIDEN_RESOLUTION"),
]), { placeholder: "body" });
s.addText(SOURCE, { placeholder: "source" });
drawMap(s, PIC, bal, { links: true, outlines: true, maxFont: 13 });
s.addNotes([
  "Step 3. Links alone are not enough, because they chain: A is like B, B is like C, but A and C can be different events.",
  "If we simply followed links, one long chain could pull several events into one group.",
  "So a grouping method, called Leiden, looks for tight groups, where members link to each other and not only through a chain.",
  "The second knob sets how tight a group must be.",
  `The outlines show the groups found at the balanced setting: ${bal.score.predicted_clusters} groups, against the ${bal.score.curated_groups} in the correct answer.`,
  balMistakes.splitEvents.length
    ? `No group mixes two events here, but ${say(balMistakes.splitEvents.length)} event${balMistakes.splitEvents.length === 1 ? " is" : "s are"} split. That is the trade-off we look at next.`
    : "Here every group matches an event.",
].join(" "));

// 7. Live
sec("What the knobs do");
s = add("Section Header", "What the knobs do");
s.addText("Live: what the knobs do", { placeholder: "title" });
s.addText(paras(["Switch to the playground: two knobs, three preset settings, and a count of each kind of mistake."]), { placeholder: "body" });
s.addText(SOURCE, { placeholder: "source" });
{
  // How to read the playground.
  const y = 5.2, x0 = M + 0.1, step = 3.05, r = 0.13;
  const key = (k, draw, text) => { draw(x0 + k * step, y); label(s, text, x0 + k * step + 0.55, y - 0.3, step - 0.6, 0.6, { fontSize: 15, wrap: true }); };
  key(0, (x, yy) => dot(s, [x + 0.2, yy], r, C.accent1), `Colour: a ${recs(1)}'s correct event`);
  key(1, (x, yy) => curve(s, G.paddedHull([[x + 0.12, yy], [x + 0.3, yy]], 0.2, 16), { close: true, kind: "group", fill: { color: C.text1, transparency: 96 }, line: { color: C.text1, width: 1, transparency: 45 } }), "Outline: a group the system found");
  key(2, (x, yy) => curve(s, G.paddedHull([[x + 0.12, yy], [x + 0.3, yy]], 0.2, 16), { close: true, kind: "mixed-group", fill: { color: RED, transparency: 90 }, line: { color: RED, width: 2.5 } }), "Red outline: a group that mixes events");
  key(3, (x, yy) => {
    const pts = [[x + 0.35, yy - 0.25], { q: [x - 0.05, yy], to: [x + 0.35, yy + 0.25] }];
    curve(s, pts, { kind: "split", line: { color: C.text1, width: 4.5 } });
    curve(s, pts, { kind: "split", line: { color: AMBER, width: 3 } });
  }, "Amber arc: an event split across groups");
}
const outcomes = new Map();
for (const r of demo.runs) {
  const k = r.score.missed_pairs + "," + r.score.over_merged_pairs;
  outcomes.set(k, [...(outcomes.get(k) || []), r]);
}
const perfect = outcomes.has("0,0");
s.addNotes([
  "Now the live part. Switch to the playground.",
  `Press 2 for Balanced: ${score("balanced").over_merged_pairs} pairs wrongly put together, ${score("balanced").missed_pairs} of ${total} duplicate pairs kept apart.`,
  `Press 1 for Strict: groups fall apart, ${score("strict").missed_pairs} of ${total} pairs kept apart. The amber arcs show events the system split.`,
  `Press 3 for Loose: ${listJoin(demo.examples.over_merge.events.map(evName))} end up in one group, the red outline: ${score("loose").over_merged_pairs} wrong pairs.`,
  "Then drag the two knobs: the result moves in steps, and the counts change with it.",
  `Hover a ${recs(1)} to show what the model reads and which group it landed in.`,
  "Finish on the scoreboard: as the settings loosen, fewer duplicate pairs stay apart, but more pairs are wrongly put together.",
  perfect ? "One setting gets both counts to zero on this small set." : "No setting gets both counts to zero.",
].join(" "));

// 8. Two kinds of mistakes
const ov = demo.examples.over_merge, un = demo.examples.under_merge;
const ovIdx = H.map((h, i) => (ov.events.includes(h.event) ? i : -1)).filter((i) => i >= 0);
const unIdx = H.map((h, i) => (h.event === un.event ? i : -1)).filter((i) => i >= 0);
const name = (k) => k[0].toUpperCase() + k.slice(1);
// "One day apart": the closest dates of two events' records, when there are dates.
function daysApart([a, b]) {
  if (!lang.hasDates()) return null;
  const ds = (k) => H.filter((h) => h.event === k).map((h) => Date.parse(h.date));
  const d = Math.min(...ds(a).flatMap((x) => ds(b).map((y) => Math.abs(x - y)))) / 864e5;
  return d === 0 ? "Same day" : `${Say(d)} day${d === 1 ? "" : "s"} apart`;
}
// "One day apart, same hearing, different events." with whichever parts the data supports.
function overMergeSentence() {
  const parts = [ov.events.length === 2 ? daysApart(ov.events) : null, lang.trapReason(), "different events"].filter(Boolean);
  const text = parts.join(", ");
  return text[0].toUpperCase() + text.slice(1) + ".";
}
s = add("Two Mistakes", "What the knobs do");
s.addText("Two kinds of mistakes", { placeholder: "title" });
s.addText(paras([
  bold("Wrongly put together", { fontSize: 18, paraSpaceAfter: 2 }),
  small("over-merge"),
  `${name(ov.preset)} setting: ${listJoin(ov.events.map(evName))} share one group.`,
  `Across the set: ${RUN[ov.preset].score.over_merged_pairs} pairs wrongly put together.`,
]), { placeholder: "over" });
s.addText(paras([
  bold("Kept apart", { fontSize: 18, paraSpaceAfter: 2 }),
  small("under-merge"),
  `${name(un.preset)} setting: the ${say(unIdx.length)} ${recs(unIdx.length)} of ${evName(un.event)} land in ${say(new Set(unIdx.map((i) => RUN[un.preset].groups[i])).size)} groups.`,
  `Across the set: ${RUN[un.preset].score.missed_pairs} of ${total} duplicate pairs kept apart.`,
]), { placeholder: "under" });
drawMap(s, { x: 4.55, y: 1.5, w: 3.8, h: 2.5 }, RUN[ov.preset], { only: ovIdx, links: true, outlines: true, mistakes: true, maxFont: 12 });
drawMap(s, { x: 4.55, y: 4.25, w: 3.8, h: 2.5 }, RUN[un.preset], { only: unIdx, links: true, outlines: true, mistakes: true, maxFont: 12 });
{
  const shown = [...outcomes.keys()].map((k) => k.split(",").map(Number)).filter(([, o]) => o <= CAP).sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const presetAt = {};
  for (const p of Object.keys(demo.presets)) presetAt[score(p).missed_pairs + "," + score(p).over_merged_pairs] = name(p);
  const off = [...outcomes.keys()].map((k) => +k.split(",")[1]).filter((o) => o > CAP);
  const isP = ([mi, o]) => presetAt[mi + "," + o];
  const hexOf = (slot) => THEME.colors[slot];
  s.addChart(pres.charts.SCATTER, [
    { name: "Missed", values: shown.map(([mi]) => mi) },
    { name: "Other settings", values: shown.map((p) => (isP(p) ? null : p[1])), labels: [shown.map(() => "")] },
    { name: "Preset settings", values: shown.map((p) => (isP(p) ? p[1] : null)), labels: [shown.map((p) => isP(p) || "")] },
  ], {
    placeholder: "chart",
    showTitle: true, title: "Every setting we tried", titleFontSize: 14, titleColor: hexOf("dk1"), titleFontFace: "+mn-lt",
    lineSize: 0, lineDataSymbol: "circle", lineDataSymbolSize: 9, chartColors: [hexOf("lt2"), hexOf("dk1")],
    showLegend: false, showLabel: true, dataLabelFormatScatter: "custom", dataLabelPosition: "t",
    dataLabelColor: hexOf("dk1"), dataLabelFontSize: 12, dataLabelFontFace: "+mn-lt", dataLabelFontBold: true,
    valAxisMinVal: 0, valAxisMaxVal: CAP, valAxisMajorUnit: 10,
    catAxisMinVal: 0, catAxisMaxVal: total, catAxisMajorUnit: 1,
    showValAxisTitle: true, valAxisTitle: "Pairs wrongly put together", valAxisTitleColor: hexOf("dk2"), valAxisTitleFontSize: 12, valAxisTitleFontFace: "+mn-lt",
    showCatAxisTitle: true, catAxisTitle: "Duplicate pairs kept apart", catAxisTitleColor: hexOf("dk2"), catAxisTitleFontSize: 12, catAxisTitleFontFace: "+mn-lt",
    valAxisLabelColor: hexOf("dk2"), catAxisLabelColor: hexOf("dk2"), valAxisLabelFontSize: 12, catAxisLabelFontSize: 12,
    valAxisLabelFontFace: "+mn-lt", catAxisLabelFontFace: "+mn-lt",
    valAxisLineShow: false, catAxisLineColor: hexOf("lt2"),
    valGridLine: { color: hexOf("lt2"), size: 0.5 }, catGridLine: { style: "none" },
  });
  s.addText(paras([off.length
    ? `Each dot is one setting. Not shown: looser settings with ${Math.min(...off)} to ${Math.max(...off)} pairs wrongly put together.`
    : "Each dot is one setting."]), { placeholder: "note" });
}
s.addText(SOURCE, { placeholder: "source" });
s.addNotes([
  `There are two kinds of mistakes, and we count both in pairs of ${recs(2)}.`,
  `Any two ${recs(2)} of the same event are a duplicate pair; this set has ${total}. Any two ${recs(2)} of different events in one group are a wrong pair.`,
  `Wrongly put together, or over-merge: two different controversies end up in one group. At the ${ov.preset} setting, ${listJoin(ov.events.map(evName))} land in one group.`,
  `${overMergeSentence()} Across the set that is ${RUN[ov.preset].score.over_merged_pairs} wrong pairs.`,
  `Kept apart, or under-merge: one controversy stays split over several groups. At the ${un.preset} setting, the ${say(unIdx.length)} ${recs(unIdx.length)} of ${evName(un.event)} stay apart.`,
  `Across the set, ${RUN[un.preset].score.missed_pairs} of the ${total} duplicate pairs are missed.`,
  "The chart shows every setting we tried. Moving left, fewer duplicates are missed, but more pairs are wrongly put together.",
  perfect ? "" : "No setting gets both counts to zero.",
].filter(Boolean).join(" "));

// 9. The decision
const disc = demo.discussion;
sec("Decision");
s = add("Comparison", "Decision");
s.addText("The decision: which mistake is less bad for us?", { placeholder: "title" });
s.addText("Avoid wrong merges", { placeholder: "leftHead" });
s.addText(paras(["Stricter setting. Different controversies stay apart.", "More duplicates stay separate, for analysts to merge by hand."]), { placeholder: "leftBody" });
s.addText("Avoid missed duplicates", { placeholder: "rightHead" });
s.addText(paras(["Looser setting. More duplicates are grouped.", "Some groups mix different controversies."]), { placeholder: "rightBody" });
{
  const y = 1.775;
  curve(s, G.paddedHull([[M + 0.12, y], [M + 0.3, y]], 0.17, 16), { close: true, kind: "mixed-group", fill: { color: RED, transparency: 90 }, line: { color: RED, width: 2.5 } });
  const pts = [[7.3 - 0.25, y - 0.22], { q: [7.3 - 0.62, y], to: [7.3 - 0.25, y + 0.22] }];
  curve(s, pts, { kind: "split", line: { color: C.text1, width: 4.5 } });
  curve(s, pts, { kind: "split", line: { color: AMBER, width: 3 } });
}
// "People disagree at the edges" needs per-person groupings: only with a discussion pair.
s.addText(paras([
  ...(disc ? [
    bold("People disagree at the edges too", { paraSpaceAfter: 4 }),
    `Only ${disc.together} of the ${disc.panel} panel members put ${quote(H[disc.pair[0]].headline)} and ${quote(H[disc.pair[1]].headline)} in one group.`,
  ] : []),
  [`Your answer sets the limit on wrong merges when we tune the settings.`, { paraSpaceBefore: disc ? 8 : 0 }],
  small("Technical name: max_over_merged_pairs"),
  bold("Next: tune on one of our own curated business groups.", { paraSpaceBefore: 8 }),
]), { placeholder: "discussion" });
s.addText(SOURCE, { placeholder: "source" });
s.addNotes([
  "So, the decision.",
  "If wrong merges are worse for us, for example because a mixed group could mislead an analysis, we choose a stricter setting and accept that analysts merge some duplicates by hand.",
  "If missed duplicates are worse, for example because duplicates inflate counts, we choose a looser setting and accept some mixed groups.",
  ...(disc ? [
    `Even people disagree at the edges: only ${disc.together} of the ${disc.panel} panel members put these two ${recs(2)} in one group.`,
    bal.groups[disc.pair[0]] !== bal.groups[disc.pair[1]]
      ? "The balanced setting keeps these two apart, and our count calls that a miss, because the correct answer we use puts them in one event. So some of the misses we count are cases where people disagree too."
      : "The balanced setting puts these two together, as the correct answer we use does.",
  ] : []),
  "Your answer becomes a limit on wrong merges when we tune the two knobs.",
  "Next step: we tune on one of our own curated business groups and come back with the numbers.",
].join(" "));

// ---------- Write, then theme colours and fixes ----------
const SLOTS = ["dk1", "lt1", "dk2", "lt2", "accent1", "accent2", "accent3", "accent4", "accent5", "accent6", "hlink", "folHlink"];
const SCHEME = { dk1: "tx1", lt1: "bg1", dk2: "tx2", lt2: "bg2", accent1: "accent1", accent2: "accent2",
  accent3: "accent3", accent4: "accent4", accent5: "accent5", accent6: "accent6" };
const DASHES = ["solid", "dot", "dash", "lgDash", "dashDot", "lgDashDot", "lgDashDotDot", "sysDash", "sysDot", "sysDashDot", "sysDashDotDot"];

// Writes THEME into the theme part and turns the theme's hex colours, which
// chart options only accept as hex, back into scheme colours. Any other fixed
// colour except the two mistake colours stops the build.
async function finish(file) {
  const zip = await JSZip.loadAsync(fs.readFileSync(file));
  const themePart = "ppt/theme/theme1.xml";
  const scheme = `<a:clrScheme name="${THEME.name}">` + SLOTS.map((k) => `<a:${k}><a:srgbClr val="${THEME.colors[k]}"/></a:${k}>`).join("") + "</a:clrScheme>";
  const theme = (await zip.file(themePart).async("string"))
    .replace(/<a:clrScheme\b[\s\S]*?<\/a:clrScheme>/, () => scheme)
    .replace(/(<a:(?:theme|fontScheme)\b[^>]*?\bname=")[^"]*"/g, (_, head) => `${head}${THEME.name}"`);
  if (!theme.includes(scheme)) throw new Error("no colour scheme to replace in " + themePart);
  zip.file(themePart, theme);

  const toScheme = Object.fromEntries(Object.entries(SCHEME).map(([slot, sc]) => [THEME.colors[slot], sc]));
  for (const name of Object.keys(zip.files)) {
    if (zip.files[name].dir) continue;
    if (!name.endsWith(".xml") || name === themePart) continue;
    let xml = await zip.file(name).async("string");
    xml = xml.replace(/<a:srgbClr val="([^"]*)"(\s*\/>|>([\s\S]*?)<\/a:srgbClr>)/g, (all, hex, _tail, inner) => {
      const h = hex.toUpperCase();
      if (h === RED || h === AMBER) return all;
      if (!toScheme[h]) throw new Error(`${name}: fixed colour ${hex} is not a theme colour`);
      return inner === undefined ? `<a:schemeClr val="${toScheme[h]}"/>` : `<a:schemeClr val="${toScheme[h]}">${inner}</a:schemeClr>`;
    });
    const dash = [...xml.matchAll(/<a:prstDash val="([^"]*)"/g)].find((m) => !DASHES.includes(m[1]));
    if (dash) throw new Error(`${name}: ${dash[1]} is not a dash style`);
    xml = xml.replaceAll('<c:crossesAt val="autoZero"/>', '<c:crosses val="autoZero"/>');
    zip.file(name, xml);
  }
  // Folder entries are not parts; zip.file() above re-creates them, so drop them last.
  for (const name of Object.keys(zip.files)) if (zip.files[name].dir) delete zip.files[name];
  fs.writeFileSync(file, await zip.generateAsync({ type: "nodebuffer", compression: "DEFLATE" }));
}

(async () => {
  fs.mkdirSync(path.dirname(OUT), { recursive: true });
  await pres.writeFile({ fileName: OUT });
  await finish(OUT);
  console.log(`wrote ${path.relative(process.cwd(), OUT)}`);
})().catch((e) => { console.error(e.message); process.exit(1); });
