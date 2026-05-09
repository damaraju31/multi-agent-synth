"""Block C tests: CostTracker, DiskCacheAdapter, JsonlTraceWriter, researcher_node, build_graph."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from multi_agent_synth.agents.researcher import ClaimDraft, ResearcherOutput
from multi_agent_synth.llm.cost import BudgetExceededError, CostTracker, compute_cost
from multi_agent_synth.schemas import Chunk, Claim
from multi_agent_synth.trace.events import LLMCallEvent, NodeEvent
from multi_agent_synth.trace.jsonl_writer import JsonlTraceWriter

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_chunk(text: str = "CrowdStrike released channel file 291 on 2024-07-19.") -> Chunk:
    return Chunk(
        chunk_id="test-chunk-001",
        file_id="rca_pdf",
        source_format="pdf",
        text=text,
        span={"page": 1, "char_offset": 0},
        meta={},
    )


# ---------------------------------------------------------------------------
# CostTracker tests
# ---------------------------------------------------------------------------


def test_cost_tracker_warns_at_thresholds(caplog: pytest.LogCaptureFixture) -> None:
    tracker = CostTracker(cap_usd=100.0)
    with caplog.at_level(logging.WARNING, logger="multi_agent_synth.llm.cost"):
        # Approach $5 threshold
        tracker.record_call("claude-opus-4-7", "researcher", 100, 50, 4.99)
        assert not any("crossed $5.00" in m for m in caplog.messages)
        tracker.record_call("claude-opus-4-7", "researcher", 100, 50, 0.02)  # now > $5
        assert any("crossed $5.00" in m for m in caplog.messages)

        # Approach $15 threshold
        tracker.record_call("claude-opus-4-7", "researcher", 1000, 500, 10.0)  # now > $15
        assert any("crossed $15.00" in m for m in caplog.messages)

        # Approach $25 threshold
        tracker.record_call("claude-opus-4-7", "researcher", 1000, 500, 10.0)  # now > $25
        assert any("crossed $25.00" in m for m in caplog.messages)


def test_cost_tracker_warns_only_once_per_threshold() -> None:
    tracker = CostTracker(cap_usd=100.0)
    warned_before = set()
    tracker.record_call("claude-opus-4-7", "researcher", 0, 0, 6.0)  # crosses $5
    warned_before = set(tracker._warned)
    tracker.record_call("claude-opus-4-7", "researcher", 0, 0, 0.01)
    # _warned should not grow
    assert tracker._warned == warned_before


def test_cost_tracker_halts_at_cap() -> None:
    tracker = CostTracker(cap_usd=50.0)
    tracker.record_call("claude-opus-4-7", "researcher", 0, 0, 49.99)
    with pytest.raises(BudgetExceededError):
        tracker.record_call("claude-opus-4-7", "researcher", 0, 0, 0.02)


def test_cost_tracker_summary_structure() -> None:
    tracker = CostTracker(cap_usd=100.0)
    tracker.record_call("claude-opus-4-7", "researcher", 1000, 200, 0.01)
    tracker.record_call("claude-opus-4-7", "critic", 500, 100, 0.005)
    tracker.record_call("claude-opus-4-7", "researcher", 0, 0, 0.0, cache_hit=True)

    summary = tracker.summary()
    assert "total_usd" in summary
    assert "calls" in summary
    assert "by_model" in summary
    assert "by_role" in summary
    assert "cache_hits" in summary

    assert summary["calls"] == 3
    assert summary["cache_hits"] == 1
    assert "claude-opus-4-7" in summary["by_model"]
    assert summary["by_model"]["claude-opus-4-7"]["calls"] == 3
    assert "researcher" in summary["by_role"]
    assert "critic" in summary["by_role"]
    assert abs(summary["total_usd"] - 0.015) < 1e-9


def test_compute_cost_known_model() -> None:
    cost = compute_cost("claude-opus-4-7", prompt_tokens=1_000_000, completion_tokens=1_000_000)
    # $5/MTok prompt + $25/MTok completion = $30
    assert abs(cost - 30.0) < 1e-6


def test_compute_cost_unknown_model_returns_zero(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="multi_agent_synth.llm.cost"):
        cost = compute_cost("unknown-model-xyz", 100_000, 50_000)
    assert cost == 0.0
    assert any("No pricing entry" in m for m in caplog.messages)


# ---------------------------------------------------------------------------
# DiskCacheAdapter async tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_diskcache_adapter_get_set_has(tmp_path: Path) -> None:
    from multi_agent_synth.cache.disk import DiskCacheAdapter

    adapter = DiskCacheAdapter(directory=tmp_path / "cache")
    key = "test-key"
    assert await adapter.has(key) is False
    assert await adapter.get(key) is None

    await adapter.set(key, {"value": 42})
    assert await adapter.has(key) is True
    result = await adapter.get(key)
    assert result == {"value": 42}
    adapter.close()


@pytest.mark.asyncio
async def test_diskcache_adapter_ttl(tmp_path: Path) -> None:
    from multi_agent_synth.cache.disk import DiskCacheAdapter

    adapter = DiskCacheAdapter(directory=tmp_path / "cache_ttl")
    # TTL of 3600 seconds — just verify it doesn't crash
    await adapter.set("k", "v", ttl=3600)
    assert await adapter.get("k") == "v"
    adapter.close()


# ---------------------------------------------------------------------------
# Cache key stability test
# ---------------------------------------------------------------------------


def test_cache_key_stability() -> None:
    from multi_agent_synth.llm.anthropic import make_cache_key

    content = "CrowdStrike released channel file 291."
    key1 = make_cache_key("researcher", 1, "claude-opus-4-7", content)
    key2 = make_cache_key("researcher", 1, "claude-opus-4-7", content)
    assert key1 == key2

    # Different prompt_version → different key
    key3 = make_cache_key("researcher", 2, "claude-opus-4-7", content)
    assert key1 != key3

    # Different content → different key
    key4 = make_cache_key("researcher", 1, "claude-opus-4-7", content + " extra")
    assert key1 != key4


# ---------------------------------------------------------------------------
# JsonlTraceWriter tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_jsonl_trace_writer(tmp_path: Path) -> None:
    import time

    writer = JsonlTraceWriter(path=tmp_path / "trace.jsonl")

    events: list[NodeEvent | LLMCallEvent] = [
        NodeEvent(
            run_id="run1",
            node_name="researcher",
            start_ts=time.time(),
            end_ts=time.time() + 0.1,
            duration_ms=100.0,
            inputs_summary={"chunk_id": "c1"},
            outputs_summary={"claims_count": 3},
        ),
        LLMCallEvent(
            run_id="run1",
            node_name="researcher",
            agent_role="researcher",
            model="claude-opus-4-7",
            prompt_tokens=500,
            completion_tokens=100,
            cost_usd=0.005,
            cache_hit=False,
            ts=time.time(),
        ),
        NodeEvent(
            run_id="run1",
            node_name="reconciler",
            start_ts=time.time(),
            end_ts=time.time() + 0.2,
            duration_ms=200.0,
        ),
    ]

    for event in events:
        await writer.write(event)

    lines = (tmp_path / "trace.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    for line in lines:
        parsed = json.loads(line)
        assert "event_type" in parsed
        assert "run_id" in parsed


# ---------------------------------------------------------------------------
# researcher_node smoke test (mocked LLM)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_researcher_node_smoke(tmp_path: Path) -> None:
    """researcher_node returns Claims with correct source_chunk_id and <= 5 claims."""
    from multi_agent_synth.agents.researcher import researcher_node
    from multi_agent_synth.graph import RunConfig
    from multi_agent_synth.llm.cost import CostTracker

    chunk = _make_chunk()
    fixed_output = ResearcherOutput(
        claims=[
            ClaimDraft(text="CrowdStrike released a faulty update on 2024-07-19."),
            ClaimDraft(text="8.5 million Windows endpoints were impacted globally."),
            ClaimDraft(text="Channel File 291 caused a memory out-of-bounds read."),
        ]
    )

    # Mock LLM client
    mock_client = MagicMock()
    mock_client.model = "mock-model"
    mock_client.complete = AsyncMock(return_value=fixed_output)

    # Mock trace writer
    mock_trace = MagicMock()
    mock_trace.write = AsyncMock()

    cost_tracker = CostTracker()

    cfg = RunConfig(
        run_id="smoke_test",
        cost_tracker=cost_tracker,
        trace_writer=mock_trace,
        cache=None,
        llm_client=mock_client,
        checkpointer=MagicMock(),
        stop_after=None,
    )

    result = await researcher_node({"chunk": chunk, "config": cfg})

    claims: list[Claim] = result["claims"]
    assert len(claims) == 3
    assert len(claims) <= 5
    for claim in claims:
        assert claim.source_chunk_id == chunk.chunk_id
        assert claim.text.strip()
        assert claim.claim_id  # uuid4


# ---------------------------------------------------------------------------
# build_graph smoke test
# ---------------------------------------------------------------------------


def test_graph_compiles() -> None:
    from unittest.mock import MagicMock

    from langgraph.checkpoint.memory import MemorySaver

    from multi_agent_synth.graph import RunConfig, build_graph
    from multi_agent_synth.llm.cost import CostTracker

    mock_client = MagicMock()
    mock_client.model = "mock-model"

    cfg = RunConfig(
        run_id="compile_test",
        cost_tracker=CostTracker(),
        trace_writer=None,
        cache=None,
        llm_client=mock_client,
        checkpointer=MemorySaver(),
        stop_after=None,
    )

    graph = build_graph(cfg)
    # Verify it's a compiled graph (has ainvoke)
    assert hasattr(graph, "ainvoke")
    assert hasattr(graph, "invoke")
