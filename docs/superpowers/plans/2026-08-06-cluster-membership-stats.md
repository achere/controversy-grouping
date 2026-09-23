# Cluster Membership Stats Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add two per-controversy confidence stats for its Leiden cluster assignment — `cohesion_score` (mean weight of its edges that stay within its own final cluster) and `centroid_similarity` (cosine similarity to its cluster's mean embedding) — persisted on `controversies` alongside `cluster_id`.

**Architecture:** Two nullable `REAL` columns are added to both `controversy_clusters` (staging) and `controversies` (final), mirroring how `cluster_id`/`run_id` already flow through that staging-then-swap pattern. `cluster.py` computes `cohesion_score` inline during its existing per-`bg_rmpm_id` Leiden loop (from data it already has: `edges` and `partition.membership`), computes `centroid_similarity` in one SQL pass after the loop using pgvector's `avg(vector)` aggregate, then carries both through the existing reset/swap statements.

**Tech Stack:** Python (`uv`) `cluster/cluster.py` using `psycopg` directly; PostgreSQL 16 + pgvector (`pgvector/pgvector:pg16`, compose) — `avg(vector)` requires pgvector ≥ 0.7, satisfied by that image. Schema lives in `ingest/internal/db/schema.sql` (Go module) even though only Python writes these columns, because that file is the single source of truth for all DDL, applied via `ingest -stage=schema`.

**Spec:** `docs/superpowers/specs/2026-08-06-cluster-membership-stats-design.md`

## Global Constraints

- **POC — NO automated tests** (project-wide decision; spec §6). Validation is **manual**, via `psql` against a real or seeded database. Do not add a test framework.
- **Leiden stays hard-clustering.** These columns are confidence signals on the single `cluster_id` assignment, not an alternative soft-clustering model — do not change how `cluster_id` itself is computed.
- **`cohesion_score` is `NULL`, never `0`, when a controversy has no same-cluster edge** (true standalones, or nodes whose edges were all cut to other clusters) — `0` would misleadingly read as "measured and found to be zero cohesion" rather than "no edge to measure."
- **`centroid_similarity` is computed entirely in SQL** via pgvector's `avg(vector)` aggregate and the `<=>` cosine-distance operator — do not pull embeddings into Python or add a numpy dependency.
- **Do all implementation on a feature branch**, never on `main`.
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
- **`dev_seed.sql` shape** (used for validation below): 5 controversies — rows 1 & 2 share identical `title`+`body` in `bg_rmpm_id=100`, row 3 is distinct in the same group, rows 4 & 5 share identical `title`+`body` in `bg_rmpm_id=200`. The fake embed server (`scripts/fake_embed_server.py`) maps identical input text to an *identical* embedding vector deterministically, so rows 1&2 and rows 4&5 each get cosine similarity 1.0 to each other and land in the same cluster; row 3 is a standalone.

---

### Task 1: Schema — `cohesion_score`, `centroid_similarity` columns

Add the two nullable columns to `controversy_clusters` and `controversies`. Self-contained and verifiable via `ingest -stage=schema` + `\d`, independent of any Python code change.

**Files:**
- Modify: `ingest/internal/db/schema.sql`

**Interfaces:**
- Consumes: nothing new.
- Produces (for Task 2): `controversy_clusters.cohesion_score REAL`, `controversy_clusters.centroid_similarity REAL`, `controversies.cohesion_score REAL`, `controversies.centroid_similarity REAL` — all nullable, no defaults.

- [ ] **Step 1: Add the four `ALTER TABLE` statements to `ingest/internal/db/schema.sql`**

After line 16 (`ALTER TABLE controversies ADD COLUMN IF NOT EXISTS run_id BIGINT;`), add:

```sql
ALTER TABLE controversies ADD COLUMN IF NOT EXISTS cohesion_score REAL;
ALTER TABLE controversies ADD COLUMN IF NOT EXISTS centroid_similarity REAL;
```

