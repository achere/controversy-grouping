# Future work: surfacing suppressed cluster merges for review

**Date:** 2026-08-29
**Status:** Deferred — not implemented

## Context

`docs/superpowers/specs/2026-08-29-incremental-cluster-stability-design.md` makes
clusters attached to an analysis (**pinned**) stable across daily runs: a pinned
cluster keeps its `cluster_id` and its members, and can only grow.

That creates one case the pipeline resolves **silently**. When new data bridges
two separately-pinned clusters `P` and `Q` into a single Leiden community, they
cannot both keep their id, so the pins win: `P` and `Q` stay split, and the
bridging rows attach to whichever they are more similar to.

The information that the data now says `P` and `Q` are the same real-world
controversy is discarded. Two analysts may hold two analyses of one event and
never learn it.

## What was decided

Implement the silent behavior; document this alternative for when it's needed.

## The alternative

Record each suppressed merge instead of dropping it:

```sql
CREATE TABLE IF NOT EXISTS cluster_merge_candidates (
    run_id       BIGINT NOT NULL,
    lo_cluster_id BIGINT NOT NULL,   -- the two pinned cluster ids, sorted
    hi_cluster_id BIGINT NOT NULL,
    bridge_weight REAL   NOT NULL,   -- strongest edge across the boundary
    PRIMARY KEY (run_id, lo_cluster_id, hi_cluster_id)
);
```

`assign_cluster_ids` already has everything needed at the moment it applies rule
2 — it knows the community held members of more than one pinned cluster, and it
has the edge weights it compared. Writing a row there is cheap.

An analyst UI (or just a query) then lists the pairs an analysis should probably
consolidate, strongest bridge first. Resolution stays a human decision: nothing
in the pipeline should merge two pinned clusters on its own, since that
necessarily changes one analysis's `cluster_id`.

## Detecting it today, without the table

The same pairs are recoverable after the fact from stored edges — this is what
`scripts/inspect_incremental.sql` does in its "suppressed merges" section: strong
edges whose two endpoints sit in different clusters that are both pinned. The
post-hoc query is enough for verification during testing; it is less convenient
than a table for an ongoing analyst workflow, since it must be re-derived on
demand and it cannot distinguish a merge suppressed *this* run from one
suppressed weeks ago.
