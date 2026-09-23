package main

import (
	"context"
	"flag"
	"log"
	"os/signal"
	"syscall"
	"time"

	"github.com/jackc/pgx/v5/pgtype"

	"controversy-grouping/internal/config"
	"controversy-grouping/internal/db"
	"controversy-grouping/internal/db/gen"
	"controversy-grouping/internal/embed"
	"controversy-grouping/internal/graph"
)

func main() {
	stage := flag.String("stage", "all", "stage to run: all|schema|embed|graph")
	reembed := flag.Bool("reembed", false, "truncate embeddings and re-embed every row (embed stage only)")
	flag.Parse()

	switch *stage {
	case "all", "schema", "embed", "graph":
	default:
		log.Fatalf("invalid -stage %q: must be one of all|schema|embed|graph", *stage)
	}

	cfg, err := config.Load()
	if err != nil {
		log.Fatalf("config: %v", err)
	}
	if *stage == "all" || *stage == "embed" {
		if err := cfg.RequireEmbedAPI(); err != nil {
			log.Fatalf("config: %v", err)
		}
	}

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	pool, err := db.NewPool(ctx, cfg)
	if err != nil {
		log.Fatalf("db connect: %v", err)
	}
	defer pool.Close()

	if err := db.ApplySchema(ctx, pool); err != nil {
		log.Fatalf("apply schema: %v", err)
	}
	if *stage == "schema" {
		log.Println("schema applied")
		return
	}

	runID := time.Now().Unix()
	q := gen.New(pool)
	if err := q.StartRun(ctx, gen.StartRunParams{
		RunID:           runID,
		EmbedDimensions: pgtype.Int4{Int32: int32(cfg.EmbedDimensions), Valid: true},
		KnnK:            pgtype.Int4{Int32: int32(cfg.KNNK), Valid: true},
		SimThreshold:    pgtype.Float4{Float32: float32(cfg.SimThreshold), Valid: true},
	}); err != nil {
		log.Fatalf("start run: %v", err)
	}
	log.Printf("run %d started", runID)

	if *stage == "all" || *stage == "embed" {
		if err := embed.RunEmbedding(ctx, pool, cfg, *reembed); err != nil {
			log.Fatalf("embedding: %v", err)
		}
	}
	if *stage == "all" || *stage == "graph" {
		if err := q.UpdateRunStage(ctx, gen.UpdateRunStageParams{RunID: runID, Stage: "GRAPH"}); err != nil {
			log.Fatalf("update run stage: %v", err)
		}
		if err := graph.RunGraph(ctx, pool, cfg); err != nil {
			log.Fatalf("graph: %v", err)
		}
	}
	log.Println("done")
}
