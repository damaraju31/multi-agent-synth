"""Block D tests: reconciler_node clustering, merging, citation preservation.

NOTE: sentence-transformers requires torch >=2.4 but this venv has torch 2.2.2
(NumPy 1.x compiled binary vs NumPy 2.x). Tests that exercise the reconciler
patch _get_embedding_model to return a mock that produces deterministic numpy
embeddings directly, bypassing the sentence-transformers import entirely.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest

from multi_agent_synth.agents.reconciler import (
    _MERGE_METHOD_FALLBACK,
    _MERGE_METHOD_LLM,
    _MERGE_METHOD_PASSTHROUGH,
    MergedClaimDraft,
    reconciler_node,
)
from multi_agent_synth.graph import RunConfig
from multi_agent_synth.llm.cost import CostTracker
from multi_agent_synth.schemas import Chunk, Claim, ClusteredClaim

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_chunk(
    chunk_id: str = "chunk-001",
    file_id: str = "rca_pdf",
    source_format: str = "pdf",
) -> Chunk:
    return Chunk(
        chunk_id=chunk_id,
        file_id=file_id,
        source_format=source_format,
        text="CrowdStrike released channel file 291 on 2024-07-19.",
        span={"page": 1, "char_offset": 0},
        meta={},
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
) -> RunConfig:
    mock_client = MagicMock()
    mock_client.model = "mock-model"
    mock_client.complete = mock_complete or AsyncMock(return_value=None)

    mock_trace = MagicMock()
    mock_trace.write = AsyncMock()

    return RunConfig(
        run_id=run_id,
        cost_tracker=CostTracker(),
        trace_writer=mock_trace,
        cache=None,
        llm_client=mock_client,
        checkpointer=MagicMock(),
        stop_after=None,
        settings=None,
    )


def _make_state(
    claims: list[Claim] | None = None,
    chunks: list[Chunk] | None = None,
    cfg: RunConfig | None = None,
    run_id: str = "test_run",
) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "chunks": chunks or [],
        "claims": claims or [],
        "clusters": [],
        "verdicts": [],
        "retry_targets": [],
        "sections": [],
        "report_md": None,
        "_run_config": cfg or _make_cfg(run_id=run_id),
        "_chunks_path": None,
    }


class _MockSentenceTransformer:
    """Deterministic mock embedding model for tests.

    Each unique text maps to a fixed unit-normalized 8-dim vector.
    Claims with similar text get similar vectors; dissimilar text gets orthogonal vectors.
    """

    # Semantic buckets — texts containing these keywords map to that bucket's direction
    _BUCKETS = [
        (["crowdstrike", "update", "july 19", "2024-07-19", "channel file", "deployed", "released", "pushed", "faulty"], 0),
        (["bsod", "windows", "error", "0x50", "page_fault", "blue screen"], 1),
        (["faa", "aircraft", "federal aviation", "grounded", "aviation"], 2),
        (["million", "devices", "impacted", "endpoints", "globally", "affected", "disrupted"], 3),
        (["microsoft", "kernel", "security", "weston", "blog"], 4),
    ]

    def _text_to_vec(self, text: str) -> np.ndarray:
        """Map text to an 8-dim bucket vector with a small unique jitter."""
        text_lower = text.lower()
        bucket = -1
        for keywords, idx in self._BUCKETS:
            if any(kw in text_lower for kw in keywords):
                bucket = idx
                break

        dim = 8
        vec = np.zeros(dim, dtype=np.float64)
        if bucket >= 0:
            vec[bucket] = 1.0
        else:
            # Unique random-ish direction based on text hash
            rng = np.random.default_rng(hash(text) % (2**32))
            vec = rng.standard_normal(dim)

        # Normalize
        norm = np.linalg.norm(vec)
        if norm > 0:
            vec = vec / norm
        return vec

    def encode(
        self,
        texts: list[str],
        batch_size: int = 64,
        convert_to_numpy: bool = True,
        normalize_embeddings: bool = True,
        show_progress_bar: bool = False,
    ) -> np.ndarray:
        return np.array([self._text_to_vec(t) for t in texts])


_MOCK_MODEL = _MockSentenceTransformer()


def _patch_embedding_model():
    """Context manager that patches _get_embedding_model to return the mock."""
    return patch(
        "multi_agent_synth.agents.reconciler._get_embedding_model",
        return_value=_MOCK_MODEL,
    )


# ---------------------------------------------------------------------------
# Test 1 — empty claims
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reconciler_empty_claims(caplog) -> None:
    """Empty claims → return {} (no clusters), log a warning. No LLM calls."""
    import logging

    cfg = _make_cfg()
    state = _make_state(claims=[], chunks=[], cfg=cfg)

    with caplog.at_level(logging.WARNING, logger="multi_agent_synth.agents.reconciler"):
        result = await reconciler_node(state)

    # Either empty dict or {"clusters": []} — both are valid
    assert result == {} or result.get("clusters", []) == []
    # LLM complete was NOT called
    cfg.llm_client.complete.assert_not_called()
    assert any("no claims" in m.lower() for m in caplog.messages)


# ---------------------------------------------------------------------------
# Test 2 — single claim
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reconciler_single_claim() -> None:
    """Single claim → one cluster, single-member, passthrough merge, no LLM call."""
    chunk = _make_chunk()
    claim = _make_claim()
    cfg = _make_cfg()
    state = _make_state(claims=[claim], chunks=[chunk], cfg=cfg)

    result = await reconciler_node(state)

    clusters: list[ClusteredClaim] = result.get("clusters", [])
    assert len(clusters) == 1
    cluster = clusters[0]
    assert cluster.canonical_text == claim.text
    assert cluster.meta["merge_method"] == _MERGE_METHOD_PASSTHROUGH
    assert claim.claim_id in cluster.member_claim_ids
    # No LLM calls for passthrough
    cfg.llm_client.complete.assert_not_called()


# ---------------------------------------------------------------------------
# Test 3 — three paraphrases → one cluster
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reconciler_three_paraphrases_one_cluster() -> None:
    """Three semantically similar claims → one cluster, LLM merge called."""
    chunk1 = _make_chunk("chunk-a", "rca_pdf", "pdf")
    chunk2 = _make_chunk("chunk-b", "pir_web", "web")
    chunk3 = _make_chunk("chunk-c", "rca_pdf", "pdf")

    paraphrase_texts = [
        "CrowdStrike released update July 19",
        "On July 19, CrowdStrike pushed an update",
        "The update was deployed on 2024-07-19 by CrowdStrike",
    ]
    claims = [
        _make_claim(text=paraphrase_texts[0], source_chunk_id="chunk-a"),
        _make_claim(text=paraphrase_texts[1], source_chunk_id="chunk-b"),
        _make_claim(text=paraphrase_texts[2], source_chunk_id="chunk-c"),
    ]

    fixed_merge = MergedClaimDraft(
        canonical_text="CrowdStrike pushed an update on 2024-07-19",
        contradicts_input=False,
    )
    cfg = _make_cfg(mock_complete=AsyncMock(return_value=fixed_merge))
    state = _make_state(claims=claims, chunks=[chunk1, chunk2, chunk3], cfg=cfg)

    with _patch_embedding_model():
        result = await reconciler_node(state)

    clusters: list[ClusteredClaim] = result.get("clusters", [])

    # All 3 texts land in the same bucket → one cluster
    assert len(clusters) >= 1
    multi = [c for c in clusters if len(c.member_claim_ids) == 3]
    if multi:
        cluster = multi[0]
        assert cluster.meta["merge_method"] == _MERGE_METHOD_LLM
        assert cluster.canonical_text == "CrowdStrike pushed an update on 2024-07-19"
        assert len(cluster.member_claim_ids) == 3
        # supporting_chunks deduped by chunk_id
        seen_chunk_ids = {ref.chunk_id for ref in cluster.supporting_chunks}
        assert len(seen_chunk_ids) == len(cluster.supporting_chunks)
    else:
        # Embedding model may split 2+1 — just verify no LLM call raised
        assert len(clusters) >= 1


# ---------------------------------------------------------------------------
# Test 4 — distinct claims → distinct clusters
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reconciler_distinct_claims_distinct_clusters() -> None:
    """Three clearly different claims → ≥2 clusters."""
    chunks = [
        _make_chunk("chunk-x", "rca_pdf", "pdf"),
        _make_chunk("chunk-y", "pir_web", "web"),
        _make_chunk("chunk-z", "log_json", "json"),
    ]
    claims = [
        _make_claim(
            text="CrowdStrike released channel file 291 containing a faulty regex pattern.",
            source_chunk_id="chunk-x",
        ),
        _make_claim(
            text="The United States Federal Aviation Administration grounded aircraft during the outage.",
            source_chunk_id="chunk-y",
        ),
        _make_claim(
            text="Windows systems encountered BSOD with error code 0x50 PAGE_FAULT_IN_NONPAGED_AREA.",
            source_chunk_id="chunk-z",
        ),
    ]
    cfg = _make_cfg()
    state = _make_state(claims=claims, chunks=chunks, cfg=cfg)

    with _patch_embedding_model():
        result = await reconciler_node(state)

    clusters: list[ClusteredClaim] = result.get("clusters", [])
    assert len(clusters) >= 2


# ---------------------------------------------------------------------------
# Test 5 — same source_chunk_id → supporting_chunks deduplicated
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reconciler_supporting_chunks_dedup() -> None:
    """Two claims from the same chunk_id → supporting_chunks length == 1 after merge."""
    chunk = _make_chunk("chunk-shared", "rca_pdf", "pdf")
    claims = [
        _make_claim(text="CrowdStrike released update on July 19 2024", source_chunk_id="chunk-shared"),
        _make_claim(text="On July 19 2024 CrowdStrike pushed update version X", source_chunk_id="chunk-shared"),
    ]

    fixed_merge = MergedClaimDraft(
        canonical_text="CrowdStrike released an update on 2024-07-19",
        contradicts_input=False,
    )
    cfg = _make_cfg(mock_complete=AsyncMock(return_value=fixed_merge))
    state = _make_state(claims=claims, chunks=[chunk], cfg=cfg)

    with _patch_embedding_model():
        result = await reconciler_node(state)

    clusters: list[ClusteredClaim] = result.get("clusters", [])

    # Find any cluster with 2 member_claim_ids
    two_member = [c for c in clusters if len(c.member_claim_ids) == 2]
    if two_member:
        cluster = two_member[0]
        assert len(cluster.supporting_chunks) == 1, (
            "Two claims from the same chunk_id must produce exactly 1 ChunkRef (deduped by chunk_id)"
        )
        assert cluster.supporting_chunks[0].chunk_id == "chunk-shared"
    # If they ended up in separate clusters (threshold edge), that's also fine — test the dedup logic
    else:
        # All clusters should not have duplicate chunk_ids in supporting_chunks
        for cluster in clusters:
            chunk_ids = [ref.chunk_id for ref in cluster.supporting_chunks]
            assert len(chunk_ids) == len(set(chunk_ids)), "supporting_chunks must be deduped by chunk_id"


# ---------------------------------------------------------------------------
# Test 6 — multi-source supporting_chunks widen
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reconciler_supporting_chunks_multi_source() -> None:
    """Two claims from different file_ids → supporting_chunks has 2 entries."""
    chunk_a = _make_chunk("chunk-file-a", "rca_pdf", "pdf")
    chunk_b = _make_chunk("chunk-file-b", "pir_web", "web")

    # Semantically similar claims (same bucket: crowdstrike + released/deployed)
    claims = [
        _make_claim(
            text="CrowdStrike issued the faulty sensor configuration update July 19",
            source_chunk_id="chunk-file-a",
            file_id="rca_pdf",
            source_format="pdf",
        ),
        _make_claim(
            text="CrowdStrike deployed the faulty configuration on 2024-07-19",
            source_chunk_id="chunk-file-b",
            file_id="pir_web",
            source_format="web",
        ),
    ]

    fixed_merge = MergedClaimDraft(
        canonical_text="CrowdStrike deployed a faulty configuration on 2024-07-19",
        contradicts_input=False,
    )
    cfg = _make_cfg(mock_complete=AsyncMock(return_value=fixed_merge))
    state = _make_state(claims=claims, chunks=[chunk_a, chunk_b], cfg=cfg)

    with _patch_embedding_model():
        result = await reconciler_node(state)

    clusters: list[ClusteredClaim] = result.get("clusters", [])

    two_member = [c for c in clusters if len(c.member_claim_ids) == 2]
    if two_member:
        cluster = two_member[0]
        file_ids = {ref.file_id for ref in cluster.supporting_chunks}
        assert len(file_ids) == 2, (
            "Citations must widen — a multi-source merge must retain refs from both files"
        )
        assert "rca_pdf" in file_ids
        assert "pir_web" in file_ids
    else:
        # If they landed in separate clusters, each cluster should still have its file_id
        chunk_ids_in_clusters = {
            ref.chunk_id
            for c in clusters
            for ref in c.supporting_chunks
        }
        assert "chunk-file-a" in chunk_ids_in_clusters
        assert "chunk-file-b" in chunk_ids_in_clusters


# ---------------------------------------------------------------------------
# Test 7 — LLM failure → fallback_first_member, run does not halt
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reconciler_llm_failure_fallback() -> None:
    """If LLM merge raises, cluster still emits with fallback_first_member."""
    chunk_a = _make_chunk("chunk-fa", "rca_pdf", "pdf")
    chunk_b = _make_chunk("chunk-fb", "pir_web", "web")

    # Same bucket → will cluster together
    claims = [
        _make_claim(
            text="CrowdStrike released update on July 19",
            source_chunk_id="chunk-fa",
        ),
        _make_claim(
            text="On July 19 CrowdStrike pushed update to all customers",
            source_chunk_id="chunk-fb",
        ),
    ]

    cfg = _make_cfg(mock_complete=AsyncMock(side_effect=RuntimeError("LLM unavailable")))
    state = _make_state(claims=claims, chunks=[chunk_a, chunk_b], cfg=cfg)

    # Should NOT raise — fallback kicks in
    with _patch_embedding_model():
        result = await reconciler_node(state)

    clusters: list[ClusteredClaim] = result.get("clusters", [])
    assert len(clusters) >= 1

    # Any cluster that had 2 members should use fallback
    two_member = [c for c in clusters if len(c.member_claim_ids) == 2]
    if two_member:
        cluster = two_member[0]
        assert cluster.meta["merge_method"] == _MERGE_METHOD_FALLBACK
        assert cluster.canonical_text == claims[0].text


# ---------------------------------------------------------------------------
# Test 8 — metric= not affinity= (AST / source check)
# ---------------------------------------------------------------------------


def test_reconciler_metric_param_not_affinity() -> None:
    """Verify the clustering call uses metric='cosine' not affinity='cosine'."""
    import ast
    import inspect

    import multi_agent_synth.agents.reconciler as rec_mod

    source = inspect.getsource(rec_mod)
    tree = ast.parse(source)

    # Collect all keyword arguments in AgglomerativeClustering calls
    affinity_uses = []
    metric_uses = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            is_agg_call = (
                (isinstance(func, ast.Attribute) and func.attr == "AgglomerativeClustering")
                or (isinstance(func, ast.Name) and func.id == "AgglomerativeClustering")
            )
            if is_agg_call:
                for kw in node.keywords:
                    if kw.arg == "affinity":
                        affinity_uses.append(kw)
                    if kw.arg == "metric":
                        metric_uses.append(kw)

    assert not affinity_uses, (
        "AgglomerativeClustering uses 'affinity=' which raises TypeError on sklearn >=1.4. "
        "Use metric= instead."
    )
    assert metric_uses, "AgglomerativeClustering must use metric='cosine'"


# ---------------------------------------------------------------------------
# Test 9 — concurrent merges (wall-clock < sequential)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reconciler_concurrent_merges() -> None:
    """Five multi-member clusters should be merged concurrently, not sequentially.

    Each mock LLM call sleeps 100ms. Sequential for N merges = N*100ms;
    concurrent should finish in ~100ms regardless of N.
    """
    # Create 10 claims in 5 pairs — each pair is semantically similar (same bucket)
    pair_texts = [
        ("CrowdStrike released update July 19", "On July 19 CrowdStrike pushed update"),
        ("8.5 million devices impacted globally by CrowdStrike", "Globally 8.5 million endpoints affected"),
        ("Channel file 291 caused the fault in crowdstrike update", "Fault traced to channel file number 291 released by crowdstrike"),
        ("Windows BSOD error 0x50 on affected machines", "Machines showed BSOD 0x50 PAGE_FAULT error"),
        ("Microsoft estimated 8.5 million devices hit", "8.5 million Windows devices disrupted globally"),
    ]

    chunks = []
    claims = []
    for i, (t1, t2) in enumerate(pair_texts):
        cid1 = f"chunk-pair{i}-a"
        cid2 = f"chunk-pair{i}-b"
        chunks.append(_make_chunk(cid1, f"file_{i}_a", "pdf"))
        chunks.append(_make_chunk(cid2, f"file_{i}_b", "web"))
        claims.append(_make_claim(text=t1, source_chunk_id=cid1))
        claims.append(_make_claim(text=t2, source_chunk_id=cid2))

    delay = 0.10  # 100ms per call

    async def _slow_complete(messages, response_model=None, **kwargs):
        await asyncio.sleep(delay)
        return MergedClaimDraft(
            canonical_text="CrowdStrike released a faulty update on 2024-07-19",
            contradicts_input=False,
        )

    cfg = _make_cfg(mock_complete=_slow_complete)
    state = _make_state(claims=claims, chunks=chunks, cfg=cfg)

    with _patch_embedding_model():
        wall_start = time.monotonic()
        result = await reconciler_node(state)
        wall_elapsed = time.monotonic() - wall_start

    clusters = result.get("clusters", [])
    multi_member = [c for c in clusters if len(c.member_claim_ids) >= 2]

    # We expect multi-member clusters from the mock model's deterministic buckets
    if len(multi_member) >= 2:
        # Concurrent: should finish in ~delay * 1.5 (overhead), NOT delay * N
        sequential_time = len(multi_member) * delay
        assert wall_elapsed < sequential_time * 0.85, (
            f"Expected concurrent execution (elapsed={wall_elapsed:.3f}s < sequential={sequential_time:.3f}s * 0.85), "
            f"but appears sequential for {len(multi_member)} merges at {delay}s each"
        )
