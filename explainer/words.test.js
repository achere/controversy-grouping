// words.js: the wording that depends on the dataset (spec 2026-12-03 §9).
const test = require("node:test");
const assert = require("node:assert/strict");
const Words = require("./words.js");

// A small HLGD-like demo: 3 headlines, 2 events, dates and outlets.
function hlgd() {
  return {
    wording: { record: "headline", records: "headlines", records_described: "public news headlines",
      subject: "Facebook", grouped_by: "a panel of 5 people", credit: "Source: HLGD, UC Berkeley.",
      far_reason: "both name Zuckerberg", trap_reason: "same hearing" },
    events: [{ key: "apology", name: "Zuckerberg apologises (May 2018)", color_slot: 1 },
      { key: "livestream", name: "Hearing live-streamed (May 2018)", color_slot: 2 }],
    headlines: [
      { event: "apology", outlet: "a.com", date: "2018-05-22", model_title: "Sorry", model_text: "Sorry\n\n" },
      { event: "apology", outlet: "b.com", date: "2019-02-18", model_title: "Apology", model_text: "Apology\n\n" },
      { event: "livestream", outlet: "a.com", date: "2018-05-21", model_title: "Live", model_text: "Live\n\n" },
    ],
    compare: { anchor: 0, close: 1, far: 2 },
    trap: ["apology", "livestream"],
    examples: { over_merge: { preset: "loose", events: ["livestream", "apology"] } },
  };
}

// The same shape as real data: no dates, outlets or credit; bodies present.
function real() {
  const d = hlgd();
  d.wording = { record: "controversy", records: "controversies", subject: "Acme", grouped_by: "our team" };
  d.events = d.events.map((e) => ({ ...e, name: e.name.replace(/ \(.*\)$/, "") }));
  d.headlines = d.headlines.map(({ outlet, date, ...h }) => ({ ...h, model_text: h.model_title + "\n\nA body." }));
  return d;
}

test("source line: HLGD keeps its exact wording", () => {
  assert.equal(Words(hlgd()).sourceLine(),
    "3 public news headlines about Facebook (2018–2019), grouped by a panel of 5 people. " +
    "Source: HLGD, UC Berkeley. Chosen to show the behaviour, not to measure error rates.");
});

test("source line: no years without dates, no credit without one", () => {
  assert.equal(Words(real()).sourceLine(),
    "3 controversies about Acme, grouped by our team. Chosen to show the behaviour, not to measure error rates.");
});

test("noun: singular for one, plural otherwise", () => {
  const w = Words(real());
  assert.deepEqual([w.noun(1), w.noun(2), w.noun(0)], ["controversy", "controversies", "controversies"]);
});

test("grouped by, capitalised for the start of a sentence", () => {
  assert.equal(Words(hlgd()).GroupedBy(), "A panel of 5 people");
  assert.equal(Words(real()).GroupedBy(), "Our team");
});

test("event name loses its date; the date is separate and optional", () => {
  assert.equal(Words(hlgd()).eventName("apology"), "Zuckerberg apologises");
  assert.equal(Words(hlgd()).eventDate("apology"), "May 2018");
  assert.equal(Words(real()).eventDate("apology"), null);
});

test("far caption names the reason only when there is one", () => {
  assert.equal(Words(hlgd()).farCaption(), "Different events, both name Zuckerberg: farther apart");
  assert.equal(Words(real()).farCaption(), "Different events: farther apart");
});

test("compare label: the plain form without bodies, the body form with them", () => {
  assert.equal(Words(hlgd()).compareLabel(), "What the model reads (company name removed)");
  assert.equal(Words(real()).compareLabel(), "Titles (company name removed). The model also reads the body.");
});

test("trap reason only when the over-merge shown is the trap pair", () => {
  assert.equal(Words(hlgd()).trapReason(), "same hearing");
  const d = hlgd();
  d.examples.over_merge.events = ["apology", "pay"];
  assert.equal(Words(d).trapReason(), null);
  assert.equal(Words(real()).trapReason(), null);
});

test("outlets and dates are known only when every headline has them", () => {
  assert.equal(Words(hlgd()).hasOutlets(), true);
  assert.equal(Words(real()).hasOutlets(), false);
  assert.equal(Words(real()).hasDates(), false);
});

test("phrases: every page and slide phrase built from the data, for the fixture check", () => {
  const all = Words(real()).phrases().join(" ");
  assert.match(all, /controversies about Acme/);
  assert.doesNotMatch(all, /headline|Facebook|panel/i);
});
