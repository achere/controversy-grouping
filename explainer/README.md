# Business explainer

A short deck and a live playground that explain the grouping pipeline to
leadership: how the model, the similarity links and Leiden produce groups, what
the two knobs do, and the decision we need (is a wrong merge or a missed
duplicate less bad?).

Both are built from a **dataset**: 15 records in 7 events. The committed
dataset, `hlgd`, holds 15 public HLGD headlines about Facebook. On a machine
with real data, an LLM picks 15 real controversies to the same profile, and
the user confirms their grouping: see [`PICKING.md`](PICKING.md).

Designs:
[`2026-12-02-business-explainer-design.md`](../docs/superpowers/specs/2026-12-02-business-explainer-design.md)
(the explainer) and
[`2026-12-03-explainer-real-data-design.md`](../docs/superpowers/specs/2026-12-03-explainer-real-data-design.md)
(datasets, real data, the 9-slide deck).

## Datasets

Each dataset is a folder `datasets/<name>/`:

| File | What it is |
|---|---|
| `selection.json` | The picks: source, wording, events, records and roles. Written by hand or by the LLM. |
| `demo.json` | Everything the materials show. Written only by `build.sh sweep`. |
| `out/deck.pptx` | 9 slides with speaker notes, plain and ready for a company template |
| `out/deck.pdf` | The same deck as PDF (LibreOffice export) |
| `out/playground.html` | One self-contained page; works offline. Keys 1, 2, 3 pick Strict, Balanced, Loose |

Git tracks only `datasets/hlgd/` without its `out/`. A real dataset stays
out of git: do not commit or publish it.

## Build

Toolchain used: uv 0.13 (Python 3.12), Node 26, LibreOffice (for the PDF).
Run from the repo root.

```sh
explainer/build.sh render
```

`render` reads `datasets/hlgd/demo.json`, so it needs no database and no API.
For another dataset, add its name: `explainer/build.sh render <name>`.

- On its first run it installs pptxgenjs into `explainer/node_modules`
  (`npm ci`).
- It ends with `node --test` on the dataset and on a non-HLGD fixture
  (`fixture.py`, built into `.cache/fixture/`). A deck that breaks the template
  rules (fixed colours, text outside placeholders, missing notes) or that
  leaks HLGD wording into a real build fails.
- Set `SOFFICE` if LibreOffice is not in `/Applications`. Without it, `render`
  skips `deck.pdf` with a warning.

### Stages

| Stage | What it does |
|---|---|
| `check [DATASET]` | Reads the picks and their embeddings from the source and checks them against the profile. Writes nothing. Seconds. |
| `sweep [DATASET]` | Seeds the picks, runs the graph and cluster stages over a 12 × 12 grid of the two knobs, and writes `demo.json`. It refuses to write it if a build check fails. The fix for a failed check is a different selection or more `STEPS`, never a hand edit. |
| `render [DATASET]` | `demo.json` to `out/`, then the Node checks. |
| `pool` | HLGD only: seeds all 109 Facebook headlines of HLGD timeline 8, embeds them and prints how similar each event's headlines are. Use it to choose headlines. |

`DATASET` defaults to `hlgd`.

### Rebuilding the HLGD data

`demo.json` comes from the real pipeline: the Go embed and graph stages and
`cluster/cluster.py`, through `tune/prepare.sh` and `tune/pipeline.py`. For
HLGD you also need Go, Podman and FreeLLMAPI on `http://127.0.0.1:3001/v1`,
with its key in the login Keychain.

```sh
podman machine start
podman compose up -d
explainer/build.sh pool
explainer/build.sh sweep
explainer/build.sh render
```

- If `podman compose up` fails with `docker-credential-desktop executable not
  found`, run `podman pull docker.io/pgvector/pgvector:pg16` first.
- Database URLs default to `postgres://postgres:postgres@localhost:5432`
  (override with `EXPLAINER_PG`). The databases are `explainer_source` and
  `controversies_explainer`.

