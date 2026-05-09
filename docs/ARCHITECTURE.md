# Architecture

The pipeline turns a corpus of heterogeneous sources into a markdown report whose every footnote provably resolves to a real source chunk. This document walks through how that guarantee is enforced — the state shape that carries chunk_ids end-to-end, the parallelism model, the two-pass Synthesizer that exists because of an Anthropic API constraint, the dual-signal Critic, and the trade-offs that were accepted to keep the build coherent.

---

## 1. Overview

```mermaid
flowchart LR
    S0([sources]) --> I[Ingest]
    I --> R[Researcher]
    R --> RC[Reconciler]
    RC --> CR[Critic]
    CR --> G{retry needed}
    G -->|yes| R
    G -->|no| SO[Synthesizer outline]
    SO --> SR[Synthesizer render]
    SR --> V[Citation Validator]
    V --> E0([report.md])
```

Eight stages, one of them conditional. Ingest is a one-shot pre-pipeline step that produces `chunks.jsonl`. The remaining six are LangGraph nodes wired in `src/multi_agent_synth/graph.py`. The Critic emits a `retry_targets` list of clusters that came back NEI or low-confidence CONTRADICTED; if the list is non-empty and `retry_round < 1`, control routes back to a second Researcher pass with those clusters' chunks. Otherwise the graph proceeds to the Synthesizer.

---

## 2. State and reducers

`OverallState` is a single TypedDict declared in `src/multi_agent_synth/state.py`. Every node returns a partial dict; LangGraph merges those partials using a per-key reducer. Three reducer patterns appear:

| Pattern | Reducer | Used for | Why |
| --- | --- | --- | --- |
| FAN-IN | `operator.add` | `chunks`, `claims` | Each parallel `Send` returns its slice; concatenation is correct |
| SNAPSHOT | `_last_write_wins` | `sections`, `retry_targets`, `report_md` | Single producer overwrites; later partial replaces earlier |
| MERGE-BY-ID | `_merge_by_cluster_id`, `_merge_by_verdict_id` | `clusters`, `verdicts` | Retry pass overlays only the targeted IDs; everything else survives |

The merge-by-id reducers are the subtlest. On the second Researcher pass, the Critic produces fresh verdicts only for the clusters in `retry_targets`. A naive `operator.add` would duplicate; a `_last_write_wins` would erase pass-1 verdicts. `_merge_by_verdict_id` indexes by `cluster_id` and overwrites only those keys, preserving the other 339 verdicts.

`_run_config` is the awkward field: it carries the LLM client, cost tracker, and trace writer — non-serializable runtime references that every node needs. It uses `_last_write_wins` and is set by the entrypoint. Its presence is also the reason the graph runs with `checkpointer=None`; see §10.

---

## 3. Send fan-out

The Researcher is parallel-by-chunk. The graph node receives the full `chunks` list and returns a list of `Send("researcher_one", {"chunk": c})` directives — one per chunk. LangGraph schedules them concurrently, each running the per-chunk Researcher with its own slice of state, and merges results via the `operator.add` reducer on `claims`.

```mermaid
flowchart TD
    S["state.chunks (184)"] --> F["fan_out_researcher"]
    F --> R1["Send: researcher_one chunk_1"]
    F --> R2["Send: researcher_one chunk_2"]
    F --> RD["..."]
    F --> RN["Send: researcher_one chunk_184"]
    R1 --> M["merge via operator.add"]
    R2 --> M
    RD --> M
    RN --> M
    M --> O["state.claims"]
```

Concurrency is bounded by the LLM client's internal `asyncio.Semaphore` (10 for the Reconciler-merge call, 25 for the Critic-judge call; the Researcher uses the default). Two reasons for the bound: provider rate limits and DeBERTa NLI memory pressure when many Critic calls fire at once.

Each per-chunk Researcher returns `claims: list[Claim]`. Every `Claim` is constructed with its `source_chunk_id` already set — the model is asked to extract claim text and entity hints, never a chunk_id. The chunk_id is glued on by the wrapper.

---

## 4. The two-pass Synthesizer

This is the deepest design decision in the system. It exists because of one constraint:

> **The Anthropic Citations API and Instructor structured outputs cannot coexist on the same call.** Sending `tools=[...]` with `citations.enabled=true` returns HTTP 400. They are mutually exclusive.

Independently, **LiteLLM flattens per-block citations metadata** into `provider_specific_fields` when proxying Anthropic responses, which strips the `document_index` field that maps a span back to a source. So even if you wanted a single-pass solution via LiteLLM's structured output layer, you couldn't recover citation-to-chunk mapping.

The compromise: two passes, two SDKs.

