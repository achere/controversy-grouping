package main

import (
	"log"

	"controversy-grouping/internal/config"
)

func main() {
	cfg, err := config.Load()
	if err != nil {
		log.Fatalf("config: %v", err)
	}
	log.Printf("config OK: model=%s dims=%d batch=%d concurrency=%d k=%d threshold=%.2f ef_search=%d",
		cfg.EmbedModel, cfg.EmbedDimensions, cfg.EmbedBatchSize, cfg.EmbedConcurrency,
		cfg.KNNK, cfg.SimThreshold, cfg.HNSWEFSearch)
}
