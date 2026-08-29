# Incremental Cluster Stability — Design

**Date:** 2026-08-29
**Status:** Approved (POC)

## 1. Problem

Production delivers controversies as a **daily full reload that preserves
existing ids**. Most rows are unchanged day to day; some rows are new, and new
`bg_rmpm_id` groups appear over time.

The pipeline today treats every run as independent. §1 of the main design doc
states it outright: *"`cluster_id` is recomputed fresh each run — no cross-run
stability required."* Concretely:

- `cluster.py:88` assigns `cluster_id` from a counter starting at `0`,
- iterating groups in unordered `SELECT DISTINCT bg_rmpm_id` order,
- after `TRUNCATE controversy_clusters` and a full
  `UPDATE controversies SET cluster_id = NULL`.

So yesterday's cluster `7` is unrelated to today's cluster `7`. Adding a single
new business group shifts every id assigned after it.

That is a problem for **analyses**. A junction table
`analyses_controversies (analysis_id, controversy_id)` records which
controversies an analyst has attached to an analysis. A controversy in that
table is **pinned**: its clustering must survive the next run. A controversy
absent from it carries no such requirement and may be re-clustered freely.

This design makes pinned clusters stable, and adds a day-1 → day-2 test harness
that proves it.

## 2. The guarantee

Define:

- **pinned controversy** — one appearing in `analyses_controversies`.
- **pinned cluster** — a *previous run's* `cluster_id` whose members include at
  least one pinned controversy.

For every pinned cluster `P`, after the next run:

1. `P`'s `cluster_id` value is unchanged, and
2. every still-existing day-1 member of `P` is still in `P`, and
3. new controversies **may** join `P`.

A pinned cluster can only **grow**. It never splits, never reshuffles, never
gets relabelled.

Nothing is guaranteed for unpinned clusters. Their ids and membership churn
freely, run to run — the deliberate trade that keeps this cheap.

### Merge conflicts

New data can bridge two separately-pinned clusters `P` and `Q` into one Leiden
community. They cannot both keep their id, so **the pins win and the clusters
stay split**. The bridging rows attach to whichever of `P`/`Q` they are most
similar to. This happens silently — no record is kept that a merge was
suppressed.

Recording suppressed merges for analyst review is deliberately deferred; see
`docs/future-work/2026-08-29-merge-conflict-review.md`.

## 3. Schema

One new table, following the existing convention in `schema.sql` for tables
that already exist in production (`CREATE ... IF NOT EXISTS` is a no-op there,
and bootstraps the table locally):

```sql
-- Source table. In production this already exists, so CREATE is a no-op;
-- locally it bootstraps the table. Presence of a controversy_id here pins that
-- controversy's cluster across runs.
CREATE TABLE IF NOT EXISTS analyses_controversies (
    analysis_id    BIGINT NOT NULL,
    controversy_id BIGINT NOT NULL,
    PRIMARY KEY (analysis_id, controversy_id)
);
CREATE INDEX IF NOT EXISTS idx_ac_controversy ON analyses_controversies (controversy_id);
```

> **Assumption.** The production table is exactly this pair of columns keyed on
> both. If it carries a surrogate key or extra columns, only the `CREATE` here
> changes — every query below reads `controversy_id` alone.

No other schema change. Prior state is read from `controversies.cluster_id`
**before** `cluster.py` resets it — that column already holds the last completed
run's assignment, so no history table and no retention policy are needed.
`controversy_clusters` continues to be truncated each run.

## 4. `cluster/stability.py` — the assignment rule

Leiden runs exactly as today. A new **pure** pass maps its communities to final
cluster ids.

`cluster.py` is currently a single ~160-line `main()`. This logic would roughly
double it, and it is the part most worth testing without a database, so it goes
in its own module — mirroring how `graph_data.py` was split out as pure shaping
for the visualizer.

