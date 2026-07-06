# Phase A — Per-Group Set-Based k-NN Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace Stage 2's per-row exact k-NN query with one per-group `INSERT … SELECT`, deleting the Go edge-building and structurally removing the Phase B deadlock, and reshape the validation seed to a production-shaped distribution.

**Architecture:** `RunGraph` iterates business groups (not nodes); each worker runs a single per-group `INSERT INTO controversy_edges … SELECT … CROSS JOIN LATERAL (exact top-k)` that computes, canonicalizes, dedups (`DISTINCT ON`), and inserts edges server-side. No edge data crosses the wire; the Go canonicalize/sort/batch path is deleted.

**Tech Stack:** Go 1.26.4 (`controversy-grouping` module in `ingest/`), pgx v5, pgvector 0.4, sqlc v1.31.1, PostgreSQL 16 + pgvector (compose), Python `uv` cluster stage (Leiden).

**Spec:** `docs/superpowers/specs/2026-07-06-phase-a-per-group-set-based-knn-design.md`

## Global Constraints

- **POC — NO automated tests** (original design §13). Validation is **manual** via seed runs; there is no `go test` suite. Do not add one.
- **Semantics must stay identical to Phase B:** OR-symmetrization (an edge exists if either endpoint has the other in its top-k), self-exclusion (`<>`), `KNN_K` cap, keep only `sim ≥ SIM_THRESHOLD`, canonical `src < dst`, one undirected row per edge.
- **Tuning knobs unchanged:** `KNN_K` default `25`, `SIM_THRESHOLD` default `0.6`, `EMBED_DIMENSIONS` `1536`, `EMBED_CONCURRENCY` default `20`.
- **`sqlc generate` runs from `ingest/`** (that is where `sqlc.yaml` lives). Generated code lives in `ingest/internal/db/gen/` and is committed.
- **Do all implementation on a feature branch**, never on `main`.
- **Closed-form expected result on the reshaped seed** (the correctness anchor): **268,500 rows / 21,010 groups / 53,700 clusters / 537,000 edges / 0 split / 0 cross-group**.
- **Shell env for every pipeline/validation step** (export once per shell):
  ```bash
  export DATABASE_URL='postgres://postgres:postgres@localhost:5432/controversies?sslmode=disable'
  export EMBED_API_BASE_URL='http://localhost:8080'
  export EMBED_API_KEY='dummy'
  export EMBED_DIMENSIONS=1536
  ```
- **Bring up the DB + fake embedder** before any pipeline run:
  ```bash
  podman machine start                 # if the Podman VM is not already running
  podman compose up -d db              # pgvector/pgvector:pg16 on :5432
  EMBED_DIMENSIONS=1536 python3 scripts/fake_embed_server.py &   # DEV-ONLY deterministic embeddings on :8080
  ```

---

### Task 1: Reshape the validation seed (`scripts/scale_seed.sql`)

Replace the old 100k / 5×20k seed with a production-shaped distribution. The construction keeps the proven pattern — blocks of **5 identical-text rows** become clean 5-cliques under the deterministic fake embedder — redistributed across ~21k groups. This task is code + a fast structural check only; the full-pipeline confirmation is Task 2.

**Files:**
- Modify (replace body): `scripts/scale_seed.sql`

**Interfaces:**
- Consumes: nothing.
- Produces: a `controversies` table population with the closed-form structure asserted below. Later tasks (2, 4) run the pipeline against it.

- [ ] **Step 1: Replace `scripts/scale_seed.sql` with the production-shaped seed**

```sql
-- DEV-ONLY. ~268.5k controversies in a PRODUCTION-SHAPED group-size
-- distribution (see 2026-07-06-phase-a-per-group-set-based-knn-design.md §7).
-- Rows are planted into clusters of 5 identical-text rows; under the
-- deterministic fake embedder each block is a clean 5-clique (10 edges). All
-- group sizes are multiples of 5, so the whole pipeline has a closed-form
-- expected result:
--   268,500 rows / 21,010 groups / 53,700 clusters / 537,000 edges
--   / 0 split / 0 cross-group.
-- Do NOT run in production.
TRUNCATE controversies;
WITH group_spec(bg, sz) AS (
    SELECT g, 5   FROM generate_series(1, 20000) g          -- band D: <=100 rows
    UNION ALL
    SELECT g, 150 FROM generate_series(20001, 21000) g      -- band C: 100-1k rows
    UNION ALL
    SELECT bg, sz FROM (VALUES
        (21001, 3000), (21002, 2500), (21003, 2000), (21004, 2000),
        (21005, 1500), (21006, 1500), (21007, 1500), (21008, 1500),
        (21009, 1500), (21010, 1500)
    ) b(bg, sz)                                             -- band B: >1k rows
),
planted AS (
    SELECT s.bg,
           row_number() OVER (PARTITION BY s.bg) AS rn
    FROM group_spec s
    CROSS JOIN LATERAL generate_series(1, s.sz) AS gs(r)
)
INSERT INTO controversies (id, bg_rmpm_id, title, body)
SELECT row_number() OVER () AS id,
       bg,
       'cluster ' || bg || '-' || ((rn - 1) / 5),
       'body '    || bg || '-' || ((rn - 1) / 5)
FROM planted;
```

