"""Service layer for interacting with Redis and RQ.

This module owns all Redis/RQ business logic. MCP tools should call into
`RQService` rather than talking to `redis`/`rq` directly.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import redis
import rq
from redis import Redis
from rq import Queue, Worker
from rq.exceptions import DeserializationError, NoSuchJobError
from rq.job import Job, JobStatus
from rq.results import Result

from rq_mcp.services.helpers import (
    MAX_FIELD_BYTES,
    cap_list_response,
    clamp_pagination,
    redact,
    tool_error,
    truncate_value,
)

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

# Bound on how many failed jobs summarize_failures will scan, independent
# of the list-tool MAX_LIMIT (its output is aggregated, not paginated).
_MAX_FAILURE_SCAN = 1000

DEFAULT_REDIS_INFO_SECTIONS = ("memory", "clients", "stats", "keyspace")


def _isoformat(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _heartbeat_age_s(last_heartbeat: datetime | None) -> float | None:
    if last_heartbeat is None:
        return None
    return (datetime.now(UTC) - last_heartbeat).total_seconds()


def _parse_exception_type(exc_string: str | None) -> str:
    """Best-effort exception class name from an RQ traceback string.

    RQ stores the raw traceback text (`Result.exc_string`), not a
    structured exception class -- this takes the traceback's last
    non-empty line ("ExceptionType: message", by Python convention) and
    splits off the type name. Falls back to "Unknown" / the raw line
    when that convention doesn't hold (no result yet, or an exception
    raised with no message and no colon).
    """
    if not exc_string:
        return "Unknown"
    lines = [line for line in exc_string.strip().splitlines() if line.strip()]
    if not lines:
        return "Unknown"
    last_line = lines[-1].strip()
    if ": " in last_line:
        return last_line.split(": ", 1)[0]
    return last_line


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
        """Return full details for a single job, or None if it doesn't exist.

        `args`/`kwargs` are RQ-pickled and deserialized lazily on first
        access; a missing class or corrupt payload raises
        `DeserializationError` there, which is caught and reported as a
        structured per-field error instead of propagating. `meta` is
        deserialized *eagerly* inside `Job.fetch()` itself (RQ restores it
        as part of the job hash, before any lazy property is touched) and
        does not raise a distinguishable exception type when corrupt, so a
        meta failure is caught around the whole `fetch()` call and
        reported as a job-level error -- there is no RQ-level way to fetch
        the rest of the job's fields while skipping a broken meta blob.
        `result`/`exc_info` are intentionally not included here -- use
        `get_job_result`, which applies the same truncation with an
        explicit `max_bytes`.
        """
        try:
            job = Job.fetch(job_id, connection=self._redis)
        except NoSuchJobError:
            return None
        except Exception as exc:
            # See docstring: RQ's meta restore doesn't raise a narrower
            # exception type we could catch instead.
            return {
                "id": job_id,
                "error": f"failed to load job: {exc}",
                "code": "DESERIALIZATION_FAILED",
            }

        args, args_truncated = self._shaped_field(lambda: list(job.args))
        kwargs, kwargs_truncated = self._shaped_field(lambda: job.kwargs)

        return {
            "id": job.id,
            "status": job.get_status(refresh=False).value,
            "origin": job.origin,
            "func_name": job.func_name,
            "args": args,
            "args_truncated": args_truncated,
            "kwargs": kwargs,
            "kwargs_truncated": kwargs_truncated,
            "description": job.description,
            "timeout": job.timeout,
            "ttl": job.ttl,
            "meta": redact(job.meta),
            "dependency_ids": list(job.dependency_ids),
            "worker_name": job.worker_name,
            "created_at": _isoformat(job.created_at),
            "enqueued_at": _isoformat(job.enqueued_at),
            "started_at": _isoformat(job.started_at),
            "ended_at": _isoformat(job.ended_at),
        }

    def get_job_result(
        self, job_id: str, max_bytes: int = MAX_FIELD_BYTES
    ) -> dict[str, Any] | None:
        """Return a job's result (if finished) or exc_info (if failed), truncated to max_bytes."""
        try:
            job = Job.fetch(job_id, connection=self._redis)
        except NoSuchJobError:
            return None

        try:
            latest_result = job.latest_result()
        except Exception as exc:
            # Result deserialization can raise many exception types
            # depending on the serializer/payload.
            return {
                "id": job.id,
                "status": job.get_status(refresh=False).value,
                "error": f"failed to deserialize result: {exc}",
                "code": "DESERIALIZATION_FAILED",
            }

        result_value: Any = None
        exc_info = None
        truncated = False
        if latest_result is not None:
            if latest_result.type is Result.Type.SUCCESSFUL:
                redacted = redact(latest_result.return_value)
                result_value, truncated = truncate_value(redacted, max_bytes)
            elif latest_result.type is Result.Type.FAILED:
                exc_info, truncated = truncate_value(latest_result.exc_string, max_bytes)

        return {
            "id": job.id,
            "status": job.get_status(refresh=False).value,
            "result": result_value,
            "exc_info": exc_info,
            "truncated": truncated,
        }

    def _shaped_field(self, getter: Callable[[], Any]) -> tuple[Any, bool]:
        """Fetch a lazily-deserialized job field, then redact and truncate it.

        Returns (value, truncated). On deserialization failure, returns a
        structured error dict as the value instead of raising.
        """
        try:
            raw = getter()
        except DeserializationError as exc:
            return tool_error(f"failed to deserialize: {exc}", "DESERIALIZATION_FAILED"), False
        return truncate_value(redact(raw))

    def list_jobs(
        self, queue_name: str, status: str, offset: int = 0, limit: int = 20
    ) -> dict[str, Any]:
        """Return job summaries for a queue filtered by status, plus a total count."""
        valid = ", ".join(s.value for s in _LISTABLE_STATUSES)
        try:
            job_status = JobStatus(status)
        except ValueError as exc:
            raise ValueError(f"Invalid status {status!r}. Must be one of: {valid}") from exc
        if job_status not in _LISTABLE_STATUSES:
            raise ValueError(f"Invalid status {status!r}. Must be one of: {valid}")

        offset, limit = clamp_pagination(offset, limit)

        # RQ queues are lazy/virtual: an unknown queue_name is not an error,
        # it just has no jobs.
        queue = Queue(queue_name, connection=self._redis)

        if job_status is JobStatus.QUEUED:
            # Queue.get_job_ids(offset, length) -- bounded LRANGE.
            job_ids = queue.get_job_ids(offset, limit)
            total = queue.count
        else:
            registry = getattr(queue, f"{job_status.value}_job_registry")
            # BaseRegistry.get_job_ids(start, end) -- end is inclusive.
            job_ids = registry.get_job_ids(offset, offset + limit - 1)
            total = registry.count

        jobs = Job.fetch_many(job_ids, connection=self._redis)
        summaries = [
            {
                "id": job.id,
                "func_name": job.func_name,
                "description": job.description,
                "status": job.get_status(refresh=False).value,
                "enqueued_at": _isoformat(job.enqueued_at),
                "started_at": _isoformat(job.started_at),
                "ended_at": _isoformat(job.ended_at),
            }
            for job in jobs
            if job is not None
        ]

        payload = {
            "queue": queue_name,
            "status": job_status.value,
            "offset": offset,
            "limit": limit,
            "total": total,
            "jobs": summaries,
        }
        return cap_list_response(payload, "jobs")

    def summarize_failures(self, queue_name: str, limit: int = 200) -> dict[str, Any]:
        """Group a queue's failed jobs by function name + exception type.

        `limit` bounds how many failed jobs are scanned (a registry read
        via `get_job_ids`, never unbounded) to build the summary -- it is
        not the number of groups returned, and is distinct from list
        tools' offset/limit page-size convention since this tool's output
        is aggregated and typically far smaller than `limit`.
        """
        limit = max(1, min(limit, _MAX_FAILURE_SCAN))
        queue = Queue(queue_name, connection=self._redis)
        job_ids = queue.failed_job_registry.get_job_ids(0, limit - 1)
        jobs = Job.fetch_many(job_ids, connection=self._redis)

        groups: dict[tuple[str, str], dict[str, Any]] = {}
        for job in jobs:
            if job is None:
                continue
            latest_result = job.latest_result()
            exc_string = latest_result.exc_string if latest_result is not None else None
            exc_type = _parse_exception_type(exc_string)
            key = (job.func_name, exc_type)
            ended_at = job.ended_at

            group = groups.get(key)
            if group is None:
                group = {
                    "func_name": job.func_name,
                    "exc_type": exc_type,
                    "count": 0,
                    "example_job_id": job.id,
                    "first_failure_at": ended_at,
                    "last_failure_at": ended_at,
                }
                groups[key] = group

            group["count"] += 1
            if ended_at is not None:
                if group["first_failure_at"] is None or ended_at < group["first_failure_at"]:
                    group["first_failure_at"] = ended_at
                if group["last_failure_at"] is None or ended_at > group["last_failure_at"]:
                    group["last_failure_at"] = ended_at

        failures = [
            {
                **group,
                "first_failure_at": _isoformat(group["first_failure_at"]),
                "last_failure_at": _isoformat(group["last_failure_at"]),
            }
            for group in groups.values()
        ]
        return {"queue": queue_name, "scanned": len(job_ids), "failures": failures}

    def list_scheduled_jobs(
        self, queue_name: str, offset: int = 0, limit: int = 20
    ) -> dict[str, Any]:
        """Return scheduled jobs for a queue: id, function, and scheduled time."""
        offset, limit = clamp_pagination(offset, limit)
        queue = Queue(queue_name, connection=self._redis)
        registry = queue.scheduled_job_registry
        # BaseRegistry.get_job_ids(start, end) -- end is inclusive.
        job_ids = registry.get_job_ids(offset, offset + limit - 1)
        total = registry.count

        jobs = Job.fetch_many(job_ids, connection=self._redis)
        scheduled = []
        for job_id, job in zip(job_ids, jobs, strict=True):
            if job is None:
                continue
            try:
                scheduled_time = registry.get_scheduled_time(job_id)
            except NoSuchJobError:
                # Vanished between the registry read above and this call.
                continue
            scheduled.append(
                {
                    "id": job.id,
                    "func_name": job.func_name,
                    "scheduled_time": _isoformat(scheduled_time),
                }
            )

        payload = {
            "queue": queue_name,
            "offset": offset,
            "limit": limit,
            "total": total,
            "jobs": scheduled,
        }
        return cap_list_response(payload, "jobs")

    def redis_info(self, sections: list[str] | None = None) -> dict[str, Any]:
        """Return selected Redis INFO fields, grouped by the requested sections.

        Unrecognized section names are silently ignored and reported back
        in `ignored_sections`, not treated as an error.
        """
        requested = sections if sections is not None else list(DEFAULT_REDIS_INFO_SECTIONS)
        result: dict[str, Any] = {}
        ignored: list[str] = []

        for section in requested:
            try:
                data = self._redis.info(section)
            except redis.exceptions.RedisError:
                data = {}

            if section == "memory":
                result["used_memory"] = data.get("used_memory")
                result["maxmemory"] = data.get("maxmemory")
                result["maxmemory_policy"] = data.get("maxmemory_policy")
            elif section == "clients":
                result["connected_clients"] = data.get("connected_clients")
            elif section == "stats":
                result["evicted_keys"] = data.get("evicted_keys")
            elif section == "keyspace":
                result["keyspace"] = {db: db_info.get("keys") for db, db_info in data.items()}
            else:
                ignored.append(section)

        if ignored:
            result["ignored_sections"] = ignored
        return result

    def list_workers(self, queue_name: str | None = None) -> list[dict[str, Any]]:
        """Return summaries for every currently registered worker.

        If `queue_name` is given, only workers listening to that queue are
        returned (via RQ's own `Worker.all(queue=...)` filter).
        """
        queue = Queue(queue_name, connection=self._redis) if queue_name is not None else None
        workers = Worker.all(connection=self._redis, queue=queue)
        return [
            {
                "name": worker.name,
                "state": worker.get_state(),
                "queue_names": worker.queue_names(),
                # get_current_job_id() does its own Redis HGET; it isn't
                # populated by Worker.all()/refresh(), so this is an extra
                # round trip per worker (unavoidable with this RQ version).
                "current_job_id": worker.get_current_job_id(),
                "last_heartbeat": _isoformat(worker.last_heartbeat),
                "last_heartbeat_age_s": _heartbeat_age_s(worker.last_heartbeat),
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
            "last_heartbeat_age_s": _heartbeat_age_s(worker.last_heartbeat),
            "successful_job_count": worker.successful_job_count,
            "failed_job_count": worker.failed_job_count,
            "total_working_time": worker.total_working_time,
        }

    # Future extension points (not yet implemented):
    # - failed job handling (retry/requeue failed jobs)
    # - queue diagnostics (empty, drain, purge)
