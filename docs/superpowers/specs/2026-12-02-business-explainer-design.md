# Business Explainer — Design

**Date:** 2026-12-02
**Status:** Draft, awaiting review

> **Changed by
> [`2026-12-03-explainer-real-data-design.md`](2026-12-03-explainer-real-data-design.md):**
> the dataset layout (`explainer/datasets/<name>/`), `selection.json` and the
> real-data source, the build checks, the deck (9 slides: a new threshold
> slide 4, and slides 3–6 changed) and the playground (no trade-off chart,
> event list or table view). Where the two specs differ, the newer one wins.

## 1. Purpose

Leadership will decide whether to roll out controversy grouping. They want
to understand how it works, including the technical chain, without heavy
jargon:

- how the embedding model (`text-embedding-3-large` in production) contributes;
- what the pipeline does after embedding (close matches, then groups);
- how changing the parameters changes the outcome.

The material ends with one decision for them: **which mistake is less bad,
over-merge or under-merge.**
- Over-merge: two different controversies are put into one group.
- Under-merge: one controversy is left as separate duplicates.

Their answer becomes `max_over_merged_pairs` in the tuning harness
(`tune/README.md`).

**Out of the story, by request:** risk and stability topics (pinned clusters,
re-run behaviour). The trade-off is the only decision point.

### Success

After the talk, a leader can say in their own words:
- why two headlines ended up in one group;
- what each knob trades off;
- which mistake they prefer, and why.

## 2. Deliverables

| File | What it is |
|---|---|
| `explainer/out/deck.pptx` | About 8 slides, presented live, with speaker notes |
| `explainer/out/deck.pdf` | The same deck as a PDF, converted by LibreOffice |
| `explainer/out/playground.html` | Interactive page with sliders. One self-contained file that works offline |

The presenter uses the deck, switches to the playground at slide 6, then
returns to the deck.

## 3. Demo data

### Source

**HLGD, the Headline Grouping Dataset** (Laban, Bandarkar and Hearst, NAACL
2021; GitHub release `0.1`, file `hlgd_original_annotations.json`).
- It holds 1,680 news headlines in 10 timelines.
- For each headline, 5 annotators decided which other headlines describe the
  same real-world event.
- `global_group` is their consensus.
- Licence: Apache-2.0 according to the dataset card. The authors release the
  headlines as fair use for research, which covers an internal presentation.
  The materials are not to be published outside the company.

### One company: Facebook

- Timeline 8 is about tech privacy.
- Headlines that match `facebook|zuckerberg` (case ignored) give 109 headlines
  in 61 events.
- These 109 headlines are the **candidate pool**.
- The demo uses **15 headlines** from it, and the panel's `global_group` is
  the correct answer.

**Planned roles** (the final choice is made in step 2 of §5):

| Event | Headlines | Role |
|---|---|---|
| UK lawmakers say Facebook broke privacy laws (Feb 2019) | 3 | duplicates |
| Zuckerberg to apologise to EU lawmakers over data leak (May 2018) | 3 | duplicates |
| Zuckerberg's 2017 pay rose 54% to $8.9M | 3 | duplicates on a different topic |
| Zuckerberg calls for regulation of the internet | 2 | duplicates |
| Zuckerberg agrees to live-stream EU parliament hearing | 2 | **trap**: same week and parliament as the apology. All 5 annotators kept them apart |
| Facebook labelled "digital gangsters" | 1 | **trap**: same UK report as the first row. The panel split: annotators 3 and 4 put 20 and 16 of the 40 cross pairs together, annotator 2 put 4, annotators 1 and 5 put none |
| Facebook seeks facial-recognition consent in the EU and Canada | 1 | matches nothing; should stay alone |

That makes 15 headlines, 7 correct groups and 11 duplicate pairs (3+3+3+1+1).

### Loading rules

- **IDs:** `id` = the record's 1-based position in
  `hlgd_original_annotations.json`. This is stable for release `0.1`.
- **Fields:** `title` = the headline and `body` = `''`.
- **Business group:** `bg_rmpm_id = 1` and `bg_rmpm_name = 'FACEBOOK INC'`.
  With that name, the embed stage's entity stripper
  (`ingest/internal/embed/stripper.go`) removes "Facebook" and "Facebook's"
  as it does in production. "Zuckerberg" stays.

## 4. Embedding model: a stand-in

`text-embedding-3-large` is not reachable from the build machine. The demo
uses a stand-in:

- **Model:** `gemini-embedding-001` through the local FreeLLMAPI.
  - `EMBED_API_BASE_URL=http://127.0.0.1:3001/v1`
  - `EMBED_MODEL=gemini-embedding-001`
  - `EMBED_DIMENSIONS=1536`
  - `EMBED_API_KEY` from the Keychain item `freellmapi-unified-key`
- **Verified on 2026-11-29:** a request with `dimensions: 1536` returns 1536
  dimensions. That matches `vector(1536)` in the schema, so the Go embed stage
  runs unchanged.
- **Free-tier limits:** `EMBED_BATCH_SIZE=100`, `EMBED_CONCURRENCY=2`.
- **FreeLLMAPI routes embeddings by model family and never fails over to
  another model**, so all vectors in a run come from one model.
- **Only the public HLGD headlines leave the machine.**

**Fallback** if the free quota fails: `llama-server --embedding` with
Qwen3-Embedding, plus a shim that cuts the output down to 1536 dimensions
(Matryoshka truncation, then renormalisation). Build it only if needed.

**Rule for the materials (deck and playground):**
- Do not mention the stand-in model.
- Do not say or imply that a demo number came from `text-embedding-3-large`.
- The engineering docs (`explainer/README.md`, this spec) name the stand-in
  model openly.

## 5. Build pipeline

Everything lives in `explainer/`, a uv project. It reuses these files
**without changing them**:
- `tune/prepare.sh`
- `tune/pipeline.py`
- `tune/tuning_db.py`
- `tune/score.py`
- the Go `ingest` stages
- `cluster/cluster.py`

### Databases

Both databases live on compose Postgres, which runs in Podman:
- `explainer_source`: a scratch source that `seed.py` writes to.
- `controversies_explainer`: the tuning database that `prepare.sh` builds,
  marked with `tuning_marker` = 1.

Nothing touches the `controversies` database, which
`scripts/run_tuning_e2e.sh` wipes.

### Entry point: `explainer/build.sh <stage>`

`build.sh` puts `/opt/homebrew/opt/libpq/bin` on `PATH` for `psql`. First it
checks that Postgres can be reached. If it can't, it exits and prints:

```
podman machine start
podman compose up -d
```

1. **`pool`**
   - `seed.py --all` downloads HLGD into `explainer/.cache/`, which is
     git-ignored.
   - It writes the 109 Facebook headlines into `explainer_source`.
   - `prepare.sh` then builds and embeds `controversies_explainer`.
   - `pool_report.py` prints similarity tables for the pool: the closest pairs
     within each event, the closest pairs across events, and the candidates for
     each planned role.
2. **Selection** (by hand, with the report).
   - Choose the 15 headlines and write `explainer/selection.json`, which is
     committed. It holds:
     - the headline ids;
     - the event key and display name for each event;
     - a short on-screen label for each headline;
     - the two pairs for slide 3 (§9).
3. **`sweep`**
   - `seed.py --selection` reseeds the source with the 15 headlines only.
   - `prepare.sh` then deletes the other rows. Embedding is incremental, so
     no API calls are made.
   - `sweep.py` runs the real graph and cluster stages for every grid point
     (§7) through `tune/pipeline.make_pipeline` and scores each run with
     `tune/score.score`.
   - After each run it reads `controversy_edges`.
   - It runs the build checks (§11) and writes `explainer/data/demo.json`,
     which is committed.
   - The per-run logs go to `explainer/.cache/runs/`.
4. **`render`**
   - Turns `demo.json` into:
     - `out/playground.html` (`build_playground.py`);
     - `out/deck.pptx` (`build_deck.js`, pptxgenjs; it shares `geometry.js`
       with the playground, so both draw outlines and mistakes the same way);
     - `out/deck.pdf` (`soffice --headless --convert-to pdf`);
   - then runs `node --test`: the drawing, template-readiness and materials
     checks (§12).
   - It needs no database and no API.

`explainer/out/` and `explainer/.cache/` are git-ignored.

## 6. `demo.json`: the one contract between the build steps

The deck and the playground read only this file. Headline order is fixed by
`selection.json`, and every index below refers to that order. The values
below only show the shape of the file.

