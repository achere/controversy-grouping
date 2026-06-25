FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.11.24 /uv /bin/uv
ENV UV_PYTHON_PREFERENCE=only-system
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev
COPY cluster.py ./
ENTRYPOINT ["/app/.venv/bin/python", "cluster.py"]
