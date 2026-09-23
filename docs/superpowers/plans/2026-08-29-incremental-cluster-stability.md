# Incremental Cluster Stability Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make cluster ids survive the daily full reload for clusters attached to an analysis, and add a day-1 → day-2 harness that proves it.

**Architecture:** Leiden still runs unchanged per business group. A new pure module, `cluster/stability.py`, maps Leiden's communities onto final cluster ids: rows whose previous cluster contained an analysed controversy are forced back to that cluster id, other rows in the same community attach to the pinned cluster they most resemble, and everything else gets a fresh id from a counter seeded above every id ever used. A shell driver seeds a fixture twice, runs the pipeline twice, and asserts the guarantee in SQL.

**Tech Stack:** Python 3.12 (`uv`, `psycopg`, `igraph`, `leidenalg`), Go 1.x (`pgx`, `sqlc`), PostgreSQL 16 + `pgvector`, `psql`, bash.

**Design spec:** `docs/superpowers/specs/2026-08-29-incremental-cluster-stability-design.md` — read it before starting. Every section reference below (§4, §6.2, …) points there.

## Global Constraints

- **`SIM_THRESHOLD` default `0.6`, `KNN_K` default `25`, `EMBED_DIMENSIONS` default `1536`, `LEIDEN_RESOLUTION` default `0.4`, `LEIDEN_SEED` default `42`.** Read from the environment; never hardcode a value that the environment supplies.
- **No new runtime dependencies.** `cluster/pyproject.toml` gains nothing. Tests use the standard library `unittest` module only. `scripts/*.py` must run under bare `python3` with no venv and no third-party imports.
- **`scripts/` is dev-only.** Every file created there carries a `DEV ONLY` / `Do NOT run in production` comment, matching `dev_seed.sql` and `scale_seed.sql`.
- **`cluster_id` is `BIGINT` and globally unique within a run.** A value is never shared by two clusters, even across business groups. `cross_group_clusters = 0` and `unclustered = 0` must keep holding.
- **A cluster never spans two `bg_rmpm_id`.** Anything that could pull a cluster across groups is a bug.
- **Determinism.** Two runs over identical data must produce identical cluster ids. That requires ordered iteration everywhere: groups by `bg_rmpm_id`, vertices by `controversy_id`.
- **`DATABASE_URL`** is the DSN for every `psql` and `psycopg` call, e.g. `postgres://postgres:postgres@localhost:5432/controversies?sslmode=disable`.

## A note on tests

The spec's §7 says the project adds no automated tests. **This plan deviates for
the pure module only**, and the spec has been amended to match: `assign_cluster_ids`
carries the entire guarantee, its rules interact subtly, and verifying it solely
through a full database round-trip would be poor test design. The tests use
stdlib `unittest`, so no dependency is added and the constraint the spec actually
cared about is preserved. Everything else in this plan is still verified the way
this repo verifies things — by running the pipeline and reading SQL output.

---

## File Structure

| File | Status | Responsibility |
|---|---|---|
| `ingest/internal/db/schema.sql` | modify | Add `analyses_controversies` |
| `cluster/stability.py` | create | Pure `assign_cluster_ids` — the whole guarantee |
| `cluster/test_stability.py` | create | stdlib `unittest` cover for the above |
| `cluster/cluster.py` | modify | Load prior state, call the pure pass, fix counter/cohesion/count |
| `scripts/fake_embed_server.py` | modify | `.strip()` inputs; `\|MIX\|` weighted-blend vectors |
| `scripts/bridge_geometry.py` | create | Derive fixture mix weights from `SIM_THRESHOLD` |
| `scripts/test_fixture_geometry.py` | create | stdlib `unittest`; asserts derived geometry against the real embedder |
| `scripts/incremental_seed_day1.sql` | create | Day-1 fixture + analysis pins |
| `scripts/incremental_seed_day2.sql` | create | Day-2 additions, INSERT-only |
| `scripts/inspect_incremental.sql` | create | Report + hard invariants |
| `scripts/run_incremental.sh` | create | One-command driver |
| `scripts/README.md` | modify | Document the harness |

---

### Task 1: `analyses_controversies` table

**Files:**
- Modify: `ingest/internal/db/schema.sql:5-11` (append after the `controversies` block)

**Interfaces:**
- Produces: table `analyses_controversies (analysis_id BIGINT, controversy_id BIGINT)`, read by Task 3 and seeded by Task 6.

Background: `schema.sql` is embedded into the Go binary via `//go:embed` (`ingest/internal/db/db.go:16-17`) and applied on every `ingest` start by `ApplySchema`. Production already has the real table, so `CREATE TABLE IF NOT EXISTS` is a no-op there and bootstraps it locally — the same convention the `controversies` block at the top of the file already uses.

- [ ] **Step 1: Write the failing check**

Start the database if it is not running, then confirm the table is absent:

```bash
docker compose up -d db
psql "$DATABASE_URL" -c "SELECT count(*) FROM analyses_controversies;"
```

Expected: FAIL with `ERROR:  relation "analyses_controversies" does not exist`.

- [ ] **Step 2: Add the table to the schema**

Insert immediately after the `ALTER TABLE controversies ADD COLUMN IF NOT EXISTS centroid_similarity REAL;` line:

```sql
-- Source table. In production this already exists, so CREATE is a no-op;
-- locally it bootstraps the table. A controversy listed here is "pinned": the
-- cluster it belongs to keeps its cluster_id and its members across runs.
-- See docs/superpowers/specs/2026-08-29-incremental-cluster-stability-design.md
CREATE TABLE IF NOT EXISTS analyses_controversies (
    analysis_id    BIGINT NOT NULL,
    controversy_id BIGINT NOT NULL,
    PRIMARY KEY (analysis_id, controversy_id)
);
CREATE INDEX IF NOT EXISTS idx_ac_controversy ON analyses_controversies (controversy_id);
```

- [ ] **Step 3: Apply the schema and verify the check passes**

```bash
cd ingest && go run ./cmd/ingest -stage=schema
psql "$DATABASE_URL" -c "SELECT count(*) FROM analyses_controversies;"
```

Expected: `schema applied`, then a count of `0`.

- [ ] **Step 4: Verify re-applying is idempotent**

```bash
cd ingest && go run ./cmd/ingest -stage=schema
```

Expected: `schema applied` again, no error. (This is what proves the production no-op path is safe.)

- [ ] **Step 5: Commit**

```bash
git add ingest/internal/db/schema.sql
git commit -m "feat: analyses_controversies table for cluster pinning"
```

---

### Task 2: `cluster/stability.py` — the pure assignment pass

**Files:**
- Create: `cluster/stability.py`
- Test: `cluster/test_stability.py`

**Interfaces:**
- Produces: `assign_cluster_ids(vids, membership, edges, prior, pinned_clusters, next_id) -> (labels, next_id)`, called by Task 3.
  - `vids: list[int]` — controversy ids, index-aligned with `membership`
  - `membership: list[int]` — Leiden community index per vertex
  - `edges: list[tuple[int, int, float]]` — `(src_id, dst_id, weight)` for this group
  - `prior: dict[int, int]` — `controversy_id -> previous run's cluster_id`
  - `pinned_clusters: set[int]` — previous cluster ids containing a pinned row, **for this group only**
  - `next_id: int` — next free global cluster id
  - returns `(labels: list[int], next_id: int)`, `labels` index-aligned with `vids`

This module is pure: no database, no I/O, no globals. It follows `cluster/graph_data.py`, which is the existing precedent for a pure module in this package.

The three rules, from spec §4, applied per vertex in order:

1. `prior[v]` is in `pinned_clusters` → label is that cluster id. Unconditional, overrides Leiden.
2. Otherwise, if `v`'s Leiden community contains any rule-1 vertex → attach to the pinned cluster with the highest **mean weight of `v`'s edges into that cluster's members**; ties break to the lowest cluster id; a cluster `v` has no edge into scores `0.0`.
3. Otherwise → a fresh id from `next_id`, shared with the other rule-3 vertices in the same community.

