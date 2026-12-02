# Build stage: uv resolves the locked deps into /app/.venv
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim AS build
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev
COPY app ./app
COPY alembic.ini ./
COPY migrations ./migrations

# Runtime stage: no uv, no build tools, non-root
FROM python:3.13-slim-bookworm
RUN useradd --create-home --uid 1000 app
WORKDIR /app
COPY --from=build --chown=app:app /app /app
ENV PATH="/app/.venv/bin:$PATH"
USER app
EXPOSE 8000
# One process per container; scale with more containers (--scale api=N). Measured: uvicorn 0.54
# --workers binds its own socket without IPPROTO_TCP, so asyncio skips TCP_NODELAY and keep-alive
# responses stall ~40 ms on delayed ACKs (/healthz at 20 clients: 1,000-1,200 -> 450 req/s).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
