"""Tests that admin-mode tools only register when the mode allows it."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from mcp.server.mcpserver import MCPServer

from rq_mcp.config import Mode
from rq_mcp.services.rq_service import RQService
from rq_mcp.tools.admin import register_admin_tools


def _make_service() -> RQService:
    with patch("rq_mcp.services.rq_service.redis.from_url") as from_url:
        from_url.return_value = MagicMock()
        return RQService("redis://localhost:6379/0")


def _tool_names(server: MCPServer) -> set[str]:
    return {t.name for t in server._tool_manager.list_tools()}


def test_admin_tools_not_registered_in_readonly_mode() -> None:
    server = MCPServer(name="test")
    register_admin_tools(server, _make_service(), Mode.READONLY)

    assert _tool_names(server) == set()


def test_admin_tools_not_registered_in_write_mode() -> None:
    server = MCPServer(name="test")
    register_admin_tools(server, _make_service(), Mode.WRITE)

    assert _tool_names(server) == set()


def test_admin_tools_registered_in_admin_mode() -> None:
    server = MCPServer(name="test")
    register_admin_tools(server, _make_service(), Mode.ADMIN)

    assert {
        "delete_job",
        "clear_registry",
        "empty_queue",
        "shutdown_worker",
        "suspend_workers",
        "resume_workers",
    } <= _tool_names(server)
