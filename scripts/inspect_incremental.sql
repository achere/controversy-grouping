-- DEV ONLY. Read-only report for the incremental-stability harness. Compares
-- the incremental_day1 snapshot against today's clustering.
-- Run via scripts/run_incremental.sh. Do NOT run in production.
\pset pager off

\echo '=== [1] Pinned clusters: before and after (must be static: rows_gained = 0) ==='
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

\echo '=== [2] Where each new row landed (and its candidate pinned cluster, if any) ==='
WITH pinned AS (
    SELECT DISTINCT d.cluster_id
    FROM incremental_day1 d
    JOIN analyses_controversies ac ON ac.controversy_id = d.id
    WHERE d.cluster_id IS NOT NULL
)
SELECT c.id, c.bg_rmpm_id, c.title, c.cluster_id, c.candidate_cluster_id,
       CASE WHEN c.cluster_id IN (SELECT cluster_id FROM pinned)
            THEN 'IMPOSSIBLE: landed in a pinned cluster'
            WHEN c.candidate_cluster_id IS NOT NULL
            THEN 'new cluster, candidate for pinned cluster ' || c.candidate_cluster_id
            ELSE 'new cluster' END AS landed_in
FROM controversies c
WHERE c.id NOT IN (SELECT id FROM incremental_day1)
ORDER BY c.id;

\echo '=== [3] Suppressed merges: a row with edges into two different pinned clusters ==='
-- A direct edge between two pinned clusters' own members would only ever be a
-- same-cluster edge (I1) or never happen (pins never merge), so the signal now
-- is indirect: some row's edges reach into members of two distinct pinned
-- clusters, without ever joining either -- exactly the case candidate_cluster_id
-- flags for its single best match, generalized to both sides of a bridge.
WITH pinned AS (
    SELECT DISTINCT d.cluster_id
    FROM incremental_day1 d
    JOIN analyses_controversies ac ON ac.controversy_id = d.id
    WHERE d.cluster_id IS NOT NULL
),
touches AS (
    SELECT e.src_id AS bridge_id, cd.cluster_id AS pinned_cluster, e.weight
    FROM controversy_edges e
    JOIN controversies cd ON cd.id = e.dst_id
    WHERE cd.cluster_id IN (SELECT cluster_id FROM pinned)
    UNION ALL
    SELECT e.dst_id AS bridge_id, cs.cluster_id AS pinned_cluster, e.weight
    FROM controversy_edges e
    JOIN controversies cs ON cs.id = e.src_id
    WHERE cs.cluster_id IN (SELECT cluster_id FROM pinned)
)
SELECT bridge_id,
       LEAST(min(pinned_cluster), max(pinned_cluster))    AS lo_cluster_id,
       GREATEST(min(pinned_cluster), max(pinned_cluster)) AS hi_cluster_id,
       max(weight)                                        AS strongest_bridge
FROM touches
GROUP BY bridge_id
HAVING count(DISTINCT pinned_cluster) > 1
ORDER BY 4 DESC;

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

-- [I1b] Pinned clusters are static: no row absent from day 1 (i.e. not already
-- a member) has since been assigned into a pinned cluster_id. Growth would
-- otherwise be invisible -- I1 only checks that day-1 members stayed put.
DO $$
DECLARE n bigint;
BEGIN
    SELECT count(*) INTO n
    FROM controversies c
    WHERE c.cluster_id IN (
        SELECT DISTINCT d.cluster_id FROM incremental_day1 d
        JOIN analyses_controversies ac ON ac.controversy_id = d.id
        WHERE d.cluster_id IS NOT NULL)
      AND c.id NOT IN (SELECT id FROM incremental_day1);
    IF n > 0 THEN
        RAISE EXCEPTION '[I1b] % row(s) not present on day 1 were assigned into a pinned cluster', n;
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
    -- Row 21 (the bridge) never joins A or B now (pinned clusters are static),
    -- so the suppressed-merge signal is its edges reaching into both today's
    -- A and B, same check as I4 but against today's (post-pin-stability)
    -- cluster ids rather than day-1's.
    SELECT count(*) INTO bridges
    FROM controversy_edges e
    JOIN controversies d
      ON d.id = CASE WHEN e.src_id = 21 THEN e.dst_id ELSE e.src_id END
    WHERE 21 IN (e.src_id, e.dst_id) AND d.cluster_id = a_cluster;
    IF bridges = 0 THEN
        RAISE EXCEPTION '[I5] bridge row 21 has no edge into pinned cluster A '
                        'today, so no merge was ever suppressed';
    END IF;
    SELECT count(*) INTO bridges
    FROM controversy_edges e
    JOIN controversies d
      ON d.id = CASE WHEN e.src_id = 21 THEN e.dst_id ELSE e.src_id END
    WHERE 21 IN (e.src_id, e.dst_id) AND d.cluster_id = b_cluster;
    IF bridges = 0 THEN
        RAISE EXCEPTION '[I5] bridge row 21 has no edge into pinned cluster B '
                        'today, so no merge was ever suppressed';
    END IF;
END $$;

\endif

\echo 'ALL INVARIANTS PASSED'
