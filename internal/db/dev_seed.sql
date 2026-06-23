-- DEV ONLY. Inserts sample rows for local smoke runs. The table is created by
-- schema.sql (applied when grouper starts). Do NOT run this in production.
TRUNCATE controversies;
INSERT INTO controversies (id, bg_rmpm_id, title, body) VALUES
 (1, 100, 'Factory waste spill', 'A chemical spill occurred at the plant in 2021.'),
 (2, 100, 'Factory waste spill', 'A chemical spill occurred at the plant in 2021.'),
 (3, 100, 'Executive bonus scandal', 'Leadership awarded large bonuses amid layoffs.'),
 (4, 200, 'Data breach disclosure', 'Customer records were exposed in a breach.'),
 (5, 200, 'Data breach disclosure', 'Customer records were exposed in a breach.');