- [ ] **Step 2: Ensure the DB is up and the schema is applied**

```bash
podman machine start          # no-op if already running
podman compose up -d db
cd ingest && go run ./cmd/ingest -stage=schema && cd ..
```
Expected: log line `schema applied`.

- [ ] **Step 3: Load the seed**

```bash
psql "$DATABASE_URL" -f scripts/scale_seed.sql
```
Expected: `TRUNCATE TABLE` then `INSERT 0 268500`.

- [ ] **Step 4: Assert the structural counts (closed-form inputs)**

```bash
psql "$DATABASE_URL" -c "SELECT count(*) AS rows, count(DISTINCT bg_rmpm_id) AS groups, count(DISTINCT title) AS planted_clusters FROM controversies;"
```
Expected exactly: `rows = 268500`, `groups = 21010`, `planted_clusters = 53700`.

```bash
psql "$DATABASE_URL" -c "WITH g AS (SELECT bg_rmpm_id, count(*) n FROM controversies GROUP BY bg_rmpm_id) SELECT CASE WHEN n<=100 THEN 'D <=100' WHEN n<=1000 THEN 'C 100-1k' ELSE 'B >1k' END band, count(*) groups, sum(n) rows FROM g GROUP BY band ORDER BY band;"
```
Expected exactly:
```
  band    | groups |  rows
----------+--------+--------
 B >1k    |     10 |  18500
 C 100-1k |   1000 | 150000
 D <=100  |  20000 | 100000
```

- [ ] **Step 5: Commit**

```bash
git add scripts/scale_seed.sql
git commit -m "test: reshape scale_seed to production-shaped group distribution"
```

---

### Task 2: Confirm the closed-form under Phase B and record the baseline (controller-run)

**Controller-run checkpoint — not a subagent implementer task.** The full pipeline over 268.5k rows takes minutes; subagents get canceled when their turn ends, so the controller runs this directly. No code changes and no commit — the deliverable is a recorded confirmation + baseline number (append to the progress ledger).

This runs on the Task 1 tree, where `knn.go` is still **Phase B** (per-row query). It proves the reshaped seed actually yields the closed-form under known-good code (so a later Phase A miss is unambiguously the rewrite, not the seed), and captures the Stage-2 wall-clock baseline for the perf comparison in Task 4.

**Files:** none (measurement only).

**Interfaces:**
- Consumes: the reshaped seed from Task 1; the current (Phase B) `RunGraph`.
- Produces: recorded values `PHASE_B_STAGE2_SECONDS` and a confirmed closed-form, used by Task 4.

- [ ] **Step 1: Bring up DB + fake embedder, apply schema, load seed**

```bash
podman machine start
podman compose up -d db
EMBED_DIMENSIONS=1536 python3 scripts/fake_embed_server.py &
cd ingest && go run ./cmd/ingest -stage=schema && cd ..
psql "$DATABASE_URL" -f scripts/scale_seed.sql
```
Expected: `schema applied`; `INSERT 0 268500`.

- [ ] **Step 2: Embed (populates `controversy_embeddings`)**

```bash
cd ingest && go run ./cmd/ingest -stage=embed && cd ..
```
Expected: final log `embedding done: 268500 embedded, 0 skipped`.

- [ ] **Step 3: Build the binary once, then TIME only the graph (Stage 2) run**

```bash
cd ingest && go build -o ingest ./cmd/ingest && time ./ingest -stage=graph && cd ..
```
Expected: log `graph done: 537000 edges written`. Record the `real` time as **PHASE_B_STAGE2_SECONDS**.

- [ ] **Step 4: Cluster (Stage 3)**

```bash
cd cluster && uv run python cluster.py && cd ..
```
Expected: it prints per-group progress and finishes without error.

