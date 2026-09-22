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
from mcp.server.mcpserver.exceptions import ToolError

from rq_mcp.config import Mode, mode_allows
from rq_mcp.services.rq_service import RQService
from rq_mcp.tools._annotations import READONLY_ANNOTATIONS, WRITE_ANNOTATIONS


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

    def enqueue_task(
        queue_name: str,
        func_name: str,
        args: list[Any] | None = None,
        kwargs: dict[str, Any] | None = None,
        job_timeout: int | None = None,
        result_ttl: int | None = None,
        at: str | None = None,
        in_seconds: int | None = None,
    ) -> dict[str, Any]:
        """Enqueue a whitelisted function by its dotted name (see `list_task_functions`).

        `func_name` must be in the whitelist -- nothing else can be
        enqueued. Provide at most one of `at` (ISO 8601 datetime, e.g.
        "2026-01-01T12:00:00+00:00") or `in_seconds` (relative delay);
        omitting both enqueues immediately.
        """
        try:
            return service.enqueue_task(
                queue_name, func_name, args, kwargs, job_timeout, result_ttl, at, in_seconds
            )
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    server.add_tool(list_task_functions, annotations=READONLY_ANNOTATIONS)
    server.add_tool(enqueue_task, annotations=WRITE_ANNOTATIONS)
