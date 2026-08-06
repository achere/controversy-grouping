# Pipeline Run Stats — Design

**Date:** 2026-08-06
**Status:** Approved (POC)

## 1. Problem

Each daily run picks specific config values — `SIM_THRESHOLD`, `KNN_K`,
`EMBED_DIMENSIONS` (Go, `ingest`), `LEIDEN_RESOLUTION`, `LEIDEN_SEED` (Python,
`cluster.py`) — but nothing persists which values a given run actually used, or
when it ran. There's also no way to tell, for a given controversy, which run
last computed its `cluster_id`: `controversy_clusters` is truncated at the
start of every `cluster.py` run, so only the current run's assignments ever
exist in the database.

This adds:

- A `pipeline_runs` table recording one row per run: config inputs, a
  human-readable progress `stage`, and outcome counts.
- A `run_id` column on `controversies`, set alongside `cluster_id` on each
  swap, so every controversy can be joined back to the config that produced
  its current cluster.

Only the **latest** run per controversy is tracked (not full history — see
§6). `controversy_clusters` keeps its existing truncate-per-run behavior.

## 2. Schema

```sql
CREATE TABLE IF NOT EXISTS pipeline_runs (
    run_id            BIGINT PRIMARY KEY,
    started_at        timestamptz NOT NULL DEFAULT now(),
    stage             TEXT NOT NULL DEFAULT 'EMBEDDING'
                          CHECK (stage IN ('EMBEDDING', 'GRAPH', 'CLUSTERING', 'COMPLETE')),
    embed_dimensions  INT,
    knn_k             INT,
    sim_threshold     REAL,
    leiden_resolution REAL,
    leiden_seed       INT,
    clusters_count    INT,
    groups_count      INT,
    completed_at      timestamptz
);

ALTER TABLE controversies ADD COLUMN IF NOT EXISTS run_id BIGINT;
```

`stage` is a plain `TEXT` + `CHECK`, not a Postgres `ENUM` type. This table is
newly created, so `CREATE TABLE IF NOT EXISTS` alone keeps `schema.sql`
idempotent across repeated `ApplySchema` calls; a real `CREATE TYPE` would need
a `DO $$ ... EXCEPTION WHEN duplicate_object` guard to get the same idempotency,
which is more machinery than this needs.

`stage` doubles as both a progress indicator and the handoff signal between the
Go and Python halves of the pipeline (see §4): a run stuck at `EMBEDDING` or
`GRAPH` died in the Go stage; stuck at `CLUSTERING`, it died in Python.

## 3. Go side (`ingest`)

New queries in `query.sql`:

```sql
-- name: StartRun :exec
INSERT INTO pipeline_runs (run_id, embed_dimensions, knn_k, sim_threshold)
VALUES ($1, $2, $3, $4);

-- name: UpdateRunStage :exec
UPDATE pipeline_runs SET stage = $2 WHERE run_id = $1;
```

`main.go`, right after `ApplySchema` and before dispatching to any stage
(skipped only for `-stage=schema`):

```go
runID := time.Now().Unix()
q := gen.New(pool)
if err := q.StartRun(ctx, gen.StartRunParams{
    RunID:           runID,
    EmbedDimensions: int32(cfg.EmbedDimensions),
    KnnK:            int32(cfg.KNNK),
    SimThreshold:    float32(cfg.SimThreshold),
}); err != nil {
    log.Fatalf("start run: %v", err)
}
log.Printf("run %d started", runID)
```

The row starts at `stage = 'EMBEDDING'` (column default). Right before the
graph stage runs:

```go
if *stage == "all" || *stage == "graph" {
    if err := q.UpdateRunStage(ctx, gen.UpdateRunStageParams{RunID: runID, Stage: "GRAPH"}); err != nil {
        log.Fatalf("update run stage: %v", err)
    }
    if err := graph.RunGraph(ctx, pool, cfg); err != nil {
        log.Fatalf("graph: %v", err)
    }
}
```

`run_id` is unix-seconds, matching the style already used for
`controversy_clusters.run_id` (previously generated in `cluster.py` as
`int(time.time())`).

Partial manual runs (`-stage=embed` or `-stage=graph` alone) still get a row —
`leiden_*` and outcome columns simply stay `NULL` since Python never claims
them.

## 4. Python side (`cluster.py`)

### Claiming the run

Python claims the row Go left at `stage = 'GRAPH'`. The CronJob's
`concurrencyPolicy: Forbid` guarantees at most one run in flight, so "most
recent `GRAPH` row" is unambiguous.