After the `controversy_clusters` table's closing `);` (currently line 46), add:

```sql
ALTER TABLE controversy_clusters ADD COLUMN IF NOT EXISTS cohesion_score REAL;
ALTER TABLE controversy_clusters ADD COLUMN IF NOT EXISTS centroid_similarity REAL;
```

The file's `controversies` and `controversy_clusters` blocks should now read:

```sql
CREATE TABLE IF NOT EXISTS controversies (
    id         BIGINT PRIMARY KEY,
    bg_rmpm_id BIGINT NOT NULL,
    title      TEXT   NOT NULL,
    body       TEXT   NOT NULL
);
ALTER TABLE controversies ADD COLUMN IF NOT EXISTS cluster_id BIGINT;
-- Business-group display name (e.g. "TESLA INC"). Exists in production; the
-- ALTER is a no-op there. Stripped from embed input so the vector encodes the
-- event, not the group-constant company name.
ALTER TABLE controversies ADD COLUMN IF NOT EXISTS bg_rmpm_name TEXT;
ALTER TABLE controversies ADD COLUMN IF NOT EXISTS run_id BIGINT;
ALTER TABLE controversies ADD COLUMN IF NOT EXISTS cohesion_score REAL;
ALTER TABLE controversies ADD COLUMN IF NOT EXISTS centroid_similarity REAL;
```

```sql
CREATE TABLE IF NOT EXISTS controversy_clusters (
    controversy_id BIGINT NOT NULL,
    cluster_id     BIGINT NOT NULL,
    run_id         BIGINT NOT NULL,
    PRIMARY KEY (controversy_id, run_id)
);
ALTER TABLE controversy_clusters ADD COLUMN IF NOT EXISTS cohesion_score REAL;
ALTER TABLE controversy_clusters ADD COLUMN IF NOT EXISTS centroid_similarity REAL;
```

- [ ] **Step 2: Apply the schema to a live DB**

```bash
podman machine start
podman compose up -d db
cd ingest && go run ./cmd/ingest -stage=schema && cd ..
```
Expected: log line `schema applied`.

- [ ] **Step 3: Verify the columns structurally**

```bash
psql "$DATABASE_URL" -c "\d controversies" | grep -E "cohesion_score|centroid_similarity"
psql "$DATABASE_URL" -c "\d controversy_clusters" | grep -E "cohesion_score|centroid_similarity"
```
Expected: both commands print two rows each, `cohesion_score | real |` and `centroid_similarity | real |`.

- [ ] **Step 4: Commit**

```bash
git add ingest/internal/db/schema.sql
git commit -m "feat: cohesion_score + centroid_similarity columns"
```

---

### Task 2: Wire `cluster.py` to compute and persist both stats

Compute `cohesion_score` inline in the existing per-group Leiden loop, `centroid_similarity` in one SQL pass after the loop, and carry both through the existing reset/swap.

**Files:**
- Modify: `cluster/cluster.py`