```json
{
  "meta": {
    "dataset": "HLGD 0.1, timeline 8",
    "company": "FACEBOOK INC",
    "embed_model": "gemini-embedding-001",
    "embedded_at": "2026-12-..",
    "knn_k": 25,
    "leiden_seed": 42
  },
  "events": [
    {"key": "pay", "name": "Zuckerberg's 2017 pay rose 54%", "color_slot": 3}
  ],
  "headlines": [
    {
      "id": 1234,
      "event": "pay",
      "label": "Pay up 54%",
      "headline": "Facebook CEO Zuckerberg's 2017 pay rose 54 percent to $8.9 million",
      "model_text": "CEO Zuckerberg's 2017 pay rose 54 percent to $8.9 million",
      "outlet": "reuters.com",
      "date": "2018-04-13",
      "x": 0.31,
      "y": 0.72
    }
  ],
  "similarity": [[1.0, 0.0]],
  "grid": {
    "sim_threshold": [0.9, 0.85],
    "leiden_resolution": [0.9, 0.85]
  },
  "runs": [
    {
      "t": 0,
      "r": 0,
      "edges": [[0, 1, 0.83]],
      "groups": [0, 0, 1],
      "score": {
        "over_merged_pairs": 0,
        "missed_pairs": 3,
        "predicted_clusters": 9,
        "curated_groups": 7,
        "precision": 1.0,
        "recall": 0.7
      }
    }
  ],
  "presets": {
    "strict": {"t": 9, "r": 9},
    "balanced": {"t": 5, "r": 6},
    "loose": {"t": 2, "r": 3}
  },
  "slide_pairs": {"close": [0, 1], "far": [6, 9]},
  "examples": {
    "over_merge": {"preset": "loose", "events": ["apology", "livestream"]},
    "under_merge": {"preset": "strict", "event": "pay"}
  },
  "discussion": {"pair": [5, 7], "together": 1, "panel": 5}
}
```

**Field rules:**
- **`discussion`** is the slide 8 pair: `together` of the `panel` people put
  both headlines in one group, counted per person from HLGD's annotations.
- **`model_text`** is the headline as the embed stage feeds it to the model,
  with the company name removed.
  - The database stores only a hash of that input, so `sweep.py` computes
    `model_text` with a Python copy of the stripper rule.
  - Build check 5 (§11) proves it exact: the embed input is
    `model_text + "\n\n"`, because the body is empty, and its recomputed
    `content_hash` must equal the stored one.
- **`similarity`** is the 15 × 15 cosine-similarity matrix, read from pgvector
  (`1 - (a <=> b)`).
- **`grid` arrays run from strictest to loosest,** so slider-left = index 0.
  Both knobs are tighter when higher, so both arrays are in descending order.
- **`groups`** are the run's `cluster_id`s, renumbered 0..n-1 in order of
  first appearance in headline order. This makes them deterministic.
  Predicted cluster ids are arbitrary from run to run.
- **`score.missed_pairs`** = `curated_pairs - true_pairs` from `score.py`.
- **`events[].color_slot`**: 1–6, one each for the six events in §3's table
  other than facial recognition. Facial recognition gets 0 (neutral), because
  that headline should stay alone.

## 7. Grid and presets

### Grid

`KNN_K` = 25 and `LEIDEN_SEED` = 42 stay fixed.
- At 25 neighbours each, every one of the 15 headlines considers all the
  others, which is how production behaves.

`SIM_THRESHOLD` and `LEIDEN_RESOLUTION` share the same range `[lo, hi]`:
- `lo` = the 5th percentile of the off-diagonal similarities among the 15,
  rounded down to 0.01.
- `hi` = the largest off-diagonal similarity + 0.01.
  - At `hi`, nothing links.
- The range has `STEPS` evenly spaced values, rounded to 0.005. The default is
  12, which gives 144 runs.
- Each run takes a few seconds, so the sweep takes about 10 minutes.

### Presets

Distances are measured in grid-index space from the centre
`((STEPS-1)/2, (STEPS-1)/2)`.

- **Balanced:**
  - the highest recall among runs with `over_merged_pairs == 0` and recall > 0;
  - ties: the run nearest the centre, then lower `t`, then lower `r`.
  - It uses the harness's objective (`tune/README.md`).
- **Strict:**
  - the lowest recall among runs with `over_merged_pairs == 0` and recall > 0;
  - ties: the same rule as Balanced.
- **Loose:**
  - the fewest `over_merged_pairs` among runs with recall == 1.0;
  - ties: the same rule as Balanced.

### Examples

- **`examples.over_merge`:** if Loose puts the apology and live-stream events
  in one group, use that group. Otherwise use Loose's mixed group with the
  most over-merged pairs. Record the events it joins.
- **`examples.under_merge`:** the event with the most missed pairs at Strict.
  Ties go to the event listed first in `events`.

Both are chosen in code from the preset runs, not by hand.

## 8. Playground (`out/playground.html`)

