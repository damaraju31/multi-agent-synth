"""Tests for 3-tier RunConfig routing.

Covers:
- client_for("simple"), ("complex"), ("complex_with_citations") return distinct clients.
- All three tiers fall back to llm_client when tier-specific clients are absent.
- Existing 2-tier tests still pass with the new third field (backward-compat).
"""

from __future__ import annotations

from unittest.mock import MagicMock

from multi_agent_synth.graph import RunConfig
from multi_agent_synth.llm.cost import CostTracker


def _make_mock_client(model_id: str) -> MagicMock:
    client = MagicMock()
    client.model = model_id
    return client


def _make_minimal_cfg(**overrides: object) -> RunConfig:
    defaults: dict = {
        "run_id": "test",
        "cost_tracker": CostTracker(),
        "trace_writer": None,
        "cache": None,
        "llm_client": _make_mock_client("default-model"),
        "checkpointer": None,
    }
    defaults.update(overrides)
    return RunConfig(**defaults)


def test_runconfig_three_tier_routing() -> None:
    """All three distinct tier-specific clients are returned correctly."""
    simple = _make_mock_client("gemini-flash")
    complex_ = _make_mock_client("gemini-pro")
    citations = _make_mock_client("anthropic-sonnet")

    cfg = _make_minimal_cfg(
        llm_simple=simple,
        llm_complex=complex_,
        llm_complex_with_citations=citations,
    )

    assert cfg.client_for("simple") is simple
    assert cfg.client_for("complex") is complex_
    assert cfg.client_for("complex_with_citations") is citations


def test_runconfig_three_tier_falls_back_to_default() -> None:
    """When no tier-specific clients are set, all tiers fall back to llm_client."""
    default = _make_mock_client("default-model")
    cfg = _make_minimal_cfg(llm_client=default)

    assert cfg.llm_simple is None
    assert cfg.llm_complex is None
    assert cfg.llm_complex_with_citations is None

    assert cfg.client_for("simple") is default
    assert cfg.client_for("complex") is default
    assert cfg.client_for("complex_with_citations") is default


def test_runconfig_partial_override_citations_only() -> None:
    """Only citations tier set — simple and complex fall back to default."""
    default = _make_mock_client("default-model")
    citations = _make_mock_client("anthropic-sonnet")
    cfg = _make_minimal_cfg(llm_client=default, llm_complex_with_citations=citations)

    assert cfg.client_for("simple") is default
    assert cfg.client_for("complex") is default
    assert cfg.client_for("complex_with_citations") is citations


def test_runconfig_partial_override_simple_and_complex_without_citations() -> None:
    """Simple and complex set but not citations — citations falls back to default."""
    default = _make_mock_client("default-model")
    simple = _make_mock_client("gemini-flash")
    complex_ = _make_mock_client("gemini-pro")
    cfg = _make_minimal_cfg(llm_client=default, llm_simple=simple, llm_complex=complex_)

    assert cfg.client_for("simple") is simple
    assert cfg.client_for("complex") is complex_
    assert cfg.client_for("complex_with_citations") is default
