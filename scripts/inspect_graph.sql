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
       (SELECT count(*) FROM controversy_edges WHERE weight >= t.threshold) AS edges_kept
FROM (VALUES (0.6::real), (0.7::real), (0.8::real), (0.9::real)) AS t(threshold)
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
-- (Groups with no edges show edges = 0 and NULL avg_weight/max_weight.)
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
