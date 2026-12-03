// Shared by the playground (inlined into the page) and the deck builder (require):
// the wording that depends on the dataset, built from demo.json's `wording`
// and its optional fields (spec 2026-12-03 §9). Nothing here names HLGD,
// Facebook or a panel; those words come only from the data.
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.Words = factory();
})(typeof self !== "undefined" ? self : this, function () {
  const cap = (s) => s[0].toUpperCase() + s.slice(1);
  const DATE_TAIL = / \(([^)]*)\)$/;

  return function Words(demo) {
    const w = demo.wording;
    const H = demo.headlines;
    const EV = Object.fromEntries(demo.events.map((e) => [e.key, e]));
    const described = w.records_described || w.records;
    const hasDates = () => H.every((h) => h.date);
    const hasOutlets = () => H.every((h) => h.outlet);
    const years = () => {
      if (!hasDates()) return null;
      const ys = [...new Set(H.map((h) => h.date.slice(0, 4)))].sort();
      return [ys[0], ys[ys.length - 1]];
    };
    const c = demo.compare;
    const hasBodies = () => [c.anchor, c.close, c.far].some((i) => H[i].model_text.trim() !== H[i].model_title.trim());

    const api = {
      noun: (n) => (n === 1 ? w.record : w.records),
      Noun: (n) => cap(n === 1 ? w.record : w.records),
      subject: () => w.subject,
      GroupedBy: () => cap(w.grouped_by),
      groupedBy: () => w.grouped_by,
      hasDates,
      hasOutlets,
      eventName: (k) => EV[k].name.replace(DATE_TAIL, ""),
      eventDate: (k) => (EV[k].name.match(DATE_TAIL) || [])[1] || null,
      sourceLine() {
        const y = years();
        return `${H.length} ${described} about ${w.subject}${y ? ` (${y[0]}–${y[1]})` : ""}, grouped by ${w.grouped_by}.` +
          (w.credit ? ` ${w.credit}` : "") + " Chosen to show the behaviour, not to measure error rates.";
      },
      intro: () => `${H.length} ${described} about ${w.subject}.`,
      colourKey: () => `its event, as grouped by ${w.grouped_by}`,
      mapDescription: () => `Map of ${H.length} ${w.records}. ${cap(w.records)} with closer meaning sit closer ` +
        `together; lines link ${w.records} that pass the similarity threshold; outlines show the groups found.`,
      farCaption: () => `Different events${w.far_reason ? `, ${w.far_reason}` : ""}: farther apart`,
      hasBodies,
      compareLabel: () => (hasBodies()
        ? "Titles (company name removed). The model also reads the body."
        : "What the model reads (company name removed)"),
      compareNote: () => (hasBodies()
        ? `The quotes are the titles. The model also reads each ${w.record}'s body, and the bars measure the whole text.`
        : "The quotes on the right are exactly what the model reads."),
      // The trap's reason fits only when the over-merge shown at Loose is the trap pair.
      trapReason() {
        const shown = new Set(demo.examples.over_merge.events);
        const same = shown.size === demo.trap.length && demo.trap.every((k) => shown.has(k));
        return same && w.trap_reason ? w.trap_reason : null;
      },
    };
    // Every phrase the page and the slides build from the data, for the fixture check.
    api.phrases = () => [api.sourceLine(), api.intro(), api.colourKey(), api.mapDescription(), api.farCaption(),
      api.compareLabel(), api.compareNote(), api.noun(1), api.noun(2), api.GroupedBy()];
    return api;
  };
});
