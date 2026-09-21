"""MCP tools for inspecting individual RQ jobs.

Tool functions are intentionally thin: they call into `RQService` and
return its (already JSON-serializable) results.
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from rq_mcp.services.rq_service import RQService


def register_job_tools(server: MCPServer, service: RQService) -> None:
    """Register job-inspection read-only tools on the given server."""

    def get_job(job_id: str) -> dict[str, Any] | None:
        """Return full details for a single RQ job by ID, or null if it does not exist.

        Includes status, origin queue, function name, args/kwargs, the
        result (if finished) or exception info (if failed), and lifecycle
        timestamps.
        """
        return service.get_job(job_id)

    def list_jobs(queue_name: str, status: str, limit: int = 20) -> dict[str, Any]:
        """List jobs in a queue filtered by status.

        `status` must be one of: queued, started, finished, failed,
        deferred, scheduled, canceled. Returns up to `limit` job summaries
        (id, function name, description, enqueued_at) plus the total number
        of jobs at that status in the queue.
        """
        try:
            return service.list_jobs(queue_name, status, limit)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    server.add_tool(get_job)
    server.add_tool(list_jobs)
