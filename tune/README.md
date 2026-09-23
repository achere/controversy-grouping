# Parameter-tuning harness

Runs the pipeline repeatedly over **one business group** that a person has
grouped by hand. It scores each run against that curated grouping and lets a
headless LLM (`claude` or `pi`) propose the next parameters. The goal is the
**most merging the pipeline can do without putting together controversies the
curator kept apart**. A predicted cluster that is *greedier* than the curated
grouping is a failure. One that is *less* greedy is acceptable but lowers recall.

Design: [`docs/superpowers/specs/2026-09-23-param-tuning-harness-design.md`](../docs/superpowers/specs/2026-09-23-param-tuning-harness-design.md)

```
params/NNNN.json ──► harness.py ──► ingest -stage=graph + cluster.py (tuning DB)
                         │                 │
                         │            score.py ──► runs/NNNN/metrics.json
                         ▼
                   evaluate.sh runs/NNNN   (background)
                     build_prompt.py | $LLM | apply_response.py
                         │
                         └──► params/NNNN+1.json  or  STOP
```

Everything goes through the **session directory**. You can drop a params
file or a `STOP` in by hand at any time.

## 1. Prepare a tuning database

The harness clears `cluster_id` and empties `analyses_controversies` before
every run, so it only ever runs against a **dedicated** database that
`prepare.sh` has built. It refuses any database that lacks a `tuning_marker`
row for your business group, or that holds other business groups.

```bash
psql "$DATABASE_URL" -c 'CREATE DATABASE controversies_tuning'

SOURCE_DATABASE_URL=postgres://…/controversies \
TUNING_DATABASE_URL=postgres://…/controversies_tuning \
BG_RMPM_ID=1234 \
EMBED_API_BASE_URL=https://… EMBED_API_KEY=… \
tune/prepare.sh
```

`prepare.sh` copies that business group's controversies, writes the marker and
embeds. It never writes to the source. Embedding is incremental, so re-running
it after the source changes is cheap. Use the **real** embedder: scores
against the fake dev embedder mean nothing.

## 2. Set up a session

```
tuning/<session>/           # /tuning/ is git-ignored
  config.json
  curated.csv
  params/0001.json
```

**`curated.csv`**: every controversy of the business group, exactly once.
A standalone gets a label that no other row shares. An Excel export (with a BOM)
is fine.

```csv
controversy_id,curated_group
101,oil-spill-2024
102,oil-spill-2024
103,ceo-bonus
```

**`config.json`**:

```json
{
  "curated_csv": "curated.csv",
  "bg_rmpm_id": 1234,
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
    "env": {"LLM": "tune/llm/claude.sh", "MODEL": "sonnet"},
    "timeout_s": 600
  }
}
```

- `max_over_merged_pairs`: how many over-merged pairs a run may have and
  still count as *feasible*. `0` means "never greedier than the curator".
- `bounds`: the only knobs the LLM may change. Any env var the pipeline reads
  can be added here.
- `fixed`: set on every run and never tuned. The seed stays fixed so the search
  can't pick a lucky seed.
- `evaluator.env.LLM`: `tune/llm/claude.sh` (needs `MODEL`) or
  `tune/llm/pi.sh` (needs `PROVIDER` and `MODEL`, e.g. `"PROVIDER": "mlx"`).

**`params/0001.json`**: start **conservative**, so the search begins with no
wrong merges and loosens from there:

```json
{"SIM_THRESHOLD": 0.85, "rationale": "conservative seed"}
```

## 3. Run

```bash
TUNING_DATABASE_URL=postgres://…/controversies_tuning \
uv run --project tune python tune/harness.py tuning/<session>
```

The harness watches `params/` every 2 s. It stops when any of these happens:

- a `STOP` file appears (written by the LLM, by you, or by the harness)
- `max_runs` runs have completed
- the best feasible recall hasn't improved by more than `epsilon` in `patience`
  runs (counting starts at the first feasible run)
- the evaluator fails twice on the same run

**Steering by hand:** write `params/NNNN.json` (the next number) to try a set
yourself; it is validated like an LLM proposal. Write `STOP` to end the session.

**One harness per session:** a lock file (`<session>/.lock`) refuses a second
harness on the same session. Ctrl-C or SIGTERM also stops the background evaluator.

**Resuming:** re-run the same command. Runs with a `metrics.json` or
`failed.txt` are skipped. If the latest run has no successor, the evaluator is
started again. To continue after a `STOP`, delete it (and raise `max_runs` if
you hit the budget).

## 4. Results

- `best.json`: the feasible run with the highest recall (ties go to fewer
  over-merged pairs, then the earlier run), plus the stop reason.
- `report.md`: winner, run history, **points of contention for the curator**
  (disagreements where the LLM judged `curator_missed`, `correctly_split` or
  `ambiguous`), **known pipeline weaknesses** (`unrelated`, `should_merge`)
  and an LLM-written "Themes" section.
- `reviews.jsonl`: one LLM verdict per disagreement, recorded once per session.
  Over-merges are keyed per pair of curated groups (`over:gA|gB`); splits are
  keyed per curated group (`split:g`). Verdicts never change the score.
- `runs/NNNN/`: `metrics.json`, `clusters.csv`, `pipeline.log`,
  `evaluator.log`, and `failed.txt` / `evaluator_error.txt` when something went wrong.

## 5. Checking the LLM backends

Both backends are isolated from your CLAUDE.md, hooks, skills, plugins and MCP
servers. They have no tools and run from an empty temp directory. Each should
print exactly the JSON:

```bash
echo 'Reply only with {"ok":1}' | MODEL=sonnet tune/llm/claude.sh
echo 'Reply only with {"ok":1}' | PROVIDER=mlx MODEL=mlx-community/GLM-4.7-Flash-4bit tune/llm/pi.sh
```

## 6. Tests

```bash
cd tune && uv run python -m unittest -v     # unit + loop tests; no DB, no LLM
```

End-to-end against compose Postgres, the fake embedder and a deterministic stub
evaluator:

```bash
DATABASE_URL=postgres://postgres:postgres@localhost:5432/controversies \
TUNING_DATABASE_URL=postgres://postgres:postgres@localhost:5432/controversies_tuning \
scripts/run_tuning_e2e.sh                   # wipes DATABASE_URL; DEV ONLY
```