**Interfaces:**
- Consumes: `controversy_clusters.cohesion_score`, `controversy_clusters.centroid_similarity`, `controversies.cohesion_score`, `controversies.centroid_similarity` (Task 1).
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

    The claim is a single atomic UPDATE ... WHERE run_id = (SELECT ... FOR
    UPDATE SKIP LOCKED) RETURNING, not a separate SELECT-then-UPDATE — two
    concurrent cluster.py runs must not both claim the same row (only
    concurrencyPolicy: Forbid prevents that for the CronJob path; a manual
    re-run during tuning is not protected by it).

    Committed immediately on its own connection, separately from the big
    clustering transaction below: that transaction doesn't commit until the
    very end, so if this update were part of it, no other session could ever
    observe stage='CLUSTERING' while the run is in progress, and a mid-run
    crash would roll it back to 'GRAPH' — indistinguishable from unclaimed.
    """
    with psycopg.connect(dsn, autocommit=True) as conn:
        row = conn.execute(
            "UPDATE pipeline_runs SET stage = 'CLUSTERING' "
            "WHERE run_id = ("
            "  SELECT run_id FROM pipeline_runs WHERE stage = 'GRAPH' "
            "  ORDER BY started_at DESC LIMIT 1 FOR UPDATE SKIP LOCKED"
            ") RETURNING run_id").fetchone()
        if row:
            return row[0]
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

            membership = partition.membership
            # Per-vertex mean weight of edges that stay within its final cluster;
            # edges Leiden cut to a different community don't count toward cohesion.
            same_cluster_weight = [0.0] * len(vids)
            same_cluster_count = [0] * len(vids)
            for s, d, w in edges:
                si, di = index[s], index[d]
                if membership[si] == membership[di]:
                    fw = float(w)
                    same_cluster_weight[si] += fw
                    same_cluster_count[si] += 1
                    same_cluster_weight[di] += fw
                    same_cluster_count[di] += 1

            comm_to_cluster = {}
            rows = []
            for vi, comm in enumerate(membership):
                if comm not in comm_to_cluster:
                    comm_to_cluster[comm] = next_cluster_id
                    next_cluster_id += 1
                # NULL (not 0) when there's no same-cluster edge to average:
                # true standalones, and nodes whose edges were all cut elsewhere.
                cohesion = (same_cluster_weight[vi] / same_cluster_count[vi]
                            if same_cluster_count[vi] else None)
                rows.append((vids[vi], comm_to_cluster[comm], run_id, cohesion))

            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO controversy_clusters "
                    "(controversy_id, cluster_id, run_id, cohesion_score) "
                    "VALUES (%s, %s, %s, %s)", rows)

        # Cluster-centroid similarity, computed once over the whole run (not
        # per group): avg(embedding) grouped by cluster_id, then each member's
        # cosine similarity to its own cluster's centroid. Done in SQL via
        # pgvector's avg(vector) aggregate so no embeddings are pulled into
        # Python. controversy_clusters was TRUNCATEd above, so it holds only
        # this run's rows — the run_id filters below don't need an index.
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

        # Reset all cluster_ids (and run_ids) to NULL before the swap so that
        # rows absent from this run (e.g. embedding failures) end up NULL
        # rather than keeping a stale id from a previous run that could
        # collide with a fresh cluster.
        conn.execute(
            "UPDATE controversies SET cluster_id = NULL, run_id = NULL, "
            "cohesion_score = NULL, centroid_similarity = NULL")

        # Atomic swap into the source table.
        conn.execute(
            "UPDATE controversies c SET cluster_id = cc.cluster_id, run_id = cc.run_id, "
            "cohesion_score = cc.cohesion_score, centroid_similarity = cc.centroid_similarity "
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

- [ ] **Step 2: Functional smoke test — full pipeline on `dev_seed`**

```bash
podman compose up -d db
EMBED_DIMENSIONS=1536 python3 scripts/fake_embed_server.py &   # if not already running
cd ingest && go run ./cmd/ingest -stage=schema && cd ..
psql "$DATABASE_URL" -f ingest/internal/db/dev_seed.sql
cd ingest && go run ./cmd/ingest -stage=all && cd ..
cd cluster && uv run python cluster.py && cd ..
```
Expected: `cluster.py` prints `run <run_id>: 3 clusters across 2 groups` (rows 1&2 identical → one cluster, row 3 alone → standalone cluster, rows 4&5 identical → one cluster), no error.

- [ ] **Step 3: Verify `cohesion_score` and `centroid_similarity` per the known `dev_seed` shape**

```bash
psql "$DATABASE_URL" -c "SELECT id, cluster_id, round(cohesion_score::numeric, 3) AS cohesion, round(centroid_similarity::numeric, 3) AS centroid FROM controversies ORDER BY id;"
```
Expected exactly:
- Row 3 (the standalone): `cohesion` is `NULL`, `centroid = 1.000`.
- Rows 1, 2, 4, 5 (each in a 2-member identical-text cluster): `cohesion = 1.000` and `centroid = 1.000` — the fake embed server maps identical text to an identical vector, so both the paired edge weight and the centroid similarity come out to (approximately, given `REAL` rounding) exactly 1.0.
- Rows 1&2 share the same `cluster_id`; rows 4&5 share a different `cluster_id`; row 3's `cluster_id` is distinct from both.

- [ ] **Step 4: Verify the coverage invariant — every clustered controversy has both stats attributable or explainably NULL**

```bash
psql "$DATABASE_URL" -c "SELECT count(*) FROM controversies WHERE cluster_id IS NOT NULL AND centroid_similarity IS NULL;"
```
Expected: `0` — every clustered controversy gets a centroid similarity (a cluster always contains at least its own member, so the aggregate never comes up empty).

```bash
psql "$DATABASE_URL" -c "SELECT count(*) FROM controversies WHERE cluster_id IS NOT NULL AND cohesion_score IS NULL;"
```
Expected: `1` in this seed (row 3, the standalone) — non-zero is expected in general; it should equal the count of true standalones plus any node whose edges were all cut to other clusters.

- [ ] **Step 5: Commit**

```bash
git add cluster/cluster.py
git commit -m "feat: cluster.py computes cohesion_score and centroid_similarity"
```

---

### Task 3: Document the new stats

Add a short section to the existing manual-verification README, consistent with how `pipeline_runs` and the clustering inspection queries are already documented there.

**Files:**
- Modify: `scripts/README.md`

**Interfaces:**
- Consumes: nothing (documentation only).
- Produces: nothing (terminal task).

- [ ] **Step 1: Append a new section to `scripts/README.md`**

Add at the end of the file, after the existing "Run stats — `pipeline_runs`" section:

```markdown
---

# Cluster membership stats — `cohesion_score`, `centroid_similarity`

Every clustered controversy also carries two confidence signals on its
`cluster_id` assignment (Leiden itself stays hard-clustering — a controversy
belongs to exactly one cluster; these just say how confidently):

- **`cohesion_score`** — mean weight of this controversy's edges that stay
  within its own final cluster (edges Leiden cut to a different community
  don't count). `NULL` for true standalones and for any node whose edges were
  all cut elsewhere — there's no same-cluster edge to average.
- **`centroid_similarity`** — cosine similarity between this controversy's
  embedding and the mean embedding of all controversies in its cluster.
  Always populated for a clustered row, since a cluster always contains at
  least its own member (a standalone's centroid is its own embedding, so it
  scores `1.0`).

Spot-check a cluster's internal consistency:

```bash
psql "$DATABASE_URL" -c "
SELECT id, cluster_id, cohesion_score, centroid_similarity
FROM controversies WHERE cluster_id = :cluster_id ORDER BY id;"
```

A low `cohesion_score` or `centroid_similarity` on an otherwise multi-member
cluster flags a borderline member — worth a manual look via
`scripts/inspect_clusters.sql` ([C] inspect one cluster) to judge whether it's
genuinely the same controversy as the rest of the cluster.

Design: `docs/superpowers/specs/2026-08-06-cluster-membership-stats-design.md`.
```

- [ ] **Step 2: Commit**

```bash
git add scripts/README.md
git commit -m "docs: document cohesion_score and centroid_similarity"
```

---

## Notes for the executor

- Tasks are sequential and share live-DB state: Task 2's Step 2 needs Task 1's schema already applied; Task 3 is documentation-only and has no runtime dependency, but should land after Task 2 so the docs describe shipped behavior.
- Keep the fake embed server running across Task 2's steps; kill it (`kill %1` or `pkill -f fake_embed_server`) when validation is done.
- If a live run ever shows `centroid_similarity` noticeably off `1.0` for an exact-duplicate pair in `dev_seed`, suspect a bug in the centroid `UPDATE` (e.g. joining across the wrong `run_id`) before suspecting the embedding server — its determinism (identical text → identical vector) is a fixed property, not something this change touches.
