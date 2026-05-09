"""Observability event dataclasses for JSONL trace output."""

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class NodeEvent:
    """Timing and I/O summary for a single LangGraph node execution."""

    run_id: str
    node_name: str
    start_ts: float
    end_ts: float
    duration_ms: float
    inputs_summary: dict[str, Any] = field(default_factory=dict)
    outputs_summary: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dict for JSONL output."""
        d = asdict(self)
        d["event_type"] = "node"
        return d


@dataclass
class LLMCallEvent:
    """Per-LLM-call cost and cache metadata."""

    run_id: str
    node_name: str
    agent_role: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    cache_hit: bool
    ts: float

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dict for JSONL output."""
        d = asdict(self)
        d["event_type"] = "llm_call"
        return d
