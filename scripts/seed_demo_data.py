"""Seed demo data across every job/queue/worker state, so the Phase 1
ops/debugging tools have something interesting to inspect via the MCP
Inspector.

Usage:
    docker compose up -d
    uv run python scripts/seed_demo_data.py

Extends examples/seed_queues.py's basic queued-jobs seed with:
finished/failed/deferred/scheduled jobs, multiple exception types (for
summarize_failures), and a fake stale worker hash entry (for
health_check's WORKER_STALE_HEARTBEAT finding). Does not start a real
worker -- run examples/worker.py separately if you also want jobs
processed live by an actual worker process.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

import redis
from rq import Queue, Worker
from rq.utils import utcformat
from seed_tasks import add, raise_runtime_error, raise_value_error

REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")


def _seed_fake_stale_worker(connection: redis.Redis) -> str:
    """Write a worker hash directly (no live process behind it), old enough
    to trip health_check's WORKER_STALE_HEARTBEAT finding."""
    name = "demo-stale-worker"
    key = f"rq:worker:{name}"
    stale_time = utcformat(datetime.now(UTC) - timedelta(hours=1))
    connection.hset(
        key,
        mapping={
            "birth": stale_time,
            "last_heartbeat": stale_time,
            "queues": "default",
            "state": "idle",
            "pid": "999999",
            "hostname": "demo-host",
            "successful_job_count": "0",
            "failed_job_count": "0",
            "total_working_time": "0",
        },
    )
    connection.sadd("rq:workers", key)
    connection.sadd("rq:workers:default", key)
    return name


def main() -> None:
    connection = redis.from_url(REDIS_URL)
    default_queue = Queue("default", connection=connection)
    reports_queue = Queue("reports", connection=connection)

    default_queue.enqueue(add, 1, 2)

    default_queue.enqueue_at(datetime.now(UTC) + timedelta(minutes=10), add, 5, 6)

    blocker = default_queue.enqueue(add, 0, 0)
    deferred = default_queue.enqueue(add, 7, 8, depends_on=blocker)

    finished_job = reports_queue.enqueue(add, 9, 10)
    reports_queue.enqueue(raise_value_error)
    reports_queue.enqueue(raise_value_error)
    reports_queue.enqueue(raise_runtime_error)
    # A forking Worker, not SimpleWorker: burst-processing several jobs
    # back-to-back in one long-lived SimpleWorker process was observed to
    # intermittently fail to re-resolve later jobs' func_name imports in
    # this environment (Python 3.14 / rq 2.12.0) -- each job the forking
    # Worker executes gets a fresh child process, which sidesteps that.
    worker = Worker(["reports"], connection=connection)
    worker.work(burst=True)

    stale_worker_name = _seed_fake_stale_worker(connection)

    print("Seeded demo data:")
    print(
        "  default: 1 queued, 1 scheduled (+10min), "
        f"1 deferred ({deferred.id} waiting on {blocker.id})"
    )
    print(f"  reports: 1 finished ({finished_job.id}), 2 failed ValueError + 1 failed RuntimeError")
    print(f"  fake stale worker registered as {stale_worker_name!r} (no live process)")
    print()
    print(
        "Try: list_queues, list_jobs(queue='reports', status='failed'), "
        "summarize_failures(queue_name='reports'), "
        "list_scheduled_jobs(queue_name='default'), "
        "list_workers(), health_check()"
    )


if __name__ == "__main__":
    main()
