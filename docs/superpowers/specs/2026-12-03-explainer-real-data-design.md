# Explainer: real data and deck changes — Design

**Date:** 2026-12-03
**Status:** Draft, awaiting review
**Builds on:** [`2026-12-02-business-explainer-design.md`](2026-12-02-business-explainer-design.md)
(cited below as "the base spec")

## 1. Purpose

Two changes to the business explainer (`explainer/`).

1. **Real data.** The explainer is built from 15 HLGD headlines today. The
   same deck and playground must also build from real controversies on
   another machine. That machine has a `controversies` table that this
   pipeline has already processed (embedded with the production model). An
   LLM on that machine picks the controversies. The user tells the LLM
   whether its grouping looks right.
2. **Deck and playground edits.** A new slide shows knob 1, slide 3 uses one
   anchor record for both pairs, slide 5 loses a drawing, and the playground
   loses three parts.

### What the user decided

- The picks keep the **shape** of the current set: 15 records, 7 events, the
  same roles (§5).
- The **correct answer** for real data is the LLM's grouping, which the user
  confirms before the build.
- Approach A: a source-neutral `selection.json`, a fast `check` stage, and a
  written brief for the LLM (`explainer/PICKING.md`).
- The new slide: one red line across both bars, labelled "similarity
  threshold". The close pair's bar runs past the line ("closer"). The far
  pair's bar stops before it ("farther").
- Slide 3: the far pair starts with the same record as the close pair.
- Slide 5: remove the A–B–C drawing with "not alike".
- Playground: remove the "Every setting we tried" chart, the event list under
  the map and the table view. The amber "kept apart" marks are solid, not
  dashed.
- The other machine has no Podman. It reaches a Postgres instance through a
  port-forward. That instance is not production. One schema on it holds a
  copy of the production controversy data: this is the source. The explainer
  gets its own schema on the same instance for its scratch tables (§4).
- The slide text stays in `build_deck.js`. No Markdown source for it.

### Defaults chosen in the design (the user did not object)

- Real data and every output built from it stay out of git and are never
  published.
- The "people disagree at the edges" paragraph needs per-person data. It is
  left out when the data has none.
- Outlet and date are optional. Sentences that need them change or drop out.
- The deck's own "Every setting we tried" chart (slide 8) stays.
- "Similarity bar" becomes "similarity threshold" everywhere.
- The red line stays red, although red means "wrong merge" elsewhere.

## 2. Datasets and folders

A **dataset** is one folder:

```
explainer/datasets/
  hlgd/            committed: selection.json, demo.json
    out/           ignored: deck.pptx, deck.pdf, playground.html
  <name>/          ignored: selection.json, demo.json, out/
```

- `<name>` matches `[a-z0-9_]+`, because it becomes part of a schema name.
- `.gitignore`: `explainer/datasets/*`, `!explainer/datasets/hlgd/`,
  `explainer/datasets/hlgd/out/`. Remove `/explainer/out/`.
- Moves: `explainer/selection.json` → `explainer/datasets/hlgd/selection.json`;
  `explainer/data/demo.json` → `explainer/datasets/hlgd/demo.json`;
  `explainer/out/` → `explainer/datasets/hlgd/out/`.

**Build entry point:** `explainer/build.sh <stage> [dataset]`. The dataset
defaults to `hlgd`.

| Stage | Datasets | What it does |
|---|---|---|
| `pool` | HLGD only, no argument | As today: seeds the 109 Facebook headlines and prints the pool report |
| `check` | any | Checks the picks against the profile in seconds (§6) |
| `sweep` | any | Seeds the picks, runs the knob grid, writes `demo.json` (§7) |
| `render` | any | `demo.json` → `out/`, then the tests (§11) |

**Scratch storage:**
- **HLGD:** unchanged. It uses the local Podman databases `explainer_source`
  and `controversies_explainer`, which already hold its embeddings.
- **Postgres datasets:** one schema, `explainer_<name>`, in the database that
  `EXPLAINER_SCRATCH_URL` names. This can be the same database as the source.
  The build creates the schema if it is missing. It needs the CREATE
  privilege on that database and pgvector installed there. No Podman.
  Section 4 gives the details and the guards.

