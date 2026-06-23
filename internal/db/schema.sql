CREATE EXTENSION IF NOT EXISTS vector;

-- Source table. In production this already exists, so CREATE is a no-op;
-- only the ALTER below takes effect there. Locally it bootstraps the table.
CREATE TABLE IF NOT EXISTS controversies (
    id         BIGINT PRIMARY KEY,
    bg_rmpm_id BIGINT NOT NULL,
    title      TEXT   NOT NULL,
    body       TEXT   NOT NULL
);
ALTER TABLE controversies ADD COLUMN IF NOT EXISTS cluster_id BIGINT;

CREATE TABLE IF NOT EXISTS controversy_embeddings (
    controversy_id BIGINT PRIMARY KEY,
    bg_rmpm_id     BIGINT      NOT NULL,
    embedding      vector(1536) NOT NULL,
    content_hash   TEXT        NOT NULL,
    updated_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_embeddings_bg ON controversy_embeddings (bg_rmpm_id);
CREATE INDEX IF NOT EXISTS idx_embeddings_hnsw
    ON controversy_embeddings USING hnsw (embedding vector_cosine_ops);

CREATE TABLE IF NOT EXISTS controversy_edges (
    src_id     BIGINT NOT NULL,
    dst_id     BIGINT NOT NULL,
    bg_rmpm_id BIGINT NOT NULL,
    weight     REAL   NOT NULL,
    PRIMARY KEY (src_id, dst_id)
);
CREATE INDEX IF NOT EXISTS idx_edges_bg ON controversy_edges (bg_rmpm_id);

CREATE TABLE IF NOT EXISTS controversy_clusters (
    controversy_id BIGINT NOT NULL,
    cluster_id     BIGINT NOT NULL,
    run_id         BIGINT NOT NULL,
    PRIMARY KEY (controversy_id, run_id)
);
