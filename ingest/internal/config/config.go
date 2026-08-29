package config

import (
	"fmt"
	"os"
	"strconv"
)

type Config struct {
	DatabaseURL      string
	EmbedAPIBaseURL  string
	EmbedAPIKey      string
	EmbedModel       string
	EmbedDimensions  int
	EmbedBatchSize   int
	EmbedConcurrency int
	EmbedMaxTokens   int
	EmbedMaxRetries  int
	KNNK         int
	SimThreshold float64
}

func Load() (*Config, error) {
	c := &Config{
		DatabaseURL:      os.Getenv("DATABASE_URL"),
		EmbedAPIBaseURL:  os.Getenv("EMBED_API_BASE_URL"),
		EmbedAPIKey:      os.Getenv("EMBED_API_KEY"),
		EmbedModel:       getenv("EMBED_MODEL", "text-embedding-3-large"),
		EmbedDimensions:  getenvInt("EMBED_DIMENSIONS", 1536),
		EmbedBatchSize:   getenvInt("EMBED_BATCH_SIZE", 200),
		EmbedConcurrency: getenvInt("EMBED_CONCURRENCY", 20),
		EmbedMaxTokens:   getenvInt("EMBED_MAX_TOKENS", 8191),
		EmbedMaxRetries: getenvInt("EMBED_MAX_RETRIES", 5),
		KNNK:            getenvInt("KNN_K", 25),
		SimThreshold:    getenvFloat("SIM_THRESHOLD", 0.6),
	}
	if c.DatabaseURL == "" {
		return nil, fmt.Errorf("DATABASE_URL is required")
	}
	return c, nil
}

// RequireEmbedAPI validates the settings only the embedding stage uses. Load
// deliberately doesn't: -stage=schema and -stage=graph never call the embedding
// API, so demanding EMBED_API_BASE_URL from them fails runs that would have
// worked.
func (c *Config) RequireEmbedAPI() error {
	if c.EmbedAPIBaseURL == "" {
		return fmt.Errorf("EMBED_API_BASE_URL is required for this stage")
	}
	return nil
}

func getenv(k, def string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return def
}

func getenvInt(k string, def int) int {
	if v := os.Getenv(k); v != "" {
		if n, err := strconv.Atoi(v); err == nil {
			return n
		}
	}
	return def
}

func getenvFloat(k string, def float64) float64 {
	if v := os.Getenv(k); v != "" {
		if f, err := strconv.ParseFloat(v, 64); err == nil {
			return f
		}
	}
	return def
}
