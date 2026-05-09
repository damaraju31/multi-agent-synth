"""Cache adapters: DiskCache and Redis behind a common async Protocol."""

import os
from pathlib import Path
from typing import Any

from multi_agent_synth.cache.disk import DiskCacheAdapter
from multi_agent_synth.cache.protocol import Cache
from multi_agent_synth.cache.redis_cache import RedisCacheAdapter


def make_cache(kind: str | None = None, **kwargs: Any) -> Cache:
    """Factory that returns a Cache adapter based on the kind argument.

    kind: "disk" | "redis". Defaults to CACHE_BACKEND env var, then "disk".
    kwargs for disk: directory (Path).
    kwargs for redis: url (str).
    """
    effective_kind = kind or os.environ.get("CACHE_BACKEND", "disk")
    if effective_kind == "redis":
        url = kwargs.get("url", os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
        return RedisCacheAdapter(url=url)
    # Default: disk
    if "directory" in kwargs:
        return DiskCacheAdapter(directory=Path(kwargs["directory"]))
    return DiskCacheAdapter.from_settings()


__all__ = ["Cache", "DiskCacheAdapter", "RedisCacheAdapter", "make_cache"]
