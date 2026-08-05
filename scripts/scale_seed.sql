-- DEV-ONLY. ~268.5k controversies in a PRODUCTION-SHAPED group-size
-- distribution (see 2026-07-06-phase-a-per-group-set-based-knn-design.md §7).
-- Rows are planted into clusters of 5 identical-text rows; under the
-- deterministic fake embedder each block is a clean 5-clique (10 edges). All
-- group sizes are multiples of 5, so the whole pipeline has a closed-form
-- expected result:
--   268,500 rows / 21,010 groups / 53,700 clusters / 537,000 edges
--   / 0 split / 0 cross-group.
-- Do NOT run in production.
TRUNCATE controversies;
WITH group_spec(bg, sz) AS (
    SELECT g, 5   FROM generate_series(1, 20000) g          -- band D: <=100 rows
    UNION ALL
    SELECT g, 150 FROM generate_series(20001, 21000) g      -- band C: 100-1k rows
    UNION ALL
    SELECT bg, sz FROM (VALUES
        (21001, 3000), (21002, 2500), (21003, 2000), (21004, 2000),
        (21005, 1500), (21006, 1500), (21007, 1500), (21008, 1500),
        (21009, 1500), (21010, 1500)
    ) b(bg, sz)                                             -- band B: >1k rows
),
planted AS (
    SELECT s.bg,
           row_number() OVER (PARTITION BY s.bg) AS rn
    FROM group_spec s
    CROSS JOIN LATERAL generate_series(1, s.sz) AS gs(r)
)
INSERT INTO controversies (id, bg_rmpm_id, title, body, bg_rmpm_name)
SELECT row_number() OVER () AS id,
       bg,
       'cluster ' || bg || '-' || ((rn - 1) / 5),
       'body '    || bg || '-' || ((rn - 1) / 5),
       'BG-' || bg   -- exercises the strip path; absent from title/body so no-op
FROM planted;