## 3. `selection.json`

One format for every source. The HLGD file, rewritten:

```json
{
  "source": {"kind": "hlgd"},
  "wording": {
    "record": "headline",
    "records": "headlines",
    "records_described": "public news headlines",
    "subject": "Facebook",
    "grouped_by": "a panel of 5 people",
    "credit": "Source: HLGD, UC Berkeley.",
    "far_reason": "both name Zuckerberg",
    "trap_reason": "same hearing"
  },
  "events": [
    {"key": "apology", "color_slot": 1, "name": "Zuckerberg apologises to the EU Parliament (May 2018)"}
  ],
  "records": [
    {"id": 1282, "event": "apology", "label": "To apologise to EU lawmakers"}
  ],
  "roles": {
    "problem": "apology",
    "trap": "livestream",
    "under_merge": "pay",
    "compare": {"anchor": 1287, "close": 1297, "far": 1230},
    "discussion": [1378, 1383]
  }
}
```

(`events` and `records` are cut to one entry each here. The real file lists
7 and 15.)

- **`source`**: `{"kind": "hlgd"}` or `{"kind": "postgres", "bg_rmpm_id": 1234}`.
- **`records[].event`** is the correct answer.
  - HLGD: a check confirms that two records share an event exactly when they
    share a panel `global_group`. This replaces the `exemplar` field.
  - Postgres: the grouping the user confirmed.
- **`events[].name`** may end in a date in brackets, e.g. "(May 2018)". The
  deck uses the date only when it is there.
- **`wording`**:

  | Key | Required | Used for |
  |---|---|---|
  | `record`, `records` | yes | "headline"/"headlines" or "controversy"/"controversies" in running text |
  | `records_described` | no (default `records`) | the source line: "15 public news headlines about …" |
  | `subject` | yes | "about Facebook" |
  | `grouped_by` | yes | "grouped by a panel of 5 people" / "grouped by our team" |
  | `credit` | no | the end of the source line |
  | `far_reason` | no | slide 3 caption: "Different events, both name Zuckerberg: farther apart". Without it: "Different events: farther apart". Slide 4 has its own captions (§9) |
  | `trap_reason` | no | slide 8 notes: "One day apart, same hearing, different events". Used only when the over-merge shown at Loose is the trap pair (§7) |

- **`roles`**:
  - `problem`, `trap`, `under_merge`: event keys. The trap pair is
    (`problem`, `trap`).
  - `compare`: three record ids. The anchor and close are in `problem`. Far is
    in another event.
  - `discussion`: optional, HLGD only. It needs per-person groupings. The
    `check` stage refuses it for a postgres source.

## 4. Sources

### HLGD

Unchanged: `hlgd.py`, `seed.py` and `pool_report.py` load HLGD into the
scratch source database. `seed.py` keeps its `DELETE FROM controversies`,
which is safe only because that database is scratch.

### Postgres (real data)

**Settings** (environment, set by the user on the other machine):
- `EXPLAINER_SOURCE_URL`, `EXPLAINER_SOURCE_SCHEMA`: the database and the
  schema that hold the copy of the production data. Every connection to the
  source is read-only (`default_transaction_read_only=on`). Its search path is
  the source schema, then the pgvector schema.
- `EXPLAINER_SCRATCH_URL`: the database that holds the scratch schema
  `explainer_<name>`. It may equal `EXPLAINER_SOURCE_URL`.

**Search path.** The pipeline's SQL names its tables without a schema: Go
ingest, `cluster.py` and `tune/`. For a postgres dataset, `build.sh` exports
`PGOPTIONS='-c search_path=explainer_<name>,<pgvector schema>'`, so every
scratch connection resolves the tables in the scratch schema. pgx and libpq
both read `PGOPTIONS`, and `tune/pipeline.py` passes the environment to its
subprocesses. Source connections set their own `options`, which wins over
the environment.

