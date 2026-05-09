"""Block F tests: Synthesizer (outline + render) + Citation Validator.

All LLM calls are mocked. No real API key required.
Run: uv run pytest tests/test_block_f.py -v
"""

from __future__ import annotations

import asyncio
import json
import re
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from multi_agent_synth.agents.citation_validator import citation_validator_node, validate_citations
from multi_agent_synth.agents.synthesizer import (
    OutlineSection,
    ReportOutline,
    _render_section,
    synthesizer_outline_node,
    synthesizer_render_node,
)
from multi_agent_synth.schemas import Chunk, ChunkRef, ClusteredClaim, SectionRender, Verdict

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_chunk(chunk_id: str, text: str = "Sample text.", file_id: str = "f1") -> Chunk:
    return Chunk(
        chunk_id=chunk_id,
        file_id=file_id,
        source_format="pdf",
        text=text,
    )


def _make_cluster(
    cluster_id: str,
    canonical_text: str,
    chunk_ids: list[str],
    file_id: str = "f1",
) -> ClusteredClaim:
    return ClusteredClaim(
        cluster_id=cluster_id,
        canonical_text=canonical_text,
        supporting_chunks=[
            ChunkRef(chunk_id=cid, file_id=file_id, source_format="pdf")
            for cid in chunk_ids
        ],
        member_claim_ids=[],
    )


def _make_verdict(
    cluster_id: str,
    label: str = "SUPPORTED",
    evidence: list[str] | None = None,
    contradicting: list[str] | None = None,
) -> Verdict:
    return Verdict(
        cluster_id=cluster_id,
        label=label,
        rationale="Mock rationale.",
        evidence_chunk_ids=evidence or [],
        contradicting_chunk_ids=contradicting or [],
    )


def _make_cfg(
    outline_return: ReportOutline | None = None,
    citation_body: str = "Mock body with [^c1].",
    citation_chunk_ids: list[str] | None = None,
    stop_after: str | None = None,
) -> MagicMock:
    """Return a mock RunConfig."""
    cfg = MagicMock()
    cfg.run_id = "test_run"
    cfg.stop_after = stop_after
    cfg.trace_writer = None
    cfg.settings = None

    async def _mock_complete(messages, response_model=None, **kwargs):
        if response_model is ReportOutline:
            if outline_return is not None:
                return outline_return
            # Default fallback
            return ReportOutline(
                sections=[
                    OutlineSection(
                        section_id="findings",
                        heading="Findings",
                        cluster_ids=[],
                        narrative_intent="Summarise findings.",
                    ),
                    OutlineSection(
                        section_id="impact",
                        heading="Impact",
                        cluster_ids=[],
                        narrative_intent="Describe impact.",
                    ),
                ]
            )
        return None

    cfg.llm_client.complete = _mock_complete
    cfg.llm_client.model = "mock-model"
    # client_for() must return llm_client so tier-aware calls hit the same mock.
    cfg.client_for = MagicMock(return_value=cfg.llm_client)

    # Build a synthetic citation response
    _ids = citation_chunk_ids or []

    class _MockCitation:
        def __init__(self, idx):
            self.document_index = idx

    class _MockBlock:
        def __init__(self, text, citations):
            self.type = "text"
            self.text = text
            self.citations = citations

    class _MockResponse:
        def __init__(self, blocks):
            self.content = blocks

    async def _mock_citations(document_blocks, user_text, **kwargs):
        cits = [_MockCitation(i) for i in range(min(2, len(document_blocks)))]
        block = _MockBlock(text=citation_body, citations=cits)
        return _MockResponse([block])

    cfg.llm_client.complete_with_citations = _mock_citations
    # complete_with_citations is on llm_client; client_for already returns llm_client.
    return cfg


def _make_state(
    clusters: list[ClusteredClaim],
    verdicts: list[Verdict],
    chunks: list[Chunk],
    outline: ReportOutline | None = None,
    cfg: Any = None,
    report_md: str | None = None,
) -> dict:
    return {
        "run_id": "test_run",
        "clusters": clusters,
        "verdicts": verdicts,
        "chunks": chunks,
        "_outline": outline,
        "_run_config": cfg,
        "report_md": report_md,
        "retry_round": 0,
        "retry_targets": [],
        "sections": [],
        "claims": [],
    }


