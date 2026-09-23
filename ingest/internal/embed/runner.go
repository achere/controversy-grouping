package embed

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"log"
	"strconv"
	"sync/atomic"

	"github.com/jackc/pgx/v5/pgxpool"
	pgvector "github.com/pgvector/pgvector-go"
	"golang.org/x/sync/errgroup"

	"controversy-grouping/internal/config"
	"controversy-grouping/internal/db/gen"
)

// inputVersion is folded into every content hash. Bump it whenever buildInput
// or the entity stripper changes behavior, so the next run re-embeds every row
// whose input would now differ.
const inputVersion = "1"

type record struct {
	id    int64
	bgID  int64
	input string
	hash  string
}

// RunEmbedding embeds only rows that are new or whose content hash changed;
// reembed truncates first so every row is embedded from scratch.
func RunEmbedding(ctx context.Context, pool *pgxpool.Pool, cfg *config.Config, reembed bool) error {
	q := gen.New(pool)
	var deleted int64
	if reembed {
		if err := q.TruncateEmbeddings(ctx); err != nil {
			return err
		}
	} else {
		// Embeddings of controversies that no longer exist would otherwise
		// linger as ghost graph nodes.
		n, err := q.DeleteOrphanEmbeddings(ctx)
		if err != nil {
			return err
		}
		deleted = n
	}

	client := NewClient(cfg.EmbedAPIBaseURL, cfg.EmbedAPIKey, cfg.EmbedModel,
		cfg.EmbedDimensions, cfg.EmbedMaxRetries)

	// Built once, used only by the single producer goroutine below (its regex
	// cache is not synchronized).
	stripper := newEntityStripper()

	batches := make(chan []record)
	// A failed row keeps its previous vector (if it had one) and is retried
	// next run, since its stored hash still doesn't match.
	var embedded, unchanged, failed int64

	// The worker goroutines and the producer below run under the errgroup's
	// derived context (gCtx), which is canceled once g.Wait() returns.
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
		// Only changed rows are queued, so pending packs them into full-size
		// API requests however many rows each page skips.
		pending := make([]record, 0, cfg.EmbedBatchSize)
		send := func() error {
			select {
			case batches <- pending:
				pending = make([]record, 0, cfg.EmbedBatchSize)
				return nil
			case <-gCtx.Done():
				return gCtx.Err()
			}
		}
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
				break
			}
			for _, row := range rows {
				cursor = row.ID
				input := buildInput(row.Title, row.Body, row.BgRmpmName, cfg.EmbedMaxTokens, stripper)
				hash := contentHash(cfg.EmbedModel, cfg.EmbedDimensions, input)
				// The graph groups by the embedding's own bg_rmpm_id, so a row
				// that moved group is re-embedded even if its text is unchanged.
				if hash == row.ExistingHash && row.BgRmpmID == row.ExistingBgRmpmID {
					atomic.AddInt64(&unchanged, 1)
					continue
				}
				pending = append(pending, record{id: row.ID, bgID: row.BgRmpmID, input: input, hash: hash})
				if len(pending) == cfg.EmbedBatchSize {
					if err := send(); err != nil {
						return err
					}
				}
			}
		}
		if len(pending) > 0 {
			return send()
		}
		return nil
	})

	if err := g.Wait(); err != nil {
		return err
	}
	log.Printf("embedding done: %d embedded, %d unchanged, %d deleted, %d skipped",
		embedded, unchanged, deleted, failed)
	return nil
}

func insertBatch(ctx context.Context, q *gen.Queries, batch []record, vectors [][]float32) (int, error) {
	params := make([]gen.UpsertEmbeddingParams, 0, len(batch))
	for i, r := range batch {
		if i >= len(vectors) || vectors[i] == nil {
			continue
		}
		params = append(params, gen.UpsertEmbeddingParams{
			ControversyID: r.id,
			BgRmpmID:      r.bgID,
			Embedding:     pgvector.NewVector(vectors[i]),
			ContentHash:   r.hash,
		})
	}
	if len(params) == 0 {
		return 0, nil
	}
	br := q.UpsertEmbedding(ctx, params)
	defer br.Close()
	var firstErr error
	br.Exec(func(_ int, err error) {
		if err != nil && firstErr == nil {
			firstErr = err
		}
	})
	return len(params), firstErr
}

// contentHash identifies everything that determines a row's vector: the input
// text, the model, the requested dimensions and the input-building version.
func contentHash(model string, dims int, input string) string {
	sum := sha256.Sum256([]byte(inputVersion + "\x00" + model + "\x00" + strconv.Itoa(dims) + "\x00" + input))
	return hex.EncodeToString(sum[:])
}

func buildInput(title, body, bgName string, maxTokens int, stripper *entityStripper) string {
	// Strip the group-constant business-group name so the vector encodes the
	// event, not the company. Done per field to preserve the title/body break.
	s := stripper.clean(title, bgName) + "\n\n" + stripper.clean(body, bgName)
	maxRunes := maxTokens * 4 // ~4 chars per token, conservative
	r := []rune(s)
	if len(r) > maxRunes {
		r = r[:maxRunes]
	}
	return string(r)
}
