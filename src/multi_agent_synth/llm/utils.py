"""Shared helpers for LLM clients.

Kept tiny. Anything that two or more clients need lives here so neither
of them ends up importing private symbols from the other.
"""

from __future__ import annotations

from typing import Any


def extract_tokens_from_instructor(result: Any) -> tuple[int, int]:
    """Extract (prompt_tokens, completion_tokens) from an Instructor result.

    Instructor stores the underlying provider response in result._raw_response.
    Two shapes are supported:
      - Anthropic native SDK: usage.input_tokens / usage.output_tokens
      - LiteLLM ModelResponse: usage.prompt_tokens / usage.completion_tokens
    Falls back to (0, 0) when usage is absent — the caller decides whether to
    estimate from message length or accept a $0 cost record.
    """
    raw = getattr(result, "_raw_response", None)
    if raw is not None and hasattr(raw, "usage"):
        usage = raw.usage
        prompt = getattr(usage, "input_tokens", None)
        completion = getattr(usage, "output_tokens", None)
        if prompt is None or completion is None:
            prompt = getattr(usage, "prompt_tokens", 0) or 0
            completion = getattr(usage, "completion_tokens", 0) or 0
        return int(prompt or 0), int(completion or 0)
    if hasattr(result, "usage"):
        usage = result.usage
        prompt = getattr(usage, "input_tokens", None) or getattr(usage, "prompt_tokens", 0) or 0
        completion = getattr(usage, "output_tokens", None) or getattr(usage, "completion_tokens", 0) or 0
        return int(prompt), int(completion)
    return 0, 0
