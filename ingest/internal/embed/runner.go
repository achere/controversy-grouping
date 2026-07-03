package embed

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"log"
	"strings"
	"sync/atomic"

	"github.com/jackc/pgx/v5/pgxpool"
	pgvector "github.com/pgvector/pgvector-go"
	"golang.org/x/sync/errgroup"

	"controversy-grouping/internal/config"
	"controversy-grouping/internal/db"
	"controversy-grouping/internal/db/gen"
)

type record struct {
	id    int64
	bgID  int64
	input string
	hash  string
}

func RunEmbedding(ctx context.Context, pool *pgxpool.Pool, cfg *config.Config) error {
	q := gen.New(pool)
	if err := q.TruncateEmbeddings(ctx); err != nil {
		return err
	}
	// Drop the HNSW index for the bulk load; rebuild it (in parallel) afterward.
	if err := db.DropEmbeddingIndex(ctx, pool); err != nil {
		return err
	}

	client := NewClient(cfg.EmbedAPIBaseURL, cfg.EmbedAPIKey, cfg.EmbedModel,
		cfg.EmbedDimensions, cfg.EmbedMaxRetries)

	batches := make(chan []record)
	var embedded, failed int64

	// errgroup cancels its derived context (gCtx) once g.Wait() returns, so the
	// goroutines use gCtx while post-Wait work (CreateEmbeddingIndex) uses ctx.
	g, gCtx := errgroup.WithContext(ctx)

	for i := 0; i < cfg.EmbedConcurrency; i++ {
		g.Go(func() error {
			for batch := range batches {
				inputs := make([]string, len(batch))
				for j, r := range batch {
					inputs[j] = r.input
				}
				vectors, err := client.Embed(gCtx, inputs)
				if err != nil {
					log.Printf("batch embed failed (%d rows skipped): %v", len(batch), err)
					atomic.AddInt64(&failed, int64(len(batch)))
					continue
				}
				inserted, err := insertBatch(gCtx, q, batch, vectors)
				if err != nil {
					return err
				}
				atomic.AddInt64(&embedded, int64(inserted))
				if missing := len(batch) - inserted; missing > 0 {
					log.Printf("batch had %d row(s) with missing vectors (skipped)", missing)
					atomic.AddInt64(&failed, int64(missing))
				}
			}
			return nil
		})
	}

	g.Go(func() error {
		defer close(batches)
		var cursor int64
		for {
			// Limit is int32 in generated code (sqlc v1.31.1).
			rows, err := q.ListControversiesAfter(gCtx, gen.ListControversiesAfterParams{
				ID:    cursor,
				Limit: int32(cfg.EmbedBatchSize),
			})
			if err != nil {
				return err
			}
			if len(rows) == 0 {
				return nil
			}
			batch := make([]record, 0, len(rows))
			for _, row := range rows {
				input := buildInput(row.Title, row.Body, cfg.EmbedMaxTokens)
				sum := sha256.Sum256([]byte(input))
				batch = append(batch, record{id: row.ID, bgID: row.BgRmpmID, input: input, hash: hex.EncodeToString(sum[:])})
				cursor = row.ID
			}
			select {
			case batches <- batch:
			case <-gCtx.Done():
				return gCtx.Err()
			}
		}
	})

	if err := g.Wait(); err != nil {
		return err
	}
	// Rebuild the HNSW index now that all vectors are loaded. Use ctx (not gCtx):
	// the errgroup context is canceled after g.Wait() returns.
	if err := db.CreateEmbeddingIndex(ctx, pool); err != nil {
		return err
	}
	log.Printf("embedding done: %d embedded, %d skipped", embedded, failed)
	return nil
}

func insertBatch(ctx context.Context, q *gen.Queries, batch []record, vectors [][]float32) (int, error) {
	params := make([]gen.InsertEmbeddingParams, 0, len(batch))
	for i, r := range batch {
		if i >= len(vectors) || vectors[i] == nil {
			continue
		}
		params = append(params, gen.InsertEmbeddingParams{
			ControversyID: r.id,
			BgRmpmID:      r.bgID,
			Embedding:     pgvector.NewVector(vectors[i]),
			ContentHash:   r.hash,
		})
	}
	if len(params) == 0 {
		return 0, nil
	}
	br := q.InsertEmbedding(ctx, params)
	defer br.Close()
	var firstErr error
	br.Exec(func(_ int, err error) {
		if err != nil && firstErr == nil {
			firstErr = err
		}
	})
	return len(params), firstErr
}

func buildInput(title, body string, maxTokens int) string {
	s := strings.TrimSpace(title) + "\n\n" + strings.TrimSpace(body)
	maxRunes := maxTokens * 4 // ~4 chars per token, conservative
	r := []rune(s)
	if len(r) > maxRunes {
		r = r[:maxRunes]
	}
	return string(r)
}
