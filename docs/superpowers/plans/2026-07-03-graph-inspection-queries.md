# Graph Inspection Queries Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a read-only SQL inspection file (`scripts/inspect_graph.sql`) to verify the embed+graph stage output — strongest edges with their controversies, weight distribution, coverage, and the within-group invariant.

**Architecture:** A single, self-contained `.sql` file of commented, read-only queries run via `psql -f` (or cherry-picked). No schema change, no pipeline change, no new dependency. Parameterized queries use `psql \set`.

**Tech Stack:** PostgreSQL + pgvector (`vector_dims`); `psql`.

## Global Constraints

- **Read-only.** No `INSERT/UPDATE/DELETE/DDL` — only `SELECT`.
- File path is exactly **`scripts/inspect_graph.sql`**.
- Operates on the existing schema, unchanged: `controversies(id, bg_rmpm_id, title, body, cluster_id)`, `controversy_embeddings(controversy_id, bg_rmpm_id, embedding vector(1536), content_hash, updated_at)`, `controversy_edges(src_id, dst_id, bg_rmpm_id, weight REAL)`.
- Every query is preceded by a comment saying what it checks and what "good"/"suspicious" looks like.
- Parameterized bits use `psql \set` with defaults at the top (`\set topn 30`, `\set focus_id 1`).
- **No automated tests** (project decision) — verification is running the file against the live DB and observing sane shapes.
- Local DB: `DATABASE_URL='postgres://postgres:postgres@localhost:5432/controversies?sslmode=disable'` (Podman container `controversy-db`, currently holds the 5-row synthetic dev dataset with 2 edges at weight 1.0).

## Prerequisites

- `psql` on PATH; the `controversy-db` Podman container running at `localhost:5432`.
- Branch `feat/graph-inspection-queries` is checked out (spec commit `fe26c28` is its tip).

---

### Task 1: Create `scripts/inspect_graph.sql`

**Files:**
- Create: `scripts/inspect_graph.sql`

**Interfaces:** none (standalone SQL run via `psql`).

- [ ] **Step 1: Write the inspection SQL file**

Create `scripts/inspect_graph.sql` with exactly this content:

