-- inspect_clusters.sql — read-only inspection of the clustering stage (cluster.py) output.
--
-- Run the whole file:
--   psql "$DATABASE_URL" -f scripts/inspect_clusters.sql
-- Or copy-paste individual queries. Nothing here writes to the database.
-- Companion to inspect_graph.sql. See scripts/README.md.
--
-- Clustering has two opposite failure modes: OVER-MERGING (one giant cluster swallows
-- distinct controversies -> queries [A]/[B]) and OVER-SPLITTING (the same controversy
-- lands in two clusters -> query [D]).
--
-- Tunables (edit before running):
\set topn 30
\set cluster_id 0

-- [A] CLUSTER SIZE DISTRIBUTION — standalone rate + is there a monster cluster?
-- GOOD: mostly size 1 (unique controversies) plus some small multi-member clusters.
-- SUSPICIOUS: one huge cluster -> over-merging (LEIDEN_RESOLUTION or SIM_THRESHOLD too low).
SELECT size, count(*) AS clusters
FROM (SELECT cluster_id, count(*) AS size
      FROM controversies WHERE cluster_id IS NOT NULL GROUP BY cluster_id) t
GROUP BY size
ORDER BY size;

-- [B] LARGEST CLUSTERS with their members' titles — the core "are these really the same?" read.
-- Read the biggest clusters: is every member genuinely the same controversy?
SELECT cluster_id, bg_rmpm_id, count(*) AS size,
       array_agg(title ORDER BY id) AS titles
FROM controversies WHERE cluster_id IS NOT NULL
GROUP BY cluster_id, bg_rmpm_id
ORDER BY size DESC, cluster_id
LIMIT :topn;

-- [C] INSPECT ONE CLUSTER (set :cluster_id at the top) — all members with body snippets.
SELECT id, bg_rmpm_id, title, left(body, 200) AS body
FROM controversies
WHERE cluster_id = :cluster_id
ORDER BY id;

-- [D] STRONG EDGES THAT CROSS CLUSTERS — the "did we over-split?" check.
-- High-weight pairs that Leiden placed in DIFFERENT clusters. The very top ones are
-- candidates for two clusters that maybe should be one. (Weak bridges here are expected.)
SELECT e.weight,
       e.src_id, cs.cluster_id AS src_cluster, cs.title AS src_title,
       e.dst_id, cd.cluster_id AS dst_cluster, cd.title AS dst_title
FROM controversy_edges e
JOIN controversies cs ON cs.id = e.src_id
JOIN controversies cd ON cd.id = e.dst_id
WHERE cs.cluster_id <> cd.cluster_id
ORDER BY e.weight DESC
LIMIT :topn;

-- [E] WITHIN-CLUSTER COHESION — are multi-member clusters actually held together by edges?
-- internal_edges should be >= (size - 1) for a connected cluster; a low min_w flags a
-- cluster joined only by a weak / chain link worth eyeballing.
SELECT cs.cluster_id,
       count(*) AS internal_edges,
       round(min(e.weight)::numeric, 3) AS min_w,
       round(avg(e.weight)::numeric, 3) AS avg_w
FROM controversy_edges e
JOIN controversies cs ON cs.id = e.src_id
JOIN controversies cd ON cd.id = e.dst_id
WHERE cs.cluster_id = cd.cluster_id
GROUP BY cs.cluster_id
ORDER BY internal_edges DESC
LIMIT :topn;

-- [F] COVERAGE & INVARIANTS — structural sanity. Expect: unclustered = 0 (or = embedding
-- failures); cross_group_clusters = 0 (a cluster_id must NEVER span two bg_rmpm_id — the
-- global-uniqueness-within-run invariant).
SELECT
  (SELECT count(*) FROM controversies WHERE cluster_id IS NULL)          AS unclustered,
  (SELECT count(*) FROM controversies)                                   AS controversies,
  (SELECT count(DISTINCT cluster_id) FROM controversies)                 AS clusters,
  (SELECT count(*) FROM (
     SELECT cluster_id FROM controversies WHERE cluster_id IS NOT NULL
     GROUP BY cluster_id HAVING count(DISTINCT bg_rmpm_id) > 1) x)       AS cross_group_clusters,
  (SELECT count(*) FROM (
     SELECT cluster_id FROM controversies WHERE cluster_id IS NOT NULL
     GROUP BY cluster_id HAVING count(*) = 1) s)                         AS standalones;