```mermaid
flowchart LR
    V["verdicts.jsonl"] --> O["Outline pass"]
    O -->|"LiteLLM + Instructor<br/>response_model = ReportOutline"| OL["sections, top-K chunks each"]
    OL --> P["Render pass (per section)"]
    P -->|"raw Anthropic SDK<br/>citations.enabled = true"| PR["text + per-block citations"]
    PR --> W["wrapper: document_index → chunk_id"]
    W --> M["report.md with [^chunk_id] markers"]
```

**Outline pass.** Input: every cluster + verdict label. Output: a `ReportOutline` Pydantic model with 2–8 sections, each carrying a title, a brief, and an ordered list of cluster_ids that belong in it. `max_tokens=16384` to give frontier reasoning models headroom. Uses Instructor for retry-on-validation-error.

**Render pass.** One call per section. Input: the section's brief + the top-K=15 chunks selected from the section's clusters. Output: prose plus per-block citations metadata. The wrapper iterates the response content blocks; for each `text` block with non-empty `citations`, it reads `document_index`, looks up the corresponding chunk_id, and emits `[^chunk_id]` after the cited span. `max_tokens=8192`.

**Why two SDKs.** Outline pass uses LiteLLM because Instructor's typed-output retry loop is genuinely useful and provider-portable. Render pass goes straight to Anthropic because LiteLLM's flattening loses the metadata we need.

---

## 5. Citation contract end-to-end

The chunk_id is preserved by wrapper code at every stage. The model never types one.

```mermaid
sequenceDiagram
    participant I as Ingest
    participant R as Researcher
    participant RC as Reconciler
    participant CR as Critic
    participant SO as Synth outline
    participant SR as Synth render
    participant V as Validator
    I->>R: Chunk(chunk_id="M1::p3::seg2", text=...)
    R->>RC: Claim(text=..., source_chunk_id="M1::p3::seg2")
    RC->>CR: Cluster(canonical=..., member_chunk_ids=["M1::p3::seg2", ...])
    CR->>SO: Verdict(cluster_id=..., evidence_chunk_ids=["M1::p3::seg2", ...])
    SO->>SR: section.top_k_chunks = [Chunk(chunk_id="M1::p3::seg2"), ...]
    SR->>V: text + citations[document_index=0] → "[^M1::p3::seg2]"
    V->>V: assert "M1::p3::seg2" ∈ chunks.jsonl
```

The validator opens `report.md`, extracts every `[^xxx]` marker with a regex, and checks each one against the `chunk_id` set in `chunks.jsonl`. Any unknown marker is logged in `report.audit.json` with `unknown_count` non-zero, and the run fails. On the canonical run, `unknown_count = 0` across 104 markers.

---

## 6. Critic dual signal

The Critic produces a `Verdict` per cluster with one of three labels: SUPPORTED, CONTRADICTED, NEI. Two independent judges feed in.

**Judge 1: LLM.** Given the cluster's canonical claim and the text of the member chunks plus a small set of cross-source candidate-contradicting chunks (selected by embedding distance from the cluster centroid), the LLM produces a `VerdictDraft` with a label, a rationale (≤1500 chars), and lists of evidence and contradicting chunk_ids. Structured output via Instructor; retries on validation errors.

**Judge 2: DeBERTa-v3-MNLI.** A cross-encoder NLI model (`cross-encoder/nli-deberta-v3-base`) independently scores entailment and contradiction between the cluster claim and each candidate-contradicting chunk. If any pair crosses a contradiction probability of 0.7, the Critic overrides the LLM's label to CONTRADICTED regardless of what the LLM said.

The two judges have different failure modes: LLM judges are good at semantic nuance but susceptible to halo effects (a long well-structured chunk feels supportive even when it contradicts the claim); NLI cross-encoders are blunt but anchored to lexical-semantic entailment without narrative pressure. Disagreement between them is the actionable signal — when NLI fires, the LLM's verdict is suspect and the override is conservative.

NEI verdicts (or low-confidence CONTRADICTED ones) populate `retry_targets` for the bounded retry. On the canonical run, the LLM judge produced a small set of NEI verdicts after pass 1, the retry pulled fresh chunks for those clusters, and the post-retry verdict distribution stabilized at 339 SUPPORTED / 34 CONTRADICTED / 0 NEI.

---

## 7. Bounded retry

The retry loop is provably finite by construction. The conditional edge after the Critic fires only when both:

1. `retry_targets` is non-empty (Critic asked for retries), and
2. `retry_round < 1` (we haven't already retried).

After one retry, the second guard fails and the loop terminates. There's no path that loops a third time.

```mermaid
flowchart LR
    CR[Critic] --> G{"retry_targets and retry_round less than 1"}
    G -->|"yes"| R[Researcher with targeted chunks]
    R --> RC[Reconciler]
    RC --> CR
    G -->|"no"| SO[Synthesizer]
```

What survives the retry: clusters that didn't appear in `retry_targets` keep their pass-1 verdicts and chunks via the merge-by-id reducers. The retry only overlays the targeted clusters. On the canonical run, exactly one retry round fired.

The choice of "max 1" is deliberate. The first retry is cheap and frequently useful (a NEI usually means "we didn't surface the right chunks"). A second retry is rarely useful and adds a class of debugging headaches (which pass produced this verdict?).

---

## 8. LLM routing

Three tiers, picked per call site by tagging the call with a `tier` parameter that the router uses to select a model.

| Tier | Default model | Used by |
| --- | --- | --- |
| `simple` | `gemini-2.5-flash` | Researcher claims (Instructor structured) |
| `complex` | `gemini-2.5-flash` | Reconciler merge, Critic judge, Synthesizer outline |
| `complex_with_citations` | `claude-sonnet-4-6` | Synthesizer render call |

The split between simple and complex is mostly forward-looking; both currently default to the same model because the corpus is small enough that flash handles both reliably. The `complex_with_citations` tier is the one that has to be Anthropic — no other provider has an equivalent of the Citations API with per-block `document_index` mapping.

The hybrid SDK choice falls out of this routing: simple and complex tiers go through LiteLLM; `complex_with_citations` goes through the raw Anthropic SDK. Both tiers share a common `LLMClient` Protocol and a common `CostTracker` so callers don't see the split.

Override the per-tier model with CLI flags (`--simple-model`, `--complex-model`, `--citations-model`) or by editing `router.py`.

---

## 9. Caching and cost

Every LLM call goes through a content-hash cache before hitting the network.

**Key shape.** `{role}:v{prompt_version}:{model}:{sha256(content)}` where `content` is the canonical-JSON serialization of the messages plus the response schema. Any change in role, prompt template, model, or input invalidates only what it should.

**Backends.** Two implementations of the same `Cache` Protocol:

- **DiskCache** (default): SQLite-backed, embedded, zero ops. The `data/cache/` directory is the cache.
- **Redis** (optional): same Protocol; useful when running multiple workers against a shared cache.

Switching is one env var (`CACHE_BACKEND=redis`) and a running Redis. No caller code changes.

**Hit rates.** A cold canonical run does the full LLM work; a re-execution hits cache for ~99% of calls. The cache is invalidated by bumping prompt versions or changing models, which is the intended granularity.

**Cost accounting.** A `CostTracker` (in `src/multi_agent_synth/llm/cost.py`) maintains per-tier and total token + spend counters. Every call site does a pre-check: if `tracker.total + estimated_cost > COST_CAP_USD`, the call is refused and the run halts with a clear error. The cap exists as a runaway-bug fuse, not a budget projection.

**Observability.** Every LLM call writes one line to `data/runs/<run_id>/trace.jsonl` with the model, tier, input/output token counts, cache hit boolean, and timestamps. `trace.jsonl` is the primary debugging surface — grep by tier to inspect a single agent's behavior, or aggregate by `cache_hit` to confirm caching behaved as expected.

---

## 10. Trade-offs and known limitations

- **`checkpointer=None`.** Resumable runs are out of scope. `OverallState._run_config` carries the LLM client, cost tracker, and trace writer — non-serializable runtime objects. LangGraph's `SqliteSaver` fails to serialize them. The clean fix is migrating runtime refs into LangGraph's `configurable` channel (which is excluded from checkpointing); that refactor is on the to-do list, not done.
- **Eval N=10.** The golden set in `data/eval/golden.yaml` has 10 hand-curated facts. That's enough to drive a feedback loop while building, not enough to publish recall/precision numbers from with confidence intervals.
- **Agglomerative threshold tuned by inspection.** The 0.45 cosine threshold was chosen by reading the resulting clusters on the canonical corpus, not by grid search against a labeled cluster ground truth. It is corpus-dependent — see [CHANGING-TOPIC.md](CHANGING-TOPIC.md) for guidance on tuning.
- **NLI threshold not validated.** The 0.7 contradiction threshold for the DeBERTa override is a default that hasn't been swept against a labeled subset of cluster-claim pairs. It works in practice on this corpus; sensitivity analysis would tighten it.
- **Single Researcher prompt.** All chunk types (PDF prose, web HTML, structured log) flow through the same Researcher. A typed-source-aware prompt — different extraction strategy for a JSON event log vs. a paragraph of prose — would likely improve recall on the structured-log source. Out of scope here.
- **No streaming Synthesizer.** The render call is a single non-streaming Anthropic call per section. Streaming would let the validator run incrementally; not worth the complexity at current section sizes.