**Why guards.** pgvector often lives in `public`, so `public` is often on the
search path. If a table were missing from the scratch schema, a statement
would fall back to `public`. `tune/tuning_db.reset` runs
`UPDATE controversies SET cluster_id = NULL` and
`TRUNCATE analyses_controversies`, and the schema stage runs
`DROP INDEX IF EXISTS idx_embeddings_hnsw`. Against the copy schema these
would destroy data.

**Guards:**
- **Different schemas.** `explainer_<name>` must differ from
  `EXPLAINER_SOURCE_SCHEMA`.
- **Before the schema stage:** under the scratch search path,
  `to_regclass('idx_embeddings_hnsw')` must be null or inside the scratch
  schema. Otherwise the build stops: the `DROP INDEX` would reach another
  schema.
- **Tables resolve to the scratch schema.** All 7 tables (`controversies`,
  `controversy_embeddings`, `controversy_edges`, `controversy_clusters`,
  `pipeline_runs`, `analyses_controversies`, `tuning_marker`) must resolve to
  `current_schema()`.
  - This check is added to `tune/tuning_db._check`, so it runs before every
    reset and every export in every sweep run.
  - In an ordinary tuning database all 7 tables are in `public`, which is
    `current_schema()`, so the tuning harness still passes.
  - `seed_db.py` also runs it after the schema stage.

**Seeding** (`seed_db.py`, new; `tune/prepare.sh` is not used for postgres,
because it reads `public.*` and copies a whole business group):
1. Checks that the schemas are different, then creates `explainer_<name>` if
   it is missing.
2. Runs the guard on `idx_embeddings_hnsw`, then the Go schema stage with the
   scratch search path, then the guard on the 7 tables.
3. Reads `id, bg_rmpm_id, title, body, bg_rmpm_name` and the
   `controversy_embeddings` rows (`controversy_id, bg_rmpm_id, embedding,
   content_hash, updated_at`) for the 15 ids from the source.
4. In the scratch schema:
   - empties `controversies`, `controversy_embeddings`, `controversy_edges`,
     `controversy_clusters`, `pipeline_runs`, `analyses_controversies` and
     `tuning_marker`;
   - writes the rows and the embeddings;
   - writes `tuning_marker(bg_rmpm_id)`.
5. Runs the Go embed stage with the scratch search path. It finds every
   content hash current and calls no API.

**Cleanup:** `DROP SCHEMA explainer_<name> CASCADE`. `PICKING.md` gives the
command. Nothing runs it automatically.
- **Stale embeddings.** If production embedded a record with an older input
  version, the embed stage tries the API.
  - When `EMBED_API_BASE_URL` and `EMBED_API_KEY` are set, it re-embeds.
  - Otherwise the call fails, and check 1 or 5 stops the build with: "stored
    embedding is stale; set EMBED_API_* to re-embed".
- **Embedding settings:** `EMBED_MODEL` defaults to `text-embedding-3-large`
  for postgres and stays `gemini-embedding-001` for HLGD. The FreeLLMAPI
  Keychain lookup runs only for HLGD. `EMBED_MAX_TOKENS` defaults to 8191, as
  in `ingest`.
  - The content hash covers the exact `EMBED_MODEL` string, `EMBED_DIMENSIONS`
    and the `EMBED_MAX_TOKENS` cut. These must equal the values production
    embedded with. Production may use a deployment name or another token
    limit. If any value differs, all 15 hashes mismatch and the stale path
    runs.
  - `PICKING.md` tells the LLM to copy the three values from the production
    pipeline's environment. `pipeline_runs.embed_dimensions` confirms the
    dimensions.
- No outlet or date: production has no such columns in this repo's schema.

### Body text

The model reads `clean(title) + "\n\n" + clean(body)`, cut to
`EMBED_MAX_TOKENS × 4` characters (`buildInput` in
`ingest/internal/embed/runner.go`).
- `strip.py` gains the same `build_input(title, body, bg_name, max_tokens)`.
  Python string slicing counts code points, as Go's `[]rune` does.
- Check 5 hashes `build_input(...)`, not `clean(title) + "\n\n"`.

