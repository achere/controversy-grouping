# Controversy Grouping Implementation Plan

> **Update (2026-06-25):** the repo was restructured — the Go module now lives in `ingest/` (binary `ingest`, was `grouper`) and the Python component in `cluster/` with a native `uv.lock` (was `python/requirements.txt`). Paths/commands below reflect the original layout; see `docs/superpowers/specs/2026-06-25-uv-and-functional-layout-design.md`.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A once-daily CPU-only pipeline that embeds ~1M `controversies`, builds a within-business-group k-NN similarity graph in Postgres/pgvector, runs Leiden community detection, and writes a fresh `cluster_id` onto each controversy.

**Architecture:** Two binaries handing off entirely through Postgres tables. A Go binary (stages 1+2) embeds rows via an OpenAI-compatible API and builds a sparse k-NN edge graph using pgvector ANN search filtered per business group. A Python script (stage 3) runs Leiden per group and writes globally-unique cluster ids back. Deployed as one daily Kubernetes CronJob: Go as an initContainer, Python as the main container.

**Tech Stack:** Go 1.26 (pgx/v5, sqlc-generated queries, pgvector-go, official `openai-go` SDK, x/sync/errgroup); Python 3.12 (psycopg, python-igraph, leidenalg); Postgres + pgvector ≥ 0.8; Podman (OCI images / local DB); Kubernetes CronJob.

## Global Constraints

- Module path is `controversy-grouping`; Go `1.26.4` (already in `go.mod`).
- pgvector **≥ 0.8** required (HNSW iterative index scan, `hnsw.iterative_scan`).
- `EMBED_DIMENSIONS` default **1536** — must stay **≤ 2000** to keep the HNSW index on the standard `vector` type.
- Controversies are grouped **only within the same `bg_rmpm_id`**.
- `cluster_id` is recomputed **fresh each run** and must be **globally unique within a run** (no value shared by two clusters, even across business groups).
- **Full re-embed** every run (no incremental skipping in this POC).
- **No automated tests** (per user decision). Each task's "verification" is building and running the stage against a local pgvector + a deterministic fake embedding server, then inspecting Postgres.
- **All Go DB access goes through sqlc-generated code** (`internal/db/gen`); the only raw SQL in Go is the `CREATE EXTENSION` bootstrap, the embedded `schema.sql`, and the HNSW index drop/recreate around bulk load (DDL, not queries). Python uses `psycopg` directly.
- `bg_rmpm_id` is **assumed `BIGINT`**. If the real column is text/uuid, change its type in `schema.sql`, `query.sql`, and the Go field types, then re-run `sqlc generate`.
- **Leiden uses `CPMVertexPartition`** (Constant Potts Model), not modularity — modularity's resolution limit under-splits the many small clusters expected inside a large business group.
- **Embeddings go through the official `openai-go` SDK** (`github.com/openai/openai-go`), pointed at the OpenAI-compatible endpoint via `option.WithBaseURL`. `EMBED_API_BASE_URL` must include any version prefix the provider expects (the SDK appends `embeddings`), e.g. `https://host/v1`. Retries/backoff are handled by the SDK (`option.WithMaxRetries`).
- Tunable defaults (all env-overridable): `EMBED_BATCH_SIZE=200`, `EMBED_CONCURRENCY=20`, `EMBED_MAX_TOKENS=8191`, `EMBED_MAX_RETRIES=5`, `KNN_K=25`, `SIM_THRESHOLD=0.6`, `HNSW_EF_SEARCH=100`, `LEIDEN_RESOLUTION=0.4` (CPM density threshold — must be below typical edge weights), `LEIDEN_SEED=42`.

## Prerequisites (install once)

- Podman (on macOS, ensure `podman machine start` has been run)
- Go 1.26+
- Python 3.12+ (local clustering run; if `leidenalg`/`igraph` lack wheels for your local Python, run Stage 3 in a `python:3.12` Podman container instead)
- `sqlc`: `go install github.com/sqlc-dev/sqlc/cmd/sqlc@latest` (or `brew install sqlc`)
- `psql` client (for verification queries)
- `kubectl` (Task 6 only)

## Local environment block

Every verification step assumes these are exported in the shell:

```bash
export DATABASE_URL='postgres://postgres:postgres@localhost:5432/controversies?sslmode=disable'
export EMBED_API_BASE_URL='http://localhost:8080'
export EMBED_API_KEY='dummy'
```

## File Structure

```
controversy-grouping/
  ingest/                        # Go module (module path "controversy-grouping")
    go.mod, go.sum
    sqlc.yaml
    cmd/ingest/main.go           # entrypoint: -stage=all|schema|embed|graph (binary `ingest`)
    internal/config/config.go
    internal/db/{schema.sql,query.sql,dev_seed.sql,db.go,gen/}
    internal/embed/{client.go,runner.go}
    internal/graph/knn.go
  cluster/                       # Python (uv project)
    pyproject.toml, uv.lock      # native uv lock (replaces requirements.txt)
    cluster.py                   # stage 3: Leiden + write cluster_id
  scripts/fake_embed_server.py   # DEV-ONLY deterministic embeddings
  deploy/{ingest.Dockerfile, cluster.Dockerfile, cronjob.yaml}
  docker-compose.yml, .python-version
```

