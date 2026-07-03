# Graph Inspection Queries — Design

**Date:** 2026-07-03
**Status:** Approved
**Type:** Verification / observability tooling (read-only; no pipeline or schema change)

## 1. Goal

A curated, read-only SQL file — **`scripts/inspect_graph.sql`** — to verify the
**embed + graph stage** (Stages 1–2, the `ingest` binary) on real data. Two things
to confirm by eye:

1. **Semantically meaningful?** The strongest edges should connect controversies
   that are genuinely the same / closely related. You read the top edges (with
   titles + body snippets) and judge.
2. **Structurally sane?** Every controversy embedded; every edge stays within its
   `bg_rmpm_id`; vectors are the right shape.

Run via `psql -f scripts/inspect_graph.sql` against a populated database, or
cherry-pick individual queries.

## 2. Context

Relevant tables (unchanged by this work):
- `controversies(id, bg_rmpm_id, title, body, cluster_id)`
- `controversy_embeddings(controversy_id, bg_rmpm_id, embedding vector(1536), content_hash, updated_at)`
- `controversy_edges(src_id, dst_id, bg_rmpm_id, weight REAL)` — `weight` = cosine
  similarity (`1 - cosine distance`); stored only where similarity ≥ the run's
  `SIM_THRESHOLD`; `src_id < dst_id`; within-group by construction.

The current DB holds only **synthetic dev data** (all edges weight 1.0), so these
queries are boring there but must still run cleanly. Real verification requires
real embeddings — the user loads that data separately; the queries operate on
whatever is populated.

## 3. Deliverable: `scripts/inspect_graph.sql`

One read-only SQL file. Every query is preceded by a comment stating **what it
checks** and **what "good" vs "suspicious" looks like**. The file runs top-to-
bottom with `psql -f`, and individual queries can be copy-pasted. Parameterized
queries use `psql \set` with a sensible default at the top of the file
(e.g. `\set topn 30`, `\set focus_id 1`).

### Query set

**Semantic quality**
1. **Top-N strongest edges** — join `controversy_edges` to `controversies` twice
   (src and dst); output `weight`, `bg_rmpm_id`, and `title` + `left(body,200)` for
   both endpoints, ordered by `weight DESC`, limited to `:topn`. The core "strong
   edges → which controversies" read.
2. **Weight distribution** — histogram of edge `weight` (e.g. bucketed to one
   decimal), count per bucket. A pile-up at the low end near the threshold hints
   the threshold is too permissive.
3. **Threshold survival** — count of edges with `weight ≥ 0.6 / 0.7 / 0.8 / 0.9`,
   to help calibrate `SIM_THRESHOLD`. Comment notes the caveat: only edges already
   ≥ the run's threshold are stored, so this shows survival *among stored edges*,
   not what lies below the current threshold.
4. **Spot-check one controversy** — for `:focus_id`, list its incident edges with
   the neighbor's `title` and `weight`, ordered by weight. Pick an id you
   recognize and judge whether its neighbors make sense.
5. **Degree / hubs** — controversies with the most incident edges (union of src and
   dst), ordered desc. A very high-degree node may be a real dense cluster or a
   false-positive magnet worth eyeballing.

**Structural sanity**
6. **Per-group summary** — per `bg_rmpm_id`: node count (from embeddings), edge
   count, avg/max edge weight; surfaces isolated vs dense groups.
7. **Coverage & invariants** — `embeddings count` vs `controversies count`;
   controversies with no embedding row; `min/max vector_dims = 1536`; and the
   **cross-group-edge count**, which must be **0** (every edge's endpoints share
   the edge's `bg_rmpm_id`).

## 4. Out of scope (YAGNI / deferred)

- A report script that runs and formats these (approach B).
- Graph export to GraphML/CSV for Gephi/Cytoscape/pyvis (approach C) — an easy
  follow-up if the visual view is wanted later.
- Any schema change, pipeline change, or new dependency. This is read-only SQL.
- Loading real data (the user handles that).

## 5. Verification

Run `psql -f scripts/inspect_graph.sql` against the current synthetic DB: every
query executes without error and returns sensible shapes — 2 edges at weight 1.0,
cross-group-edge count 0, `embeddings count == controversies count (5)`,
`vector_dims` 1536. On real data, query 1 (top strongest edges) is read and judged
manually; the rest quantify distribution/coverage.
