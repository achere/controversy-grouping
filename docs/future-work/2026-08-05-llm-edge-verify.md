# Future work: LLM verify/rerank on borderline edges

**Status:** deferred (captured 2026-08-05). Not scheduled. This is a design
sketch to revisit after the embedding-input and threshold levers are exhausted.

**Problem it targets:** individual controversies landing in the "wrong" cluster
because two *different events* at the *same company/category* embed as
topically similar (weights ~0.72–0.77). Leiden then merges them on aggregate
density. `SIM_THRESHOLD` alone can't fix this without also dropping weakly-embedded
true matches — it trades precision against recall on a single knob.

## Core idea

A precision filter that sits **between the graph stage and Leiden**. Edges are
Leiden's only input, so a wrong edge is what produces a wrong cluster. Prune the
bad edges before Leiden runs and you fix the clustering without touching Leiden.

The property that makes it worth the complexity: **it decouples recall from
precision.**

- **Lower** `SIM_THRESHOLD` (e.g. 0.6 → 0.55) so embeddings do cheap,
  high-recall candidate generation — catch every plausible pair, including weak
  true matches.
- **LLM-verify only the ambiguous band** to restore precision — kill the
  topic-similar-but-different-event edges the low threshold let in.

Embeddings do coarse recall over *all* pairs (cheap); the LLM does precise
event-identity judgment over only the *uncertain subset* (expensive but small).

## Which edges to verify

Only the ambiguous weight band — not all edges:

```sql
SELECT e.src_id, e.dst_id, e.weight,
       s.title, s.body, d.title, d.body
FROM controversy_edges e
JOIN controversies s ON s.id = e.src_id
JOIN controversies d ON d.id = e.dst_id
WHERE e.weight >= 0.55 AND e.weight < 0.85   -- tune upper bound to near-dup floor
ORDER BY e.src_id, e.dst_id;
```

Above ~0.85 → trust it's the same event (near-duplicate); below threshold → no
edge. The 0.55–0.85 band is a fraction of all edges — that's what keeps this
affordable.

## What the LLM decides

A focused pairwise judgment embeddings can't make — event identity, not topical
similarity:

> "Do these two describe the **same specific incident** (same event, same
> occasion), or two different ones — even if they share a company and a
> category? Same company + same type but different incident/date → different."

Return `same | related | different`, temperature 0. **Drop `different` edges**
(optionally down-weight `related` to just above threshold, keep `same`). This
naturally ignores shared-company scaffolding — no entity stripping required.

## Cost control (three multipliers)

1. **Band gating** — only the uncertain fraction of edges.
2. **Content-hash cache** — `controversy_embeddings.content_hash` already exists.
   Cache verdicts keyed on the canonical pair of hashes so daily re-runs only pay
   for genuinely new/changed pairs:
   ```sql
   CREATE TABLE edge_verdicts (
     lo_hash text, hi_hash text,   -- the two content_hashes, sorted
     verdict text,                 -- same | related | different
     PRIMARY KEY (lo_hash, hi_hash)
   );
   ```
3. **Batching + cheap model** — Haiku-class task. Send ~15–25 pairs per call as a
   JSON array in, JSON verdicts out. Keep batches modest so per-pair attention
   stays high.

Rough shape: first full run over the borderline band is tens of thousands of
edges → batched, a few hundred cheap-model calls (dollars, once). After that the
cache means each daily run is a handful of new pairs.

## Where it lives

A new `-stage=verify` in the ingest binary fits cleanly — it already has the
OpenAI SDK, the errgroup worker pool, and the edges. Flow:

```
verify stage:
  rows := ListBorderlineEdges(0.55, 0.85)
  fan out over worker pool, batched:
    for each batch of ~20 pairs:
      check edge_verdicts cache (by hash pair) → skip cached
      LLM call on the uncached ones → parse verdicts → upsert cache
    for verdict == "different": DeleteEdge(src,dst)
  (then Leiden runs on the pruned graph)
```

Edges are already canonicalized `src < dst`, so each undirected edge is judged
once.

## Guardrails

- **Fail-safe = keep the edge.** On API error or unparseable response, do NOT
  drop — default to current embedding-only behavior so a transient LLM outage
  degrades gracefully instead of shredding the graph.
- **Determinism:** temperature 0 + the cache makes runs stable (Leiden is
  already seeded).
- Adds an LLM dependency to the daily pipeline, but gated to a small band, so
  blast radius is bounded.

## Cheaper cousin (if starting smaller)

Skip the pre-Leiden edge pass; instead **audit only flagged clusters post-hoc** —
run Leiden, then LLM-check membership for clusters that `inspect_clusters.sql [D]`
surfaces (strong cross-cluster edges) or that are suspiciously large. Fewer calls,
but reacts to problems instead of preventing them, and can't un-merge cleanly.
Edge-level pre-Leiden is the better design; cluster-audit is the low-effort probe.

## Relationship to other levers

Complements, doesn't replace: embedding-input engineering (strip group-constant
company name from `buildInput`) and `SIM_THRESHOLD`/`LEIDEN_RESOLUTION` tuning.
Do those first; reach for the LLM verify when genuinely ambiguous pairs remain.