---

### Task 1: Scaffolding, config, sqlc setup, local pgvector

**Files:**
- Create: `.gitignore`, `docker-compose.yml`, `sqlc.yaml`
- Create: `internal/config/config.go`
- Create: `internal/db/schema.sql`, `internal/db/query.sql`
- Create: `cmd/grouper/main.go` (temporary config-print entrypoint; replaced in Task 2)
- Generated: `internal/db/gen/*` (via `sqlc generate`)
- Modify: `go.mod`/`go.sum` (add deps)

**Interfaces:**
- Produces: `config.Config` struct + `config.Load() (*config.Config, error)`.
- Produces: `internal/db/gen` package with `gen.New(DBTX) *gen.Queries` and methods `TruncateEmbeddings/TruncateEdges/TruncateClusters(ctx) error`, `ListControversiesAfter(ctx, gen.ListControversiesAfterParams) ([]gen.ListControversiesAfterRow, error)`, `ListEmbeddingNodes(ctx) ([]gen.ListEmbeddingNodesRow, error)`, `NearestNeighbors(ctx, gen.NearestNeighborsParams) ([]gen.NearestNeighborsRow, error)`, `InsertEmbedding(ctx, []gen.InsertEmbeddingParams) *gen.InsertEmbeddingBatchResults`, `InsertEdge(ctx, []gen.InsertEdgeParams) *gen.InsertEdgeBatchResults`.

- [ ] **Step 1: Initialize git and .gitignore**

```bash
cd /Users/achere/Code/go/controversy-grouping
git init
```

Create `.gitignore`:

```gitignore
/out/
/grouper
*.log
__pycache__/
*.pyc
.env
```

- [ ] **Step 2: Create local Postgres (pgvector) compose file**

Create `docker-compose.yml` (kept as the canonical DB definition; locally we
launch it with Podman — directly via `podman run` in Step 9, or with
`podman compose -f docker-compose.yml up -d` if `podman-compose` is installed):

```yaml
services:
  db:
    image: pgvector/pgvector:pg16
    environment:
      POSTGRES_PASSWORD: postgres
      POSTGRES_DB: controversies
    ports:
      - "5432:5432"
```

- [ ] **Step 3: Write the config package**

Create `internal/config/config.go`:

```go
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
	KNNK             int
	SimThreshold     float64
	HNSWEFSearch     int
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
		EmbedMaxRetries:  getenvInt("EMBED_MAX_RETRIES", 5),
		KNNK:             getenvInt("KNN_K", 25),
		SimThreshold:     getenvFloat("SIM_THRESHOLD", 0.6),
		HNSWEFSearch:     getenvInt("HNSW_EF_SEARCH", 100),
	}
	if c.DatabaseURL == "" {
		return nil, fmt.Errorf("DATABASE_URL is required")
	}
	if c.EmbedAPIBaseURL == "" {
		return nil, fmt.Errorf("EMBED_API_BASE_URL is required")
	}
	return c, nil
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
```

- [ ] **Step 4: Write the schema (DDL + sqlc input)**

Create `internal/db/schema.sql`:

```sql
CREATE EXTENSION IF NOT EXISTS vector;

-- Source table. In production this already exists, so CREATE is a no-op;
-- only the ALTER below takes effect there. Locally it bootstraps the table.
CREATE TABLE IF NOT EXISTS controversies (
    id         BIGINT PRIMARY KEY,
    bg_rmpm_id BIGINT NOT NULL,
    title      TEXT   NOT NULL,
    body       TEXT   NOT NULL
);
ALTER TABLE controversies ADD COLUMN IF NOT EXISTS cluster_id BIGINT;

CREATE TABLE IF NOT EXISTS controversy_embeddings (
    controversy_id BIGINT PRIMARY KEY,
    bg_rmpm_id     BIGINT      NOT NULL,
    embedding      vector(1536) NOT NULL,
    content_hash   TEXT        NOT NULL,
    updated_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_embeddings_bg ON controversy_embeddings (bg_rmpm_id);
CREATE INDEX IF NOT EXISTS idx_embeddings_hnsw
    ON controversy_embeddings USING hnsw (embedding vector_cosine_ops);

CREATE TABLE IF NOT EXISTS controversy_edges (
    src_id     BIGINT NOT NULL,
    dst_id     BIGINT NOT NULL,
    bg_rmpm_id BIGINT NOT NULL,
    weight     REAL   NOT NULL,
    PRIMARY KEY (src_id, dst_id)
);
CREATE INDEX IF NOT EXISTS idx_edges_bg ON controversy_edges (bg_rmpm_id);

CREATE TABLE IF NOT EXISTS controversy_clusters (
    controversy_id BIGINT NOT NULL,
    cluster_id     BIGINT NOT NULL,
    run_id         BIGINT NOT NULL,
    PRIMARY KEY (controversy_id, run_id)
);
```

- [ ] **Step 5: Write the sqlc queries**

Create `internal/db/query.sql`:

```sql
-- name: TruncateEmbeddings :exec
TRUNCATE controversy_embeddings;

-- name: TruncateEdges :exec
TRUNCATE controversy_edges;

-- name: TruncateClusters :exec
TRUNCATE controversy_clusters;

-- name: ListControversiesAfter :many
SELECT id, bg_rmpm_id, title, body
FROM controversies
WHERE id > $1
ORDER BY id
LIMIT $2;

-- name: InsertEmbedding :batchexec
INSERT INTO controversy_embeddings (controversy_id, bg_rmpm_id, embedding, content_hash)
VALUES ($1, $2, $3, $4);

-- name: ListEmbeddingNodes :many
SELECT controversy_id, bg_rmpm_id FROM controversy_embeddings;

-- name: NearestNeighbors :many
SELECT ce.controversy_id,
       (ce.embedding <=> (SELECT embedding FROM controversy_embeddings WHERE controversy_id = $1))::float8 AS distance
FROM controversy_embeddings ce
WHERE ce.bg_rmpm_id = $2 AND ce.controversy_id <> $1
ORDER BY ce.embedding <=> (SELECT embedding FROM controversy_embeddings WHERE controversy_id = $1)
LIMIT $3;

-- name: InsertEdge :batchexec
INSERT INTO controversy_edges (src_id, dst_id, bg_rmpm_id, weight)
VALUES ($1, $2, $3, $4)
ON CONFLICT (src_id, dst_id) DO NOTHING;
```

- [ ] **Step 6: Write the sqlc config**

Create `sqlc.yaml`:

```yaml
version: "2"
sql:
  - engine: "postgresql"
    schema: "internal/db/schema.sql"
    queries: "internal/db/query.sql"
    gen:
      go:
        package: "gen"
        out: "internal/db/gen"
        sql_package: "pgx/v5"
```

- [ ] **Step 7: Add Go dependencies and generate sqlc code**

```bash
go get github.com/jackc/pgx/v5
go get github.com/pgvector/pgvector-go
sqlc generate
go mod tidy
```

Expected: `sqlc generate` prints nothing on success and creates `internal/db/gen/db.go`, `models.go`, `query.sql.go`, `batch.go`. If sqlc errors on the `vector` type, confirm sqlc version ≥ 1.23 (`sqlc version`).

**GO/NO-GO GATE:** The single most likely point of generation failure is the `<=>` operator inside the `NearestNeighbors` query (sqlc must parse and type-check it). If `sqlc generate` fails *specifically* on that query, do NOT abandon sqlc — remove only the `NearestNeighbors` block from `query.sql`, regenerate so all other queries still generate, and implement that one query as a raw pgx call (see the fallback note in Task 4 Step 1). Everything else stays on sqlc.

- [ ] **Step 8: Write a temporary config-print entrypoint**

Create `cmd/grouper/main.go`:

```go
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
```

- [ ] **Step 9: Build and run to verify config + generated code compile**

```bash
go build ./...
podman run -d --name controversy-db \
  -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=controversies \
  -p 5432:5432 docker.io/pgvector/pgvector:pg16
go run ./cmd/grouper
```

Expected: `go build ./...` succeeds (the generated `gen` package compiles). The container starts (`podman ps` shows `controversy-db`). The run prints `config OK: model=text-embedding-3-large dims=1536 batch=200 concurrency=20 k=25 threshold=0.60 ef_search=100`. (If the container name already exists from a prior run, `podman start controversy-db` instead.)

- [ ] **Step 10: Commit**

```bash
git add -A
git commit -m "feat: scaffolding, config, sqlc setup, local pgvector"
```

---

### Task 2: Database bootstrap, schema apply, dev seed, stage dispatch

**Files:**
- Create: `internal/db/db.go`
- Create: `internal/db/dev_seed.sql`
- Create: `internal/embed/runner.go` (stub `RunEmbedding`)
- Create: `internal/graph/knn.go` (stub `RunGraph`)
- Modify: `cmd/grouper/main.go` (full entrypoint)

**Interfaces:**
- Consumes: `config.Config`, `internal/db/gen`.
- Produces: `db.NewPool(ctx, *config.Config) (*pgxpool.Pool, error)`, `db.ApplySchema(ctx, *pgxpool.Pool) error`.
- Produces (stubs, real bodies in Tasks 3/4): `embed.RunEmbedding(ctx, *pgxpool.Pool, *config.Config) error`, `graph.RunGraph(ctx, *pgxpool.Pool, *config.Config) error`.

- [ ] **Step 1: Write the DB pool + schema applier**

Create `internal/db/db.go`:

```go
package db

import (
	"context"
	_ "embed"
	"fmt"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
	pgxvec "github.com/pgvector/pgvector-go/pgx"

	"controversy-grouping/internal/config"
)

//go:embed schema.sql
var schemaSQL string

// NewPool bootstraps the pgvector extension on a throwaway connection (so the
// vector type OID exists), then builds a pool whose connections each register
// the pgvector codec and set the HNSW search GUCs.
func NewPool(ctx context.Context, cfg *config.Config) (*pgxpool.Pool, error) {
	bootConn, err := pgx.Connect(ctx, cfg.DatabaseURL)
	if err != nil {
		return nil, fmt.Errorf("bootstrap connect: %w", err)
	}
	if _, err := bootConn.Exec(ctx, "CREATE EXTENSION IF NOT EXISTS vector"); err != nil {
		bootConn.Close(ctx)
		return nil, fmt.Errorf("create extension vector: %w", err)
	}
	bootConn.Close(ctx)

	poolCfg, err := pgxpool.ParseConfig(cfg.DatabaseURL)
	if err != nil {
		return nil, err
	}
	poolCfg.MaxConns = int32(cfg.EmbedConcurrency + 2)
	poolCfg.AfterConnect = func(ctx context.Context, conn *pgx.Conn) error {
		if _, err := conn.Exec(ctx, fmt.Sprintf("SET hnsw.ef_search = %d", cfg.HNSWEFSearch)); err != nil {
			return err
		}
		// pgvector >= 0.8. If your pgvector predates iterative scan, remove this line.
		if _, err := conn.Exec(ctx, "SET hnsw.iterative_scan = 'relaxed_order'"); err != nil {
			return err
		}
		return pgxvec.RegisterTypes(ctx, conn)
	}
	return pgxpool.NewWithConfig(ctx, poolCfg)
}

func ApplySchema(ctx context.Context, pool *pgxpool.Pool) error {
	_, err := pool.Exec(ctx, schemaSQL)
	return err
}

const embeddingHNSWIndexSQL = `CREATE INDEX IF NOT EXISTS idx_embeddings_hnsw ` +
	`ON controversy_embeddings USING hnsw (embedding vector_cosine_ops)`

// DropEmbeddingIndex/CreateEmbeddingIndex bracket the bulk embedding load.
// Inserting ~1M vectors with the HNSW index live is serial and slow; dropping
// it first and rebuilding afterward lets Postgres build the index in parallel.
func DropEmbeddingIndex(ctx context.Context, pool *pgxpool.Pool) error {
	_, err := pool.Exec(ctx, "DROP INDEX IF EXISTS idx_embeddings_hnsw")
	return err
}

func CreateEmbeddingIndex(ctx context.Context, pool *pgxpool.Pool) error {
	_, err := pool.Exec(ctx, embeddingHNSWIndexSQL)
	return err
}
```

- [ ] **Step 2: Write the dev seed (sample controversies)**

Create `internal/db/dev_seed.sql`:

```sql
-- DEV ONLY. Inserts sample rows for local smoke runs. The table is created by
-- schema.sql (applied when grouper starts). Do NOT run this in production.
TRUNCATE controversies;
INSERT INTO controversies (id, bg_rmpm_id, title, body) VALUES
 (1, 100, 'Factory waste spill', 'A chemical spill occurred at the plant in 2021.'),
 (2, 100, 'Factory waste spill', 'A chemical spill occurred at the plant in 2021.'),
 (3, 100, 'Executive bonus scandal', 'Leadership awarded large bonuses amid layoffs.'),
 (4, 200, 'Data breach disclosure', 'Customer records were exposed in a breach.'),
 (5, 200, 'Data breach disclosure', 'Customer records were exposed in a breach.');
```

(Rows 1&2 are identical and 4&5 are identical; with the deterministic fake embedding server they get identical vectors → cosine similarity 1.0 → clustered. Row 3 differs → its own cluster. Expected end state: 3 clusters.)

- [ ] **Step 3: Write the stage stubs**

Create `internal/embed/runner.go`:

```go
package embed

import (
	"context"

	"github.com/jackc/pgx/v5/pgxpool"

	"controversy-grouping/internal/config"
)

func RunEmbedding(ctx context.Context, pool *pgxpool.Pool, cfg *config.Config) error {
	return nil
}
```

Create `internal/graph/knn.go`:

```go
package graph

import (
	"context"

	"github.com/jackc/pgx/v5/pgxpool"

	"controversy-grouping/internal/config"
)

func RunGraph(ctx context.Context, pool *pgxpool.Pool, cfg *config.Config) error {
	return nil
}
```

- [ ] **Step 4: Replace the entrypoint with the full stage dispatcher**

Replace the entire contents of `cmd/grouper/main.go`:

```go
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
```

- [ ] **Step 5: Build, apply schema, seed, and verify tables/index exist**

```bash
go build ./...
go run ./cmd/grouper -stage=schema
psql "$DATABASE_URL" -f internal/db/dev_seed.sql
psql "$DATABASE_URL" -c "\dt"
psql "$DATABASE_URL" -c "\d controversy_embeddings"
psql "$DATABASE_URL" -c "SELECT count(*) FROM controversies;"
```

Expected: `-stage=schema` logs `schema applied`. `\dt` lists `controversies`, `controversy_embeddings`, `controversy_edges`, `controversy_clusters`. `\d controversy_embeddings` shows `idx_embeddings_hnsw ... hnsw (embedding vector_cosine_ops)`. The count is `5`.

- [ ] **Step 6: Commit**

```bash
git add -A
git commit -m "feat: db bootstrap, schema apply, dev seed, stage dispatch"
```

---

### Task 3: Stage 1 — embedding client and runner

**Files:**
- Create: `internal/embed/client.go`
- Modify: `internal/embed/runner.go` (replace stub with real implementation)
- Create: `scripts/fake_embed_server.py`
- Modify: `go.mod`/`go.sum` (add `golang.org/x/sync`)

