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

    def get_audit_log(
        limit: int = 50, tool: str | None = None, job_id: str | None = None
    ) -> dict[str, Any]:
        """Return the most recent write/admin audit-log records, newest first.

        Reads from the bounded Redis list every `log_action()` call
        persists to (capped at `RQ_MCP_AUDIT_LOG_MAX`, default 500
        entries) -- survives process restarts, but is not a tamper-proof
        trail (a Redis admin can edit the list). `tool`/`job_id` filter
        the bounded read client-side, AND'd together if both are given.
        """
        return service.get_audit_log(limit, tool, job_id)

    server.add_tool(get_rq_info, annotations=READONLY_ANNOTATIONS)
    server.add_tool(redis_info, annotations=READONLY_ANNOTATIONS)
    server.add_tool(get_audit_log, annotations=READONLY_ANNOTATIONS)