- [ ] **Step 5: Assert the full closed-form (Phase B must hit it)**

```bash
psql "$DATABASE_URL" -c "
SELECT
  (SELECT count(*) FROM controversy_edges) AS edges,
  (SELECT count(DISTINCT cluster_id) FROM controversies WHERE cluster_id IS NOT NULL) AS clusters,
  (SELECT count(*) FROM controversies WHERE cluster_id IS NULL) AS unclustered,
  (SELECT count(*) FROM (SELECT title FROM controversies GROUP BY title HAVING count(DISTINCT cluster_id) > 1) x) AS split,
  (SELECT count(*) FROM (SELECT cluster_id FROM controversies GROUP BY cluster_id HAVING count(DISTINCT title) > 1) x) AS over_merged,
  (SELECT count(*) FROM (SELECT cluster_id FROM controversies WHERE cluster_id IS NOT NULL GROUP BY cluster_id HAVING count(DISTINCT bg_rmpm_id) > 1) x) AS cross_group_clusters,
  (SELECT count(*) FROM controversy_edges e JOIN controversy_embeddings s ON s.controversy_id=e.src_id JOIN controversy_embeddings d ON d.controversy_id=e.dst_id WHERE s.bg_rmpm_id <> d.bg_rmpm_id) AS cross_group_edges;
"
```
Expected exactly: `edges = 537000`, `clusters = 53700`, `unclustered = 0`, `split = 0`, `over_merged = 0`, `cross_group_clusters = 0`, `cross_group_edges = 0`.

- [ ] **Step 6: Record the result in the progress ledger**

Append to `.superpowers/sdd/progress.md` (git-ignored scratch): the confirmed closed-form and `PHASE_B_STAGE2_SECONDS = <value>`. If any assertion in Step 5 is off, **stop** — the seed (Task 1) is wrong; fix it before proceeding.

---

### Task 3: Rewrite Stage 2 to per-group set-based (`query.sql` + sqlc + `knn.go`)

Swap the per-row query for the per-group `INSERT … SELECT`, regenerate sqlc, and rewrite `RunGraph` to iterate groups. This is one cohesive task: the intermediate state (queries removed but `knn.go` unchanged) does not build, so query + codegen + consumer land together and are gated once.

**Files:**
- Modify: `ingest/internal/db/query.sql` (remove `ListEmbeddingNodes`, `NearestNeighbors`, `InsertEdge`; add `ListGroups`, `BuildGroupEdges`)
- Regenerate: `ingest/internal/db/gen/query.sql.go`, `ingest/internal/db/gen/batch.go` (via `sqlc generate`)
- Modify: `ingest/internal/graph/knn.go` (rewrite `RunGraph`; delete `processNode` and the `sort`/`pgvector` imports)

**Interfaces:**
- Consumes: `controversy_embeddings` (populated by Stage 1); `cfg.KNNK`, `cfg.SimThreshold`, `cfg.EmbedConcurrency`.
- Produces: `q.ListGroups(ctx) ([]int64, error)`; `q.BuildGroupEdges(ctx, gen.BuildGroupEdgesParams) error` where `BuildGroupEdgesParams` has fields `BgRmpmID int64`, `MaxDistance float64`, `K int32`. `RunGraph` signature is unchanged: `func RunGraph(ctx context.Context, pool *pgxpool.Pool, cfg *config.Config) error`.

- [ ] **Step 1: Edit `ingest/internal/db/query.sql`**

Delete these three query blocks entirely: `-- name: ListEmbeddingNodes :many`, `-- name: NearestNeighbors :many`, `-- name: InsertEdge :batchexec`. Add the two new blocks below (place `ListGroups` where `ListEmbeddingNodes` was, and `BuildGroupEdges` where `InsertEdge`/`NearestNeighbors` were). Keep `TruncateEmbeddings`, `TruncateEdges`, `TruncateClusters`, `ListControversiesAfter`, `InsertEmbedding`, `CountEdges` unchanged.