**Interfaces:**
- Consumes: `config.Config`, `internal/db/gen` (`TruncateEmbeddings`, `ListControversiesAfter`, `InsertEmbedding`), `pgvector.NewVector`.
- Produces: `embed.Client` with `Embed(ctx, []string) ([][]float32, error)`; real `embed.RunEmbedding`.

- [ ] **Step 1: Write the embedding client (official openai-go SDK)**

Create `internal/embed/client.go`. The SDK handles retries/backoff on 429/5xx natively (`option.WithMaxRetries`), so there is no hand-rolled retry loop. `EncodingFormat` is set to `Float` explicitly so responses are float arrays (matching the fake server, not base64).

```go
package embed

import (
	"context"

	"github.com/openai/openai-go"
	"github.com/openai/openai-go/option"
)

type Client struct {
	client     openai.Client
	model      string
	dimensions int64
}

func NewClient(baseURL, apiKey, model string, dimensions, maxRetries int) *Client {
	oc := openai.NewClient(
		option.WithBaseURL(baseURL),
		option.WithAPIKey(apiKey),
		option.WithMaxRetries(maxRetries),
	)
	return &Client{client: oc, model: model, dimensions: int64(dimensions)}
}

// Embed returns one vector per input, aligned to the input order.
func (c *Client) Embed(ctx context.Context, inputs []string) ([][]float32, error) {
	resp, err := c.client.Embeddings.New(ctx, openai.EmbeddingNewParams{
		Model:          openai.EmbeddingModel(c.model),
		Input:          openai.EmbeddingNewParamsInputUnion{OfArrayOfStrings: inputs},
		Dimensions:     openai.Int(c.dimensions),
		EncodingFormat: openai.EmbeddingNewParamsEncodingFormatFloat,
	})
	if err != nil {
		return nil, err
	}

	out := make([][]float32, len(inputs))
	for _, d := range resp.Data {
		idx := int(d.Index)
		if idx < 0 || idx >= len(out) {
			continue
		}
		v := make([]float32, len(d.Embedding))
		for i, f := range d.Embedding {
			v[i] = float32(f)
		}
		out[idx] = v
	}
	return out, nil
}
```

- [ ] **Step 2: Replace the runner stub with the real implementation**

Replace the entire contents of `internal/embed/runner.go`:

```go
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

	g, ctx := errgroup.WithContext(ctx)

	for i := 0; i < cfg.EmbedConcurrency; i++ {
		g.Go(func() error {
			for batch := range batches {
				inputs := make([]string, len(batch))
				for j, r := range batch {
					inputs[j] = r.input
				}
				vectors, err := client.Embed(ctx, inputs)
				if err != nil {
					log.Printf("batch embed failed (%d rows skipped): %v", len(batch), err)
					atomic.AddInt64(&failed, int64(len(batch)))
					continue
				}
				if err := insertBatch(ctx, q, batch, vectors); err != nil {
					return err
				}
				atomic.AddInt64(&embedded, int64(len(batch)))
			}
			return nil
		})
	}

	g.Go(func() error {
		defer close(batches)
		var cursor int64
		for {
			// NOTE: sqlc may type Limit as int32 or int64 depending on version.
			// If the build complains, change int32(...) to int64(...).
			rows, err := q.ListControversiesAfter(ctx, gen.ListControversiesAfterParams{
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
			case <-ctx.Done():
				return ctx.Err()
			}
		}
	})

	if err := g.Wait(); err != nil {
		return err
	}
	// Rebuild the HNSW index now that all vectors are loaded.
	if err := db.CreateEmbeddingIndex(ctx, pool); err != nil {
		return err
	}
	log.Printf("embedding done: %d embedded, %d skipped", embedded, failed)
	return nil
}

func insertBatch(ctx context.Context, q *gen.Queries, batch []record, vectors [][]float32) error {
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
		return nil
	}
	br := q.InsertEmbedding(ctx, params)
	defer br.Close()
	var firstErr error
	br.Exec(func(_ int, err error) {
		if err != nil && firstErr == nil {
			firstErr = err
		}
	})
	return firstErr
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
```

- [ ] **Step 3: Write the deterministic fake embedding server**

Create `scripts/fake_embed_server.py`:

```python
#!/usr/bin/env python3
"""DEV-ONLY deterministic OpenAI-compatible embeddings endpoint.
Same input text -> same unit vector, so exact-duplicate controversies cluster."""
import hashlib
import json
import os
import random
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DIM = int(os.environ.get("EMBED_DIMENSIONS", "1536"))


def vector_for(text: str):
    seed = int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big")
    rng = random.Random(seed)
    v = [rng.gauss(0, 1) for _ in range(DIM)]
    norm = sum(x * x for x in v) ** 0.5 or 1.0
    return [x / norm for x in v]


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length) or b"{}")
        inputs = payload.get("input", [])
        if isinstance(inputs, str):
            inputs = [inputs]
        data = [{"object": "embedding", "index": i, "embedding": vector_for(t)}
                for i, t in enumerate(inputs)]
        body = json.dumps({"object": "list", "data": data,
                           "model": payload.get("model", "fake")}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    print(f"fake embedding server on :{port} (dim={DIM})")
    ThreadingHTTPServer(("", port), Handler).serve_forever()
```

