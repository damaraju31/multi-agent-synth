"""Researcher agent node — extracts Claims from a single Chunk.

Production routing: this node calls cfg.client_for("simple") which in
production resolves to LiteLLMClient(gemini/gemini-2.5-flash). In mock-LLM
mode it falls back to cfg.llm_client.

Per-chunk fan-out via LangGraph Send (one invocation per chunk in parallel).
"""

from __future__ import annotations

import logging
import time
import uuid
from typing import Any

from pydantic import BaseModel, Field

from multi_agent_synth.llm.cost import BudgetExceededError
from multi_agent_synth.schemas import Chunk, Claim
from multi_agent_synth.trace.events import NodeEvent

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Internal Pydantic models for Instructor structured output
# ---------------------------------------------------------------------------

PROMPT_VERSION = 1
MAX_CLAIMS_PER_CHUNK = 5


class ClaimDraft(BaseModel):
    text: str = Field(
        description="One factual claim, self-contained, present tense, max 30 words."
    )
    entity_hints: list[str] = Field(
        default_factory=list,
        description="Entities mentioned in the claim.",
    )


class ResearcherOutput(BaseModel):
    claims: list[ClaimDraft] = Field(
        description="Up to 5 claims extracted from the chunk.",
    )


_SYSTEM_PROMPT = """\
You are an analyst extracting verifiable factual claims from a single source-document chunk \
for a downstream cross-source fact-checker. Rules:
1. One claim per item. Each claim is a single, atomic fact.
2. Claims must be supported by the chunk text only — no outside knowledge.
3. Claims should be self-contained (no "this", "they", "the above").
4. Skip opinions, predictions, marketing language, and meta-commentary.
5. Up to 5 claims per chunk. Fewer is fine if the chunk has limited factual content.\
"""


def _build_user_message(chunk: Chunk) -> str:
    return (
        f"Source format: {chunk.source_format}\n"
        f"File ID: {chunk.file_id}\n"
        f"Span: {chunk.span}\n"
        f"\nCHUNK TEXT:\n{chunk.text}\n\nExtract claims."
    )


# ---------------------------------------------------------------------------
# Node implementation
# ---------------------------------------------------------------------------


async def researcher_node(payload: dict[str, Any]) -> dict[str, Any]:
    """Per-chunk node: extract Claims via Instructor + Anthropic.

    Receives payload = {"chunk": Chunk, "config": RunConfig}.
    Returns {"claims": [list of Claim instances]} — LangGraph reducer concatenates.

    Cache key: ("researcher", prompt_v=1, model, sha256(chunk.text))
    Claims are capped at MAX_CLAIMS_PER_CHUNK (5) per chunk.
    """
    from multi_agent_synth.llm.anthropic import make_cache_key

    chunk: Chunk = payload["chunk"]
    cfg: Any = payload["config"]  # RunConfig — imported at runtime to avoid circular deps

    start_ts = time.time()
    node_name = "researcher"

    client = cfg.client_for("simple")

    cache_key = make_cache_key(
        tool="researcher",
        prompt_version=PROMPT_VERSION,
        model=client.model,
        content=chunk.text,
    )

    messages = [
        {"role": "user", "content": _build_user_message(chunk)},
    ]

    try:
        result: ResearcherOutput = await client.complete(
            messages=messages,
            response_model=ResearcherOutput,
            agent_role="researcher",
            cache_key=cache_key,
            max_tokens=4096,  # simple tier: Gemini Flash reasoning budget + visible output
            system=_SYSTEM_PROMPT,
        )
    except BudgetExceededError:
        # Budget cap is a hard halt; do NOT swallow into an empty-claims passthrough
        # or every remaining chunk in the fan-out keeps incurring cost.
        raise
    except Exception as exc:
        logger.error(
            "Researcher LLM call failed for chunk %s (file=%s): %s",
            chunk.chunk_id,
            chunk.file_id,
            exc,
        )
        # Return empty rather than crash the whole fan-in
        end_ts = time.time()
        await _write_node_event(cfg, node_name, chunk, start_ts, end_ts, claims_count=0)
        return {"claims": []}

    # Cap at MAX_CLAIMS_PER_CHUNK
    drafts = result.claims[:MAX_CLAIMS_PER_CHUNK]

    claims: list[Claim] = []
    for draft in drafts:
        claims.append(
            Claim(
                claim_id=str(uuid.uuid4()),
                text=draft.text,
                source_chunk_id=chunk.chunk_id,
                meta={
                    "extraction_model": client.model,
                    "prompt_version": PROMPT_VERSION,
                    "file_id": chunk.file_id,
                    "source_format": chunk.source_format,
                },
            )
        )

    end_ts = time.time()
    await _write_node_event(cfg, node_name, chunk, start_ts, end_ts, claims_count=len(claims))

    logger.debug(
        "researcher_node: chunk=%s → %d claims", chunk.chunk_id[:12], len(claims)
    )
    return {"claims": claims}


async def _write_node_event(
    cfg: Any,
    node_name: str,
    chunk: Chunk,
    start_ts: float,
    end_ts: float,
    claims_count: int,
) -> None:
    """Emit a NodeEvent to the trace writer if available."""
    if cfg.trace_writer is None:
        return
    event = NodeEvent(
        run_id=cfg.run_id,
        node_name=node_name,
        start_ts=start_ts,
        end_ts=end_ts,
        duration_ms=(end_ts - start_ts) * 1000,
        inputs_summary={"chunk_id": chunk.chunk_id, "file_id": chunk.file_id},
        outputs_summary={"claims_count": claims_count},
    )
    try:
        await cfg.trace_writer.write(event)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Trace write failed: %s", exc)
