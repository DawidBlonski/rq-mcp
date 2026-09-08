"""Centralized configuration for rq-mcp."""

from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_REDIS_URL = "redis://localhost:6379/0"


@dataclass(frozen=True)
class Settings:
    """Runtime configuration for the MCP server."""

    redis_url: str


def get_settings() -> Settings:
    """Build settings from environment variables."""
    return Settings(redis_url=os.environ.get("REDIS_URL", DEFAULT_REDIS_URL))