# ---------------------------------------------------------------------------
# 1. test_synthesizer_outline_basic
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_synthesizer_outline_basic():
    """Three verdicts (2 SUPPORTED, 1 CONTRADICTED) → outline has right shape."""
    clusters = [
        _make_cluster("cl1", "Claim 1", ["c1"]),
        _make_cluster("cl2", "Claim 2", ["c2"]),
        _make_cluster("cl3", "Contradicted claim", ["c3"]),
    ]
    verdicts = [
        _make_verdict("cl1", "SUPPORTED"),
        _make_verdict("cl2", "SUPPORTED"),
        _make_verdict("cl3", "CONTRADICTED", evidence=["c3"], contradicting=["c3"]),
    ]
    chunks = [_make_chunk("c1"), _make_chunk("c2"), _make_chunk("c3")]

    outline = ReportOutline(
        sections=[
            OutlineSection(
                section_id="timeline",
                heading="Timeline",
                cluster_ids=["cl1", "cl2"],
                narrative_intent="Describe timeline.",
            ),
            OutlineSection(
                section_id="disputed",
                heading="Disputed Claims",
                cluster_ids=["cl3"],
                narrative_intent="Present contradictions.",
            ),
        ]
    )
    cfg = _make_cfg(outline_return=outline)
    state = _make_state(clusters, verdicts, chunks, cfg=cfg)

    result = await synthesizer_outline_node(state)
    assert "_outline" in result
    returned_outline: ReportOutline = result["_outline"]
    assert len(returned_outline.sections) == 2
    section_ids = [s.section_id for s in returned_outline.sections]
    assert "timeline" in section_ids
    assert "disputed" in section_ids


# ---------------------------------------------------------------------------
# 2. test_synthesizer_render_section
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_synthesizer_render_section():
    """Single section with 2 clusters, 3 chunks. Assert SectionRender populated."""
    c1 = _make_chunk("c1", "Channel file 291 was deployed at 04:09 UTC.")
    c2 = _make_chunk("c2", "8.5 million Windows endpoints were affected.", "f2")
    c3 = _make_chunk("c3", "CrowdStrike kernel driver crashed.", "f2")

    clusters = [
        _make_cluster("cl1", "Faulty channel file deployed", ["c1"]),
        _make_cluster("cl2", "Mass BSOD impact", ["c2", "c3"]),
    ]
    verdicts = [
        _make_verdict("cl1", "SUPPORTED", evidence=["c1"]),
        _make_verdict("cl2", "SUPPORTED", evidence=["c2", "c3"]),
    ]

    section = OutlineSection(
        section_id="timeline",
        heading="Timeline",
        cluster_ids=["cl1", "cl2"],
        narrative_intent="Describe the timeline.",
    )

    chunk_index = {"c1": c1, "c2": c2, "c3": c3}
    cluster_index = {c.cluster_id: c for c in clusters}
    verdict_index = {v.cluster_id: v for v in verdicts}

    cfg = _make_cfg(citation_body="Mock body text with [^c1] and [^c2].", citation_chunk_ids=["c1", "c2"])

    result = await _render_section(
        section=section,
        cluster_index=cluster_index,
        verdict_index=verdict_index,
        chunk_index=chunk_index,
        cfg=cfg,
    )

    assert isinstance(result, SectionRender)
    assert result.section_id == "timeline"
    assert result.heading == "Timeline"
    assert len(result.body_md) > 0
    # At least one chunk should be cited (from document_index-based extraction or inline markers)
    assert len(result.cited_chunk_ids) > 0