```sql
-- inspect_graph.sql — read-only inspection of the embed+graph stage output.
--
-- Run the whole file:
--   psql "$DATABASE_URL" -f scripts/inspect_graph.sql
-- Or copy-paste individual queries. Nothing here writes to the database.
--
-- Tunables (edit before running):
\set topn 30
\set focus_id 1

-- [1] STRONGEST EDGES — the core semantic check.
-- Read these: do the two controversies genuinely describe the same / closely
-- related event? GOOD: the highest-weight pairs are clearly the same controversy.
-- SUSPICIOUS: high weight but unrelated topics -> embeddings or threshold need work.
SELECT e.weight,
       e.bg_rmpm_id,
       e.src_id, cs.title AS src_title, left(cs.body, 200) AS src_body,
       e.dst_id, cd.title AS dst_title, left(cd.body, 200) AS dst_body
FROM controversy_edges e
JOIN controversies cs ON cs.id = e.src_id
JOIN controversies cd ON cd.id = e.dst_id
ORDER BY e.weight DESC
LIMIT :topn;

-- [2] WEIGHT DISTRIBUTION — edge weights bucketed to one decimal.
-- GOOD: a spread with a tail toward 1.0. SUSPICIOUS: everything piled just above
-- the threshold -> SIM_THRESHOLD is likely too permissive.
SELECT round(weight::numeric, 1) AS weight_bucket,
       count(*) AS edges
FROM controversy_edges
GROUP BY 1
ORDER BY 1 DESC;

-- [3] THRESHOLD SURVIVAL — how many edges remain at higher cutoffs (calibrate SIM_THRESHOLD).
-- CAVEAT: only edges already >= the run's SIM_THRESHOLD are stored, so this shows
-- survival AMONG STORED EDGES, not what lies below the current threshold. To explore
-- below it, re-run `ingest -stage=graph` with a lower SIM_THRESHOLD.
SELECT t.threshold,
       count(*) FILTER (WHERE e.weight >= t.threshold) AS edges_kept
FROM (VALUES (0.6::real), (0.7), (0.8), (0.9)) AS t(threshold)
CROSS JOIN controversy_edges e
GROUP BY t.threshold
ORDER BY t.threshold;

-- [4] SPOT-CHECK ONE CONTROVERSY (set :focus_id at the top).
-- Its neighbors with titles, strongest first. Pick an id you recognize and judge
-- whether the neighbors it linked to actually make sense.
SELECT e.weight,
       CASE WHEN e.src_id = :focus_id THEN e.dst_id ELSE e.src_id END AS neighbor_id,
       c.title AS neighbor_title
FROM controversy_edges e
JOIN controversies c
  ON c.id = CASE WHEN e.src_id = :focus_id THEN e.dst_id ELSE e.src_id END
WHERE e.src_id = :focus_id OR e.dst_id = :focus_id
ORDER BY e.weight DESC;

-- [5] DEGREE / HUBS — controversies with the most incident strong edges.
-- A very high-degree node may be a genuine dense cluster OR a false-positive magnet.
SELECT n.id AS controversy_id, c.bg_rmpm_id, c.title, count(*) AS degree
FROM (
    SELECT src_id AS id FROM controversy_edges
    UNION ALL
    SELECT dst_id AS id FROM controversy_edges
) n
JOIN controversies c ON c.id = n.id
GROUP BY n.id, c.bg_rmpm_id, c.title
ORDER BY degree DESC
LIMIT :topn;

-- [6] PER-GROUP SUMMARY — nodes vs edges per business group.
-- Surfaces isolated groups (edges = 0) vs dense ones.
SELECT emb.bg_rmpm_id,
       emb.nodes,
       coalesce(edg.edges, 0) AS edges,
       edg.avg_weight,
       edg.max_weight
FROM (
    SELECT bg_rmpm_id, count(*) AS nodes
    FROM controversy_embeddings GROUP BY bg_rmpm_id
) emb
LEFT JOIN (
    SELECT bg_rmpm_id,
           count(*) AS edges,
           round(avg(weight)::numeric, 3) AS avg_weight,
           round(max(weight)::numeric, 3) AS max_weight
    FROM controversy_edges GROUP BY bg_rmpm_id
) edg ON edg.bg_rmpm_id = emb.bg_rmpm_id
ORDER BY edges DESC NULLS LAST;

-- [7] COVERAGE & INVARIANTS — structural sanity. Expect: embeddings == controversies;
-- missing_embeddings = 0; min_dims = max_dims = 1536; cross_group_edges = 0.
SELECT
  (SELECT count(*) FROM controversies)                              AS controversies,
  (SELECT count(*) FROM controversy_embeddings)                     AS embeddings,
  (SELECT count(*) FROM controversies c
     WHERE NOT EXISTS (SELECT 1 FROM controversy_embeddings e
                       WHERE e.controversy_id = c.id))              AS missing_embeddings,
  (SELECT min(vector_dims(embedding)) FROM controversy_embeddings)  AS min_dims,
  (SELECT max(vector_dims(embedding)) FROM controversy_embeddings)  AS max_dims,
  (SELECT count(*) FROM controversy_edges e
     JOIN controversy_embeddings a ON a.controversy_id = e.src_id
     JOIN controversy_embeddings b ON b.controversy_id = e.dst_id
     WHERE a.bg_rmpm_id <> e.bg_rmpm_id
        OR b.bg_rmpm_id <> e.bg_rmpm_id)                            AS cross_group_edges;
```

- [ ] **Step 2: Run the file against the DB and confirm every query executes with sane shapes**

```bash
cd /Users/achere/Code/go/controversy-grouping
export DATABASE_URL='postgres://postgres:postgres@localhost:5432/controversies?sslmode=disable'
psql "$DATABASE_URL" -f scripts/inspect_graph.sql
```

Expected (against the current 5-row synthetic dataset): all 7 queries run with **no error** and return sane shapes —
- [1] up to 2 rows, both `weight` = 1;
- [2] one bucket `1.0 -> 2`;
- [3] four rows `0.6/0.7/0.8/0.9`, each `edges_kept = 2`;
- [4] for `:focus_id = 1`, one neighbor row (id 2) at weight 1;
- [5] a few rows with small `degree`;
- [6] two groups, each `nodes = 2`, `edges = 1` (and one group's third node has no edge);
- [7] `controversies = 5`, `embeddings = 5`, `missing_embeddings = 0`, `min_dims = max_dims = 1536`, `cross_group_edges = 0`.

(The exact row counts depend on the current DB contents; the point is that every query executes and the invariants in [7] hold — especially `cross_group_edges = 0` and `min_dims = max_dims = 1536`.)

- [ ] **Step 3: Commit**

```bash
git add scripts/inspect_graph.sql
git commit -m "feat: add read-only graph inspection queries"
```

---

## Self-Review notes (for the author)

- **Spec coverage:** §3 query set 1–7 → Task 1 Step 1 (each query present and commented). §1 goal (semantic + structural checks) → queries 1/4/5 (semantic) and 6/7 (structural). §5 verification → Task 1 Step 2. §4 out-of-scope (report script, viz/CSV export, schema/pipeline changes) → none added.
- **Read-only:** every statement is a `SELECT` (plus two `\set` psql meta-commands); no writes.
- **Parameter safety:** `:topn` and `:focus_id` are psql variables substituted as integer literals; defaults set at the top.
- **One resolve-at-runtime note:** query [3]'s `edges_kept` reflects only stored edges (≥ the run threshold) — stated in the query's comment, not a gap.
