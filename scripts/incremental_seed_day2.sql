-- DEV ONLY. Day 2 of the incremental-stability harness: the daily full reload
-- as an INSERT-only delta, since the reload preserves every existing id. Driven
-- by scripts/run_incremental.sh, which supplies :bridge_title.
-- Do NOT run in production.
INSERT INTO controversies (id, bg_rmpm_id, title, body, bg_rmpm_name) VALUES
 -- exact duplicate of cluster A: must NOT join pinned A (pinned clusters are
 -- static), gets its own fresh cluster and a candidate_cluster_id pointing at A
 (20, 100, 'spill',          '', 'BG-100'),
 -- bridges pinned A and pinned B. Derived to clear SIM_THRESHOLD against BOTH
 -- while leaning toward A, so the pins must refuse the merge; this row gets its
 -- own fresh cluster with a candidate_cluster_id of A, by similarity rather
 -- than by the tiebreak.
 (21, 100, :'bridge_title',  '', 'BG-100'),
 -- novel pair: a genuinely new cluster with a fresh id
 (22, 100, 'sanctions',      '', 'BG-100'),
 (23, 100, 'sanctions',      '', 'BG-100'),
 -- joins UNPINNED cluster D: no guarantee applies, informational only
 (24, 200, 'breach',         '', 'BG-200'),
 -- brand-new business group, which is what shifts ids under the old counter
 (30, 400, 'fresh',          '', 'BG-400'),
 (31, 400, 'fresh',          '', 'BG-400');