- [ ] **Step 4: Add dependencies and build**

```bash
go get github.com/openai/openai-go
go get golang.org/x/sync
go mod tidy
go build ./...
```

Expected: build succeeds. (If it fails on `Limit: int32(...)`, change to `int64(...)` per the note in the code.)

- [ ] **Step 5: Run stage 1 against the fake server and verify embeddings**

```bash
EMBED_DIMENSIONS=1536 python3 scripts/fake_embed_server.py &
go run ./cmd/grouper -stage=embed
psql "$DATABASE_URL" -c "SELECT count(*) FROM controversy_embeddings;"
psql "$DATABASE_URL" -c "SELECT controversy_id, vector_dims(embedding) FROM controversy_embeddings ORDER BY controversy_id;"
kill %1
```

Expected: log `embedding done: 5 embedded, 0 skipped`. Count is `5`. Every row reports `vector_dims = 1536`.

- [ ] **Step 6: Commit**

```bash
git add -A
git commit -m "feat: stage 1 embedding client and runner"
```

---

### Task 4: Stage 2 — k-NN similarity graph

**Files:**
- Modify: `internal/graph/knn.go` (replace stub with real implementation)

**Interfaces:**
- Consumes: `config.Config`, `internal/db/gen` (`TruncateEdges`, `ListEmbeddingNodes`, `NearestNeighbors`, `InsertEdge`).
- Produces: real `graph.RunGraph` populating `controversy_edges`.

- [ ] **Step 1: Replace the graph stub with the real implementation**

Replace the entire contents of `internal/graph/knn.go`:

```go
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
```

**Fallback (only if the Task 1 sqlc gate failed on `NearestNeighbors`):** replace the `q.NearestNeighbors(...)` call with a raw pgx query against `pool`, keeping everything else identical:

```go
rows, err := pool.Query(ctx, `
    SELECT controversy_id,
           (embedding <=> (SELECT embedding FROM controversy_embeddings WHERE controversy_id = $1))::float8 AS distance
    FROM controversy_embeddings
    WHERE bg_rmpm_id = $2 AND controversy_id <> $1
    ORDER BY embedding <=> (SELECT embedding FROM controversy_embeddings WHERE controversy_id = $1)
    LIMIT $3`, n.ControversyID, n.BgRmpmID, cfg.KNNK)
if err != nil {
    return 0, err
}
defer rows.Close()
// then scan each row into (dst int64, distance float64) and apply the same
// threshold/symmetrize/InsertEdge logic as above.
```

