"""Redis cache adapter implementing the Cache protocol."""

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)


class RedisCacheAdapter:
    """Async Redis cache adapter using the redis-py asyncio client.

    Drop-in replacement for DiskCacheAdapter. Used when CACHE_BACKEND=redis.
    Values are JSON-serialized on write and deserialized on read.
    """

    def __init__(self, url: str = "redis://localhost:6379/0") -> None:
        self._url = url
        self._client: Any = None

    async def _ensure_connected(self) -> Any:
        """Lazily open the Redis connection on first use."""
        if self._client is None:
            import redis.asyncio as aioredis

            self._client = aioredis.from_url(self._url, decode_responses=True)
        return self._client

    async def get(self, key: str) -> Any | None:
        """Return deserialized value or None."""
        client = await self._ensure_connected()
        raw = await client.get(key)
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            logger.warning("RedisCacheAdapter: failed to decode value for key=%r", key)
            return None

    async def set(self, key: str, value: Any, ttl: int | None = None) -> None:
        """Serialize and store value under key with optional TTL in seconds."""
        client = await self._ensure_connected()
        serialized = json.dumps(value, ensure_ascii=False)
        if ttl is not None:
            await client.setex(key, ttl, serialized)
        else:
            await client.set(key, serialized)

    async def has(self, key: str) -> bool:
        """Return True if key exists."""
        client = await self._ensure_connected()
        result = await client.exists(key)
        return bool(result)

    async def close(self) -> None:
        """Close the Redis connection."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None
