# Controversy Grouping — POC Design

> **Update (2026-06-25):** the repo was restructured — the Go module now lives in `ingest/` (binary `ingest`, was `grouper`) and the Python component in `cluster/` with a native `uv.lock` (was `python/requirements.txt`). Paths/commands below reflect the original layout; see `docs/superpowers/specs/2026-06-25-uv-and-functional-layout-design.md`.

**Date:** 2026-06-23
**Status:** Approved (POC)

## 1. Problem

We have a Postgres `controversies` table with ~200,000 rows:

| column | meaning |
|--------|---------|
| `id` | primary key |
| `bg_rmpm_id` | business group id |
| `title` | controversy title |
| `body` | controversy body text |

Some rows describe the **same real-world controversy** under slightly different
wording. We need to add a `cluster_id` column that assigns every controversy to a
cluster of "same controversy" records.

### Constraints

- Controversies are grouped **only within the same `bg_rmpm_id`**.
- ~200k rows total; the largest `bg_rmpm_id` group is **medium (~2k–50k)** — so
  full pairwise comparison (O(n²)) within a group is wasteful and must be avoided.
- Runs **once a day** on **CPU-only Kubernetes**.
- Embeddings come from an **OpenAI-compatible API** serving `text-embedding-3-large`,
  whose output dimensionality is configurable (Matryoshka truncation).
- **Full re-embed every run** (data treated as non-static; simplest idempotent POC).
  *(Superseded 2026-09-23: embedding is now incremental by content hash — see §4.)*
- **`cluster_id` is recomputed fresh each run** — no cross-run stability required.
  It must, however, be **globally unique within a single run** (a value is never
  shared by two different clusters, even across business groups).

## 2. Approach

A once-daily batch pipeline split into two binaries that **hand off entirely
through Postgres tables** (no file passing):

1. **Go** — embed all controversies, then build a sparse **k-NN similarity graph**
   per business group using pgvector ANN search.
2. **Python** — run the **Leiden** community-detection algorithm over that graph
   per business group and write `cluster_id` back.

Rationale for the split: Go's concurrency saturates the embedding API for ~200k
calls/day and efficiently drives the graph extraction; Python has the mature
Leiden libraries (`leidenalg` + `igraph`). pgvector does the ANN heavy lifting in
both cases.

### Data flow

```
controversies (source of truth)
   │
   ├─[Go stage 1]─► embed (OpenAI-compat, dimensions=1536)
   │                     └─► controversy_embeddings  (HNSW cosine index)
   │
   ├─[Go stage 2]─► per-row top-k ANN, filtered to same bg_rmpm_id
   │                     └─► controversy_edges  (within-group, weight = cosine sim ≥ threshold)
   │
   └─[Python stage 3]─► Leiden per bg_rmpm_id
                             └─► controversy_clusters (staging) ─►(tx swap)─► controversies.cluster_id
```

## 3. Schema

### `controversies` (existing — one addition)
- Add `cluster_id BIGINT` (nullable until the first run populates it).

### `controversy_embeddings` (new)
| column | type | notes |
|--------|------|-------|
| `controversy_id` | `BIGINT` | PK, references `controversies(id)` |
| `bg_rmpm_id` | (matches source) | denormalized so ANN queries can filter by group |
| `embedding` | `vector(1536)` | pgvector |
| `content_hash` | `TEXT` | hash of embedded input; since 2026-09-23 used to skip unchanged rows (see §4). |
| `updated_at` | `timestamptz` | bookkeeping |

Indexes:
- `HNSW (embedding vector_cosine_ops)` — 1536 dims is within the standard `vector`
  type's HNSW limit (≤2000).
- btree on `bg_rmpm_id`.

### `controversy_edges` (new)
| column | type | notes |
|--------|------|-------|
| `src_id` | `BIGINT` | stored with `src_id < dst_id` (undirected) |
| `dst_id` | `BIGINT` | |
| `bg_rmpm_id` | (matches source) | always equal for both endpoints |
| `weight` | `REAL` | cosine similarity (1 − cosine distance) |

- PK `(src_id, dst_id)`; btree on `bg_rmpm_id`.

