#!/usr/bin/env python3
"""Stage 3: per-business-group Leiden community detection.

Reads vertices (controversy_embeddings) and weighted edges (controversy_edges),
runs Leiden per bg_rmpm_id, assigns globally-unique cluster ids, and writes them
onto controversies.cluster_id via a staging table swapped in one transaction.
"""
import os
import time

import igraph as ig
import leidenalg as la
import psycopg


def claim_run(dsn):
    """Claim the pipeline_runs row `ingest` left at stage='GRAPH', or start a
    standalone row if none exists (e.g. cluster.py run without ingest first).

    The claim is a single atomic UPDATE ... WHERE run_id = (SELECT ... FOR
    UPDATE SKIP LOCKED) RETURNING, not a separate SELECT-then-UPDATE — two
    concurrent cluster.py runs must not both claim the same row (only
    concurrencyPolicy: Forbid prevents that for the CronJob path; a manual
    re-run during tuning is not protected by it).

    Committed immediately on its own connection, separately from the big
    clustering transaction below: that transaction doesn't commit until the
    very end, so if this update were part of it, no other session could ever
    observe stage='CLUSTERING' while the run is in progress, and a mid-run
    crash would roll it back to 'GRAPH' — indistinguishable from unclaimed.
    """
    with psycopg.connect(dsn, autocommit=True) as conn:
        row = conn.execute(
            "UPDATE pipeline_runs SET stage = 'CLUSTERING' "
            "WHERE run_id = ("
            "  SELECT run_id FROM pipeline_runs WHERE stage = 'GRAPH' "
            "  ORDER BY started_at DESC LIMIT 1 FOR UPDATE SKIP LOCKED"
            ") RETURNING run_id").fetchone()
        if row:
            return row[0]
        run_id = int(time.time())
        conn.execute(
            "INSERT INTO pipeline_runs (run_id, stage) VALUES (%s, 'CLUSTERING')",
            (run_id,))
        return run_id


def main():
    dsn = os.environ["DATABASE_URL"]
    # CPM resolution acts as a density/similarity threshold; keep it below the
    # typical edge weight (SIM_THRESHOLD .. 1.0). Tune against real data.
    resolution = float(os.environ.get("LEIDEN_RESOLUTION", "0.4"))
    seed = int(os.environ.get("LEIDEN_SEED", "42"))
    run_id = claim_run(dsn)

    next_cluster_id = 0
    groups = 0

    with psycopg.connect(dsn, autocommit=False) as conn:
        conn.execute("TRUNCATE controversy_clusters")

        bgs = [r[0] for r in conn.execute(
            "SELECT DISTINCT bg_rmpm_id FROM controversy_embeddings").fetchall()]

        for bg in bgs:
            groups += 1
            # NOTE: controversies with no embedding row (Stage-1 failures) are not
            # vertices here and will keep cluster_id NULL — a known POC limitation.
            vids = [r[0] for r in conn.execute(
                "SELECT controversy_id FROM controversy_embeddings WHERE bg_rmpm_id = %s",
                (bg,)).fetchall()]
            edges = conn.execute(
                "SELECT src_id, dst_id, weight FROM controversy_edges WHERE bg_rmpm_id = %s",
                (bg,)).fetchall()

            index = {v: i for i, v in enumerate(vids)}
            g = ig.Graph(n=len(vids))
            if edges:
                g.add_edges([(index[s], index[d]) for s, d, _ in edges])
                g.es["weight"] = [float(w) for _, _, w in edges]
                partition = la.find_partition(
                    g, la.CPMVertexPartition,
                    weights="weight", resolution_parameter=resolution, seed=seed)
            else:
                partition = la.find_partition(
                    g, la.CPMVertexPartition,
                    resolution_parameter=resolution, seed=seed)

            comm_to_cluster = {}
            rows = []
            for vi, comm in enumerate(partition.membership):
                if comm not in comm_to_cluster:
                    comm_to_cluster[comm] = next_cluster_id
                    next_cluster_id += 1
                rows.append((vids[vi], comm_to_cluster[comm], run_id))

            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO controversy_clusters (controversy_id, cluster_id, run_id) "
                    "VALUES (%s, %s, %s)", rows)

        # Reset all cluster_ids (and run_ids) to NULL before the swap so that
        # rows absent from this run (e.g. embedding failures) end up NULL
        # rather than keeping a stale id from a previous run that could
        # collide with a fresh cluster.
        conn.execute("UPDATE controversies SET cluster_id = NULL, run_id = NULL")

        # Atomic swap into the source table.
        conn.execute(
            "UPDATE controversies c SET cluster_id = cc.cluster_id, run_id = cc.run_id "
            "FROM controversy_clusters cc "
            "WHERE cc.controversy_id = c.id AND cc.run_id = %s", (run_id,))

        conn.execute(
            "UPDATE pipeline_runs SET stage = 'COMPLETE', completed_at = now(), "
            "leiden_resolution = %s, leiden_seed = %s, clusters_count = %s, groups_count = %s "
            "WHERE run_id = %s",
            (resolution, seed, next_cluster_id, groups, run_id))

        conn.commit()

    print(f"run {run_id}: {next_cluster_id} clusters across {groups} groups")


if __name__ == "__main__":
    main()
