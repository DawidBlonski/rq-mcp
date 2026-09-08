"""Service layer for interacting with Redis and RQ.

This module owns all Redis/RQ business logic. MCP tools should call into
`RQService` rather than talking to `redis`/`rq` directly.
"""

from __future__ import annotations

from typing import Any

import redis
import rq
from redis import Redis
from rq import Queue, Worker


class RQService:
    """Thin wrapper around the Redis and RQ Python APIs."""

    def __init__(self, redis_url: str) -> None:
        self._redis_url = redis_url
        self._redis: Redis = redis.from_url(redis_url)

    def get_info(self) -> dict[str, Any]:
        """Return basic information about the Redis/RQ environment."""
        info: dict[str, Any] = {
            "redis_url": self._redis_url,
            "connected": False,
            "redis_version": None,
            "rq_version": rq.__version__,
            "queue_names": [],
            "worker_count": 0,
        }

        try:
            server_info = self._redis.info()
        except redis.exceptions.RedisError:
            return info

        info["connected"] = True
        info["redis_version"] = server_info.get("redis_version")
        info["queue_names"] = [queue.name for queue in self._get_queues()]
        info["worker_count"] = Worker.count(connection=self._redis)
        return info

    def list_queues(self) -> list[dict[str, Any]]:
        """Return basic details for every discovered queue."""
        return [{"name": queue.name, "job_count": queue.count} for queue in self._get_queues()]

    def _get_queues(self) -> list[Queue]:
        return Queue.all(connection=self._redis)

    # Future extension points (not yet implemented):
    # - job inspection (get_job, list jobs by status)
    # - worker inspection (list_workers, worker details)
    # - failed job handling (list/retry/requeue failed jobs)
    # - queue diagnostics (empty, drain, purge)
