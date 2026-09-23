# Parameter-Tuning Harness — Design

**Date:** 2026-09-23
**Status:** Approved

## 1. Problem

The pipeline's clustering behaviour is governed by a handful of knobs
(`KNN_K`, `SIM_THRESHOLD`, `LEIDEN_RESOLUTION`) whose defaults were picked by
eye ("Tune against real data" — `cluster/cluster.py`). We now have a
**user-curated file for one business group**: every controversy in that
`bg_rmpm_id`, each labelled with the group a human put it in (standalones get
their own label).

We want a harness that runs the pipeline repeatedly, tweaking parameters, and
scores each result against the curated grouping, to find the **most merging
the pipeline can do without coupling controversies the curator kept apart**.

### The asymmetry

- **Over-merging is a failure.** A predicted cluster must not be *greedier*
  than the curated grouping — it must not put together controversies the
  curator separated.
- **Under-merging is acceptable.** Splitting a curated group into several
  predicted clusters costs effectiveness but is not a violation.

In clustering terms: **maximise pairwise recall subject to pairwise precision
≈ 1.0** (§4).

### Requirements from the brief

- Loop: initial params → pipeline run → result → evaluator → next params →
  … until the goal is reached.
- The evaluator is **not inline**: a separate script invoking a headless LLM
  CLI. Two backends ship — **`claude`** and **`pi`** — and the harness itself
  is backend-agnostic.
- The harness **watches a parameter store** and starts a run as soon as a new
  parameter set appears.
- The score is **deterministic**; the LLM proposes the next parameters.
- The LLM additionally **reviews disagreements** with the curated grouping and
  records verdicts. Verdicts never change the score; at the end they are
  summarised into **points of contention** to raise with the curator.

## 2. Architecture

```
tuning/<session>/
  config.json              # §3
  params/0001.json         # seed (human); later files written by the evaluator
  params/0002.json …
  runs/0001/
    clusters.csv           # controversy_id,cluster_id exported after the run
    metrics.json           # deterministic score + disagreement items (§4)
    pipeline.log           # stdout/stderr of the pipeline stages
    failed.txt             # only if a pipeline stage failed
    evaluator.log          # stdout/stderr of the evaluator
    evaluator_error.txt    # only if the evaluator's output was rejected
  reviews.jsonl            # session-wide LLM verdicts, one per disagreement key (§5)
  STOP                     # presence ends the loop; content = reason
  best.json                # written on stop (§6.4)
  report.md                # written on stop by summarize (§7)
```

The **session directory is the whole interface**. The harness only ever reads
`params/`, `STOP` and `config.json`, and writes `runs/`, `best.json` and
`STOP` (its own stop rules, §6.3); `summarize.py` writes `report.md`. The evaluator only reads the session and writes
`params/NNNN+1.json`, `reviews.jsonl` entries or `STOP`. A human can drop a
params file or a `STOP` in at any time. The directory is diffable and makes
crash recovery trivial (§6.1).

### Units

| Unit | Job | Input → output |
|---|---|---|
| `tune/prepare.sh` | One-time (re-runnable) tuning-DB setup + embedding for the BG | source DB + bg id → tuning DB |
| `tune/score.py` | Pure deterministic scorer | `clusters.csv` + curated CSV → `metrics.json` |
| `tune/harness.py` | Watch `params/`, run pipeline, score, spawn evaluator, enforce stop rules | session dir → `runs/NNNN/*`, `best.json` |
| `tune/evaluate.sh` | The evaluator: `build_prompt` → `$LLM` → `apply_response` | run dir → `reviews.jsonl`, next params / `STOP` |
| `tune/evaluator/build_prompt.py` | Build the LLM prompt for a run | run dir + session → prompt on stdout |
| `tune/evaluator/apply_response.py` | Validate the LLM reply and apply it | reply on stdin → `reviews.jsonl`, next params / `STOP` |
| `tune/llm/claude.sh` | LLM backend: headless `claude -p`, no tools | prompt on stdin → reply on stdout |
| `tune/llm/pi.sh` | LLM backend: headless `pi -p`, no tools | prompt on stdin → reply on stdout |
| `tune/summarize.py` | Turn `reviews.jsonl` + run history into `report.md` (prose via `$LLM`) | session dir → `report.md` |

