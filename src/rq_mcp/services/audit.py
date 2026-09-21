"""Audit logging for write/admin actions.

Not called by any Phase 1 (read-only) tool. Built now so Phase 2/3 write
and admin tools have a single, consistent place to record who/what/when
without each tool reimplementing structured logging.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

_audit_logger = logging.getLogger("rq_mcp.audit")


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