- [ ] **Step 1: Write the failing tests**

Create `cluster/test_stability.py`:

```python
"""Unit cover for the pure cluster-id assignment pass. Standard library only.

Run from cluster/:  uv run python -m unittest test_stability -v
"""
import unittest

from stability import assign_cluster_ids


class TestAssignClusterIds(unittest.TestCase):

    def test_no_prior_state_assigns_fresh_ids_per_community(self):
        """First-ever run: everything falls to rule 3, one id per community."""
        labels, next_id = assign_cluster_ids(
            vids=[1, 2, 3], membership=[0, 0, 1], edges=[(1, 2, 1.0)],
            prior={}, pinned_clusters=set(), next_id=100)
        self.assertEqual(labels, [100, 100, 101])
        self.assertEqual(next_id, 102)

    def test_unpinned_prior_is_ignored(self):
        """A prior cluster with no analysis attached carries no guarantee."""
        labels, next_id = assign_cluster_ids(
            vids=[1, 2], membership=[0, 0], edges=[(1, 2, 1.0)],
            prior={1: 7, 2: 7}, pinned_clusters=set(), next_id=100)
        self.assertEqual(labels, [100, 100])
        self.assertEqual(next_id, 101)

    def test_pinned_members_keep_their_cluster_id(self):
        """Rule 1: the pinned cluster's id survives instead of being reminted."""
        labels, next_id = assign_cluster_ids(
            vids=[1, 2], membership=[0, 0], edges=[(1, 2, 1.0)],
            prior={1: 7, 2: 7}, pinned_clusters={7}, next_id=100)
        self.assertEqual(labels, [7, 7])
        self.assertEqual(next_id, 100)  # no fresh id consumed

    def test_pinned_members_split_by_leiden_are_forced_back_together(self):
        """Rule 1 overrides Leiden: co-members cannot be split off."""
        labels, _ = assign_cluster_ids(
            vids=[1, 2, 3], membership=[0, 1, 1], edges=[],
            prior={1: 7, 2: 7, 3: 7}, pinned_clusters={7}, next_id=100)
        self.assertEqual(labels, [7, 7, 7])

    def test_new_row_joins_the_pinned_cluster_in_its_community(self):
        """Rule 2: an addition is identified as part of an existing cluster."""
        labels, next_id = assign_cluster_ids(
            vids=[1, 2, 9], membership=[0, 0, 0],
            edges=[(1, 2, 1.0), (1, 9, 0.9), (2, 9, 0.9)],
            prior={1: 7, 2: 7}, pinned_clusters={7}, next_id=100)
        self.assertEqual(labels, [7, 7, 7])
        self.assertEqual(next_id, 100)

    def test_new_row_outside_any_pinned_community_gets_a_fresh_id(self):
        """Rule 3: an addition unlike anything existing forms a new cluster."""
        labels, next_id = assign_cluster_ids(
            vids=[1, 2, 9], membership=[0, 0, 1],
            edges=[(1, 2, 1.0)],
            prior={1: 7, 2: 7}, pinned_clusters={7}, next_id=100)
        self.assertEqual(labels, [7, 7, 100])
        self.assertEqual(next_id, 101)

    def test_bridged_pinned_clusters_stay_split(self):
        """The merge conflict: pins win, both ids survive, no merge happens."""
        labels, _ = assign_cluster_ids(
            vids=[1, 2, 4, 5], membership=[0, 0, 0, 0],
            edges=[(1, 2, 1.0), (4, 5, 1.0), (2, 4, 0.9)],
            prior={1: 7, 2: 7, 4: 12, 5: 12},
            pinned_clusters={7, 12}, next_id=100)
        self.assertEqual(labels, [7, 7, 12, 12])

    def test_bridge_row_attaches_to_the_more_similar_pinned_cluster(self):
        """Rule 2's comparison, not its tiebreak, decides: 9 is closer to 12."""
        labels, _ = assign_cluster_ids(
            vids=[1, 4, 9], membership=[0, 0, 0],
            edges=[(1, 9, 0.70), (4, 9, 0.95)],
            prior={1: 7, 4: 12}, pinned_clusters={7, 12}, next_id=100)
        self.assertEqual(labels, [7, 12, 12])

    def test_attachment_uses_mean_not_total_edge_weight(self):
        """Cluster 7 has more edges; cluster 12 has the stronger ones."""
        labels, _ = assign_cluster_ids(
            vids=[1, 2, 3, 4, 9], membership=[0, 0, 0, 0, 0],
            edges=[(1, 9, 0.70), (2, 9, 0.70), (3, 9, 0.70), (4, 9, 0.95)],
            prior={1: 7, 2: 7, 3: 7, 4: 12}, pinned_clusters={7, 12}, next_id=100)
        self.assertEqual(labels[4], 12)

    def test_exact_tie_breaks_to_the_lowest_cluster_id(self):
        labels, _ = assign_cluster_ids(
            vids=[1, 4, 9], membership=[0, 0, 0],
            edges=[(1, 9, 0.9), (4, 9, 0.9)],
            prior={1: 12, 4: 7}, pinned_clusters={7, 12}, next_id=100)
        self.assertEqual(labels[2], 7)

    def test_vertex_with_no_edge_into_any_pinned_cluster_breaks_to_lowest(self):
        """Reachable only indirectly: scores 0.0 against all, falls to the tiebreak."""
        labels, _ = assign_cluster_ids(
            vids=[1, 4, 8, 9], membership=[0, 0, 0, 0],
            edges=[(1, 8, 0.9), (4, 8, 0.9), (8, 9, 0.9)],
            prior={1: 12, 4: 7}, pinned_clusters={7, 12}, next_id=100)
        self.assertEqual(labels[3], 7)

    def test_edge_direction_does_not_matter(self):
        """Edges are stored once as (least, greatest); both endpoints must score."""
        labels, _ = assign_cluster_ids(
            vids=[9, 1], membership=[0, 0], edges=[(1, 9, 0.9)],
            prior={1: 7}, pinned_clusters={7}, next_id=100)
        self.assertEqual(labels, [7, 7])

    def test_fresh_ids_do_not_reuse_a_preserved_pinned_id(self):
        labels, next_id = assign_cluster_ids(
            vids=[1, 9], membership=[0, 1], edges=[],
            prior={1: 7}, pinned_clusters={7}, next_id=100)
        self.assertEqual(labels, [7, 100])
        self.assertEqual(next_id, 101)

    def test_empty_group(self):
        labels, next_id = assign_cluster_ids(
            vids=[], membership=[], edges=[],
            prior={}, pinned_clusters=set(), next_id=100)
        self.assertEqual(labels, [])
        self.assertEqual(next_id, 100)

    def test_prior_row_whose_cluster_is_pinned_in_another_group_is_not_honoured(self):
        """pinned_clusters is per-group, so a group-hopping row falls through."""
        labels, next_id = assign_cluster_ids(
            vids=[1], membership=[0], edges=[],
            prior={1: 7}, pinned_clusters=set(), next_id=100)
        self.assertEqual(labels, [100])
        self.assertEqual(next_id, 101)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the tests to verify they fail**

```bash
cd cluster && uv run python -m unittest test_stability -v
```

Expected: FAIL — `ModuleNotFoundError: No module named 'stability'`.

- [ ] **Step 3: Write the implementation**

Create `cluster/stability.py`:

```python
"""Pure mapping from Leiden communities to final cluster ids, honouring
clusters pinned by an analysis. No DB access, no I/O.

Design: docs/superpowers/specs/2026-08-29-incremental-cluster-stability-design.md
"""


