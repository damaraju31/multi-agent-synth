"""Cache protocol definition — async key/value interface."""

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class Cache(Protocol):
    """Async cache protocol. Implementations must wrap blocking I/O in asyncio.to_thread."""

    async def get(self, key: str) -> Any | None:
        """Return the cached value for key, or None if absent."""
        ...

    async def set(self, key: str, value: Any, ttl: int | None = None) -> None:
        """Store value under key with optional TTL in seconds."""
        ...

    async def has(self, key: str) -> bool:
        """Return True if key exists in the cache."""
        ...
