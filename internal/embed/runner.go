package embed

import (
	"context"

	"github.com/jackc/pgx/v5/pgxpool"

	"controversy-grouping/internal/config"
)

func RunEmbedding(ctx context.Context, pool *pgxpool.Pool, cfg *config.Config) error {
	return nil
}
