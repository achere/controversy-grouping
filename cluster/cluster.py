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

from stability import assign_cluster_ids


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

    groups = 0

    with psycopg.connect(dsn, autocommit=False) as conn:
        conn.execute("TRUNCATE controversy_clusters")

        # Fresh ids start above every id ever minted, so they can never collide
        # with a preserved pinned id. Read before the reset near the end of this
        # transaction, which is what clears cluster_id.
        next_cluster_id = conn.execute(
            "SELECT COALESCE(MAX(cluster_id), -1) + 1 FROM controversies").fetchone()[0]

        # Last completed run's assignment, and which of those clusters are
        # pinned by an analysis. Keyed per group: a controversy that changed
        # bg_rmpm_id must not drag its old cluster into the new group, which
        # would break the cross-group invariant.
        prior = dict(conn.execute(
            "SELECT id, cluster_id FROM controversies "
            "WHERE cluster_id IS NOT NULL").fetchall())
        pinned_by_bg = {}
        for bg, cid in conn.execute(
                "SELECT c.bg_rmpm_id, c.cluster_id FROM controversies c "
                "JOIN analyses_controversies ac ON ac.controversy_id = c.id "
                "WHERE c.cluster_id IS NOT NULL "
                "GROUP BY 1, 2").fetchall():
            pinned_by_bg.setdefault(bg, set()).add(cid)

        # ORDER BY so two runs over identical data mint identical fresh ids.
        bgs = [r[0] for r in conn.execute(
            "SELECT DISTINCT bg_rmpm_id FROM controversy_embeddings "
            "ORDER BY bg_rmpm_id").fetchall()]

        for bg in bgs:
            groups += 1
            # NOTE: controversies with no embedding row (Stage-1 failures) are not
            # vertices here and will keep cluster_id NULL — a known POC limitation.
            vids = [r[0] for r in conn.execute(
                "SELECT controversy_id FROM controversy_embeddings "
                "WHERE bg_rmpm_id = %s ORDER BY controversy_id",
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

            # Map Leiden's communities onto final cluster ids, preserving any
            # cluster an analysis has pinned. Must happen before cohesion below:
            # cohesion is about the FINAL cluster, not Leiden's raw community.
            labels, next_cluster_id, candidates = assign_cluster_ids(
                vids, partition.membership, edges, prior,
                pinned_by_bg.get(bg, set()), next_cluster_id)

            # Per-vertex mean weight of edges that stay within its final cluster;
            # edges crossing into a different cluster don't count toward cohesion.
            same_cluster_weight = [0.0] * len(vids)
            same_cluster_count = [0] * len(vids)
            for s, d, w in edges:
                si, di = index[s], index[d]
                if labels[si] == labels[di]:
                    fw = float(w)
                    same_cluster_weight[si] += fw
                    same_cluster_count[si] += 1
                    same_cluster_weight[di] += fw
                    same_cluster_count[di] += 1

            rows = []
            for vi in range(len(vids)):
                # NULL (not 0) when there's no same-cluster edge to average:
                # true standalones, and nodes whose edges all leave the cluster.
                cohesion = (same_cluster_weight[vi] / same_cluster_count[vi]
                            if same_cluster_count[vi] else None)
                rows.append((vids[vi], labels[vi], run_id, cohesion,
                             candidates.get(vids[vi])))

            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO controversy_clusters "
                    "(controversy_id, cluster_id, run_id, cohesion_score, "
                    "candidate_cluster_id) "
                    "VALUES (%s, %s, %s, %s, %s)", rows)

        # Cluster-centroid similarity, computed once over the whole run (not
        # per group): avg(embedding) grouped by cluster_id, then each member's
        # cosine similarity to its own cluster's centroid. Done in SQL via
        # pgvector's avg(vector) aggregate so no embeddings are pulled into
        # Python. controversy_clusters was TRUNCATEd above, so it holds only
        # this run's rows — the run_id filters below don't need an index.
        conn.execute(
            "UPDATE controversy_clusters cc "
            "SET centroid_similarity = 1 - (ce.embedding <=> centroids.avg_embedding) "
            "FROM controversy_embeddings ce, "
            "(SELECT cc2.cluster_id, avg(ce2.embedding) AS avg_embedding "
            " FROM controversy_clusters cc2 JOIN controversy_embeddings ce2 "
            "   ON ce2.controversy_id = cc2.controversy_id "
            " WHERE cc2.run_id = %s GROUP BY cc2.cluster_id) centroids "
            "WHERE cc.controversy_id = ce.controversy_id AND cc.cluster_id = centroids.cluster_id "
            "AND cc.run_id = %s",
            (run_id, run_id))

        # Reset all cluster_ids (and run_ids) to NULL before the swap so that
        # rows absent from this run (e.g. embedding failures) end up NULL
        # rather than keeping a stale id from a previous run that could
        # collide with a fresh cluster.
        conn.execute(
            "UPDATE controversies SET cluster_id = NULL, run_id = NULL, "
            "cohesion_score = NULL, centroid_similarity = NULL, "
            "candidate_cluster_id = NULL")

        # Atomic swap into the source table.
        conn.execute(
            "UPDATE controversies c SET cluster_id = cc.cluster_id, run_id = cc.run_id, "
            "cohesion_score = cc.cohesion_score, centroid_similarity = cc.centroid_similarity, "
            "candidate_cluster_id = cc.candidate_cluster_id "
            "FROM controversy_clusters cc "
            "WHERE cc.controversy_id = c.id AND cc.run_id = %s", (run_id,))

        clusters_count = conn.execute(
            "SELECT count(DISTINCT cluster_id) FROM controversy_clusters "
            "WHERE run_id = %s", (run_id,)).fetchone()[0]

        conn.execute(
            "UPDATE pipeline_runs SET stage = 'COMPLETE', completed_at = now(), "
            "leiden_resolution = %s, leiden_seed = %s, clusters_count = %s, groups_count = %s "
            "WHERE run_id = %s",
            (resolution, seed, clusters_count, groups, run_id))

        conn.commit()

    print(f"run {run_id}: {clusters_count} clusters across {groups} groups")


if __name__ == "__main__":
    main()