```sql
-- name: ListGroups :many
-- Largest-first so the few big groups (serial under per-group edge building)
-- overlap the flood of tiny groups instead of tailing the run with an idle pool.
SELECT bg_rmpm_id FROM controversy_embeddings
GROUP BY bg_rmpm_id ORDER BY count(*) DESC;

-- name: BuildGroupEdges :exec
-- Exact within-group k-NN, symmetrized and inserted server-side. LATERAL runs
-- top-k for every member; DISTINCT ON collapses the u->v / v->u pair. Threshold
-- is a distance cutoff (max_distance = 1 - SIM_THRESHOLD) applied before LIMIT,
-- which is identical to "top-k then filter" (both are distance-prefixes).
INSERT INTO controversy_edges (src_id, dst_id, bg_rmpm_id, weight)
SELECT DISTINCT ON (LEAST(m.controversy_id, nb.controversy_id),
                    GREATEST(m.controversy_id, nb.controversy_id))
       LEAST(m.controversy_id, nb.controversy_id),
       GREATEST(m.controversy_id, nb.controversy_id),
       sqlc.arg(bg_rmpm_id),
       nb.weight
FROM controversy_embeddings m
CROSS JOIN LATERAL (
    SELECT ce.controversy_id,
           (1.0 - (ce.embedding <=> m.embedding))::real AS weight
    FROM controversy_embeddings ce
    WHERE ce.bg_rmpm_id = sqlc.arg(bg_rmpm_id)
      AND ce.controversy_id <> m.controversy_id
      AND (ce.embedding <=> m.embedding) <= sqlc.arg(max_distance)::float8
    ORDER BY ce.embedding <=> m.embedding
    LIMIT sqlc.arg(k)
) nb
WHERE m.bg_rmpm_id = sqlc.arg(bg_rmpm_id)
ORDER BY LEAST(m.controversy_id, nb.controversy_id),
         GREATEST(m.controversy_id, nb.controversy_id),
         nb.weight DESC
ON CONFLICT (src_id, dst_id) DO NOTHING;
```

- [ ] **Step 2: Regenerate sqlc**

```bash
cd ingest && sqlc generate && cd ..
```
Expected: no output, exit 0. Then confirm the generated param struct:
```bash
grep -n "type BuildGroupEdgesParams" -A6 ingest/internal/db/gen/*.go
grep -n "func (q \*Queries) ListGroups" ingest/internal/db/gen/*.go
```
Expected: a `BuildGroupEdgesParams` struct with `BgRmpmID int64`, `MaxDistance float64`, `K int32`, and a `ListGroups(ctx context.Context) ([]int64, error)`. If sqlc names/types differ, note the actual signature and use it verbatim in Step 3 (the `RunGraph` call must match the generated struct).

- [ ] **Step 3: Rewrite `ingest/internal/graph/knn.go`**

Replace the entire file with:

```go
package graph

import (
	"context"
	"log"

	"github.com/jackc/pgx/v5/pgxpool"
	"golang.org/x/sync/errgroup"

	"controversy-grouping/internal/config"
	"controversy-grouping/internal/db/gen"
)

func RunGraph(ctx context.Context, pool *pgxpool.Pool, cfg *config.Config) error {
	q := gen.New(pool)
	if err := q.TruncateEdges(ctx); err != nil {
		return err
	}

	groups, err := q.ListGroups(ctx)
	if err != nil {
		return err
	}

	// One statement per group: each BuildGroupEdges computes the group's exact
	// within-group k-NN and inserts its edges server-side. Groups own disjoint
	// edge PKs, so concurrent workers never contend for the same row — no
	// lock-ordering discipline is needed (this is what structurally retires the
	// Phase B deadlock and its (src,dst) sort).
	work := make(chan int64)

	g, gCtx := errgroup.WithContext(ctx)

	for i := 0; i < cfg.EmbedConcurrency; i++ {
		g.Go(func() error {
			for bg := range work {
				if err := q.BuildGroupEdges(gCtx, gen.BuildGroupEdgesParams{
					BgRmpmID:    bg,
					MaxDistance: 1.0 - cfg.SimThreshold,
					K:           int32(cfg.KNNK),
				}); err != nil {
					return err
				}
			}
			return nil
		})
	}

	g.Go(func() error {
		defer close(work)
		for _, bg := range groups {
			select {
			case work <- bg:
			case <-gCtx.Done():
				return gCtx.Err()
			}
		}
		return nil
	})

	if err := g.Wait(); err != nil {
		return err
	}
	total, err := q.CountEdges(ctx)
	if err != nil {
		return err
	}
	log.Printf("graph done: %d edges written", total)
	return nil
}
```

- [ ] **Step 4: Build and vet**

```bash
cd ingest && go build ./... && go vet ./... && cd ..
```
Expected: both succeed with no output. (If `go build` complains about an unused import in `knn.go`, ensure `sort` and the pgvector import are gone; if it complains about `ListEmbeddingNodes`/`NearestNeighbors`/`InsertEdge`, ensure Step 1 removed those queries and Step 2 regenerated.)