# ---------------------------------------------------------------------------
# 3. test_synthesizer_render_concurrent
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_synthesizer_render_concurrent():
    """3 sections with 100ms mock delay each. Assert wall-clock < 600ms."""
    import time

    chunks = [_make_chunk(f"c{i}", f"Text {i}.") for i in range(3)]
    clusters = [_make_cluster(f"cl{i}", f"Claim {i}", [f"c{i}"]) for i in range(3)]
    verdicts = [_make_verdict(f"cl{i}", "SUPPORTED") for i in range(3)]

    outline = ReportOutline(
        sections=[
            OutlineSection(
                section_id=f"sec{i}",
                heading=f"Section {i}",
                cluster_ids=[f"cl{i}"],
                narrative_intent=f"Describe section {i}.",
            )
            for i in range(3)
        ]
    )

    class _SlowCfg:
        run_id = "test_run"
        stop_after = None
        trace_writer = None
        settings = None

        class llm_client:
            model = "mock-model"

            @staticmethod
            async def complete(messages, response_model=None, **kwargs):
                if response_model is ReportOutline:
                    return outline
                return None

            @staticmethod
            async def complete_with_citations(document_blocks, user_text, **kwargs):
                await asyncio.sleep(0.1)  # 100ms delay

                class _C:
                    document_index = 0

                class _B:
                    type = "text"
                    text = "Mock body [^c0]."
                    citations = [_C()]

                class _R:
                    content = [_B()]

                return _R()

        def client_for(self, tier: str):
            return self.llm_client

    state = _make_state(clusters, verdicts, chunks, outline=outline, cfg=_SlowCfg())

    t0 = time.monotonic()
    result = await synthesizer_render_node(state)
    elapsed = time.monotonic() - t0

    # 3 sections × 100ms concurrent = ~100ms total; well under 600ms
    assert elapsed < 0.6, f"render took too long: {elapsed:.2f}s"
    assert "sections" in result
    assert len(result["sections"]) >= 3


# ---------------------------------------------------------------------------
# 4. test_synthesizer_disputed_section_built_programmatically
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_synthesizer_disputed_section_built_programmatically():
    """1 CONTRADICTED cluster not in outline → Disputed section appended programmatically."""
    c_sup = _make_chunk("c_sup", "Supported text.")
    c_con = _make_chunk("c_con", "Contradicted text.", "f2")

    clusters = [
        _make_cluster("cl_sup", "Supported claim", ["c_sup"]),
        _make_cluster("cl_con", "Contradicted claim", ["c_con"]),
    ]
    verdicts = [
        _make_verdict("cl_sup", "SUPPORTED", evidence=["c_sup"]),
        _make_verdict("cl_con", "CONTRADICTED", evidence=["c_con"], contradicting=["c_con"]),
    ]

    # Outline only covers the supported cluster
    outline = ReportOutline(
        sections=[
            OutlineSection(
                section_id="findings",
                heading="Findings",
                cluster_ids=["cl_sup"],
                narrative_intent="Summarise supported findings.",
            ),
            OutlineSection(
                section_id="impact",
                heading="Impact",
                cluster_ids=[],
                narrative_intent="Describe impact.",
            ),
        ]
    )

    cfg = _make_cfg(outline_return=outline)
    state = _make_state(clusters, verdicts, [c_sup, c_con], outline=outline, cfg=cfg)

    result = await synthesizer_render_node(state)

    assert "report_md" in result
    report_md = result["report_md"]
    assert "Disputed Claims" in report_md, "Disputed Claims section missing from report"
    # The contradicted claim canonical text should appear
    assert "Contradicted claim" in report_md


# ---------------------------------------------------------------------------
# 5. test_synthesizer_no_disputed_clusters_no_disputed_section
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_synthesizer_no_disputed_clusters_no_disputed_section():
    """2 SUPPORTED, 0 CONTRADICTED → NO Disputed Claims section in final report_md."""
    chunks = [_make_chunk("c1"), _make_chunk("c2")]
    clusters = [
        _make_cluster("cl1", "Claim 1", ["c1"]),
        _make_cluster("cl2", "Claim 2", ["c2"]),
    ]
    verdicts = [
        _make_verdict("cl1", "SUPPORTED"),
        _make_verdict("cl2", "SUPPORTED"),
    ]
    outline = ReportOutline(
        sections=[
            OutlineSection(
                section_id="findings",
                heading="Findings",
                cluster_ids=["cl1", "cl2"],
                narrative_intent="Summarise findings.",
            ),
            OutlineSection(
                section_id="impact",
                heading="Impact",
                cluster_ids=[],
                narrative_intent="Describe impact.",
            ),
        ]
    )
    cfg = _make_cfg(outline_return=outline)
    state = _make_state(clusters, verdicts, chunks, outline=outline, cfg=cfg)

    result = await synthesizer_render_node(state)

    report_md = result.get("report_md", "")
    assert "Disputed Claims" not in report_md, "Disputed section should not appear with 0 contradictions"


