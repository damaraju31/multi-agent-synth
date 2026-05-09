# multi-agent-synth

A fact-verifying report synthesizer. Heterogeneous sources go in (PDFs, web articles, structured logs); a markdown report comes out where every factual sentence carries a footnote like `[^M1::p3::seg2]` that points back to the exact source chunk it came from. The pipeline is built on LangGraph, runs Researcher → Reconciler → Critic → Synthesizer, and refuses to let the model invent its own citations: chunk_ids travel through the graph as data, and a post-render validator fails the run if any footnote in the report doesn't map to a real chunk. The bundled corpus is the CrowdStrike 2024-07-19 global Windows outage — nine sources where the official RCA, the preliminary PIR, and external analyses sometimes disagree, which gives the Critic a real job to do.

---

## The problem and the twist

Ask any general-purpose LLM to "write a report with citations" and you get plausible-looking citations that don't actually correspond to anything. The footnote markers are tokens the model emits, just like the prose; nothing structurally ties them to a source. The "twist" in this repo is that citations are not generated, they are tracked. A `Claim` carries a `source_chunk_id` from the moment a Researcher pulls it out of a chunk. The Reconciler clusters claims but keeps every contributing chunk_id on the cluster. The Critic produces verdicts that point at chunk_ids. The Synthesizer is handed a list of chunks per section and is asked only to render text with `[^chunk_id]` markers chosen from that list — it cannot spell a chunk_id that wasn't in the list, and a post-render validator confirms it. The architecture for this is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

---

## Quickstart

Three ways to run it.

**Mock LLM (no API key, ~3 minutes):**

```bash
uv sync
make fetch          # downloads sources, writes synthetic Falcon log
make run            # runs the full pipeline with a deterministic mock LLM
```

**Live LLMs (Anthropic + Gemini):**

```bash
cp .env.example .env
# fill in ANTHROPIC_API_KEY and GEMINI_API_KEY
uv sync
make fetch
make run-live
```

**Docker compose:**

```bash
cp .env.example .env   # fill in keys
make compose-up
```

Output of every run lands in `data/runs/<run_id>/` — the canonical artifacts are `chunks.jsonl`, `clusters.jsonl`, `verdicts.jsonl`, `report.md`, `report.audit.json`, `citation_audit.json`, and `trace.jsonl`. A pre-baked run is committed at `data/runs/reference_run_a/` so the artifacts can be inspected without running anything.

---

## Architecture in one diagram

```mermaid
flowchart LR
    S0([Sources]) --> I["Ingest<br/>9 sources<br/>184 chunks"]
    I --> R["Researcher<br/>Send fan-out<br/>parallel per chunk"]
    R --> RC["Reconciler<br/>agglomerative cosine<br/>373 clusters"]
    RC --> CR["Critic<br/>LLM judge + DeBERTa NLI"]
    CR --> RT{"retry needed"}
    RT -->|"yes (1 round max)"| R
    RT -->|"no"| SO["Synthesizer outline<br/>Instructor structured"]
    SO --> SR["Synthesizer render<br/>Anthropic Citations API"]
    SR --> V["Citation Validator<br/>104 markers, 0 unknown"]
    V --> E0([report.md])
```

The numbers above are from the canonical run in `data/runs/reference_run_a/`: 9 sources (3 PDFs, 5 web articles, 1 synthetic JSON Falcon-sensor log), 184 chunks, 373 clusters, 339 SUPPORTED + 34 CONTRADICTED + 0 NEI verdicts, 1 retry round actually fired, 104 citation markers in the final report, 104 chunks cited and 80 unused out of 184.

---

## The citation contract

"Structural, not generative" means the chunk_id never enters the model's free-text generation channel as something it has to invent. The Synthesizer's render call is given a list of `document_blocks`, each with a known chunk_id, and the Anthropic Citations API returns per-block citation metadata that maps generated spans back to those documents by index. The wrapper code reads `document_index`, looks up the chunk_id, and emits the footnote marker. The model's job is only to write good prose.

To see the round trip yourself, pick any footnote in the report and grep for it:

```bash
# pick a marker from the report
grep -m1 -oE '\[\^[A-Z][0-9]+::[^]]*\]' data/runs/reference_run_a/report.md
# e.g. [^M1::p3::seg2]

# find the chunk it points at
grep '"chunk_id":"M1::p3::seg2"' data/runs/reference_run_a/chunks.jsonl
```

If the validator finds a marker that isn't in `chunks.jsonl`, the run fails — `report.audit.json` lists every marker, every resolved chunk, and the `unknown_count`.

