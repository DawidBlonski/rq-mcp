"""Audit logging for write/admin actions.

Not called by any read-only tool. Every write/admin method on `RQService`
calls `log_action()` -- on success, on a rejected attempt (e.g. missing
`confirm`), and on dry runs -- so there's a single, consistent place that
records who/what/when instead of each tool reimplementing structured
logging.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from redis import Redis

_audit_logger = logging.getLogger("rq_mcp.audit")

# Bounded Redis list each log_action() call also pushes onto, so the most
# recent records survive process restarts and are queryable via
# get_audit_log() -- in addition to, not instead of, the logger call
# above (external log routing is still valuable on its own).
AUDIT_LOG_KEY = "rq_mcp:audit_log"

_redis: Redis | None = None
_max_entries = 500


def configure(redis_conn: Redis, max_entries: int = 500) -> None:
    """Wire up the Redis connection log_action() persists records to.

    Called once from `RQService.__init__` -- log_action() itself has no
    connection of its own (it's deliberately decoupled from RQService),
    so this is the smallest way to give it one without threading a
    connection through every call site.
    """
    global _redis, _max_entries
    _redis = redis_conn
    _max_entries = max_entries


def log_action(tool: str, job_id: str | None, details: dict[str, Any]) -> None:
    """Record one structured audit-log line for a write/admin tool call.

    MCP does not give the server a built-in caller identity, so "who" is
    represented by the tool name and whatever caller-supplied context is
    passed in `details` (e.g. a client-provided reason); this is the best
    identity signal available at this layer.
    """
    record = {
        "timestamp": datetime.now(UTC).isoformat(),
        "tool": tool,
        "job_id": job_id,
        "details": details,
    }
    _audit_logger.info(json.dumps(record, default=str))

    if _redis is not None:
        try:
            pipe = _redis.pipeline()
            pipe.lpush(AUDIT_LOG_KEY, json.dumps(record, default=str))
            pipe.ltrim(AUDIT_LOG_KEY, 0, _max_entries - 1)
            pipe.execute()
        except Exception:
            # Persistence is best-effort, not a reliability requirement
            # for audit logging itself -- the logger call above already
            # happened and must still succeed on its own.
            pass
