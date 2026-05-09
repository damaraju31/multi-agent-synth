"""JSONL trace writer — appends serialized events to a run trace file."""

import asyncio
import json
from pathlib import Path

from multi_agent_synth.trace.events import LLMCallEvent, NodeEvent


class JsonlTraceWriter:
    """Append-mode JSONL writer for NodeEvent and LLMCallEvent records.

    All async writes go through an asyncio.Lock to prevent interleaved lines
    from concurrent researcher nodes. The underlying file I/O is dispatched
    via asyncio.to_thread so it doesn't block the event loop.
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = asyncio.Lock()

    async def write(self, event: NodeEvent | LLMCallEvent) -> None:
        """Serialize event to JSON and append to trace file (async, thread-safe)."""
        line = json.dumps(event.to_dict(), ensure_ascii=False)
        async with self._lock:
            await asyncio.to_thread(self._append, line)

    def write_sync(self, event: NodeEvent | LLMCallEvent) -> None:
        """Synchronous write convenience method for non-async contexts."""
        line = json.dumps(event.to_dict(), ensure_ascii=False)
        self._append(line)

    def _append(self, line: str) -> None:
        with self._path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")

    def close(self) -> None:
        """No-op: file handle is opened/closed per write for safety."""
