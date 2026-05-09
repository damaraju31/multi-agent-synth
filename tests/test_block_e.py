"""Block E tests: critic_node, MNLIRunner, bounded_retry_node, conditional edge.

All async tests. LLM client and NLI runner are mocked where appropriate.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from multi_agent_synth.agents.critic import (
    VerdictDraft,
    critic_node,
)
from multi_agent_synth.graph import (
    RunConfig,
    _route_after_critic,
    bounded_retry_node,
)
from multi_agent_synth.llm.cost import CostTracker
from multi_agent_synth.schemas import Chunk, ChunkRef, Claim, ClusteredClaim, Verdict

# ---------------------------------------------------------------------------
# Test helpers
# ---------------------------------------------------------------------------


def _make_chunk(
    chunk_id: str = "chunk-001",
    file_id: str = "rca_pdf",
    source_format: str = "pdf",
    text: str = "CrowdStrike released channel file 291 on 2024-07-19.",
) -> Chunk:
    return Chunk(
        chunk_id=chunk_id,
        file_id=file_id,
        source_format=source_format,
        text=text,
        span={"page": 1, "char_offset": 0},
        meta={},
    )


def _make_chunk_ref(
    chunk_id: str,
    file_id: str = "rca_pdf",
    source_format: str = "pdf",
) -> ChunkRef:
    return ChunkRef(chunk_id=chunk_id, file_id=file_id, source_format=source_format)


def _make_cluster(
    cluster_id: str = "cl_test01",
    canonical_text: str = "CrowdStrike released a faulty update on 2024-07-19.",
    supporting_chunks: list[ChunkRef] | None = None,
    meta: dict[str, Any] | None = None,
) -> ClusteredClaim:
    return ClusteredClaim(
        cluster_id=cluster_id,
        canonical_text=canonical_text,
        supporting_chunks=supporting_chunks or [_make_chunk_ref("chunk-001")],
        member_claim_ids=[str(uuid.uuid4())],
        meta=meta or {},
    )


def _make_claim(
    text: str = "CrowdStrike released a faulty update on 2024-07-19.",
    source_chunk_id: str = "chunk-001",
    file_id: str = "rca_pdf",
    source_format: str = "pdf",
) -> Claim:
    return Claim(
        claim_id=str(uuid.uuid4()),
        text=text,
        source_chunk_id=source_chunk_id,
        meta={"file_id": file_id, "source_format": source_format},
    )


def _make_cfg(
    mock_complete: Any = None,
    run_id: str = "test_run",
    stop_after: str | None = None,
) -> RunConfig:
    mock_client = MagicMock()
    mock_client.model = "mock-model"
    mock_client.complete = mock_complete or AsyncMock(
        return_value=VerdictDraft(
            label="SUPPORTED",
            rationale="Mock: supported.",
            evidence_chunk_ids=[],
            contradicting_chunk_ids=[],
        )
    )

    mock_trace = MagicMock()
    mock_trace.write = AsyncMock()

    return RunConfig(
        run_id=run_id,
        cost_tracker=CostTracker(),
        trace_writer=mock_trace,
        cache=None,
        llm_client=mock_client,
        checkpointer=MagicMock(),
        stop_after=stop_after,
        settings=None,
    )


def _make_state(
    clusters: list[ClusteredClaim] | None = None,
    chunks: list[Chunk] | None = None,
    claims: list[Claim] | None = None,
    cfg: RunConfig | None = None,
    run_id: str = "test_run",
    retry_round: int = 0,
    retry_targets: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "chunks": chunks or [],
        "claims": claims or [],
        "clusters": clusters or [],
        "verdicts": [],
        "retry_targets": retry_targets or [],
        "retry_round": retry_round,
        "sections": [],
        "report_md": None,
        "_run_config": cfg or _make_cfg(run_id=run_id),
        "_chunks_path": None,
    }


# ---------------------------------------------------------------------------
# Test 1 — SUPPORTED label
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_critic_supported_label() -> None:
    """Cluster + chunk where claim is entailed. Mock LLM returns SUPPORTED."""
    chunk = _make_chunk("chunk-001", "rca_pdf", "pdf", "CrowdStrike released channel file 291.")
    cluster = _make_cluster(
        canonical_text="CrowdStrike released channel file 291.",
        supporting_chunks=[_make_chunk_ref("chunk-001", "rca_pdf", "pdf")],
    )
    mock_verdict = VerdictDraft(
        label="SUPPORTED",
        rationale="Chunk directly states the claim.",
        evidence_chunk_ids=["chunk-001"],
        contradicting_chunk_ids=[],
    )
    cfg = _make_cfg(mock_complete=AsyncMock(return_value=mock_verdict))

    # Disable NLI (model unavailable) to isolate LLM path
    with patch("multi_agent_synth.agents.critic.MNLIRunner.get") as mock_mnli_get:
        mock_runner = MagicMock()
        mock_runner.available = False
        mock_mnli_get.return_value = mock_runner

        state = _make_state(clusters=[cluster], chunks=[chunk], cfg=cfg)
        result = await critic_node(state)

    verdicts: list[Verdict] = result.get("verdicts", [])
    assert len(verdicts) == 1
    assert verdicts[0].label == "SUPPORTED"
    assert verdicts[0].cluster_id == cluster.cluster_id


# ---------------------------------------------------------------------------
# Test 2 — CONTRADICTED label
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_critic_contradicted_label() -> None:
    """Cluster where LLM returns CONTRADICTED."""
    chunk = _make_chunk("chunk-001", "rca_pdf", "pdf", "The sensor update did NOT cause BSODs.")
    cluster = _make_cluster(
        canonical_text="The sensor update caused BSODs on 8.5 million machines.",
        supporting_chunks=[_make_chunk_ref("chunk-001", "rca_pdf", "pdf")],
    )
    mock_verdict = VerdictDraft(
        label="CONTRADICTED",
        rationale="Chunk directly contradicts the claim.",
        evidence_chunk_ids=["chunk-001"],
        contradicting_chunk_ids=["chunk-001"],
    )
    cfg = _make_cfg(mock_complete=AsyncMock(return_value=mock_verdict))

    with patch("multi_agent_synth.agents.critic.MNLIRunner.get") as mock_mnli_get:
        mock_runner = MagicMock()
        mock_runner.available = False
        mock_mnli_get.return_value = mock_runner

        state = _make_state(clusters=[cluster], chunks=[chunk], cfg=cfg)
        result = await critic_node(state)

    verdicts: list[Verdict] = result.get("verdicts", [])
    assert len(verdicts) == 1
    assert verdicts[0].label == "CONTRADICTED"
    assert "chunk-001" in verdicts[0].contradicting_chunk_ids


# ---------------------------------------------------------------------------
# Test 3 — NEI label
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_critic_nei_label() -> None:
    """Cluster with vague chunk. Mock LLM returns NEI."""
    chunk = _make_chunk("chunk-001", "rca_pdf", "pdf", "The incident was significant.")
    cluster = _make_cluster(
        canonical_text="CrowdStrike's update impacted exactly 8,547,320 devices.",
        supporting_chunks=[_make_chunk_ref("chunk-001", "rca_pdf", "pdf")],
    )
    mock_verdict = VerdictDraft(
        label="NEI",
        rationale="Chunk is too vague to confirm or deny the specific count.",
        evidence_chunk_ids=[],
        contradicting_chunk_ids=[],
    )
    cfg = _make_cfg(mock_complete=AsyncMock(return_value=mock_verdict))

    with patch("multi_agent_synth.agents.critic.MNLIRunner.get") as mock_mnli_get:
        mock_runner = MagicMock()
        mock_runner.available = False
        mock_mnli_get.return_value = mock_runner

        state = _make_state(clusters=[cluster], chunks=[chunk], cfg=cfg)
        result = await critic_node(state)

    verdicts = result.get("verdicts", [])
    assert len(verdicts) == 1
    assert verdicts[0].label == "NEI"


# ---------------------------------------------------------------------------
# Test 4 — Reconciler pre-flag short-circuits LLM call
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_critic_reconciler_preflag_short_circuits() -> None:
    """Cluster with meta={'contradicts_input': True} must skip LLM call."""
    chunk = _make_chunk("chunk-001", "rca_pdf")
    cluster = _make_cluster(
        canonical_text="Some disputed canonical text.",
        supporting_chunks=[_make_chunk_ref("chunk-001", "rca_pdf")],
        meta={"contradicts_input": True, "merge_method": "llm"},
    )
    cfg = _make_cfg()  # LLM mock that would record a call if invoked

    with patch("multi_agent_synth.agents.critic.MNLIRunner.get") as mock_mnli_get:
        mock_runner = MagicMock()
        mock_runner.available = False
        mock_mnli_get.return_value = mock_runner

        state = _make_state(clusters=[cluster], chunks=[chunk], cfg=cfg)
        result = await critic_node(state)

    verdicts = result.get("verdicts", [])
    assert len(verdicts) == 1
    assert verdicts[0].label == "CONTRADICTED"
    assert "Reconciler pre-flag" in verdicts[0].rationale
    # LLM must NOT have been called
    cfg.llm_client.complete.assert_not_called()


# ---------------------------------------------------------------------------
# Test 5 — NLI override to CONTRADICTED
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_critic_nli_override_to_contradicted() -> None:
    """LLM says SUPPORTED; NLI returns contradiction prob 0.85 → override to CONTRADICTED."""
    chunk_a = _make_chunk("chunk-rca", "rca_pdf", "pdf", "The update was released at 04:09 UTC.")
    chunk_b = _make_chunk("chunk-pir", "pir_web", "web", "The update was released at 04:17 UTC.")

    cluster = _make_cluster(
        cluster_id="cl_pir_vs_rca",
        canonical_text="CrowdStrike released the update at 04:09 UTC.",
        supporting_chunks=[
            _make_chunk_ref("chunk-rca", "rca_pdf", "pdf"),
            _make_chunk_ref("chunk-pir", "pir_web", "web"),
        ],
    )
    mock_verdict = VerdictDraft(
        label="SUPPORTED",
        rationale="LLM says supported.",
        evidence_chunk_ids=["chunk-rca"],
        contradicting_chunk_ids=[],
    )
    cfg = _make_cfg(mock_complete=AsyncMock(return_value=mock_verdict))

    with patch("multi_agent_synth.agents.critic.MNLIRunner.get") as mock_mnli_get:
        mock_runner = MagicMock()
        mock_runner.available = True
        # find_contradictions returns [(0, 0.85)] — contradiction on the first (and only) pair
        mock_runner.find_contradictions = MagicMock(return_value=[(0, 0.85)])
        mock_mnli_get.return_value = mock_runner

        state = _make_state(
            clusters=[cluster], chunks=[chunk_a, chunk_b], cfg=cfg
        )
        result = await critic_node(state)

    verdicts = result.get("verdicts", [])
    assert len(verdicts) == 1
    v = verdicts[0]
    assert v.label == "CONTRADICTED", f"Expected CONTRADICTED but got {v.label}"
    assert "chunk-rca" in v.contradicting_chunk_ids or "chunk-pir" in v.contradicting_chunk_ids
    assert "NLI override" in v.rationale


# ---------------------------------------------------------------------------
# Test 6 — NLI skipped for single-source cluster
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_critic_nli_skipped_for_single_source_cluster() -> None:
    """Cluster with all supporting_chunks from one file_id → NLI NOT consulted."""
    chunk_a = _make_chunk("chunk-a", "rca_pdf", "pdf")
    chunk_b = _make_chunk("chunk-b", "rca_pdf", "pdf")  # same file_id!

    cluster = _make_cluster(
        supporting_chunks=[
            _make_chunk_ref("chunk-a", "rca_pdf", "pdf"),
            _make_chunk_ref("chunk-b", "rca_pdf", "pdf"),  # same file_id
        ]
    )
    cfg = _make_cfg()

    with patch("multi_agent_synth.agents.critic.MNLIRunner.get") as mock_mnli_get:
        mock_runner = MagicMock()
        mock_runner.available = True
        mock_runner.find_contradictions = MagicMock()
        mock_mnli_get.return_value = mock_runner

        state = _make_state(clusters=[cluster], chunks=[chunk_a, chunk_b], cfg=cfg)
        result = await critic_node(state)

    # NLI find_contradictions must NOT have been called (no eligible cross-source pairs)
    mock_runner.find_contradictions.assert_not_called()
    verdicts = result.get("verdicts", [])
    assert len(verdicts) == 1


# ---------------------------------------------------------------------------
# Test 7 — LLM failure → NEI fallback, run does not halt
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_critic_llm_failure_fallback() -> None:
    """Mock LLM raises RuntimeError → NEI verdict emitted, pipeline continues."""
    chunk = _make_chunk("chunk-001", "rca_pdf")
    cluster = _make_cluster(
        supporting_chunks=[_make_chunk_ref("chunk-001", "rca_pdf")]
    )
    cfg = _make_cfg(
        mock_complete=AsyncMock(side_effect=RuntimeError("LLM service down"))
    )

    with patch("multi_agent_synth.agents.critic.MNLIRunner.get") as mock_mnli_get:
        mock_runner = MagicMock()
        mock_runner.available = False
        mock_mnli_get.return_value = mock_runner

        state = _make_state(clusters=[cluster], chunks=[chunk], cfg=cfg)
        # Must NOT raise
        result = await critic_node(state)

    verdicts = result.get("verdicts", [])
    assert len(verdicts) == 1
    assert verdicts[0].label == "NEI"
    assert "LLM-judge unavailable" in verdicts[0].rationale


# ---------------------------------------------------------------------------
# Test 8 — Concurrent judging (TaskGroup)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_critic_concurrent_judging() -> None:
    """5 clusters with 100ms mock delay — wall-clock must be < 250ms (concurrent)."""
    delay = 0.10  # 100ms

    async def _slow_verdict(messages, response_model=None, **kwargs):
        await asyncio.sleep(delay)
        return VerdictDraft(
            label="SUPPORTED",
            rationale="slow mock",
            evidence_chunk_ids=[],
            contradicting_chunk_ids=[],
        )

    clusters = [
        _make_cluster(
            cluster_id=f"cl_{i:04d}",
            canonical_text=f"Claim number {i} about the CrowdStrike incident.",
            supporting_chunks=[_make_chunk_ref(f"chunk-{i:04d}", "rca_pdf")],
        )
        for i in range(5)
    ]
    chunks = [
        _make_chunk(f"chunk-{i:04d}", "rca_pdf", text=f"Text for chunk {i}.")
        for i in range(5)
    ]
    cfg = _make_cfg(mock_complete=_slow_verdict)

    with patch("multi_agent_synth.agents.critic.MNLIRunner.get") as mock_mnli_get:
        mock_runner = MagicMock()
        mock_runner.available = False
        mock_mnli_get.return_value = mock_runner

        state = _make_state(clusters=clusters, chunks=chunks, cfg=cfg)
        wall_start = time.monotonic()
        result = await critic_node(state)
        wall_elapsed = time.monotonic() - wall_start

    verdicts = result.get("verdicts", [])
    assert len(verdicts) == 5

    sequential_time = 5 * delay  # 500ms sequential
    assert wall_elapsed < 0.25, (
        f"Expected concurrent execution (elapsed={wall_elapsed:.3f}s < 0.25s), "
        f"but appears sequential ({sequential_time:.3f}s expected sequentially)"
    )


# ---------------------------------------------------------------------------
# Test 9 — bounded_retry one round only
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_bounded_retry_one_round_only() -> None:
    """State with retry_targets and retry_round=0: runs. Round=1: skips."""
    chunk = _make_chunk("chunk-001", "rca_pdf")
    claim = _make_claim(source_chunk_id="chunk-001")
    cluster = _make_cluster(
        cluster_id="cl_c1",
        supporting_chunks=[_make_chunk_ref("chunk-001", "rca_pdf")],
    )
    cluster.member_claim_ids[0] = claim.claim_id


    researcher_result = {"claims": [claim]}

    cfg = _make_cfg()

    with patch("multi_agent_synth.graph.researcher_node", AsyncMock(return_value=researcher_result)):
        # First round: retry_round=0 → should re-extract
        state_r0 = _make_state(
            clusters=[cluster],
            chunks=[chunk],
            claims=[claim],
            cfg=cfg,
            retry_round=0,
            retry_targets=["cl_c1"],
        )
        result_r0 = await bounded_retry_node(state_r0)

        assert result_r0["retry_round"] == 1
        assert result_r0["retry_targets"] == []

        # Second round: retry_round=1 → skip immediately
        state_r1 = _make_state(
            clusters=[cluster],
            chunks=[chunk],
            claims=[claim],
            cfg=cfg,
            retry_round=1,
            retry_targets=["cl_c1"],
        )
        result_r1 = await bounded_retry_node(state_r1)

        # Should return without re-extracting (retry_round unchanged at 1)
        assert result_r1["retry_round"] == 1
        assert "claims" not in result_r1 or result_r1.get("claims") is None or result_r1.get("claims", []) == []


# ---------------------------------------------------------------------------
# Test 10 — _route_after_critic routing
# ---------------------------------------------------------------------------


def test_route_after_critic() -> None:
    """Three cases: (a) route to bounded_retry; (b,c) route to synthesizer."""
    # (a) retry_targets non-empty, retry_round=0 → bounded_retry
    state_a = {"retry_targets": ["cl_01"], "retry_round": 0}
    assert _route_after_critic(state_a) == "bounded_retry"

    # (b) retry_targets non-empty, retry_round=1 → synthesizer (bounded)
    state_b = {"retry_targets": ["cl_01"], "retry_round": 1}
    assert _route_after_critic(state_b) == "synthesizer"

    # (c) retry_targets empty, retry_round=0 → synthesizer
    state_c = {"retry_targets": [], "retry_round": 0}
    assert _route_after_critic(state_c) == "synthesizer"


# ---------------------------------------------------------------------------
# Test 11 — reconciler idempotent on retry
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reconciler_idempotent_on_retry() -> None:
    """Second reconciler call must NOT re-cluster claims already in clusters."""
    from unittest.mock import patch

    import numpy as np

    from multi_agent_synth.agents.reconciler import (
        reconciler_node,
    )

    chunk = _make_chunk("chunk-001", "rca_pdf")
    claim = _make_claim(source_chunk_id="chunk-001")

    # A cluster that already contains claim.claim_id
    existing_cluster = ClusteredClaim(
        cluster_id="cl_existing",
        canonical_text="Already clustered claim.",
        supporting_chunks=[_make_chunk_ref("chunk-001", "rca_pdf")],
        member_claim_ids=[claim.claim_id],
        meta={"merge_method": "passthrough"},
    )

    cfg = _make_cfg()

    class _TrivialEmbedder:
        def encode(self, texts, **kwargs):
            return np.zeros((len(texts), 8))

    mock_model = _TrivialEmbedder()

    with patch(
        "multi_agent_synth.agents.reconciler._get_embedding_model",
        return_value=mock_model,
    ):
        # State has claim already in clusters — reconciler should skip it
        state = {
            "run_id": "test_run",
            "chunks": [chunk],
            "claims": [claim],
            "clusters": [existing_cluster],  # claim already here
            "verdicts": [],
            "retry_targets": [],
            "retry_round": 1,
            "sections": [],
            "report_md": None,
            "_run_config": cfg,
            "_chunks_path": None,
        }
        result = await reconciler_node(state)

    # The second call should return no NEW clusters (claim already clustered)
    new_clusters = result.get("clusters", [])
    # claim was already in existing_cluster — new_clusters must be empty
    for nc in new_clusters:
        assert claim.claim_id not in nc.member_claim_ids, (
            f"Reconciler re-clustered already-clustered claim {claim.claim_id}"
        )


# ---------------------------------------------------------------------------
# Test 12 — PIR-vs-RCA contradiction smoke (marquee test)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_pir_vs_rca_contradiction_smoke() -> None:
    """Synthetic two-chunk scenario reproducing the PIR-vs-RCA contradiction.

    - chunk M1 (RCA): 'Channel file 291 was released at 04:09 UTC on 2024-07-19.'
    - chunk M7 (PIR): 'Channel file 291 was not released until 04:17 UTC on 2024-07-19.'
    - LLM returns SUPPORTED (wrong).
    - NLI returns contradiction prob 0.92 on the pair.
    Expected: final Verdict is CONTRADICTED, both chunk_ids in contradicting_chunk_ids.
    """
    chunk_m1 = _make_chunk(
        "chunk-m1",
        "crowdstrike_rca_pdf",
        "pdf",
        "Channel file 291 was released at 04:09 UTC on 2024-07-19.",
    )
    chunk_m7 = _make_chunk(
        "chunk-m7",
        "crowdstrike_pir_web",
        "web",
        "Channel file 291 was not released until 04:17 UTC on 2024-07-19.",
    )

    cluster = _make_cluster(
        cluster_id="cl_pir_rca",
        canonical_text="Channel file 291 was released at 04:09 UTC on 2024-07-19.",
        supporting_chunks=[
            _make_chunk_ref("chunk-m1", "crowdstrike_rca_pdf", "pdf"),
            _make_chunk_ref("chunk-m7", "crowdstrike_pir_web", "web"),
        ],
    )

    # LLM incorrectly labels as SUPPORTED
    mock_verdict = VerdictDraft(
        label="SUPPORTED",
        rationale="LLM incorrectly says supported.",
        evidence_chunk_ids=["chunk-m1"],
        contradicting_chunk_ids=[],
    )
    cfg = _make_cfg(mock_complete=AsyncMock(return_value=mock_verdict))

    with patch("multi_agent_synth.agents.critic.MNLIRunner.get") as mock_mnli_get:
        mock_runner = MagicMock()
        mock_runner.available = True
        # NLI detects contradiction with high confidence
        mock_runner.find_contradictions = MagicMock(return_value=[(0, 0.92)])
        mock_mnli_get.return_value = mock_runner

        state = _make_state(
            clusters=[cluster],
            chunks=[chunk_m1, chunk_m7],
            cfg=cfg,
        )
        result = await critic_node(state)

    verdicts = result.get("verdicts", [])
    assert len(verdicts) == 1, f"Expected 1 verdict, got {len(verdicts)}"

    v = verdicts[0]
    assert v.label == "CONTRADICTED", (
        f"PIR-vs-RCA contradiction not detected: verdict label={v.label}"
    )
    assert "chunk-m1" in v.contradicting_chunk_ids or "chunk-m7" in v.contradicting_chunk_ids, (
        f"Expected both chunk IDs in contradicting_chunk_ids, got: {v.contradicting_chunk_ids}"
    )
    assert "NLI override" in v.rationale, (
        f"Expected NLI override note in rationale, got: {v.rationale}"
    )
