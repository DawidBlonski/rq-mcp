"""MCP prompts: guided read-only diagnostic workflows over the Phase 1 tools.

Each prompt is static instruction text naming which tools to call, in
order, and what to look for in the results -- it does not call the tools
itself. Defined as module-level functions (rather than closures) so they
can be unit tested directly without going through the MCP server.
"""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.prompts import Prompt


def diagnose_queue(queue_name: str) -> str:
    return (
        f"Diagnose queue {queue_name!r}:\n"
        f"1. Call get_queue(name={queue_name!r}) for job counts, worker count, "
        "and the oldest queued job's age.\n"
        f"2. Call list_workers(queue={queue_name!r}) to see which workers are "
        "listening to this queue and their state.\n"
        f"3. Call summarize_failures(queue_name={queue_name!r}) to see recent "
        "failure patterns grouped by function and exception type.\n"
        "4. Conclude: is the queue backing up, are workers missing or stale, "
        "and are failures a real code issue or transient? State next steps."
    )


def triage_failed_jobs(queue_name: str, limit: int = 200) -> str:
    return (
        f"Triage failed jobs in queue {queue_name!r}:\n"
        f"1. Call summarize_failures(queue_name={queue_name!r}, limit={limit}) "
        "to group failures by function name and exception type.\n"
        "2. For any group you need more detail on, call get_job_result on its "
        "example_job_id to read the full exception traceback.\n"
        "3. Classify each group as 'safe to requeue' (transient errors -- "
        "timeouts, connection errors, rate limits) or 'needs a code fix' "
        "(bugs, bad input, missing dependencies) -- state which is which and why."
    )


def why_is_job_stuck(job_id: str) -> str:
    return (
        f"Investigate why job {job_id!r} appears stuck:\n"
        f"1. Call get_job(job_id={job_id!r}) for its status, origin queue, "
        "and dependency_ids.\n"
        "2. If status is 'deferred', call get_job on each dependency_id to "
        "check whether its dependencies have finished.\n"
        "3. If status is 'queued' or 'started', call list_workers(queue=<origin>) "
        "to see whether any worker is listening to that queue and what it's "
        "currently doing.\n"
        "4. Call health_check() and check for an ORPHANED_STARTED_JOB or "
        "QUEUE_NO_WORKERS finding that would explain it.\n"
        "5. Conclude with the likely cause: no worker listening, a blocked "
        "dependency, orphaned after a worker crash, or genuinely just queued "
        "behind other work."
    )


def capacity_check() -> str:
    return (
        "Check overall queue capacity:\n"
        "1. Call list_queues() for queued/started/failed counts and "
        "worker_count per queue.\n"
        "2. Call list_workers() for the full worker roster and each worker's "
        "state (idle/busy/started/suspended).\n"
        "3. For any queue with a large queued count, call get_queue(name=...) "
        "to see the oldest queued job's age.\n"
        "4. Conclude: which queues are under-provisioned (queue depth growing, "
        "few or no idle workers assigned to them), and which are healthy."
    )


def post_deploy_check() -> str:
    return (
        "Run a post-deploy health check:\n"
        "1. Call health_check() and review every finding, especially "
        "WORKER_STALE_HEARTBEAT (workers that didn't restart cleanly after the "
        "deploy) and ORPHANED_STARTED_JOB (jobs interrupted mid-execution by "
        "the deploy).\n"
        "2. For each queue, call summarize_failures(queue_name=...) to catch "
        "new failure patterns introduced by the deploy (an exception type that "
        "wasn't present before).\n"
        "3. Conclude: is it safe to consider the deploy healthy, or does "
        "something need attention -- a specific worker restarted, jobs "
        "requeued, or a regression investigated?"
    )


def register_prompts(server: MCPServer) -> None:
    """Register the five ops/debugging guided-workflow prompts."""
    server.add_prompt(Prompt.from_function(diagnose_queue))
    server.add_prompt(Prompt.from_function(triage_failed_jobs))
    server.add_prompt(Prompt.from_function(why_is_job_stuck))
    server.add_prompt(Prompt.from_function(capacity_check))
    server.add_prompt(Prompt.from_function(post_deploy_check))
