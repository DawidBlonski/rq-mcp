"""MCP tools for inspecting individual RQ jobs.

Tool functions are intentionally thin: they call into `RQService` and
return its (already JSON-serializable) results.
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from rq_mcp.services.helpers import MAX_FIELD_BYTES
from rq_mcp.services.rq_service import RQService
from rq_mcp.tools._annotations import READONLY_ANNOTATIONS


def register_job_tools(server: MCPServer, service: RQService) -> None:
    """Register job-inspection read-only tools on the given server."""

    def get_job(job_id: str) -> dict[str, Any] | None:
        """Return full details for a single RQ job by ID, or null if it does not exist.

        Includes status, origin queue, function name, redacted/truncated
        args/kwargs/meta, timeout, ttl, dependency IDs, worker name, and
        lifecycle timestamps. Does not include the job's result or
        exception info -- use `get_job_result` for that.
        """
        return service.get_job(job_id)

    def get_job_result(job_id: str, max_bytes: int = MAX_FIELD_BYTES) -> dict[str, Any] | None:
        """Return a job's result/exc_info, or null if the job does not exist.

        Truncated to `max_bytes`, with a `truncated` flag when that
        happened.
        """
        return service.get_job_result(job_id, max_bytes)

    def list_jobs(queue_name: str, status: str, offset: int = 0, limit: int = 20) -> dict[str, Any]:
        """List jobs in a queue filtered by status.

        `status` must be one of: queued, started, finished, failed,
        deferred, scheduled, canceled. Returns up to `limit` (max 100) job
        summaries (id, function name, description, status, enqueued_at,
        started_at, ended_at) starting at `offset`, plus the total number
        of jobs at that status in the queue.
        """
        try:
            return service.list_jobs(queue_name, status, offset, limit)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    def summarize_failures(queue_name: str, limit: int = 200) -> dict[str, Any]:
        """Group a queue's failed jobs by function name + exception type.

        Scans up to `limit` failed jobs (default 200) and returns one
        entry per (function, exception type) group: count, an example
        job ID, and first/last failure timestamps.
        """
        return service.summarize_failures(queue_name, limit)

    def list_scheduled_jobs(queue_name: str, offset: int = 0, limit: int = 20) -> dict[str, Any]:
        """List scheduled jobs in a queue: id, function name, and scheduled time.

        Returns up to `limit` (max 100) entries starting at `offset`,
        plus the total number of scheduled jobs in the queue.
        """
        return service.list_scheduled_jobs(queue_name, offset, limit)

    def get_job_dependents(job_id: str, limit: int = 200) -> dict[str, Any] | None:
        """Return jobs waiting on the given job, or null if it does not exist.

        The inverse of `get_job`'s `dependency_ids`: given a job, what
        else is blocked by it. Returns up to `limit` dependents (id,
        func_name, status) plus the total dependent count.
        """
        return service.get_job_dependents(job_id, limit)

    server.add_tool(get_job, annotations=READONLY_ANNOTATIONS)
    server.add_tool(get_job_result, annotations=READONLY_ANNOTATIONS)
    server.add_tool(list_jobs, annotations=READONLY_ANNOTATIONS)
    server.add_tool(summarize_failures, annotations=READONLY_ANNOTATIONS)
    server.add_tool(list_scheduled_jobs, annotations=READONLY_ANNOTATIONS)
    server.add_tool(get_job_dependents, annotations=READONLY_ANNOTATIONS)