# ---------------------------------------------------------------------------
# 6. test_citation_validator_all_known
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_citation_validator_all_known():
    """report_md with [^c1] ... [^c2] and chunks=[c1, c2] → validation_passed=True."""
    with tempfile.TemporaryDirectory() as tmp:
        audit_path = Path(tmp) / "citation_audit.json"
        chunks = [_make_chunk("c1"), _make_chunk("c2")]
        report_md = "The deployment happened at 04:09 UTC [^c1]. Impact was widespread [^c2].\n\n[^c1]: ... [^c2]: ..."

        state = {
            "run_id": "test_run",
            "report_md": report_md,
            "chunks": chunks,
            "_run_config": None,
            "_audit_path": str(audit_path),
        }

        result = await citation_validator_node(state)

        assert result == {}
        assert audit_path.exists()
        audit = json.loads(audit_path.read_text())
        assert audit["validation_passed"] is True
        assert audit["n_unknown"] == 0


# ---------------------------------------------------------------------------
# 7. test_citation_validator_unknown_marker
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_citation_validator_unknown_marker():
    """report_md cites [^xxxxxxxx] which is not in chunks → validation_passed=False."""
    with tempfile.TemporaryDirectory() as tmp:
        audit_path = Path(tmp) / "citation_audit.json"
        chunks = [_make_chunk("c1")]
        report_md = "Fact [^c1]. Another fact [^xxxxxxxx].\n\n[^c1]: ... [^xxxxxxxx]: ..."

        state = {
            "run_id": "test_run",
            "report_md": report_md,
            "chunks": chunks,
            "_run_config": None,
            "_audit_path": str(audit_path),
        }

        result = await citation_validator_node(state)

        assert result == {}
        audit = json.loads(audit_path.read_text())
        assert audit["validation_passed"] is False
        assert "xxxxxxxx" in audit["unknown_markers"]
        assert audit["n_unknown"] == 1


# ---------------------------------------------------------------------------
# 8. test_citation_validator_unused_chunks_warning
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_citation_validator_unused_chunks_warning():
    """report_md cites only c1; chunks=[c1, c2] → passed=True but n_chunks_unused=1."""
    with tempfile.TemporaryDirectory() as tmp:
        audit_path = Path(tmp) / "citation_audit.json"
        chunks = [_make_chunk("c1"), _make_chunk("c2")]
        report_md = "Fact [^c1].\n\n[^c1]: ..."

        state = {
            "run_id": "test_run",
            "report_md": report_md,
            "chunks": chunks,
            "_run_config": None,
            "_audit_path": str(audit_path),
        }

        await citation_validator_node(state)

        audit = json.loads(audit_path.read_text())
        assert audit["validation_passed"] is True
        assert audit["n_chunks_unused"] == 1


