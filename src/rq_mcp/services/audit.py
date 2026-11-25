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
