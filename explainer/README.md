# Business explainer

A short deck and a live playground that explain the grouping pipeline to
leadership: how the model, the similarity links and Leiden produce groups, what
the two knobs do, and the decision we need (is a wrong merge or a missed
duplicate less bad?). Both are built from 15 public HLGD headlines about
Facebook.

Design: [`docs/superpowers/specs/2026-12-02-business-explainer-design.md`](../docs/superpowers/specs/2026-12-02-business-explainer-design.md)

## Outputs

| File | What it is |
|---|---|
| `out/deck.pptx` | 8 slides with speaker notes, plain and ready for a company template |
| `out/deck.pdf` | The same deck as PDF (LibreOffice export) |
| `out/playground.html` | One self-contained page; works offline. Keys 1, 2, 3 pick Strict, Balanced, Loose |

## Build

Toolchain used: uv 0.13 (Python 3.12), Node 26, LibreOffice (for the PDF).
Run from the repo root.

```sh
explainer/build.sh render
```

`render` reads the committed `data/demo.json`, so it needs no database and no
API. On its first run it installs pptxgenjs into `explainer/node_modules`
(`npm ci`). It ends with `node --test`, so a deck that breaks the template rules
(fixed colours, text outside placeholders, missing notes) fails the build. Set
`SOFFICE` if LibreOffice is not in `/Applications`.

### Rebuilding the data

`data/demo.json` comes from the real pipeline: the Go embed and graph stages
and `cluster/cluster.py`, through `tune/prepare.sh` and `tune/pipeline.py`. To
rebuild it you also need Go, Podman and FreeLLMAPI on
`http://127.0.0.1:3001/v1`, with its key in the login Keychain.

```sh
podman machine start
podman compose up -d
explainer/build.sh pool
explainer/build.sh sweep
explainer/build.sh render
```

- `pool` seeds all 109 Facebook headlines of HLGD timeline 8, embeds them and
  prints how similar each event's headlines are. Use it to choose headlines.
- `sweep` reseeds with the 15 in `selection.json`, runs the graph and cluster
  stages over a 12 × 12 grid of the two knobs, and writes `data/demo.json`.
  It refuses to write it if a build check fails (spec §11). The fix for a
  failed check is a different selection or more `STEPS`, never a hand edit.
- If `podman compose up` fails with `docker-credential-desktop executable not
  found`, run `podman pull docker.io/pgvector/pgvector:pg16` first.
- Database URLs default to `postgres://postgres:postgres@localhost:5432`
  (override with `EXPLAINER_PG`). The databases are `explainer_source` and
  `controversies_explainer`.

**Embedding model.** Production uses `text-embedding-3-large`. It is not
available here, so the build embeds with `gemini-embedding-001` (1,536
dimensions) through FreeLLMAPI. The deck and the playground must not name the
stand-in model or show knob values: its similarity scale differs from
production's. `deck.test.js` checks both. The free tier allows about 100 inputs
a minute. After a 429, run the same stage again later: embedding is
incremental, so it fills in only what is missing.

## Tests

```sh
cd explainer
uv run python -m unittest
node --test
```

The Python tests need no database. The Node tests check the built files, so run
`build.sh render` first:
- `drawing.test.js`: no group outline covers a headline of another group.
- `deck.test.js`: template readiness and the rules for the materials.

## How it fits together

```
selection.json ─► sweep.py ─► data/demo.json ─┬─► build_playground.py ─► out/playground.html
  (15 headlines,   (real pipeline,  (validated  │    + playground_template.html
   events, pairs)   build checks)   by demo_    └─► build_deck.js ─► out/deck.pptx ─► out/deck.pdf
                                    schema.py)
```

- `layout.py` places the headlines. Each event is a column at the centre of its
  headlines on an MDS map of the embeddings. Within a column, the order keeps
  each preset's groups contiguous. To lay out `demo.json` again without the
  database, run `uv run python layout.py data/demo.json` from `explainer/`.
- `geometry.js` holds the map units, group outlines and mistake detection. The
  playground inlines it and the deck requires it, so both draw the same way.
- `strip.py` is a Python copy of the Go company-name stripper. Sweep check 5
  compares its output with the stored `content_hash`, so drift in
  `ingest/internal/embed` stops the build.

## Applying a company template

The deck uses named layouts: Title Slide, Title and Content, Content with
Picture, Section Header, Two Mistakes and Comparison. All text sits in
placeholders, except labels inside the pictures (shapes named `graph:*`).
Colours are theme slots: events use accent 1–6 and background 2, and the only
fixed colours are the red and amber that mark mistakes. A new theme or template
therefore recolours and re-fonts the deck. The pictures keep their positions.