## 5. The profile

The shape of the current HLGD set. `check` enforces the hard rules, and
`PICKING.md` states them for the LLM.

| Role | Records | Rule |
|---|---|---|
| Problem event | 3 | One event in clearly different words. Slide 2 lists the three. |
| Trap event | 2 | A different event, close in meaning to the problem event (e.g. the same occasion). The Loose setting should merge the two. |
| Under-merge event | 3 | One event, but one record is worded differently enough that Strict splits it. |
| Other events | 3, 2, 1, 1 | Ordinary events. Two stand alone. |
| Compare | 3 of the above | Anchor and close: problem event. Far: another event, ideally sharing a name or topic word with the anchor. |
| Discussion | optional | HLGD only. |

- **Totals:** 15 records, 7 events, one business group. The event sizes, as a
  multiset, are {3, 3, 3, 2, 2, 1, 1}.
- **Colour slots:** 0–6, each used once.
- **Labels:** at most 30 characters. (A label may name the company: HLGD's
  "UK lawmakers slam Facebook" does.)
- **Compare titles:** the `model_title` of the anchor, close and far records
  is at most 65 characters, so it fits one line on slides 3 and 4.
- **Problem titles:** the three full titles are at most 90 characters, so
  slide 2 fits all three (3 lines each).

## 6. The `check` stage

`explainer/check.py <dataset>`. It reads `selection.json`, plus rows and
embeddings from the source: `EXPLAINER_SOURCE_URL` and
`EXPLAINER_SOURCE_SCHEMA` for postgres, the HLGD tuning database for HLGD.
Nothing is written. It runs in seconds.

**Failures** (exit code 1, one line per failure, each with what to change):
1. `selection.json` does not match the format in §3.
2. An id is missing from the source, is in another business group, or has no
   embedding.
3. The event sizes, the colour slots or the totals break §5.
4. A role is missing, names an unknown event, or has the wrong size (problem
   3, trap 2, under-merge 3).
5. Compare: the anchor or close record is not in the problem event, or the
   far record is in it.
6. Compare: sim(anchor, close) ≤ sim(anchor, far).
7. A label, a compare title or a problem title is longer than §5 allows.
8. A title that a slide quotes (the problem event's three, the compare
   records) has a number like `0.5`. `deck.test.js` fails any such number as
   a knob value, so the pick must avoid it. This check uses the same pattern.
9. Postgres source with a `discussion` role.
10. HLGD: the events do not match the panel's `global_group`.

**Warnings** (guesses about what `sweep` will show):
- Another event is nearer the problem event than the trap event is. Nearness
  is the mean similarity between the two events' records.
- The under-merge event's weakest pair is stronger than the problem event's
  weakest pair.

**Report:** the similarity matrix with rows and columns ordered by event, and
each record's nearest record in another event.

## 7. `sweep` and `demo.json`

`sweep.py <dataset>` (with `TUNING_URL` from `build.sh`), source-neutral:
headline text, outlet and date come from `seed.py`'s pool for HLGD, and from
the scratch schema for postgres.

- **Business group:** today `build.sh` exports `BG_RMPM_ID=1`, and `sweep.py`
  has `BG = 1`, which it passes to `make_pipeline` and to `read_edges`. Both
  come from `selection.source` instead: `bg_rmpm_id` for postgres, 1 for HLGD.
  With a fixed 1, a real group would read no edges, every run would put each
  record alone, and check 3 would fail with a misleading message.
- **Run folders:** `RUNS_DIR` becomes `.cache/runs/<dataset>/`.

**Checks** (the base spec §11, changed):
- **1, 2, 3, 5:** unchanged. Check 5 uses `build_input` (§4).
- **4:** the trap pair comes from `roles` (`problem`, `trap`), not from
  hard-coded names.
- **6 (new), the threshold slide:** sim(anchor, close) > the Balanced
  threshold, the anchor–close pair is an edge at Balanced (`KNN_K` could drop
  it), and sim(anchor, far) < the lowest threshold of the three presets.
