"""MCP server setup for rq-mcp."""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from rq_mcp.config import get_settings
from rq_mcp.prompts import register_prompts
from rq_mcp.services.rq_service import RQService
from rq_mcp.tools.admin import register_admin_tools
from rq_mcp.tools.health import register_health_tools
from rq_mcp.tools.jobs import register_job_tools
from rq_mcp.tools.queues import register_queue_tools
from rq_mcp.tools.system import register_system_tools
from rq_mcp.tools.workers import register_worker_tools
from rq_mcp.tools.write import register_write_tools


def create_server() -> MCPServer:
    """Build the MCP server with all tools registered."""
    settings = get_settings()
    service = RQService(
        settings.redis_url,
        worker_ttl_s=settings.worker_ttl_s,
        oldest_job_threshold_s=settings.oldest_job_threshold_s,
        high_failure_threshold=settings.high_failure_threshold,
        task_whitelist_path=settings.task_whitelist_path,
        audit_log_max=settings.audit_log_max,
    )

    server = MCPServer(name="rq-mcp")
    register_system_tools(server, service)
    register_queue_tools(server, service)
    register_job_tools(server, service)
    register_worker_tools(server, service)
    register_health_tools(server, service)
    register_write_tools(server, service, settings.mode)
    register_admin_tools(server, service, settings.mode)
    register_prompts(server)
    return server


# Module-level instance so tooling like `mcp dev` / the MCP Inspector can
# discover the server without needing an explicit `:object` suffix (it
# looks for a top-level `mcp`, `server`, or `app` variable).
server = create_server()


def run() -> None:
    """Run the MCP server over stdio transport."""
    server.run(transport="stdio")
