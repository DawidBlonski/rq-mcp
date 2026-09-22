"""MCP tools for inspecting RQ workers.

Tool functions are intentionally thin: they call into `RQService` and
return its (already JSON-serializable) results.
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer

from rq_mcp.services.rq_service import RQService
from rq_mcp.tools._annotations import READONLY_ANNOTATIONS


def register_worker_tools(server: MCPServer, service: RQService) -> None:
    """Register worker-inspection read-only tools on the given server."""

    def list_workers(queue: str | None = None) -> list[dict[str, Any]]:
        """List currently registered RQ workers, optionally filtered by queue.

        Returns, per worker: name, state (idle/busy/started/suspended),
        the queue names it listens to, the ID of the job it's currently
        processing (if any), last heartbeat and its age in seconds, and
        its successful/failed job counters. If `queue` is given, only
        workers listening to that queue are returned.
        """
        return service.list_workers(queue)

    def get_worker(name: str) -> dict[str, Any] | None:
        """Return full details for a single worker by name, or null if not currently registered.

        Includes state, hostname, IP address, PID, queue names, current
        job ID (if any), birth/last-heartbeat timestamps (plus heartbeat
        age in seconds), job counters, and total working time in seconds.
        """
        return service.get_worker(name)

    server.add_tool(list_workers, annotations=READONLY_ANNOTATIONS)
    server.add_tool(get_worker, annotations=READONLY_ANNOTATIONS)
