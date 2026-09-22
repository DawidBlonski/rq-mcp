"""MCP tools for cross-cutting RQ/Redis health diagnostics.

Tool functions are intentionally thin: they call into `RQService` and
return its (already JSON-serializable) results.
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer

from rq_mcp.services.rq_service import RQService
from rq_mcp.tools._annotations import READONLY_ANNOTATIONS


def register_health_tools(server: MCPServer, service: RQService) -> None:
    """Register health-check read-only tools on the given server."""

    def health_check() -> dict[str, Any]:
        """Run read-only diagnostics across queues, workers, and Redis itself.

        Returns `{"ok": bool, "findings": [...]}`; `findings` is empty and
        `ok` is true when nothing is wrong. Each finding has a `severity`,
        a stable `code` (QUEUE_NO_WORKERS, WORKER_STALE_HEARTBEAT,
        ORPHANED_STARTED_JOB, OLDEST_JOB_TOO_OLD, REDIS_EVICTION_RISK,
        HIGH_FAILURE_COUNT), a human-readable `message`, and structured
        `details`.
        """
        return service.health_check()

    server.add_tool(health_check, annotations=READONLY_ANNOTATIONS)
