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
