"""Centralized configuration for rq-mcp."""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import StrEnum

DEFAULT_REDIS_URL = "redis://localhost:6379/0"
DEFAULT_WORKER_TTL_S = 420
DEFAULT_OLDEST_JOB_THRESHOLD_S = 300
DEFAULT_HIGH_FAILURE_THRESHOLD = 50
DEFAULT_AUDIT_LOG_MAX = 500


class Mode(StrEnum):
    """Server privilege mode. Higher modes are a superset of lower ones."""

    READONLY = "readonly"
    WRITE = "write"
    ADMIN = "admin"


_MODE_RANK: dict[Mode, int] = {Mode.READONLY: 0, Mode.WRITE: 1, Mode.ADMIN: 2}


def mode_allows(current: Mode, required: Mode) -> bool:
    """Return True if `current` grants at least `required`'s privilege level."""
    return _MODE_RANK[current] >= _MODE_RANK[required]


@dataclass(frozen=True)
class Settings:
    """Runtime configuration for the MCP server."""

    redis_url: str
    mode: Mode
    worker_ttl_s: int
    oldest_job_threshold_s: int
    high_failure_threshold: int
    task_whitelist_path: str | None
    audit_log_max: int


def get_settings() -> Settings:
    """Build settings from environment variables."""
    mode_raw = os.environ.get("RQ_MCP_MODE", Mode.READONLY.value)
    try:
        mode = Mode(mode_raw)
    except ValueError as exc:
        valid = ", ".join(m.value for m in Mode)
        raise ValueError(f"Invalid RQ_MCP_MODE {mode_raw!r}. Must be one of: {valid}") from exc

    return Settings(
        redis_url=os.environ.get("REDIS_URL", DEFAULT_REDIS_URL),
        mode=mode,
        worker_ttl_s=int(os.environ.get("RQ_MCP_WORKER_TTL_S", DEFAULT_WORKER_TTL_S)),
        oldest_job_threshold_s=int(
            os.environ.get("RQ_MCP_OLDEST_JOB_THRESHOLD_S", DEFAULT_OLDEST_JOB_THRESHOLD_S)
        ),
        high_failure_threshold=int(
            os.environ.get("RQ_MCP_HIGH_FAILURE_THRESHOLD", DEFAULT_HIGH_FAILURE_THRESHOLD)
        ),
        task_whitelist_path=os.environ.get("RQ_MCP_TASK_WHITELIST"),
        audit_log_max=int(os.environ.get("RQ_MCP_AUDIT_LOG_MAX", DEFAULT_AUDIT_LOG_MAX)),
    )
