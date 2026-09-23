# Verifying the pipeline (embed → graph → clusters)

Two **read-only** query files check the two halves of the pipeline:

- **`inspect_graph.sql`** — the `ingest` stage (embed → similarity graph): are
  strongly-connected controversies really the same / closely-related event, and is
  the edge output structurally sound?
- **`inspect_clusters.sql`** — the clustering stage (`cluster.py` / Leiden): did the
  right controversies get grouped into the same `cluster_id`?

Neither file writes to the database.

## Prerequisites

- The pipeline has run so the tables are populated:
  ```bash
  cd ingest   && go run ./cmd/ingest -stage=all    # embed + graph (+ schema)
  cd ../cluster && uv run python cluster.py         # Leiden clustering (needed for inspect_clusters.sql)
  ```
  Embedding is incremental: a re-run embeds only new or changed rows. Pass
  `-reembed` to truncate and re-embed everything.
- `psql` on PATH and a DSN in `DATABASE_URL`:
  ```bash
  export DATABASE_URL='postgres://postgres:postgres@localhost:5432/controversies?sslmode=disable'
  ```

> **Real data matters.** With the synthetic fake-embedding dev data every edge
> has weight `1.0` (identical text → identical vectors), so the queries are
> "correct but boring". Meaningful verification needs **real embeddings over
> real controversies**, where weights vary and you can judge them.

## Running it

```bash
psql "$DATABASE_URL" -f scripts/inspect_graph.sql
```

Or open the file and run individual queries. Two knobs sit at the top — edit
them before running:

```sql
\set topn 30       -- how many rows for the "top" queries ([1], [5])
\set focus_id 1    -- which controversy id to spot-check in [4]
```

## Reading the output — query by query

The file runs the 7 queries in order. Here is what each one answers and how to
act on it.

### [1] Strongest edges — *the main read*
Columns: `weight, bg_rmpm_id, src_id, src_title, src_body, dst_id, dst_title, dst_body`.

This is where you actually **judge quality**. Read the highest-weight pairs and
ask: *do `src` and `dst` describe the same or a closely-related controversy?*

- **Good:** the top pairs are obviously the same event worded differently.
- **Suspicious:** high weight (say ≥ 0.8) but clearly unrelated topics → the
  embeddings aren't capturing meaning well, or `SIM_THRESHOLD` is too low and
  you're seeing borderline links near the top only because nothing stronger
  exists.

### [2] Weight distribution
Columns: `weight_bucket, edges`. Edge weights bucketed to one decimal.

- **Good:** a spread with a tail toward `1.0` — clear duplicates up high, fewer
  edges as you approach the threshold.
- **Suspicious:** almost everything piled in the lowest bucket just above the
  threshold → `SIM_THRESHOLD` is likely too permissive (you're keeping weak,
  probably-unrelated links). Consider raising it.

### [3] Threshold survival
Columns: `threshold, edges_kept`. How many edges would remain at cutoffs
`0.6 / 0.7 / 0.8 / 0.9`.

Use it to calibrate `SIM_THRESHOLD`: if the count barely drops from `0.6` to
`0.9`, most edges are strong (good); if it collapses, most stored edges are weak.

> **Caveat:** only edges already `≥` the *run's* `SIM_THRESHOLD` are stored, so
> this shows survival **among stored edges** — it can't reveal what's *below*
> the current threshold. To explore lower, re-run `ingest -stage=graph` with a
> smaller `SIM_THRESHOLD` and inspect again.

### [4] Spot-check one controversy
Columns: `weight, neighbor_id, neighbor_title`. Set `\set focus_id <id>` to a
controversy you recognize, then read the neighbors it linked to, strongest
first. Do they make sense? This is the targeted version of [1].

### [5] Degree / hubs
Columns: `controversy_id, bg_rmpm_id, title, degree`. The controversies with the
most incident strong edges.

- A high-degree node can be a **genuine dense cluster** (many real duplicates of
  one big story) — fine.