def assign_cluster_ids(vids, membership, edges, prior, pinned_clusters, next_id):
    """Map this group's Leiden communities onto final cluster ids.

    vids            list[int]  — controversy ids, index-aligned with membership
    membership      list[int]  — Leiden community index per vertex
    edges           list[(src_id, dst_id, weight)] — this group's edges
    prior           dict[int, int] — controversy_id -> previous run's cluster_id
    pinned_clusters set[int]   — previous cluster ids containing a pinned row,
                                 restricted to THIS group (see the design's
                                 "Group membership is assumed immutable")
    next_id         int        — next free global cluster id

    Returns (labels, next_id); labels is index-aligned with vids.
    """
    index = {v: i for i, v in enumerate(vids)}
    labels = [None] * len(vids)

    # Rule 1 — a member of a pinned cluster keeps that cluster, whatever Leiden
    # decided. This is what stops a pinned cluster splitting or being relabelled.
    for i, v in enumerate(vids):
        p = prior.get(v)
        if p is not None and p in pinned_clusters:
            labels[i] = p

    # Which pinned clusters are present in each Leiden community.
    comm_pinned = {}
    for i, comm in enumerate(membership):
        if labels[i] is not None:
            comm_pinned.setdefault(comm, set()).add(labels[i])

    # For each not-yet-labelled vertex, accumulate (sum, count) of its edge
    # weights into each pinned cluster, so rule 2 can compare means.
    into = {}
    for s, d, w in edges:
        si, di = index[s], index[d]
        fw = float(w)
        for a, b in ((si, di), (di, si)):
            if labels[a] is None and labels[b] is not None:
                acc = into.setdefault(a, {}).setdefault(labels[b], [0.0, 0])
                acc[0] += fw
                acc[1] += 1

    # Rules 2 and 3. Iterating vids in order keeps fresh-id assignment
    # reproducible across runs over identical data.
    comm_fresh = {}
    for i, comm in enumerate(membership):
        if labels[i] is not None:
            continue
        candidates = comm_pinned.get(comm)
        if candidates:
            scores = into.get(i, {})

            def rank(cluster_id, scores=scores):
                acc = scores.get(cluster_id)
                mean = acc[0] / acc[1] if acc else 0.0
                # Highest mean first; ties to the lowest cluster id.
                return (-mean, cluster_id)

            labels[i] = min(candidates, key=rank)
        else:
            if comm not in comm_fresh:
                comm_fresh[comm] = next_id
                next_id += 1
            labels[i] = comm_fresh[comm]

    return labels, next_id
```

- [ ] **Step 4: Run the tests to verify they pass**

```bash
cd cluster && uv run python -m unittest test_stability -v
```

Expected: PASS, 15 tests, `OK`.

- [ ] **Step 5: Commit**

```bash
git add cluster/stability.py cluster/test_stability.py
git commit -m "feat: pure cluster-id assignment pass honouring pinned clusters"
```

---

### Task 3: Wire stability into `cluster.py`

**Files:**
- Modify: `cluster/cluster.py:56-63` (counter base, prior/pinned loads, group ordering)
- Modify: `cluster/cluster.py:69-71` (vertex ordering)
- Modify: `cluster/cluster.py:89-119` (call the pass, cohesion from final labels)
- Modify: `cluster/cluster.py:154-162` (`clusters_count`)

**Interfaces:**
- Consumes: `assign_cluster_ids` from Task 2; `analyses_controversies` from Task 1.
- Produces: `controversies.cluster_id` values that persist across runs for pinned clusters — the property Task 7 asserts.

Four existing behaviours break the moment ids are preserved (spec §5). All four are fixed here.

- [ ] **Step 1: Add the import**

At the top of `cluster/cluster.py`, after `import psycopg`:

```python
from stability import assign_cluster_ids
```

- [ ] **Step 2: Seed the counter above every id ever used, and load prior state**

Replace lines 56-63:

```python
    next_cluster_id = 0
    groups = 0

    with psycopg.connect(dsn, autocommit=False) as conn:
        conn.execute("TRUNCATE controversy_clusters")

        bgs = [r[0] for r in conn.execute(
            "SELECT DISTINCT bg_rmpm_id FROM controversy_embeddings").fetchall()]
```

with:

```python
    groups = 0

    with psycopg.connect(dsn, autocommit=False) as conn:
        conn.execute("TRUNCATE controversy_clusters")

        # Fresh ids start above every id ever minted, so they can never collide
        # with a preserved pinned id. Read before the reset near the end of this
        # transaction, which is what clears cluster_id.
        next_cluster_id = conn.execute(
            "SELECT COALESCE(MAX(cluster_id), -1) + 1 FROM controversies").fetchone()[0]

        # Last completed run's assignment, and which of those clusters are
        # pinned by an analysis. Keyed per group: a controversy that changed
        # bg_rmpm_id must not drag its old cluster into the new group, which
        # would break the cross-group invariant.
        prior = dict(conn.execute(
            "SELECT id, cluster_id FROM controversies "
            "WHERE cluster_id IS NOT NULL").fetchall())
        pinned_by_bg = {}
        for bg, cid in conn.execute(
                "SELECT c.bg_rmpm_id, c.cluster_id FROM controversies c "
                "JOIN analyses_controversies ac ON ac.controversy_id = c.id "
                "WHERE c.cluster_id IS NOT NULL "
                "GROUP BY 1, 2").fetchall():
            pinned_by_bg.setdefault(bg, set()).add(cid)

        # ORDER BY so two runs over identical data mint identical fresh ids.
        bgs = [r[0] for r in conn.execute(
            "SELECT DISTINCT bg_rmpm_id FROM controversy_embeddings "
            "ORDER BY bg_rmpm_id").fetchall()]
```

- [ ] **Step 3: Order vertices deterministically**

Replace the `vids` query at lines 69-71:

```python
            vids = [r[0] for r in conn.execute(
                "SELECT controversy_id FROM controversy_embeddings WHERE bg_rmpm_id = %s",
                (bg,)).fetchall()]
```

with:

```python
            vids = [r[0] for r in conn.execute(
                "SELECT controversy_id FROM controversy_embeddings "
                "WHERE bg_rmpm_id = %s ORDER BY controversy_id",
                (bg,)).fetchall()]
```

- [ ] **Step 4: Call the pass and compute cohesion from the final labels**

Replace lines 89-119 (from `membership = partition.membership` through the `cur.executemany(...)` block) with:

```python
            # Map Leiden's communities onto final cluster ids, preserving any
            # cluster an analysis has pinned. Must happen before cohesion below:
            # cohesion is about the FINAL cluster, not Leiden's raw community.
            labels, next_cluster_id = assign_cluster_ids(
                vids, partition.membership, edges, prior,
                pinned_by_bg.get(bg, set()), next_cluster_id)

            # Per-vertex mean weight of edges that stay within its final cluster;
            # edges crossing into a different cluster don't count toward cohesion.
            same_cluster_weight = [0.0] * len(vids)
            same_cluster_count = [0] * len(vids)
            for s, d, w in edges:
                si, di = index[s], index[d]
                if labels[si] == labels[di]:
                    fw = float(w)
                    same_cluster_weight[si] += fw
                    same_cluster_count[si] += 1
                    same_cluster_weight[di] += fw
                    same_cluster_count[di] += 1

            rows = []
            for vi in range(len(vids)):
                # NULL (not 0) when there's no same-cluster edge to average:
                # true standalones, and nodes whose edges all leave the cluster.
                cohesion = (same_cluster_weight[vi] / same_cluster_count[vi]
                            if same_cluster_count[vi] else None)
                rows.append((vids[vi], labels[vi], run_id, cohesion))

            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO controversy_clusters "
                    "(controversy_id, cluster_id, run_id, cohesion_score) "
                    "VALUES (%s, %s, %s, %s)", rows)
```

- [ ] **Step 5: Fix `clusters_count`**

`next_cluster_id` is no longer a count once the counter starts above zero. Replace lines 154-162:

```python
        conn.execute(
            "UPDATE pipeline_runs SET stage = 'COMPLETE', completed_at = now(), "
            "leiden_resolution = %s, leiden_seed = %s, clusters_count = %s, groups_count = %s "
            "WHERE run_id = %s",
            (resolution, seed, next_cluster_id, groups, run_id))

        conn.commit()

    print(f"run {run_id}: {next_cluster_id} clusters across {groups} groups")