### `controversy_clusters` (new — staging)
| column | type | notes |
|--------|------|-------|
| `controversy_id` | `BIGINT` | |
| `cluster_id` | `BIGINT` | globally unique within the run |
| `run_id` | `BIGINT` | identifies the run that produced it (e.g. run-start unix epoch) |

Written by the Python stage, then swapped into `controversies.cluster_id` in a
single transaction so consumers never observe a half-updated state.

## 4. Stage 1 — Embedding (Go)

- Embedding input: `title + "\n\n" + body`, truncated to the model's token limit (8191).
- Call the embedding model via the **official `openai-go` SDK**
  (`github.com/openai/openai-go`), pointed at the OpenAI-compatible endpoint with
  `option.WithBaseURL`, requesting `dimensions=1536`, **batched** (~200
  inputs/request) and driven by a **bounded worker pool**.
- Retries/backoff on 429/5xx are handled by the SDK (`option.WithMaxRetries`);
  embeddings return as `[]float64` and are converted to `float32` for pgvector.
- Full re-embed: `TRUNCATE controversy_embeddings`, then bulk-insert all rows.

  > **Superseded (2026-09-23):** embedding is incremental. `content_hash` is
  > sha256 of an input-building version, `EMBED_MODEL`, `EMBED_DIMENSIONS` and
  > the built input; a row is re-embedded only when that hash or its
  > `bg_rmpm_id` differs from the stored embedding, and is upserted. Embeddings
  > of deleted controversies are removed up front. `-reembed` restores the full
  > truncate-and-rebuild. A failed row keeps its previous vector and is retried
  > next run. Stages 2–3 still rebuild everything.

- **Drop the HNSW index before the bulk load and rebuild it afterward.** Inserting
  ~1M vectors with the index live is serial and slow; a post-load `CREATE INDEX`
  builds in parallel and fits the daily window far better.
- A batch whose embedding **permanently fails** is logged and skipped — those rows
  fall through later as standalone clusters rather than failing the whole run.

## 5. Stage 2 — k-NN similarity graph (Go, via pgvector)

> **Superseded (2026-07-06):** Stage 2 no longer uses HNSW/ANN or `ef_search`;
> it does exact within-group k-NN. See
> `docs/superpowers/specs/2026-07-06-exact-within-group-knn-design.md`.

This is the step that avoids the O(n²) problem.

- For each controversy, query its **top-k nearest neighbors filtered to the same
  business group**:
  ```sql
  SELECT controversy_id,
         embedding <=> (SELECT embedding FROM controversy_embeddings WHERE controversy_id = $1) AS distance
  FROM controversy_embeddings
  WHERE bg_rmpm_id = $2 AND controversy_id <> $1
  ORDER BY embedding <=> (SELECT embedding FROM controversy_embeddings WHERE controversy_id = $1)
  LIMIT $3;
  ```
  (The query vector is referenced as an InitPlan subquery so the HNSW index is
  used without transferring 1M vectors into Go.)
  Use the HNSW index with **iterative index scan enabled** (pgvector ≥ 0.8,
  `hnsw.iterative_scan`) so the `bg_rmpm_id` filter does not starve results;
  tune `hnsw.ef_search`. **Recall caveat:** a selective group filter over 1M rows
  can make relaxed-order iterative scan under-return neighbors for small groups —
  if edges look sparse at scale, raise `ef_search` / `hnsw.max_scan_tuples`.
- Keep an edge when **cosine similarity ≥ threshold**. Symmetrize the directed
  k-NN results (union), dedup as `src_id < dst_id`, and write to `controversy_edges`.
- Edges are within-group by construction, satisfying the "same `bg_rmpm_id` only" rule.
- Complexity: **O(n·k·log n)**, not n².

### Tunable knobs (calibrate against real data during the POC)
- `k ≈ 25` (top neighbors per row)
- `threshold ≈ 0.6` cosine similarity. "Same controversy" is closer to
  near-duplicate detection than broad topical clustering, so this likely moves
  **up** after eyeballing results.

## 6. Stage 3 — Community detection (Python)