- **Warnings, not failures:**
  - The over-merge shown at Loose is not the trap pair. `trap_reason` is then
    left out.
  - The under-merge shown at Strict is not `roles.under_merge`.

**`demo.json` changes** (`demo_schema.py` follows):
- `meta`: adds `source` (kind, and `bg_rmpm_id` for postgres) and
  `embed_dimensions`, which slide 3 states ("1,536 numbers"). `company` is the
  business group's name.
- `wording`: copied from `selection.json`.
- `headlines[]`: adds `model_title` (the stripped title). `model_text` is
  `build_input(...)`. `outlet` and `date` are optional.
- `compare: {anchor, close, far}` (headline indices) replaces `slide_pairs`.
- `problem_event`, `trap` (`[problem, trap]`) and `examples` are unchanged.
- `discussion` is optional.

**HLGD rebuild:** the compare pair and the format change, so
`datasets/hlgd/demo.json` is rebuilt with `build.sh sweep hlgd`. That needs
Podman and FreeLLMAPI, as today.
- First confirm that `controversies_explainer` still holds the 15 Gemini
  embeddings with current content hashes.
- If it does, nothing is embedded again. Positions, runs, presets and every
  number in the materials should come out unchanged. Only the new fields and
  `compare` differ. Diff the old and new `demo.json` to prove it.
- If the embeddings must be made again, the vectors can drift and change the
  presets and the numbers. Stop and tell the user before continuing.

## 8. The LLM brief: `explainer/PICKING.md`

Written in ASD-STE100, for an LLM that works without help. Contents:

1. **Goal:** pick 15 controversies from one business group that match the
   profile. Propose the correct grouping, get the user's confirmation, and
   build the deck and playground.
2. **Rules:**
   - Connect to `EXPLAINER_SOURCE_URL` only in read-only transactions.
   - Write only through `build.sh`, which writes only to
     `explainer_<name>`. Do not run your own SQL that writes.
   - Do not commit or publish `explainer/datasets/<name>/`.
   - Do not edit `demo.json`. If a check fails, change the picks.
   - Do not run `sweep` before the user confirms the grouping.
3. **Setup:**
   - The environment variables. Copy `EMBED_MODEL`, `EMBED_DIMENSIONS` and
     `EMBED_MAX_TOKENS` from the production pipeline's environment (§4).
   - Creating `explainer/datasets/<name>/`.
   - `EXPLAINER_SOURCE_URL`, `EXPLAINER_SOURCE_SCHEMA` and
     `EXPLAINER_SCRATCH_URL` (§4). The user opens the port-forward. No
     Podman.
   - A test query that confirms the source is reachable, the copy schema has
     `controversies` and `controversy_embeddings`, and the user may create a
     schema in the scratch database.
4. **Find a business group:** SQL for business groups with their record and
   embedding counts.
5. **Explore:** read-only SQL for:
   - the nearest neighbours of one record within its business group
     (`embedding <=> …`, exact, filtered on `bg_rmpm_id`);
   - the similarity of two records (`1 - (a.embedding <=> b.embedding)`).
6. **Pick to the profile:** the §5 table, with the reason for each role and
   the HLGD `selection.json` as a worked example.
7. **Write `selection.json`,** with guidance for each `wording` key. Set
   `grouped_by` to who confirmed the grouping.
8. **Run `build.sh check <name>`.** What each failure and warning means, and
   which pick to change.
9. **Show the user the grouping:** each event with the full titles of its
   records, then the roles. Stop and wait for the user to confirm.
10. **Run `build.sh sweep <name>`.** What to change for each failure:
    - check 3: the trade-off is too weak, so move the trap event nearer the
      problem event, or raise `STEPS`;
    - check 4: pick a nearer trap event;
    - check 6: pick a closer close record or a farther far record.

    If the grouping changes, go back to step 9.
11. **Run `build.sh render <name>`.** Look at every PDF page as an image, open
    the playground, and report to the user.

## 9. Deck: 9 slides