```python
def assign_cluster_ids(vids, membership, edges, prior, pinned_clusters, next_id):
    """Map Leiden communities to final cluster ids, honoring pinned clusters.

    vids            list[int]  — controversy ids, index-aligned with membership
    membership      list[int]  — Leiden community index per vertex
    edges           list[(src_id, dst_id, weight)] — this group's edges
    prior           dict[int, int]  — controversy_id -> previous run's cluster_id
    pinned_clusters set[int]   — previous cluster_ids that contain a pinned row
    next_id         int        — next free global cluster id

    Returns (labels, next_id) where labels is list[int] index-aligned with vids.
    """
```

Per vertex `v`, in this order:

1. **`prior[v]` is a pinned cluster `P`** → label `P`. Unconditional; overrides
   Leiden.

   This single rule delivers both halves of the guarantee. The pinned row keeps
   its id, *and* its day-1 co-members cannot be split off — if Leiden scattered
   `P` across several communities, every member is forced back to `P` regardless.

2. **Otherwise, `v`'s Leiden community contains members of one or more pinned
   clusters** → the one `v` is most similar to: the highest **mean weight of
   `v`'s edges into that cluster's members**. Ties break to the **lowest
   `cluster_id`**. A vertex with no edge into any of them (reachable only
   indirectly within the community) scores `0` against all and falls to the
   tiebreak.

   This is how new controversies join existing clusters.

3. **Otherwise** → a fresh id from `next_id`, shared with every other rule-3
   vertex in the same community; `next_id += 1` per community.

The merge conflict of §2 falls out of rules 1 and 2 with no special case: a
bridged community holds members of both `P` and `Q`, so each keeps its own label
by rule 1, and the bridging rows attach by rule 2.

### Determinism

- Groups are iterated `ORDER BY bg_rmpm_id` (today's `SELECT DISTINCT` is
  unordered, so *new*-cluster ids vary between runs over identical data). The
  harness cannot assert anything about new ids without this.
- Vertices are iterated in `vids` order; the tiebreak in rule 2 is by lowest
  `cluster_id`. Both make the pass reproducible.

### Group membership is assumed immutable

Rule 1 forces a row to its prior cluster regardless of Leiden. If a controversy
ever changed `bg_rmpm_id` between runs while keeping its id, that would drag its
prior cluster into a second group and break the `cross_group_clusters = 0`
invariant. The full reload preserves ids and their group, so this is assumed not
to happen; `pinned_clusters` is loaded per group from rows *currently* in that
group, so a moved row's prior cluster is simply not pinned in its new group and
falls through to rules 2/3. No cross-group cluster can result.

### Global uniqueness

The existing invariant — a `cluster_id` is never shared by two clusters, even
across groups — still holds: preserved ids were globally unique in the run that
minted them and a cluster never spans groups, and fresh ids come from a counter
seeded above every id ever used (§5).

## 5. `cluster.py` changes

Three existing behaviors break under preserved ids and must change with them.

**Counter base.** `next_cluster_id = 0` collides head-on with preserved ids.
Read the base before the reset:

```sql
SELECT COALESCE(MAX(cluster_id), -1) + 1 FROM controversies;
```

Monotonic across runs; `BIGINT` makes exhaustion a non-issue.

**`clusters_count`.** Set from `next_cluster_id` today (`cluster.py:150`). Once
the counter starts above zero that is no longer a count — it becomes
`COUNT(DISTINCT cluster_id)` over this run's `controversy_clusters` rows.

**`cohesion_score`.** Computed from `partition.membership` today
(`cluster.py:100-110`), which is no longer the final assignment. It moves after
the stability pass and uses the final labels, so an edge counts toward cohesion
only if both endpoints share a *final* cluster. `centroid_similarity` needs no
change — it already reads `controversy_clusters.cluster_id` in SQL, after the
staging rows are written.

**Loading prior state**, once per run before the reset:

```sql
SELECT id, cluster_id FROM controversies WHERE cluster_id IS NOT NULL;

SELECT DISTINCT c.cluster_id
FROM controversies c
JOIN analyses_controversies ac ON ac.controversy_id = c.id
WHERE c.cluster_id IS NOT NULL;
```