---

## Project layout

```
src/multi_agent_synth/
  agents/        researcher, reconciler, critic, synthesizer
  cache/         DiskCache + Redis behind a Cache Protocol
  eval/          golden-fact recall/precision/coverage harness
  ingest/        PDF (PyMuPDF4LLM), web (trafilatura), JSON (jsonpath-ng) adapters
  llm/           LiteLLM + raw Anthropic clients, three-tier router, cost tracker
  nli/           DeBERTa-v3-MNLI cross-source contradiction detector
  trace/         JSONL observability writer
  graph.py       LangGraph wiring (nodes, edges, reducers, Send fan-out)
  state.py       OverallState TypedDict + reducer functions
  schemas.py     Pydantic models (Claim, Cluster, Verdict, ReportOutline, ...)
  cli.py         Typer entrypoint (ingest, run, eval)
tests/           10 test files: block-by-block integration + reducer semantics + eval
scripts/         fetch_sources.py, generate_synthetic_log.py
data/            sources/ (manifest + cached PDFs/HTML), runs/, eval/golden.yaml
docs/            ARCHITECTURE.md, CHANGING-TOPIC.md
```

---

## Configuration

**Environment variables** (see `.env.example`):

| Variable | Default | Purpose |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | — | Required for `make run-live` (Synthesizer render call) |
| `GEMINI_API_KEY` | — | Required for `make run-live` (default Researcher/Critic model) |
| `OPENAI_API_KEY` | — | Optional, only consulted if a tier is overridden to an OpenAI model |
| `GOOGLE_API_KEY` | — | Accepted as an alias for `GEMINI_API_KEY` (LiteLLM reads either) |
| `CACHE_DIR` | `./data/cache` | DiskCache location |
| `RUNS_DIR` | `./data/runs` | Where run artifacts are written |
| `COST_CAP_USD` | `50` | Hard halt threshold across all LLM calls in a run |

**CLI commands** (via `uv run multi-agent-synth ...` or the Make targets):

| Target | Effect |
| --- | --- |
| `make fetch` | Download sources from `manifest.json`, generate synthetic JSON log |
| `make ingest` | Ingest only (writes `chunks.jsonl`) |
| `make run` | Full pipeline with deterministic mock LLM |
| `make run-live` | Full pipeline with real Anthropic + Gemini |
| `make eval RUN=<id>` | Evaluate a run against `data/eval/golden.yaml` |
| `make test` | Pytest suite |
| `make lint` | ruff + mypy |
| `make compose-up` | Build and start the Docker compose service |

**Three-tier LLM routing.** Calls are tagged simple, complex, or complex_with_citations. Defaults: `gemini-2.5-flash` for both simple and complex (Researcher claims, Reconciler merges, Critic verdicts, Synthesizer outline) and `claude-sonnet-4-6` for the citations render call. Override per-tier with CLI flags or by editing `src/multi_agent_synth/llm/router.py`. The hybrid exists because the Anthropic Citations API and Instructor structured outputs are mutually exclusive on the same call (they return 400 together) — see the design decisions section.

**Cost cap.** Every LLM call site does a pre-check against `COST_CAP_USD`. The default exists as a runaway-bug fuse, not as an expected ceiling.

**Cache backend.** `CACHE_BACKEND=diskcache` (default, SQLite-backed, embedded) or `CACHE_BACKEND=redis` (alternative, requires a running Redis). Both implement the same `Cache` Protocol and are content-hash-keyed, so a switch is invisible to the rest of the code.

---

## Reproducing the canonical run

The repo ships with a frozen run at `data/runs/reference_run_a/`. The artifacts:

| File | What it is |
| --- | --- |
| `chunks.jsonl` | 184 chunks with `{chunk_id, source_id, page, segment, text, ...}` |
| `clusters.jsonl` | 373 reconciled clusters with member chunk_ids and a canonical claim |
| `verdicts.jsonl` | 339 SUPPORTED + 34 CONTRADICTED + 0 NEI |
| `report.md` | Final synthesized report with 104 footnote markers |
| `report.audit.json` | Every marker, resolved chunk, unknown_count (= 0) |
| `citation_audit.json` | Per-cluster cited / uncited breakdown |
| `trace.jsonl` | One JSON line per LLM call (model, tier, tokens, cache hit) |

Verify the artifacts pass eval:

```bash
make eval RUN=reference_run_a
```

This recomputes recall, precision, and claim coverage against the 10 golden facts in `data/eval/golden.yaml`.

The bundled sources, for the curious:

| ID | Source |
| --- | --- |
| L1 | Synthetic Falcon-sensor JSON log (generated by `scripts/generate_synthetic_log.py`) |
| M1 | CrowdStrike RCA full PDF (12 pages) |
| M2 | CrowdStrike RCA executive summary PDF (2 pages) |
| M3 | Meyers Homeland Security congressional testimony PDF (7 pages) |
| M4 | Microsoft Security Blog post |
| M5 | CISA advisory |
| M6 | Wikipedia article |
| M7 | CrowdStrike Preliminary PIR (HTML) |
| M8 | TechTarget explainer |

---

## Using this for a different topic

The code is topic-agnostic; the bundled artifacts are not. Swap the corpus by replacing `data/sources/manifest.json`, `data/eval/golden.yaml`, and the deterministic mock-LLM responses in `src/multi_agent_synth/cli.py`. Full step-by-step in [docs/CHANGING-TOPIC.md](docs/CHANGING-TOPIC.md).

---

## Design decisions

The load-bearing choices, in rough order of how much weight they carry.

- **LangGraph + `Send` fan-out for the Researcher.** A typed graph with explicit reducers makes parallel per-chunk extraction cheap to reason about. `Send` lets one Researcher node spawn N parallel sub-runs (one per chunk) that fan back in via `operator.add`. Alternatives like CrewAI hide too much state for a citation-tracking pipeline.
- **Two-pass Synthesizer.** The Anthropic Citations API and Instructor structured outputs cannot coexist on one call (HTTP 400). The outline pass uses Instructor for a typed `ReportOutline`; the render pass uses raw Anthropic with `citations.enabled=True` and converts per-block citation metadata into footnotes. This is the single biggest architectural compromise in the project, and the reason the LLM client layer is a hybrid.
- **Hybrid LiteLLM + raw Anthropic.** LiteLLM gives uniform structured outputs, cost tracking, and provider switching for everything except the citations render call. LiteLLM flattens per-block `citations` metadata into `provider_specific_fields`, which loses the `document_index` field needed to map a span back to a chunk_id. So the citations render call goes straight to the Anthropic SDK.
- **Agglomerative clustering with cosine threshold 0.45.** Deterministic, no `min_cluster_size` parameter to fight, no UMAP non-determinism. HDBSCAN was tried and abandoned because results varied between runs at this corpus size. The 0.45 threshold was tuned by inspection on the canonical corpus and is corpus-dependent.
- **DeBERTa-v3-MNLI as a second Critic signal.** The LLM judge produces a verdict; a cross-encoder NLI model independently checks the claim against contradicting chunks, and overrides to CONTRADICTED if its score crosses 0.7. Two judges with different failure modes catch more disagreements than either alone.
- **FEVER taxonomy (SUPPORTED / CONTRADICTED / NEI).** Borrowed from the Fact Extraction and VERification line of work. Three labels are enough to drive a retry loop and rich enough to separate "we couldn't find evidence" (NEI) from "we found contradicting evidence" (CONTRADICTED).
- **Content-hashed cache keys.** `{role}:v{prompt_version}:{model}:{sha256(content)}`. Bumping `prompt_version` invalidates everything for that role; changing the model invalidates everything for that model; everything else hits cache. The canonical run hits 99% cache on a re-execution.
- **Bounded retry, max 1 round.** A `retry_round < 1` guard on `retry_targets` makes the loop provably finite. Clusters and verdicts that survive pass 1 are preserved through merge-by-id reducers.

Each of these is unpacked further in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

---

## Intentionally not in scope

- **Live web research / agentic browsing.** The corpus is pinned with SHA-256 hashes. Sources are downloaded once and cached.
- **Fine-tuning.** Off-the-shelf models throughout (sentence-transformers MiniLM, cross-encoder/nli-deberta-v3-base, frontier APIs).
- **General-purpose multi-agent framework.** Three named agents, fixed pipeline, frozen state schema. This is a fact-verification system, not an agent toolkit.
- **Resumable runs.** The graph runs with `checkpointer=None` because `OverallState._run_config` carries non-serializable runtime references (LLM client, cost tracker, trace writer) and LangGraph's SqliteSaver fails on serialization. Migrating runtime refs to LangGraph's `configurable` channel would fix it; out of scope for this version.
- **Production-scale eval.** The golden set is 10 hand-curated facts. Enough to drive a feedback loop, not enough to publish numbers from.
- **Multi-tenant / per-user cache namespacing.** The cache is process-local. No tenancy.

---

## License

MIT. See [LICENSE](LICENSE).
