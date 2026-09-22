"""MCP tools for destructive/admin RQ operations: mode `admin`.

Tool functions are intentionally thin: they call into `RQService` and
return its (already JSON-serializable) results. This module only
registers its tools when the server's mode grants `admin` (the top of
the mode hierarchy) -- `write`-mode servers never see these.
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from rq_mcp.config import Mode, mode_allows
from rq_mcp.services.rq_service import RQService
from rq_mcp.tools._annotations import DESTRUCTIVE_ANNOTATIONS, WRITE_ANNOTATIONS


def register_admin_tools(server: MCPServer, service: RQService, mode: Mode) -> None:
    """Register admin-mode (destructive) tools on the given server, if the mode allows it."""
    if not mode_allows(mode, Mode.ADMIN):
        return

    def delete_job(job_id: str, confirm: bool = False, dry_run: bool = False) -> dict[str, Any]:
        """Permanently delete a single job by ID.

        `dry_run=True` reports what would be deleted without acting (no
        `confirm` needed). Otherwise requires `confirm=True`. Rejects
        (as a tool error) if the job doesn't exist, or if neither
        `dry_run` nor `confirm` is set.
        """
        try:
            return service.delete_job(job_id, confirm, dry_run)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    def clear_registry(
        queue_name: str, status: str, confirm: bool = False, dry_run: bool = False
    ) -> dict[str, Any]:
        """Permanently delete every job in one queue's status registry.

        `status` must be one of: started, finished, failed, deferred,
        scheduled, canceled (not `queued` -- see `empty_queue` for that).
        `dry_run=True` reports the count that would be cleared without
        acting (no `confirm` needed). Otherwise requires `confirm=True`.
        """
        try:
            return service.clear_registry(queue_name, status, confirm, dry_run)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    def empty_queue(
        queue_name: str, confirm: bool = False, dry_run: bool = False
    ) -> dict[str, Any]:
        """Permanently delete every queued (not yet started) job in a queue.

        `dry_run=True` reports the count that would be emptied without
        acting (no `confirm` needed). Otherwise requires `confirm=True`.
        """
        try:
            return service.empty_queue(queue_name, confirm, dry_run)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    def shutdown_worker(name: str, confirm: bool = False) -> dict[str, Any]:
        """Send a shutdown command to one named worker.

        Requires `confirm=True`. Rejects (as a tool error) if the worker
        isn't currently registered.
        """
        try:
            return service.shutdown_worker(name, confirm)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    def suspend_workers(confirm: bool = False, ttl: int | None = None) -> dict[str, Any]:
        """Suspend ALL RQ workers connected to this Redis -- GLOBAL, not per-queue or per-worker.

        This is RQ's own suspend mechanism: every worker sharing this
        Redis instance stops picking up new jobs, regardless of which
        queue(s) they listen to. Requires `confirm=True`. `ttl` (seconds)
        auto-expires the suspension; omit for an indefinite suspension
        (until `resume_workers` is called).
        """
        try:
            return service.suspend_workers(confirm, ttl)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    def resume_workers() -> dict[str, Any]:
        """Resume all RQ workers connected to this Redis (undoes `suspend_workers`).

        Not destructive -- no confirmation required.
        """
        return service.resume_workers()

    server.add_tool(delete_job, annotations=DESTRUCTIVE_ANNOTATIONS)
    server.add_tool(clear_registry, annotations=DESTRUCTIVE_ANNOTATIONS)
    server.add_tool(empty_queue, annotations=DESTRUCTIVE_ANNOTATIONS)
    server.add_tool(shutdown_worker, annotations=DESTRUCTIVE_ANNOTATIONS)
    server.add_tool(suspend_workers, annotations=DESTRUCTIVE_ANNOTATIONS)
    server.add_tool(resume_workers, annotations=WRITE_ANNOTATIONS)
