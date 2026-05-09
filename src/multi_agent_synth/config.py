"""Pydantic-settings configuration for multi-agent-synth."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """Application settings loaded from environment / .env file."""

    anthropic_api_key: str = Field(default="", alias="ANTHROPIC_API_KEY")
    openai_api_key: str = Field(default="", alias="OPENAI_API_KEY")
    # Both GEMINI_API_KEY and GOOGLE_API_KEY are accepted (LiteLLM reads
    # either). Configure whichever name your environment already uses.
    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    google_api_key: str = Field(default="", alias="GOOGLE_API_KEY")

    cache_dir: Path = Field(default=Path("./data/cache"), alias="CACHE_DIR")
    runs_dir: Path = Field(default=Path("./data/runs"), alias="RUNS_DIR")

    cost_cap_usd: float = Field(default=50.0, alias="COST_CAP_USD")
    cost_warn_thresholds: list[float] = Field(default=[5.0, 15.0, 25.0])

    # "disk" or "redis"
    cache_backend: str = Field(default="disk", alias="CACHE_BACKEND")
    redis_url: str = Field(default="redis://localhost:6379/0", alias="REDIS_URL")

    model_config = {"env_file": ".env", "populate_by_name": True, "extra": "ignore"}


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()
