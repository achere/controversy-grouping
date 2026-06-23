-- DEV-ONLY. ~100k controversies across 5 business groups, planted into clusters
-- of 5 identical-text rows (members of a cluster share text AND bg_rmpm_id).
-- With the deterministic fake embedding server each planted cluster gets
-- identical vectors, so a correct pipeline merges each set of 5 into one
-- cluster_id. Do NOT run in production.
TRUNCATE controversies;
INSERT INTO controversies (id, bg_rmpm_id, title, body)
SELECT gs,
       ((gs - 1) / 5) % 5,
       'cluster ' || ((gs - 1) / 5),
       'body '    || ((gs - 1) / 5)
FROM generate_series(1, 100000) AS gs;