```

with:

```python
        clusters_count = conn.execute(
            "SELECT count(DISTINCT cluster_id) FROM controversy_clusters "
            "WHERE run_id = %s", (run_id,)).fetchone()[0]

        conn.execute(
            "UPDATE pipeline_runs SET stage = 'COMPLETE', completed_at = now(), "
            "leiden_resolution = %s, leiden_seed = %s, clusters_count = %s, groups_count = %s "
            "WHERE run_id = %s",
            (resolution, seed, clusters_count, groups, run_id))

        conn.commit()

    print(f"run {run_id}: {clusters_count} clusters across {groups} groups")
```

- [ ] **Step 6: Verify the no-prior-state path still works**

With no pins and no prior clusters the behaviour must match today's. Run the existing dev seed end to end:

```bash
python3 scripts/fake_embed_server.py &
export EMBED_API_BASE_URL=http://localhost:8080
cd ingest && go run ./cmd/ingest -stage=schema
psql "$DATABASE_URL" -f ingest/internal/db/dev_seed.sql
psql "$DATABASE_URL" -c "TRUNCATE analyses_controversies;"
psql "$DATABASE_URL" -c "UPDATE controversies SET cluster_id = NULL;"
cd ingest && go run ./cmd/ingest -stage=all
cd ../cluster && uv run python cluster.py
```

Expected: `run <id>: 3 clusters across 2 groups`. The 5 dev-seed rows form `{1,2}`, `{3}`, `{4,5}`.

- [ ] **Step 7: Verify a second run with no pins still churns (nothing is preserved yet)**

```bash
cd ingest && go run ./cmd/ingest -stage=all
cd ../cluster && uv run python cluster.py
psql "$DATABASE_URL" -c "SELECT id, cluster_id FROM controversies ORDER BY id;"
```

Expected: still 3 clusters, but the ids are *higher than the first run's* — the counter is now seeded above the previous maximum. Nothing is pinned, so nothing is preserved. This confirms the counter base works.

- [ ] **Step 8: Verify pinning preserves ids**

```bash
psql "$DATABASE_URL" -c "INSERT INTO analyses_controversies VALUES (1, 1);"
psql "$DATABASE_URL" -c "SELECT id, cluster_id FROM controversies ORDER BY id;"  # note row 1's cluster_id
cd ingest && go run ./cmd/ingest -stage=all
cd ../cluster && uv run python cluster.py
psql "$DATABASE_URL" -c "SELECT id, cluster_id FROM controversies ORDER BY id;"
```

Expected: rows 1 and 2 keep the exact `cluster_id` they had before this run; rows 3, 4, 5 get fresh higher ids.

- [ ] **Step 9: Re-run the unit tests and commit**

```bash
cd cluster && uv run python -m unittest test_stability -v
```

Expected: PASS, 15 tests.

```bash
git add cluster/cluster.py
git commit -m "feat: preserve pinned cluster ids across runs"
```

---

### Task 4: `|MIX|` support in the fake embedder

**Files:**
- Modify: `scripts/fake_embed_server.py:13-20`
- Test: `scripts/test_fixture_geometry.py` (created here, extended in Task 5)

**Interfaces:**
- Produces: `vector_for(text)` accepting `w1*token1|MIX|w2*token2`, returning the normalized weighted sum of the parts' vectors. Consumed by Tasks 5 and 6.

Why: the server maps text to a *random* unit vector, so two distinct texts sit at cosine ≈ 0 and only byte-identical text ever produces an edge. Every fixture cluster is a clique of exact duplicates, and the merge-conflict case cannot be expressed at all (spec §6.1).

`.strip()` matters because `buildInput` (`ingest/internal/embed/runner.go:120-129`) produces `title + "\n\n" + body`, so a fixture row with an empty body embeds `"spill\n\n"` — which must hash identically to the bare token `"spill"` named inside a mix expression. Existing seeds have no leading or trailing whitespace, so stripping is a no-op for them.

- [ ] **Step 1: Write the failing tests**

Create `scripts/test_fixture_geometry.py`:

```python
"""DEV ONLY. Cover for the fake embedder's mix support and the derived fixture
geometry. Standard library only — no venv needed.

Run from the repo root:  python3 -m unittest discover -s scripts -v
"""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fake_embed_server import vector_for


def dot(u, v):
    return sum(a * b for a, b in zip(u, v))


class TestVectorFor(unittest.TestCase):

    def test_deterministic(self):
        self.assertEqual(vector_for("spill"), vector_for("spill"))

    def test_unit_length(self):
        self.assertAlmostEqual(dot(vector_for("spill"), vector_for("spill")), 1.0, places=6)

    def test_surrounding_whitespace_is_ignored(self):
        """A row with an empty body embeds "spill\\n\\n"; it must match "spill"."""
        self.assertEqual(vector_for("spill\n\n"), vector_for("spill"))

    def test_distinct_tokens_are_near_orthogonal(self):
        self.assertLess(abs(dot(vector_for("spill"), vector_for("bonus"))), 0.2)

    def test_mix_is_unit_length(self):
        v = vector_for("0.6*spill|MIX|0.8*bonus")
        self.assertAlmostEqual(dot(v, v), 1.0, places=6)

    def test_mix_leans_toward_the_heavier_part(self):
        v = vector_for("0.9*spill|MIX|0.1*bonus")
        self.assertGreater(dot(v, vector_for("spill")), dot(v, vector_for("bonus")))

    def test_mix_reproduces_the_requested_cosines(self):
        """Near-orthogonal parts, so cos to each part is its normalized weight."""
        wa, wb = 0.6, 0.8
        v = vector_for(f"{wa}*spill|MIX|{wb}*bonus")
        self.assertAlmostEqual(dot(v, vector_for("spill")), wa, delta=0.1)
        self.assertAlmostEqual(dot(v, vector_for("bonus")), wb, delta=0.1)

    def test_mix_part_without_a_weight_defaults_to_one(self):
        self.assertEqual(vector_for("spill|MIX|bonus"), vector_for("1*spill|MIX|1*bonus"))

    def test_mix_parts_tolerate_surrounding_whitespace(self):
        self.assertEqual(vector_for(" 0.6*spill |MIX| 0.8*bonus \n\n"),
                         vector_for("0.6*spill|MIX|0.8*bonus"))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the tests to verify they fail**

```bash
python3 -m unittest discover -s scripts -v
```

Expected: FAIL — `test_surrounding_whitespace_is_ignored`, all `test_mix_*` tests fail (mix text is hashed as one opaque string).

- [ ] **Step 3: Implement strip + mix**

Replace `vector_for` in `scripts/fake_embed_server.py` (lines 13-20):

```python
def vector_for(text: str):
    """Deterministic unit vector for `text`.

    Surrounding whitespace is stripped so a fixture row with an empty body
    ("spill\\n\\n") matches the bare token ("spill") named inside a mix.

    A mix expression — "0.87*spill|MIX|0.49*bonus" — returns the normalized
    weighted sum of its parts' vectors, which is how the incremental fixture
    expresses near-duplicates rather than only exact duplicates. Weights are
    floats and default to 1. See scripts/bridge_geometry.py.
    """
    text = text.strip()
    if "|MIX|" in text:
        acc = [0.0] * DIM
        for part in text.split("|MIX|"):
            weight, _, token = part.strip().partition("*")
            if not token:
                weight, token = "1", weight
            v = vector_for(token)
            w = float(weight)
            for i in range(DIM):
                acc[i] += w * v[i]
        norm = sum(x * x for x in acc) ** 0.5 or 1.0
        return [x / norm for x in acc]

    seed = int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big")
    rng = random.Random(seed)
    v = [rng.gauss(0, 1) for _ in range(DIM)]
    norm = sum(x * x for x in v) ** 0.5 or 1.0
    return [x / norm for x in v]
```

