package main

import (
	"context"
	"flag"
	"log"
	"os/signal"
	"syscall"

	"controversy-grouping/internal/config"
	"controversy-grouping/internal/db"
	"controversy-grouping/internal/embed"
	"controversy-grouping/internal/graph"
)

func main() {
	stage := flag.String("stage", "all", "stage to run: all|schema|embed|graph")
	flag.Parse()

	cfg, err := config.Load()
	if err != nil {
		log.Fatalf("config: %v", err)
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

	if *stage == "all" || *stage == "embed" {
		if err := embed.RunEmbedding(ctx, pool, cfg); err != nil {
			log.Fatalf("embedding: %v", err)
		}
	}
	if *stage == "all" || *stage == "graph" {
		if err := graph.RunGraph(ctx, pool, cfg); err != nil {
			log.Fatalf("graph: %v", err)
		}
	}
	log.Println("done")
}
