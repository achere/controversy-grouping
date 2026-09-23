# Cluster Membership Stats — Design

**Date:** 2026-08-06
**Status:** Approved (POC)

## 1. Problem

Leiden produces a hard assignment: every controversy gets exactly one
`cluster_id`, with no indication of how strongly it belongs there versus how
close a call the assignment was. There's currently no way to tell, for a given
controversy, whether its cluster membership is a confident near-duplicate
match or a weak, borderline grouping.

This adds two per-controversy stats, both derived from data the pipeline
already computes:

- **`cohesion_score`** — mean cosine-similarity weight of this controversy's
  edges that land *within* its own final cluster (Leiden cuts some edges when
  it splits a group into communities; those cut edges don't count). `NULL` if
  it has no such edges — true standalones, or nodes whose edges were all cut to
  other clusters.
- **`centroid_similarity`** — cosine similarity between this controversy's
  embedding and the mean embedding of all controversies in its cluster.

Leiden itself stays hard-clustering (one `cluster_id` per controversy); these
are confidence signals on that single assignment, not a soft/multi-cluster
membership.

## 2. Schema

```sql
ALTER TABLE controversies ADD COLUMN IF NOT EXISTS cohesion_score REAL;
ALTER TABLE controversies ADD COLUMN IF NOT EXISTS centroid_similarity REAL;
ALTER TABLE controversy_clusters ADD COLUMN IF NOT EXISTS cohesion_score REAL;
ALTER TABLE controversy_clusters ADD COLUMN IF NOT EXISTS centroid_similarity REAL;
```

Both columns are nullable `REAL`, staged on `controversy_clusters` and swapped
onto `controversies` — the same pattern already used for `cluster_id` and
`run_id`.

## 3. `cluster.py` — cohesion, inline in the per-group loop

Computed from `edges` and `partition.membership`, both already in hand inside
the existing per-`bg_rmpm_id` loop — no new queries. For each vertex, average
the weight of edges whose *other* endpoint ended up in the same final
community (edges Leiden cut to a different community are excluded — they
represent pull *away* from this controversy's assigned cluster, not cohesion
within it):

```python
membership = partition.membership
same_cluster_weight = [0.0] * len(vids)
same_cluster_count = [0] * len(vids)
for s, d, w in edges:
    si, di = index[s], index[d]
    if membership[si] == membership[di]:
        same_cluster_weight[si] += float(w); same_cluster_count[si] += 1
        same_cluster_weight[di] += float(w); same_cluster_count[di] += 1

comm_to_cluster = {}
rows = []
for vi, comm in enumerate(membership):
    if comm not in comm_to_cluster:
        comm_to_cluster[comm] = next_cluster_id
        next_cluster_id += 1
    cohesion = same_cluster_weight[vi] / same_cluster_count[vi] if same_cluster_count[vi] else None
    rows.append((vids[vi], comm_to_cluster[comm], run_id, cohesion))

with conn.cursor() as cur:
    cur.executemany(
        "INSERT INTO controversy_clusters (controversy_id, cluster_id, run_id, cohesion_score) "
        "VALUES (%s, %s, %s, %s)", rows)
```

## 4. `cluster.py` — centroid similarity, one SQL pass after the loop

Done entirely in SQL via pgvector's `avg(vector)` aggregate (pgvector ≥ 0.7,
satisfied by the `pgvector/pgvector:pg16` image already in use) — no
embeddings are pulled into Python. Runs once, after all `bg_rmpm_id` groups
have been processed and inserted, before the reset/swap:

```python
conn.execute(
    "UPDATE controversy_clusters cc "
    "SET centroid_similarity = 1 - (ce.embedding <=> centroids.avg_embedding) "
    "FROM controversy_embeddings ce, "
    "(SELECT cc2.cluster_id, avg(ce2.embedding) AS avg_embedding "
    " FROM controversy_clusters cc2 JOIN controversy_embeddings ce2 "
    "   ON ce2.controversy_id = cc2.controversy_id "
    " WHERE cc2.run_id = %s GROUP BY cc2.cluster_id) centroids "
    "WHERE cc.controversy_id = ce.controversy_id AND cc.cluster_id = centroids.cluster_id "
    "AND cc.run_id = %s",
    (run_id, run_id))
```

No index is needed for the `run_id` filters here: `controversy_clusters` is
`TRUNCATE`d at the start of every run, so at this point it holds *only* the
current run's rows — the same reasoning the existing swap query already
relies on.

A standalone cluster's centroid is its own embedding, so its
`centroid_similarity` comes out to `1.0` (correct: it's a perfect match to the
only member of its cluster). This differs from `cohesion_score`, which is
`NULL` for the same standalone — cohesion requires an edge to average, and a
standalone has none.

## 5. Reset + swap

Extended with the two new columns, mirroring the existing `cluster_id`/`run_id`
handling exactly:

```python
conn.execute("UPDATE controversies SET cluster_id = NULL, run_id = NULL, "
             "cohesion_score = NULL, centroid_similarity = NULL")
conn.execute(
    "UPDATE controversies c SET cluster_id = cc.cluster_id, run_id = cc.run_id, "
    "cohesion_score = cc.cohesion_score, centroid_similarity = cc.centroid_similarity "
    "FROM controversy_clusters cc WHERE cc.controversy_id = c.id AND cc.run_id = %s", (run_id,))
```

## 6. Explicitly out of scope

- **Aggregate stats on `pipeline_runs`** (e.g. avg cohesion per run) — not
  needed for this ask; can be added later by reading `controversies`/
  `controversy_clusters` directly.
- **Soft/multi-cluster membership** — Leiden remains hard-clustering; these
  columns score confidence in the single assignment it already makes, not an
  alternative clustering model.
- **Margin vs. next-best cluster** — considered and dropped in favor of
  cohesion + centroid similarity, which are both derivable from data the
  pipeline already computes without re-scoring against other communities.
- **Automated tests** — this project has none by design (§13 of the main
  design doc). Verification is manual, via `psql`.

## 7. Validation

Run `ingest -stage=all` then `cluster.py` end-to-end, then:

```sql
SELECT count(*) FROM controversies WHERE cluster_id IS NOT NULL AND centroid_similarity IS NULL;
-- should be zero: every clustered controversy gets a centroid similarity

SELECT count(*) FROM controversies WHERE cluster_id IS NOT NULL AND cohesion_score IS NULL;
-- non-zero is expected: true standalones and cut-only nodes have no same-cluster edge to average

SELECT cluster_id, count(*), avg(cohesion_score), avg(centroid_similarity)
FROM controversies WHERE cluster_id IS NOT NULL
GROUP BY cluster_id ORDER BY count(*) DESC LIMIT 20;
-- sanity-check: larger/tighter clusters should generally show higher cohesion and centroid similarity
```
