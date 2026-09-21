"""Seed example RQ queues with jobs so rq-mcp's tools have something to show.

Usage:
    docker compose up -d
    uv run python examples/seed_queues.py
"""

from __future__ import annotations

import os

import redis
from rq import Queue
from tasks import add, failing_task, slow_task

REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")


def main() -> None:
    connection = redis.from_url(REDIS_URL)

    default_queue = Queue("default", connection=connection)
    reports_queue = Queue("reports", connection=connection)

    default_queue.enqueue(add, 2, 3)
    default_queue.enqueue(slow_task, 3)
    reports_queue.enqueue(add, 10, 20)
    reports_queue.enqueue(failing_task)

    print(f"Seeded 'default' queue: {default_queue.count} job(s)")
    print(f"Seeded 'reports' queue: {reports_queue.count} job(s)")


if __name__ == "__main__":
    main()