> **As built:** `build_prompt.py` and `apply_response.py` live flat in `tune/`
> (not `tune/evaluator/`) so they import `session`/`score` without path hacks.

`tune/` is a new top-level directory with its own `pyproject.toml` / `uv.lock`
(matching `cluster/`). It invokes the existing `ingest` binary and
`cluster/cluster.py` as subprocesses and does not import from them.

## 3. Configuration

### Session config — `config.json`

```json
{
  "curated_csv": "path/to/curated.csv",
  "bg_rmpm_id": 1234,
  "tuning_database_url_env": "TUNING_DATABASE_URL",
  "max_over_merged_pairs": 0,
  "objective": {"epsilon": 0.005, "patience": 5},
  "max_runs": 40,
  "bounds": {
    "KNN_K":             {"type": "int",   "min": 5,   "max": 100},
    "SIM_THRESHOLD":     {"type": "float", "min": 0.3, "max": 0.95},
    "LEIDEN_RESOLUTION": {"type": "float", "min": 0.1, "max": 0.95}
  },
  "fixed": {"LEIDEN_SEED": 42},
  "review_cap": 20,
  "evaluator": {
    "cmd": ["tune/evaluate.sh"],
    "env": {"LLM": "tune/llm/pi.sh", "PROVIDER": "anthropic", "MODEL": "claude-sonnet-5"},
    "timeout_s": 600
  }
}
```

- `max_over_merged_pairs` (**N**) — feasibility tolerance (§4). Default **0**,
  i.e. strict "never greedier".
- `bounds` — the only keys the evaluator may set, and their ranges. The set of
  tunable knobs is exactly `bounds`' keys; adding a knob that the pipeline
  already reads from env is a config change, not a code change.
- `fixed` — env vars set on every run that the evaluator may **not** change.
  `LEIDEN_SEED` lives here, pinned to the production default: a tunable seed
  would let the search find a lucky seed that inflates recall on this one BG
  and doesn't carry over to the daily run.
- `evaluator.cmd` / `evaluator.env` — the harness runs `cmd + [run_dir]` with
  `env` merged into its environment. Switching LLM backend = changing `LLM`
  (`tune/llm/claude.sh` or `tune/llm/pi.sh`); replacing the evaluator
  wholesale (e.g. the test stub, §8) = changing `cmd`.

### Curated CSV

`controversy_id,curated_group` with a header. Every controversy of the BG
appears exactly once (a standalone has a label no other row shares).
`score.py` rejects the file if it has duplicate ids.

### Params file — `params/NNNN.json`

```json
{"KNN_K": 25, "SIM_THRESHOLD": 0.62, "LEIDEN_RESOLUTION": 0.45,
 "rationale": "precision held at 0.62; push resolution"}
```

UPPER_CASE keys are passed to the pipeline as environment variables and must be
in `bounds` (a key in `fixed` is rejected); any other key (e.g. `rationale`, `proposed_by`) is metadata. Keys
omitted fall back to the pipeline's own defaults. `NNNN` is zero-padded and
strictly increasing; the harness processes files in numeric order.

**Seed params should be conservative** — e.g. a high `SIM_THRESHOLD` (≈0.85)
— so the search starts inside the feasible region and relaxes toward more
merging, rather than starting over-merged and hunting for feasibility.

## 4. Scoring — `score.py`

Inputs: `clusters.csv` (`controversy_id,cluster_id`) and the curated CSV.

**Pairs.** A pair is *predicted* if both controversies share a `cluster_id`,
*curated* if both share a `curated_group`.

