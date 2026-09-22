"""MCP tools for mutating RQ state: mode `write`.

Tool functions are intentionally thin: they call into `RQService` and
return its (already JSON-serializable) results. This module only
registers its tools when the server's mode grants `write` (or higher,
since modes are cumulative) -- the first real use of RQ-001's
`mode_allows()` mechanism, since every Phase 1 tool was `readonly` and
therefore always registered regardless of mode.
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer

from rq_mcp.config import Mode, mode_allows
from rq_mcp.services.rq_service import RQService
from rq_mcp.tools._annotations import READONLY_ANNOTATIONS


def register_write_tools(server: MCPServer, service: RQService, mode: Mode) -> None:
    """Register write-mode tools on the given server, if the mode allows it."""
    if not mode_allows(mode, Mode.WRITE):
        return

    def list_task_functions() -> list[dict[str, Any]]:
        """List the whitelisted functions `enqueue_task` is allowed to enqueue.

        Loaded from the file at `RQ_MCP_TASK_WHITELIST`; empty if that
        env var is unset, the file is missing, or it fails to parse (see
        `services/whitelist.py`). Each entry has `name`, `description`,
        and `args`.
        """
        return service.list_task_functions()

    server.add_tool(list_task_functions, annotations=READONLY_ANNOTATIONS)
