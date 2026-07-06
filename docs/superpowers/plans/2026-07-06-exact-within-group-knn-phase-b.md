# Exact Within-Group k-NN — Phase B Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Stage 2 build an *exact* within-group k-NN graph by deleting the approximate-search (HNSW) machinery, so the existing query plans as an exact scan — perfect recall, no partitioning.

**Architecture:** Removing `idx_embeddings_hnsw` makes the unchanged `NearestNeighbors` query (`ORDER BY embedding <=> ref … LIMIT k` filtered by `bg_rmpm_id`) plan as an exact scan over each group's rows via the `idx_embeddings_bg` btree. Phase B is a pure deletion + a schema `DROP INDEX` so existing databases shed the stale index on the next run. (Phase A — a per-group set-based rewrite — is planned separately.)

**Tech Stack:** Go 1.x (module in `ingest/`), pgx/v5 + pgvector, Postgres 16 + pgvector, Python/uv (Leiden, `cluster/`), sqlc (generated code committed).

## Global Constraints

- **No automated tests for the POC** — original spec §13. Validation is **manual, via seed runs**, not a test suite. Do not add a Go/Python test framework.
- **Every tunable is an env var; nothing hardcoded** — original spec §11.
- **Go DB access goes through sqlc-generated code** — original spec §12. Phase B changes **no** SQL queries, so **`sqlc generate` is NOT run** in this plan.
- **Embeddings are `vector(1536)`**; Postgres has the `vector` extension.
- **Invariant:** edges and clusters exist **only within the same `bg_rmpm_id`**. `cross_group_edges` must remain `0`.
- Reference spec: `docs/superpowers/specs/2026-07-06-exact-within-group-knn-design.md`.

---

### Task 1: Delete the HNSW / approximate-search machinery