On a first-ever run both are empty, `pinned_clusters` is empty, every vertex
falls to rule 3, and the behavior is identical to today's.

## 6. Test harness

### 6.1 Prerequisite: the fake embedder cannot express near-duplicates

`scripts/fake_embed_server.py` maps text to a *random* unit vector seeded by its
hash. In 1536 dimensions two distinct texts have cosine ≈ 0, so only
byte-identical text ever produces an edge at `SIM_THRESHOLD = 0.6`. Every
fixture cluster is a clique of exact duplicates, and **the merge-conflict branch
— the one genuinely worth testing — is unexpressible.**

Two changes to that dev-only script fix it:

- `.strip()` the input before hashing, in all cases. `buildInput` produces
  `title + "\n\n" + body`, so a row with an empty body embeds `"spill\n\n"`,
  which must hash the same as the token `"spill"` referenced inside a mix
  expression. Existing seeds have non-empty title and body with no surrounding
  whitespace, so stripping is a no-op for them.
- Support a mix expression: if the stripped input contains `|MIX|`, split on it,
  parse each part as optional `<int>*` followed by a token, recurse for each
  part's vector, take the weighted sum, and normalize.

```python
def vector_for(text: str):
    text = text.strip()
    if "|MIX|" in text:
        acc = [0.0] * DIM
        for part in text.split("|MIX|"):
            w, _, token = part.strip().partition("*")
            if not token:
                w, token = "1", w
            v = vector_for(token)
            for i in range(DIM):
                acc[i] += float(w) * v[i]
        norm = sum(x * x for x in acc) ** 0.5 or 1.0
        return [x / norm for x in acc]
    ...  # unchanged hash path
```

