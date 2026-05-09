.DEFAULT_GOAL := help

.PHONY: help install fetch ingest run run-live eval test lint compose-up

help:  ## List available make targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

install:  ## Install all dependencies via uv
	uv sync

fetch:  ## Download sources and generate synthetic JSON log
	uv run python scripts/fetch_sources.py && uv run python scripts/generate_synthetic_log.py

ingest:  ## Ingest all sources and write chunks.jsonl to data/runs/<run_id>/
	uv run multi-agent-synth ingest

run:  ## Execute the full pipeline (mock-LLM, no API key required)
	uv run multi-agent-synth run --mock-llm

run-live:  ## Execute the full pipeline against real Anthropic (requires ANTHROPIC_API_KEY)
	uv run multi-agent-synth run

eval:  ## Run evaluation harness: make eval RUN=demo (default: demo)
	uv run multi-agent-synth eval $(if $(RUN),$(RUN),demo)

test:  ## Run the test suite with pytest
	uv run pytest

lint:  ## Run ruff + mypy
	uv run ruff check . && uv run mypy src/

compose-up:  ## Build and start Docker Compose services
	docker compose up --build
