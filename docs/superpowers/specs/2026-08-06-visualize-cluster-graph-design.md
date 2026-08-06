# Explorable Cluster Graph Visualization — Design

**Date:** 2026-08-06
**Status:** Approved (POC)

## 1. Problem

`inspect_clusters.sql` (see `scripts/README.md`) already answers "is the
clustering stage working?" — but as tables of ids and weights. Judging
*shape* (is this cluster one dense blob or a thin chain? does a cross-cluster
edge look like an obvious over-split, or a weak coincidental bridge?) is slow
to do from rows alone. This adds a companion tool that renders the same
underlying graph — `controversies` as nodes, `controversy_edges` as weighted
edges — visually, for a single business group or single cluster at a time.

**Scale constraint:** a production-shaped run has ~21,010 `bg_rmpm_id` groups
and ~268,500 controversies total (`scripts/scale_seed.sql`), and edges never
cross groups. Rendering "the whole graph" at once is not an option — the tool
must be scoped to one group or one cluster per invocation. Finding *which* id
is worth looking at stays the job of `inspect_clusters.sql` ([A]/[B]/[D]
already rank by size and cross-cluster weight); this tool doesn't re-implement
that ranking, it's the visual follow-through once you have an id.

## 2. Scope — two modes, one script

`cluster/visualize_cluster.py`, run the same way as `cluster.py` — via
`cd cluster && uv run python visualize_cluster.py`, reusing `cluster/`'s
existing `pyproject.toml`/`uv.lock` (already declares `psycopg[binary]`, the
only dependency this needs). This matches the codebase's actual convention:
`fake_embed_server.py` (stdlib-only) runs via plain `python3`, while
`cluster.py` (needs `psycopg`) runs via `cluster/`'s uv project — there's no
PEP 723 inline-script-metadata usage anywhere in this repo, so this doesn't
introduce one.

```bash
cd cluster && uv run python visualize_cluster.py --group <bg_rmpm_id>
cd cluster && uv run python visualize_cluster.py --cluster <cluster_id>
```

- `--group`: every `controversies` row with that `bg_rmpm_id`, every
  `controversy_edges` row with that `bg_rmpm_id`. The full local picture.
- `--cluster`: that cluster's members, plus their one-hop neighbors *outside*
  the cluster — the visual version of `inspect_clusters.sql` [D] (strong
  edges crossing cluster boundaries). Since edges never cross `bg_rmpm_id`,
  the neighbor lookup is scoped to the members' (single, shared) group.

## 3. Output

One self-contained HTML file per invocation:
`graph_group_<id>.html` / `graph_cluster_<id>.html`, written to the current
directory, path printed to stdout. Open it directly in a browser — no server,
no separate JSON fetch (data is inlined as a `<script>` variable).

**D3 is vendored, not CDN-loaded.** A copy of `d3.v7.min.js` is checked into
`cluster/vendor/d3.v7.min.js`; the script reads it at generation time and
inlines its full source into a `<script>` block in the output HTML. The
generated file is then fully offline-capable and portable — no internet
dependency either to generate it or to open it later, and no fragile version
drift from a CDN.

## 4. Rendering

D3 force-directed layout:

- `forceLink` — target distance shrinks as edge `weight` → 1.0 (stronger
  relationship, tighter pull).
- `forceManyBody` — repulsion so nodes don't overlap.
- `forceCenter` — keeps the graph centered in the viewport.

Nodes colored by `cluster_id` (ordinal color scale + a legend mapping color →
cluster_id). In `--cluster` mode: members of the target cluster get solid
fill; outside neighbors get a dashed border / muted fill so the cluster
boundary is visually obvious. Edge stroke width and opacity scale with
`weight`. Node labels are not drawn permanently (clutters even modest
groups) — hover shows a tooltip with id, title, body snippet, and
`cluster_id`. Zoom (scroll/pinch), pan (drag background), and node drag are
native d3-zoom / d3-drag behavior, no custom code needed.

## 5. Data queries

`--group <bg_rmpm_id>`:

```sql
SELECT id, title, cluster_id FROM controversies WHERE bg_rmpm_id = %s;
SELECT src_id, dst_id, weight FROM controversy_edges WHERE bg_rmpm_id = %s;
```

`--cluster <cluster_id>`:

```sql
-- members
SELECT id, title, bg_rmpm_id, cluster_id FROM controversies WHERE cluster_id = %s;
-- edges touching any member (within their shared bg_rmpm_id)
SELECT src_id, dst_id, weight FROM controversy_edges
WHERE bg_rmpm_id = %s AND (src_id = ANY(%s) OR dst_id = ANY(%s));
-- outside-neighbor titles/cluster_ids, for the dst/src ids not in the member set
SELECT id, title, cluster_id FROM controversies WHERE id = ANY(%s);
```

Row → `{nodes, edges}` JSON shaping (including the in-cluster/outside-cluster
classification in `--cluster` mode) is a small pure function, separate from
the DB/HTML-writing code, so it's easy to reason about even without a test
(see §7).

## 6. Error handling

- Missing `DATABASE_URL` → same clear failure as the existing scripts (they
  all read it the same way).
- Zero rows for the given `--group`/`--cluster` id → print a message, write
  nothing.
- Node count above a soft threshold (~300) → print a stderr warning
  suggesting `--cluster` instead for a smaller, more readable graph, but
  still render it. No hard cap — group sizes average ~13
  (`scripts/scale_seed.sql`), so this is a rare, non-blocking case.

## 7. Explicitly out of scope

- **Automated tests.** This project has none by design for the POC (main
  design doc §13). Validation is manual (§8), consistent with every other
  stage.
- **An index/ranking page.** `inspect_clusters.sql` already ranks groups and
  clusters worth looking at; duplicating that in Python/HTML is unnecessary
  scope. This tool starts from an id you already have.
- **Live DB queries / a running app.** Static, one-shot, file-based — matches
  every other tool in this pipeline (`cluster.py`, the `scripts/` inspection
  files).
- **Rendering an entire run at once.** Explicitly ruled out by scale (§1).

## 8. Validation

Manual, by generating and eyeballing output — no automated tests (§7):

1. Run the pipeline against dev seed data (`scripts/README.md` prerequisites).
2. `cd cluster && uv run python visualize_cluster.py --group <a known small
   bg_rmpm_id>`, open the resulting HTML, confirm: node count matches
   `SELECT count(*) FROM controversies WHERE bg_rmpm_id = ...`, edges match
   `controversy_edges`, colors group visually by `cluster_id`, zoom/pan/drag
   all work.
3. `cd cluster && uv run python visualize_cluster.py --cluster <a cluster_id
   with a known cross-cluster edge from inspect_clusters.sql [D]>`, confirm the outside
   neighbor renders dashed/muted and the crossing edge is visible.
4. Confirm the generated HTML opens with no network requests (disconnect
   network, reload) — proves D3 vendoring worked.
