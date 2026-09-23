-- DEV ONLY. Day 1 of the incremental-stability harness. Driven by
-- scripts/run_incremental.sh, which supplies :b_title from bridge_geometry.py.
-- Titles carry the embed token; bodies are empty so the embedded input is the
-- bare token (fake_embed_server.py strips surrounding whitespace).
-- Do NOT run in production.
TRUNCATE controversies;
TRUNCATE analyses_controversies;

INSERT INTO controversies (id, bg_rmpm_id, title, body, bg_rmpm_name) VALUES
 -- cluster A — pinned. Three identical rows, so a clean 3-clique.
 (1, 100, 'spill',       '', 'BG-100'),
 (2, 100, 'spill',       '', 'BG-100'),
 (3, 100, 'spill',       '', 'BG-100'),
 -- cluster B — pinned. Derived to sit just BELOW SIM_THRESHOLD from A, so A and
 -- B are two clusters today and a day-2 bridge can plausibly join them.
 (4, 100, :'b_title',    '', 'BG-100'),
 (5, 100, :'b_title',    '', 'BG-100'),
 -- unpinned standalone in the same group
 (6, 100, 'layoffs',     '', 'BG-100'),
 -- unpinned cluster and standalone in a second group
 (7, 200, 'breach',      '', 'BG-200'),
 (8, 200, 'breach',      '', 'BG-200'),
 (9, 200, 'probe',       '', 'BG-200'),
 -- unpinned cluster in a third group
 (10, 300, 'recall',     '', 'BG-300'),
 (11, 300, 'recall',     '', 'BG-300'),
 (12, 300, 'recall',     '', 'BG-300');

-- One controversy from each of A and B is attached to an analysis, which pins
-- the whole cluster it belongs to.
INSERT INTO analyses_controversies (analysis_id, controversy_id) VALUES
 (1, 1),
 (2, 4);