- [ ] **Step 5: Functional smoke on `dev_seed` (fast, exact)**

```bash
podman compose up -d db
EMBED_DIMENSIONS=1536 python3 scripts/fake_embed_server.py &   # if not already running
cd ingest && go run ./cmd/ingest -stage=schema && cd ..
psql "$DATABASE_URL" -f ingest/internal/db/dev_seed.sql
cd ingest && go run ./cmd/ingest -stage=embed && go run ./cmd/ingest -stage=graph && cd ..
cd cluster && uv run python cluster.py && cd ..
psql "$DATABASE_URL" -c "SELECT (SELECT count(*) FROM controversy_edges) AS edges, (SELECT count(DISTINCT cluster_id) FROM controversies WHERE cluster_id IS NOT NULL) AS clusters, (SELECT count(*) FROM controversy_edges e JOIN controversy_embeddings s ON s.controversy_id=e.src_id JOIN controversy_embeddings d ON d.controversy_id=e.dst_id WHERE s.bg_rmpm_id<>d.bg_rmpm_id) AS cross_group_edges;"
```
Expected exactly: `edges = 2`, `clusters = 3`, `cross_group_edges = 0`. (dev_seed: rows 1–2 identical in bg 100 → 1 edge; rows 4–5 identical in bg 200 → 1 edge; row 3 distinct → its own cluster; 5 controversies → 3 clusters.)

- [ ] **Step 6: Commit**

```bash
git add ingest/internal/db/query.sql ingest/internal/db/gen/ ingest/internal/graph/knn.go
git commit -m "feat: per-group set-based k-NN — one INSERT...SELECT per group"
```

---

### Task 4: Phase A scale validation + performance comparison (controller-run)

**Controller-run checkpoint — not a subagent implementer task.** Long pipeline; controller runs it directly. No code changes and no commit — the deliverable is the recorded closed-form pass and the A-vs-B timing.

Runs on the Task 3 tree (`knn.go` is now Phase A). Because Task 3's dev_seed smoke truncated the tables, this re-loads and re-embeds the scale seed. The perf number is taken from the **graph stage only** (Stage 2), on the same deterministic embeddings Phase B saw, so the comparison isolates the rewrite.

**Files:** none (measurement only).

**Interfaces:**
- Consumes: the reshaped seed (Task 1); the Phase A `RunGraph` (Task 3); `PHASE_B_STAGE2_SECONDS` (Task 2 ledger).
- Produces: recorded Phase A closed-form pass + `PHASE_A_STAGE2_SECONDS`, and the A-vs-B verdict.

- [ ] **Step 1: Bring up DB + fake embedder, apply schema, load + embed the scale seed**

```bash
podman machine start
podman compose up -d db
EMBED_DIMENSIONS=1536 python3 scripts/fake_embed_server.py &
cd ingest && go run ./cmd/ingest -stage=schema && cd ..
psql "$DATABASE_URL" -f scripts/scale_seed.sql
cd ingest && go run ./cmd/ingest -stage=embed && cd ..
```
Expected: `INSERT 0 268500`; `embedding done: 268500 embedded, 0 skipped`.

- [ ] **Step 2: Build the binary once, then TIME only the graph (Stage 2) run**

```bash
cd ingest && go build -o ingest ./cmd/ingest && time ./ingest -stage=graph && cd ..
```
Expected: log `graph done: 537000 edges written`. Record the `real` time as **PHASE_A_STAGE2_SECONDS**.

- [ ] **Step 3: Cluster (Stage 3)**

```bash
cd cluster && uv run python cluster.py && cd ..
```
Expected: finishes without error.

- [ ] **Step 4: Assert the full closed-form (Phase A must hit it — this is the pass/fail gate)**

