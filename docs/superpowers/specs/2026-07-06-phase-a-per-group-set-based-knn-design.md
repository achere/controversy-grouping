# Phase A — Per-Group Set-Based k-NN — Design

**Date:** 2026-07-06
**Status:** Approved (POC)

> **Supersedes** §6 ("Phase A — per-group set-based") of
> `2026-07-06-exact-within-group-knn-design.md`. Phase B (merged) made the
> graph build exact by deleting the HNSW index while keeping the per-row query.
> Phase A replaces that per-row query with a single per-group set-based
> statement.

## 1. Context

Phase B leaves Stage 2 issuing **one query per controversy** (~207k in
production): `RunGraph` (`ingest/internal/graph/knn.go`) lists every embedding
node, fans them across a worker pool, and each `processNode` runs
`NearestNeighbors` for one row, then builds/canonicalizes/sorts edges in Go and
batch-inserts them. Phase A collapses this to **one statement per group**
(~24k), computing and inserting each group's edges entirely server-side.

## 2. Why this performs better (and where it does not)

Phase A's real payoff is twofold: it **deletes Go machinery** (the per-node
edge-building, `src<dst` canonicalization, the `(src,dst)` sort, and the batch
path) and it **structurally removes the Phase B deadlock**. On production-shaped
data it is also **faster**:

- **Round-trip collapse.** ~24k statements replace ~207k per-row queries
  (~8–12× fewer), each group planned once and each reference embedding read once
  (via the LATERAL correlation) instead of through a repeated subquery.
- **No edge data on the wire.** Edges never leave Postgres.

The distance compute is unchanged — Σ(group_size²) either way — so the win is
round-trip/planning overhead, which dominates on the many tiny groups that make
up production (98.7% of groups ≤100 rows).

**Where it does not win — and why that is fine.** Phase A pins each group to a
single backend (one statement). A workload of a *few enormous* groups therefore
loses the intra-group parallelism Phase B got from spreading a group's rows
across the worker pool. That is exactly the shape of the *old* 5×20k
`scale_seed` — Phase A's worst case. Production is the opposite (many small
groups keep all workers busy), so this caveat does not apply to real data. It
does mean the validation seed must be production-shaped, or the perf claim never
shows up (see §7).

## 3. Design — per-group `INSERT … SELECT`

`RunGraph` iterates **groups** instead of nodes. The worker pool pulls
`bg_rmpm_id` values and runs one statement per group:

```sql
-- name: ListGroups :many
SELECT DISTINCT bg_rmpm_id FROM controversy_embeddings;

-- name: BuildGroupEdges :exec
INSERT INTO controversy_edges (src_id, dst_id, bg_rmpm_id, weight)
SELECT DISTINCT ON (LEAST(m.controversy_id, nb.controversy_id),
                    GREATEST(m.controversy_id, nb.controversy_id))
       LEAST(m.controversy_id, nb.controversy_id)    AS src_id,
       GREATEST(m.controversy_id, nb.controversy_id) AS dst_id,
       $1                                            AS bg_rmpm_id,
       nb.weight
FROM controversy_embeddings m
CROSS JOIN LATERAL (
    SELECT ce.controversy_id,
           (1.0 - (ce.embedding <=> m.embedding))::real AS weight
    FROM controversy_embeddings ce
    WHERE ce.bg_rmpm_id = $1 AND ce.controversy_id <> m.controversy_id
    ORDER BY ce.embedding <=> m.embedding
    LIMIT $2                       -- KNN_K safety cap
) nb
WHERE m.bg_rmpm_id = $1
  AND nb.weight >= $3              -- SIM_THRESHOLD
ORDER BY LEAST(m.controversy_id, nb.controversy_id),
         GREATEST(m.controversy_id, nb.controversy_id),
         nb.weight DESC
ON CONFLICT (src_id, dst_id) DO NOTHING;
```

Every decision locked down:

- **Semantic equivalence to Phase B.** The LATERAL runs top-k for *every* member,
  so an edge `(u,v)` is produced whenever `u` is in `v`'s top-k **or** `v` is in
  `u`'s top-k — exactly Phase B's OR-symmetrization. `<> $1` self-exclusion,
  `KNN_K` cap, and the `sim ≥ SIM_THRESHOLD` filter all carry over unchanged.
- **Dedup via `DISTINCT ON (LEAST, GREATEST)`.** The `u→v` and `v→u` rows collapse
  deterministically (leading `ORDER BY LEAST, GREATEST, weight DESC` picks the
  survivor). Correctness does **not** depend on bit-identical float weights, nor
  on `ON CONFLICT DO NOTHING`'s murky intra-statement behavior — that clause stays
  only as a cheap cross-run guard.
- **Threshold placement commutes.** A distance cutoff and a top-k-by-distance are
  both distance-prefixes, so filtering after the LIMIT (as shown) is identical to
  Phase B's "top-k then drop sim<threshold." Type note: `weight` is `REAL`, so the
  Go call passes `float32(cfg.SimThreshold)`; the exact generated signature is
  settled at `sqlc generate` time in the plan.
