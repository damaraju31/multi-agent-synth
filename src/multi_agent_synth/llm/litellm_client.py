"""LiteLLM-backed LLM client. Routes to any provider via LiteLLM's unified API.

Used for Gemini Flash (simple tier) and Gemini 3.1 Pro (complex tier).
The Citations-mode Synthesizer call uses AnthropicClient directly — LiteLLM
flattens Anthropic Citations metadata into provider_specific_fields, breaking
the per-block parser. See docs/research/litellm-eval-2026-05-08.md §A1.
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any

import instructor
import litellm
from pydantic import BaseModel

from multi_agent_synth.cache.protocol import Cache
from multi_agent_synth.llm.cost import CostTracker, compute_cost
from multi_agent_synth.llm.utils import extract_tokens_from_instructor
from multi_agent_synth.trace.events import LLMCallEvent

logger = logging.getLogger(__name__)

# Silence LiteLLM's verbose success-message logging — we use our own.
litellm.suppress_debug_info = True


class LiteLLMClient:
    """Async LLM client routing through LiteLLM. Citations call NOT supported here.

    Uses LiteLLM's acompletion for plain calls and instructor.from_provider("litellm/...")
    for structured-output calls. LiteLLM's internal cache is disabled on every call —
    our Cache Protocol (DiskCache) is the sole caching layer.

    API key routing: LiteLLM's Gemini backend reads GEMINI_API_KEY (canonical) and
    GOOGLE_API_KEY (legacy) from os.environ via its internal get_secret_str() helper.
    The generic api_key kwarg to acompletion() does NOT reach the gemini_api_key
    parameter in the Vertex AI handler. When api_key is supplied to __init__, we
    set BOTH env vars via os.environ.setdefault() so any existing shell-set value
    is never clobbered.

    Process-global side effect: the env-var injection leaks across test
    isolation boundaries. Tests with different keys must monkeypatch
    os.environ explicitly to avoid first-run-wins behavior. A cleaner long-term
    fix is an upstream LiteLLM patch accepting api_key= per call.
    """

    def __init__(
        self,
        model: str,
        cost_tracker: CostTracker | None = None,
        cache: Cache | None = None,
        api_key: str | None = None,
        trace_writer: Any | None = None,
        run_id: str = "",
    ) -> None:
        self._model = model
        self._cost_tracker = cost_tracker
        self._cache = cache
        self._api_key = api_key
        self._trace_writer = trace_writer
        self._run_id = run_id
        self._instructor_client: Any | None = None  # lazy-init on first use

        # For Gemini models: LiteLLM reads GEMINI_API_KEY (canonical) and
        # GOOGLE_API_KEY (legacy compat) from os.environ via get_secret_str().
        # The api_key kwarg to litellm.acompletion does not reach Gemini's
        # gemini_api_key handler, so set the env vars directly here.
        # Only sets if not already present to avoid clobbering a shell-set value.
        if api_key and model.startswith("gemini/"):
            os.environ.setdefault("GEMINI_API_KEY", api_key)
            os.environ.setdefault("GOOGLE_API_KEY", api_key)

    @property
    def model(self) -> str:
        return self._model

    def _get_instructor_client(self) -> Any:
        """Return or build the Instructor async client wrapping LiteLLM.

        Mode selection: Gemini's tool_use surface via LiteLLM returns empty
        choices on most structured-extraction prompts (live-tested 2026-05-08:
        Mode.TOOLS returned `choices=[]` on dense-text RCA chunks; Mode.JSON
        returned valid output on the same input). Use Mode.JSON for gemini/*;
        keep Mode.TOOLS as the default for everything else.
        """
        if self._instructor_client is None:
            mode = (
                instructor.Mode.JSON
                if self._model.startswith("gemini/")
                else instructor.Mode.TOOLS
            )
            self._instructor_client = instructor.from_provider(
                f"litellm/{self._model}",
                mode=mode,
                async_client=True,
            )
        return self._instructor_client

    async def complete(
        self,
        messages: list[dict[str, Any]],
        response_model: type[BaseModel] | None = None,
        agent_role: str = "unknown",
        cache_key: str | None = None,
        max_tokens: int = 1024,
        **kwargs: Any,
    ) -> Any:
        """Call LiteLLM (any provider), record cost, return response.

        Args:
            messages: Chat messages in OpenAI format.
            response_model: If provided, uses Instructor for structured output.
            agent_role: Label for cost tracking (e.g. "researcher").
            cache_key: Optional cache key for DiskCache lookup/write.
            max_tokens: Max completion tokens.
            **kwargs: Passed through to litellm.acompletion or instructor client.
        """
        # 1. Cache hit check
        if self._cache is not None and cache_key is not None:
            cached = await self._cache.get(cache_key)
            if cached is not None:
                if self._cost_tracker is not None:
                    self._cost_tracker.record_call(
                        model=self._model,
                        agent_role=agent_role,
                        prompt_tokens=0,
                        completion_tokens=0,
                        cost_usd=0.0,
                        cache_hit=True,
                    )
                await self._emit_llm_call_event(
                    agent_role=agent_role,
                    prompt_tokens=0,
                    completion_tokens=0,
                    cost_usd=0.0,
                    cache_hit=True,
                )
                if response_model is not None:
                    try:
                        data = json.loads(cached) if isinstance(cached, str) else cached
                        return response_model.model_validate(data)  # type: ignore[attr-defined]
                    except Exception:
                        pass  # corrupted entry — fall through to live call
                return cached

        # 2. Pre-call cap check — raise before incurring further cost on an over-budget run.
        if self._cost_tracker is not None:
            self._cost_tracker.check_cap_or_raise()

        # 3. Live call
        result: Any
        serialized: str
        try:
            if response_model is not None:
                client = self._get_instructor_client()
                result = await client.chat.completions.create(
                    model=self._model,
                    messages=messages,
                    response_model=response_model,
                    max_tokens=max_tokens,
                    **kwargs,
                )
                # Read real token counts from result._raw_response.usage when
                # Instructor surfaces it (verified live: LiteLLM ModelResponse
                # exposes usage.prompt_tokens / usage.completion_tokens).
                # Fall back to byte-count estimate when _raw_response is absent.
                prompt_tokens, completion_tokens = extract_tokens_from_instructor(result)
                if prompt_tokens == 0 and completion_tokens == 0:
                    prompt_tokens = sum(len(str(m)) for m in messages) // 4
                    completion_tokens = max_tokens // 4
                cost = compute_cost(self._model, prompt_tokens, completion_tokens)
                if self._cost_tracker is not None:
                    self._cost_tracker.record_call(
                        model=self._model,
                        agent_role=agent_role,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        cost_usd=cost,
                        cache_hit=False,
                    )
                await self._emit_llm_call_event(
                    agent_role=agent_role,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    cost_usd=cost,
                    cache_hit=False,
                )
                serialized = result.model_dump_json()

            else:
                response = await litellm.acompletion(
                    model=self._model,
                    messages=messages,
                    max_tokens=max_tokens,
                    cache={"no-cache": True, "no-store": True},
                    timeout=60,         # per-call wall-clock cap (sec)
                    num_retries=2,      # LiteLLM-native 429/transient retry with backoff
                    **kwargs,
                )

                # Cost: trust LiteLLM's own figure (its model_cost dict covers
                # every model we route — verified 2026-05-08 against current
                # docs.litellm.ai/docs/completion/token_usage). If response_cost
                # is absent, log and record $0 rather than re-deriving from our
                # PRICING table — that path is dead code for known models and
                # would mask an unknown-model bug.
                hidden: dict[str, Any] = getattr(response, "_hidden_params", {}) or {}
                cost = float(hidden.get("response_cost") or 0.0)
                if cost == 0.0:
                    logger.warning(
                        "LiteLLM response_cost absent for model=%s; cost recorded as $0. "
                        "If this fires for a known model, LiteLLM may have dropped its "
                        "pricing entry — investigate before trusting the audit.",
                        self._model,
                    )

                usage = getattr(response, "usage", None)
                pt = getattr(usage, "prompt_tokens", 0) or 0
                ct = getattr(usage, "completion_tokens", 0) or 0
                if self._cost_tracker is not None:
                    self._cost_tracker.record_call(
                        model=self._model,
                        agent_role=agent_role,
                        prompt_tokens=pt,
                        completion_tokens=ct,
                        cost_usd=cost,
                        cache_hit=False,
                    )
                await self._emit_llm_call_event(
                    agent_role=agent_role,
                    prompt_tokens=pt,
                    completion_tokens=ct,
                    cost_usd=cost,
                    cache_hit=False,
                )

                result = response
                try:
                    serialized = json.dumps(
                        response.model_dump() if hasattr(response, "model_dump") else dict(response)
                    )
                except Exception:
                    serialized = str(response)

        except Exception as exc:
            logger.error(
                "LiteLLM call failed: model=%s agent_role=%s err=%s",
                self._model,
                agent_role,
                exc,
            )
            raise

        # 3. Cache write
        if self._cache is not None and cache_key is not None:
            try:
                await self._cache.set(cache_key, serialized)
            except Exception as cache_exc:
                logger.warning("LiteLLMClient: failed to write cache: %s", cache_exc)

        return result

    async def _emit_llm_call_event(
        self,
        agent_role: str,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: float,
        cache_hit: bool,
    ) -> None:
        """Emit an LLMCallEvent to the trace writer if configured.

        agent_role doubles as node_name in the trace — the two are 1:1
        in this codebase. Defensive on missing attrs so test fixtures
        that bypass __init__ keep working.
        """
        trace_writer = getattr(self, "_trace_writer", None)
        if trace_writer is None:
            return
        event = LLMCallEvent(
            run_id=getattr(self, "_run_id", ""),
            node_name=agent_role,
            agent_role=agent_role,
            model=self._model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost_usd,
            cache_hit=cache_hit,
            ts=time.time(),
        )
        try:
            await trace_writer.write(event)
        except Exception as trace_exc:  # noqa: BLE001
            logger.warning("LiteLLMClient: failed to write LLMCallEvent: %s", trace_exc)