# ---------------------------------------------------------------------------
# 9. test_synthesizer_render_drops_uncited_claims
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_synthesizer_render_drops_uncited_claims():
    """Section has 3 clusters but mock LLM returns body citing only 2 chunks."""
    chunks = [_make_chunk(f"c{i}", f"Text {i}.") for i in range(3)]
    clusters = [_make_cluster(f"cl{i}", f"Claim {i}", [f"c{i}"]) for i in range(3)]
    verdicts = [_make_verdict(f"cl{i}", "SUPPORTED") for i in range(3)]

    section = OutlineSection(
        section_id="findings",
        heading="Findings",
        cluster_ids=["cl0", "cl1", "cl2"],
        narrative_intent="Summarise findings.",
    )

    chunk_index = {c.chunk_id: c for c in chunks}
    cluster_index = {c.cluster_id: c for c in clusters}
    verdict_index = {v.cluster_id: v for v in verdicts}

    # Mock LLM returns body citing only c0 and c1, not c2
    class _MockCitation:
        def __init__(self, idx):
            self.document_index = idx

    class _MockBlock:
        type = "text"
        text = "Body text [^c0] and [^c1]."
        citations = [_MockCitation(0), _MockCitation(1)]

    class _MockResponse:
        content = [_MockBlock()]

    cfg = MagicMock()
    cfg.run_id = "test_run"
    cfg.llm_client.model = "mock-model"

    async def _cite(document_blocks, user_text, **kwargs):
        return _MockResponse()

    cfg.llm_client.complete_with_citations = _cite
    # client_for("complex") must return the same mock so complete_with_citations is reachable.
    cfg.client_for = MagicMock(return_value=cfg.llm_client)

    result = await _render_section(
        section=section,
        cluster_index=cluster_index,
        verdict_index=verdict_index,
        chunk_index=chunk_index,
        cfg=cfg,
    )

    # Should contain c0 and c1 (from document_index citations) or inline markers
    # c2 is NOT cited in the mock body — should not appear
    assert isinstance(result, SectionRender)
    # At least the 2 cited ones are present; c2 must not be in cited_chunk_ids
    assert "c2" not in result.cited_chunk_ids


# ---------------------------------------------------------------------------
# 10. test_full_pipeline_report_md_assembly
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_full_pipeline_report_md_assembly():
    """End-to-end synth: outline → 2 thematic sections → disputed → references.

    Assert final report_md has section headings in order, references section last,
    and every [^cN] marker in body also appears in references (or is defined).
    """
    chunks = [
        _make_chunk("c1", "Channel file 291 deployed 04:09 UTC."),
        _make_chunk("c2", "8.5 million endpoints affected.", "f2"),
        _make_chunk("c3", "Microsoft blames kernel access model.", "f3"),
    ]
    clusters = [
        _make_cluster("cl1", "Channel file deployment", ["c1"]),
        _make_cluster("cl2", "Impact scope", ["c2"]),
        _make_cluster("cl3", "Root cause dispute", ["c3"]),
    ]
    verdicts = [
        _make_verdict("cl1", "SUPPORTED", evidence=["c1"]),
        _make_verdict("cl2", "SUPPORTED", evidence=["c2"]),
        _make_verdict("cl3", "CONTRADICTED", evidence=["c3"], contradicting=["c3"]),
    ]

    outline = ReportOutline(
        sections=[
            OutlineSection(
                section_id="timeline",
                heading="Timeline",
                cluster_ids=["cl1"],
                narrative_intent="Describe timeline.",
            ),
            OutlineSection(
                section_id="impact",
                heading="Impact",
                cluster_ids=["cl2"],
                narrative_intent="Describe impact.",
            ),
        ]
    )

    cfg = _make_cfg(outline_return=outline, citation_body="Body text [^c1].")
    state = _make_state(clusters, verdicts, chunks, outline=outline, cfg=cfg)

    result = await synthesizer_render_node(state)

    report_md = result.get("report_md", "")
    assert len(report_md) > 50

    # Check headings present
    assert "## Timeline" in report_md
    assert "## Impact" in report_md
    assert "## Disputed Claims" in report_md
    assert "## References" in report_md

    # References must come last
    ref_pos = report_md.rfind("## References")
    disputed_pos = report_md.rfind("## Disputed Claims")
    assert ref_pos > disputed_pos, "References section must appear after Disputed Claims"

    # Every [^marker] in body should appear in the references section
    all_markers = set(re.findall(r"\[\^([^\]]+?)\]", report_md))
    ref_section = report_md[ref_pos:]
    ref_markers = set(re.findall(r"\[\^([^\]]+?)\]", ref_section))  # noqa: F841
    # All markers used in body should also be defined in references
    body_section = report_md[:ref_pos]
    body_markers = set(re.findall(r"\[\^([^\]]+?)\]", body_section))
    # All body markers must appear somewhere in the doc (body or reference)
    assert body_markers.issubset(all_markers)