The page is one HTML file built with plain SVG and vanilla JavaScript.
`demo.json` is inlined, so it makes no network requests. It is laid out for
1920×1080 and 1280×720 with no scrolling, and text is at least 16 px.

### Centre: the 15 headlines

- **Dot positions are fixed.**
  - The x/y come from `demo.json`: classical MDS on the cosine distances,
    computed in `sweep.py`.
  - Then a short deterministic pass moves overlapping labels apart.
  - The dots never move when a slider moves.
- **Fill** = the correct event (`color_slot`). It never changes.
- **Label:** each dot shows its short label all the time.
- **Lines** = the run's edges. Thickness grows with similarity.
- **Outline** = the group the pipeline found: a soft hull around its members.
- **Red outline** = a group that holds more than one event. This is an
  over-merge.
- **Amber dashed line** between the parts of one event that are split across
  groups. This is an under-merge.
- **Hover panel** shows:
  - the headline, outlet and date;
  - "What the model reads": `model_text`;
  - the correct event and the group found.

### Controls

There are two sliders. Each snaps to the grid indices, runs from "stricter"
on the left to "looser" on the right, and shows no numbers:

1. **"How similar to link"**, with small text `SIM_THRESHOLD`.
2. **"How tight a group must be"**, with small text `LEIDEN_RESOLUTION`.

### Scoreboard

- **"Pairs wrongly put together"**, in red: `over_merged_pairs`.
- **"Duplicate pairs kept apart"**, in amber: `missed_pairs`, shown "of 11" (the total comes from `curated_pairs`).
- **"Groups found"**: `predicted_clusters` against the 7 correct groups.

### Presenter aids

- **Buttons:** Strict, Balanced and Loose, also on keys `1`, `2` and `3`.
- **Corner trade-off chart:**
  - Every distinct (missed, wrong) outcome in the grid, plotted as missed
    pairs against wrongly merged pairs.
  - The presets are labelled, and the current run is highlighted.

### Footer

> 15 public news headlines about Facebook (2018–2019), grouped by a panel of
> 5 people. Source: HLGD, UC Berkeley.

## 9. Deck (`out/deck.pptx`, `out/deck.pdf`)

### Format

