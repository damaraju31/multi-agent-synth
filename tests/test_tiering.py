"""Tests for per-task-tier model selection wired into RunConfig.

Covers:
- client_for("simple") returns llm_simple when set.
- client_for("complex") returns llm_complex when set.
- Both fall back to llm_client when tier-specific clients are not set.
- PRICING table has entries for the new models.
"""

from __future__ import annotations

from unittest.mock import MagicMock

from multi_agent_synth.graph import RunConfig
from multi_agent_synth.llm.cost import CostTracker, compute_cost


def _make_mock_client(model_id: str) -> MagicMock:
    """Return a mock object that passes isinstance(x, LLMClient) checks via duck typing."""
    client = MagicMock()
    client.model = model_id
    return client


def _make_minimal_cfg(**overrides) -> RunConfig:
    """Build a minimal RunConfig for tiering tests."""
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


# ---------------------------------------------------------------------------
# client_for — tier-specific path
# ---------------------------------------------------------------------------


def test_runconfig_client_for_returns_tier_client() -> None:
    """When llm_simple and llm_complex are both set, client_for routes correctly."""
    simple = _make_mock_client("haiku-model")
    complex_ = _make_mock_client("sonnet-model")
    cfg = _make_minimal_cfg(llm_simple=simple, llm_complex=complex_)

    assert cfg.client_for("simple") is simple, "client_for('simple') should return llm_simple"
    assert cfg.client_for("complex") is complex_, "client_for('complex') should return llm_complex"


def test_runconfig_client_for_falls_back_to_default() -> None:
    """When neither llm_simple nor llm_complex is set, both tiers fall back to llm_client.

    This is the mock-LLM path used by CI tests and the --mock-llm flag.
    """
    default = _make_mock_client("default-model")
    cfg = _make_minimal_cfg(llm_client=default)

    # Neither tier-specific client is set (default is None for both)
    assert cfg.llm_simple is None
    assert cfg.llm_complex is None

    assert cfg.client_for("simple") is default, "simple tier should fall back to llm_client"
    assert cfg.client_for("complex") is default, "complex tier should fall back to llm_client"


def test_runconfig_client_for_partial_override_simple_only() -> None:
    """Setting only llm_simple leaves llm_complex falling back to llm_client."""
    default = _make_mock_client("default-model")
    simple = _make_mock_client("haiku-model")
    cfg = _make_minimal_cfg(llm_client=default, llm_simple=simple)

    assert cfg.client_for("simple") is simple
    assert cfg.client_for("complex") is default


def test_runconfig_client_for_partial_override_complex_only() -> None:
    """Setting only llm_complex leaves llm_simple falling back to llm_client."""
    default = _make_mock_client("default-model")
    complex_ = _make_mock_client("sonnet-model")
    cfg = _make_minimal_cfg(llm_client=default, llm_complex=complex_)

    assert cfg.client_for("simple") is default
    assert cfg.client_for("complex") is complex_


# ---------------------------------------------------------------------------
# PRICING table — new model entries
# ---------------------------------------------------------------------------


def test_pricing_table_has_haiku_4_5_dated() -> None:
    cost = compute_cost("claude-haiku-4-5-20251001", 1_000_000, 1_000_000)
    assert cost > 0, "claude-haiku-4-5-20251001 should have a non-zero pricing entry"
    # $1/MTok input + $5/MTok output = $6 for 1M+1M tokens
    assert abs(cost - 6.0) < 0.001, f"Unexpected cost: {cost}"


def test_pricing_table_has_haiku_4_5_alias() -> None:
    cost = compute_cost("claude-haiku-4-5", 1_000_000, 1_000_000)
    assert cost > 0, "claude-haiku-4-5 alias should have a non-zero pricing entry"
    assert abs(cost - 6.0) < 0.001, f"Unexpected cost: {cost}"


def test_pricing_table_has_sonnet_4_6() -> None:
    cost = compute_cost("claude-sonnet-4-6", 1_000_000, 1_000_000)
    assert cost > 0, "claude-sonnet-4-6 should have a non-zero pricing entry"
    # $3/MTok input + $15/MTok output = $18 for 1M+1M tokens
    assert abs(cost - 18.0) < 0.001, f"Unexpected cost: {cost}"
