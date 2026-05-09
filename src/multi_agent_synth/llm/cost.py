"""Per-run LLM cost tracker with warn and hard-halt thresholds."""

import logging
from typing import Any

logger = logging.getLogger(__name__)

WARN_THRESHOLDS_USD: list[float] = [5.0, 15.0, 25.0]
HARD_HALT_USD: float = 50.0

# Pricing table: model_id -> (prompt_per_mtok, completion_per_mtok)
# claude-opus-4-7 pricing from verification-2026-05-08-summary.md D1.
# gpt-5.5-2026-04-23 and gemini-2.5-pro are reasonable estimates.
PRICING: dict[str, tuple[float, float]] = {
    "claude-opus-4-7": (5.0, 25.0),
    "claude-sonnet-4-6": (3.0, 15.0),
    "claude-haiku-4-5-20251001": (1.0, 5.0),      # Haiku 4.5 dated model ID
    "claude-haiku-4-5": (1.0, 5.0),               # Haiku 4.5 alias without date suffix
    "gpt-5.5-2026-04-23": (3.0, 15.0),
    "gemini-2.5-pro": (1.25, 5.0),                # Gemini 2.5 Pro GA
    "gemini-2.5-flash": (0.30, 1.20),             # Gemini 2.5 Flash (simple tier)
    "gemini-2.5-flash-preview-04-17": (0.30, 1.20),  # Flash preview variant
    "gemini-3.1-pro-preview": (1.25, 5.0),        # Preview pricing — same as 2.5 Pro
}


class BudgetExceededError(RuntimeError):
    """Raised when cumulative LLM spend crosses the hard-halt threshold."""


def compute_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    """Return cost in USD for a single LLM call using the PRICING table.

    Call sites in production:
      - AnthropicClient.complete() raw path and complete_with_citations(): raw
        SDK calls don't surface _hidden_params, so cost is computed here from
        response.usage.
      - LiteLLMClient.complete() Instructor path: LiteLLM does not surface
        response_cost on the Instructor-wrapped path; we recover tokens via
        extract_tokens_from_instructor() and call this.
      - LiteLLMClient.complete() plain path uses LiteLLM's response_cost first
        and only falls through to this function when response_cost is absent.

    Strips provider prefixes used by LiteLLM (e.g. "gemini/gemini-2.5-flash" → "gemini-2.5-flash")
    before looking up in PRICING. If the model is not in PRICING, logs a warning and returns 0.0.
    """
    # Strip provider prefix (e.g. "gemini/", "anthropic/", "openai/")
    bare = model.split("/", 1)[1] if "/" in model else model
    if bare not in PRICING:
        logger.warning("No pricing entry for model=%r — cost not tracked for this call.", bare)
        return 0.0
    prompt_per_mtok, completion_per_mtok = PRICING[bare]
    return (prompt_tokens / 1_000_000) * prompt_per_mtok + (
        completion_tokens / 1_000_000
    ) * completion_per_mtok


class CostTracker:
    """Accumulate LLM call costs for a single pipeline run.

    Warn at $5 / $15 / $25. Hard-halt (raise BudgetExceededError) at $50
    by default; the cap is configurable via COST_CAP_USD. Warnings are
    informational; the hard-halt is enforced as runaway-bug insurance.
    """

    def __init__(self, cap_usd: float = HARD_HALT_USD) -> None:
        self._cap_usd = cap_usd
        self._total_usd: float = 0.0
        self._warned: set[float] = set()
        self.call_log: list[dict[str, Any]] = []

    @property
    def total_usd(self) -> float:
        """Return cumulative cost for this run."""
        return self._total_usd

    def check_cap_or_raise(self) -> None:
        """Raise BudgetExceededError if the cumulative cost is at or beyond the cap.

        Call this BEFORE each LLM API call so over-budget runs do not incur
        the per-call cost just to discover the cap was already exceeded.
        """
        if self._total_usd >= self._cap_usd:
            raise BudgetExceededError(
                f"LLM cost cap exceeded: cumulative ${self._total_usd:.4f} "
                f">= cap ${self._cap_usd:.2f}. Halting to prevent runaway spend."
            )

    def record_call(
        self,
        model: str,
        agent_role: str,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: float,
        cache_hit: bool = False,
    ) -> None:
        """Record a single LLM call and check cost thresholds.

        Raises BudgetExceededError if total crosses the cap.
        """
        self._total_usd += cost_usd
        self.call_log.append(
            {
                "model": model,
                "agent_role": agent_role,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "cost_usd": cost_usd,
                "cache_hit": cache_hit,
                "total_usd_after": self._total_usd,
            }
        )

        for threshold in sorted(WARN_THRESHOLDS_USD):
            if threshold not in self._warned and self._total_usd >= threshold:
                logger.warning(
                    "LLM cost warning: cumulative spend $%.4f has crossed $%.2f threshold.",
                    self._total_usd,
                    threshold,
                )
                self._warned.add(threshold)

        if self._total_usd >= self._cap_usd:
            raise BudgetExceededError(
                f"LLM cost cap exceeded: cumulative ${self._total_usd:.4f} >= cap ${self._cap_usd:.2f}. "
                "Halting to prevent runaway spend."
            )

    def summary(self) -> dict[str, Any]:
        """Return per-model, per-role cost breakdown dict."""
        by_model: dict[str, dict[str, Any]] = {}
        by_role: dict[str, dict[str, Any]] = {}
        cache_hits = 0

        for entry in self.call_log:
            m = entry["model"]
            r = entry["agent_role"]
            c = entry["cost_usd"]

            if m not in by_model:
                by_model[m] = {"calls": 0, "cost_usd": 0.0}
            by_model[m]["calls"] += 1
            by_model[m]["cost_usd"] += c

            if r not in by_role:
                by_role[r] = {"calls": 0, "cost_usd": 0.0}
            by_role[r]["calls"] += 1
            by_role[r]["cost_usd"] += c

            if entry.get("cache_hit"):
                cache_hits += 1

        return {
            "total_usd": self._total_usd,
            "calls": len(self.call_log),
            "by_model": by_model,
            "by_role": by_role,
            "cache_hits": cache_hits,
        }
