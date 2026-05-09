"""Synthesizer agent nodes — outline-first, two-pass citation workaround.

Two-pass design (mandatory):
  Pass 1 — synthesizer_outline_node:
    cfg.client_for("complex") → LiteLLMClient(gemini/gemini-2.5-pro) in production.
    Instructor + response_model=ReportOutline, no Citations.
    Produces section list with cluster assignments.

  Pass 2 — synthesizer_render_node:
    cfg.client_for("complex_with_citations") → AnthropicClient(claude-sonnet-4-6).
    Native Anthropic SDK (NOT via LiteLLM — LiteLLM /chat/completions flattens
    per-block citations metadata into provider_specific_fields, breaking the
    Synthesizer's parsing loop). Citations API enabled per document block.
    NO output_config.format (mutually exclusive with citations — raises 400).
    One concurrent task per section via asyncio.TaskGroup; except* unwraps
    BudgetExceededError so cli.py's handler matches by type.

Rationale: Anthropic Citations API + output_config.format are mutually exclusive
(verified 2026-05-08; see docs/research/verification-2026-05-08-B.md §D3).
LiteLLM Citations flattening verified in litellm-eval-2026-05-08.md §A1.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from multi_agent_synth.llm.cost import BudgetExceededError
from multi_agent_synth.schemas import Chunk, ClusteredClaim, SectionRender, Verdict
from multi_agent_synth.state import OverallState
from multi_agent_synth.trace.events import NodeEvent

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants — no magic strings
# ---------------------------------------------------------------------------

_OUTLINE_PROMPT_VERSION = "v1"
_RENDER_PROMPT_VERSION = "v1"
_OUTLINE_ROLE = "synthesizer_outline"
_RENDER_ROLE = "synthesizer_render"
_MAX_SECTIONS = 8
_MIN_SECTIONS = 2

# Cap document_blocks per render section by relevance to narrative_intent.
# 15 chosen as a balance between citation diversity (sections cite a spread of
# sources) and Anthropic input-token cost. Sections with <=15 supporting chunks
# bypass the ranking step entirely.
_RENDER_MAX_CHUNKS_PER_SECTION = 15


# ---------------------------------------------------------------------------
# Pydantic models for outline (Pass 1)
# ---------------------------------------------------------------------------


class OutlineSection(BaseModel):
    section_id: str
    heading: str = Field(description="Markdown H2-level heading, no leading '#'.")
    cluster_ids: list[str] = Field(description="Cluster IDs whose verdict drives this section's content.")
    narrative_intent: str = Field(description="One-sentence editorial direction for the section render pass.")


class ReportOutline(BaseModel):
    sections: list[OutlineSection] = Field(min_length=_MIN_SECTIONS, max_length=_MAX_SECTIONS)


# ---------------------------------------------------------------------------
# System prompt for outline
# ---------------------------------------------------------------------------

_OUTLINE_SYSTEM_PROMPT = """\
You are a technical-report editor. Given a set of fact-cluster verdicts \
(SUPPORTED / CONTRADICTED / NEI), produce a 2–8 section outline. The final \
report covers a single technical incident; structure it for a software engineer \
reading the post-mortem.

