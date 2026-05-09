# Changing the topic

The bundled corpus is the CrowdStrike 2024-07-19 outage. The pipeline code is topic-agnostic; the artifacts in `data/` and a small handful of hardcoded strings are not. This guide separates what generalizes from what has to be replaced, lists what's worth tuning, and gives an end-to-end checklist for a topic swap.

---

## What generalizes (the code)

These files are written without topic-specific assumptions. Don't touch them unless the change you want is to the architecture, not the corpus.

- **All agent definitions** in `src/multi_agent_synth/agents/`. The Researcher, Reconciler, Critic, and Synthesizer prompts use abstract task framing (extract claims from chunk, merge near-duplicate claims, judge a claim against evidence, synthesize a section). No CrowdStrike-specific phrasing.
- **Orchestration** in `src/multi_agent_synth/graph.py` and `state.py` — the LangGraph wiring, state schema, and reducers.
- **Citation engine** — the `document_blocks` construction in the Synthesizer render call, the per-block `document_index` → `chunk_id` mapping, and the post-render validator. The chunk_id format (`{source_id}::p{page}::seg{n}` for PDFs, `{source_id}::evt_{nnnn}` for log events, etc.) is general.
- **Cache layer** in `src/multi_agent_synth/cache/`. Content-hashed keys care nothing about the topic.
- **Eval harness scaffolding** in `src/multi_agent_synth/eval/`. The recall / precision / claim-coverage metrics are topic-independent. Only the golden-fact YAML is topic-specific.
- **Ingest adapters** in `src/multi_agent_synth/ingest/`. PDF, web, and JSON adapters operate on generic structure (PyMuPDF4LLM markdown blocks, trafilatura paragraphs, jsonpath-ng selectors).

---

## What's corpus-specific (must replace)

Five places. Replace all five before running a new topic end-to-end.

### 1. `data/sources/manifest.json`

Replace with the new source list. Each entry needs:
- `source_id` (e.g. `M1`, `M2`, `L1` — the prefix `M` for "main" sources, `L` for log-style structured sources is a convention, not a requirement)
- `kind` (`pdf` / `web` / `jsonlog`)
- `url` (public URL the fetcher will download from)
- `sha256` (hex digest of the fetched bytes — pinning prevents content drift)
- `notes` (free-form, human-readable)

Run `make fetch` to download; if any SHA-256 fails to match, the fetcher errors. Compute the expected hash with `shasum -a 256 <file>` after a manual download.

### 2. `data/sources/jsonlog/falcon-events.json`

Optional. Replace if your topic has structured logs (Kubernetes events, CI run logs, syslog excerpts, anything with a timestamp + structured payload). Leave roughly the same JSON-array-of-event-objects shape, since the JSON adapter selects with jsonpath.

If your topic has no structured logs, drop the JSON path entirely:
- delete the `L1` entry from `manifest.json`
- delete `data/sources/jsonlog/`
- the JSON adapter will silently produce zero chunks; nothing else needs changing

### 3. `data/eval/golden.yaml`

The golden set drives recall and precision. Write at least 10 facts for the new topic. Each entry needs:
- `id` (e.g. `g01`)
- `text` (the canonical fact, in plain prose)
- `expected_chunk_ids` (list of chunk_ids that *should* be cited when this fact appears in the report; populate after a first run by inspecting `chunks.jsonl`)

The first iteration is bootstrapped: write the facts based on reading the sources, run the pipeline once, then look at which chunk_ids actually carry the supporting text and fill in `expected_chunk_ids`. From then on it's a stable eval target.

### 4. `src/multi_agent_synth/cli.py` mock-LLM responses

Around lines 390–430, the `MockLLMClient.complete` method has hardcoded CrowdStrike-specific test responses for `--mock-llm` mode. Look for strings like "CrowdStrike released a faulty channel file update on 2024-07-19" and "Approximately 8.5 million Windows endpoints were impacted." Replace with topic-appropriate mock claims that your new sources would plausibly support.

The mock LLM only matters for `make run` (no API key). Live runs ignore it. If you don't care about the mock path, you can skip this — but `make test` exercises the mock and will produce non-sensical reports otherwise.

### 5. `src/multi_agent_synth/agents/synthesizer.py` example string

Around line 96, an example phrase ("the BSOD cascade") appears in a one-shot example inside the outline prompt. Replace with a phrase that's natural for your topic. This is a one-line edit and easy to miss; grep for `BSOD` after editing to confirm nothing else mentions it.

---

## What's tuneable (consider)

These have defaults that work on the bundled corpus and may not work on yours.

- **Agglomerative cosine threshold (default 0.45)** in `src/multi_agent_synth/agents/reconciler.py`. Too low and you'll get hundreds of nearly-identical clusters; too high and semantically distinct claims will fuse. Tune by re-running the pipeline and inspecting `clusters.jsonl` — count clusters per source and look for fused-by-mistake or duplicated-by-mistake cases. A reasonable initial sweep is 0.35 / 0.45 / 0.55.
- **NLI contradiction threshold (default 0.7)** in `src/multi_agent_synth/nli/`. Lower it to make the Critic more sensitive to contradictions; raise it to suppress false positives. If your topic doesn't have many real contradictions, this matters less.
- **Synthesizer outline section bounds (default 2–8)** in `src/multi_agent_synth/agents/synthesizer.py`. A topic with very few clusters may want a tighter range (2–4); a sprawling topic may want 4–10.
- **Synthesizer top-K chunks per section (default 15)** in the same file. Higher K gives the renderer more material to cite from at the cost of latency and token usage; lower K speeds things up but may starve the renderer of evidence.

---

## What stays the same (don't touch)

- The agent prompts in `src/multi_agent_synth/agents/*.py` (other than the one example string in §5 above). They're written without topic assumptions.
- The `OverallState` TypedDict and reducers in `state.py`.
- The citation contract logic — the `document_blocks` construction in the Synthesizer render and the post-render validator. Touching these breaks the structural-citation guarantee.
- The LLM client architecture (`src/multi_agent_synth/llm/`). The hybrid LiteLLM + raw Anthropic split is forced by the Citations-API-vs-Instructor mutual exclusivity, not by topic.

---

## End-to-end checklist for a topic swap

- [ ] New `data/sources/manifest.json` with public URLs and SHA-256 hashes
- [ ] (Optional) new `data/sources/jsonlog/<name>.json` for structured-log sources, or delete the `L1` entry from the manifest
- [ ] New `data/eval/golden.yaml` with 10+ facts
- [ ] Updated mock-LLM fixtures in `src/multi_agent_synth/cli.py` (lines ~390–430)
- [ ] Updated example string in `src/multi_agent_synth/agents/synthesizer.py` (~line 96)
- [ ] `make fetch` succeeds and all SHA-256 checks pass
- [ ] `make run-live` produces `data/runs/<run_id>/report.md` without validator errors
- [ ] Eyeball `report.md` for sanity — sections coherent, footnotes resolve to relevant chunks
- [ ] First pass at `expected_chunk_ids` in `golden.yaml` based on the run output
- [ ] `make eval RUN=<run_id>` produces a baseline; iterate
- [ ] Tune agglomerative threshold if `clusters.jsonl` count looks off (too few — lower threshold; too many duplicates — raise it)