- Or a **false-positive magnet** — a generic/boilerplate controversy that
  spuriously links to many others. Open a couple of the top hubs and check.

### [6] Per-group summary
Columns: `bg_rmpm_id, nodes, edges, avg_weight, max_weight`. Nodes vs edges per
business group — surfaces isolated groups (`edges = 0`) versus dense ones.
Groups with no edges show `edges = 0` and `NULL` avg/max weight (expected).

### [7] Coverage & invariants — *must all hold*
One row: `controversies, embeddings, missing_embeddings, min_dims, max_dims, cross_group_edges`.

These are hard checks — anything off means a pipeline bug, not a tuning issue:

| column | expected | if not |
|---|---|---|
| `embeddings` vs `controversies` | equal | some rows never embedded — check embed-stage logs for skips |
| `missing_embeddings` | `0` | same as above |
| `min_dims` / `max_dims` | `1536` / `1536` | wrong `EMBED_DIMENSIONS`, or a partial re-embed with mismatched dims |
| `cross_group_edges` | `0` | **grouping leak** — an edge crossed `bg_rmpm_id`; the graph stage's group filter is broken |

## Verdict — "is it working?"

The embed+graph stage is working when:
1. **[7] invariants all hold** (structure is sound), and
2. **[1]** the strong edges are genuinely the same/related controversy, and
3. **[2]** the weight distribution has a sensible spread (not all piled at the
   threshold).

## Acting on bad results

- **Too many weak/unrelated edges** ([2] piled low, [1] top pairs unrelated):
  raise `SIM_THRESHOLD` and re-run `ingest -stage=graph`.
