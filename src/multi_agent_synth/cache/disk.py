"""DiskCache adapter implementing the Cache protocol via asyncio.to_thread."""

import asyncio
from pathlib import Path
from typing import Any

import diskcache


class DiskCacheAdapter:
    """Async wrapper around diskcache.Cache.

    All blocking SQLite calls are dispatched via asyncio.to_thread so they
    do not block the event loop. One instance per process; do not share
    across multiple event loops.
    """

    def __init__(self, directory: Path) -> None:
        self._directory = directory
        self._cache: diskcache.Cache = diskcache.Cache(str(directory))

    async def get(self, key: str) -> Any | None:
        """Return cached value or None."""
        return await asyncio.to_thread(self._cache.get, key, None)

    async def set(self, key: str, value: Any, ttl: int | None = None) -> None:
        """Store value under key with optional TTL in seconds."""
        if ttl is not None:
            await asyncio.to_thread(self._cache.set, key, value, ttl)
        else:
            await asyncio.to_thread(self._cache.set, key, value)

    async def has(self, key: str) -> bool:
        """Return True if key exists."""
        return await asyncio.to_thread(lambda: key in self._cache)

    def close(self) -> None:
        """Close the underlying diskcache.Cache instance."""
        self._cache.close()

    @classmethod
    def from_settings(cls) -> "DiskCacheAdapter":
        """Construct from application Settings.cache_dir."""
        from multi_agent_synth.config import get_settings

        settings = get_settings()
        return cls(directory=settings.cache_dir)
