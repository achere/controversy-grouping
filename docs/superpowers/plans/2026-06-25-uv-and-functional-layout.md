# uv.lock + Functional Folder Layout — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Restructure the controversy-grouping repo for symmetric, function-named components (`ingest/` for Go, `cluster/` for Python), rename the Go binary `grouper`→`ingest`, and replace the unpinned Python `requirements.txt` with a native uv project (`pyproject.toml` + `uv.lock`) pinned to Python 3.12 — with **no change to runtime behavior**.

**Architecture:** Pure relocation + tooling change. The Go module keeps its module path `controversy-grouping`, so imports and `//go:embed` are unaffected by the directory move. Python switches to uv for reproducible, version-pinned installs. Dockerfiles are renamed and their build contexts narrowed to each component folder; the CronJob's image tags/names are updated (it references images, not paths).

**Tech Stack:** Go 1.26 (sqlc, pgx — unchanged); Python 3.12 via uv (`pyproject.toml` + `uv.lock`); Podman; Kubernetes CronJob.

## Global Constraints

- **Go module path stays `controversy-grouping`** — never change it. All `controversy-grouping/internal/...` imports and `//go:embed schema.sql` must keep working.
- **No source-logic changes**: `cluster.py` and all Go `.go` files keep their behavior. This is moves + renames + tooling only.
- Go module lives in **`ingest/`**; Python in **`cluster/`**. Binary is **`ingest`** (built from `cmd/ingest`). The name `grouper` is removed everywhere.
- Python deps are managed by a **native uv project**: minimal `cluster/pyproject.toml` with `requires-python = "==3.12.*"`, `[tool.uv] package = false`, and a committed `cluster/uv.lock`. No `requirements.txt`. No `[build-system]`, no `--generate-hashes`.
- `.python-version` = `3.12` at repo root, **committed** (not ignored).
- Dockerfiles: `deploy/ingest.Dockerfile` (build context `ingest/`) and `deploy/cluster.Dockerfile` (build context `cluster/`, uv-based). uv image pinned to the **same version** used to generate `uv.lock` (never `:latest`).
- `.gitignore`: the built binary is ignored as **`/ingest/ingest`** (anchored — never a bare `ingest`, which would ignore the whole module directory).
- Use **`git mv`** for every move to preserve history.
- **No automated tests** (POC decision). Verification is build + run-and-observe.

## Prerequisites / environment

- `go` 1.26.4, `sqlc` v1.31.1, `podman` (machine running), `kubectl`, `psql` — all present.
- Local pgvector DB container `controversy-db` is running at `localhost:5432` (used only for the optional end-to-end smoke).
- Work on branch `feat/uv-functional-layout` (already checked out; the spec commit `87e118b` is its tip).
- Repo root: `/Users/achere/Code/go/controversy-grouping`.

## File Structure (target)

```
controversy-grouping/
  ingest/                  # Go module (module path stays "controversy-grouping")
    go.mod, go.sum, sqlc.yaml
    cmd/ingest/main.go      # was cmd/grouper/main.go; binary `ingest`
    internal/{config,db,embed,graph}/...   # internal/db/gen committed
  cluster/                 # was python/
    pyproject.toml, uv.lock, cluster.py
  scripts/fake_embed_server.py
  deploy/{ingest.Dockerfile, cluster.Dockerfile, cronjob.yaml}
  docker-compose.yml, .python-version, .gitignore, docs/
```

---

### Task 1: Move Go module → `ingest/`, rename binary → `ingest`

**Files:**
- Move: `go.mod go.sum sqlc.yaml cmd/ internal/` → `ingest/`
- Rename: `ingest/cmd/grouper/` → `ingest/cmd/ingest/`
- Modify: `.gitignore` (line 2 `/grouper` → `/ingest/ingest`)
- Modify: `ingest/internal/db/dev_seed.sql` (comment text "grouper" → "ingest")

**Interfaces:**
- Produces: the Go module rooted at `ingest/`, built with `cd ingest && go build ./cmd/ingest` → binary `ingest`. Module path unchanged (`controversy-grouping`), so `go.Dockerfile`/cronjob updates in Task 3 can rely on `./cmd/ingest` and `/ingest`.

- [ ] **Step 1: Move the Go module into `ingest/` and rename the cmd dir**

```bash
cd /Users/achere/Code/go/controversy-grouping
mkdir -p ingest
git mv go.mod go.sum sqlc.yaml cmd internal ingest/
git mv ingest/cmd/grouper ingest/cmd/ingest
```

- [ ] **Step 2: Update `.gitignore` for the new binary path**

Change line 2 of `.gitignore` from `/grouper` to `/ingest/ingest`. Resulting file:

```gitignore
/out/
/ingest/ingest
*.log
__pycache__/
*.pyc
.env
.superpowers/
.venv/
```

- [ ] **Step 3: Update the stale "grouper" comment in dev_seed.sql**

In `ingest/internal/db/dev_seed.sql`, change the line:
```
-- schema.sql (applied when grouper starts). Do NOT run this in production.
```
to:
```
-- schema.sql (applied when ingest starts). Do NOT run this in production.
```

