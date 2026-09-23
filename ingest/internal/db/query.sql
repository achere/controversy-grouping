-- name: TruncateEmbeddings :exec
TRUNCATE controversy_embeddings;

-- name: TruncateEdges :exec
TRUNCATE controversy_edges;

-- name: TruncateClusters :exec
TRUNCATE controversy_clusters;

-- name: DeleteOrphanEmbeddings :execrows
DELETE FROM controversy_embeddings e
WHERE NOT EXISTS (SELECT 1 FROM controversies c WHERE c.id = e.controversy_id);

-- name: ListControversiesAfter :many
-- COALESCE pins bg_rmpm_name to a non-null string regardless of the prod
-- column's nullability, so sqlc generates `string` (not pgtype.Text).
-- existing_* describe the stored embedding, if any. A missing one yields hash
-- '', which never equals a real hex digest, so its bg placeholder 0 never
-- matters.
SELECT c.id, c.bg_rmpm_id, c.title, c.body,
       COALESCE(c.bg_rmpm_name, '')::text AS bg_rmpm_name,
       COALESCE(e.content_hash, '')::text AS existing_hash,
       COALESCE(e.bg_rmpm_id, 0)::bigint AS existing_bg_rmpm_id
FROM controversies c
LEFT JOIN controversy_embeddings e ON e.controversy_id = c.id
WHERE c.id > $1
ORDER BY c.id
LIMIT $2;

-- name: UpsertEmbedding :batchexec
INSERT INTO controversy_embeddings (controversy_id, bg_rmpm_id, embedding, content_hash)
VALUES ($1, $2, $3, $4)
ON CONFLICT (controversy_id) DO UPDATE
SET bg_rmpm_id   = EXCLUDED.bg_rmpm_id,
    embedding    = EXCLUDED.embedding,
    content_hash = EXCLUDED.content_hash,
    updated_at   = now();

-- name: ListGroups :many
-- Largest-first so the few big groups (serial under per-group edge building)
-- overlap the flood of tiny groups instead of tailing the run with an idle pool.
SELECT bg_rmpm_id FROM controversy_embeddings
GROUP BY bg_rmpm_id ORDER BY count(*) DESC;

-- name: BuildGroupEdges :exec
-- Exact within-group k-NN, symmetrized and inserted server-side. LATERAL runs
-- top-k for every member; DISTINCT ON collapses the u->v / v->u pair. Threshold
-- is a distance cutoff (max_distance = 1 - SIM_THRESHOLD) applied before LIMIT,
-- which is identical to "top-k then filter" (both are distance-prefixes).
INSERT INTO controversy_edges (src_id, dst_id, bg_rmpm_id, weight)
SELECT DISTINCT ON (LEAST(m.controversy_id, nb.controversy_id),
                    GREATEST(m.controversy_id, nb.controversy_id))
       LEAST(m.controversy_id, nb.controversy_id),
       GREATEST(m.controversy_id, nb.controversy_id),
       sqlc.arg(bg_rmpm_id),
       nb.weight
FROM controversy_embeddings m
CROSS JOIN LATERAL (
    SELECT ce.controversy_id,
           (1.0 - (ce.embedding <=> m.embedding))::real AS weight
    FROM controversy_embeddings ce
    WHERE ce.bg_rmpm_id = sqlc.arg(bg_rmpm_id)
      AND ce.controversy_id <> m.controversy_id
      AND (ce.embedding <=> m.embedding) <= sqlc.arg(max_distance)::float8
    ORDER BY ce.embedding <=> m.embedding
    LIMIT sqlc.arg(k)
) nb
WHERE m.bg_rmpm_id = sqlc.arg(bg_rmpm_id)
ORDER BY LEAST(m.controversy_id, nb.controversy_id),
         GREATEST(m.controversy_id, nb.controversy_id),
         nb.weight DESC
ON CONFLICT (src_id, dst_id) DO NOTHING;

-- name: CountEdges :one
SELECT count(*) FROM controversy_edges;

-- name: StartRun :exec
INSERT INTO pipeline_runs (run_id, embed_dimensions, knn_k, sim_threshold)
VALUES ($1, $2, $3, $4);

-- name: UpdateRunStage :exec
UPDATE pipeline_runs SET stage = $2 WHERE run_id = $1;