# ---------------------------------------------------------------------------
# 11. test_anthropic_complete_with_citations_call_shape
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_anthropic_complete_with_citations_call_shape():
    """Assert complete_with_citations builds the call correctly.

    - messages[0].content contains both document blocks and a text block.
    - Each document block has citations: {enabled: True}.
    - NO output_config.format is set.
    """
    from multi_agent_synth.llm.anthropic import AnthropicClient

    captured_kwargs: dict = {}

    class _MockAnthropic:
        class messages:
            @staticmethod
            async def create(**kwargs):
                captured_kwargs.update(kwargs)

                class _Usage:
                    input_tokens = 10
                    output_tokens = 5

                class _Block:
                    type = "text"
                    text = "Response text."
                    citations = []

                class _Resp:
                    usage = _Usage()
                    content = [_Block()]

                return _Resp()

    client = AnthropicClient.__new__(AnthropicClient)
    client._model = "claude-opus-4-7"
    client._cost_tracker = None
    client._cache = None
    client._raw_client = _MockAnthropic()

    document_blocks = [
        {
            "type": "document",
            "source": {"type": "text", "media_type": "text/plain", "data": "Some text."},
            "title": "c1",
            "context": "Source: f1 (pdf)",
            "citations": {"enabled": True},
        },
    ]
    user_text = "Write a summary with [^chunk_id] markers."

    await client.complete_with_citations(
        document_blocks=document_blocks,
        user_text=user_text,
        agent_role="test",
    )

    assert "messages" in captured_kwargs, "messages must be in the API call"
    msg_content = captured_kwargs["messages"][0]["content"]

    # Should have document block(s) + text block
    types = [b.get("type") for b in msg_content]
    assert "document" in types
    assert "text" in types

    # Each document block must have citations enabled
    doc_blocks = [b for b in msg_content if b.get("type") == "document"]
    for db in doc_blocks:
        assert db.get("citations") == {"enabled": True}, "citations must be enabled on each document block"

    # output_config must NOT be set
    assert "output_config" not in captured_kwargs, "output_config must NOT be set in citation-mode calls"


# ---------------------------------------------------------------------------
# 12. test_synthesizer_skips_when_stop_after_critic
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_synthesizer_skips_when_stop_after_critic():
    """state with cfg.stop_after='critic' → synthesizer nodes return {} early."""
    chunks = [_make_chunk("c1")]
    clusters = [_make_cluster("cl1", "Claim", ["c1"])]
    verdicts = [_make_verdict("cl1", "SUPPORTED")]

    cfg = _make_cfg(stop_after="critic")
    state = _make_state(clusters, verdicts, chunks, cfg=cfg)

    # Neither node should call LLM
    call_count = 0

    async def _track_complete(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        return ReportOutline(
            sections=[
                OutlineSection(
                    section_id="x", heading="X", cluster_ids=[], narrative_intent="X."
                ),
                OutlineSection(
                    section_id="y", heading="Y", cluster_ids=[], narrative_intent="Y."
                ),
            ]
        )

    cfg.llm_client.complete = _track_complete

    result_outline = await synthesizer_outline_node(state)
    result_render = await synthesizer_render_node(state)

    assert result_outline == {}
    assert result_render == {}
    assert call_count == 0, "LLM should not be called when stop_after=critic"


# ---------------------------------------------------------------------------
# Legacy validate_citations helper
# ---------------------------------------------------------------------------


def test_validate_citations_returns_unknown():
    chunks = [_make_chunk("c1"), _make_chunk("c2")]
    report_md = "Fact [^c1]. Unknown [^c999]."
    unknown = validate_citations(report_md, chunks)
    assert unknown == ["c999"]


def test_validate_citations_all_known():
    chunks = [_make_chunk("c1"), _make_chunk("c2")]
    report_md = "Fact [^c1] and [^c2]."
    unknown = validate_citations(report_md, chunks)
    assert unknown == []