- [ ] **Step 4: Verify the Go build, vet, and sqlc all still work from `ingest/`**

```bash
cd /Users/achere/Code/go/controversy-grouping/ingest
go build ./... && go vet ./... && echo "BUILD+VET CLEAN"
go build -o /tmp/ingest-check ./cmd/ingest && echo "binary builds as ./cmd/ingest -> ingest" && rm -f /tmp/ingest-check
sqlc generate
cd .. && git status --short internal ingest/internal/db/gen 2>/dev/null; git diff --stat -- ingest/internal/db/gen
```

Expected: `BUILD+VET CLEAN`; the binary builds; `sqlc generate` runs with no error and **`git diff` shows no changes** to `ingest/internal/db/gen` (confirms sqlc's relative paths resolve from `ingest/`). Confirm no leftover Go files remain at repo root: `ls go.mod 2>&1` → "No such file".

- [ ] **Step 5: Commit**

```bash
cd /Users/achere/Code/go/controversy-grouping
git add -A
git commit -m "refactor: move Go module to ingest/ and rename binary to ingest"
```

---

### Task 2: Python → `cluster/` as a native uv project

**Files:**
- Move: `python/` → `cluster/`
- Create: `cluster/pyproject.toml`, `cluster/uv.lock` (generated), `.python-version`
- Delete: `cluster/requirements.txt`

**Interfaces:**
- Produces: a uv project in `cluster/` installable via `uv sync --frozen` from `cluster/pyproject.toml` + `cluster/uv.lock`; entry script `cluster/cluster.py` runs under `cluster/.venv`. Task 3's `cluster.Dockerfile` relies on these two files + `cluster.py`.

- [ ] **Step 1: Install uv (if not already present)**

```bash
brew install uv 2>/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh
uv --version
```

Expected: prints a uv version (e.g. `uv 0.9.x`). Note this version — Task 3 pins the Docker uv image to it.

- [ ] **Step 2: Rename `python/` → `cluster/`**

```bash
cd /Users/achere/Code/go/controversy-grouping
git mv python cluster
```

- [ ] **Step 3: Create the minimal pyproject and pin Python**

Create `cluster/pyproject.toml`:

```toml
[project]
name = "controversy-cluster"
version = "0.1.0"
requires-python = "==3.12.*"
dependencies = [
    "psycopg[binary]",
    "python-igraph",
    "leidenalg",
]

[tool.uv]
package = false
```

Create `.python-version` (repo root):

```
3.12
```

Delete the old requirements file:

```bash
git rm cluster/requirements.txt
```

- [ ] **Step 4: Generate the lock and verify the env installs and imports**

```bash
cd /Users/achere/Code/go/controversy-grouping/cluster
uv lock
uv sync
uv run python -c "import psycopg, igraph, leidenalg; print('deps ok')"
```

Expected: `uv lock` writes `cluster/uv.lock`; `uv sync` creates `cluster/.venv` (gitignored) with the locked deps on Python 3.12; the import line prints `deps ok`.

- [ ] **Step 5: (Optional) end-to-end smoke against the local DB**

Only if `controversy-db` is up and populated (it holds the dev dataset from prior work):

```bash
cd /Users/achere/Code/go/controversy-grouping/cluster
DATABASE_URL='postgres://postgres:postgres@localhost:5432/controversies?sslmode=disable' uv run python cluster.py
```

Expected: prints `run <id>: <N> clusters across <M> groups` with no error (same behavior as before — `cluster.py` is unchanged).

- [ ] **Step 6: Commit**

```bash
cd /Users/achere/Code/go/controversy-grouping
git add -A
git commit -m "refactor: move Python to cluster/ with native uv project (uv.lock, pinned 3.12)"
```

---

### Task 3: Rename and update Dockerfiles + CronJob

**Files:**
- Rename+modify: `deploy/go.Dockerfile` → `deploy/ingest.Dockerfile`
- Rename+rewrite: `deploy/python.Dockerfile` → `deploy/cluster.Dockerfile`
- Modify: `deploy/cronjob.yaml`

**Interfaces:**
- Consumes: the `ingest/` Go module + `./cmd/ingest` (Task 1), and the `cluster/` uv project files (Task 2).
- Produces: images built with `podman build -f deploy/ingest.Dockerfile ingest/` and `podman build -f deploy/cluster.Dockerfile cluster/`; a CronJob referencing `controversy-grouping-ingest` / `controversy-grouping-cluster`.

- [ ] **Step 1: Rename and update the Go (ingest) Dockerfile**

```bash
cd /Users/achere/Code/go/controversy-grouping
git mv deploy/go.Dockerfile deploy/ingest.Dockerfile
```

Set `deploy/ingest.Dockerfile` contents to (build context is now `ingest/`, and the binary is `ingest`):

```dockerfile
FROM golang:1.26 AS build
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY . .
RUN CGO_ENABLED=0 go build -o /out/ingest ./cmd/ingest

FROM gcr.io/distroless/static-debian12
COPY --from=build /out/ingest /ingest
ENTRYPOINT ["/ingest"]
```

- [ ] **Step 2: Rename and rewrite the Python (cluster) Dockerfile for uv**

```bash
git mv deploy/python.Dockerfile deploy/cluster.Dockerfile
```

Get the uv version to pin (use the same uv you installed in Task 2 so the image matches the lock):

```bash
uv self version 2>/dev/null || uv --version
```

Set `deploy/cluster.Dockerfile` contents to the following, replacing `0.9.2` with the exact version printed above (build context is `cluster/`):

```dockerfile
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.9.2 /uv /bin/uv
ENV UV_PYTHON_PREFERENCE=only-system
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev
COPY cluster.py ./
ENTRYPOINT ["/app/.venv/bin/python", "cluster.py"]
```

(`only-system` makes uv use the base image's Python 3.12 instead of downloading one. `COPY cluster.py ./` — not `COPY . .` — avoids copying a local `.venv` into the image. uv is used only at build time; runtime is the venv's Python, so no uv in the final image is needed.)

- [ ] **Step 3: Update the CronJob image tags and names**

Set `deploy/cronjob.yaml` contents to:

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
            - name: ingest
              image: REGISTRY/controversy-grouping-ingest:latest
              args: ["-stage=all"]
              envFrom:
                - secretRef:
                    name: controversy-grouping-env
          containers:
            - name: cluster
              image: REGISTRY/controversy-grouping-cluster:latest
              envFrom:
                - secretRef:
                    name: controversy-grouping-env
```

- [ ] **Step 4: Build both images and validate the CronJob**

```bash
cd /Users/achere/Code/go/controversy-grouping
podman build -f deploy/ingest.Dockerfile -t controversy-grouping-ingest:latest ingest/
podman build -f deploy/cluster.Dockerfile -t controversy-grouping-cluster:latest cluster/
kubectl apply --dry-run=client -f deploy/cronjob.yaml
```

Expected: both image builds succeed; `kubectl apply --dry-run=client` prints `cronjob.batch/controversy-grouping created (dry run)` (or `... configured (dry run)`) with no schema errors. Run each `podman build` with a generous timeout (image pulls + compile/uv sync take minutes).

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "refactor: rename Dockerfiles to ingest/cluster, switch Python image to uv"
```

---

### Task 4: Refresh documentation listings

**Files:**
- Modify: `docs/superpowers/plans/2026-06-23-controversy-grouping.md` (the File Structure block)
- Modify: `docs/superpowers/specs/2026-06-23-controversy-grouping-design.md` (add forward-pointer note)

**Interfaces:** none (docs only).

- [ ] **Step 1: Update the File Structure block in the 2026-06-23 plan**

In `docs/superpowers/plans/2026-06-23-controversy-grouping.md`, find the ```` ``` ```` "File Structure" code block (the tree listing `cmd/grouper/main.go`, `internal/...`, `python/...`, `deploy/go.Dockerfile`, etc.) and replace its body with the new layout:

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

- [ ] **Step 2: Add a forward-pointer note to both 2026-06-23 docs**

At the very top of BOTH `docs/superpowers/plans/2026-06-23-controversy-grouping.md` and `docs/superpowers/specs/2026-06-23-controversy-grouping-design.md` (right under the H1 title line), insert this note (do not rewrite the rest — these are point-in-time records):

```markdown
> **Update (2026-06-25):** the repo was restructured — the Go module now lives in `ingest/` (binary `ingest`, was `grouper`) and the Python component in `cluster/` with a native `uv.lock` (was `python/requirements.txt`). Paths/commands below reflect the original layout; see `docs/superpowers/specs/2026-06-25-uv-and-functional-layout-design.md`.
```

- [ ] **Step 3: Verify no stale active references remain**

```bash
cd /Users/achere/Code/go/controversy-grouping
echo "=== grouper refs outside historical-prose (should be none in active config) ==="
git grep -n -i "grouper" -- deploy/ .gitignore ingest/ cluster/ scripts/ 2>/dev/null || echo "none in active config"
echo "=== requirements.txt refs (docs may mention historically) ==="
git grep -n "requirements.txt" -- deploy/ cluster/ 2>/dev/null || echo "none in active config"
```

Expected: no `grouper` matches under `deploy/ .gitignore ingest/ cluster/ scripts/`; no `requirements.txt` matches under `deploy/ cluster/`. (Matches inside `docs/` historical prose are fine.)

- [ ] **Step 4: Commit**

```bash
git add -A
git commit -m "docs: refresh layout listings for ingest/cluster restructure"
```

---

## Self-Review notes (for the author)

- **Spec coverage:** §3 uv.lock → Task 2 (+ Dockerfile in Task 3). §4 moves/binary rename → Tasks 1 & 3. §4 Dockerfiles/cronjob/.gitignore → Tasks 1 & 3. §4 docs → Task 4. §6 verification → each task's verify step. §7 migration ordering → the Task 1→4 sequence (build stays green at each commit).
- **Behavior unchanged:** no `.go` or `cluster.py` logic is edited; only paths, the binary name, the dev_seed comment, and Python packaging.
- **The one resolve-at-runtime value** is the uv image version in Task 3 Step 2 — pinned to the locally-installed uv (concrete command given), not left blank.
