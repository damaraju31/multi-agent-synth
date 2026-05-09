# syntax=docker/dockerfile:1.7
# Multi-stage build for multi-agent-synth.
#
# Stage 1 (base): install uv, sync all dependencies. This layer is the heaviest
#                 and changes only when pyproject.toml / uv.lock changes.
# Stage 2 (app):  copy application code and pre-warm the embedding + NLI models
#                 so a demo run does not pay HuggingFace download latency on first use.
#
# API keys are NOT baked into the image. Pass ANTHROPIC_API_KEY at runtime.
# Source PDFs and HTML are NOT embedded — mount data/sources/ from the host
# (see docker-compose.yml) so the image stays small and the corpus is auditable.

FROM python:3.12-slim AS base

# Install uv (the fast Python package installer used by the project)
COPY --from=ghcr.io/astral-sh/uv:0.5 /uv /usr/local/bin/uv

WORKDIR /app

# --- Layer 1: dependency install (cache-friendly) ---
# Copy only the lock files so Docker cache is invalidated only when deps change,
# not when source code changes.
COPY pyproject.toml uv.lock* ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --no-install-project --no-dev

# --- Layer 2: application code ---
COPY src/ src/
COPY scripts/ scripts/
COPY Makefile ./
COPY data/sources/jsonlog/ data/sources/jsonlog/
# manifest.json is committed; PDFs and HTML are host-mounted at runtime.
COPY data/sources/manifest.json data/sources/manifest.json
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --no-dev

# --- Layer 3: pre-warm embedding and NLI models ---
# Running these downloads once at build time avoids a 30-60 second HuggingFace
# fetch on every cold-start demo. Models are cached in /root/.cache/huggingface/.
#
# GLiNER is intentionally not pre-warmed: it has a known compatibility issue
# between torch and numpy in the slim image that the runtime path handles via a
# graceful degradation path (entity extraction is a side-product, not critical).
RUN uv run python -c \
    "from sentence_transformers import SentenceTransformer; \
     SentenceTransformer('sentence-transformers/all-MiniLM-L6-v2')" \
 && uv run python -c \
    "from sentence_transformers import CrossEncoder; \
     CrossEncoder('cross-encoder/nli-deberta-v3-base')"

# --- Runtime configuration ---
# data/sources/ is mounted read-only from the host (PDFs + HTML corpus).
# data/runs/ and data/cache/ are writable mount points for pipeline outputs.
VOLUME ["/app/data/runs", "/app/data/cache"]

ENV PYTHONUNBUFFERED=1
ENV DEFAULT_MODEL=claude-opus-4-7

ENTRYPOINT ["uv", "run", "multi-agent-synth"]
CMD ["run"]