**Embedding model.** Production uses `text-embedding-3-large`. It is not
available here, so the HLGD build embeds with `gemini-embedding-001` (1,536
dimensions) through FreeLLMAPI. The deck and the playground must not name the
stand-in model or show knob values: its similarity scale differs from
production's. `deck.test.js` checks both. The free tier allows about 100 inputs
a minute. After a 429, run the same stage again later: embedding is
incremental, so it fills in only what is missing.

### Real data (a postgres dataset)

A dataset whose `selection.json` has `"source": {"kind": "postgres", ...}`
reads a copy of the production data and needs no Podman and no embedding API:

- `EXPLAINER_SOURCE_URL`, `EXPLAINER_SOURCE_SCHEMA`: the database and schema
  with the copy. Every connection to it is read-only.
- `EXPLAINER_SCRATCH_URL`: the database that gets the scratch schema
  `explainer_<name>`. `sweep` writes only there, through
  `PGOPTIONS=-c search_path=explainer_<name>,<pgvector schema>`.
- `EMBED_MODEL`, `EMBED_DIMENSIONS`, `EMBED_MAX_TOKENS`: the values production
  embedded with. `sweep` reuses the stored embeddings only when the content
  hashes match.

Guards stop the build if the scratch schema equals the source schema, or if
a table or the HNSW index would resolve outside the scratch schema.
[`PICKING.md`](PICKING.md) is the full procedure, with the profile, the SQL to
explore and what to change for each failed check.

## Tests

```sh
cd explainer
uv run python -m unittest
node --test
```

- The Python tests need no database, except `test_scratch.py`. It makes the
  database `explainer_guard_test` on the local Podman Postgres again on each
  run, and it skips when that Postgres is not reachable.
- The Node tests check the built files, so run `build.sh render` first.
  `EXPLAINER_DATASET_DIR` picks the dataset (default `datasets/hlgd`).
  - `drawing.test.js`: no group outline covers a record of another group.
  - `deck.test.js`: template readiness, the slide content and the rules for
    the materials.
  - `words.test.js`: the wording that depends on the dataset.

## How it fits together

```
selection.json ─► check.py ─► sweep.py ─► demo.json ─┬─► build_playground.py ─► out/playground.html
  (picks, roles,   (profile)  (real pipeline, (validated │    + playground_template.html
   wording)                    build checks)  by demo_   └─► build_deck.js ─► out/deck.pptx ─► out/deck.pdf
                                              schema.py)
```

- `selection.py` checks the format of `selection.json`. `check.py` checks the
  profile: 15 records, event sizes 3, 3, 3, 2, 2, 1, 1, the roles and the
  title lengths.
- `source.py` reads the picks from the source: the HLGD tuning database or
  the copy of production. `seed.py` (HLGD) and `seed_db.py` (postgres) seed
  the database that `sweep.py` runs on.
- `layout.py` places the records. Each event is a column at the centre of its
  records on an MDS map of the embeddings. Within a column, the order keeps
  each preset's groups contiguous. To lay out `demo.json` again without the
  database, run `uv run python layout.py datasets/hlgd/demo.json` from
  `explainer/`.
- `geometry.js` holds the map units, group outlines and mistake detection.
  `words.js` builds the wording that depends on the dataset (nouns, the
  source line, the compare labels). The playground inlines both and the deck
  requires both, so both say and draw the same.
- `strip.py` is a Python copy of the Go company-name stripper and of
  `buildInput`. Sweep check 5 compares its output with the stored
  `content_hash`, so drift in `ingest/internal/embed` stops the build.

## Applying a company template

The deck uses named layouts: Title Slide, Title and Content, Content with
Picture, Section Header, Two Mistakes and Comparison. All text sits in
placeholders, except labels inside the pictures (shapes named `graph:*`).
Colours are theme slots: events use accent 1–6 and background 2, and the only
fixed colours are the red and amber that mark mistakes. A new theme or template
therefore recolours and re-fonts the deck. The pictures keep their positions.
