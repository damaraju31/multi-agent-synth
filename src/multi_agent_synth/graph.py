"""LangGraph pipeline wiring for multi-agent-synth.

IMPORTANT: Every graph.ainvoke / graph.invoke call MUST pass recursion_limit=500
in the config dict. The default of 25 will crash on the 13th chunk after Send fan-out.

Example:
    await graph.ainvoke(state, config={"recursion_limit": 500, "configurable": {...}})
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from langgraph.graph import END, StateGraph
from langgraph.types import Send

from multi_agent_synth.agents.reconciler import reconciler_node
from multi_agent_synth.agents.researcher import researcher_node
from multi_agent_synth.cache.protocol import Cache
from multi_agent_synth.llm.client import LLMClient
from multi_agent_synth.llm.cost import CostTracker
from multi_agent_synth.schemas import Chunk
from multi_agent_synth.state import OverallState
from multi_agent_synth.trace.jsonl_writer import JsonlTraceWriter

# Deferred imports for Block E nodes (avoid circular at module level)
# critic_node imported in build_graph to avoid circular deps at module load time.

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# RunConfig — runtime config carried alongside state
#
# Trade-off: RunConfig holds non-serializable
# references (LLMClient, CostTracker, TraceWriter, asyncio primitives). It is
# threaded through the graph two ways:
#   1. Send payloads for fan-out targets (researcher_node receives it via
#      payload["config"]).
#   2. state["_run_config"] for fan-in / state-based nodes (reconciler,
#      critic, synthesizer*, citation_validator) that don't receive a Send
#      payload.
# Method (2) blocks SqliteSaver / AsyncSqliteSaver checkpointing because
# msgpack serialization of state would fail on the non-serializable refs.
# build_graph() compiles with checkpointer=None for this reason.
# A clean fix is a process-global registry keyed by run_id, or migrating
# runtime refs to LangGraph's `configurable` channel; resumable runs are
# out of scope for this reference implementation.
# ---------------------------------------------------------------------------


@dataclass
class RunConfig:
    """Runtime configuration threaded through every agent node.

    Carries non-serializable refs (LLMClient, CostTracker, TraceWriter, Cache).
    Passed via Send payload to researcher_node; via state["_run_config"] to
    fan-in / state-based nodes. See module-level note above for the trade-off.

    stop_after: If set, nodes beyond this name return immediately (passthrough).
                Valid values: "ingest" | "researcher" | "reconciler" | "critic" | "synthesizer".
                Implementation: each later node checks cfg.stop_after and returns {} if set.

    Three-tier model routing:
    llm_simple:                 Gemini Flash via LiteLLM (Researcher, Reconciler-merge).
    llm_complex:                Gemini 3.1 Pro via LiteLLM (Critic, Synthesizer outline).
    llm_complex_with_citations: Anthropic Sonnet via raw SDK (Synthesizer render — Citations API).

    All three default to None; when None, client_for() falls back to llm_client, which
    keeps the mock-LLM path and existing tests working without changes.
    """

    run_id: str
    cost_tracker: CostTracker
    trace_writer: JsonlTraceWriter | None
    cache: Cache | None
    llm_client: LLMClient
    checkpointer: Any  # MemorySaver or AsyncSqliteSaver
    stop_after: str | None = None
    settings: Any = field(default=None)  # Settings object — optional
    llm_simple: LLMClient | None = None                  # Gemini Flash (Researcher, Reconciler-merge)
    llm_complex: LLMClient | None = None                 # Gemini Pro (Critic, Synthesizer outline)
    llm_complex_with_citations: LLMClient | None = None  # Anthropic Sonnet (Synthesizer render)

    def client_for(self, tier: Literal["simple", "complex", "complex_with_citations"]) -> LLMClient:
        """Return the LLM client for the given task tier.

        Falls back to llm_client if a tier-specific client was not configured
        (e.g. mock-LLM mode where one mock satisfies all tiers).
        """
        if tier == "simple" and self.llm_simple is not None:
            return self.llm_simple
        if tier == "complex" and self.llm_complex is not None:
            return self.llm_complex
        if tier == "complex_with_citations" and self.llm_complex_with_citations is not None:
            return self.llm_complex_with_citations
        return self.llm_client


# ---------------------------------------------------------------------------
# Passthrough nodes for blocks D–G (wired now, implemented later)
# ---------------------------------------------------------------------------

_STOP_ORDER = [
    "ingest",
    "researcher",
    "reconciler",
    "critic",
    "synthesizer",        # maps to synthesizer_outline + synthesizer_render
    "synthesizer_outline",
    "synthesizer_render",
    "citation_validator",
]


def _should_stop_at(cfg: RunConfig | None, current_node: str) -> bool:
    """Return True if stop_after means we should skip current_node."""
    if cfg is None or cfg.stop_after is None:
        return False
    try:
        stop_idx = _STOP_ORDER.index(cfg.stop_after)
        current_idx = _STOP_ORDER.index(current_node)
        return current_idx > stop_idx
    except ValueError:
        return False


pass  # passthrough stubs replaced by real nodes in build_graph below


# ---------------------------------------------------------------------------
# Bounded retry node — Block E
# ---------------------------------------------------------------------------


async def bounded_retry_node(state: OverallState) -> dict[str, Any]:
    """Re-extract claims for chunks under contradicted clusters. One round only.

    Inline re-extraction — bounded by retry_round counter (not LangGraph Send fan-out
    subtleties). After one round, _route_after_critic returns 'synthesizer' regardless
    of retry_targets.
    """
    cfg: RunConfig | None = state.get("_run_config")  # type: ignore[arg-type]
    retry_round: int = state.get("retry_round", 0)
    retry_targets: list[str] = state.get("retry_targets", [])

    if not retry_targets or retry_round >= 1:
        # Nothing to retry, OR already retried once — skip.
        return {"retry_round": retry_round}

    # Resolve retry_targets (cluster_ids) → set of chunk_ids to re-extract
    target_chunk_ids: set[str] = set()
    for cluster in state.get("clusters", []):
        if cluster.cluster_id in retry_targets:
            for ref in cluster.supporting_chunks:
                target_chunk_ids.add(ref.chunk_id)

    if not target_chunk_ids:
        logger.info("bounded_retry_node: no chunk_ids resolved from retry_targets — skipping")
        return {"retry_round": retry_round + 1, "retry_targets": []}

    chunk_index = {c.chunk_id: c for c in state.get("chunks", [])}
    chunks_to_retry = [chunk_index[cid] for cid in target_chunk_ids if cid in chunk_index]

    logger.info(
        "bounded_retry_node: retrying %d chunks for %d contradicted clusters (round %d)",
        len(chunks_to_retry),
        len(retry_targets),
        retry_round,
    )

    # Re-run Researcher inline on the targeted chunks.
    # new_claims append via operator.add reducer — they provide additional
    # evidence in the next Reconciler + Critic pass.
    new_claims = []
    for chunk in chunks_to_retry:
        result = await researcher_node({"chunk": chunk, "config": cfg})
        new_claims.extend(result.get("claims", []))

    return {
        "claims": new_claims,      # operator.add reducer concatenates
        "retry_round": retry_round + 1,
        "retry_targets": [],       # clear so next critic pass starts clean
    }


# ---------------------------------------------------------------------------
# Conditional edge: critic → bounded_retry OR synthesizer
# ---------------------------------------------------------------------------


def _route_after_critic(state: OverallState) -> str:
    """Return 'bounded_retry' if there are contradicted clusters and we have not
    yet retried. Return 'synthesizer' otherwise.

    Bounded by retry_round: after one retry round, always route to synthesizer.
    """
    retry_targets: list[str] = state.get("retry_targets", [])
    retry_round: int = state.get("retry_round", 0)
    if retry_targets and retry_round < 1:
        logger.info(
            "_route_after_critic: routing to bounded_retry (%d targets, round %d)",
            len(retry_targets),
            retry_round,
        )
        return "bounded_retry"
    return "synthesizer"


# ---------------------------------------------------------------------------
# Ingest node — reads chunks.jsonl written by Block B
# ---------------------------------------------------------------------------


def ingest_node(state: OverallState) -> dict[str, Any]:
    """Load Chunk objects from <runs_dir>/<run_id>/chunks.jsonl into state.

    Expects state["run_id"] and state["_chunks_path"] (optional override).
    Reads runs_dir from RunConfig.settings if present, else falls back to
    the canonical "data/runs" relative path (CWD-dependent).
    """
    run_id = state.get("run_id", "")
    chunks_path_override = state.get("_chunks_path")
    cfg: RunConfig | None = state.get("_run_config")  # type: ignore[arg-type]

    if chunks_path_override:
        chunks_path = Path(chunks_path_override)
    elif cfg is not None and cfg.settings is not None:
        chunks_path = Path(cfg.settings.runs_dir) / run_id / "chunks.jsonl"
    else:
        chunks_path = Path("data/runs") / run_id / "chunks.jsonl"

    if not chunks_path.exists():
        logger.error("Chunks file not found: %s", chunks_path)
        return {"chunks": []}

    chunks: list[Chunk] = []
    with chunks_path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                chunks.append(Chunk.model_validate(json.loads(line)))
            except Exception as exc:
                logger.warning("Failed to parse chunk line: %s — %s", line[:80], exc)

    logger.info("ingest_node: loaded %d chunks from %s", len(chunks), chunks_path)
    return {"chunks": chunks}


# ---------------------------------------------------------------------------
# Fan-out conditional edge
# ---------------------------------------------------------------------------


def _fan_out_chunks_to_researcher(state: OverallState) -> list[Send]:
    """Return one Send per chunk, threading the RunConfig via payload.

    The RunConfig is stored in state["_run_config"] (private field, not typed
    in OverallState — LangGraph passes unknown keys through).
    """
    cfg: RunConfig | None = state.get("_run_config")  # type: ignore[arg-type]
    chunks: list[Chunk] = state.get("chunks", [])

    if not chunks:
        logger.warning("_fan_out_chunks_to_researcher: no chunks in state, skipping researcher.")
        return [Send("reconciler", {})]

    return [Send("researcher", {"chunk": chunk, "config": cfg}) for chunk in chunks]


# ---------------------------------------------------------------------------
# Graph builder
# ---------------------------------------------------------------------------


def build_graph(cfg: RunConfig) -> Any:
    """Construct and return the compiled LangGraph pipeline.

    Wires (Block F):
        ingest → [Send per chunk] → researcher (fan-in) → reconciler → critic
               ↓ (conditional)
               bounded_retry → reconciler → critic  [at most 1 round]
               ↓
               synthesizer_outline → synthesizer_render → citation_validator → END

    The cycle critic → bounded_retry → reconciler → critic is bounded by
    retry_round: after one round, _route_after_critic routes to synthesizer_outline.

    IMPORTANT: caller must pass recursion_limit=500 to every ainvoke/invoke call.

    Checkpointing note: RunConfig contains non-msgpack-serializable objects so we
    compile WITHOUT a checkpointer. Block G will add SqliteSaver for resumable runs.
    """
    from multi_agent_synth.agents.citation_validator import citation_validator_node
    from multi_agent_synth.agents.critic import critic_node
    from multi_agent_synth.agents.synthesizer import (
        synthesizer_outline_node,
        synthesizer_render_node,
    )

    g: StateGraph = StateGraph(OverallState)

    g.add_node("ingest", ingest_node)  # type: ignore[arg-type]  # LangGraph 1.x node typing is loose
    g.add_node("researcher", researcher_node)  # type: ignore[arg-type]
    g.add_node("reconciler", reconciler_node)
    g.add_node("critic", critic_node)
    g.add_node("bounded_retry", bounded_retry_node)
    g.add_node("synthesizer_outline", synthesizer_outline_node)
    g.add_node("synthesizer_render", synthesizer_render_node)
    g.add_node("citation_validator", citation_validator_node)

    g.set_entry_point("ingest")
    g.add_conditional_edges("ingest", _fan_out_chunks_to_researcher)
    g.add_edge("researcher", "reconciler")
    g.add_edge("reconciler", "critic")

    # Conditional edge: critic → bounded_retry (if contradictions + round 0)
    #                         OR → synthesizer_outline (if no contradictions or round ≥ 1)
    g.add_conditional_edges(
        "critic",
        _route_after_critic,
        {
            "bounded_retry": "bounded_retry",
            "synthesizer": "synthesizer_outline",
        },
    )

    # bounded_retry → reconciler → critic (the bounded cycle)
    # Retry new claims flow back through reconciler so they get clustered.
    # The reconciler deduplication (already-clustered claim_ids skipped) keeps this idempotent.
    g.add_edge("bounded_retry", "reconciler")

    # Two-node synthesizer sequence: outline → render
    g.add_edge("synthesizer_outline", "synthesizer_render")
    g.add_edge("synthesizer_render", "citation_validator")
    g.add_edge("citation_validator", END)

    # Compile without checkpointer: RunConfig references (LLMClient, CostTracker,
    # TraceWriter) are not msgpack-serializable. For Block G resumable runs,
    # strip non-serializable fields from state and re-enable SqliteSaver.
    return g.compile()
