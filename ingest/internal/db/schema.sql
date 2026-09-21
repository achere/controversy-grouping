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
-- Business-group display name (e.g. "TESLA INC"). Exists in production; the
-- ALTER is a no-op there. Stripped from embed input so the vector encodes the
-- event, not the group-constant company name.
ALTER TABLE controversies ADD COLUMN IF NOT EXISTS bg_rmpm_name TEXT;
ALTER TABLE controversies ADD COLUMN IF NOT EXISTS run_id BIGINT;
ALTER TABLE controversies ADD COLUMN IF NOT EXISTS cohesion_score REAL;
ALTER TABLE controversies ADD COLUMN IF NOT EXISTS centroid_similarity REAL;
-- Set when this row's Leiden community touches a pinned cluster it was NOT
-- placed into: the pinned cluster it is most similar to, for analyst review.
-- Never auto-applied — pinned clusters only grow via an explicit pin.
ALTER TABLE controversies ADD COLUMN IF NOT EXISTS candidate_cluster_id BIGINT;

-- Source table. In production this already exists, so CREATE is a no-op;
-- locally it bootstraps the table. A controversy listed here is "pinned": the
-- cluster it belongs to keeps its cluster_id and its members across runs.
-- See docs/superpowers/specs/2026-08-29-incremental-cluster-stability-design.md
CREATE TABLE IF NOT EXISTS analyses_controversies (
    analysis_id    BIGINT NOT NULL,
    controversy_id BIGINT NOT NULL,
    PRIMARY KEY (analysis_id, controversy_id)
);
CREATE INDEX IF NOT EXISTS idx_ac_controversy ON analyses_controversies (controversy_id);

CREATE TABLE IF NOT EXISTS controversy_embeddings (
    controversy_id BIGINT PRIMARY KEY,
    bg_rmpm_id     BIGINT      NOT NULL,
    embedding      vector(1536) NOT NULL,
    content_hash   TEXT        NOT NULL,
    updated_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_embeddings_bg ON controversy_embeddings (bg_rmpm_id);
-- No ANN index: Stage 2 does exact within-group k-NN
-- (docs/superpowers/specs/2026-07-06-exact-within-group-knn-design.md).
-- DROP so existing databases shed the old HNSW index on the next run; the
-- idx_embeddings_bg btree above now selects each group's rows for exact search.
DROP INDEX IF EXISTS idx_embeddings_hnsw;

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
ALTER TABLE controversy_clusters ADD COLUMN IF NOT EXISTS cohesion_score REAL;
ALTER TABLE controversy_clusters ADD COLUMN IF NOT EXISTS centroid_similarity REAL;
ALTER TABLE controversy_clusters ADD COLUMN IF NOT EXISTS candidate_cluster_id BIGINT;

CREATE TABLE IF NOT EXISTS pipeline_runs (
    run_id            BIGINT PRIMARY KEY,
    started_at        timestamptz NOT NULL DEFAULT now(),
    stage             TEXT NOT NULL DEFAULT 'EMBEDDING'
                          CHECK (stage IN ('EMBEDDING', 'GRAPH', 'CLUSTERING', 'COMPLETE')),
    embed_dimensions  INT,
    knn_k             INT,
    sim_threshold     REAL,
    leiden_resolution REAL,
    leiden_seed       INT,
    clusters_count    INT,
    groups_count      INT,
    completed_at      timestamptz
);
