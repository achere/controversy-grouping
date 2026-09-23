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
3. no other controversy joins `P`.

A pinned cluster is **static**: its membership changes only when an analyst
explicitly pins another controversy to it. It never grows automatically,
never splits, never reshuffles, never gets relabelled.

A controversy whose Leiden community touches a pinned cluster but isn't
itself pinned still gets its own (fresh) cluster id, same as any other
unpinned row — it just also carries a `candidate_cluster_id` pointing at the
pinned cluster it's most similar to, for an analyst to review and pin
explicitly if it belongs there. This is a passive annotation only; nothing
reads or acts on it automatically.

Nothing else is guaranteed for unpinned clusters. Their ids and membership
churn freely, run to run — the deliberate trade that keeps this cheap.

### Merge conflicts

New data can bridge two separately-pinned clusters `P` and `Q` into one Leiden
community. They cannot both keep their id, so **the pins win and the clusters
stay split**. A bridging row is unpinned, so — like any other unpinned row —
it gets its own fresh id and a `candidate_cluster_id` naming whichever of
`P`/`Q` it is most similar to; that still doesn't say a *merge* of `P` and `Q`
was suppressed, only that this one row is near one of them.

Recording that `P` and `Q` themselves were bridged (as opposed to a single
row's candidate pinned cluster) is deliberately deferred; see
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

Prior state is read from `controversies.cluster_id` **before** `cluster.py`
resets it — that column already holds the last completed run's assignment, so
no history table and no retention policy are needed. `controversy_clusters`
continues to be truncated each run.

One column added to both `controversies` and `controversy_clusters`, alongside
the existing `cohesion_score`/`centroid_similarity` pair and following the same
pattern (computed in Python, written through the staging table, reset to
`NULL` on every run):

```sql
ALTER TABLE controversies ADD COLUMN IF NOT EXISTS candidate_cluster_id BIGINT;
ALTER TABLE controversy_clusters ADD COLUMN IF NOT EXISTS candidate_cluster_id BIGINT;
```

`candidate_cluster_id` is a passive annotation: the pinned cluster an unpinned
row's Leiden community is closest to, for an analyst to review — never acted
on automatically.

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

    Returns (labels, next_id, candidates). labels is list[int] index-aligned
    with vids. candidates is dict[controversy_id, cluster_id]: for an unpinned
    vertex whose community touches a pinned cluster, the pinned cluster it is
    most similar to — a suggestion only, never assigned.
    """
```

Per vertex `v`, in this order:

1. **`prior[v]` is a pinned cluster `P`** → label `P`. Unconditional; overrides
   Leiden.

   This single rule delivers both halves of the guarantee. The pinned row keeps
   its id, *and* its day-1 co-members cannot be split off — if Leiden scattered
   `P` across several communities, every member is forced back to `P` regardless.

2. **Otherwise** → a fresh id from `next_id`, shared with every other
   not-yet-labelled vertex in the same community; `next_id += 1` per community.
   This applies even when the community touches one or more pinned clusters —
   a pinned cluster's membership never changes except through rule 1, so it
   never grows.

   If `v`'s community *does* touch one or more pinned clusters, `v` also gets
   a `candidates[v]` entry: the one `v` is most similar to, by the highest
   **mean weight of `v`'s edges into that cluster's members**. Ties break to
   the **lowest `cluster_id`**. A vertex with no edge into any of them
   (reachable only indirectly within the community) scores `0` against all and
   falls to the tiebreak. This is purely informational — it does not change
   `v`'s label.

The merge conflict of §2 falls out of rule 1 with no special case: a bridged
community holds members of both `P` and `Q`, so each keeps its own label by
rule 1; the bridging rows get a fresh id of their own, plus a candidate
pointing at whichever of `P`/`Q` they're closer to.

### Determinism

- Groups are iterated `ORDER BY bg_rmpm_id` (today's `SELECT DISTINCT` is
  unordered, so *new*-cluster ids vary between runs over identical data). The
  harness cannot assert anything about new ids without this.
- Vertices are iterated in `vids` order; the tiebreak in the candidate
  computation is by lowest `cluster_id`. Both make the pass reproducible.

### Group membership is assumed immutable

Rule 1 forces a row to its prior cluster regardless of Leiden. If a controversy
ever changed `bg_rmpm_id` between runs while keeping its id, that would drag its
prior cluster into a second group and break the `cross_group_clusters = 0`
invariant. The full reload preserves ids and their group, so this is assumed not
to happen; `pinned_clusters` is loaded per group from rows *currently* in that
group, so a moved row's prior cluster is simply not pinned in its new group and
falls through to rule 2. No cross-group cluster can result.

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
falls to rule 2 with no candidate, and the behavior is identical to today's.

**Writing `candidate_cluster_id`.** `assign_cluster_ids`'s third return value
is threaded into the same `controversy_clusters` insert and the same
reset/swap `UPDATE`s as `cohesion_score`/`centroid_similarity`, defaulting to
`NULL` for every vertex not present in `candidates`.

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

Fixture rows put their token in `title` and leave `body = ''` so inputs stay
canonical. Mix weights are floats, so `float(w)` above is deliberate.

### 6.2 Deriving the fixture geometry from `SIM_THRESHOLD`

Mix weights are load-bearing: if a bridge row's cosine to either pinned cluster
falls below `SIM_THRESHOLD`, that edge is never written, no bridge exists, and
**the merge-conflict case passes while testing nothing**. Hardcoding weights
means the fixture silently rots the first time anyone tunes the threshold — which
`scripts/README.md` actively tells them to do. So the geometry is derived.

The naive derivation has a hard ceiling. A mix of two *orthogonal* tokens
satisfies `cos_a² + cos_b² = 1`, so neither cosine can exceed `0.707` and no
bridge exists at `SIM_THRESHOLD ≥ 0.65`. The fix is to derive cluster **B**'s
vector too, rather than leaving it orthogonal to A: place B just *below* the
cutoff from A, so the bridge only has to span a narrow gap.

`scripts/bridge_geometry.py` (stdlib only, like `fake_embed_server.py`) reads
`SIM_THRESHOLD` and `EMBED_DIMENSIONS` from the environment and prints
shell-evalable mix expressions:

```python
BIAS  = 0.45                         # bridge sits at BIAS*alpha from A
m     = 3.0 / dim**0.5               # 3 sd of the near-orthogonality drift
cos_ab = T - m                       # B sits just BELOW threshold from A
alpha  = acos(cos_ab)                # angle between A and B
if cos((1 - BIAS) * alpha) < T + m:
    exit("cannot construct a bridge at SIM_THRESHOLD=%s" % T)
B      = (cos(alpha),        sin(alpha))          # weights over (spill, bonus)
bridge = (cos(BIAS * alpha), sin(BIAS * alpha))
```

**`BIAS` must not be `0.5`.** At the exact midpoint the bridge is equidistant
from A and B, so rule 2 resolves by its *tiebreak* rather than by similarity, and
"row 21 joins A" would silently depend on A happening to draw the lower cluster
id. `0.45` puts the bridge strictly closer to A — measured margin
`cos(br,A) - cos(br,B)` of `0.038` at `T = 0.6` and `0.021` at `T = 0.8`, positive
in 200/200 trials — so the comparison decides the outcome. It also buys range:
the midpoint construction tops out at `0.8`, the biased one at `0.85`.

The margin `m` is sized from the embedding dimension, not guessed: random unit
vectors in `DIM` dimensions are only *near*-orthogonal, with `a·b` distributed
around zero at sd `1/√DIM`. Measured against the real `fake_embed_server.py`
hash at `DIM = 1536`: sd `0.0267` (vs `1/√1536 = 0.0255`), excursions to `0.083`.
A 3-sd margin covers it.

Verified against the actual embedder over 200 token pairs per threshold:

| `SIM_THRESHOLD` | `cos(A,B)` — must stay **below** | worst `cos(br,A)` / `cos(br,B)` — must clear | violations |
|---|---|---|---|
| 0.5 | 0.423 | 0.873 / 0.812 | — |
| 0.6 | 0.565 (max observed) | 0.890 / 0.825 | 0/200 |
| 0.7 | 0.623 | 0.920 / 0.881 | — |
| 0.8 | 0.746 (max observed) | 0.939 / 0.902 | 0/200 |
| 0.85 | 0.773 | 0.953 / 0.930 | — |
| 0.9 | **infeasible** — script exits | | |

`0.9` is genuinely unconstructible at a 3-sd margin: B must sit below `0.9` from
A, which leaves no bridge angle clearing the `0.977` both sides need. The
script says so and the driver skips the merge-conflict rows, printing a
prominent `SKIPPED` line (§6.4). Everything else in the harness still runs — a
threshold outside the constructible range must not block the other invariants.

Deriving B this way also makes the fixture more realistic than the original
orthogonal `bonus`: B becomes a *related but distinct* controversy sitting just
under the cutoff, which is what a real pair of separately-analyzed clusters
looks like.


### 6.3 Fixture

`scripts/incremental_seed_day1.sql` — truncates `controversies` and
`analyses_controversies`, then inserts:

| bg | ids | title token | day-1 cluster | pinned |
|----|-----|-------------|---------------|--------|
| 100 | 1, 2, 3 | `spill` | A | ✅ analysis 1 → id 1 |
| 100 | 4, 5 | `:'b_title'` (derived, §6.2) | B | ✅ analysis 2 → id 4 |
| 100 | 6 | `layoffs` | standalone | ❌ |
| 200 | 7, 8 | `breach` | D | ❌ |
| 200 | 9 | `probe` | standalone | ❌ |
| 300 | 10, 11, 12 | `recall` | F | ❌ |

Both pinned clusters sit in **bg 100** — a bridge can only exist within a group,
so the merge conflict requires it. B's title is the derived mix expression from
§6.2, passed in by the driver as a `psql -v` variable; it places B below the
cutoff from A, so A and B are two clusters on day 1, not one.

`scripts/incremental_seed_day2.sql` — **INSERT only**, no truncate, day-1 ids
untouched:

| bg | ids | title token | expected outcome |
|----|-----|-------------|------------------|
| 100 | 20 | `spill` | joins pinned A (rule 2) |
| 100 | 21 | `:'bridge_title'` (derived, §6.2) | A and B stay split; 21 joins A |
| 100 | 22, 23 | `sanctions` | new cluster, fresh id |
| 200 | 24 | `breach` | joins unpinned D — no guarantee, informational |
| 400 | 30, 31 | `fresh` | new cluster in a brand-new group |

Covers both delta shapes in scope: new rows with new ids, and a new
`bg_rmpm_id`.

### 6.4 Driver

`scripts/run_incremental.sh`:

1. Require `DATABASE_URL`. Start `scripts/fake_embed_server.py` unless
   `EMBED_API_BASE_URL` is already set; `trap` kills it on exit so the whole
   test is one command.
2. `eval "$(python3 scripts/bridge_geometry.py)"` — derives the fixture geometry
   from `SIM_THRESHOLD` / `EMBED_DIMENSIONS` (§6.2), setting `FIXTURE_B_TITLE`
   and `FIXTURE_BRIDGE_TITLE`. On an infeasible threshold the script exits
   non-zero with its message; the driver then sets `SKIP_BRIDGE=1`, prints a
   prominent `SKIPPED: merge-conflict case not constructible at
   SIM_THRESHOLD=<T>`, and substitutes a plain orthogonal token for B so the
   rest of the fixture still runs.
3. `psql -v b_title="$FIXTURE_B_TITLE" -f scripts/incremental_seed_day1.sql`
4. `cd ingest && go run ./cmd/ingest -stage=all`
5. `cd cluster && uv run python cluster.py`
6. Snapshot: `DROP TABLE IF EXISTS incremental_day1;`
   `CREATE TABLE incremental_day1 AS SELECT id, bg_rmpm_id, cluster_id FROM controversies;`
   (dev-only, created by the driver, absent from `schema.sql`)
7. `psql -v bridge_title="$FIXTURE_BRIDGE_TITLE" -f scripts/incremental_seed_day2.sql`
8. Repeat steps 4–5
9. `psql -v ON_ERROR_STOP=1 -v skip_bridge="${SKIP_BRIDGE:-0}" -f scripts/inspect_incremental.sql`

Step 4 re-embeds everything on both days. That is correct and matches
production — the full reload is the input, and incremental embedding stays out
of scope (§7).

### 6.5 Report and invariants

`scripts/inspect_incremental.sql` prints a readable report, then enforces the
invariants. Informational sections:

- **Pinned clusters, before and after** — `cluster_id`, day-1 size, today's
  size, rows gained (must be `0`: pinned clusters are static).
- **Where each new row landed** — id, `bg_rmpm_id`, `cluster_id`,
  `candidate_cluster_id`, and whether it landed in a fresh cluster with or
  without a pinned candidate.
- **Suppressed merges** — rows whose edges reach into members of two distinct
  pinned clusters without joining either, i.e. merges the pins refused. Since
  a bridging row no longer joins any pinned cluster, the signal is read off
  its edges directly rather than off which cluster it landed in.
- **Unpinned churn** — count of unpinned day-1 rows whose `cluster_id` changed.
  Expected to be large; it documents the cost of the trade.

Hard invariants, each a `DO $$ ... RAISE EXCEPTION ... $$` block so
`psql -v ON_ERROR_STOP=1` exits non-zero and the driver's status propagates:

1. **Pinned stability** — no row whose day-1 `cluster_id` was pinned has a
   different `cluster_id` today. Covers half the guarantee: id preserved *and*
   co-members not split off.
1b. **Pinned clusters are static** — no row absent from day 1 now carries a
   pinned `cluster_id`. Covers the other half: nothing joins a pinned cluster
   the algorithm didn't put there on day 1.
2. **No id reuse** — every `cluster_id` present today is either a preserved
   pinned id or greater than the day-1 maximum.
3. **Existing invariants still hold** — `cross_group_clusters = 0` and
   `unclustered = 0`.
4. **The bridge actually exists** (skipped when `:skip_bridge = 1`) — row 21 has
   an edge to at least one member of pinned cluster A *and* to at least one
   member of pinned cluster B. Without this the derivation in §6.2 could be
   wrong — a threshold change, a drift excursion, an arithmetic slip — and the
   merge-conflict case would pass vacuously. This is the assertion that makes
   the derived geometry trustworthy rather than merely plausible.
5. **The merge was actually suppressed** (same skip) — A and B are still two
   distinct `cluster_id`s today, and the suppressed-merges section is non-empty.
   Invariant 4 proves the conflict was constructed; this proves the pins won.

Invariants 4 and 5 also cover day 1 implicitly: if the derived B had landed
*above* the cutoff from A, the two would have been one cluster on day 1, there
would be no pair to keep apart, and invariant 5 would fail.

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
- **Bridging at `SIM_THRESHOLD >= 0.9`.** Infeasible with a single bridge row at
  a 3-sd margin (§6.2). A chain of intermediate rows, each within `arccos(T)` of
  the next, generalizes to any threshold, but a long chain is exactly the shape
  CPM Leiden tends to break apart, so whether the conflict would even arise
  becomes emergent rather than constructed. Not worth it unless that range
  matters.
- **Scale-seed variant of the harness.** The 268.5k `scale_seed.sql` fixture
  would exercise the counter across 21k groups and catch scale-only problems;
  the small fixture catches correctness. Worth adding later.
- **New test infrastructure or dependencies.** `cluster/pyproject.toml` gains
  nothing. `assign_cluster_ids` *is* unit-tested, because it carries the entire
  guarantee and verifying it only through a full database round-trip would be
  poor test design — but with stdlib `unittest`, run as
  `uv run python -m unittest`, so no dependency is added. The same applies to
  the derived fixture geometry in `scripts/`. Everything else is verified the
  way this repo verifies things: run the pipeline, read the SQL output.
  (Amended 2026-08-29 while writing the implementation plan; the original text
  ruled out automated tests entirely, which was the wrong call for a pure
  function this load-bearing.)

## 8. Validation

`scripts/run_incremental.sh` exits `0`. Beyond the three enforced invariants,
read the report and confirm:

- `python3 scripts/bridge_geometry.py` prints two mix expressions at the
  configured `SIM_THRESHOLD`, and exits non-zero with a clear message at `0.9`
- pinned cluster A gained rows 20 and 21; pinned cluster B gained nothing
- row 21 landed in A, not B — rule 2's similarity comparison, not its tiebreak
- the suppressed-merge section lists exactly the A/B pair
- rows 22, 23 share one fresh id; rows 30, 31 share another
- every new id exceeds the day-1 maximum
