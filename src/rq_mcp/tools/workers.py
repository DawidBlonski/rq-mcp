"""MCP tools for inspecting RQ workers.

Tool functions are intentionally thin: they call into `RQService` and
return its (already JSON-serializable) results.
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer

from rq_mcp.services.rq_service import RQService


def register_worker_tools(server: MCPServer, service: RQService) -> None:
    """Register worker-inspection read-only tools on the given server."""

    def list_workers() -> list[dict[str, Any]]:
        """List all currently registered RQ workers.

        Returns, per worker: name, state (idle/busy/started/suspended),
        the queue names it listens to, the ID of the job it's currently
        processing (if any), and its successful/failed job counters.
        """
        return service.list_workers()

    def get_worker(name: str) -> dict[str, Any] | None:
        """Return full details for a single worker by name, or null if not currently registered.

        Includes state, hostname, IP address, PID, queue names, current
        job ID (if any), birth/last-heartbeat timestamps, job counters,
        and total working time in seconds.
        """
        return service.get_worker(name)

    server.add_tool(list_workers)
    server.add_tool(get_worker)