> **Iterative-scan recall caveat:** with a selective `bg_rmpm_id` filter over 1M rows, relaxed-order HNSW iterative scan can under-return neighbors for small groups. If verification shows missing edges at scale, raise `HNSW_EF_SEARCH` and/or tune `hnsw.max_scan_tuples` / `hnsw.scan_mem_multiplier` (set in `db.NewPool`'s `AfterConnect` alongside the existing GUCs).

- [ ] **Step 2: Build, run stage 2, and verify edges**

```bash
go build ./...
go run ./cmd/grouper -stage=graph
psql "$DATABASE_URL" -c "SELECT src_id, dst_id, bg_rmpm_id, round(weight::numeric, 3) AS weight FROM controversy_edges ORDER BY src_id, dst_id;"
psql "$DATABASE_URL" -c "SELECT count(*) FROM controversy_edges e JOIN controversy_embeddings a ON a.controversy_id=e.src_id JOIN controversy_embeddings b ON b.controversy_id=e.dst_id WHERE a.bg_rmpm_id <> e.bg_rmpm_id OR b.bg_rmpm_id <> e.bg_rmpm_id;"
```

Expected: the edge list contains `(1,2,100, ~1.000)` and `(4,5,200, ~1.000)` (the duplicate pairs) and no edge for the distinct row 3. Every `weight ≥ 0.6`. The cross-group sanity count is `0` (all edges stay within a business group).

- [ ] **Step 3: Commit**

```bash
git add -A
git commit -m "feat: stage 2 k-NN similarity graph"
```

---

### Task 5: Stage 3 — Leiden clustering (Python)

**Files:**
- Create: `python/requirements.txt`
- Create: `python/cluster.py`

**Interfaces:**
- Consumes: `controversy_embeddings` (vertices), `controversy_edges` (weighted edges).
- Produces: `controversy_clusters` staging rows and the final `controversies.cluster_id`.

- [ ] **Step 1: Write the Python requirements**

Create `python/requirements.txt`:

```text
psycopg[binary]
python-igraph
leidenalg
```

- [ ] **Step 2: Write the Leiden clustering script**

Create `python/cluster.py`:

```python
#!/usr/bin/env python3
"""Stage 3: per-business-group Leiden community detection.

Reads vertices (controversy_embeddings) and weighted edges (controversy_edges),
runs Leiden per bg_rmpm_id, assigns globally-unique cluster ids, and writes them
onto controversies.cluster_id via a staging table swapped in one transaction.
"""
import os
import time

import igraph as ig
import leidenalg as la
import psycopg


def main():
    dsn = os.environ["DATABASE_URL"]
    # CPM resolution acts as a density/similarity threshold; keep it below the
    # typical edge weight (SIM_THRESHOLD .. 1.0). Tune against real data.
    resolution = float(os.environ.get("LEIDEN_RESOLUTION", "0.4"))
    seed = int(os.environ.get("LEIDEN_SEED", "42"))
    run_id = int(time.time())

    next_cluster_id = 0
    groups = 0

    with psycopg.connect(dsn, autocommit=False) as conn:
        conn.execute("TRUNCATE controversy_clusters")

        bgs = [r[0] for r in conn.execute(
            "SELECT DISTINCT bg_rmpm_id FROM controversy_embeddings").fetchall()]

        for bg in bgs:
            groups += 1
            vids = [r[0] for r in conn.execute(
                "SELECT controversy_id FROM controversy_embeddings WHERE bg_rmpm_id = %s",
                (bg,)).fetchall()]
            edges = conn.execute(
                "SELECT src_id, dst_id, weight FROM controversy_edges WHERE bg_rmpm_id = %s",
                (bg,)).fetchall()

            index = {v: i for i, v in enumerate(vids)}
            g = ig.Graph(n=len(vids))
            if edges:
                g.add_edges([(index[s], index[d]) for s, d, _ in edges])
                g.es["weight"] = [float(w) for _, _, w in edges]
                partition = la.find_partition(
                    g, la.CPMVertexPartition,
                    weights="weight", resolution_parameter=resolution, seed=seed)
            else:
                partition = la.find_partition(
                    g, la.CPMVertexPartition,
                    resolution_parameter=resolution, seed=seed)

            comm_to_cluster = {}
            rows = []
            for vi, comm in enumerate(partition.membership):
                if comm not in comm_to_cluster:
                    comm_to_cluster[comm] = next_cluster_id
                    next_cluster_id += 1
                rows.append((vids[vi], comm_to_cluster[comm], run_id))

            conn.cursor().executemany(
                "INSERT INTO controversy_clusters (controversy_id, cluster_id, run_id) "
                "VALUES (%s, %s, %s)", rows)

        # Atomic swap into the source table.
        conn.execute(
            "UPDATE controversies c SET cluster_id = cc.cluster_id "
            "FROM controversy_clusters cc "
            "WHERE cc.controversy_id = c.id AND cc.run_id = %s", (run_id,))
        conn.commit()

    print(f"run {run_id}: {next_cluster_id} clusters across {groups} groups")


if __name__ == "__main__":
    main()
```

- [ ] **Step 3: Install deps, run stage 3, and verify clusters**

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r python/requirements.txt
python3 python/cluster.py
psql "$DATABASE_URL" -c "SELECT id, bg_rmpm_id, cluster_id FROM controversies ORDER BY id;"
psql "$DATABASE_URL" -c "SELECT count(*) AS null_clusters FROM controversies WHERE cluster_id IS NULL;"
psql "$DATABASE_URL" -c "SELECT cluster_id, count(*) FROM controversies GROUP BY cluster_id ORDER BY cluster_id;"
```

Expected: rows 1 and 2 share one `cluster_id`; rows 4 and 5 share a different `cluster_id`; row 3 has its own. `null_clusters` is `0`. The grouping shows exactly 3 distinct cluster ids, and no id is reused across business groups (globally unique within the run).

- [ ] **Step 4: Commit**

```bash
git add -A
git commit -m "feat: stage 3 Leiden clustering"
```

---

### Task 6: Scale validation (~100k synthetic vectors)

**Files:**
- Create: `scripts/scale_seed.sql`

**Interfaces:**
- Consumes: the built `grouper` binary, the fake embedding server, `python/cluster.py`.
- Produces: timing + recall evidence that the n²-avoidance and HNSW filtering work at scale (no source-code changes).

This task exercises the reason the architecture exists. It plants 20,000 clusters of 5 identical-text rows across 5 business groups; a correct pipeline merges each set of 5 into one `cluster_id`.

- [ ] **Step 1: Write the scale seed generator**

Create `scripts/scale_seed.sql`:

```sql
-- DEV-ONLY. ~100k controversies across 5 business groups, planted into clusters
-- of 5 identical-text rows (members of a cluster share text AND bg_rmpm_id).
-- With the deterministic fake embedding server each planted cluster gets
-- identical vectors, so a correct pipeline merges each set of 5 into one
-- cluster_id. Do NOT run in production.
TRUNCATE controversies;
INSERT INTO controversies (id, bg_rmpm_id, title, body)
SELECT gs,
       ((gs - 1) / 5) % 5,
       'cluster ' || ((gs - 1) / 5),
       'body '    || ((gs - 1) / 5)
FROM generate_series(1, 100000) AS gs;
```

- [ ] **Step 2: Load the scale data**

```bash
psql "$DATABASE_URL" -f scripts/scale_seed.sql
psql "$DATABASE_URL" -c "SELECT count(*) AS rows, count(DISTINCT title) AS planted_clusters, count(DISTINCT bg_rmpm_id) AS groups FROM controversies;"
```

Expected: `rows=100000`, `planted_clusters=20000`, `groups=5`.

- [ ] **Step 3: Build the binary, run + time stage 1 (embed + parallel index rebuild)**

```bash
go build -o grouper ./cmd/grouper
EMBED_DIMENSIONS=1536 python3 scripts/fake_embed_server.py &
time ./grouper -stage=embed
psql "$DATABASE_URL" -c "SELECT count(*) FROM controversy_embeddings;"
```

Expected: `100000` embeddings. Record the wall-clock time (embedding + HNSW rebuild).

- [ ] **Step 4: Run + time stage 2 (the k-NN graph — core n²-avoidance evidence)**

```bash
time ./grouper -stage=graph
psql "$DATABASE_URL" -c "SELECT count(*) FROM controversy_edges;"
kill %1
```

Expected: `~200000` edges (each planted cluster of 5 → 10 undirected edges × 20,000). **Record the wall-clock time** — this is the headline evidence the approach scales.

- [ ] **Step 5: Run stage 3 and check recall**

```bash
. .venv/bin/activate
python3 python/cluster.py
psql "$DATABASE_URL" -c "SELECT count(*) AS split_clusters FROM (SELECT title, count(DISTINCT cluster_id) d FROM controversies GROUP BY title) t WHERE d > 1;"
psql "$DATABASE_URL" -c "SELECT count(DISTINCT cluster_id) AS total_clusters FROM controversies;"
```

Expected: `split_clusters = 0` (every planted cluster fully merged → ~100% recall); `total_clusters ≈ 20000`. If `split_clusters > 0`, recall is degraded — raise `HNSW_EF_SEARCH`, re-run stages 2–3, per the recall caveat in Task 4.

- [ ] **Step 6: Commit**

```bash
git add scripts/scale_seed.sql
git commit -m "test: add scale-validation seed (~100k synthetic vectors)"
```

---

### Task 7: Containerization and Kubernetes CronJob

**Files:**
- Create: `deploy/go.Dockerfile`
- Create: `deploy/python.Dockerfile`
- Create: `deploy/cronjob.yaml`

**Interfaces:**
- Consumes: the Go binary (`cmd/grouper`) and `python/cluster.py`.
- Produces: two container images and a daily CronJob (Go initContainer → Python main container).

- [ ] **Step 1: Write the Go image**

Create `deploy/go.Dockerfile`:

```dockerfile
FROM golang:1.26 AS build
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY . .
RUN CGO_ENABLED=0 go build -o /out/grouper ./cmd/grouper

FROM gcr.io/distroless/static-debian12
COPY --from=build /out/grouper /grouper
ENTRYPOINT ["/grouper"]
```

- [ ] **Step 2: Write the Python image**

Create `deploy/python.Dockerfile`:

```dockerfile
FROM python:3.12-slim
WORKDIR /app
COPY python/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY python/ .
ENTRYPOINT ["python", "cluster.py"]
```

- [ ] **Step 3: Write the CronJob**

Create `deploy/cronjob.yaml`. Replace `REGISTRY` with your image registry and create the `controversy-grouping-env` Secret (keys: `DATABASE_URL`, `EMBED_API_BASE_URL`, `EMBED_API_KEY`, plus any tunables you override).

```yaml
apiVersion: batch/v1
kind: CronJob
metadata:
  name: controversy-grouping
spec:
  schedule: "0 2 * * *"
  concurrencyPolicy: Forbid
  jobTemplate:
    spec:
      backoffLimit: 1
      template:
        spec:
          restartPolicy: Never
          initContainers:
            - name: embed-and-graph
              image: REGISTRY/controversy-grouping-go:latest
              args: ["-stage=all"]
              envFrom:
                - secretRef:
                    name: controversy-grouping-env
          containers:
            - name: cluster
              image: REGISTRY/controversy-grouping-py:latest
              envFrom:
                - secretRef:
                    name: controversy-grouping-env
```

- [ ] **Step 4: Build both images and validate the CronJob**

```bash
podman build -f deploy/go.Dockerfile -t controversy-grouping-go:latest .
podman build -f deploy/python.Dockerfile -t controversy-grouping-py:latest .
kubectl apply --dry-run=client -f deploy/cronjob.yaml
```

Expected: both images build successfully. `kubectl apply --dry-run=client` prints `cronjob.batch/controversy-grouping created (dry run)` with no schema errors. (If the Python image fails to install `python-igraph`/`leidenalg` from wheels, add `RUN apt-get update && apt-get install -y --no-install-recommends build-essential` before the `pip install` line.)

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "feat: containerization and Kubernetes CronJob"
```

---

## Self-Review notes (for the author)

- **Spec coverage:** §3 schema → Task 1 Step 4. §4 embedding (incl. drop/rebuild index) → Tasks 2/3. §5 k-NN graph → Task 4. §6 clustering (CPM) → Task 5. §7 orchestration → Task 7. §8 idempotency (TRUNCATE per stage, staging swap) → Tasks 3/4/5. §9 observability (per-stage counts) → log lines in each runner. §10 performance → Task 6 (scale validation). §11 config → Task 1 Step 3. §12 sqlc data access → Tasks 1/2.
- **bg_rmpm_id type** is assumed BIGINT in one place (schema) and flows everywhere via sqlc — change once and regenerate if the real type differs.
- **sqlc Limit type** (int32 vs int64) is the one place the generated code may force a one-character edit; flagged inline in Tasks 3 and 4.
