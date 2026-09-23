-- DEV ONLY. Source data for scripts/run_tuning_e2e.sh: business group 500 is
-- the curated group (tune/testdata/curated_fixture.csv); 600 exists only to
-- prove prepare.sh copies a single group. Titles carry fake-embedder tokens;
-- bodies are empty. Do NOT run in production.
TRUNCATE controversies;
TRUNCATE analyses_controversies;
INSERT INTO controversies (id, bg_rmpm_id, title, body, bg_rmpm_name) VALUES
 (501, 500, 'alpha', '', 'BG-500'),
 (502, 500, 'alpha', '', 'BG-500'),
 (503, 500, 'alpha', '', 'BG-500'),
 (504, 500, '0.8*alpha|MIX|0.6*beta', '', 'BG-500'),
 (505, 500, 'gamma', '', 'BG-500'),
 (506, 500, '0.9*gamma|MIX|0.436*delta', '', 'BG-500'),
 (507, 500, 'epsilon', '', 'BG-500'),
 (601, 600, 'alpha', '', 'BG-600');