**The mix weights are load-bearing and constrained.** With near-orthogonal part
vectors, a mix of weights `wa`/`wb` sits at cosine `wa/hypot(wa,wb)` from part A
and `wb/hypot(wa,wb)` from part B. *Both* must clear `SIM_THRESHOLD = 0.6` or the
weaker edge is never written and there is no bridge — an unbridged row would make
the fixture pass while testing nothing. That requires each weight's squared share
to exceed `0.36`, which rules out the obvious `2`/`1` (cosines `0.894` / `0.447`
— B's edge is dropped). `6`/`5` gives `0.768` / `0.640`: both above threshold, and
far enough apart that rule 2's similarity comparison decides the outcome rather
than its tiebreak.

Fixture rows put their token in `title` and leave `body = ''` so inputs stay
canonical.

### 6.2 Fixture

`scripts/incremental_seed_day1.sql` — truncates `controversies` and
`analyses_controversies`, then inserts:

| bg | ids | title token | day-1 cluster | pinned |
|----|-----|-------------|---------------|--------|
| 100 | 1, 2, 3 | `spill` | A | ✅ analysis 1 → id 1 |
| 100 | 4, 5 | `bonus` | B | ✅ analysis 2 → id 4 |
| 100 | 6 | `layoffs` | singleton | ❌ |
| 200 | 7, 8 | `breach` | D | ❌ |
| 200 | 9 | `probe` | singleton | ❌ |
| 300 | 10, 11, 12 | `recall` | F | ❌ |

Both pinned clusters sit in **bg 100** — a bridge can only exist within a group,
so the merge conflict requires it.

`scripts/incremental_seed_day2.sql` — **INSERT only**, no truncate, day-1 ids
untouched:

| bg | ids | title token | expected outcome |
|----|-----|-------------|------------------|
| 100 | 20 | `spill` | joins pinned A (rule 2) |
| 100 | 21 | `6*spill\|MIX\|5*bonus` | A and B stay split; 21 joins A |
| 100 | 22, 23 | `sanctions` | new cluster, fresh id |
| 200 | 24 | `breach` | joins unpinned D — no guarantee, informational |
| 400 | 30, 31 | `fresh` | new cluster in a brand-new group |

Covers both delta shapes in scope: new rows with new ids, and a new
`bg_rmpm_id`.

### 6.3 Driver

`scripts/run_incremental.sh`:

1. Require `DATABASE_URL`. Start `scripts/fake_embed_server.py` unless
   `EMBED_API_BASE_URL` is already set; `trap` kills it on exit so the whole
   test is one command.
2. `psql -f scripts/incremental_seed_day1.sql`
3. `cd ingest && go run ./cmd/ingest -stage=all`
4. `cd cluster && uv run python cluster.py`
5. Snapshot: `DROP TABLE IF EXISTS incremental_day1;`
   `CREATE TABLE incremental_day1 AS SELECT id, bg_rmpm_id, cluster_id FROM controversies;`
   (dev-only, created by the driver, absent from `schema.sql`)
6. `psql -f scripts/incremental_seed_day2.sql`
7. Repeat steps 3–4
8. `psql -v ON_ERROR_STOP=1 -f scripts/inspect_incremental.sql`

Step 3 re-embeds everything on both days. That is correct and matches
production — the full reload is the input, and incremental embedding stays out
of scope (§7).

### 6.4 Report and invariants

`scripts/inspect_incremental.sql` prints a readable report, then enforces the
invariants. Informational sections:

- **Pinned clusters, before and after** — `cluster_id`, day-1 size, today's
  size, rows gained.
- **Where each new row landed** — id, `bg_rmpm_id`, `cluster_id`, and whether
  that cluster is a preserved pinned one or newly minted.
- **Suppressed merges** — pairs of *pinned* clusters joined by a strong edge
  today, i.e. merges the pins refused. The post-hoc read of §2's silent branch,
  built like `[D]` in `inspect_clusters.sql`.
- **Unpinned churn** — count of unpinned day-1 rows whose `cluster_id` changed.
  Expected to be large; it documents the cost of the trade.

Hard invariants, each a `DO $$ ... RAISE EXCEPTION ... $$` block so
`psql -v ON_ERROR_STOP=1` exits non-zero and the driver's status propagates:

1. **Pinned stability** — no row whose day-1 `cluster_id` was pinned has a
   different `cluster_id` today. Covers the whole guarantee: id preserved *and*
   co-members not split off.
2. **No id reuse** — every `cluster_id` present today is either a preserved
   pinned id or greater than the day-1 maximum.
3. **Existing invariants still hold** — `cross_group_clusters = 0` and
   `unclustered = 0`.

`scripts/README.md` gains a section documenting the run, in the style of the
existing `inspect_*.sql` sections.

## 7. Explicitly out of scope

- **Incremental embedding via `content_hash`** — every run still re-embeds
  everything, unchanged from the main design doc §13. The daily reload is
  handled as a full reload.
- **Edited and deleted rows.** The mechanism tolerates both without special
  handling: a member that vanished from the reload is simply absent from the
  group's vertices, so the pinned set shrinks naturally; an edited row keeps its
  id and its pin, so rule 1 holds it in place even if its embedding moved. They
  are not fixtured, so this is reasoning, not a tested claim.
- **Stability for unpinned clusters.** Opportunistically carrying unpinned ids
  forward when a cluster's membership is unambiguous would cut day-to-day churn
  a lot, but nothing needs it yet.
- **Merge-conflict review table** — deferred to
  `docs/future-work/2026-08-29-merge-conflict-review.md`.
- **Scale-seed variant of the harness.** The 268.5k `scale_seed.sql` fixture
  would exercise the counter across 21k groups and catch scale-only problems;
  the small fixture catches correctness. Worth adding later.
- **Automated tests beyond this harness.** `assign_cluster_ids` is pure and
  therefore unit-testable, but the project has no Python test infrastructure
  (§13 of the main design doc) and this design does not introduce any.

## 8. Validation

`scripts/run_incremental.sh` exits `0`. Beyond the three enforced invariants,
read the report and confirm:

- pinned cluster A gained rows 20 and 21; pinned cluster B gained nothing
- row 21 landed in A, not B — rule 2's similarity comparison, not its tiebreak
- the suppressed-merge section lists exactly the A/B pair
- rows 22, 23 share one fresh id; rows 30, 31 share another
- every new id exceeds the day-1 maximum
