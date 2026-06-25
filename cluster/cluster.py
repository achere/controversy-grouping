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


def main():
    dsn = os.environ["DATABASE_URL"]
    # CPM resolution acts as a density/similarity threshold; keep it below the
    # typical edge weight (SIM_THRESHOLD .. 1.0). Tune against real data.
    resolution = float(os.environ.get("LEIDEN_RESOLUTION", "0.4"))
    seed = int(os.environ.get("LEIDEN_SEED", "42"))
    run_id = int(time.time())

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

        # Reset all cluster_ids to NULL before the swap so that rows absent from
        # this run (e.g. embedding failures) end up NULL rather than keeping a
        # stale id from a previous run that could collide with a fresh cluster.
        conn.execute("UPDATE controversies SET cluster_id = NULL")

        # Atomic swap into the source table.
        conn.execute(
            "UPDATE controversies c SET cluster_id = cc.cluster_id "
            "FROM controversy_clusters cc "
            "WHERE cc.controversy_id = c.id AND cc.run_id = %s", (run_id,))
        conn.commit()

    print(f"run {run_id}: {next_cluster_id} clusters across {groups} groups")


if __name__ == "__main__":
    main()
