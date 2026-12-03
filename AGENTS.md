# controversy-grouping

Groups duplicate controversy records within each business group:

- `ingest/` (Go): embeds each record through an OpenAI-compatible API, with the
  company name stripped first, then builds an exact within-group k-NN
  similarity graph (`SIM_THRESHOLD`, `KNN_K`).
- `cluster/cluster.py` (Python): Leiden CPM over that graph
  (`LEIDEN_RESOLUTION`, `LEIDEN_SEED`).
- `tune/`: harness that tunes the knobs against one hand-curated business
  group. See `tune/README.md`.
- `explainer/`: deck and playground for the business, built from a dataset
  in `explainer/datasets/<name>/`: the committed HLGD headlines, or real
  controversies that an LLM picks with `explainer/PICKING.md`. See
  `explainer/README.md`.

## Build and test

Run from the repo root. The Go dependencies are vendored.

```sh
(cd ingest && go test ./...)
(cd cluster && uv run python -m unittest)
(cd tune && uv run python -m unittest)
(cd explainer && uv run python -m unittest)
explainer/build.sh render
```

`render` ends with the explainer's `node --test` checks. For local Postgres
(pgvector pg16), run `podman compose up -d`.

## Docs

- Designs: `docs/superpowers/specs/`
- Plans: `docs/superpowers/plans/`
- Parked ideas: `docs/future-work/`

## Caveats

- `tune/` clears cluster ids before each run. It runs only against a database
  that `tune/prepare.sh` or `explainer/seed_db.py` built, which holds a
  `tuning_marker` row. `tuning_db._check` also refuses when a pipeline table
  resolves outside `current_schema()`: an explainer scratch schema relies on
  that guard to keep the reset off the copy of production.
- The embed `content_hash` covers `inputVersion` in
  `ingest/internal/embed/runner.go`, the model, the dimensions and the
  stripped text. `explainer/strip.py` copies the Go stripper. Sweep check 5
  fails if the two drift apart.
- The explainer materials must not name the stand-in embedding model (Gemini
  through FreeLLMAPI) or show knob values. Every number in them comes from
  `explainer/datasets/<name>/demo.json`. `explainer/deck.test.js` checks this.
- Real explainer datasets stay out of git (`.gitignore` keeps only
  `explainer/datasets/hlgd/`). Do not commit or publish them.
