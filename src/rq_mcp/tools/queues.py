"""MCP tools for inspecting RQ queues.

Tool functions are intentionally thin: they call into `RQService` and
return its (already JSON-serializable) results.
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer

from rq_mcp.services.rq_service import RQService
from rq_mcp.tools._annotations import READONLY_ANNOTATIONS


def register_queue_tools(server: MCPServer, service: RQService) -> None:
    """Register queue-inspection read-only tools on the given server."""

    def list_queues() -> list[dict[str, Any]]:
        """List all discovered RQ queues.

        Returns, per queue: job counts by status (queued, started,
        finished, failed, deferred, scheduled, canceled) and the number
        of workers currently listening to it.
        """
        return service.list_queues()

    def get_queue(name: str) -> dict[str, Any]:
        """Return detailed status for a single queue by name.

        Includes the same per-status counts as `list_queues`, the age in
        seconds of the oldest still-queued job (null if empty), and
        `default_timeout` in seconds (reflects this server's own default,
        since RQ does not persist a per-queue default_timeout to Redis).
        An unknown queue name is not an error -- RQ queues are
        lazy/virtual, so it returns the same shape with all counts at 0.
        """
        return service.get_queue(name)

    server.add_tool(list_queues, annotations=READONLY_ANNOTATIONS)
    server.add_tool(get_queue, annotations=READONLY_ANNOTATIONS)