- **Reference subquery collapses** to `m.embedding` in the LATERAL correlation —
  one fewer scan per member than Phase B's twin `(SELECT embedding … WHERE
  controversy_id = $1)` lookups.
- **Deadlock removed structurally.** Every edge belongs to exactly one group and
  every group to exactly one worker, so workers never contend for the same edge
  row. Phase B's `(src,dst)` sort (Task 1b) and the `sort` import are deleted; no
  lock-ordering discipline is needed.

## 4. Code churn

| file | change |
|------|--------|
| `ingest/internal/db/query.sql` | **remove** `NearestNeighbors`, `ListEmbeddingNodes`, `InsertEdge`; **add** `ListGroups`, `BuildGroupEdges`. Keep `TruncateEdges`, `CountEdges`. |
| `ingest/internal/db/gen/*` | regenerate (`sqlc generate`) — drops the removed query/batch code, adds the two new ones. |
| `ingest/internal/graph/knn.go` | `RunGraph` iterates `ListGroups` and calls `BuildGroupEdges` per group under the existing errgroup pool. **Delete** `processNode`, the sim/canonicalize/sort logic, and the `sort` import. |

The worker-pool + `gCtx` structure and the `CountEdges` end-of-run log are
unchanged. `KNN_K` and `SIM_THRESHOLD` remain the only tuning knobs.

## 5. Rejected alternative — A1 (SELECT edges to Go, batch-insert)

Return each group's edges to Go and batch-insert them. This keeps the Go-side
edge-building and the deadlock-prone double-insert, and still moves edge data
over the wire — strictly more code for no benefit once the whole computation can
live in one statement. Rejected.

## 6. Concurrency & transaction shape

Each `BuildGroupEdges` is one statement = one implicit transaction; the pool runs
up to `EMBED_CONCURRENCY` of them at once. Because groups own disjoint edge PKs,
concurrent inserters never wait on each other's rows (no deadlock, no meaningful
lock contention). The largest group's statement materializes up to
`group_size × KNN_K` candidate rows before `DISTINCT ON`; at the seed's 3k
maximum that is ≤75k rows — trivial.

## 7. Validation seed — production-shaped (replaces `scripts/scale_seed.sql`)

The old seed (100k rows / 5 groups × 20k) is Phase A's **worst** case and hides
the perf win. Replace it with a production-shaped seed that keeps the proven
construction — blocks of **5 identical-text rows** become clean 5-cliques (the
fake embedder maps each distinct text to an independent random unit vector, so
distinct texts sit ~24σ below the 0.6 threshold; identical texts sit at sim 1.0)
— redistributed across a production-shaped group-size distribution via a
group-spec CTE:

```sql
WITH group_spec(bg, sz) AS (
    SELECT g, 5   FROM generate_series(1, 20000) g          -- band D: ≤100
    UNION ALL
    SELECT g, 150 FROM generate_series(20001, 21000) g      -- band C: 100–1k
    UNION ALL
    SELECT bg, sz FROM (VALUES
        (21001,3000),(21002,2500),(21003,2000),(21004,2000),(21005,1500),
        (21006,1500),(21007,1500),(21008,1500),(21009,1500),(21010,1500)
    ) b(bg, sz)                                             -- band B: >1k
),
rows AS (
    SELECT s.bg, row_number() OVER (PARTITION BY s.bg) AS rn
    FROM group_spec s CROSS JOIN LATERAL generate_series(1, s.sz) r
)
INSERT INTO controversies (id, bg_rmpm_id, title, body)
SELECT row_number() OVER (), bg,
       'cluster ' || bg || '-' || ((rn-1)/5),
       'body '    || bg || '-' || ((rn-1)/5)
FROM rows;
```

All sizes are multiples of 5, so every planted cluster is exactly a 5-clique
(C(5,2)=10 edges), giving a **closed-form expected result**:

| band | groups | size each | rows | clusters | edges |
|------|-------:|----------:|-----:|---------:|------:|
| ≤100 | 20,000 | 5 | 100,000 | 20,000 | 200,000 |
| 100–1k | 1,000 | 150 | 150,000 | 30,000 | 300,000 |
| >1k (worst 3k) | 10 | 1.5k–3k | 18,500 | 3,700 | 37,000 |
| **total** | **21,010** | | **268,500** | **53,700** | **537,000** |

Distribution mirrors production (measured: 98.7% of groups ≤100 rows, a thin
mid-band, a handful >1k, none huge).

## 8. Validation — three-part gate (manual; POC no-tests decision, original §13)

1. **Correctness** — `ingest/internal/db/dev_seed.sql` smoke, then the full
   pipeline on the new seed must reproduce the closed-form: **53,700 clusters,
   537,000 edges, 0 split, 0 cross-group edges.**
2. **Equivalence** — run Phase B (current `main`) and Phase A on the same seed;
   results identical. Both must also equal the closed-form, so a shared bug
   cannot hide behind B==A.
3. **Performance** — measured wall-clock of Stage 2 (graph build) under Phase A
   **<** Phase B on this seed. This is the claim the design makes; the plan
   measures it rather than asserting it.

## 9. Doc updates

- This document supersedes §6 of `2026-07-06-exact-within-group-knn-design.md`;
  add a one-line pointer there.
- Update the stale seed description in that doc's §7 and in `scripts/README.md`
  (the seed is no longer "100k / 5 groups × 20k"; new shape + closed-form numbers).
- Original spec §14's historical gold block stays as-is (it describes the old
  seed at that time).

## 10. Out of scope / forward guard

- Everything already out of scope in original §13 (automated tests, incremental
  embedding, cross-run `cluster_id` stability) remains so.
- The §9 forward guard from the exact-within-group-knn design still holds:
  revisit approximate search only if a single group ever exceeds ~50k rows.
  Because Phase A pins a group to one backend, that boundary is also where
  per-group serialization would start to matter — well beyond the measured max.