```bash
psql "$DATABASE_URL" -c "
SELECT
  (SELECT count(*) FROM controversy_edges) AS edges,
  (SELECT count(DISTINCT cluster_id) FROM controversies WHERE cluster_id IS NOT NULL) AS clusters,
  (SELECT count(*) FROM controversies WHERE cluster_id IS NULL) AS unclustered,
  (SELECT count(*) FROM (SELECT title FROM controversies GROUP BY title HAVING count(DISTINCT cluster_id) > 1) x) AS split,
  (SELECT count(*) FROM (SELECT cluster_id FROM controversies GROUP BY cluster_id HAVING count(DISTINCT title) > 1) x) AS over_merged,
  (SELECT count(*) FROM (SELECT cluster_id FROM controversies WHERE cluster_id IS NOT NULL GROUP BY cluster_id HAVING count(DISTINCT bg_rmpm_id) > 1) x) AS cross_group_clusters,
  (SELECT count(*) FROM controversy_edges e JOIN controversy_embeddings s ON s.controversy_id=e.src_id JOIN controversy_embeddings d ON d.controversy_id=e.dst_id WHERE s.bg_rmpm_id <> d.bg_rmpm_id) AS cross_group_edges;
"
```
Expected exactly: `edges = 537000`, `clusters = 53700`, `unclustered = 0`, `split = 0`, `over_merged = 0`, `cross_group_clusters = 0`, `cross_group_edges = 0`. **Any deviation fails the task** — the rewrite changed semantics; debug `BuildGroupEdges` before proceeding.

- [ ] **Step 5: Record the perf comparison (descriptive, not pass/fail)**

Append to `.superpowers/sdd/progress.md`: `PHASE_A_STAGE2_SECONDS = <value>` beside `PHASE_B_STAGE2_SECONDS` from Task 2. Expected: Phase A meaningfully lower (the win is the ~13× fewer round trips over ~21k tiny groups). A thin margin is **not** a failure — on a local unix-socket DB overhead is small and the ~10 big groups (where Phase B's intra-group parallelism legitimately wins) eat into the margin. Report both numbers plainly.

---

### Task 5: Documentation updates

Point the old Phase A sketch at this design, and fix the now-stale seed description and gold numbers.

**Files:**
- Modify: `docs/superpowers/specs/2026-07-06-exact-within-group-knn-design.md` (§6 pointer; §7 seed description)
- Modify: `scripts/README.md` (the "Real data matters" note references the synthetic seed shape)

**Interfaces:**
- Consumes: the shipped Phase A behavior + reshaped seed.
- Produces: docs consistent with the merged state.

- [ ] **Step 1: Add a supersession pointer to §6 of the exact-within-group-knn spec**

In `docs/superpowers/specs/2026-07-06-exact-within-group-knn-design.md`, at the top of the `## 6. Phase A — per-group set-based (planned follow-up)` section, add:

```markdown
> **Implemented (2026-07-06).** Superseded by
> `2026-07-06-phase-a-per-group-set-based-knn-design.md`, which is the
> authoritative design. This section is the original sketch.
```

- [ ] **Step 2: Fix the stale seed description in §7 of the same spec**

In that file's `## 7. Validation` section, replace the parenthetical describing `scripts/scale_seed.sql` as "(100k / 5 groups × 20k; 20k planted 5-row duplicate clusters)" and its "20,000 clusters, 0 split, 0 cross-group edges" gold with the reshaped-seed reality:

```markdown
- **`scripts/scale_seed.sql`** (production-shaped: ~268.5k rows / 21,010 groups —
  20,000 groups ≤100 rows, 1,000 groups of 150, 10 groups 1.5k–3k; all planted as
  5-row duplicate clusters) — the pass/fail check. The pipeline must reproduce the
  closed-form **53,700 clusters, 537,000 edges, 0 split, 0 cross-group edges**.
```

- [ ] **Step 3: Fix the seed reference in `scripts/README.md`**

The "Real data matters" note (around line 25) mentions "the synthetic fake-embedding dev data". No numeric change is needed there, but verify no line in `scripts/README.md` quotes the old "5 groups × 20k" / "20,000 clusters" figures; if any does, update it to the reshaped seed's shape (~21,010 groups) and closed-form (53,700 clusters / 537,000 edges). If none does, make no change here.

- [ ] **Step 4: Commit**

```bash
git add docs/superpowers/specs/2026-07-06-exact-within-group-knn-design.md scripts/README.md
git commit -m "docs: point Phase A sketch at its design; refresh seed description"
```

---

## Notes for the executor

- **Tasks 2 and 4 are controller-run**, not subagent dispatches: the 268.5k-row pipeline takes minutes and a subagent's background process is canceled when its turn ends. The controller runs them and records results in the ledger.
- **Keep the fake embed server running** across the embed steps; kill it (`kill %1` or `pkill -f fake_embed_server`) when validation is done.
- If sqlc's generated `BuildGroupEdgesParams` field names/types differ from `BgRmpmID int64` / `MaxDistance float64` / `K int32`, use the generated names verbatim in `knn.go` — the codegen output is the source of truth.