- [ ] **Step 4: Run the tests to verify they pass**

```bash
python3 -m unittest discover -s scripts -v
```

Expected: PASS, 9 tests, `OK`.

- [ ] **Step 5: Verify the existing seeds are unaffected**

Stripping must be a no-op for `dev_seed.sql` and `scale_seed.sql` rows, which have non-empty title and body:

```bash
python3 -c "
import sys; sys.path.insert(0,'scripts')
from fake_embed_server import vector_for
s='Factory waste spill\n\nA chemical spill occurred at the plant in 2021.'
print('unchanged:', vector_for(s) == vector_for(s.strip()))
print('no MIX token:', '|MIX|' not in s)"
```

Expected: `unchanged: True`, `no MIX token: True`.

- [ ] **Step 6: Commit**

```bash
git add scripts/fake_embed_server.py scripts/test_fixture_geometry.py
git commit -m "feat: |MIX| weighted-blend vectors in the dev embedder"
```

---

### Task 5: `scripts/bridge_geometry.py` — derive the fixture from `SIM_THRESHOLD`

**Files:**
- Create: `scripts/bridge_geometry.py`
- Modify: `scripts/test_fixture_geometry.py` (append a second test class)

**Interfaces:**
- Consumes: `vector_for` from Task 4 (tests only).
- Produces: `derive(threshold, dim) -> dict | None` with keys `cos_ab`, `b_title`, `bridge_title`; and a CLI printing `FIXTURE_B_TITLE=...` / `FIXTURE_BRIDGE_TITLE=...` for `eval` in Task 6's driver.

Why derived rather than hardcoded (spec §6.2): if a bridge row's cosine to either pinned cluster falls under `SIM_THRESHOLD`, that edge is never written, no bridge exists, and the merge-conflict case passes while testing nothing. `scripts/README.md` actively tells people to raise the threshold, so hardcoded weights would rot.

Two constants carry the design:

- **`m = 3.0 / sqrt(dim)`** — random unit vectors are only *near*-orthogonal; `a·b` sits around zero with sd `1/sqrt(dim)`. Measured against this exact hash at `dim = 1536`: sd `0.0267` vs predicted `0.0255`, excursions to `0.083`. Three sd covers it.
- **`BIAS = 0.45`** — the bridge sits at `BIAS * alpha` from A, so it is strictly *closer* to A. At the midpoint (`0.5`) it would be equidistant, rule 2 would resolve by tiebreak rather than by similarity, and the expected outcome would silently depend on A drawing the lower cluster id.

Cluster B is derived too, sitting just *below* the cutoff from A. Leaving B orthogonal to A caps the construction at `SIM_THRESHOLD = 0.65`, because a mix of two orthogonal tokens satisfies `cos_a² + cos_b² = 1` and neither cosine can exceed `0.707`.

- [ ] **Step 1: Write the failing tests**

Append to `scripts/test_fixture_geometry.py`, before the `if __name__` block:

```python
from bridge_geometry import BIAS, derive


class TestDerive(unittest.TestCase):

    def test_infeasible_threshold_returns_none(self):
        self.assertIsNone(derive(0.9, 1536))

    def test_bias_is_not_the_midpoint(self):
        """A midpoint bridge is equidistant, so rule 2 would hit its tiebreak."""
        self.assertNotEqual(BIAS, 0.5)

    def test_b_sits_below_the_cutoff_so_a_and_b_are_two_clusters_on_day_one(self):
        for t in (0.5, 0.6, 0.7, 0.8):
            with self.subTest(threshold=t):
                self.assertLess(derive(t, 1536)["cos_ab"], t)

    def test_geometry_holds_against_the_real_embedder(self):
        """The whole point: both bridge edges must exist, A and B must not link,
        and the bridge must be strictly closer to A so rule 2 is decisive."""
        for t in (0.5, 0.6, 0.7, 0.8):
            with self.subTest(threshold=t):
                d = derive(t, 1536)
                a = vector_for("spill")
                b = vector_for(d["b_title"])
                br = vector_for(d["bridge_title"])
                self.assertLess(dot(a, b), t, "A and B must not link on day 1")
                self.assertGreaterEqual(dot(br, a), t, "bridge->A edge must exist")
                self.assertGreaterEqual(dot(br, b), t, "bridge->B edge must exist")
                self.assertGreater(dot(br, a), dot(br, b), "bridge must favour A")

    def test_titles_are_mix_expressions_over_the_fixture_tokens(self):
        d = derive(0.6, 1536)
        for title in (d["b_title"], d["bridge_title"]):
            self.assertIn("|MIX|", title)
            self.assertIn("spill", title)
            self.assertIn("bonus", title)
```

- [ ] **Step 2: Run the tests to verify they fail**

```bash
python3 -m unittest discover -s scripts -v
```

Expected: FAIL — `ModuleNotFoundError: No module named 'bridge_geometry'`.

- [ ] **Step 3: Write the implementation**

Create `scripts/bridge_geometry.py`:

```python
#!/usr/bin/env python3
"""DEV ONLY. Derives the incremental fixture's mix expressions from
SIM_THRESHOLD so the fixture cannot silently rot when the threshold is tuned.

Prints shell-evalable assignments, or exits 1 when no bridge is constructible:

    eval "$(python3 scripts/bridge_geometry.py)"

Design: docs/superpowers/specs/2026-08-29-incremental-cluster-stability-design.md
Do NOT run in production.
"""
import math
import os
import sys

# The bridge sits at BIAS * alpha from A, hence strictly closer to A than to B.
# At the midpoint (0.5) it would be equidistant and rule 2 would resolve by its
# tiebreak instead of by similarity, making the expected outcome depend on which
# cluster happened to draw the lower id.
BIAS = 0.45


def derive(threshold, dim):
    """Fixture geometry for a given SIM_THRESHOLD, or None if unconstructible.

    Cluster B is placed just BELOW the cutoff from cluster A, so A and B are two
    clusters on day 1 and the day-2 bridge only has to span a narrow gap. The
    naive alternative — B orthogonal to A — caps out at threshold 0.65, since a
    mix of two orthogonal tokens obeys cos_a^2 + cos_b^2 = 1.
    """
    margin = 3.0 / dim ** 0.5     # 3 sd of the near-orthogonality drift
    cos_ab = threshold - margin
    if cos_ab <= 0.0:
        return None
    alpha = math.acos(cos_ab)
    if math.cos((1.0 - BIAS) * alpha) < threshold + margin:
        return None
    return {
        "cos_ab": cos_ab,
        "b_title": _mix(math.cos(alpha), math.sin(alpha)),
        "bridge_title": _mix(math.cos(BIAS * alpha), math.sin(BIAS * alpha)),
    }


def _mix(w_spill, w_bonus):
    return f"{w_spill:.4f}*spill|MIX|{w_bonus:.4f}*bonus"


def main():
    threshold = float(os.environ.get("SIM_THRESHOLD", "0.6"))
    dim = int(os.environ.get("EMBED_DIMENSIONS", "1536"))
    geometry = derive(threshold, dim)
    if geometry is None:
        sys.exit(f"bridge_geometry: cannot construct a bridge at "
                 f"SIM_THRESHOLD={threshold} (EMBED_DIMENSIONS={dim}); "
                 f"cluster B cannot sit below the cutoff from A while still "
                 f"leaving a bridge angle that clears it on both sides")
    print(f"FIXTURE_B_TITLE='{geometry['b_title']}'")
    print(f"FIXTURE_BRIDGE_TITLE='{geometry['bridge_title']}'")


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run the tests to verify they pass**

```bash
python3 -m unittest discover -s scripts -v
```

Expected: PASS, 14 tests, `OK`.

- [ ] **Step 5: Verify the CLI contract**

```bash
python3 scripts/bridge_geometry.py
SIM_THRESHOLD=0.8 python3 scripts/bridge_geometry.py
SIM_THRESHOLD=0.9 python3 scripts/bridge_geometry.py; echo "exit=$?"
```

Expected: the first two print two `FIXTURE_*_TITLE='...*spill|MIX|...*bonus'` lines; the third prints the `cannot construct` message to stderr and `exit=1`.

- [ ] **Step 6: Commit**

```bash
git add scripts/bridge_geometry.py scripts/test_fixture_geometry.py
git commit -m "feat: derive incremental fixture geometry from SIM_THRESHOLD"
```

---

### Task 6: Fixture seeds and the driver

**Files:**
- Create: `scripts/incremental_seed_day1.sql`
- Create: `scripts/incremental_seed_day2.sql`
- Create: `scripts/inspect_incremental.sql` (report only; invariants come in Task 7)
- Create: `scripts/run_incremental.sh`

**Interfaces:**
- Consumes: `analyses_controversies` (Task 1), preserved ids (Task 3), `|MIX|` (Task 4), `FIXTURE_B_TITLE` / `FIXTURE_BRIDGE_TITLE` (Task 5).
- Produces: dev-only table `incremental_day1 (id, bg_rmpm_id, cluster_id)`; `psql` variables `:'b_title'`, `:'bridge_title'`, `:skip_bridge`, consumed by Task 7.

Both pinned clusters sit in **bg 100** deliberately — edges only exist within a group, so the merge conflict requires it.

- [ ] **Step 1: Write the day-1 seed**

Create `scripts/incremental_seed_day1.sql`:

```sql
-- DEV ONLY. Day 1 of the incremental-stability harness. Driven by
-- scripts/run_incremental.sh, which supplies :b_title from bridge_geometry.py.
-- Titles carry the embed token; bodies are empty so the embedded input is the
-- bare token (fake_embed_server.py strips surrounding whitespace).
-- Do NOT run in production.
TRUNCATE controversies;
TRUNCATE analyses_controversies;

