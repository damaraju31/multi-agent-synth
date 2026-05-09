"""LLM client Protocol and factory for Anthropic / OpenAI / Gemini."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from multi_agent_synth.cache.protocol import Cache
from multi_agent_synth.llm.cost import CostTracker


@runtime_checkable
class LLMClient(Protocol):
    """Minimal async LLM client interface used by all agent nodes."""

    async def complete(
        self,
        messages: list[dict[str, Any]],
        response_model: type | None = None,
        **kwargs: Any,
    ) -> Any:
        """Send a chat completion request and return the response.

        If response_model is provided, use Instructor for structured output.
        """
        ...

    @property
    def model(self) -> str:
        """Return the model identifier string."""
        ...


def get_client(
    provider: str,
    model: str,
    cost_tracker: CostTracker | None = None,
    cache: Cache | None = None,
    api_key: str | None = None,
    trace_writer: Any | None = None,
    run_id: str = "",
) -> LLMClient:
    """Factory: return an LLMClient for the given provider and model.

    provider: "anthropic" | "litellm" | "openai" | "gemini"
    api_key: explicit key override; falls back to environment variable if None.
    trace_writer: optional JsonlTraceWriter to receive LLMCallEvent per call.
    run_id: tags emitted LLMCallEvents with the current run.
    """
    if provider == "anthropic":
        from multi_agent_synth.llm.anthropic import AnthropicClient

        return AnthropicClient(
            model=model, cost_tracker=cost_tracker, cache=cache, api_key=api_key,
            trace_writer=trace_writer, run_id=run_id,
        )
    elif provider == "litellm":
        from multi_agent_synth.llm.litellm_client import LiteLLMClient

        return LiteLLMClient(
            model=model, cost_tracker=cost_tracker, cache=cache, api_key=api_key,
            trace_writer=trace_writer, run_id=run_id,
        )
    elif provider == "openai":
        from multi_agent_synth.llm.openai import OpenAIClient

        return OpenAIClient(model=model, cost_tracker=cost_tracker, cache=cache)
    elif provider == "gemini":
        # Backward-compat: route to LiteLLM with gemini/ prefix.
        # The old GeminiClient stub raised NotImplementedError; LiteLLMClient is the real impl.
        from multi_agent_synth.llm.litellm_client import LiteLLMClient

        litellm_model = model if model.startswith("gemini/") else f"gemini/{model}"
        return LiteLLMClient(
            model=litellm_model, cost_tracker=cost_tracker, cache=cache, api_key=api_key,
            trace_writer=trace_writer, run_id=run_id,
        )
    else:
        raise ValueError(f"Unknown provider: {provider!r}. Expected 'anthropic', 'litellm', 'openai', or 'gemini'.")