- **Missing obvious duplicates** (a pair you know should link isn't in [4]):
  the threshold may be too high, or `KNN_K` too small (a node's true match fell
  outside its top-K) — lower `SIM_THRESHOLD` / raise `KNN_K` and re-run the
  graph stage. (Stage 2 is exact within-group k-NN, so a missing duplicate is a
  threshold/`KNN_K` issue, not ANN recall.)
- **`cross_group_edges > 0` or dim mismatches** ([7]): that's a code/config bug,
  not tuning — fix the pipeline.

Config knobs live as env vars for the `ingest` binary (`SIM_THRESHOLD`,
`KNN_K`, `EMBED_DIMENSIONS`, …); see
`docs/superpowers/specs/2026-06-23-controversy-grouping-design.md` §11.

Design rationale for these queries:
`docs/superpowers/specs/2026-07-03-graph-inspection-queries-design.md`.

---

# Clustering stage — `inspect_clusters.sql`

`cluster.py` (Leiden) assigns each controversy a `cluster_id`
(`controversies.cluster_id`). Two opposite failure modes to watch for:

- **Over-merging** — one giant cluster swallows distinct controversies. Caught by
  the size distribution [A] / largest clusters [B].
- **Over-splitting** — the same controversy lands in two clusters. Caught by strong
  edges that cross cluster boundaries [D].

```bash
psql "$DATABASE_URL" -f scripts/inspect_clusters.sql
```

Tunables at the top of the file: `\set topn 30`, `\set cluster_id 0` (which cluster
[C] inspects).

## Reading the output — cluster queries

- **[A] Cluster size distribution** (`size, clusters`) — GOOD: mostly `size 1` (unique
  controversies) plus small multi-member clusters. SUSPICIOUS: one huge cluster →
  over-merging (lower `LEIDEN_RESOLUTION`, or raise `SIM_THRESHOLD`).
- **[B] Largest clusters** (`cluster_id, bg_rmpm_id, size, titles`) — the core read: is
  every member of the biggest clusters genuinely the same controversy?
- **[C] Inspect one cluster** — set `:cluster_id`; see all members with body snippets.
- **[D] Strong edges that cross clusters** — the *over-split* check, and the lens the
  graph queries can't give you. High-weight pairs Leiden kept in different clusters;
  the top ones are candidates for two clusters that should be one. (Weak bridges are
  expected.)
- **[E] Within-cluster cohesion** (`internal_edges, min_w, avg_w`) — `internal_edges`
  should be ≥ `size − 1` (members are connected); a low `min_w` flags a cluster held
  together by a weak / chain link.
- **[F] Coverage & invariants** (`unclustered, controversies, clusters,
  cross_group_clusters, standalones`) — hard checks: `unclustered = 0` (every embedded
  controversy got a cluster; non-zero = embedding failures), and
  **`cross_group_clusters = 0`** — a `cluster_id` must never span two `bg_rmpm_id`
  (the global-uniqueness-within-run invariant). Non-zero = code bug.

## Verdict — is the clustering working?

1. **[F]** invariants hold (`cross_group_clusters = 0`, `unclustered = 0`); and
2. **[B]** each multi-member cluster is genuinely one controversy (no over-merge); and
3. **[D]** the top cross-cluster edges are weak / unrelated, not obvious
   same-controversy pairs (no over-split).

## Acting on bad results — clustering

- **Over-merging** (a monster cluster in [A], mixed members in [B]): raise
  `LEIDEN_RESOLUTION` (CPM density threshold) and/or `SIM_THRESHOLD`, then re-run the
  graph + cluster stages.
- **Over-splitting** (strong same-controversy pairs in [D]): lower `LEIDEN_RESOLUTION`
  a little, or check whether `SIM_THRESHOLD` dropped the edge that would have joined
  them; re-run.
- **`cross_group_clusters > 0`, or `unclustered` unexpectedly high** ([F]): a code bug,
  not tuning.

Cluster knobs are env vars for `cluster.py` (`LEIDEN_RESOLUTION`, `LEIDEN_SEED`); see
`docs/superpowers/specs/2026-06-23-controversy-grouping-design.md` §6 and §11.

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
and plausible counts (a standalone `cluster.py` run — one with no
`ingest`-created `GRAPH` row to claim — legitimately reaches `COMPLETE` with
the `ingest`-side config columns left NULL). A run stuck at `EMBEDDING` or
`GRAPH` died in `ingest`;
stuck at `CLUSTERING`, it died in `cluster.py` — the `stage` column tells you
which side to check logs for.

Confirm every clustered controversy is attributed to a run:

```bash
psql "$DATABASE_URL" -c "SELECT count(*) FROM controversies WHERE run_id IS NULL AND cluster_id IS NOT NULL;"
```

Should always be `0`.

Design: `docs/superpowers/specs/2026-08-06-pipeline-run-stats-design.md`.

---

# Visualizing a group or cluster — `cluster/visualize_cluster.py`

The visual follow-through once you have an id from `inspect_clusters.sql` —
useful once `[B]` (largest clusters) or `[D]` (strong edges crossing cluster
boundaries) has flagged something worth looking at *as a shape*, not just
rows. Renders `controversies` as nodes and `controversy_edges` as weighted,
force-directed edges, colored by `cluster_id`.

```bash
cd cluster && uv run python visualize_cluster.py --group <bg_rmpm_id>
cd cluster && uv run python visualize_cluster.py --cluster <cluster_id>
```

- `--group` renders every controversy and edge in one `bg_rmpm_id` — the full
  local picture.
- `--cluster` renders one cluster's members plus their one-hop neighbors
  outside the cluster (dashed/muted), the visual version of `[D]`'s
  over-split check.

Each invocation writes one self-contained, offline HTML file
(`graph_group_<id>.html` / `graph_cluster_<id>.html`) to the current
directory and prints its path — open it directly in a browser, no server, no
network dependency (D3 is vendored, not CDN-loaded).

Design: `docs/superpowers/specs/2026-08-06-visualize-cluster-graph-design.md`.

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

---

# Incremental stability — `run_incremental.sh`

Production reloads controversies daily as a **full reload that preserves
existing ids**. Clusters attached to an analysis (via `analyses_controversies`)
must survive that: they keep their `cluster_id`, keep their members, and may only
**grow** as new near-duplicates arrive. Clusters with no analysis attached carry
no such guarantee and churn freely.

```bash
export DATABASE_URL='postgres://postgres:postgres@localhost:5432/controversies?sslmode=disable'
scripts/run_incremental.sh
```

One command: it starts the fake embedder, seeds a day-1 fixture, runs the full
pipeline, snapshots into `incremental_day1`, applies an INSERT-only day-2 delta,
re-runs, and reports. **Exit code 0 means the guarantee held**; any breach raises
a `[I1]`–`[I5]` exception and exits non-zero.

## What the report shows

- **[1] Pinned clusters, before and after** — `day1_size` vs `today_size` and
  `rows_gained`. A pinned cluster may only grow; shrinking is a bug.
- **[2] Where each new row landed** — whether an addition joined an existing
  pinned cluster or formed a new one. Both outcomes are correct; which one you
  expect depends on the row.
- **[3] Suppressed merges** — pairs of pinned clusters that a strong edge says
  are the same controversy, but which stayed split because both are pinned.
  Expect exactly one (the A/B pair). Growth here on real data is the signal that
  the deferred review table is worth building:
  `docs/future-work/2026-08-29-merge-conflict-review.md`.
- **[4] Unpinned churn** — how many unpinned rows changed cluster. Expected to be
  large. This is the cost of scoping stability to analysed clusters.
- **[5] Coverage** — `unclustered`, `cross_group_clusters`, cluster counts.

## The invariants

| | Checks |
|---|---|
| `[I1]` | Every row whose day-1 cluster was pinned still has that exact `cluster_id` — id preserved *and* co-members not split off |
| `[I2]` | No cluster reuses a day-1 id without being pinned |
| `[I3]` | `unclustered = 0` and `cross_group_clusters = 0` still hold |
| `[I4]` | The bridge row really has edges into both pinned clusters |
| `[I5]` | Those clusters are still separate, and an edge still connects them |

`[I4]` and `[I5]` exist because the merge-conflict case can fail *silently*: if
the bridge row's similarity falls under `SIM_THRESHOLD`, no edge is written, no
conflict arises, and every other check passes while nothing was tested.

## Tuning `SIM_THRESHOLD`

The fixture's geometry is derived, not hardcoded — `scripts/bridge_geometry.py`
reads `SIM_THRESHOLD` and `EMBED_DIMENSIONS` and emits mix expressions that place
cluster B just below the cutoff from A and the bridge row above it on both sides.
Constructible for `SIM_THRESHOLD` up to about `0.85`. Beyond that the script
exits non-zero and the driver prints a prominent `SKIPPED`, dropping `[I4]`/`[I5]`
while every other invariant still runs.

## Scope

Only additions and new business groups are fixtured. Edited and deleted rows are
tolerated by the mechanism but not tested. Embedding is still full every run —
the reload is handled as a full reload.

Design: `docs/superpowers/specs/2026-08-29-incremental-cluster-stability-design.md`.

# Parameter tuning — `run_tuning_e2e.sh`

Tuning `KNN_K`, `SIM_THRESHOLD` and `LEIDEN_RESOLUTION` against a hand-curated
business group is done by the harness in `tune/`; see
[`tune/README.md`](../tune/README.md).

**DEV ONLY.** `run_tuning_e2e.sh` exercises that harness end to end against
compose Postgres and the fake embedder, with a deterministic stub evaluator in
place of an LLM. It seeds `DATABASE_URL` from `tuning_seed.sql` (this **wipes**
it), rebuilds the database named in `TUNING_DATABASE_URL` via
`tune/prepare.sh`, checks that the harness refuses an unprepared database, then
runs the loop and asserts on the result. `tuning_fixture_geometry.py` confirms
first that the fixture's similarities (≈0.81 and ≈0.90) sit between the
thresholds the stub steps through.
