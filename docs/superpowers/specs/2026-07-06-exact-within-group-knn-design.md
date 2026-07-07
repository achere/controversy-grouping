# Exact Within-Group k-NN — Design

**Date:** 2026-07-06
**Status:** Approved (POC)

> **Supersedes** the "recommended future fix" in
> `2026-06-23-controversy-grouping-design.md` §14. That section deferred a
> **per-partition HNSW** fix for a feared *1M-rows-with-huge-groups* world.
> Production measurement (below) shows the opposite distribution, so the fix is
> not partitioning — it is **dropping approximate search entirely** in favor of
> exact within-group k-NN.

## 1. Problem

Stage 2 builds a per-business-group k-NN similarity graph by querying a **single
global HNSW index** with a `bg_rmpm_id` filter under relaxed-order iterative scan
(`ingest/internal/db/query.sql` `NearestNeighbors`; GUCs in
`ingest/internal/db/db.go`). §14 of the original spec documented two problems with
this at scale:

1. **Latency/recall tradeoff** — a selective group filter over the shared index
   forces a high `hnsw.ef_search` for good recall, ~25× slower.
2. **Silent edge loss** — "a selective group filter … can make relaxed-order
   iterative scan under-return neighbors for small groups."

## 2. Measurement (what production actually looks like)

Run against production `controversies`:

```sql
WITH g AS (SELECT bg_rmpm_id, count(*) AS n FROM controversies GROUP BY bg_rmpm_id)
SELECT CASE WHEN n<=100 THEN '<=100' WHEN n<=1000 THEN '101-1k'
            WHEN n<=10000 THEN '1k-10k' ELSE '>10k' END AS band,
       count(*) AS groups, sum(n) AS rows
FROM g GROUP BY band ORDER BY band;
```

| band | groups | rows | share of groups | share of rows |
|------|-------:|-----:|----------------:|--------------:|
| ≤100 | 23,612 | 124,566 | 98.7% | 60.3% |
| 101–1k | 298 | 69,519 | 1.25% | 33.6% |
| 1k–10k | 9 | 12,597 | 0.04% | 6.1% |
| **total** | **23,919** | **206,682** | | |

Key facts: **~207k rows**, **23,919 groups**, average group ≈ 8.6 rows, **no group
exceeds ~10k**, and **98.7% of groups have ≤100 rows**.

## 3. Why exact search wins here

At this distribution, ANN is the wrong tool:

- **HNSW earns nothing on tiny groups.** Exact k-NN over a ≤100-row group is
  instant and 100% accurate; 98.7% of groups are this size.
- **The real pain is selectivity, not group size.** Filtering the global HNSW
  walk to 1-of-24,000 groups discards almost every candidate it visits — and
  (per §14) can under-return real edges *right now*.
- **Exact is cheap at this scale.** Work is Σ(group_size²) distance computations,
  bounded above by Σ(max_size_in_band × rows_in_band) ≈ 2×10⁸ comparisons,
  dominated by the 9 groups in the 1k–10k band (realistically far less — those 9
  average ~1,400 rows, not 10k). On CPU with pgvector's SIMD distance that is
  seconds-to-a-minute and **parallelizes across the existing worker pool**.
- **Perfect recall, deterministic**, and it **deletes machinery** rather than
  adding it (no index build in Stage 1, no `ef_search` tuning knob).

Approaches considered and rejected:

- **LIST partition per group** — ~24,000 partitions + HNSW indexes recreated each
  run. Dead on arrival.
- **HASH-fixed-N partitioning** — over-engineered; still filters within each
  partition; adds machinery for no benefit once exact already gives perfect
  recall cheaply.

## 4. Decision

**Drop approximate search from Stage 2.** Delivered in two phases:

- **Phase B (now)** — a minimal deletion that makes the existing query exact.
- **Phase A (follow-up, separate plan)** — consolidate to a per-group set-based
  query that removes the ~207k per-row round trips.

## 5. Phase B — exact now (minimal deletion)

Removing the HNSW index makes the *unchanged* `NearestNeighbors` query
(`ORDER BY embedding <=> ref … LIMIT k` with `WHERE bg_rmpm_id = $2`) plan as an
**exact** scan: the planner uses `idx_embeddings_bg` to select the group's rows,
computes true cosine distance to the reference, sorts, and takes the top-k.