INSERT INTO controversies (id, bg_rmpm_id, title, body, bg_rmpm_name) VALUES
 -- cluster A — pinned. Three identical rows, so a clean 3-clique.
 (1, 100, 'spill',       '', 'BG-100'),
 (2, 100, 'spill',       '', 'BG-100'),
 (3, 100, 'spill',       '', 'BG-100'),
 -- cluster B — pinned. Derived to sit just BELOW SIM_THRESHOLD from A, so A and
 -- B are two clusters today and a day-2 bridge can plausibly join them.
 (4, 100, :'b_title',    '', 'BG-100'),
 (5, 100, :'b_title',    '', 'BG-100'),
 -- unpinned standalone in the same group
 (6, 100, 'layoffs',     '', 'BG-100'),
 -- unpinned cluster and standalone in a second group
 (7, 200, 'breach',      '', 'BG-200'),
 (8, 200, 'breach',      '', 'BG-200'),
 (9, 200, 'probe',       '', 'BG-200'),
 -- unpinned cluster in a third group
 (10, 300, 'recall',     '', 'BG-300'),
 (11, 300, 'recall',     '', 'BG-300'),
 (12, 300, 'recall',     '', 'BG-300');

-- One controversy from each of A and B is attached to an analysis, which pins
-- the whole cluster it belongs to.
INSERT INTO analyses_controversies (analysis_id, controversy_id) VALUES
 (1, 1),
 (2, 4);
```

- [ ] **Step 2: Write the day-2 seed**

Create `scripts/incremental_seed_day2.sql`:

```sql
-- DEV ONLY. Day 2 of the incremental-stability harness: the daily full reload
-- as an INSERT-only delta, since the reload preserves every existing id. Driven
-- by scripts/run_incremental.sh, which supplies :bridge_title.
-- Do NOT run in production.
INSERT INTO controversies (id, bg_rmpm_id, title, body, bg_rmpm_name) VALUES
 -- exact duplicate of cluster A: must JOIN pinned A, not form its own cluster
 (20, 100, 'spill',          '', 'BG-100'),
 -- bridges pinned A and pinned B. Derived to clear SIM_THRESHOLD against BOTH
 -- while leaning toward A, so the pins must refuse the merge and this row lands
 -- in A by similarity rather than by the tiebreak.
 (21, 100, :'bridge_title',  '', 'BG-100'),
 -- novel pair: a genuinely new cluster with a fresh id
 (22, 100, 'sanctions',      '', 'BG-100'),
 (23, 100, 'sanctions',      '', 'BG-100'),
 -- joins UNPINNED cluster D: no guarantee applies, informational only
 (24, 200, 'breach',         '', 'BG-200'),
 -- brand-new business group, which is what shifts ids under the old counter
 (30, 400, 'fresh',          '', 'BG-400'),
 (31, 400, 'fresh',          '', 'BG-400');
```

- [ ] **Step 3: Write the report (invariants come in Task 7)**

Create `scripts/inspect_incremental.sql`:

```sql
-- DEV ONLY. Read-only report for the incremental-stability harness. Compares
-- the incremental_day1 snapshot against today's clustering.
-- Run via scripts/run_incremental.sh. Do NOT run in production.
\pset pager off

\echo '=== [1] Pinned clusters: before and after (must only GROW) ==='
WITH pinned AS (
    SELECT DISTINCT d.cluster_id
    FROM incremental_day1 d
    JOIN analyses_controversies ac ON ac.controversy_id = d.id
    WHERE d.cluster_id IS NOT NULL
)
SELECT p.cluster_id,
       (SELECT count(*) FROM incremental_day1 d WHERE d.cluster_id = p.cluster_id) AS day1_size,
       (SELECT count(*) FROM controversies c    WHERE c.cluster_id = p.cluster_id) AS today_size,
       (SELECT count(*) FROM controversies c    WHERE c.cluster_id = p.cluster_id
          AND c.id NOT IN (SELECT id FROM incremental_day1))                       AS rows_gained
FROM pinned p ORDER BY p.cluster_id;

\echo '=== [2] Where each new row landed ==='
WITH pinned AS (
    SELECT DISTINCT d.cluster_id
    FROM incremental_day1 d
    JOIN analyses_controversies ac ON ac.controversy_id = d.id
    WHERE d.cluster_id IS NOT NULL
)
SELECT c.id, c.bg_rmpm_id, c.title, c.cluster_id,
       CASE WHEN c.cluster_id IN (SELECT cluster_id FROM pinned)
            THEN 'joined pinned cluster' ELSE 'new cluster' END AS landed_in
FROM controversies c
WHERE c.id NOT IN (SELECT id FROM incremental_day1)
ORDER BY c.id;

\echo '=== [3] Suppressed merges: pinned clusters a strong edge says are one ==='
WITH pinned AS (
    SELECT DISTINCT d.cluster_id
    FROM incremental_day1 d
    JOIN analyses_controversies ac ON ac.controversy_id = d.id
    WHERE d.cluster_id IS NOT NULL
)
SELECT LEAST(cs.cluster_id, cd.cluster_id)    AS lo_cluster_id,
       GREATEST(cs.cluster_id, cd.cluster_id) AS hi_cluster_id,
       max(e.weight)                          AS strongest_bridge
FROM controversy_edges e
JOIN controversies cs ON cs.id = e.src_id
JOIN controversies cd ON cd.id = e.dst_id
WHERE cs.cluster_id <> cd.cluster_id
  AND cs.cluster_id IN (SELECT cluster_id FROM pinned)
  AND cd.cluster_id IN (SELECT cluster_id FROM pinned)
GROUP BY 1, 2 ORDER BY 3 DESC;

\echo '=== [4] Unpinned churn (expected to be large; documents the trade) ==='
WITH pinned AS (
    SELECT DISTINCT d.cluster_id
    FROM incremental_day1 d
    JOIN analyses_controversies ac ON ac.controversy_id = d.id
    WHERE d.cluster_id IS NOT NULL
)
SELECT count(*) FILTER (WHERE c.cluster_id IS DISTINCT FROM d.cluster_id) AS changed,
       count(*)                                                          AS unpinned_day1_rows
