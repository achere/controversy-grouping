package db

import (
	"context"
	_ "embed"
	"fmt"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
	pgxvec "github.com/pgvector/pgvector-go/pgx"

	"controversy-grouping/internal/config"
)

//go:embed schema.sql
var schemaSQL string

// NewPool bootstraps the pgvector extension on a throwaway connection (so the
// vector type OID exists), then builds a pool whose connections each register
// the pgvector codec and set the HNSW search GUCs.
func NewPool(ctx context.Context, cfg *config.Config) (*pgxpool.Pool, error) {
	bootConn, err := pgx.Connect(ctx, cfg.DatabaseURL)
	if err != nil {
		return nil, fmt.Errorf("bootstrap connect: %w", err)
	}
	if _, err := bootConn.Exec(ctx, "CREATE EXTENSION IF NOT EXISTS vector"); err != nil {
		bootConn.Close(ctx)
		return nil, fmt.Errorf("create extension vector: %w", err)
	}
	bootConn.Close(ctx)

	poolCfg, err := pgxpool.ParseConfig(cfg.DatabaseURL)
	if err != nil {
		return nil, err
	}
	poolCfg.MaxConns = int32(cfg.EmbedConcurrency + 2)
	poolCfg.AfterConnect = func(ctx context.Context, conn *pgx.Conn) error {
		if _, err := conn.Exec(ctx, fmt.Sprintf("SET hnsw.ef_search = %d", cfg.HNSWEFSearch)); err != nil {
			return err
		}
		// pgvector >= 0.8. If your pgvector predates iterative scan, remove this line.
		if _, err := conn.Exec(ctx, "SET hnsw.iterative_scan = 'relaxed_order'"); err != nil {
			return err
		}
		return pgxvec.RegisterTypes(ctx, conn)
	}
	return pgxpool.NewWithConfig(ctx, poolCfg)
}

func ApplySchema(ctx context.Context, pool *pgxpool.Pool) error {
	_, err := pool.Exec(ctx, schemaSQL)
	return err
}

const embeddingHNSWIndexSQL = `CREATE INDEX IF NOT EXISTS idx_embeddings_hnsw ` +
	`ON controversy_embeddings USING hnsw (embedding vector_cosine_ops)`

// DropEmbeddingIndex/CreateEmbeddingIndex bracket the bulk embedding load.
// Inserting ~1M vectors with the HNSW index live is serial and slow; dropping
// it first and rebuilding afterward lets Postgres build the index in parallel.
func DropEmbeddingIndex(ctx context.Context, pool *pgxpool.Pool) error {
	_, err := pool.Exec(ctx, "DROP INDEX IF EXISTS idx_embeddings_hnsw")
	return err
}

func CreateEmbeddingIndex(ctx context.Context, pool *pgxpool.Pool) error {
	_, err := pool.Exec(ctx, embeddingHNSWIndexSQL)
	return err
}
