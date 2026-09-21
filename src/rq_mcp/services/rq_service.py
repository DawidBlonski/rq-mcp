"""Service layer for interacting with Redis and RQ.

This module owns all Redis/RQ business logic. MCP tools should call into
`RQService` rather than talking to `redis`/`rq` directly.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import redis
import rq
from redis import Redis
from rq import Queue, Worker
from rq.exceptions import NoSuchJobError
from rq.job import Job, JobStatus
from rq.results import Result

_LISTABLE_STATUSES = (
    JobStatus.QUEUED,
    JobStatus.STARTED,
    JobStatus.FINISHED,
    JobStatus.FAILED,
    JobStatus.DEFERRED,
    JobStatus.SCHEDULED,
    JobStatus.CANCELED,
)

# Every status except QUEUED has a per-queue registry; QUEUED is the
# queue's own Redis list (queue.count), not a registry.
_QUEUE_REGISTRY_STATUSES = tuple(s for s in _LISTABLE_STATUSES if s is not JobStatus.QUEUED)


def _isoformat(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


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
        """Return per-status job counts and worker count for every discovered queue."""
        return [
            {
                "name": queue.name,
                "counts": self._queue_status_counts(queue),
                "worker_count": Worker.count(connection=self._redis, queue=queue),
            }
            for queue in self._get_queues()
        ]

    def get_queue(self, name: str) -> dict[str, Any]:
        """Return detailed status for a single queue by name.

        RQ queues are lazy/virtual: an unknown name is not an error, it
        just has no jobs (same precedent as list_jobs/list_workers).
        """
        queue = Queue(name, connection=self._redis)

        # Bounded read: LRANGE(key, 0, 0), never an unbounded 0..-1 range.
        oldest_job_ids = queue.get_job_ids(0, 1)
        oldest_age_s = None
        if oldest_job_ids:
            oldest_job = Job.fetch(oldest_job_ids[0], connection=self._redis)
            if oldest_job.enqueued_at is not None:
                oldest_age_s = (datetime.now(UTC) - oldest_job.enqueued_at).total_seconds()

        return {
            "name": name,
            "counts": self._queue_status_counts(queue),
            "worker_count": Worker.count(connection=self._redis, queue=queue),
            "oldest_queued_job_age_s": oldest_age_s,
            # RQ does not persist a per-queue default_timeout to Redis, so
            # this reflects our own Queue()'s default (180s) unless the
            # process that created this Queue object configured otherwise
            # -- it is not necessarily what any given producer used.
            "default_timeout": queue._default_timeout,
        }

    def _queue_status_counts(self, queue: Queue) -> dict[str, int]:
        counts = {JobStatus.QUEUED.value: queue.count}
        for status in _QUEUE_REGISTRY_STATUSES:
            registry = getattr(queue, f"{status.value}_job_registry")
            counts[status.value] = registry.count
        return counts

    def _get_queues(self) -> list[Queue]:
        return Queue.all(connection=self._redis)

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        """Return full details for a single job, or None if it doesn't exist."""
        try:
            job = Job.fetch(job_id, connection=self._redis)
        except NoSuchJobError:
            return None

        latest_result = job.latest_result()
        return_value = None
        exc_info = None
        if latest_result is not None:
            if latest_result.type is Result.Type.SUCCESSFUL:
                return_value = latest_result.return_value
            elif latest_result.type is Result.Type.FAILED:
                exc_info = latest_result.exc_string

        return {
            "id": job.id,
            "status": job.get_status(refresh=False).value,
            "origin": job.origin,
            "func_name": job.func_name,
            "args": list(job.args),
            "kwargs": job.kwargs,
            "description": job.description,
            "result": return_value,
            "exc_info": exc_info,
            "created_at": _isoformat(job.created_at),
            "enqueued_at": _isoformat(job.enqueued_at),
            "started_at": _isoformat(job.started_at),
            "ended_at": _isoformat(job.ended_at),
        }

    def list_jobs(self, queue_name: str, status: str, limit: int = 20) -> dict[str, Any]:
        """Return job summaries for a queue filtered by status, plus a total count."""
        valid = ", ".join(s.value for s in _LISTABLE_STATUSES)
        try:
            job_status = JobStatus(status)
        except ValueError as exc:
            raise ValueError(f"Invalid status {status!r}. Must be one of: {valid}") from exc
        if job_status not in _LISTABLE_STATUSES:
            raise ValueError(f"Invalid status {status!r}. Must be one of: {valid}")

        # RQ queues are lazy/virtual: an unknown queue_name is not an error,
        # it just has no jobs.
        queue = Queue(queue_name, connection=self._redis)

        if job_status is JobStatus.QUEUED:
            job_ids = queue.get_job_ids(0, limit)
            total = queue.count
        else:
            registry = getattr(queue, f"{job_status.value}_job_registry")
            job_ids = registry.get_job_ids(0, limit - 1)
            total = registry.count

        jobs = Job.fetch_many(job_ids, connection=self._redis)
        summaries = [
            {
                "id": job.id,
                "func_name": job.func_name,
                "description": job.description,
                "enqueued_at": _isoformat(job.enqueued_at),
            }
            for job in jobs
            if job is not None
        ]

        return {"queue": queue_name, "status": job_status.value, "total": total, "jobs": summaries}

    def list_workers(self) -> list[dict[str, Any]]:
        """Return summaries for every currently registered worker."""
        workers = Worker.all(connection=self._redis)
        return [
            {
                "name": worker.name,
                "state": worker.get_state(),
                "queue_names": worker.queue_names(),
                # get_current_job_id() does its own Redis HGET; it isn't
                # populated by Worker.all()/refresh(), so this is an extra
                # round trip per worker (unavoidable with this RQ version).
                "current_job_id": worker.get_current_job_id(),
                "successful_job_count": worker.successful_job_count,
                "failed_job_count": worker.failed_job_count,
            }
            for worker in workers
        ]

    def get_worker(self, name: str) -> dict[str, Any] | None:
        """Return full details for a single worker by name, or None if it isn't registered."""
        key = Worker.redis_worker_namespace_prefix + name
        worker = Worker.find_by_key(key, connection=self._redis)
        if worker is None:
            return None

        return {
            "name": worker.name,
            "state": worker.get_state(),
            "hostname": worker.hostname,
            "ip_address": worker.ip_address,
            "pid": worker.pid,
            "queue_names": worker.queue_names(),
            "current_job_id": worker.get_current_job_id(),
            "birth_date": _isoformat(worker.birth_date),
            "last_heartbeat": _isoformat(worker.last_heartbeat),
            "successful_job_count": worker.successful_job_count,
            "failed_job_count": worker.failed_job_count,
            "total_working_time": worker.total_working_time,
        }

    # Future extension points (not yet implemented):
    # - failed job handling (retry/requeue failed jobs)
    # - queue diagnostics (empty, drain, purge)