| metric | definition |
|---|---|
| `precision` | \|predicted ∩ curated\| / \|predicted\| — 1.0 when nothing was merged |
| `recall` | \|predicted ∩ curated\| / \|curated\| — 1.0 when the curated set has no pairs |
| `over_merged_pairs` | \|predicted \ curated\| |
| `feasible` | `over_merged_pairs ≤ N` |
| `unassigned` | curated ids with no row or NULL `cluster_id` in `clusters.csv`; scored as standalones |
| `unknown` | ids in `clusters.csv` absent from the curated CSV (should be 0; reported, excluded from scoring) |
| `predicted_clusters`, `curated_groups` | counts, incl. standalones |

Pair counts are computed from the contingency table (Σ C(n,2) per cell / row /
column), not by enumerating pairs, so the scorer is O(n).

**Disagreement items**, each with a stable `key`:

- **`over_merge`** — one item per **pair of curated groups** (gA, gB) that
  share at least one predicted cluster. `key = "over:gA|gB"` (sorted). Carries
  the member ids of each side that were co-clustered and its `pairs`
  (|A-side| × |B-side| summed over the predicted clusters they share). A
  predicted cluster gluing three curated groups yields three items. Keying by
  pair keeps keys stable when a blob grows or shrinks between runs, and makes
  each verdict a yes/no question the curator can answer ("do gA and gB belong
  together?").
- **`split`** — a curated group spread across > 1 predicted cluster.
  `key = "split:" + curated_group`. Carries member ids per predicted cluster
  and `pairs` (curated pairs it loses).

Keys depend only on curated labels, so the *same* real disagreement keeps the
same key across runs even though `cluster_id`s differ.

`metrics.json` = the metrics table + `items` sorted by `pairs` desc + the params
that produced it.

## 5. Evaluators

### Shared core

> **As built:** the harness writes `<session>/controversies.jsonl` (id, title,
> body) from the tuning DB once, at startup. `build_prompt.py` and
> `summarize.py` read that file and never connect to a database.

The LLM is text-in / JSON-out, **with no tools and no repo access**, so the two
backends differ only in CLI invocation.

**`build_prompt.py <run_dir>`** writes to stdout:

1. The goal: maximise recall subject to `over_merged_pairs ≤ N`; the bounds;
   remaining budget.
2. A compact history table of every completed run: params, precision, recall,
   over-merged pairs, feasible, failed.
3. This run's `metrics.json` summary.
4. **New disagreement items** — those whose key is not yet in `reviews.jsonl`,
   largest first, at most `review_cap` — each with the controversies' titles and
   bodies (body truncated to ~500 chars), fetched from the tuning DB.
5. A digest of existing verdicts (key, verdict, one-line reason) so the LLM can
   factor known contention into its next proposal.
6. The required response schema:

```json
{
  "reviews": [
    {"key": "over:g12|g40", "verdict": "unrelated", "reason": "…"}
  ],
  "next_params": {"KNN_K": 25, "SIM_THRESHOLD": 0.64, "LEIDEN_RESOLUTION": 0.45},
  "stop": false,
  "rationale": "…"
}
```

Verdict enums:

- `over_merge`: `unrelated` (pipeline wrong), `curator_missed` (they belong
  together), `ambiguous`.
- `split`: `should_merge` (pipeline too cautious), `correctly_split` (curator
  over-grouped), `ambiguous`.

**`apply_response.py <run_dir>`** reads the raw LLM reply on stdin and:

1. Extracts the JSON object (tolerates surrounding prose / a ```json fence).
2. Validates: `reviews[].key` must be one of this run's new items and the
   verdict must match its kind; `next_params` keys ⊆ `bounds`, types and ranges
   respected; exactly one of `next_params` non-null or `stop: true`;
   `next_params` (merged with `fixed` and pipeline defaults) must not repeat an
   already-run parameter set.
3. Appends each review to `reviews.jsonl` as
   `{key, kind, verdict, reason, first_seen_run, controversy_ids}`. A key already
   present is ignored (reviewed once per session).
4. Writes `params/NNNN+1.json` (with `rationale` and `proposed_by: <backend>`),
   **or** `STOP` with `"evaluator: <rationale>"`.
5. On any validation failure: writes the reply and the reason to
   `evaluator_error.txt`, exits non-zero, writes nothing else.

Writes to `params/` are atomic (write `.tmp`, then rename), so the harness
never reads a half-written file.

### `evaluate.sh <run_dir>`

`build_prompt.py "$1" | "$LLM" | apply_response.py "$1"` with `pipefail`, so a
backend failure is an evaluator failure (§6.5). `proposed_by` is the basename
of `$LLM` plus `$MODEL`.

### LLM backends — prompt on stdin, reply on stdout

- **`tune/llm/claude.sh`** — `claude -p --model "$MODEL" --output-format text
  --tools "" --safe-mode --strict-mcp-config --no-session-persistence
  --system-prompt "<short evaluator system prompt>"`, run from a fresh empty
  temp directory. `--tools ""` alone does not stop CLAUDE.md discovery, hooks,
  skills or plugins from injecting context; `--safe-mode` + the empty cwd do.
  (`--bare` is avoided: it skips keychain reads, which breaks OAuth logins.)
  Implementation must smoke-test isolation:
  `echo 'Reply only with {"ok":1}' | tune/llm/claude.sh` returns exactly that
  JSON; same for `pi.sh`.
- **`tune/llm/pi.sh`** — `pi -p --provider "$PROVIDER" --model "$MODEL"
  --no-tools --no-session --no-context-files --no-skills --no-extensions`.

Both read `MODEL` (and `PROVIDER` for pi) from the env the harness passes via
`evaluator.env`. A third backend is one more stdin→stdout script. Both the
evaluator and `summarize.py` call the backend through `$LLM`, so it is chosen
in exactly one place.

## 6. Harness — `harness.py`

`uv run tune/harness.py tuning/<session>`

### 6.1 Startup and resume

On start, find the lowest `params/NNNN.json` without `runs/NNNN/metrics.json`
(or `failed.txt`) and run it. If every params file has a run but the latest run
has no successor params and no `STOP`, re-spawn the evaluator for it. This is
the entire crash-recovery story.

### 6.2 One run

1. Validate the params file against `bounds` (a hand-dropped file gets the
   same checks the evaluator's does); an invalid file → `failed.txt`.
2. Reset (only after the pre-flight in §6.6 has passed): `UPDATE controversies SET cluster_id = NULL` and
   `TRUNCATE analyses_controversies` in the tuning DB, so no pinned cluster
   or previous run's ids leak into this one.
3. `ingest -stage=graph` with the params + `fixed` as env vars, then
   `uv run cluster/cluster.py` with the same env. `DATABASE_URL` for every
   subprocess is **overwritten** from `TUNING_DATABASE_URL` — never inherited
   from the shell. Output → `pipeline.log`.
4. Export `SELECT id, cluster_id FROM controversies WHERE bg_rmpm_id = $bg`
   → `clusters.csv`.
5. `score.py` → `metrics.json`.
6. Check stop rules (§6.3). If not stopping, spawn the evaluator in the
   background with `evaluator.timeout_s`.

Only one run executes at a time; the tuning DB is single-tenant.

### 6.3 Stop rules

Checked by the harness after every run and every poll, whatever the LLM says:

- `STOP` exists (evaluator, human, or the harness itself).
- `max_runs` runs completed (failed runs count).
- Best feasible recall has not improved by more than `epsilon` over the last
  `patience` runs. Patience only starts counting at the **first feasible run**;
  until then only `max_runs` bounds an infeasible search.

A params file that repeats an already-run parameter set (effective env: params
+ `fixed`) is not run. If the evaluator wrote it, `apply_response.py` would
already have rejected it (§5), so in practice this only catches a hand-dropped
duplicate, which gets `failed.txt` ("duplicate of run MMMM") without a pipeline
run.

### 6.4 Watching and finishing

Poll `params/` and `STOP` every 2 s (no filesystem-event dependency).

On stop, the harness writes `best.json`: the feasible run with the highest
recall, fewest over-merged pairs as tie-break, then the lowest run number; or
`{"best": null}` if no run was feasible. Then it runs `summarize.py` with
`evaluator.env`.

### 6.5 Failure handling

- **Pipeline stage non-zero exit** → `failed.txt` with the stderr tail. It
  counts against `max_runs`; the evaluator is still spawned and sees the
  failure in its history.
- **Evaluator non-zero exit or timeout** → retried once, with
  `EVALUATOR_RETRY_REASON` set to the first attempt's `evaluator_error.txt`
  (e.g. "that parameter set was already run as 0007"), which `build_prompt.py`
  includes in the prompt. A second failure → harness writes `STOP` with
  `"evaluator failed twice on run NNNN"`. Resume by dropping a params file and
  restarting the harness.

### 6.6 Database safety

The reset in §6.2 is destructive (clears `cluster_id`, truncates
`analyses_controversies`), so the harness refuses to start unless **both**:

- the tuning DB contains a `tuning_marker` table written by `prepare.sh`, whose
  single row's `bg_rmpm_id` equals `config.bg_rmpm_id`; and
- `SELECT DISTINCT bg_rmpm_id FROM controversies` returns exactly that one id.

`prepare.sh` itself refuses to run if `SOURCE_DATABASE_URL` equals
`TUNING_DATABASE_URL`, and never writes to the source.

## 7. Prepare and summarise

**`tune/prepare.sh`** (`SOURCE_DATABASE_URL`, `TUNING_DATABASE_URL`, `BG_RMPM_ID`,
`EMBED_*`): `ingest -stage=schema` on the tuning DB, copy that BG's
`controversies` rows from the source, create `tuning_marker(bg_rmpm_id)` with
that id, `ingest -stage=embed`. Embedding is
incremental by content hash (since 2026-09-23), so re-running `prepare.sh` is
cheap and idempotent; it never passes `-reembed`. The real embedder is
required — scores against the fake dev embedder are meaningless.

**`tune/summarize.py <session>`** (also runnable by hand) writes `report.md` with:

1. The winner (`best.json`) and a run-history table.
2. **Points of contention** for the curator — `curator_missed`,
   `correctly_split`, `ambiguous` verdicts, each with its controversies' titles,
   the LLM's reason and how many runs the disagreement appeared in, sorted by
   that count.
3. **Known pipeline weaknesses** — `unrelated` and `should_merge` verdicts,
   grouped by theme.

The deterministic parts (1, and the lists' raw data) are rendered by Python;
the LLM (via `$LLM`) only writes the thematic grouping and prose. If `$LLM` is
unset or the call fails, `report.md` is still written without the prose.

## 8. Testing

- **`score.py`** — unit tests on hand-built partitions: identical, pure split,
  pure over-merge, both, unassigned ids, unknown ids, duplicate curated ids
  rejected, key stability across relabelled `cluster_id`s, a three-group blob
  yielding three pair-keyed `over_merge` items.
- **`apply_response.py`** — malformed JSON, JSON inside prose/fence,
  out-of-bounds / unknown param keys, wrong verdict for kind, review for a key
  not in this run's new items, duplicate key ignored, atomic write.
- **Harness end-to-end** — against the dev compose DB and fake embedder, with a
  curated CSV derived from the dev fixture and a **stub evaluator** (a script
  that steps `SIM_THRESHOLD` deterministically and writes canned verdicts).
  Asserts resume after a kill, each stop rule, `best.json` selection, and
  that the §6.6 pre-flight refuses a DB without the marker or with a second BG. No
  LLM is involved in CI-style tests.

## 9. Explicitly out of scope

- Tuning `EMBED_DIMENSIONS` / `EMBED_MODEL` — needs a re-embed per run and a
  schema change (`vector(1536)`).
- Multiple Leiden seeds per parameter set (variance estimation); the seed is
  fixed (§3).
- Running parameter sets in parallel.
- Hold-out validation across business groups: the result is tuned for this one
  BG; generalising it is a later exercise with a second curated file.
- LLM verdicts affecting the score or feasibility.
