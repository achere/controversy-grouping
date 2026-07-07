package graph

import (
	"context"
	"log"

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

	groups, err := q.ListGroups(ctx)
	if err != nil {
		return err
	}

	// One statement per group: each BuildGroupEdges computes the group's exact
	// within-group k-NN and inserts its edges server-side. Groups own disjoint
	// edge PKs, so concurrent workers never contend for the same row — no
	// lock-ordering discipline is needed (this is what structurally retires the
	// Phase B deadlock and its (src,dst) sort).
	work := make(chan int64)

	g, gCtx := errgroup.WithContext(ctx)

	for i := 0; i < cfg.EmbedConcurrency; i++ {
		g.Go(func() error {
			for bg := range work {
				if err := q.BuildGroupEdges(gCtx, gen.BuildGroupEdgesParams{
					BgRmpmID:    bg,
					MaxDistance: 1.0 - cfg.SimThreshold,
					K:           int32(cfg.KNNK),
				}); err != nil {
					return err
				}
			}
			return nil
		})
	}

	g.Go(func() error {
		defer close(work)
		for _, bg := range groups {
			select {
			case work <- bg:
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
