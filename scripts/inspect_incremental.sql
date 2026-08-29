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
