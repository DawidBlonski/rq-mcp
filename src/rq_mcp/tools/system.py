"""MCP tools exposing system-level RQ/Redis information.

Tool functions are intentionally thin: they call into `RQService` and
return its (already JSON-serializable) results.
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer

from rq_mcp.services.rq_service import RQService
from rq_mcp.tools._annotations import READONLY_ANNOTATIONS


def register_system_tools(server: MCPServer, service: RQService) -> None:
    """Register system-level read-only tools on the given server."""

    def get_rq_info() -> dict[str, Any]:
        """Return basic information about the Redis/RQ environment.

        Includes Redis connection status, Redis/RQ versions, discovered
        queue names, and the number of active workers.
        """
        return service.get_info()

    def redis_info(sections: list[str] | None = None) -> dict[str, Any]:
        """Return selected Redis INFO fields.

        Defaults to memory, clients, stats, and keyspace sections:
        used_memory, maxmemory, maxmemory_policy, evicted_keys,
        connected_clients, and per-database key counts. Unrecognized
        section names are ignored and listed in `ignored_sections`
        rather than raising an error.
        """
        return service.redis_info(sections)

    server.add_tool(get_rq_info, annotations=READONLY_ANNOTATIONS)
    server.add_tool(redis_info, annotations=READONLY_ANNOTATIONS)