- For each `bg_rmpm_id`:
  - Build an `igraph` graph whose **vertices = all controversies in the group**
    (sourced from `controversy_embeddings`) and **edges = rows from
    `controversy_edges`** (weighted by `weight`). Including every vertex means
    rows with no qualifying neighbor automatically become **standalone communities**.
  - Run **Leiden** (`leidenalg`) with the **`CPMVertexPartition`** (Constant Potts
    Model) quality function and a **fixed random seed** for reproducible runs.
- CPM is chosen over modularity (`RBConfigurationVertexPartition`) because
  modularity's **resolution limit** under-splits the many small "same-controversy"
  clusters expected inside a large (~50k) business group, merging distinct
  controversies. Leiden also prevents **chaining drift** (A~B and B~C but A≁C
  should not all collapse), which matters for dedup.
- **`resolution`** is CPM's density/similarity threshold — kept below typical edge
  weights and tuned alongside the Stage 2 edge threshold.
- Assign each community a **globally-unique `cluster_id`** via a monotonic counter
  that spans all business groups in the run. Standalones each receive their own id.
- Write `(controversy_id, cluster_id, run_id)` to `controversy_clusters`, then
  apply to `controversies.cluster_id` with a single transactional
  `UPDATE ... FROM`.

## 7. Orchestration (CPU-only Kubernetes)

A single daily **CronJob**, one Pod:

- **initContainer = Go binary** (stages 1 + 2). Runs to completion.
- **main container = Python** (stage 3). Runs only if the initContainer succeeded
  → a failed embed/graph step never produces a partial cluster update.
- DB DSN and embedding-API credentials shared via Secret / ConfigMap.

*Alternative (noted, not chosen):* two chained CronJobs or an Argo Workflow, if
independent per-stage retries / observability become desirable later.

## 8. Error handling & idempotency

- Every stage is independently re-runnable:
  - embeddings are upserted by `controversy_id`;
  - edges are rebuilt each run (tied to a `run_id`);
  - clusters are staged then swapped.
- Persistently-failing embedding rows are logged and skipped (→ standalones),
  never failing the entire run.

## 9. Observability

- A `run_id` ties all stages together.
- Each stage logs counts and timings: rows embedded, embedding failures, edges
  built, communities found, standalones, and per-stage duration.

## 10. Rough performance budget

- **Embedding:** ~200k docs / ~200 per request ≈ ~1k requests (first run; later
  runs embed only changed rows); concurrency-bound,
  on the order of tens of minutes (depends on provider rate limits).
- **k-NN graph:** ~200k exact within-group queries — minutes.
- **Leiden:** ~2.5M edges (k≈25) across per-group graphs — minutes on CPU.
- Comfortably within a once-daily window on CPU-only hardware.

## 11. Configuration

**Every tunable is configurable via environment variables — nothing is hardcoded.**
Defaults below are POC starting points.

### Connection / credentials (no default)
| var | stage | meaning |
|-----|-------|---------|
| `DATABASE_URL` | both | Postgres DSN |
| `EMBED_API_BASE_URL` | Go | OpenAI-compatible base URL incl. version prefix (SDK appends `embeddings`), e.g. `https://host/v1` |
| `EMBED_API_KEY` | Go | API key |
| `EMBED_MODEL` | Go | model name (e.g. `text-embedding-3-large`) |

### Embedding (Stage 1, Go)
| var | default | meaning |
|-----|---------|---------|
| `EMBED_DIMENSIONS` | `1536` | Matryoshka output dims (≤2000 to keep HNSW on `vector`) |
| `EMBED_BATCH_SIZE` | `200` | inputs per API request |
| `EMBED_CONCURRENCY` | `20` | bounded worker-pool size |
| `EMBED_MAX_TOKENS` | `8191` | input truncation limit |
| `EMBED_MAX_RETRIES` | `5` | bounded retry attempts on 429/5xx |

### Graph build (Stage 2, Go)
| var | default | meaning |
|-----|---------|---------|
| `KNN_K` | `25` | top neighbors per row |
| `SIM_THRESHOLD` | `0.6` | minimum cosine similarity to keep an edge |

### Clustering (Stage 3, Python)
| var | default | meaning |
|-----|---------|---------|
| `LEIDEN_RESOLUTION` | `0.4` | CPM resolution = density/similarity threshold (keep below typical edge weight) |
| `LEIDEN_SEED` | `42` | fixed seed for reproducible runs |

