"""MCP tools exposing system-level RQ/Redis information.

Tool functions are intentionally thin: they call into `RQService` and
return its (already JSON-serializable) results.
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer

from rq_mcp.services.rq_service import RQService


def register_system_tools(server: MCPServer, service: RQService) -> None:
    """Register system-level read-only tools on the given server."""

    def get_rq_info() -> dict[str, Any]:
        """Return basic information about the Redis/RQ environment.

        Includes Redis connection status, Redis/RQ versions, discovered
        queue names, and the number of active workers.
        """
        return service.get_info()

    def list_queues() -> list[dict[str, Any]]:
        """Return all discovered RQ queues with their name and job count."""
        return service.list_queues()

    server.add_tool(get_rq_info)
    server.add_tool(list_queues)