Removes the ANN index and everything that maintained or tuned it. The `NearestNeighbors` query, `knn.go`, the worker loop, `KNN_K`, `SIM_THRESHOLD`, and the symmetrize/dedup logic are **left untouched in this task** — only the execution plan changes, because the index is gone. (Validation later exposed a latent deadlock in `knn.go`'s concurrent edge insert; **Task 1b** adds a small deterministic-ordering fix.)

**Files:**
- Modify: `ingest/internal/db/schema.sql:20-22`
- Modify: `ingest/internal/db/db.go:37-69`
- Modify: `ingest/internal/embed/runner.go:11-17,32-35,107-111`
- Modify: `ingest/internal/config/config.go:21,37`

**Interfaces:**
- Consumes: nothing (first task).
- Produces: `config.Config` no longer has `HNSWEFSearch`; package `db` no longer exports `DropEmbeddingIndex` / `CreateEmbeddingIndex`. No other task depends on these.

- [ ] **Step 1: Replace the HNSW index with a DROP in `schema.sql`**

In `ingest/internal/db/schema.sql`, replace lines 21-22:

```sql
CREATE INDEX IF NOT EXISTS idx_embeddings_hnsw
    ON controversy_embeddings USING hnsw (embedding vector_cosine_ops);
```

with:

```sql
-- No ANN index: Stage 2 does exact within-group k-NN
-- (docs/superpowers/specs/2026-07-06-exact-within-group-knn-design.md).
-- DROP so existing databases shed the old HNSW index on the next run; the
-- idx_embeddings_bg btree above now selects each group's rows for exact search.
DROP INDEX IF EXISTS idx_embeddings_hnsw;
```

Leave `idx_embeddings_bg` (line 20) in place — it is now load-bearing.

- [ ] **Step 2: Drop the HNSW GUCs and index helpers from `db.go`**

In `ingest/internal/db/db.go`, replace the `AfterConnect` block (lines 37-46):

```go
	poolCfg.AfterConnect = func(ctx context.Context, conn *pgx.Conn) error {
		if _, err := conn.Exec(ctx, fmt.Sprintf("SET hnsw.ef_search = %d", cfg.HNSWEFSearch)); err != nil {
			return err
		}
		// pgvector >= 0.8. If your pgvector predates iterative scan, remove this line.
		if _, err := conn.Exec(ctx, "SET hnsw.iterative_scan = 'relaxed_order'"); err != nil {
			return err
		}
		return pgxvec.RegisterTypes(ctx, conn)
	}
```

with:

```go
	poolCfg.AfterConnect = func(ctx context.Context, conn *pgx.Conn) error {
		return pgxvec.RegisterTypes(ctx, conn)
	}
```

Then delete the index-management block (lines 55-69) entirely:

```go
const embeddingHNSWIndexSQL = `CREATE INDEX IF NOT EXISTS idx_embeddings_hnsw ` +
	`ON controversy_embeddings USING hnsw (embedding vector_cosine_ops)`

// DropEmbeddingIndex/CreateEmbeddingIndex bracket the bulk embedding load.
// Inserting ~1M vectors with the HNSW index live is serial and slow; dropping
// it first and rebuilding afterward lets Postgres build the index in parallel.
func DropEmbeddingIndex(ctx context.Context, pool *pgxpool.Pool) error {
	_, err := pool.Exec(ctx, "DROP INDEX IF EXISTS idx_embeddings_hnsw")
	return err
}

func CreateEmbeddingIndex(ctx context.Context, pool *pgxpool.Pool) error {
	_, err := pool.Exec(ctx, embeddingHNSWIndexSQL)
	return err
}
```

(`fmt` is still used by `fmt.Errorf` in `NewPool`, so leave the import.)

- [ ] **Step 3: Remove the index-bracketing calls and unused import from `runner.go`**

In `ingest/internal/embed/runner.go`, delete the drop call (lines 32-35):

```go
	// Drop the HNSW index for the bulk load; rebuild it (in parallel) afterward.
	if err := db.DropEmbeddingIndex(ctx, pool); err != nil {
		return err
	}
```

and the rebuild call (lines 107-111):

```go
	// Rebuild the HNSW index now that all vectors are loaded. Use ctx (not gCtx):
	// the errgroup context is canceled after g.Wait() returns.
	if err := db.CreateEmbeddingIndex(ctx, pool); err != nil {
		return err
	}
```

`db` is now unused in this file — remove its import line from the import block:

```go
	"controversy-grouping/internal/db"
```

(The `errgroup`/`gCtx` vs `ctx` distinction in the comments no longer matters here, but leave the surrounding embedding logic exactly as is.)

- [ ] **Step 4: Retire `HNSW_EF_SEARCH` from config**

In `ingest/internal/config/config.go`, remove the struct field (line 21):

```go
	HNSWEFSearch     int
```

and its loader line (line 37):

```go
		HNSWEFSearch:     getenvInt("HNSW_EF_SEARCH", 100),
```

- [ ] **Step 5: Build and vet**

Run:

```bash
cd ingest && go build ./... && go vet ./...
```

Expected: both succeed with no output (exit 0). If `go vet` reports an unused import or undefined symbol, a deletion in Steps 2–4 was incomplete — fix and re-run.

- [ ] **Step 6: Commit**

```bash
git add ingest/internal/db/schema.sql ingest/internal/db/db.go \
        ingest/internal/embed/runner.go ingest/internal/config/config.go
git commit -m "feat: exact within-group k-NN — drop HNSW index and machinery

Removing idx_embeddings_hnsw makes the unchanged NearestNeighbors query plan
as an exact scan via idx_embeddings_bg (perfect recall). schema.sql now DROPs
the index so existing DBs shed it on the next run. Retires HNSW_EF_SEARCH and
the ef_search/iterative_scan GUCs.

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 1b: Deterministic edge-insert order to prevent deadlocks

**Added mid-execution (Task 2 validation finding).** Each undirected edge is inserted by *both* endpoints' workers (union-symmetrization, deduped by `ON CONFLICT`). HNSW's ~1ms queries kept the concurrent-insert windows too narrow to collide; exact search's slower queries (~150ms on large groups) widen them, so two workers inserting the same edge keys in different orders form a lock cycle → `ERROR: deadlock detected (SQLSTATE 40P01)`, reproducible at the default `EMBED_CONCURRENCY=20`. Fix: insert each batch in a deterministic global `(src_id, dst_id)` order so all workers acquire edge-row locks in the same order — a cycle becomes impossible.

**Files:**
- Modify: `ingest/internal/graph/knn.go` (add `sort` import; sort `params` before `InsertEdge`)

**Interfaces:**
- Consumes: Task 1's code.
- Produces: no signature changes — behavior only (deadlock-free concurrent insert).

- [ ] **Step 1: Sort the edge batch by (SrcID, DstID) before insert**

In `ingest/internal/graph/knn.go`, add `"sort"` to the import block. In `processNode`, insert the sort immediately after the `if len(params) == 0 { return nil }` guard and immediately before `br := q.InsertEdge(ctx, params)`:

```go
	// Insert edges in a deterministic global key order so concurrent workers
	// acquire edge-row locks in the same order. Each undirected edge is inserted
	// by both endpoints' workers; without a consistent order, two overlapping
	// batches can form a lock cycle (deadlock). Exact search's slower queries
	// widened the overlap window that the old HNSW index's fast queries hid.
	sort.Slice(params, func(i, j int) bool {
		if params[i].SrcID != params[j].SrcID {
			return params[i].SrcID < params[j].SrcID
		}
		return params[i].DstID < params[j].DstID
	})
```

- [ ] **Step 2: Build and vet**

Run: `cd ingest && go build ./... && go vet ./...`
Expected: both succeed with no output.

- [ ] **Step 3: Commit**

```bash
git add ingest/internal/graph/knn.go
git commit -m "fix: deterministic edge-insert order to prevent deadlock

Each undirected edge is inserted by both endpoints' workers; exact search's
slower queries widened the concurrent-insert window enough that overlapping
batches deadlocked at default concurrency. Sorting each batch by (src_id,
dst_id) gives all workers a consistent lock-acquisition order.

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

Behavioral proof (no deadlock at C=20 + the gold result) is Task 2's re-run.

---

### Task 2: Validate exact behavior (dev smoke + scale gold result)

Proves the pipeline still produces correct, group-isolated clusters and that the graph query now runs *exact*. Manual, per the no-tests POC convention.

**Files:** none modified. Uses `ingest/internal/db/dev_seed.sql`, `scripts/scale_seed.sql`, `scripts/fake_embed_server.py`.

**Interfaces:**
- Consumes: Task 1's code (HNSW index gone).
- Produces: recorded validation results, referenced by Task 3's doc update.

- [ ] **Step 1: Start Postgres and the fake embedding server**

```bash
podman machine start                 # if not already running
podman compose up -d db              # docker-compose.yml → pgvector/pgvector:pg16 on :5432
python3 scripts/fake_embed_server.py &   # stdlib only; deterministic vectors on :8080
```

Set env for the ingest binary:

```bash
export DATABASE_URL='postgres://postgres:postgres@localhost:5432/controversies?sslmode=disable'
export EMBED_API_BASE_URL='http://localhost:8080/v1'
export EMBED_API_KEY='fake'
export EMBED_MODEL='fake'
export EMBED_DIMENSIONS=1536
```

- [ ] **Step 2: Dev smoke run**

```bash
cd ingest && go run ./cmd/ingest -stage=schema        # create tables
psql "$DATABASE_URL" -f internal/db/dev_seed.sql       # 5 rows: {1,2} dup, 3 solo, {4,5} dup
go run ./cmd/ingest -stage=all                         # embed + graph
cd ../cluster && uv run python cluster.py              # Leiden
```

- [ ] **Step 3: Check dev-smoke invariants**

```bash
psql "$DATABASE_URL" -c "
SELECT count(*) AS controversies,
       (SELECT count(*) FROM controversy_embeddings) AS embeddings,
       (SELECT count(DISTINCT cluster_id) FROM controversies WHERE cluster_id IS NOT NULL) AS clusters,
       (SELECT count(*) FROM controversy_edges e
          JOIN controversies a ON a.id=e.src_id
          JOIN controversies b ON b.id=e.dst_id
         WHERE a.bg_rmpm_id <> b.bg_rmpm_id) AS cross_group_edges
FROM controversies;"
```

Expected: `controversies=5, embeddings=5, clusters=3, cross_group_edges=0`
(clusters = `{1,2}`, `{3}`, `{4,5}`). Any deviation is a Task 1 regression.

- [ ] **Step 4: Confirm the query plan is now exact (no HNSW)**

```bash
psql "$DATABASE_URL" -c "
EXPLAIN
SELECT ce.controversy_id
FROM controversy_embeddings ce
WHERE ce.bg_rmpm_id = 100 AND ce.controversy_id <> 1
ORDER BY ce.embedding <=> (SELECT embedding FROM controversy_embeddings ref WHERE ref.controversy_id = 1)
LIMIT 25;"
```

Expected: the plan uses `idx_embeddings_bg` (or a seq scan) plus a `Sort`, and **does NOT** mention `idx_embeddings_hnsw`. That confirms exact ordering.

- [ ] **Step 5: Scale gold-result run (stress test above production's ~10k max group)**

```bash
cd ingest && go run ./cmd/ingest -stage=schema
psql "$DATABASE_URL" -f ../scripts/scale_seed.sql      # 100k rows / 5 groups × 20k; 20,000 planted 5-row dup clusters
go run ./cmd/ingest -stage=all                         # exact graph build (minutes at this size — expected)
cd ../cluster && uv run python cluster.py
```

- [ ] **Step 6: Check the gold result**

```bash
psql "$DATABASE_URL" -c "
SELECT (SELECT count(DISTINCT cluster_id) FROM controversies WHERE cluster_id IS NOT NULL) AS clusters,
       (SELECT count(*) FROM (
          SELECT title, body FROM controversies
          GROUP BY title, body HAVING count(DISTINCT cluster_id) > 1) s) AS split_clusters,
       (SELECT count(*) FROM controversy_edges e
          JOIN controversies a ON a.id=e.src_id
          JOIN controversies b ON b.id=e.dst_id
         WHERE a.bg_rmpm_id <> b.bg_rmpm_id) AS cross_group_edges;"
```

Expected (the §14 gold result, now reproduced *exactly and deterministically*):
`clusters=20000, split_clusters=0, cross_group_edges=0`.

`split_clusters=0` is the key win: exact search recovers every planted duplicate cluster with **no** ANN recall loss, at any configuration. Record the three numbers — Task 3 cites them.

- [ ] **Step 7: Tear down**

```bash
kill %1 2>/dev/null || true          # fake embed server
podman compose down                  # stop/remove the db container
```

(No commit — validation only.)

---

### Task 3: Update docs to reflect the resolution

Points the original spec and the scripts README at the new design and removes the now-dead `HNSW_EF_SEARCH` references.

**Files:**
- Modify: `docs/superpowers/specs/2026-06-23-controversy-grouping-design.md` (§14, §11, §5)
- Modify: `scripts/README.md` (lines ~129, ~134)

**Interfaces:**
- Consumes: Task 2's recorded gold-result numbers.
- Produces: docs only.

- [ ] **Step 1: Mark §14 resolved in the original spec**

In `docs/superpowers/specs/2026-06-23-controversy-grouping-design.md`, at the end of §14 replace the final decision paragraph:

```
**Recommended future fix (deferred for this POC):** partition
`controversy_embeddings` by `bg_rmpm_id` with a **per-partition HNSW index**, so
within-group k-NN search hits only its own partition with no cross-group filtering
— expected to restore both speed and recall, and it mirrors the "group only within
`bg_rmpm_id`" rule. Decision for this POC: **ship as-is with this limitation
documented.**
```

with:

```
**Resolved (2026-07-06).** Production is ~207k rows across ~23,919 groups, the
largest under ~10k — not the 1M-with-huge-groups case this section assumed. At
that distribution ANN buys nothing and risks under-returning edges, so Stage 2
now does **exact within-group k-NN** (the HNSW index is dropped entirely). The
scale seed reproduces the gold result — 20,000 clusters, 0 split, 0 cross-group
edges — deterministically. See
`docs/superpowers/specs/2026-07-06-exact-within-group-knn-design.md`.
```

- [ ] **Step 2: Drop `HNSW_EF_SEARCH` from the §11 config table**

In the same file, in the "Graph build (Stage 2, Go)" table, remove the row:

```
| `HNSW_EF_SEARCH` | `100` | pgvector search breadth |
```

- [ ] **Step 3: Add a pointer at §5**

In the same file, at the top of §5 ("Stage 2 — k-NN similarity graph"), add a note line immediately under the heading:

```
> **Superseded (2026-07-06):** Stage 2 no longer uses HNSW/ANN or `ef_search`;
> it does exact within-group k-NN. See
> `docs/superpowers/specs/2026-07-06-exact-within-group-knn-design.md`.
```

- [ ] **Step 4: Fix stale `HNSW_EF_SEARCH` references in `scripts/README.md`**

In `scripts/README.md`, in the config-knobs sentence (~lines 133-135), remove `HNSW_EF_SEARCH` from the list. Replace:

```
Config knobs live as env vars for the `ingest` binary (`SIM_THRESHOLD`,
`KNN_K`, `EMBED_DIMENSIONS`, `HNSW_EF_SEARCH`, …); see
`docs/superpowers/specs/2026-06-23-controversy-grouping-design.md` §11.
```

with:

```
Config knobs live as env vars for the `ingest` binary (`SIM_THRESHOLD`,
`KNN_K`, `EMBED_DIMENSIONS`, …); see
`docs/superpowers/specs/2026-06-23-controversy-grouping-design.md` §11.
```

And in the "Missing obvious duplicates" bullet (~lines 125-129), replace the recall-caveat parenthetical. Replace:

```
  outside its top-K) — lower `SIM_THRESHOLD` / raise `KNN_K` and re-run the
  graph stage. (See the recall caveat in the main design spec for the
  shared-index/`ef_search` interaction at scale.)
```

with:

```
  outside its top-K) — lower `SIM_THRESHOLD` / raise `KNN_K` and re-run the
  graph stage. (Stage 2 is exact within-group k-NN, so a missing duplicate is a
  threshold/`KNN_K` issue, not ANN recall.)
```

- [ ] **Step 5: Commit**

```bash
git add docs/superpowers/specs/2026-06-23-controversy-grouping-design.md scripts/README.md
git commit -m "docs: mark §14 resolved — exact within-group k-NN replaces ANN

Records the production distribution and the reproduced gold result (20,000
clusters, 0 split, 0 cross-group edges); removes HNSW_EF_SEARCH references.

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Notes for the executor

- **Podman, not Docker** (this user): `podman machine start` before `podman compose`.
- The scale run's graph stage takes minutes at 100k with exact search — that is expected and is the point (it demonstrates exact scales past production's ~10k max group).
- If `go vet` fails after Task 1, the cause is almost always a leftover reference to a deleted symbol (`HNSWEFSearch`, `DropEmbeddingIndex`, `CreateEmbeddingIndex`) or the unused `db` import in `runner.go`.
