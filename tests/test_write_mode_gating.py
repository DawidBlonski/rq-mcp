"""Tests that write-mode tools only register when the mode allows it.

This is the first real exercise of RQ-001's mode_allows() mechanism --
every Phase 1 tool was readonly and therefore always registered
regardless of mode, so nothing previously verified that a tool can be
conditionally withheld.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from mcp.server.mcpserver import MCPServer

from rq_mcp.config import Mode
from rq_mcp.services.rq_service import RQService
from rq_mcp.tools.write import register_write_tools


def _make_service() -> RQService:
    with patch("rq_mcp.services.rq_service.redis.from_url") as from_url:
        from_url.return_value = MagicMock()
        return RQService("redis://localhost:6379/0")


def _tool_names(server: MCPServer) -> set[str]:
    return {t.name for t in server._tool_manager.list_tools()}


def test_write_tools_not_registered_in_readonly_mode() -> None:
    server = MCPServer(name="test")
    register_write_tools(server, _make_service(), Mode.READONLY)

    assert _tool_names(server) == set()


def test_write_tools_registered_in_write_mode() -> None:
    server = MCPServer(name="test")
    register_write_tools(server, _make_service(), Mode.WRITE)

    assert "list_task_functions" in _tool_names(server)


def test_write_tools_registered_in_admin_mode_too() -> None:
    server = MCPServer(name="test")
    register_write_tools(server, _make_service(), Mode.ADMIN)

    assert "list_task_functions" in _tool_names(server)
