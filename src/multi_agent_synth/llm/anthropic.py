"""Anthropic LLM client wrapping the anthropic SDK via Instructor."""

from __future__ import annotations

import hashlib
import json
import logging
import time
from typing import Any

import anthropic
import instructor

from multi_agent_synth.cache.protocol import Cache
from multi_agent_synth.llm.cost import CostTracker, compute_cost
from multi_agent_synth.trace.events import LLMCallEvent

logger = logging.getLogger(__name__)

# Minimum cacheable input is 4,096 tokens for claude-opus-4-7.
# Smaller inputs cause prompt-caching to silently no-op.
_ANTHROPIC_CACHE_MIN_TOKENS = 4096


class LLMProviderError(RuntimeError):
    """Raised when an Anthropic API call fails."""


class AnthropicClient:
    """Async Anthropic client with Instructor structured-output support.

    For structured extraction (response_model provided): uses Instructor via
    instructor.from_provider("anthropic/<model>", mode=instructor.Mode.TOOLS,
    async_client=True).

    For raw calls (no response_model): uses anthropic.AsyncAnthropic directly.
    Prompt caching: pass system_blocks_with_cache=[...] to enable ephemeral caching
    on specified system message blocks (minimum 4,096 tokens to take effect).
    """

    def __init__(
        self,
        model: str = "claude-opus-4-7",
        cost_tracker: CostTracker | None = None,
        cache: Cache | None = None,
        api_key: str | None = None,
        trace_writer: Any | None = None,
        run_id: str = "",
    ) -> None:
        self._model = model
        self._cost_tracker = cost_tracker
        self._cache = cache
        self._trace_writer = trace_writer
        self._run_id = run_id
        # Pass api_key explicitly when provided; otherwise falls back to ANTHROPIC_API_KEY env var.
        self._raw_client = anthropic.AsyncAnthropic(api_key=api_key) if api_key else anthropic.AsyncAnthropic()
        # Use from_anthropic with our pre-built raw_client so the api_key is shared.
        # The from_provider approach builds its own client internally without the key.
        self._instructor: instructor.AsyncInstructor = instructor.from_anthropic(
            self._raw_client,
            mode=instructor.Mode.ANTHROPIC_TOOLS,
        )

    @property
    def model(self) -> str:
        """Return the configured model ID."""
        return self._model

    async def _emit_llm_call_event(
        self,
        agent_role: str,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: float,
        cache_hit: bool,
    ) -> None:
        """Emit an LLMCallEvent to the trace writer if configured.

        Defensive on missing attrs so older test fixtures that subclass
        AnthropicClient or bypass __init__ keep working.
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
            logger.warning("AnthropicClient: failed to write LLMCallEvent: %s", trace_exc)

    async def complete(
        self,
        messages: list[dict[str, Any]],
        response_model: type | None = None,
        agent_role: str = "unknown",
        cache_key: str | None = None,
        max_tokens: int = 1024,
        system_blocks_with_cache: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> Any:
        """Call Anthropic completions API, record cost, return response.

        Args:
            messages: Chat messages in Anthropic format.
            response_model: If provided, uses Instructor for structured output (Pydantic model).
            agent_role: Label for cost tracking (e.g. "researcher").
            cache_key: If provided and self._cache is set, attempt cache lookup first.
            max_tokens: Max completion tokens.
            system_blocks_with_cache: System message blocks with cache_control injected.
                Minimum 4,096 tokens required for ephemeral caching to take effect.
            **kwargs: Passed through to the underlying API call.
        """
        # 1. Cache lookup
        if cache_key and self._cache:
            cached = await self._cache.get(cache_key)
            if cached is not None:
                if self._cost_tracker:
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
                if response_model is not None and isinstance(cached, str):
                    return response_model.model_validate(json.loads(cached))  # type: ignore[attr-defined]
                if response_model is not None and isinstance(cached, dict):
                    return response_model.model_validate(cached)  # type: ignore[attr-defined]
                return cached

        # 2. Build system arg for cached blocks
        system_arg: Any = None
        if system_blocks_with_cache:
            system_arg = [
                {**block, "cache_control": {"type": "ephemeral"}}
                for block in system_blocks_with_cache
            ]

        # 3. Pre-call cap check — runs before BOTH branches (Instructor and raw).
        # Previously only the raw branch checked; the Instructor/response_model
        # branch could skip it. Cache hits are free and already returned
        # above, so this fires only on live calls.
        if self._cost_tracker is not None:
            self._cost_tracker.check_cap_or_raise()

        # 4. Dispatch
        try:
            if response_model is not None:
                # Instructor structured output via TOOLS mode
                call_kwargs: dict[str, Any] = {
                    "model": self._model,   # required when using from_anthropic (not baked in)
                    "response_model": response_model,
                    "messages": messages,
                    "max_tokens": max_tokens,
                    "max_retries": 2,
                    **kwargs,
                }
                if system_arg is not None:
                    call_kwargs["system"] = system_arg

                result = await self._instructor.chat.completions.create(**call_kwargs)

                # Instructor with Anthropic SDK wraps usage — extract from the raw response
                # stored in result._raw_response if available, else estimate from model pricing.
                prompt_tokens, completion_tokens = _extract_tokens_from_instructor(result)
                cost_usd = compute_cost(self._model, prompt_tokens, completion_tokens)

                if self._cost_tracker:
                    self._cost_tracker.record_call(
                        model=self._model,
                        agent_role=agent_role,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        cost_usd=cost_usd,
                        cache_hit=False,
                    )
                await self._emit_llm_call_event(
                    agent_role=agent_role,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    cost_usd=cost_usd,
                    cache_hit=False,
                )

                # Write to cache
                if cache_key and self._cache:
                    await self._cache.set(cache_key, result.model_dump_json())

                return result

            else:
                # Raw Anthropic SDK call (used for citation-mode in Block F)
                raw_kwargs: dict[str, Any] = {
                    "model": self._model,
                    "messages": messages,
                    "max_tokens": max_tokens,
                    "timeout": 60.0,  # per-call wall-clock cap (sec)
                    **kwargs,
                }
                if system_arg is not None:
                    raw_kwargs["system"] = system_arg

                response = await self._raw_client.messages.create(**raw_kwargs)

                prompt_tokens = response.usage.input_tokens
                completion_tokens = response.usage.output_tokens
                cost_usd = compute_cost(self._model, prompt_tokens, completion_tokens)

                if self._cost_tracker:
                    self._cost_tracker.record_call(
                        model=self._model,
                        agent_role=agent_role,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        cost_usd=cost_usd,
                        cache_hit=False,
                    )
                await self._emit_llm_call_event(
                    agent_role=agent_role,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    cost_usd=cost_usd,
                    cache_hit=False,
                )

                if cache_key and self._cache:
                    # For raw responses, cache the first text block
                    text_content = _extract_text(response)
                    if text_content:
                        await self._cache.set(cache_key, text_content)

                return response

        except anthropic.APIError as exc:
            logger.error(
                "Anthropic API error (role=%s, model=%s): %s",
                agent_role,
                self._model,
                str(exc)[:200],
            )
            raise LLMProviderError(f"Anthropic API error: {exc}") from exc

    async def complete_with_citations(
        self,
        document_blocks: list[dict],
        user_text: str,
        agent_role: str = "synthesizer_render",
        cache_key: str | None = None,
        max_tokens: int = 1024,
    ) -> Any:
        """Call Anthropic with Citations API enabled (native SDK, no Instructor).

        IMPORTANT: output_config.format MUST NOT be set in this call — it is
        mutually exclusive with citations (raises 400). This is the Pass-2 call
        for the two-pass Synthesizer.

        Caches the serialised content-block list (text + citations metadata) by
        cache_key. On cache hit, returns a _CachedCitationResponse with .content
        attribute — enough for the synthesizer's citation extraction loop.

        Args:
            document_blocks: List of Anthropic document content blocks with
                citations: {enabled: true} already set on each.
            user_text: Plain-text instruction appended after the document blocks.
            agent_role: Label for cost tracking.
            cache_key: Optional cache key; derived externally by caller.
            max_tokens: Maximum completion tokens.

        Returns:
            Raw Anthropic message response, or a _CachedCitationResponse on hit.
        """
        # Cache lookup
        if cache_key and self._cache:
            cached = await self._cache.get(cache_key)
            if cached is not None:
                try:
                    cached_blocks = json.loads(cached) if isinstance(cached, str) else cached
                    if self._cost_tracker:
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
                    return _CachedCitationResponse(cached_blocks)
                except Exception:
                    pass  # corrupted cache entry — fall through to live call

        # Build message content: document blocks first, then user text
        content: list[dict] = list(document_blocks) + [{"type": "text", "text": user_text}]

        # Pre-call cap check — fail fast before incurring further cost.
        if self._cost_tracker is not None:
            self._cost_tracker.check_cap_or_raise()

        try:
            response = await self._raw_client.messages.create(
                model=self._model,
                max_tokens=max_tokens,
                messages=[{"role": "user", "content": content}],  # type: ignore[typeddict-item]
                timeout=60.0,  # per-call wall-clock cap (sec)
                # DO NOT set output_config — mutually exclusive with citations (400).
            )
        except anthropic.BadRequestError as exc:
            logger.error(
                "Anthropic 400 on citation-mode call (role=%s): %s",
                agent_role,
                str(exc)[:300],
            )
            raise LLMProviderError(f"Anthropic Citations BadRequest: {exc}") from exc
        except anthropic.APIError as exc:
            logger.error(
                "Anthropic API error on citation-mode call (role=%s): %s",
                agent_role,
                str(exc)[:300],
            )
            raise LLMProviderError(f"Anthropic API error: {exc}") from exc

        prompt_tokens = response.usage.input_tokens
        completion_tokens = response.usage.output_tokens
        cost_usd = compute_cost(self._model, prompt_tokens, completion_tokens)

        if self._cost_tracker:
            self._cost_tracker.record_call(
                model=self._model,
                agent_role=agent_role,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cost_usd=cost_usd,
                cache_hit=False,
            )
        await self._emit_llm_call_event(
            agent_role=agent_role,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost_usd,
            cache_hit=False,
        )

        # Serialize content blocks for caching. We store a simplified dict form
        # so we don't need to reconstruct full SDK objects on cache hit.
        if cache_key and self._cache:
            try:
                serializable = _serialize_citation_response(response)
                await self._cache.set(cache_key, json.dumps(serializable))
            except Exception as cache_exc:
                logger.warning("Failed to cache citation response: %s", cache_exc)

        return response


def _extract_tokens_from_instructor(result: Any) -> tuple[int, int]:
    """Backward-compat alias. Implementation moved to multi_agent_synth.llm.utils."""
    from multi_agent_synth.llm.utils import extract_tokens_from_instructor

    return extract_tokens_from_instructor(result)


def _extract_text(response: Any) -> str | None:
    """Extract the first text block from an Anthropic raw response."""
    if not hasattr(response, "content"):
        return None
    for block in response.content:
        if hasattr(block, "text"):
            return block.text
    return None


class _CachedCitationResponse:
    """Lightweight wrapper returned when a citation-mode call is served from cache.

    Mimics the minimal interface the synthesizer's _render_section function uses:
      - response.content  → list of block-like objects
      - block.type        → "text"
      - block.text        → str
      - block.citations   → list of citation-like objects
      - citation.document_index → int

    Constructed from the serialised form stored in cache.
    """

    def __init__(self, serialized_blocks: list[dict]) -> None:
        self.content = [_CachedBlock(b) for b in serialized_blocks]


class _CachedBlock:
    def __init__(self, data: dict) -> None:
        self.type = data.get("type", "text")
        self.text = data.get("text", "")
        raw_citations = data.get("citations", [])
        self.citations = [_CachedCitation(c) for c in raw_citations]


class _CachedCitation:
    def __init__(self, data: dict) -> None:
        self.document_index = data.get("document_index", 0)
        self.cited_text = data.get("cited_text", "")


def _serialize_citation_response(response: Any) -> list[dict]:
    """Convert an Anthropic Citations API response into a JSON-serialisable list.

    Extracts only the fields the synthesizer needs: type, text, citations.
    """
    result = []
    for block in response.content:
        block_dict: dict = {"type": getattr(block, "type", "text"), "text": getattr(block, "text", "")}
        raw_cits = getattr(block, "citations", None) or []
        cit_list = []
        for cit in raw_cits:
            cit_list.append(
                {
                    "document_index": getattr(cit, "document_index", 0),
                    "cited_text": getattr(cit, "cited_text", ""),
                }
            )
        block_dict["citations"] = cit_list
        result.append(block_dict)
    return result


def make_cache_key(tool: str, prompt_version: int, model: str, content: str) -> str:
    """Build a stable cache key using sha256 of the content.

    Format: "<tool>:v<prompt_version>:<model>:<sha256(content)>"
    """
    content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
    return f"{tool}:v{prompt_version}:{model}:{content_hash}"
