# Pipeline Run Stats Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Record one `pipeline_runs` row per pipeline run — its config (`SIM_THRESHOLD`, `KNN_K`, `EMBED_DIMENSIONS`, `LEIDEN_RESOLUTION`, `LEIDEN_SEED`), a live `stage` progress marker (`EMBEDDING` → `GRAPH` → `CLUSTERING` → `COMPLETE`), outcome counts, and the run date — and relate every controversy to the run that last computed its `cluster_id`.

**Architecture:** `ingest` (Go) inserts the `pipeline_runs` row at startup with its config, and bumps `stage` to `GRAPH` before the graph stage runs. `cluster.py` (Python) claims that row (bump to `CLUSTERING`, committed immediately on its own connection), runs Leiden as today, then — inside its existing single clustering transaction — writes `run_id` onto `controversies` alongside `cluster_id`, and marks the row `COMPLETE` with Leiden config and outcome counts.

**Tech Stack:** Go 1.26.5 (`controversy-grouping` module in `ingest/`), pgx v5, sqlc v1.31.1; Python (`uv`) `cluster.py` using `psycopg` directly (no sqlc); PostgreSQL 16 + pgvector (compose); Kubernetes CronJob (`concurrencyPolicy: Forbid`).

**Spec:** `docs/superpowers/specs/2026-08-06-pipeline-run-stats-design.md`

## Global Constraints

