"""Example RQ worker that processes jobs from the demo queues.

Run this if you want jobs to actually get picked up and completed/failed
(rather than just sitting queued) while you inspect things with rq-mcp.

Usage:
    docker compose up -d
    uv run python examples/seed_queues.py
    uv run python examples/worker.py
"""

from __future__ import annotations

import os

import redis
from rq import Worker

REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
QUEUE_NAMES = ["default", "reports"]


def main() -> None:
    connection = redis.from_url(REDIS_URL)
    worker = Worker(QUEUE_NAMES, connection=connection)
    worker.work()


if __name__ == "__main__":
    main()
