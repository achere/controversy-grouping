# Task 5 Report: Stage 3 Leiden Clustering

## What Was Created

- `python/requirements.txt`: Lists `psycopg[binary]`, `python-igraph`, and `leidenalg`
- `python/cluster.py`: Per-business-group Leiden community detection script using `CPMVertexPartition` at `LEIDEN_RESOLUTION=0.4`, `LEIDEN_SEED=42`
- `.gitignore`: Added `.venv/` entry

All three files were committed in commit `3d44f28 feat: stage 3 Leiden clustering`.

## Environment Path Used: A (Local Python 3.14)

Step A succeeded on the first try. Python 3.14.6 is installed locally and all three wheels had prebuilt binaries for `macosx_11_0_arm64`:

- `psycopg-binary-3.3.4-cp314-cp314-macosx_11_0_arm64.whl` (cp314 wheel, built for Python 3.14)
- `igraph-1.0.0-cp39-abi3-macosx_11_0_arm64.whl` (abi3 stable ABI, compatible)
- `leidenalg-0.12.0-cp38-abi3-macosx_11_0_arm64.whl` (abi3 stable ABI, compatible)

No fallback to Step B (Podman container) was needed.

Commands run:
```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r python/requirements.txt
export DATABASE_URL='postgres://postgres:postgres@localhost:5432/controversies?sslmode=disable'
python3 python/cluster.py
```

## Script Output

```
run 1782212258: 3 clusters across 2 groups
```

## Verification Queries and Output

### Per-row cluster_id grouping
```sql
SELECT id, bg_rmpm_id, cluster_id FROM controversies ORDER BY id;
```
```
 id | bg_rmpm_id | cluster_id
----+------------+------------
  1 |        100 |          0
  2 |        100 |          0
  3 |        100 |          1
  4 |        200 |          2
  5 |        200 |          2
(5 rows)
```
Rows 1 and 2 (bg 100, connected by edge with weight 100) share cluster_id 0. Row 3 (bg 100, no edges) is its own cluster_id 1. Rows 4 and 5 (bg 200, connected by edge with weight 200) share cluster_id 2. Grouping is correct.

### Null cluster count
```sql
SELECT count(*) AS null_clusters FROM controversies WHERE cluster_id IS NULL;
```
```
 null_clusters
---------------
             0
(1 row)
```
No NULLs — all 5 controversies assigned a cluster.

### Cluster distribution
```sql
SELECT cluster_id, count(*) FROM controversies GROUP BY cluster_id ORDER BY cluster_id;
```
```
 cluster_id | count
------------+-------
          0 |     2
          1 |     1
          2 |     2
(3 rows)
```
Exactly 3 distinct cluster_ids. No cluster_id is shared across the two business groups (bg 100 → ids 0, 1; bg 200 → id 2). Globally unique within the run.

## Files Changed

| File | Change |
|------|--------|
| `python/requirements.txt` | Created (3 deps) |
| `python/cluster.py` | Created (verbatim from brief) |
| `.gitignore` | Added `.venv/` line |

## Deviations

None. Code used verbatim from the brief. Environment path A succeeded with no modifications.

## Concerns

None. All verification checks passed as expected.

## Fix: cursor hygiene + gap comment

### Changes Made

1. **Cursor hygiene** (`python/cluster.py` line 63): Replaced `conn.cursor().executemany(...)` (leaked unclosed cursor) with `with conn.cursor() as cur: cur.executemany(...)`. The context manager closes the cursor deterministically — same behavior, no resource leak.
   - Note: The fix description prescribed `conn.executemany(...)` directly on the Connection, but psycopg3's `Connection` object has no `executemany` method (only `execute`). The cursor context-manager form is the correct psycopg3 idiom and fully satisfies the no-leak intent.

2. **Gap comment** (`python/cluster.py` near the vertex-source query): Added a comment noting that controversies with no embedding row (Stage-1 failures) are not vertices in the graph and will keep `cluster_id NULL` — a known POC limitation.

### Verification Output

```
$ python3 python/cluster.py
run 1782212523: 3 clusters across 2 groups
```

```
$ psql "$DATABASE_URL" -c "SELECT id,bg_rmpm_id,cluster_id FROM controversies ORDER BY id;"
 id | bg_rmpm_id | cluster_id
----+------------+------------
  1 |        100 |          0
  2 |        100 |          0
  3 |        100 |          1
  4 |        200 |          2
  5 |        200 |          2
(5 rows)
```

```
$ psql "$DATABASE_URL" -c "SELECT count(*) FROM controversies WHERE cluster_id IS NULL;"
 count
-------
     0
(1 row)
```

Rows 1 & 2 share a cluster; rows 4 & 5 share a different cluster; row 3 is alone. Null count = 0. All checks pass.

## Fix: clear stale cluster_id before swap

### Diff Summary

Added a `UPDATE controversies SET cluster_id = NULL` statement inside the same transaction, immediately before the existing swap `UPDATE ... FROM controversy_clusters ... WHERE run_id=%s`. A comment explains why: rows absent from the current run (e.g. embedding failures) would otherwise retain stale cluster_ids from previous runs, which could collide with fresh cluster ids since `next_cluster_id` resets to 0 every run.

```diff
-        # Atomic swap into the source table.
+        # Reset all cluster_ids to NULL before the swap so that rows absent from
+        # this run (e.g. embedding failures) end up NULL rather than keeping a
+        # stale id from a previous run that could collide with a fresh cluster.
+        conn.execute("UPDATE controversies SET cluster_id = NULL")
+
+        # Atomic swap into the source table.
         conn.execute(
             "UPDATE controversies c SET cluster_id = cc.cluster_id "
             "FROM controversy_clusters cc "
             "WHERE cc.controversy_id = c.id AND cc.run_id = %s", (run_id,))
```

### Verification Output

**Baseline run (all 5 rows embedded):**
```
$ psql "$DATABASE_URL" -c "SELECT id,bg_rmpm_id,cluster_id FROM controversies ORDER BY id;"
 id | bg_rmpm_id | cluster_id
----+------------+------------
  1 |        100 |          0
  2 |        100 |          0
  3 |        100 |          1
  4 |        200 |          2
  5 |        200 |          2
(5 rows)
```
Rows 1,2 share cluster_id=0; row 3 alone at cluster_id=1; rows 4,5 share cluster_id=2. Null count=0.

**After deleting embedding for controversy 3 and re-running cluster.py:**
```
$ psql "$DATABASE_URL" -c "SELECT id,bg_rmpm_id,cluster_id FROM controversies ORDER BY id;"
 id | bg_rmpm_id | cluster_id
----+------------+------------
  1 |        100 |          0
  2 |        100 |          0
  3 |        100 |
  4 |        200 |          1
  5 |        200 |          1
(5 rows)

$ psql "$DATABASE_URL" -c "SELECT count(*) FROM controversies WHERE cluster_id IS NULL;"
 count
-------
     1
(1 row)
```
Row 3 is NULL (correct — no embedding this run). Rows 1,2 share cluster_id=0; rows 4,5 share cluster_id=1. Null count=1. Two distinct non-null cluster ids — no stale-id collision. Without the fix, row 3 would have retained cluster_id=1 from the baseline run, colliding with the fresh cluster assigned to rows 4,5.