All of `EMBED_DIMENSIONS`, `KNN_K`, `SIM_THRESHOLD`, and `LEIDEN_RESOLUTION` are
expected to be re-tuned against real data during the POC; they must be changeable
without code edits or rebuilds.

## 12. Go data access (sqlc)

All Go database access goes through **sqlc**-generated, type-safe code — no
hand-written SQL strings in Go, except the one-time `CREATE EXTENSION` bootstrap
and the embedded `schema.sql` applied at startup.

- `internal/db/schema.sql` — DDL. Serves double duty: the schema sqlc reads for
  type inference, **and** the script applied at runtime via `go:embed`. It
  includes `CREATE TABLE IF NOT EXISTS controversies (...)` so sqlc knows the
  source table and local dev can bootstrap it; in production that statement is a
  no-op and only the `ALTER ... ADD COLUMN IF NOT EXISTS cluster_id` takes effect.
- `internal/db/query.sql` — named queries (`:many`, `:exec`, `:batchexec`).
- `sqlc.yaml` — `engine: postgresql`, `sql_package: pgx/v5`, output package
  `internal/db/gen` (generated code is committed).
- The `vector` column maps to `pgvector.Vector` **automatically** (sqlc ≥ 1.23
  with pgx/v5 — no type override needed). The pgx vector codec is registered
  per-connection via `pgxvec.RegisterTypes` in the pool's `AfterConnect`; the
  pgvector extension is created on a bootstrap connection *before* the pool is
  built so registration can resolve the `vector` type OID.
- The ~200k-row controversies scan uses **keyset pagination**
  (`WHERE id > $1 ORDER BY id LIMIT $2`) so sqlc's materialized `:many` results
  stay memory-bounded; bulk writes use `:batchexec` (pgx `SendBatch`).
- Python (Stage 3) keeps using `psycopg` directly — sqlc is Go-only.

## 13. Explicitly out of scope (POC)

- Automated tests (per decision: none for the POC).
- Incremental embedding (schema is ready for it via `content_hash`, but every run
  re-embeds in full).
- Cross-run `cluster_id` stability / reconciliation.

## 14. Known limitation — per-group ANN recall vs. latency at scale

A scale-validation run (100k synthetic controversies in 5 groups, 20k planted
duplicate clusters of 5 identical rows) confirmed the pipeline is **functionally
correct and recall is achievable** — at `HNSW_EF_SEARCH=400` it recovered exactly
20,000 clusters with **0 split** (perfect recall), 200k edges, 0 cross-group edges.

But the Stage-2 graph build showed a steep recall/latency tradeoff, because a
**single HNSW index is shared across all business groups** and queried with a
`bg_rmpm_id` filter under relaxed-order iterative scan (most scanned candidates
are filtered out):

| `HNSW_EF_SEARCH` | graph build (100k) | split clusters (lower = better recall) |
|---|---|---|
| 100 (default) | ~74 s | 9 |
| 200 | ~124 s | 1 |
| 400 | ~1865 s (31 min) | 0 |

Implications and notes (historical — the finding that motivated the fix; see
**Resolved** below, which dropped HNSW/`ef_search` entirely):
- Full recall currently requires a high `ef_search`, ~25× slower. Extrapolated to
  1M rows on CPU-only, the graph stage would likely run many hours — tight for a
  daily job. **The default `HNSW_EF_SEARCH=100` favors speed over recall; raise it
  for recall, at a latency cost.** *(Obsolete — the HNSW index is now removed.)*
- The embed-stage timing observed in the test (~167 s/100k) is a **fake-server
  artifact** (pure-Python vector generation), not representative of the real
  embedding API. The graph-stage timing is representative (real pgvector/HNSW).

**Resolved (2026-07-06).** Production is ~207k rows across ~23,919 groups, the
largest under ~10k — not the 1M-with-huge-groups case this section assumed. At
that distribution ANN buys nothing and risks under-returning edges, so Stage 2
now does **exact within-group k-NN** (the HNSW index is dropped entirely). The
scale seed reproduces the gold result — 20,000 clusters, 0 split, 0 cross-group
edges — deterministically. See
`docs/superpowers/specs/2026-07-06-exact-within-group-knn-design.md`.