FROM incremental_day1 d
JOIN controversies c ON c.id = d.id
WHERE d.cluster_id NOT IN (SELECT cluster_id FROM pinned);

\echo '=== [5] Coverage & existing invariants ==='
SELECT (SELECT count(*) FROM controversies WHERE cluster_id IS NULL)          AS unclustered,
       (SELECT count(*) FROM (SELECT cluster_id FROM controversies
                              WHERE cluster_id IS NOT NULL
                              GROUP BY cluster_id
                              HAVING count(DISTINCT bg_rmpm_id) > 1) x)       AS cross_group_clusters,
       (SELECT max(cluster_id) FROM incremental_day1)                         AS day1_max_cluster_id,
       (SELECT count(DISTINCT cluster_id) FROM controversies)                 AS clusters_today;
```

- [ ] **Step 4: Write the driver**

Create `scripts/run_incremental.sh`:

```bash
#!/usr/bin/env bash
# DEV ONLY. End-to-end incremental-stability harness: seeds a day-1 fixture,
# runs the pipeline, snapshots, applies a day-2 delta that preserves every
# existing id, re-runs, and reports on what moved.
#
# Usage:  DATABASE_URL=... scripts/run_incremental.sh
# Design: docs/superpowers/specs/2026-08-29-incremental-cluster-stability-design.md
# Do NOT run in production.
set -euo pipefail

cd "$(dirname "$0")/.."
: "${DATABASE_URL:?DATABASE_URL is required}"

# Start the deterministic dev embedder unless one is already configured.
if [ -z "${EMBED_API_BASE_URL:-}" ]; then
    python3 scripts/fake_embed_server.py &
    EMBED_PID=$!
    trap 'kill "$EMBED_PID" 2>/dev/null || true' EXIT
    export EMBED_API_BASE_URL=http://localhost:8080
    sleep 1
fi

# Derive the fixture geometry from SIM_THRESHOLD so the bridge row actually
# clears the cutoff against BOTH pinned clusters. Some thresholds admit no
# bridge at all; the rest of the harness still runs in that case.
SKIP_BRIDGE=0
if GEOMETRY="$(python3 scripts/bridge_geometry.py)"; then
    eval "$GEOMETRY"
else
    SKIP_BRIDGE=1
    FIXTURE_B_TITLE='bonus'
    FIXTURE_BRIDGE_TITLE='bonus'
    echo
    echo "############################################################"
    echo "SKIPPED: merge-conflict case not constructible at"
    echo "         SIM_THRESHOLD=${SIM_THRESHOLD:-0.6}. Every other"
    echo "         invariant still runs."
    echo "############################################################"
    echo
fi

run_pipeline() {
    (cd ingest && go run ./cmd/ingest -stage=all)
    (cd cluster && uv run python cluster.py)
}

echo "--- day 1: seed, embed, graph, cluster ---"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -v b_title="$FIXTURE_B_TITLE" \
     -f scripts/incremental_seed_day1.sql
run_pipeline

echo "--- snapshot day 1 ---"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -c "
    DROP TABLE IF EXISTS incremental_day1;
    CREATE TABLE incremental_day1 AS
        SELECT id, bg_rmpm_id, cluster_id FROM controversies;"

echo "--- day 2: full reload preserving ids (INSERT-only delta), re-run ---"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -v bridge_title="$FIXTURE_BRIDGE_TITLE" \
     -f scripts/incremental_seed_day2.sql
run_pipeline

echo "--- report ---"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -v skip_bridge="$SKIP_BRIDGE" \
     -f scripts/inspect_incremental.sql
```

Note: the day-2 seed is INSERT-only because production's reload preserves ids — re-inserting the unchanged rows would only restate what is already there. The pipeline still re-embeds everything on both days, matching production; incremental embedding is out of scope.

- [ ] **Step 5: Make it executable and run it**

```bash
chmod +x scripts/run_incremental.sh
scripts/run_incremental.sh
```

Expected: both days complete, and the report shows —
- **[1]** two pinned clusters; A's `day1_size` 3 → `today_size` 5 with `rows_gained` 2; B's 2 → 2 with 0 gained
- **[2]** rows 20 and 21 `joined pinned cluster`; 22, 23, 30, 31 `new cluster`; row 24 in bg 200
- **[3]** exactly one row — the A/B pair — with `strongest_bridge` around `0.85`
- **[4]** a non-zero `changed` count
- **[5]** `unclustered = 0`, `cross_group_clusters = 0`, and `clusters_today` greater than before

Two Leiden outcomes are both acceptable here and both satisfy the invariants:
it may place row 21 in A's community (leaving B separate, so rule 2 sees a single
candidate), or it may pull A, B and 21 into one community (so rule 2 compares the
two and picks A on the higher mean weight). Either way A and B keep their own ids
and row 21 lands in A. The similarity *comparison* itself is covered by Task 2's
unit tests, which do not depend on what Leiden decides.

- [ ] **Step 6: Verify the day-1 fixture actually has two pinned clusters**

If B had landed *above* the cutoff from A, they would be one cluster on day 1 and there would be nothing to keep apart:

```bash
psql "$DATABASE_URL" -c "
SELECT cluster_id, count(*), string_agg(id::text, ',' ORDER BY id)
FROM incremental_day1 WHERE id <= 5 GROUP BY cluster_id ORDER BY cluster_id;"
```

Expected: exactly two rows — `{1,2,3}` and `{4,5}`.

- [ ] **Step 7: Commit**

```bash
git add scripts/incremental_seed_day1.sql scripts/incremental_seed_day2.sql \
        scripts/inspect_incremental.sql scripts/run_incremental.sh
git commit -m "feat: incremental-stability harness fixture, driver and report"
```

---

### Task 7: Hard invariants and documentation

**Files:**
- Modify: `scripts/inspect_incremental.sql` (append the invariant blocks)
- Modify: `scripts/README.md` (append a section)

**Interfaces:**
- Consumes: `incremental_day1`, `:skip_bridge` (Task 6).
- Produces: a non-zero exit from `run_incremental.sh` on any breach.

Each invariant is a `DO $$ ... RAISE EXCEPTION $$` block, so `psql -v ON_ERROR_STOP=1` aborts and the driver's `set -e` propagates the failure.

Invariants 4 and 5 are what stop the merge-conflict case passing vacuously: without them, a threshold change or an arithmetic slip in `bridge_geometry.py` would produce a fixture with no bridge at all, and everything else would still pass.

- [ ] **Step 1: Confirm the harness has no teeth yet**

```bash
grep -c "RAISE EXCEPTION" scripts/inspect_incremental.sql || true
```

Expected: `0`. The report describes what happened but cannot fail on a breach.

- [ ] **Step 2: Append the invariants**

Add to the end of `scripts/inspect_incremental.sql`:

```sql
\echo '=== INVARIANTS ==='

-- [I1] Pinned stability. This single check covers the whole guarantee: a pinned
-- cluster keeps its id AND none of its day-1 members are split off, because
-- every one of them must still carry that exact cluster_id.
DO $$
DECLARE n bigint;
BEGIN
    SELECT count(*) INTO n
    FROM incremental_day1 d
    JOIN controversies c ON c.id = d.id
    WHERE d.cluster_id IN (
        SELECT DISTINCT d2.cluster_id FROM incremental_day1 d2
        JOIN analyses_controversies ac ON ac.controversy_id = d2.id
        WHERE d2.cluster_id IS NOT NULL)
      AND c.cluster_id IS DISTINCT FROM d.cluster_id;
    IF n > 0 THEN
        RAISE EXCEPTION '[I1] % row(s) left their pinned cluster', n;
    END IF;
END $$;

