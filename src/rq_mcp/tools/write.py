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
from rq_mcp.tools._annotations import (
    DESTRUCTIVE_ANNOTATIONS,
    READONLY_ANNOTATIONS,
    WRITE_ANNOTATIONS,
)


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

    def requeue_job(job_id: str) -> dict[str, Any]:
        """Requeue a single failed job by ID.

        Rejects (as a tool error) if the job isn't currently in `failed`
        status.
        """
        try:
            return service.requeue_job(job_id)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    def requeue_failed(
        queue_name: str,
        func_name: str | None = None,
        exc_type: str | None = None,
        limit: int = 200,
        dry_run: bool = True,
    ) -> dict[str, Any]:
        """Bulk-requeue a queue's failed jobs, optionally filtered by function/exception type.

        `dry_run` defaults to `True` -- it only reports which jobs *would*
        be requeued (up to `limit`, default 200) without changing
        anything. Pass `dry_run=False` to actually requeue them.
        """
        return service.requeue_failed(queue_name, func_name, exc_type, limit, dry_run)

    def cancel_job(job_id: str) -> dict[str, Any]:
        """Cancel a queued, scheduled, or deferred job.

        Rejects (as a tool error) if the job doesn't exist or has already
        started, finished, failed, or been canceled.
        """
        try:
            return service.cancel_job(job_id)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    def cancel_queued(
        queue_name: str,
        func_name: str | None = None,
        limit: int = 200,
        dry_run: bool = True,
    ) -> dict[str, Any]:
        """Bulk-cancel a queue's queued jobs, optionally filtered by function name.

        `dry_run` defaults to `True` -- it only reports which jobs *would*
        be canceled (up to `limit`, default 200) without changing
        anything. Pass `dry_run=False` to actually cancel them.
        Scheduled/deferred jobs are out of scope -- cancel those
        individually via `cancel_job`.
        """
        return service.cancel_queued(queue_name, func_name, limit, dry_run)

    def stop_running_job(job_id: str) -> dict[str, Any]:
        """Request that a currently-executing (started) job be stopped.

        Rejects (as a tool error) if the job doesn't exist or isn't
        currently `started`. This requests a stop; it doesn't wait for
        the worker to actually honor it.
        """
        try:
            return service.stop_running_job(job_id)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    server.add_tool(list_task_functions, annotations=READONLY_ANNOTATIONS)
    server.add_tool(enqueue_task, annotations=WRITE_ANNOTATIONS)
    server.add_tool(requeue_job, annotations=WRITE_ANNOTATIONS)
    server.add_tool(requeue_failed, annotations=WRITE_ANNOTATIONS)
    server.add_tool(cancel_job, annotations=DESTRUCTIVE_ANNOTATIONS)
    server.add_tool(cancel_queued, annotations=DESTRUCTIVE_ANNOTATIONS)
    server.add_tool(stop_running_job, annotations=DESTRUCTIVE_ANNOTATIONS)