This claim (`SELECT` + `UPDATE ... stage = 'CLUSTERING'`) **must commit
immediately**, on its own connection/transaction, separate from the big
transaction that does the actual clustering work:

```python
def claim_run(dsn):
    with psycopg.connect(dsn, autocommit=True) as conn:
        row = conn.execute(
            "SELECT run_id FROM pipeline_runs WHERE stage = 'GRAPH' "
            "ORDER BY started_at DESC LIMIT 1").fetchone()
        if row:
            run_id = row[0]
            conn.execute(
                "UPDATE pipeline_runs SET stage = 'CLUSTERING' WHERE run_id = %s",
                (run_id,))
            return run_id
        # standalone run (no ingest run to claim) — skip straight to CLUSTERING
        run_id = int(time.time())
        conn.execute(
            "INSERT INTO pipeline_runs (run_id, stage) VALUES (%s, 'CLUSTERING')",
            (run_id,))
        return run_id
```

**Why this can't live inside the big transaction:** the big transaction (below)
doesn't commit until the very end, after looping over all ~24k groups. If the
`'CLUSTERING'` update were part of it, no other session could ever observe that
stage while the run is in progress — it would stay invisible until commit,
defeating the purpose of a live progress marker. And if the process crashed
mid-run, that update would roll back too, leaving the row at `'GRAPH'` —
indistinguishable from *unclaimed* rather than *died during clustering*.
Committing the claim separately and immediately fixes both problems.

### Recording the outcome

The existing single big transaction (`TRUNCATE controversy_clusters`, per-group
inserts, reset, swap, final `commit()`) is unchanged in shape — this just adds
one more `UPDATE` to it, and adds `run_id` to the two existing
`controversies`-wide statements. A single-transaction update over ~207k rows is
routine for Postgres (seconds); this isn't new load, `cluster_id` alone already
does this today.

```python
conn.execute("UPDATE controversies SET cluster_id = NULL, run_id = NULL")
conn.execute(
    "UPDATE controversies c SET cluster_id = cc.cluster_id, run_id = cc.run_id "
    "FROM controversy_clusters cc "
    "WHERE cc.controversy_id = c.id AND cc.run_id = %s", (run_id,))

conn.execute(
    "UPDATE pipeline_runs SET stage = 'COMPLETE', completed_at = now(), "
    "leiden_resolution = %s, leiden_seed = %s, clusters_count = %s, groups_count = %s "
    "WHERE run_id = %s",
    (resolution, seed, next_cluster_id, groups, run_id))

conn.commit()
```

`stage = 'COMPLETE'` only becomes visible once the swap is durable — that's
correct, since "complete" should mean the whole run's output, not just the
clustering computation, is live.

`next_cluster_id` and `groups` are already computed by the existing loop in
`cluster.py` (total clusters assigned, and number of `bg_rmpm_id` groups
processed) — no new computation needed, just persisted.

## 5. Error handling

No new failure machinery. A stage failure already calls `log.Fatalf` (Go) or
raises (Python) and stops the process — unchanged. The difference is that
failure now leaves a visible trail: the `pipeline_runs` row sits at whatever
`stage` it last reached instead of vanishing from logs once the pod is gone.
Nothing auto-retries or cleans up orphaned rows, consistent with the rest of
this POC.

## 6. Explicitly out of scope

- **Full run history per controversy.** `controversy_clusters` keeps its
  existing truncate-per-run behavior; only the latest run is tracked via
  `controversies.run_id`. Retaining every run's assignment permanently would
  grow unbounded (~207k rows/day) and isn't needed for this ask.
- **Orphaned-row cleanup.** Runs that die mid-pipeline leave a permanently
  incomplete `pipeline_runs` row (not `'COMPLETE'`). No retention/cleanup job.
- **Automated tests** — this project has none by design (§13 of the main
  design doc). Verification is manual, via `psql`.

## 7. Validation

Run `ingest -stage=all` then `cluster.py` end-to-end (the fake-embed server is
fine for a structural check), then:

```sql
SELECT run_id, stage, started_at, completed_at,
       embed_dimensions, knn_k, sim_threshold,
       leiden_resolution, leiden_seed, clusters_count, groups_count
FROM pipeline_runs ORDER BY started_at DESC LIMIT 1;
```

Confirm it ends at `stage = 'COMPLETE'` with every column populated and sane
counts. Then:

```sql
SELECT count(*) FROM controversies WHERE run_id IS NULL AND cluster_id IS NOT NULL;
```

Should be zero — no controversy has a `cluster_id` without a matching
`run_id`.