| # | Slide | Change |
|---|---|---|
| 1 | Title | — |
| 2 | The problem | Wording from `wording`. "Three outlets, different words, one event" only when outlets exist, else "Different words, one event". The date in the notes only when the event name has one. |
| 3 | Step 1: meaning | Both pairs start with the anchor: anchor + close on top, anchor + far below. Quotes are `model_title`. Caption from `far_reason`. Label and notes follow "Titles and bodies" below. |
| 4 | **Knob 1: the similarity threshold** (new) | See below. |
| 5 | Step 2: links | "Similarity bar" → "similarity threshold" in body, notes and the technical-name line. |
| 6 | Step 3: groups | The A–B–C drawing is removed. The text stays. |
| 7 | Live | The notes drop "finish on the chart, bottom right". They end on the scoreboard counts. |
| 8 | Two kinds of mistakes | Its chart stays. `trap_reason` and "N days apart" only when the data supports them (§3, §7). |
| 9 | Decision | The "people disagree" paragraph only with a `discussion` role. |

### Slide 4, "Knob 1: the similarity threshold"

- **Layout:** Content with Picture, in the "How it works" section.
- **Body:**
  - "Two records are linked only when their similarity passes the
    threshold."
  - "Stricter: the line moves right, so fewer records link."
  - "Looser: the line moves left, so more records link."
  - "Picture: the line at the balanced setting."
  - Small: "Technical name: SIM_THRESHOLD".
- **Picture:**
  - Slide 3's two pairs, drawn the same way and at the same bar scale
    (bar length = width × similarity).
  - One vertical red line (`RED`) crosses both bars at
    x = bar start + width × the Balanced threshold. It is labelled
    "Similarity threshold" above the top pair and has no number.
  - The top bar ends past the line, with "closer" after its end. The bottom
    bar ends before the line, with "farther" after its end.
  - No word touches the line. If "farther" would reach the line, it sits
    inside the end of its bar in the background colour.
  - Captions: "Passes the threshold: linked" and "Stays below the threshold:
    not linked".
  - Shape names: `graph:threshold:*` for the line and `graph:bar:*` for the
    bars, so a test can find them.
- **Notes:** what the line is, why the top pair links and the bottom does
  not, and that moving the knob moves the line.

### Titles and bodies on slides 3 and 4

Today slide 3's picture is labelled "What the model reads (company name
removed)", and its notes say "The quotes on the right are exactly what the
model reads." The quotes are titles only. The bars measure the similarity of
the full model text.
- **No body** (HLGD): the label and the note stay as they are. They are true.
- **Any compare record has a body:** the label becomes "Titles (company name
  removed). The model also reads the body." The note becomes "The quotes are
  the titles. The model also reads each record's body, and the bars measure
  the whole text."
- Slide 4 uses the same label.
- `words.js` chooses the phrase, so the fixture test covers both cases.

### Wording shared by both renderers: `explainer/words.js`

A small module, inlined in the playground and required by the deck, like
`geometry.js`. It builds:
- the source line: "15 public news headlines about Facebook (2018–2019),
  grouped by a panel of 5 people. Source: HLGD, UC Berkeley. Chosen to show
  the behaviour, not to measure error rates." The years appear only when
  dates exist; the credit only when given;
- the record noun, singular and plural;
- an event's short name (without the date) and its date, if any;
- the far-pair caption.

Neutral words replace the HLGD-only ones in fixed text. "The panel found 7"
becomes "The correct answer has 7". "The event the panel says a headline
reports" becomes "The event a record belongs to, in the correct answer".

## 10. Playground

- **Removed:**
  - the "Every setting we tried" figure, its note, the trade-off code and
    `#trade` CSS;
  - the event list under the map (`#legend`, its code and CSS);
  - the "Show as table" button, the table view, their code and CSS;
  - the "groups found (correct: N)" score tile. The scoreboard keeps the two
    mistake counts.
- **Solid amber marks:** the map's split arcs and the score tile's icon lose
  `stroke-dasharray`. They keep the dark edge under the amber.
- **Header, footer and map description** are built from `words.js` and
  `wording`. The page data (`PAGE_KEYS`) adds `wording`.
