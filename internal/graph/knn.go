package graph

import (
	"context"
	"log"
	"sync/atomic"

	"github.com/jackc/pgx/v5/pgxpool"
	"golang.org/x/sync/errgroup"

	"controversy-grouping/internal/config"
	"controversy-grouping/internal/db/gen"
)

func RunGraph(ctx context.Context, pool *pgxpool.Pool, cfg *config.Config) error {
	q := gen.New(pool)
	if err := q.TruncateEdges(ctx); err != nil {
		return err
	}

	nodes, err := q.ListEmbeddingNodes(ctx)
	if err != nil {
		return err
	}

	work := make(chan gen.ListEmbeddingNodesRow)
	var edgeCount int64

	g, ctx := errgroup.WithContext(ctx)

	for i := 0; i < cfg.EmbedConcurrency; i++ {
		g.Go(func() error {
			for n := range work {
				c, err := processNode(ctx, q, cfg, n)
				if err != nil {
					return err
				}
				atomic.AddInt64(&edgeCount, int64(c))
			}
			return nil
		})
	}

	g.Go(func() error {
		defer close(work)
		for _, n := range nodes {
			select {
			case work <- n:
			case <-ctx.Done():
				return ctx.Err()
			}
		}
		return nil
	})

	if err := g.Wait(); err != nil {
		return err
	}
	log.Printf("graph done: %d edges written", edgeCount)
	return nil
}

func processNode(ctx context.Context, q *gen.Queries, cfg *config.Config, n gen.ListEmbeddingNodesRow) (int, error) {
	// NOTE: sqlc may type Limit as int32 or int64; switch the cast if the build complains.
	neighbors, err := q.NearestNeighbors(ctx, gen.NearestNeighborsParams{
		ControversyID: n.ControversyID,
		BgRmpmID:      n.BgRmpmID,
		Limit:         int32(cfg.KNNK),
	})
	if err != nil {
		return 0, err
	}

	var params []gen.InsertEdgeParams
	for _, nb := range neighbors {
		sim := 1.0 - nb.Distance
		if sim < cfg.SimThreshold {
			continue
		}
		src, dst := n.ControversyID, nb.ControversyID
		if src > dst {
			src, dst = dst, src
		}
		params = append(params, gen.InsertEdgeParams{
			SrcID:    src,
			DstID:    dst,
			BgRmpmID: n.BgRmpmID,
			Weight:   float32(sim),
		})
	}
	if len(params) == 0 {
		return 0, nil
	}

	br := q.InsertEdge(ctx, params)
	defer br.Close()
	var firstErr error
	br.Exec(func(_ int, err error) {
		if err != nil && firstErr == nil {
			firstErr = err
		}
	})
	if firstErr != nil {
		return 0, firstErr
	}
	return len(params), nil
}