Rules:
- Group SUPPORTED clusters by topical coherence (timeline, root cause, impact, \
remediation, etc).
- Reserve CONTRADICTED clusters for a dedicated "Disputed Claims" section. \
Do NOT distribute them across other sections.
- NEI clusters: include only if a section needs them; otherwise drop. \
Do not invent sections to make NEI fit.
- Section count: 2–6 thematic sections + the mandatory Disputed Claims section \
if any cluster is CONTRADICTED.
- narrative_intent must be a directive ("describe the timeline of channel-file \
delivery and the BSOD cascade"), not a list of facts.
- section_id must be a short slug (e.g. "timeline", "root_cause", "impact").\
"""


# ---------------------------------------------------------------------------
# Cache key helpers
# ---------------------------------------------------------------------------


def _outline_cache_key(model: str, verdict_summary: list[dict]) -> str:
    content_hash = hashlib.sha256(
        json.dumps(verdict_summary, sort_keys=True).encode("utf-8")
    ).hexdigest()
    return f"synthesizer_outline:{_OUTLINE_PROMPT_VERSION}:{model}:{content_hash}"


def _render_cache_key(model: str, section_id: str, cluster_ids: list[str]) -> str:
    payload = f"{section_id}|{'|'.join(sorted(cluster_ids))}"
    content_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return f"synthesizer_render:{_RENDER_PROMPT_VERSION}:{model}:{content_hash}"


# ---------------------------------------------------------------------------
# Pass 1 — outline node
# ---------------------------------------------------------------------------


async def synthesizer_outline_node(state: OverallState) -> dict[str, Any]:
    """Generate a structured report outline from Verdicts.

    Pass 1: structured JSON output (section headings + cluster assignments).
    Uses Instructor in TOOLS mode — no Citations API.
    """
    cfg: Any = state.get("_run_config")

    from multi_agent_synth.graph import _should_stop_at

    if _should_stop_at(cfg, "synthesizer"):
        logger.info(
            "synthesizer_outline_node: stop_after=%s — skipping",
            getattr(cfg, "stop_after", None),
        )
        return {}

    clusters: list[ClusteredClaim] = list(state.get("clusters", []))
    verdicts: list[Verdict] = list(state.get("verdicts", []))

    start_ts = time.time()

    if not verdicts:
        logger.warning("synthesizer_outline_node: no verdicts — returning empty outline")
        empty_outline = ReportOutline(
            sections=[
                OutlineSection(
                    section_id="summary",
                    heading="Summary",
                    cluster_ids=[],
                    narrative_intent="Summarise the available findings.",
                )
            ]
        )
        return {"_outline": empty_outline}

    # Build verdict summary for the prompt + cache key
    cluster_index: dict[str, ClusteredClaim] = {c.cluster_id: c for c in clusters}

    verdict_summary: list[dict] = []
    for v in verdicts:
        cluster = cluster_index.get(v.cluster_id)
        canonical = cluster.canonical_text if cluster else ""
        verdict_summary.append(
            {
                "cluster_id": v.cluster_id,
                "label": v.label,
                "claim": canonical[:200],
            }
        )

    verdict_lines = "\n".join(
        f"- cluster_id={row['cluster_id']} | label={row['label']} | claim=\"{row['claim']}\""
        for row in verdict_summary
    )

    user_content = f"Verdicts:\n{verdict_lines}\n\nGenerate the outline."
    messages = [{"role": "user", "content": user_content}]

    client = cfg.client_for("complex")
    cache_key = _outline_cache_key(client.model, verdict_summary)

    try:
        outline: ReportOutline = await client.complete(
            messages=messages,
            response_model=ReportOutline,
            agent_role=_OUTLINE_ROLE,
            cache_key=cache_key,
            # 16384: Gemini Flash on the complex tier consumes ~half its
            # token budget on internal reasoning before emitting the outline
            # JSON. Verification showed 8192 truncated mid-JSON →
            # Instructor exhausted retries → fallback fired and produced a
            # 2-section default outline instead of the model's intended ~7.
            # Cost impact of the bump is negligible (1 outline call per run).
            max_tokens=16384,
            system=_OUTLINE_SYSTEM_PROMPT,
        )
    except Exception as exc:
        logger.warning(
            "synthesizer_outline_node: LLM outline failed (%s) — using fallback", exc
        )
        # Fallback: one section per non-CONTRADICTED cluster + a Disputed section if needed
        thematic_ids = [v.cluster_id for v in verdicts if v.label != "CONTRADICTED"]
        disputed_ids = [v.cluster_id for v in verdicts if v.label == "CONTRADICTED"]
        sections = []
        if thematic_ids:
            sections.append(
                OutlineSection(
                    section_id="findings",
                    heading="Findings",
                    cluster_ids=thematic_ids,
                    narrative_intent="Summarise supported findings from the source corpus.",
                )
            )
        if disputed_ids:
            sections.append(
                OutlineSection(
                    section_id="disputed",
                    heading="Disputed Claims",
                    cluster_ids=disputed_ids,
                    narrative_intent="Present the contradicted claims and their conflicting sources.",
                )
            )
        if not sections:
            sections.append(
                OutlineSection(
                    section_id="summary",
                    heading="Summary",
                    cluster_ids=[],
                    narrative_intent="Summarise available information.",
                )
            )
        outline = ReportOutline(sections=sections)

    end_ts = time.time()

    logger.info(
        "synthesizer_outline_node: produced %d sections in %.1fs",
        len(outline.sections),
        end_ts - start_ts,
    )

    await _write_node_event(
        cfg=cfg,
        node_name=_OUTLINE_ROLE,
        start_ts=start_ts,
        end_ts=end_ts,
        inputs_summary={"n_verdicts": len(verdicts)},
        outputs_summary={"n_sections": len(outline.sections)},
    )

    return {"_outline": outline}


# ---------------------------------------------------------------------------
# Pass 2 — render node
# ---------------------------------------------------------------------------


def _select_top_k_chunks(
    narrative_intent: str,
    chunks: list[Chunk],
    k: int,
) -> list[Chunk]:
    """Return the k chunks most semantically relevant to narrative_intent.

    Uses the same SentenceTransformer singleton as the Reconciler — model
    weights are loaded lazily once per process. Cosine similarity over
    L2-normalized MiniLM-L6 embeddings (384-dim).

    Falls back to the original list (truncated to k) if the embedding
    model is unavailable for any reason — degraded behavior preferred over
    a crash on a non-LLM ranking step.
    """
    if len(chunks) <= k:
        return chunks
    try:
        # Import here to avoid a circular dependency at module load.
        from multi_agent_synth.agents.reconciler import _get_embedding_model

        model = _get_embedding_model()
        intent_emb = model.encode(
            [narrative_intent],
            batch_size=1,
            normalize_embeddings=True,
            show_progress_bar=False,
        )[0]
        chunk_embs = model.encode(
            [c.text for c in chunks],
            batch_size=64,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        # Cosine similarity = dot product on L2-normalized vectors.
        scores = chunk_embs @ intent_emb
        top_indices = scores.argsort()[::-1][:k]
        return [chunks[int(i)] for i in top_indices]
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "_select_top_k_chunks: relevance ranking failed (%s); "
            "falling back to first %d chunks",
            exc,
            k,
        )
        return chunks[:k]


async def _render_section(
    section: OutlineSection,
    cluster_index: dict[str, ClusteredClaim],
    verdict_index: dict[str, Verdict],
    chunk_index: dict[str, Chunk],
    cfg: Any,
) -> SectionRender:
    """Render a single section via Anthropic Citations API (no structured output)."""
    relevant_clusters = [
        cluster_index[cid] for cid in section.cluster_ids if cid in cluster_index
    ]

    # Collect supporting chunks for the clusters in this section
    seen_chunk_ids: set[str] = set()
    relevant_chunks: list[Chunk] = []
    for cluster in relevant_clusters:
        for ref in cluster.supporting_chunks:
            if ref.chunk_id not in seen_chunk_ids:
                seen_chunk_ids.add(ref.chunk_id)
                chunk = chunk_index.get(ref.chunk_id)
                if chunk is not None:
                    relevant_chunks.append(chunk)

    # Cap supporting chunks at the top-K most relevant to this section's
    # narrative_intent. Anthropic charges $3/MTok for input; sections with many
    # SUPPORTED clusters were sending >40 doc blocks per call. Top-K (15) keeps
    # citation diversity while bounding the cost-per-section.
    if len(relevant_chunks) > _RENDER_MAX_CHUNKS_PER_SECTION:
        relevant_chunks = _select_top_k_chunks(
            section.narrative_intent,
            relevant_chunks,
            _RENDER_MAX_CHUNKS_PER_SECTION,
        )

    if not relevant_chunks:
        logger.warning(
            "_render_section: section %s has no supporting chunks — producing stub",
            section.section_id,
        )
        return SectionRender(
            section_id=section.section_id,
            heading=section.heading,
            body_md="*No supporting evidence found for this section.*",
            cited_chunk_ids=[],
        )

    # Build document blocks with citations enabled (title = chunk_id for extraction)
    document_blocks = [
        {
            "type": "document",
            "source": {
                "type": "text",
                "media_type": "text/plain",
                "data": chunk.text,
            },
            "title": chunk.chunk_id,  # used by synthesizer to map citations back to chunk_id
            "context": f"Source: {chunk.file_id} ({chunk.source_format})",
            "citations": {"enabled": True},
        }
        for chunk in relevant_chunks
    ]

    # Canonical claims summary
    claims_block = "\n".join(
        f"  [{c.cluster_id}] {c.canonical_text}" for c in relevant_clusters
    )

    user_text = (
        f"Section heading: {section.heading}\n"
        f"Editorial direction: {section.narrative_intent}\n"
        f"Canonical claims to cover (cluster_ids: text):\n{claims_block}\n\n"
        "Write the section body in markdown. After every factual sentence, place a "
        "footnote marker of the form [^chunk_id] that cites the specific chunk supporting "
        "that fact. Use only chunk_ids that match the document titles I gave you. "
        "If a claim cannot be supported from the provided documents, omit it. "
        "Do not invent citations."
    )

    render_client = cfg.client_for("complex_with_citations")
    cache_key = _render_cache_key(render_client.model, section.section_id, section.cluster_ids)

    response = await render_client.complete_with_citations(
        document_blocks=document_blocks,
        user_text=user_text,
        agent_role=_RENDER_ROLE,
        cache_key=cache_key,
        # 8192 to match other complex-tier calls. The previous 1024 limit
        # caused Sonnet to truncate citation tokens mid-marker (we observed
        # `[^M8::` and `[^M6::seg22` malformed markers in an earlier verification run).
        # Cost impact is negligible: 3-7 render calls per run.
        max_tokens=8192,
    )

    # Extract body_md and cited_chunk_ids from response content blocks
    body_md = ""
    cited_chunk_ids: set[str] = set()

    for block in response.content:
        if getattr(block, "type", "") == "text":
            body_md += getattr(block, "text", "")
            for citation in getattr(block, "citations", None) or []:
                doc_idx = getattr(citation, "document_index", None)
                if doc_idx is not None and 0 <= doc_idx < len(document_blocks):
                    # title was set to chunk_id
                    cited_chunk_ids.add(document_blocks[doc_idx]["title"])

    # Also extract any [^chunk_id] markers that appear inline in body_md
    # (model may embed them without Anthropic's structured citation mechanism)
    import re

    inline_markers = set(re.findall(r"\[\^([^\]]+?)\]", body_md))
    valid_chunk_ids = {chunk.chunk_id for chunk in relevant_chunks}
    cited_chunk_ids.update(inline_markers & valid_chunk_ids)

    return SectionRender(
        section_id=section.section_id,
        heading=section.heading,
        body_md=body_md,
        cited_chunk_ids=sorted(cited_chunk_ids),
    )


def _build_disputed_section(
    contradicted_clusters: list[ClusteredClaim],
    verdicts: list[Verdict],
) -> SectionRender:
    """Build the Disputed Claims section programmatically — no LLM call.

    Deterministic, free, trivially cited. Each item lists its evidence and
    contradicting chunk_ids as footnote markers.
    """
    verdict_index: dict[str, Verdict] = {v.cluster_id: v for v in verdicts}

    body_lines: list[str] = []
    all_cited: list[str] = []

    for cluster in contradicted_clusters:
        verdict = verdict_index.get(cluster.cluster_id)
        if not verdict:
            continue
        ev_chunks = sorted(set(verdict.evidence_chunk_ids + verdict.contradicting_chunk_ids))
        footnotes = " ".join(f"[^{cid}]" for cid in ev_chunks)
        body_lines.append(f"- **{cluster.canonical_text}**")
        body_lines.append(f"  Rationale: {verdict.rationale}")
        if footnotes:
            body_lines.append(f"  Sources: {footnotes}")
        body_lines.append("")
        all_cited.extend(ev_chunks)

    if not body_lines:
        body_md = "*No disputed claims.*"
    else:
        body_md = "\n".join(body_lines)

    return SectionRender(
        section_id="disputed",
        heading="Disputed Claims",
        body_md=body_md,
        cited_chunk_ids=sorted(set(all_cited)),
    )


async def synthesizer_render_node(state: OverallState) -> dict[str, Any]:
    """Render each section with inline [^chunk_id] footnote markers.

    Pass 2: calls Anthropic Citations API (no structured output in this call).
    Receives section outline + supporting chunks; emits SectionRender per section.
    Concurrent via asyncio.TaskGroup.
    """
    cfg: Any = state.get("_run_config")

    from multi_agent_synth.graph import _should_stop_at

    if _should_stop_at(cfg, "synthesizer"):
        logger.info(
            "synthesizer_render_node: stop_after=%s — skipping",
            getattr(cfg, "stop_after", None),
        )
        return {}

    outline: ReportOutline | None = state.get("_outline")  # type: ignore[assignment]
    clusters: list[ClusteredClaim] = list(state.get("clusters", []))
    verdicts: list[Verdict] = list(state.get("verdicts", []))
    chunks: list[Chunk] = list(state.get("chunks", []))
    run_id: str = state.get("run_id", "unknown")

    start_ts = time.time()

    if outline is None:
        logger.warning("synthesizer_render_node: no outline in state — producing stub report")
        stub = SectionRender(
            section_id="summary",
            heading="Summary",
            body_md="*No outline available — pipeline may have been interrupted.*",
            cited_chunk_ids=[],
        )
        stub_md = "## Summary\n\n*No outline available.*\n"
        return {"sections": [stub], "report_md": stub_md}

    cluster_index: dict[str, ClusteredClaim] = {c.cluster_id: c for c in clusters}
    verdict_index: dict[str, Verdict] = {v.cluster_id: v for v in verdicts}
    chunk_index: dict[str, Chunk] = {c.chunk_id: c for c in chunks}

    # Determine which clusters are CONTRADICTED
    contradicted_clusters: list[ClusteredClaim] = [
        cluster_index[v.cluster_id]
        for v in verdicts
        if v.label == "CONTRADICTED" and v.cluster_id in cluster_index
    ]

    # Determine which sections in the outline explicitly cover disputed clusters
    # so we know if we need to append a programmatic Disputed section.
    outline_covered_cluster_ids: set[str] = set()
    for section in outline.sections:
        outline_covered_cluster_ids.update(section.cluster_ids)

    uncovered_contradicted = [
        c for c in contradicted_clusters if c.cluster_id not in outline_covered_cluster_ids
    ]

    # Render thematic sections concurrently
    sections_to_render = [
        s for s in outline.sections if s.section_id != "disputed"
    ]

    rendered_sections: list[SectionRender] = [None] * len(sections_to_render)  # type: ignore[list-item]

    # TaskGroup wraps any raised exception in ExceptionGroup (Py 3.11+).
    # Use except* to unwrap BudgetExceededError so it propagates with its
    # original type — see matching pattern in critic.py / reconciler.py.
    try:
        async with asyncio.TaskGroup() as tg:
            task_map: dict[asyncio.Task, int] = {}
            for idx, section in enumerate(sections_to_render):
                task = tg.create_task(
                    _render_section(
                        section=section,
                        cluster_index=cluster_index,
                        verdict_index=verdict_index,
                        chunk_index=chunk_index,
                        cfg=cfg,
                    )
                )
                task_map[task] = idx
    except* BudgetExceededError as eg:
        raise eg.exceptions[0] from None

    for task, idx in task_map.items():
        rendered_sections[idx] = task.result()

    # Add the Disputed Claims section from the outline (if any outline section covers it)
    outline_disputed_section = next(
        (s for s in outline.sections if s.section_id == "disputed"), None
    )
    if outline_disputed_section is not None:
        # The outline explicitly included a disputed section; render it normally
        disputed_rendered = await _render_section(
            section=outline_disputed_section,
            cluster_index=cluster_index,
            verdict_index=verdict_index,
            chunk_index=chunk_index,
            cfg=cfg,
        )
        rendered_sections.append(disputed_rendered)

    # Append programmatic Disputed section for any CONTRADICTED clusters NOT covered
    if uncovered_contradicted:
        programmatic_disputed = _build_disputed_section(uncovered_contradicted, verdicts)
        rendered_sections.append(programmatic_disputed)
    elif contradicted_clusters and not outline_disputed_section:
        # All contradicted clusters were assigned to the outline, but no disputed
        # section exists → build it programmatically from all contradicted clusters
        programmatic_disputed = _build_disputed_section(contradicted_clusters, verdicts)
        rendered_sections.append(programmatic_disputed)

    # Final assembly: sort sections so Disputed always comes last
    final_sections = [s for s in rendered_sections if s.section_id != "disputed"]
    disputed_sections = [s for s in rendered_sections if s.section_id == "disputed"]
    ordered_sections = final_sections + disputed_sections

    # Collect all cited chunk_ids across all sections
    all_cited_ids: set[str] = set()
    for rendered in ordered_sections:
        all_cited_ids.update(rendered.cited_chunk_ids)

    # Build section markdown blocks
    section_parts: list[str] = []
    for rendered in ordered_sections:
        section_parts.append(f"## {rendered.heading}\n\n{rendered.body_md}")

    # Build footnote bibliography
    bibliography_lines: list[str] = ["## References", ""]
    for cid in sorted(all_cited_ids):
        chunk = chunk_index.get(cid)
        if chunk:
            preview = chunk.text[:120].strip().replace("\n", " ")
            bibliography_lines.append(
                f"[^{cid}]: {preview}... — {chunk.file_id} ({chunk.source_format})"
            )
        else:
            bibliography_lines.append(f"[^{cid}]: [chunk not found in pool]")

    bibliography_md = "\n".join(bibliography_lines)
    report_md = "\n\n".join(section_parts) + "\n\n" + bibliography_md + "\n"

    # Write report.md to disk
    settings = getattr(cfg, "settings", None)
    if settings is not None and hasattr(settings, "runs_dir"):
        run_dir = Path(settings.runs_dir) / run_id
    else:
        run_dir = Path("data/runs") / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    report_path = run_dir / "report.md"
    report_path.write_text(report_md, encoding="utf-8")
    logger.info("synthesizer_render_node: wrote report.md (%d bytes) to %s", len(report_md), report_path)

    end_ts = time.time()

    logger.info(
        "synthesizer_render_node: %d sections rendered, %d total cited chunks, %.1fs",
        len(ordered_sections),
        len(all_cited_ids),
        end_ts - start_ts,
    )

    await _write_node_event(
        cfg=cfg,
        node_name=_RENDER_ROLE,
        start_ts=start_ts,
        end_ts=end_ts,
        inputs_summary={
            "n_outline_sections": len(outline.sections),
            "n_contradicted": len(contradicted_clusters),
        },
        outputs_summary={
            "n_rendered_sections": len(ordered_sections),
            "n_cited_chunks": len(all_cited_ids),
        },
    )

    return {"sections": ordered_sections, "report_md": report_md}


# ---------------------------------------------------------------------------
# Trace helper (shared by both nodes)
# ---------------------------------------------------------------------------


async def _write_node_event(
    cfg: Any,
    node_name: str,
    start_ts: float,
    end_ts: float,
    inputs_summary: dict,
    outputs_summary: dict,
) -> None:
    if cfg is None or cfg.trace_writer is None:
        return
    event = NodeEvent(
        run_id=cfg.run_id,
        node_name=node_name,
        start_ts=start_ts,
        end_ts=end_ts,
        duration_ms=(end_ts - start_ts) * 1000,
        inputs_summary=inputs_summary,
        outputs_summary=outputs_summary,
    )
    try:
        await cfg.trace_writer.write(event)
    except Exception as exc:
        logger.warning("Trace write failed (%s): %s", node_name, exc)