Changes:

| file | change |
|------|--------|
| `ingest/internal/db/schema.sql:21-22` | remove `idx_embeddings_hnsw`. **Keep `idx_embeddings_bg`** — now load-bearing (selects each group's rows). |
| `ingest/internal/db/db.go:38-44` | remove `hnsw.ef_search` and `hnsw.iterative_scan` GUCs from `AfterConnect`. |
| `ingest/internal/db/db.go:55-69` + `ingest/internal/embed/runner.go:32-35,107-111` | remove `DropEmbeddingIndex` / `CreateEmbeddingIndex` and their calls (Stage 1 no longer builds an index). |
| `ingest/internal/config/config.go:21,37` | retire `HNSWEFSearch` / `HNSW_EF_SEARCH`. |

**Untouched:** `NearestNeighbors`, the per-node worker loop, `KNN_K`,
`SIM_THRESHOLD`, and the symmetrize/dedup-to-`src<dst` logic. The query text does
not change — only its execution plan, because the index is gone.

**One `knn.go` fix (found during validation):** exact search's slower queries
exposed a latent deadlock — each undirected edge is inserted by both endpoints'
workers, and at default concurrency overlapping batches inserted in different
orders form a lock cycle. `processNode` now sorts each edge batch by
`(src_id, dst_id)` before insert, giving all workers a consistent lock-acquisition
order (deadlock-free). No signature change.

Cost of B relative to A: keeps **one query per controversy (~207k round trips)**;
each re-scans its group and re-runs the reference-embedding subquery. Raw distance
compute is identical to A; the extra cost is round-trip/planning overhead (a few
minutes) that is immaterial for a once-daily job.

## 6. Phase A — per-group set-based (planned follow-up)

> **Implemented (2026-07-06).** Superseded by
> `2026-07-06-phase-a-per-group-set-based-knn-design.md`, which is the
> authoritative design. This section is the original sketch.

Consolidate the graph build so each group is computed once:

- Add `ListGroups` — `SELECT DISTINCT bg_rmpm_id FROM controversy_embeddings`
  (mirrors `cluster.py:31`).
- Replace the per-node query with a **per-group `LATERAL` exact top-k**: for each
  member of the group, its `KNN_K` nearest neighbors within the group by exact
  cosine distance, filtered to `weight ≥ SIM_THRESHOLD`.
- Keep `KNN_K` as a **safety cap** — bounds edge output if a group is
  pathologically dense (many mutual near-duplicates), while preserving current
  semantics. Symmetrize + dedup to `src<dst` as today.
- Rework `knn.go` to iterate **groups** instead of nodes; the worker pool issues
  one statement per group (~24k) instead of one per row (~207k).

Phase A gets its own writing-plans cycle after Phase B lands and is validated.

## 7. Validation (manual — per the POC no-tests decision, original spec §13)

- **`ingest/internal/db/dev_seed.sql`** — functional smoke: edges and clusters
  still produced correctly end to end.
- **`scripts/scale_seed.sql`** (production-shaped: ~268.5k rows / 21,010 groups —
  20,000 groups ≤100 rows, 1,000 groups of 150, 10 groups 1.5k–3k; all planted as
  5-row duplicate clusters) — the pass/fail check. The pipeline must reproduce the
  closed-form **53,700 clusters, 537,000 edges, 0 split, 0 cross-group edges**.

## 8. Configuration & doc updates

- Remove `HNSW_EF_SEARCH` from `config.go` and from the original spec §11 config
  table.
- Retain `KNN_K` and `SIM_THRESHOLD` (still the tuning knobs).
- Update original spec §14 to reference this document (limitation **resolved**,
  not deferred).

## 9. Forward-looking guard

Revisit approximate search only if a single `bg_rmpm_id` group ever exceeds
**~50k rows**, where Σ(group_size²) compute crosses into minutes-per-group. At the
measured distribution (max <10k) that boundary is far off.

## 10. Out of scope

- Everything already out of scope in the original spec §13 (automated tests,
  incremental embedding, cross-run `cluster_id` stability) remains so.
- Phase A implementation — designed here, planned and built separately.
