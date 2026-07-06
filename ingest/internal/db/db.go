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
		return pgxvec.RegisterTypes(ctx, conn)
	}
	return pgxpool.NewWithConfig(ctx, poolCfg)
}

func ApplySchema(ctx context.Context, pool *pgxpool.Pool) error {
	_, err := pool.Exec(ctx, schemaSQL)
	return err
}
