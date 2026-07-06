package graph

import (
	"context"
	"log"
	"sort"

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

	g, gCtx := errgroup.WithContext(ctx)

	for i := 0; i < cfg.EmbedConcurrency; i++ {
		g.Go(func() error {
			for n := range work {
				if err := processNode(gCtx, q, cfg, n); err != nil {
					return err
				}
			}
			return nil
		})
	}

	g.Go(func() error {
		defer close(work)
		for _, n := range nodes {
			select {
			case work <- n:
			case <-gCtx.Done():
				return gCtx.Err()
			}
		}
		return nil
	})

	if err := g.Wait(); err != nil {
		return err
	}
	total, err := q.CountEdges(ctx)
	if err != nil {
		return err
	}
	log.Printf("graph done: %d edges written", total)
	return nil
}

func processNode(ctx context.Context, q *gen.Queries, cfg *config.Config, n gen.ListEmbeddingNodesRow) error {
	neighbors, err := q.NearestNeighbors(ctx, gen.NearestNeighborsParams{
		ControversyID: n.ControversyID,
		BgRmpmID:      n.BgRmpmID,
		Limit:         int32(cfg.KNNK),
	})
	if err != nil {
		return err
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
		return nil
	}

	// Insert edges in a deterministic global key order so concurrent workers
	// acquire edge-row locks in the same order. Each undirected edge is inserted
	// by both endpoints' workers; without a consistent order, two overlapping
	// batches can form a lock cycle (deadlock). Exact search's slower queries
	// widened the overlap window that the old HNSW index's fast queries hid.
	sort.Slice(params, func(i, j int) bool {
		if params[i].SrcID != params[j].SrcID {
			return params[i].SrcID < params[j].SrcID
		}
		return params[i].DstID < params[j].DstID
	})

	br := q.InsertEdge(ctx, params)
	defer br.Close()
	var firstErr error
	br.Exec(func(_ int, err error) {
		if err != nil && firstErr == nil {
			firstErr = err
		}
	})
	if firstErr != nil {
		return firstErr
	}
	return nil
}
