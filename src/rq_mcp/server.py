"""MCP server setup for rq-mcp."""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from rq_mcp.config import get_settings
from rq_mcp.services.rq_service import RQService
from rq_mcp.tools.system import register_system_tools


def create_server() -> MCPServer:
    """Build the MCP server with all tools registered."""
    settings = get_settings()
    service = RQService(settings.redis_url)

    server = MCPServer(name="rq-mcp")
    register_system_tools(server, service)
    return server


def run() -> None:
    """Run the MCP server over stdio transport."""
    server = create_server()
    server.run(transport="stdio")
