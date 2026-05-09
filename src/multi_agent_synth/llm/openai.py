"""OpenAI LLM client wrapping the openai SDK via Instructor."""

from typing import Any

from multi_agent_synth.cache.protocol import Cache
from multi_agent_synth.llm.cost import CostTracker


class OpenAIClient:
    """Async OpenAI client with Instructor structured-output support.

    Default model: gpt-5.5-2026-04-23.
    Full implementation deferred to Block G (provider fallbacks).
    """

    def __init__(
        self,
        model: str = "gpt-5.5-2026-04-23",
        cost_tracker: CostTracker | None = None,
        cache: Cache | None = None,
    ) -> None:
        self._model = model
        self._cost_tracker = cost_tracker
        self._cache = cache

    @property
    def model(self) -> str:
        """Return the configured model ID."""
        return self._model

    async def complete(
        self,
        messages: list[dict[str, Any]],
        response_model: type | None = None,
        **kwargs: Any,
    ) -> Any:
        """Call OpenAI completions API, record cost, return response."""
        raise NotImplementedError("Block G — provider fallbacks")
