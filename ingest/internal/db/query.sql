-- name: TruncateEmbeddings :exec
TRUNCATE controversy_embeddings;

-- name: TruncateEdges :exec
TRUNCATE controversy_edges;

-- name: TruncateClusters :exec
TRUNCATE controversy_clusters;

-- name: ListControversiesAfter :many
SELECT id, bg_rmpm_id, title, body
FROM controversies
WHERE id > $1
ORDER BY id
LIMIT $2;

-- name: InsertEmbedding :batchexec
INSERT INTO controversy_embeddings (controversy_id, bg_rmpm_id, embedding, content_hash)
VALUES ($1, $2, $3, $4);

-- name: ListEmbeddingNodes :many
SELECT controversy_id, bg_rmpm_id FROM controversy_embeddings;

-- name: NearestNeighbors :many
SELECT ce.controversy_id,
       (ce.embedding <=> (SELECT embedding FROM controversy_embeddings ref WHERE ref.controversy_id = $1))::float8 AS distance
FROM controversy_embeddings ce
WHERE ce.bg_rmpm_id = $2 AND ce.controversy_id <> $1
ORDER BY ce.embedding <=> (SELECT embedding FROM controversy_embeddings ref WHERE ref.controversy_id = $1)
LIMIT $3;

-- name: InsertEdge :batchexec
INSERT INTO controversy_edges (src_id, dst_id, bg_rmpm_id, weight)
VALUES ($1, $2, $3, $4)
ON CONFLICT (src_id, dst_id) DO NOTHING;

-- name: CountEdges :one
SELECT count(*) FROM controversy_edges;