- **Hover panel:**
  - the outlet and date line only when the data has them;
  - "What the model reads" shows `model_text` cut at about 280 characters
    with "…".
- A playground built from real data holds real text. It stays in the
  dataset's ignored `out/` folder.

## 11. Testing

**Python** (`uv run python -m unittest`, no database):
- `selection.json` format validation;
- every `check` failure and warning, on synthetic records and similarity
  matrices;
- `strip.build_input`: the body is stripped and the text is cut to length.
  The cases come from the Go stripper's tests and a long body;
- `demo_schema.py`: the optional fields, `compare`, `wording`;
- check 6, on synthetic thresholds.

**Scratch-schema guards** (against the local compose Postgres; skipped when
it is not reachable). The test sets up a stand-in "copy" schema and an
`explainer_test` scratch schema in one database, with pgvector in `public`.
It confirms:
- `seed_db.py` refuses a scratch schema with the same name as the source
  schema;
- the `idx_embeddings_hnsw` guard stops the schema stage when that index
  exists in another schema on the search path;
- `tune/tuning_db._check` refuses when any of the 7 tables resolves outside
  `current_schema()` (one table dropped from the scratch schema);
- after a full seed, the copy schema's row counts, `cluster_id` values and
  `analyses_controversies` are unchanged.

`tune/`'s own tests still pass with the new check in `_check`.

**Fixture: a non-HLGD dataset.** `explainer/fixture.py` turns the HLGD
`demo.json` into a "controversies about Acme" dataset in
`explainer/.cache/fixture/`:
- the wording is swapped;
- outlets, dates and the discussion pair are removed;
- the event names lose their dates;
- "Facebook" and "Zuckerberg" in the texts and labels become other names;
- each record gets a short body, so `model_text` is longer than
  `model_title`, and the slide 3 and 4 label takes its body form (§9). A test
  asserts that label.

`build.sh render` builds the fixture's deck and playground (no PDF) and runs
the Node checks on it too, with `EXPLAINER_DATASET_DIR` set to the fixture's folder
and `EXPLAINER_FIXTURE=1`. That flag turns on one more test: "HLGD", "panel",
"Facebook", "Zuckerberg", "headline" and "outlet" must appear nowhere in:
- the slide text and the notes;
- the page's static text (the HTML with `<script>` and `<style>` removed);
- every phrase `words.js` returns for the fixture's `demo.json`. The header,
  footer and map description are built only from these.

The page script's own identifiers (`DEMO.headlines`, `h.outlet`) are not
wording, so the test does not scan the script. The few phrases the script
writes itself (the hover panel) take their noun from `words.js`. The visual
check covers them by hovering in the fixture's playground.

**Node** (`node --test`, reads `EXPLAINER_DATASET_DIR`, which defaults to
`datasets/hlgd`):
- `deck.test.js`:
  - 9 slides and 9 notes;
  - slide 4's `graph:threshold` line lies between the right ends of its two
    `graph:bar` shapes;
  - every existing rule still holds.
- `drawing.test.js`: unchanged.

**Visual:**
- every page of `deck.pdf` as an image, mainly slides 3–6;
- the playground in Chrome at 1280×720 and 1920×1080, with each preset,
  both slider ends, and hover.

## 12. Docs

- `explainer/README.md`: datasets, the stages with the dataset argument, the
  postgres source, `PICKING.md`, 9 slides.
- Repo `AGENTS.md`:
  - the `datasets/hlgd/demo.json` path;
  - real datasets stay out of git;
  - the `tuning_marker` caveat now also names `explainer/seed_db.py`, which
    writes one in a scratch schema;
  - `tune/tuning_db._check` refuses tables outside `current_schema()`.
- The base spec: a note at the top that points to this spec for the dataset
  layout, slides 3–6 and the playground.

## 13. Out of scope

- An automatic picker (approach C).
- Outlets or dates from production columns.
- Knob values in any material, including real-data builds.
- Changes to the deck's slide 8 chart.
- Publishing or sharing real-data outputs.