-- [I2] No id reuse: every cluster today is either a preserved pinned id or one
-- minted above the day-1 maximum. A fresh cluster must never inherit a retired
-- id, which would silently attach an analysis to unrelated controversies.
DO $$
DECLARE n bigint;
BEGIN
    SELECT count(*) INTO n
    FROM (SELECT DISTINCT cluster_id FROM controversies
          WHERE cluster_id IS NOT NULL) t
    WHERE t.cluster_id <= (SELECT COALESCE(max(cluster_id), -1) FROM incremental_day1)
      AND t.cluster_id NOT IN (
        SELECT DISTINCT d.cluster_id FROM incremental_day1 d
        JOIN analyses_controversies ac ON ac.controversy_id = d.id
        WHERE d.cluster_id IS NOT NULL);
    IF n > 0 THEN
        RAISE EXCEPTION '[I2] % cluster id(s) reused from day 1 without being pinned', n;
    END IF;
END $$;

-- [I3] The pipeline's existing invariants must survive the change.
DO $$
DECLARE unclustered bigint; cross_group bigint;
BEGIN
    SELECT count(*) INTO unclustered FROM controversies WHERE cluster_id IS NULL;
    IF unclustered > 0 THEN
        RAISE EXCEPTION '[I3] % controversy(ies) have no cluster', unclustered;
    END IF;
    SELECT count(*) INTO cross_group FROM (
        SELECT cluster_id FROM controversies WHERE cluster_id IS NOT NULL
        GROUP BY cluster_id HAVING count(DISTINCT bg_rmpm_id) > 1) x;
    IF cross_group > 0 THEN
        RAISE EXCEPTION '[I3] % cluster(s) span more than one bg_rmpm_id', cross_group;
    END IF;
END $$;

-- [I4] and [I5] cover the merge conflict. They are wrapped in \if because psql
-- does NOT interpolate variables inside dollar-quoted strings -- ':skip_bridge'
-- written inside a DO $$ ... $$ body would be sent to the server verbatim and
-- fail. The conditional has to live outside the block.
\if :skip_bridge
\echo 'SKIPPED [I4]/[I5]: no bridge was constructible at this SIM_THRESHOLD'
\else

-- [I4] The bridge exists. Without this, a wrong derivation in bridge_geometry.py
-- would produce a fixture with no bridge at all, and the merge-conflict case
-- would pass while testing nothing.
DO $$
DECLARE a_day1 bigint; b_day1 bigint; to_a bigint; to_b bigint;
BEGIN
    SELECT cluster_id INTO a_day1 FROM incremental_day1 WHERE id = 1;
    SELECT cluster_id INTO b_day1 FROM incremental_day1 WHERE id = 4;

    SELECT count(*) INTO to_a
    FROM controversy_edges e
    JOIN incremental_day1 d
      ON d.id = CASE WHEN e.src_id = 21 THEN e.dst_id ELSE e.src_id END
    WHERE 21 IN (e.src_id, e.dst_id) AND d.cluster_id = a_day1;

    SELECT count(*) INTO to_b
    FROM controversy_edges e
    JOIN incremental_day1 d
      ON d.id = CASE WHEN e.src_id = 21 THEN e.dst_id ELSE e.src_id END
    WHERE 21 IN (e.src_id, e.dst_id) AND d.cluster_id = b_day1;

    IF to_a = 0 OR to_b = 0 THEN
        RAISE EXCEPTION '[I4] bridge row 21 has % edge(s) into A and % into B; '
                        'both must be non-zero or the merge conflict was never '
                        'constructed (check SIM_THRESHOLD vs bridge_geometry.py)',
                        to_a, to_b;
    END IF;
END $$;

-- [I5] The merge was actually suppressed: A and B are still two clusters, and a
-- strong edge says they are one. I4 proves the conflict existed; this proves the
-- pins won it.
DO $$
DECLARE a_cluster bigint; b_cluster bigint; bridges bigint;
BEGIN
    SELECT cluster_id INTO a_cluster FROM controversies WHERE id = 1;
    SELECT cluster_id INTO b_cluster FROM controversies WHERE id = 4;
    IF a_cluster = b_cluster THEN
        RAISE EXCEPTION '[I5] pinned clusters A and B were merged into %', a_cluster;
    END IF;
    SELECT count(*) INTO bridges FROM controversy_edges e
    JOIN controversies cs ON cs.id = e.src_id
    JOIN controversies cd ON cd.id = e.dst_id
    WHERE (cs.cluster_id, cd.cluster_id) IN ((a_cluster, b_cluster), (b_cluster, a_cluster));
    IF bridges = 0 THEN
        RAISE EXCEPTION '[I5] no edge connects pinned clusters A and B, so no '
                        'merge was ever suppressed';
    END IF;
END $$;

\endif

\echo 'ALL INVARIANTS PASSED'
```

- [ ] **Step 3: Run the harness and verify it passes**

```bash
scripts/run_incremental.sh; echo "exit=$?"
```

Expected: `ALL INVARIANTS PASSED` and `exit=0`.

- [ ] **Step 4: Verify the invariants actually bite**

Break the guarantee deliberately and confirm a loud failure. This runs the report against a corrupted state without re-running the pipeline (which would repair it):

```bash
psql "$DATABASE_URL" -c "UPDATE controversies SET cluster_id = 987654 WHERE id = 2;"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -v skip_bridge=0 -f scripts/inspect_incremental.sql
echo "exit=$?"
```

Expected: `ERROR: [I1] 1 row(s) left their pinned cluster` and `exit=3`.

- [ ] **Step 5: Verify [I4] bites when the bridge is missing**

```bash
scripts/run_incremental.sh > /dev/null
psql "$DATABASE_URL" -c "DELETE FROM controversy_edges WHERE 21 IN (src_id, dst_id);"
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -v skip_bridge=0 -f scripts/inspect_incremental.sql
echo "exit=$?"
```

Expected: `ERROR: [I4] bridge row 21 has 0 edge(s) into A and 0 into B...` and a non-zero exit.

- [ ] **Step 6: Restore a clean run**

```bash
scripts/run_incremental.sh; echo "exit=$?"
```

Expected: `ALL INVARIANTS PASSED`, `exit=0`.

- [ ] **Step 7: Document it in `scripts/README.md`**

Append a section, matching the style of the existing `inspect_*.sql` sections:

````markdown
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
````

- [ ] **Step 8: Run everything one final time**

```bash
cd cluster && uv run python -m unittest test_stability -v && cd ..
python3 -m unittest discover -s scripts -v
scripts/run_incremental.sh; echo "exit=$?"
cd ingest && go build ./... && go vet ./... && go test ./...
```

Expected: 15 Python unit tests pass, 14 fixture-geometry tests pass, the harness
prints `ALL INVARIANTS PASSED` with `exit=0`, and Go builds, vets and tests clean.

- [ ] **Step 9: Commit**

```bash
git add scripts/inspect_incremental.sql scripts/README.md
git commit -m "feat: hard invariants and docs for the incremental harness"
```

---

## Verification summary

| Spec section | Task |
|---|---|
| §2 guarantee (id preserved, no split, may grow) | 2 (rules), 3 (wiring), 7 (`[I1]`) |
| §2 merge conflict — pins win, silently | 2 (`test_bridged_pinned_clusters_stay_split`), 7 (`[I5]`) |
| §3 `analyses_controversies` | 1 |
| §4 rules 1/2/3, determinism, group-immutability guard, global uniqueness | 2, 3 |
| §5 counter base, `clusters_count`, cohesion from final labels, prior loads | 3 |
| §6.1 `.strip()` + `\|MIX\|` | 4 |
| §6.2 derived geometry, `BIAS`, margin, feasibility ceiling | 5 |
| §6.3 fixture | 6 |
| §6.4 driver, `SKIPPED` path | 6 |
| §6.5 report + invariants `[I1]`–`[I5]`, README | 6 (report), 7 (invariants, README) |
| §8 validation | 6 Step 5, 7 Steps 3–6 |