- 16:9 (13.33 × 7.5 in), built with pptxgenjs. (Revised from python-pptx so
  the deck reuses the playground's `geometry.js`.)
- Plain on purpose, so a company template can be applied later:
  - Every slide uses a named layout with placeholders: Title Slide, Title and
    Content, Content with Picture, Section Header, Two Mistakes, Comparison.
    Text outside placeholders is only labels inside the graph pictures
    (shape names start with `graph:`).
  - Text uses the theme fonts only.
  - Colours come from theme slots: accents 1–6 for events 1–6, `bg2` for
    the seventh (colour slot 0), `tx1`, `tx2` and `bg1` for neutrals.
  - The only fixed colours are the two mistake colours, red and amber.
- **The graph pictures are native shapes:** 15 circles, connectors and
  outlines drawn from `demo.json`. They recolour with a template and stay
  sharp at any size.
- **The trade-off chart is a native XY scatter chart.**
- **Every slide has speaker notes** with the talking points.
- Slides 3–8 carry the same footer source line as the playground.

### Slides

1. **Title:** "Grouping duplicate controversies: how it works, and one choice
   we need from you."
2. **The problem:** one event recorded several times in different words. Use
   the three headlines of one duplicate event from `selection.json`.
3. **Step 1: the model reads meaning.**
   - In production, `text-embedding-3-large` turns each record into a
     "meaning fingerprint" of 1,536 numbers.
   - The company's own name is removed first, so two different stories don't
     look alike only because both name the company.
   - Two pairs from `slide_pairs`, with similarity shown as closer/farther
     bars and no numbers:
     - **`close`:** same event, different words.
     - **`far`:** a shared word such as "Zuckerberg", but different events,
       with clearly lower similarity.
4. **Step 2: find close matches.**
   - Records are compared only within their own business group.
   - A link is kept only above the similarity bar.
   - One sentence: each record is compared only with its closest matches,
     which keeps the job fast across 200,000 records (`KNN_K`).
   - Picture: the 15 dots with Balanced's links.
5. **Step 3: cut the web into tight groups.**
   - The chain idea: A is like B and B is like C, but A and C are not the
     same event. Drawn as an abstract three-dot diagram.
   - Knob: group tightness (`LEIDEN_RESOLUTION`; technical name: Leiden).
   - Picture: Balanced's groups.
6. **Live: what the knobs do.** Switch to the playground.
7. **Two kinds of mistakes.**
   - Over-merge: `examples.over_merge`, drawn at Loose.
   - Under-merge: `examples.under_merge`, drawn at Strict. `selection.json`
     `under_merge` (`pay`) wins a tie for most missed pairs: the panel agreed on
     its headlines (5/5, 4/5), so splitting them is a clear mistake. The
     privacy-law event, which also ties, is the slide 8 discussion case.
   - The trade-off chart, with the three presets marked.
8. **The decision.**
   - Which mistake is less bad for us?
   - Discussion point: `demo.json` `discussion`, the pair in
     `selection.json` `discussion`: "Facebook violated data privacy laws say
     UK lawmakers in new report" and "UK lawmakers slam Facebook, recommend
     stiffer regulation". Only 1 of the 5 panel members put them in one
     group (`hlgd.panel_agreement`).
     - Revised from "digital gangsters" against the privacy-law event: that
       split holds across the 109-headline pool, but among the 15 demo
       headlines no panel member linked the two, so the slide could not show
       it.
   - Their answer sets `max_over_merged_pairs` for tuning.
   - Next step: tune on one of our own curated business groups.

## 10. Rules for all materials

- Plain language. A technical term appears once, in small type, next to its
  plain name.
- No knob values in the materials: no numbers such as 0.6, only "stricter ↔
  looser".
  - The stand-in model's similarity scale differs from production's, so a
    demo value would mislead.
- Every number comes from `demo.json`. No numbers are invented.
- The stand-in model is not mentioned, and nothing claims a demo number came
  from `text-embedding-3-large` (§4).
- The set is described as "chosen to show the behaviour". It is not an
  estimate of production error rates.
- Before sign-off, read all slide text, notes and page labels once more and
  remove jargon and undefined terms.

## 11. Error handling and build checks

**The `sweep` stage fails and writes no `demo.json` if any check fails:**
1. **Embeddings:** all 15 headlines have embeddings.
   - A failed embedding call leaves a row without a vector. Re-running `pool`
     retries it, because embedding is incremental.
2. **Score match:** every run's stored score equals `score.py` recomputed
   from its `groups`.
3. **Presets:** Strict, Balanced and Loose exist and are three different runs.
   - recall(Strict) < recall(Balanced) ≤ recall(Loose);
   - Loose has `over_merged_pairs > 0`, which shows the trade-off is real.
4. **The trap:** an over-merge of the apology and live-stream events happens
   in at least one run.
5. **The model text:** for each headline,
   `sha256(inputVersion + "\x00" + model + "\x00" + "1536" + "\x00" + model_text + "\n\n")`
   equals its stored `content_hash`.
   - This is `contentHash` in `ingest/internal/embed/runner.go`.
   - `inputVersion` is read from that file, not copied by hand.

**If checks 3 or 4 fail,** the fix is a different selection (§5 step 2) or
more `STEPS`. Never edit results by hand.

**Other failures:**
- **Postgres cannot be reached:** `build.sh` stops with the Podman commands
  (§5).
- **FreeLLMAPI failure or 429:** the embed stage's own retries handle it.
  Remaining failures are caught by check 1.

## 12. Testing and verification

### Unit tests

`explainer/test_*.py` with `unittest`, like `tune/`. Written test-first, with
no database and no API. They cover:
- the grid range and step derivation;
- the preset rules, including ties;
- the renumbering of `groups`;
- the `demo.json` schema validation;
- the Python copy of the company-name stripping, against the Go stripper's
  test cases;
- the deck's template-readiness: scan the `.pptx` XML and fail on any fixed
  colour (`a:srgbClr`) other than the two mistake colours, and on any text
  outside a placeholder except shape labels in the graph pictures.

### Build checks

The checks in §11 run on the real data.

### Visual checks

- **Deck:** render `deck.pdf` pages to PNG and look at every slide.
- **Playground:** open it in Chrome and confirm:
  - each of the three presets;
  - both slider ends;
  - hovering;
  - layout at 1280×720 and 1920×1080.
- **Deck in other apps:** open `deck.pptx` in Keynote and LibreOffice.

### Language review

Do the review in §10 last.

## 13. Out of scope

- Production data, and any business group other than this demo set.
- A `KNN_K` slider, and a model or fingerprint-size toggle.
- Live pipeline calls from the playground. Everything is computed ahead of
  time.
- Applying a company template, draw.io diagrams, a custom explainer plugin.
- Changes to `ingest`, `cluster` or `tune`. The explainer only calls them.
- Publishing outside the company. A private claude.ai page for the playground
  is optional and only on request.