- **POC — NO automated tests** (project-wide decision, restated in the spec §6). Validation is **manual**, via `psql` against a real or seeded database. Do not add a test framework.
- **All Go DB access goes through sqlc-generated code** (`ingest/internal/db/gen`) — no hand-written SQL strings in Go except the embedded `schema.sql` bootstrap. Python (`cluster.py`) keeps using raw `psycopg` — sqlc is Go-only.
- **`sqlc generate` runs from `ingest/`** (that is where `sqlc.yaml` lives). Generated code lives in `ingest/internal/db/gen/` and is committed.
- **`embed_dimensions`, `knn_k`, `sim_threshold`, `leiden_resolution`, `leiden_seed`, `clusters_count`, `groups_count` on `pipeline_runs` are nullable columns** (Python's standalone fallback path can insert a row without the Go-side config columns). sqlc therefore generates these as `pgtype.Int4` / `pgtype.Float4`, not plain `int32`/`float32` — confirmed by actually running `sqlc generate` against the new schema (see Task 1). Go code must wrap values as `pgtype.Int4{Int32: ..., Valid: true}` / `pgtype.Float4{Float32: ..., Valid: true}`.
- **The `stage='CLUSTERING'` claim must commit on its own connection, separately from and before** the big clustering transaction in `cluster.py`. If it were part of that transaction (which doesn't commit until the very end), no other session could ever observe `CLUSTERING` while the run is in progress, and a mid-run crash would roll the marker back to `GRAPH` — indistinguishable from unclaimed. See spec §4.
- **Do all implementation on a feature branch**, never on `main`.
- **`run_id` is unix-seconds** (`time.Now().Unix()` in Go, `int(time.time())` in Python's fallback path) — matches the existing style already used for `controversy_clusters.run_id`.
- Bring up the DB + fake embedder before any pipeline run:
  ```bash
  podman machine start                 # if the Podman VM is not already running
  podman compose up -d db              # pgvector/pgvector:pg16 on :5432
  EMBED_DIMENSIONS=1536 python3 scripts/fake_embed_server.py &   # DEV-ONLY deterministic embeddings on :8080
  ```
  Shell env for every pipeline/validation step (export once per shell):
  ```bash
  export DATABASE_URL='postgres://postgres:postgres@localhost:5432/controversies?sslmode=disable'
  export EMBED_API_BASE_URL='http://localhost:8080'
  export EMBED_API_KEY='dummy'
  export EMBED_DIMENSIONS=1536
  ```

---

### Task 1: Schema + sqlc queries for `pipeline_runs`

Add the table, the `controversies.run_id` column, and the two Go-side queries (`StartRun`, `UpdateRunStage`). This is the foundation both later tasks build on — self-contained and independently verifiable via `sqlc generate` + a live schema apply, before any Go/Python call-site code changes.

**Files:**
- Modify: `ingest/internal/db/schema.sql`
- Modify: `ingest/internal/db/query.sql`
- Regenerate: `ingest/internal/db/gen/models.go`, `ingest/internal/db/gen/query.sql.go` (via `sqlc generate`)

**Interfaces:**
- Consumes: nothing new.
- Produces (for Task 2): `q.StartRun(ctx, gen.StartRunParams{RunID int64, EmbedDimensions pgtype.Int4, KnnK pgtype.Int4, SimThreshold pgtype.Float4}) error` and `q.UpdateRunStage(ctx, gen.UpdateRunStageParams{RunID int64, Stage string}) error`.

- [ ] **Step 1: Add `pipeline_runs` and `controversies.run_id` to `ingest/internal/db/schema.sql`**

Append immediately after the existing `controversy_clusters` table definition (which ends with `PRIMARY KEY (controversy_id, run_id)\n);`):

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

Both statements are idempotent (`CREATE TABLE IF NOT EXISTS`, `ADD COLUMN IF NOT EXISTS`), consistent with the rest of the file, which `ApplySchema` re-runs on every `ingest` startup.

- [ ] **Step 2: Add the two queries to `ingest/internal/db/query.sql`**

Append after the existing `-- name: CountEdges :one` block:

```sql
-- name: StartRun :exec
INSERT INTO pipeline_runs (run_id, embed_dimensions, knn_k, sim_threshold)
VALUES ($1, $2, $3, $4);

-- name: UpdateRunStage :exec
UPDATE pipeline_runs SET stage = $2 WHERE run_id = $1;
```

- [ ] **Step 3: Regenerate sqlc and verify the generated types**

```bash
cd ingest && sqlc generate && cd ..
```
Expected: no output, exit 0.

```bash
grep -n "StartRunParams\|UpdateRunStageParams\|type PipelineRun struct" -A6 ingest/internal/db/gen/*.go
```
Expected — these exact struct shapes (nullable config columns come out as `pgtype.Int4`/`pgtype.Float4`, not plain `int32`/`float32`, because the columns are nullable):

```go
type StartRunParams struct {
	RunID           int64
	EmbedDimensions pgtype.Int4
	KnnK            pgtype.Int4
	SimThreshold    pgtype.Float4
}

type UpdateRunStageParams struct {
	RunID int64
	Stage string
}

type PipelineRun struct {
	RunID            int64
	StartedAt        pgtype.Timestamptz
	Stage            string
	EmbedDimensions  pgtype.Int4
	KnnK             pgtype.Int4
	SimThreshold     pgtype.Float4
	LeidenResolution pgtype.Float4
	LeidenSeed       pgtype.Int4
	ClustersCount    pgtype.Int4
	GroupsCount      pgtype.Int4
	CompletedAt      pgtype.Timestamptz
}
```

If the actual output differs (e.g. a different sqlc version installed), use the generated names/types verbatim in Task 2 instead of the above — the codegen output is the source of truth.

- [ ] **Step 4: Build and vet**

```bash
cd ingest && go build ./... && go vet ./... && cd ..
```
Expected: both succeed with no output (nothing references the new queries yet, so this only checks the generated code itself compiles).

- [ ] **Step 5: Apply the schema to a live DB and verify structurally**

```bash
podman machine start
podman compose up -d db
cd ingest && go run ./cmd/ingest -stage=schema && cd ..
```
Expected: log line `schema applied`.

```bash
psql "$DATABASE_URL" -c "\d pipeline_runs"
psql "$DATABASE_URL" -c "\d controversies" | grep run_id
```
Expected: `pipeline_runs` lists all 11 columns from Step 1, with a check constraint on `stage`; `controversies` shows a `run_id | bigint |` row.

- [ ] **Step 6: Verify the `stage` CHECK constraint actually rejects bad values**

```bash
psql "$DATABASE_URL" -c "INSERT INTO pipeline_runs (run_id, stage) VALUES (999999, 'BOGUS');"
```
Expected: `ERROR: new row for relation "pipeline_runs" violates check constraint "pipeline_runs_stage_check"`. Then clean up the failed attempt's absence (the insert never committed, so nothing to delete) and confirm a valid insert works and defaults correctly:

```bash
psql "$DATABASE_URL" -c "INSERT INTO pipeline_runs (run_id) VALUES (999999); SELECT run_id, stage, completed_at FROM pipeline_runs WHERE run_id = 999999; DELETE FROM pipeline_runs WHERE run_id = 999999;"
```
Expected: `stage = EMBEDDING`, `completed_at` is `NULL`, then the cleanup `DELETE 1`.

- [ ] **Step 7: Commit**

```bash
git add ingest/internal/db/schema.sql ingest/internal/db/query.sql ingest/internal/db/gen/
git commit -m "feat: pipeline_runs table + controversies.run_id column"
```

---

### Task 2: Wire `ingest` to create and advance the run row

`main.go` creates the `pipeline_runs` row at startup (capturing Go-side config) and bumps `stage` to `GRAPH` right before the graph stage runs.

**Files:**
- Modify: `ingest/cmd/ingest/main.go`

**Interfaces:**
- Consumes: `q.StartRun`, `q.UpdateRunStage`, `gen.StartRunParams`, `gen.UpdateRunStageParams` (Task 1).
- Produces: nothing new for later tasks — `cluster.py` (Task 3) discovers the row via SQL (`stage = 'GRAPH'`), not via any Go interface.

- [ ] **Step 1: Replace `ingest/cmd/ingest/main.go`**

```go
package main

import (
	"context"
	"flag"
	"log"
	"os/signal"
	"syscall"
	"time"

	"github.com/jackc/pgx/v5/pgtype"

	"controversy-grouping/internal/config"
	"controversy-grouping/internal/db"
	"controversy-grouping/internal/db/gen"
	"controversy-grouping/internal/embed"
	"controversy-grouping/internal/graph"
)

func main() {
	stage := flag.String("stage", "all", "stage to run: all|schema|embed|graph")
	flag.Parse()

	cfg, err := config.Load()
	if err != nil {
		log.Fatalf("config: %v", err)
	}

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	pool, err := db.NewPool(ctx, cfg)
	if err != nil {
		log.Fatalf("db connect: %v", err)
	}
	defer pool.Close()

	if err := db.ApplySchema(ctx, pool); err != nil {
		log.Fatalf("apply schema: %v", err)
	}
	if *stage == "schema" {
		log.Println("schema applied")
		return
	}

	runID := time.Now().Unix()
	q := gen.New(pool)
	if err := q.StartRun(ctx, gen.StartRunParams{
		RunID:           runID,
		EmbedDimensions: pgtype.Int4{Int32: int32(cfg.EmbedDimensions), Valid: true},
		KnnK:            pgtype.Int4{Int32: int32(cfg.KNNK), Valid: true},
		SimThreshold:    pgtype.Float4{Float32: float32(cfg.SimThreshold), Valid: true},
	}); err != nil {
		log.Fatalf("start run: %v", err)
	}
	log.Printf("run %d started", runID)

	if *stage == "all" || *stage == "embed" {
		if err := embed.RunEmbedding(ctx, pool, cfg); err != nil {
			log.Fatalf("embedding: %v", err)
		}
	}
	if *stage == "all" || *stage == "graph" {
		if err := q.UpdateRunStage(ctx, gen.UpdateRunStageParams{RunID: runID, Stage: "GRAPH"}); err != nil {
			log.Fatalf("update run stage: %v", err)
		}
		if err := graph.RunGraph(ctx, pool, cfg); err != nil {
			log.Fatalf("graph: %v", err)
		}
	}
	log.Println("done")
}
```

This was verified to build and vet clean against the Task 1 generated code (`pgtype.Int4`/`pgtype.Float4` literals are exactly what `StartRunParams` expects).

- [ ] **Step 2: Build and vet**

```bash
cd ingest && go build ./... && go vet ./... && cd ..
```
Expected: both succeed with no output.

- [ ] **Step 3: Functional smoke test on `dev_seed` — confirm the row is created and advances to `GRAPH`**

```bash
podman compose up -d db
EMBED_DIMENSIONS=1536 python3 scripts/fake_embed_server.py &   # if not already running
cd ingest && go run ./cmd/ingest -stage=schema && cd ..
psql "$DATABASE_URL" -f ingest/internal/db/dev_seed.sql
cd ingest && go run ./cmd/ingest -stage=all && cd ..
```
Expected log lines, in order: `schema applied` is skipped (stage=all doesn't print it), then `run <unix-ts> started`, then the existing embed/graph completion logs, ending `done`.

```bash
psql "$DATABASE_URL" -c "SELECT stage, embed_dimensions, knn_k, sim_threshold, leiden_resolution, completed_at FROM pipeline_runs ORDER BY started_at DESC LIMIT 1;"
```
Expected exactly: `stage = GRAPH`, `embed_dimensions = 1536`, `knn_k = 25`, `sim_threshold = 0.6`, `leiden_resolution` is `NULL` (Python hasn't run yet), `completed_at` is `NULL`.

- [ ] **Step 4: Commit**

```bash
git add ingest/cmd/ingest/main.go
git commit -m "feat: ingest creates and advances the pipeline_runs row"
```

---

### Task 3: Wire `cluster.py` to claim, update, and relate controversies to the run

`cluster.py` claims the `GRAPH` row (or starts a standalone one), runs Leiden as today, and — inside the existing single clustering transaction — writes `run_id` onto `controversies` alongside `cluster_id`, then marks the row `COMPLETE` with Leiden config and outcome counts.

**Files:**
- Modify: `cluster/cluster.py`

**Interfaces:**
- Consumes: the `pipeline_runs` row Task 2 leaves at `stage = 'GRAPH'`.
- Produces: nothing consumed by later tasks — this is the last code task.

- [ ] **Step 1: Replace `cluster/cluster.py`**

```python
#!/usr/bin/env python3
"""Stage 3: per-business-group Leiden community detection.

Reads vertices (controversy_embeddings) and weighted edges (controversy_edges),
runs Leiden per bg_rmpm_id, assigns globally-unique cluster ids, and writes them
onto controversies.cluster_id via a staging table swapped in one transaction.
"""
import os
import time

import igraph as ig
import leidenalg as la
import psycopg


def claim_run(dsn):
    """Claim the pipeline_runs row `ingest` left at stage='GRAPH', or start a
    standalone row if none exists (e.g. cluster.py run without ingest first).

    Committed immediately on its own connection, separately from the big
    clustering transaction below: that transaction doesn't commit until the
    very end, so if this update were part of it, no other session could ever
    observe stage='CLUSTERING' while the run is in progress, and a mid-run
    crash would roll it back to 'GRAPH' — indistinguishable from unclaimed.
    """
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
        run_id = int(time.time())
        conn.execute(
            "INSERT INTO pipeline_runs (run_id, stage) VALUES (%s, 'CLUSTERING')",
            (run_id,))
        return run_id


def main():
    dsn = os.environ["DATABASE_URL"]
    # CPM resolution acts as a density/similarity threshold; keep it below the
    # typical edge weight (SIM_THRESHOLD .. 1.0). Tune against real data.
    resolution = float(os.environ.get("LEIDEN_RESOLUTION", "0.4"))
    seed = int(os.environ.get("LEIDEN_SEED", "42"))
    run_id = claim_run(dsn)

    next_cluster_id = 0
    groups = 0

    with psycopg.connect(dsn, autocommit=False) as conn:
        conn.execute("TRUNCATE controversy_clusters")

        bgs = [r[0] for r in conn.execute(
            "SELECT DISTINCT bg_rmpm_id FROM controversy_embeddings").fetchall()]

        for bg in bgs:
            groups += 1
            # NOTE: controversies with no embedding row (Stage-1 failures) are not
            # vertices here and will keep cluster_id NULL — a known POC limitation.
            vids = [r[0] for r in conn.execute(
                "SELECT controversy_id FROM controversy_embeddings WHERE bg_rmpm_id = %s",
                (bg,)).fetchall()]
            edges = conn.execute(
                "SELECT src_id, dst_id, weight FROM controversy_edges WHERE bg_rmpm_id = %s",
                (bg,)).fetchall()

            index = {v: i for i, v in enumerate(vids)}
            g = ig.Graph(n=len(vids))
            if edges:
                g.add_edges([(index[s], index[d]) for s, d, _ in edges])
                g.es["weight"] = [float(w) for _, _, w in edges]
                partition = la.find_partition(
                    g, la.CPMVertexPartition,
                    weights="weight", resolution_parameter=resolution, seed=seed)
            else:
                partition = la.find_partition(
                    g, la.CPMVertexPartition,
                    resolution_parameter=resolution, seed=seed)

            comm_to_cluster = {}
            rows = []
            for vi, comm in enumerate(partition.membership):
                if comm not in comm_to_cluster:
                    comm_to_cluster[comm] = next_cluster_id
                    next_cluster_id += 1
                rows.append((vids[vi], comm_to_cluster[comm], run_id))

            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO controversy_clusters (controversy_id, cluster_id, run_id) "
                    "VALUES (%s, %s, %s)", rows)

        # Reset all cluster_ids (and run_ids) to NULL before the swap so that
        # rows absent from this run (e.g. embedding failures) end up NULL
        # rather than keeping a stale id from a previous run that could
        # collide with a fresh cluster.
        conn.execute("UPDATE controversies SET cluster_id = NULL, run_id = NULL")

        # Atomic swap into the source table.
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

    print(f"run {run_id}: {next_cluster_id} clusters across {groups} groups")


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: Functional smoke test — full pipeline on `dev_seed`, asserting the complete run row and the controversy relation**

Continuing from Task 2's Step 3 state (schema applied, `dev_seed` loaded, `ingest -stage=all` already run and `pipeline_runs` at `stage = GRAPH`):

```bash
cd cluster && uv run python cluster.py && cd ..
```
Expected: prints `run <run_id>: 3 clusters across 2 groups` (5 controversies: rows 1-2 identical in bg 100, row 3 alone, rows 4-5 identical in bg 200 → 3 clusters, 2 groups), no error.

```bash
psql "$DATABASE_URL" -c "SELECT stage, leiden_resolution, leiden_seed, clusters_count, groups_count, completed_at IS NOT NULL AS completed FROM pipeline_runs ORDER BY started_at DESC LIMIT 1;"
```
Expected exactly: `stage = COMPLETE`, `leiden_resolution = 0.4`, `leiden_seed = 42`, `clusters_count = 3`, `groups_count = 2`, `completed = t`.

```bash
psql "$DATABASE_URL" -c "SELECT id, cluster_id, run_id FROM controversies ORDER BY id;"
```
Expected: all 5 rows share the same non-null `run_id` (matching the `pipeline_runs` row above); `cluster_id` equal for rows 1&2, equal for rows 4&5, distinct for row 3, and distinct across the three pairs/standalone.

```bash
psql "$DATABASE_URL" -c "SELECT count(*) FROM controversies WHERE run_id IS NULL AND cluster_id IS NOT NULL;"
```
Expected: `0` — no controversy has a `cluster_id` without a matching `run_id`.

- [ ] **Step 3: Re-run to confirm the claim logic picks up a fresh `ingest` run cleanly**

```bash
cd ingest && go run ./cmd/ingest -stage=all && cd ..
cd cluster && uv run python cluster.py && cd ..
psql "$DATABASE_URL" -c "SELECT run_id, stage FROM pipeline_runs ORDER BY started_at DESC LIMIT 2;"
```
Expected: two distinct `run_id`s, both `stage = COMPLETE`, the newer `started_at` strictly after the older — confirms `cluster.py` claimed the *new* `GRAPH` row (most recent), not the already-`COMPLETE` one from Step 2.

- [ ] **Step 4: Commit**

```bash
git add cluster/cluster.py
git commit -m "feat: cluster.py claims the run, records leiden stats, relates controversies to it"
```

---

### Task 4: Document the `pipeline_runs` inspection queries

Add a short section to the existing manual-verification README so the two validation queries from the spec are discoverable alongside the graph/cluster inspection queries, consistent with how this project documents manual checks.

**Files:**
- Modify: `scripts/README.md`

**Interfaces:**
- Consumes: nothing (documentation only).
- Produces: nothing (terminal task).

- [ ] **Step 1: Append a new section to `scripts/README.md`**

Add at the end of the file, after the existing "Acting on bad results — clustering" section:

```markdown
---

# Run stats — `pipeline_runs`

Every pipeline run gets one row in `pipeline_runs`, recording the config it
used (`sim_threshold`, `knn_k`, `embed_dimensions`, `leiden_resolution`,
`leiden_seed`), a progress marker (`stage`: `EMBEDDING` → `GRAPH` →
`CLUSTERING` → `COMPLETE`), outcome counts (`clusters_count`,
`groups_count`), and timestamps (`started_at`, `completed_at`). Every
`controversies` row carries a `run_id` pointing at the run that last computed
its `cluster_id`.

Check the latest run:

```bash
psql "$DATABASE_URL" -c "
SELECT run_id, stage, started_at, completed_at,
       embed_dimensions, knn_k, sim_threshold,
       leiden_resolution, leiden_seed, clusters_count, groups_count
FROM pipeline_runs ORDER BY started_at DESC LIMIT 1;"
```

A healthy completed run shows `stage = COMPLETE` with every column populated
and plausible counts. A run stuck at `EMBEDDING` or `GRAPH` died in `ingest`;
stuck at `CLUSTERING`, it died in `cluster.py` — the `stage` column tells you
which side to check logs for.

Confirm every clustered controversy is attributed to a run:

```bash
psql "$DATABASE_URL" -c "SELECT count(*) FROM controversies WHERE run_id IS NULL AND cluster_id IS NOT NULL;"
```

Should always be `0`.

Design: `docs/superpowers/specs/2026-08-06-pipeline-run-stats-design.md`.
```

- [ ] **Step 2: Commit**

```bash
git add scripts/README.md
git commit -m "docs: document pipeline_runs inspection queries"
```

---

## Notes for the executor

- Tasks 2's Step 3 and Task 3's Step 2 build on each other in sequence (same live DB, same `dev_seed` load) — run them in order without re-truncating `controversies` in between.
- Keep the fake embed server running across the embed steps; kill it (`kill %1` or `pkill -f fake_embed_server`) when validation is done.
- If sqlc's generated types in Task 1 differ from what's documented here (different sqlc version), use the generated names/types verbatim in Task 2 — the codegen output is the source of truth, not this document.
