"""Service layer for interacting with Redis and RQ.

This module owns all Redis/RQ business logic. MCP tools should call into
`RQService` rather than talking to `redis`/`rq` directly.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import redis
import rq
from redis import Redis
from rq import Queue, Worker
from rq.command import send_shutdown_command, send_stop_job_command
from rq.exceptions import DeserializationError, InvalidJobOperation, NoSuchJobError
from rq.job import Job, JobStatus
from rq.results import Result
from rq.suspension import resume, suspend

from rq_mcp.config import (
    DEFAULT_AUDIT_LOG_MAX,
    DEFAULT_HIGH_FAILURE_THRESHOLD,
    DEFAULT_OLDEST_JOB_THRESHOLD_S,
    DEFAULT_WORKER_TTL_S,
)
from rq_mcp.services import audit
from rq_mcp.services.audit import log_action
from rq_mcp.services.helpers import (
    MAX_FIELD_BYTES,
    MAX_LIMIT,
    cap_list_response,
    clamp_pagination,
    redact,
    tool_error,
    truncate_value,
)
from rq_mcp.services.whitelist import load_whitelist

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

# Bound on how many started-registry entries health_check will scan per
# queue when looking for orphaned jobs; same rationale as
# _MAX_FAILURE_SCAN -- the count is checked first, the read is bounded.
_MAX_ORPHAN_SCAN = 500

# Bound on how many dependent IDs get_job_dependents will deserialize.
# Unlike _MAX_FAILURE_SCAN/_MAX_ORPHAN_SCAN, the underlying Redis read
# (SMEMBERS on one job's own dependents set, via job.dependent_ids) is
# already exact and proportional to actual fan-out, not a scan of an
# unrelated full registry -- this only guards against a pathologically
# wide fan-out job.
_MAX_DEPENDENTS_FETCH = 500

# cancel_job only accepts jobs that haven't started executing yet.
_CANCELABLE_STATUSES = (JobStatus.QUEUED, JobStatus.SCHEDULED, JobStatus.DEFERRED)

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

    def __init__(
        self,
        redis_url: str,
        worker_ttl_s: int = DEFAULT_WORKER_TTL_S,
        oldest_job_threshold_s: int = DEFAULT_OLDEST_JOB_THRESHOLD_S,
        high_failure_threshold: int = DEFAULT_HIGH_FAILURE_THRESHOLD,
        task_whitelist_path: str | None = None,
        audit_log_max: int = DEFAULT_AUDIT_LOG_MAX,
    ) -> None:
        self._redis_url = redis_url
        self._redis: Redis = redis.from_url(redis_url)
        self._worker_ttl_s = worker_ttl_s
        self._oldest_job_threshold_s = oldest_job_threshold_s
        self._high_failure_threshold = high_failure_threshold
        self._task_whitelist_path = task_whitelist_path
        self._audit_log_max = audit_log_max
        audit.configure(self._redis, audit_log_max)

    def list_task_functions(self) -> list[dict[str, Any]]:
        """Return the enqueue-able function whitelist (name, description, args).

        Re-reads the whitelist file on every call (no caching) so it can
        be edited without restarting the server; this is called rarely
        enough that the file I/O cost doesn't matter.
        """
        return load_whitelist(self._task_whitelist_path)

    def _whitelisted_names(self) -> set[str]:
        return {entry["name"] for entry in self.list_task_functions()}

    def enqueue_task(
        self,
        queue_name: str,
        func_name: str,
        args: list[Any] | None = None,
        kwargs: dict[str, Any] | None = None,
        job_timeout: int | None = None,
        result_ttl: int | None = None,
        at: str | None = None,
        in_seconds: int | None = None,
    ) -> dict[str, Any]:
        """Enqueue a whitelisted function by dotted name.

        `func_name` must be present in the whitelist loaded via
        `list_task_functions()`; this service never imports or calls it
        directly -- the dotted-path string is handed straight to RQ,
        which resolves and executes it later inside a worker process. At
        most one of `at` (ISO 8601 datetime) or `in_seconds` (relative
        delay) may be given; omitting both enqueues immediately.
        """
        audit_details = {
            "queue": queue_name,
            "func_name": func_name,
            "at": at,
            "in_seconds": in_seconds,
        }

        if at is not None and in_seconds is not None:
            log_action(
                "enqueue_task",
                None,
                {**audit_details, "rejected": "both 'at' and 'in_seconds' given"},
            )
            raise ValueError("Provide at most one of 'at' or 'in_seconds', not both.")
        if func_name not in self._whitelisted_names():
            log_action("enqueue_task", None, {**audit_details, "rejected": "not whitelisted"})
            raise ValueError(f"Function {func_name!r} is not in the enqueue whitelist.")

        queue = Queue(queue_name, connection=self._redis)
        call_args = list(args) if args else []
        call_kwargs = dict(kwargs) if kwargs else {}

        if at is not None:
            try:
                at_dt = datetime.fromisoformat(at)
            except ValueError as exc:
                log_action(
                    "enqueue_task", None, {**audit_details, "rejected": f"invalid at: {exc}"}
                )
                raise ValueError(f"Invalid 'at' datetime {at!r}: {exc}") from exc
            job = queue.enqueue_at(
                at_dt,
                func_name,
                args=call_args,
                kwargs=call_kwargs,
                job_timeout=job_timeout,
                result_ttl=result_ttl,
            )
        elif in_seconds is not None:
            job = queue.enqueue_in(
                timedelta(seconds=in_seconds),
                func_name,
                args=call_args,
                kwargs=call_kwargs,
                job_timeout=job_timeout,
                result_ttl=result_ttl,
            )
        else:
            job = queue.enqueue_call(
                func=func_name,
                args=call_args,
                kwargs=call_kwargs,
                timeout=job_timeout,
                result_ttl=result_ttl,
            )

        log_action("enqueue_task", job.id, audit_details)
        return {
            "id": job.id,
            "queue": queue_name,
            "func_name": func_name,
            "status": job.get_status(refresh=False).value,
        }

    def requeue_job(self, job_id: str) -> dict[str, Any]:
        """Requeue a single failed job. Raises ValueError if it isn't failed."""
        try:
            job = Job.fetch(job_id, connection=self._redis)
        except NoSuchJobError as exc:
            raise ValueError(f"Job {job_id!r} not found") from exc

        # Checked up front (rather than relying on the exception below)
        # because RQ's own InvalidJobOperation here carries no message
        # (raised bare on a failed `ZREM`) -- str(exc) is "".
        status = job.get_status(refresh=False)
        if status is not JobStatus.FAILED:
            log_action("requeue_job", job_id, {"rejected": f"status is {status.value!r}"})
            raise ValueError(
                f"Cannot requeue job {job_id!r}: status is {status.value!r} (must be 'failed')"
            )

        try:
            job.requeue()
        except InvalidJobOperation as exc:
            log_action("requeue_job", job_id, {"rejected": "requeue failed unexpectedly"})
            raise ValueError(f"Cannot requeue job {job_id!r}: {exc or 'requeue failed'}") from exc

        log_action("requeue_job", job_id, {})
        return {"id": job_id, "status": job.get_status(refresh=True).value}

    def requeue_failed(
        self,
        queue_name: str,
        func_name: str | None = None,
        exc_type: str | None = None,
        limit: int = 200,
        dry_run: bool = True,
    ) -> dict[str, Any]:
        """Bulk-requeue a queue's failed jobs, optionally filtered by
        function name and/or exception type (AND'd together).

        `dry_run=True` (the default) only reports what *would* be
        requeued -- pass `dry_run=False` to actually requeue. `limit`
        bounds the failed-registry scan (see `summarize_failures`), not
        the number of jobs requeued.
        """
        limit = max(1, min(limit, _MAX_FAILURE_SCAN))
        queue = Queue(queue_name, connection=self._redis)
        job_ids = queue.failed_job_registry.get_job_ids(0, limit - 1)
        jobs = Job.fetch_many(job_ids, connection=self._redis)

        matched = []
        for job in jobs:
            if job is None:
                continue
            if func_name is not None and job.func_name != func_name:
                continue
            if exc_type is not None:
                latest_result = job.latest_result()
                exc_string = latest_result.exc_string if latest_result is not None else None
                if _parse_exception_type(exc_string) != exc_type:
                    continue
            matched.append(job)

        audit_details = {
            "queue": queue_name,
            "func_name": func_name,
            "exc_type": exc_type,
            "dry_run": dry_run,
            "matched": len(matched),
        }

        if dry_run:
            log_action("requeue_failed", None, audit_details)
            return {
                "queue": queue_name,
                "dry_run": True,
                "matched": len(matched),
                "job_ids": [job.id for job in matched],
            }

        requeued_ids = []
        for job in matched:
            try:
                job.requeue()
                requeued_ids.append(job.id)
            except InvalidJobOperation:
                # Raced with something else (e.g. already requeued) between
                # the scan above and this call -- skip, don't fail the batch.
                continue

        log_action("requeue_failed", None, {**audit_details, "requeued": len(requeued_ids)})
        return {
            "queue": queue_name,
            "dry_run": False,
            "matched": len(matched),
            "requeued": len(requeued_ids),
            "job_ids": requeued_ids,
        }

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        """Cancel a queued, scheduled, or deferred job.

        Raises ValueError if the job doesn't exist or has already
        started/finished/failed/been canceled.
        """
        try:
            job = Job.fetch(job_id, connection=self._redis)
        except NoSuchJobError as exc:
            raise ValueError(f"Job {job_id!r} not found") from exc

        status = job.get_status(refresh=False)
        if status not in _CANCELABLE_STATUSES:
            valid = ", ".join(s.value for s in _CANCELABLE_STATUSES)
            log_action("cancel_job", job_id, {"rejected": f"status is {status.value!r}"})
            raise ValueError(
                f"Cannot cancel job {job_id!r}: status is {status.value!r} "
                f"(must be one of: {valid})"
            )

        job.cancel()
        log_action("cancel_job", job_id, {"previous_status": status.value})
        return {"id": job_id, "status": job.get_status(refresh=True).value}

    def cancel_queued(
        self,
        queue_name: str,
        func_name: str | None = None,
        limit: int = 200,
        dry_run: bool = True,
    ) -> dict[str, Any]:
        """Bulk-cancel a queue's queued jobs, optionally filtered by function name.

        `dry_run=True` (the default) only reports which jobs *would* be
        canceled -- pass `dry_run=False` to actually cancel them. `limit`
        bounds the queue-list scan (same discipline as `requeue_failed`),
        not the number of jobs canceled. Scheduled/deferred jobs are out
        of scope here -- cancel those individually via `cancel_job`.
        """
        limit = max(1, min(limit, _MAX_FAILURE_SCAN))
        queue = Queue(queue_name, connection=self._redis)
        job_ids = queue.get_job_ids(0, limit)
        jobs = Job.fetch_many(job_ids, connection=self._redis)

        matched = []
        for job in jobs:
            if job is None:
                continue
            if job.get_status(refresh=False) is not JobStatus.QUEUED:
                continue
            if func_name is not None and job.func_name != func_name:
                continue
            matched.append(job)

        audit_details = {
            "queue": queue_name,
            "func_name": func_name,
            "dry_run": dry_run,
            "matched": len(matched),
        }

        if dry_run:
            log_action("cancel_queued", None, audit_details)
            return {
                "queue": queue_name,
                "dry_run": True,
                "matched": len(matched),
                "job_ids": [job.id for job in matched],
            }

        canceled_ids = []
        for job in matched:
            # Re-check immediately before acting (job.cancel() itself does
            # not validate status) to close the race window between the
            # scan above and this call -- e.g. a worker picking the job up
            # in between.
            if job.get_status(refresh=True) is not JobStatus.QUEUED:
                continue
            job.cancel()
            canceled_ids.append(job.id)

        log_action("cancel_queued", None, {**audit_details, "canceled": len(canceled_ids)})
        return {
            "queue": queue_name,
            "dry_run": False,
            "matched": len(matched),
            "canceled": len(canceled_ids),
            "job_ids": canceled_ids,
        }

    def stop_running_job(self, job_id: str) -> dict[str, Any]:
        """Send a stop signal to a currently-executing (started) job.

        Raises ValueError if the job doesn't exist or isn't currently
        started. This requests a stop; it doesn't wait for the worker to
        actually honor it.
        """
        try:
            job = Job.fetch(job_id, connection=self._redis)
        except NoSuchJobError as exc:
            raise ValueError(f"Job {job_id!r} not found") from exc

        status = job.get_status(refresh=False)
        if status is not JobStatus.STARTED:
            log_action("stop_running_job", job_id, {"rejected": f"status is {status.value!r}"})
            raise ValueError(
                f"Cannot stop job {job_id!r}: status is {status.value!r} (must be 'started')"
            )

        try:
            send_stop_job_command(self._redis, job_id)
        except InvalidJobOperation as exc:
            log_action("stop_running_job", job_id, {"rejected": "no worker claim"})
            raise ValueError(
                f"Cannot stop job {job_id!r}: {exc or 'job is not currently executing'}"
            ) from exc

        log_action("stop_running_job", job_id, {"worker_name": job.worker_name})
        return {"id": job_id, "stop_requested": True}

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

    def get_job_dependents(self, job_id: str, limit: int = 200) -> dict[str, Any] | None:
        """Return jobs whose `dependency_ids` include the given job.

        The inverse of `get_job`'s `dependency_ids`. RQ maintains a
        reverse index per job (`job.dependent_ids`, a Redis set at
        `rq:job:<id>:dependents`, kept current by `register_dependency`/
        `Queue.enqueue_dependents`) -- so this is a direct lookup, not a
        registry scan like `summarize_failures`/`ORPHANED_STARTED_JOB`;
        there's no `queue_name` parameter since dependents aren't
        queue-scoped. `limit` (clamped to `_MAX_DEPENDENTS_FETCH`) bounds
        how many of those IDs get deserialized into summaries.
        """
        try:
            job = Job.fetch(job_id, connection=self._redis)
        except NoSuchJobError:
            return None

        dependent_ids = job.dependent_ids
        limit = max(1, min(limit, _MAX_DEPENDENTS_FETCH))
        fetch_ids = dependent_ids[:limit]
        dependent_jobs = Job.fetch_many(fetch_ids, connection=self._redis)

        dependents = [
            {
                "id": dependent.id,
                "func_name": dependent.func_name,
                "status": dependent.get_status(refresh=False).value,
            }
            for dependent in dependent_jobs
            if dependent is not None
        ]

        return {
            "id": job_id,
            "total": len(dependent_ids),
            "dependents": dependents,
            "truncated": len(dependent_ids) > limit,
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

    def get_audit_log(
        self, limit: int = 50, tool: str | None = None, job_id: str | None = None
    ) -> dict[str, Any]:
        """Return the most recent audit-log records, newest first.

        Reads up to `limit` entries from the bounded Redis list
        `log_action()` persists to (clamped to `MAX_LIMIT`, same
        pagination discipline as the list tools -- never the full
        list), then filters client-side by `tool`/`job_id` if given,
        AND'd together -- same bounded-read-then-filter pattern as
        `requeue_failed`.
        """
        limit = max(1, min(limit, MAX_LIMIT))
        raw = self._redis.lrange(audit.AUDIT_LOG_KEY, 0, limit - 1)

        records = []
        for item in raw:
            try:
                record = json.loads(item)
            except TypeError, ValueError:
                continue
            if tool is not None and record.get("tool") != tool:
                continue
            if job_id is not None and record.get("job_id") != job_id:
                continue
            records.append(record)

        return {"records": records, "count": len(records)}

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

    def health_check(self) -> dict[str, Any]:
        """Run read-only diagnostics across queues and workers.

        Returns {"ok": bool, "findings": [...]}; findings is empty and ok
        is True when nothing is wrong. Each finding has severity, a
        stable code, a human-readable message, and structured details.
        """
        findings: list[dict[str, Any]] = []
        queues = self._get_queues()
        workers = Worker.all(connection=self._redis)
        worker_names = {worker.name for worker in workers}

        for worker in workers:
            age_s = _heartbeat_age_s(worker.last_heartbeat)
            if age_s is not None and age_s > self._worker_ttl_s:
                findings.append(
                    {
                        "severity": "critical",
                        "code": "WORKER_STALE_HEARTBEAT",
                        "message": (
                            f"Worker {worker.name!r} heartbeat is {age_s:.0f}s old "
                            f"(TTL {self._worker_ttl_s}s)."
                        ),
                        "details": {
                            "worker": worker.name,
                            "age_s": age_s,
                            "worker_ttl_s": self._worker_ttl_s,
                        },
                    }
                )

        for queue in queues:
            counts = self._queue_status_counts(queue)
            worker_count = Worker.count(connection=self._redis, queue=queue)

            if counts[JobStatus.QUEUED.value] > 0 and worker_count == 0:
                findings.append(
                    {
                        "severity": "warning",
                        "code": "QUEUE_NO_WORKERS",
                        "message": (
                            f"Queue {queue.name!r} has {counts['queued']} queued job(s) "
                            "but no workers listening."
                        ),
                        "details": {"queue": queue.name, "queued": counts["queued"]},
                    }
                )

            failed_count = counts[JobStatus.FAILED.value]
            if failed_count > self._high_failure_threshold:
                findings.append(
                    {
                        "severity": "warning",
                        "code": "HIGH_FAILURE_COUNT",
                        "message": (
                            f"Queue {queue.name!r} has {failed_count} failed job(s) "
                            f"(threshold {self._high_failure_threshold})."
                        ),
                        "details": {
                            "queue": queue.name,
                            "failed_count": failed_count,
                            "threshold": self._high_failure_threshold,
                        },
                    }
                )

            # Bounded read: LRANGE(key, 0, 0), never an unbounded 0..-1 range.
            oldest_job_ids = queue.get_job_ids(0, 1)
            if oldest_job_ids:
                oldest_job = Job.fetch(oldest_job_ids[0], connection=self._redis)
                if oldest_job.enqueued_at is not None:
                    age_s = (datetime.now(UTC) - oldest_job.enqueued_at).total_seconds()
                    if age_s > self._oldest_job_threshold_s:
                        findings.append(
                            {
                                "severity": "warning",
                                "code": "OLDEST_JOB_TOO_OLD",
                                "message": (
                                    f"Queue {queue.name!r} oldest queued job is "
                                    f"{age_s:.0f}s old (threshold "
                                    f"{self._oldest_job_threshold_s}s)."
                                ),
                                "details": {
                                    "queue": queue.name,
                                    "job_id": oldest_job.id,
                                    "age_s": age_s,
                                    "threshold_s": self._oldest_job_threshold_s,
                                },
                            }
                        )

            started_registry = queue.started_job_registry
            started_count = started_registry.count
            if started_count > 0:
                scan_limit = min(started_count, _MAX_ORPHAN_SCAN)
                started_ids = started_registry.get_job_ids(0, scan_limit - 1)
                started_jobs = Job.fetch_many(started_ids, connection=self._redis)
                for job in started_jobs:
                    if job is None or not job.worker_name:
                        continue
                    if job.worker_name not in worker_names:
                        findings.append(
                            {
                                "severity": "critical",
                                "code": "ORPHANED_STARTED_JOB",
                                "message": (
                                    f"Job {job.id!r} in queue {queue.name!r} is marked "
                                    f"started by worker {job.worker_name!r}, which no "
                                    "longer exists."
                                ),
                                "details": {
                                    "queue": queue.name,
                                    "job_id": job.id,
                                    "worker_name": job.worker_name,
                                },
                            }
                        )

        try:
            memory_data = self._redis.info("memory")
            stats_data = self._redis.info("stats")
        except redis.exceptions.RedisError:
            memory_data, stats_data = None, None

        if memory_data is not None and stats_data is not None:
            policy = memory_data.get("maxmemory_policy")
            evicted_keys = stats_data.get("evicted_keys") or 0
            if policy != "noeviction" or evicted_keys > 0:
                findings.append(
                    {
                        "severity": "warning",
                        "code": "REDIS_EVICTION_RISK",
                        "message": (
                            f"Redis maxmemory_policy is {policy!r} (evicted_keys={evicted_keys})."
                        ),
                        "details": {
                            "maxmemory_policy": policy,
                            "evicted_keys": evicted_keys,
                        },
                    }
                )

        return {"ok": len(findings) == 0, "findings": findings}

    def delete_job(
        self, job_id: str, confirm: bool = False, dry_run: bool = False
    ) -> dict[str, Any]:
        """Permanently delete a single job by ID.

        `dry_run=True` reports what would be deleted without acting (no
        `confirm` needed). Otherwise requires `confirm=True`.
        """
        try:
            job = Job.fetch(job_id, connection=self._redis)
        except NoSuchJobError as exc:
            raise ValueError(f"Job {job_id!r} not found") from exc

        if dry_run:
            log_action("delete_job", job_id, {"dry_run": True})
            return {"id": job_id, "dry_run": True, "would_delete": 1}

        if not confirm:
            log_action("delete_job", job_id, {"rejected": "confirm not set"})
            raise ValueError(
                "delete_job requires confirm=True to actually delete (or dry_run=True to preview)."
            )

        job.delete()
        log_action("delete_job", job_id, {"deleted": True})
        return {"id": job_id, "deleted": True}

    def clear_registry(
        self, queue_name: str, status: str, confirm: bool = False, dry_run: bool = False
    ) -> dict[str, Any]:
        """Permanently delete every job in one queue's status registry.

        `status` must be one of the registry-backed statuses (not
        `queued`, which is the queue's own list -- see `empty_queue` for
        that). `dry_run=True` reports the count that would be cleared
        without acting (no `confirm` needed). Otherwise requires
        `confirm=True`.
        """
        valid = ", ".join(s.value for s in _QUEUE_REGISTRY_STATUSES)
        try:
            job_status = JobStatus(status)
        except ValueError as exc:
            raise ValueError(f"Invalid status {status!r}. Must be one of: {valid}") from exc
        if job_status not in _QUEUE_REGISTRY_STATUSES:
            raise ValueError(f"Invalid status {status!r}. Must be one of: {valid}")

        queue = Queue(queue_name, connection=self._redis)
        registry = getattr(queue, f"{job_status.value}_job_registry")
        # Clearing a whole registry is inherently a full-registry
        # operation (like Queue.empty()), so this intentionally reads
        # every id in it rather than a bounded page -- just id strings,
        # not job payloads, so memory stays proportional to job count.
        job_ids = registry.get_job_ids(0, -1)

        if dry_run:
            log_action(
                "clear_registry",
                None,
                {
                    "queue": queue_name,
                    "status": status,
                    "dry_run": True,
                    "would_clear": len(job_ids),
                },
            )
            return {
                "queue": queue_name,
                "status": status,
                "dry_run": True,
                "would_clear": len(job_ids),
            }

        if not confirm:
            log_action(
                "clear_registry",
                None,
                {"queue": queue_name, "status": status, "rejected": "confirm not set"},
            )
            raise ValueError(
                "clear_registry requires confirm=True to actually clear "
                "(or dry_run=True to preview)."
            )

        cleared = 0
        for job_id in job_ids:
            registry.remove(job_id, delete_job=True)
            cleared += 1

        log_action(
            "clear_registry", None, {"queue": queue_name, "status": status, "cleared": cleared}
        )
        return {"queue": queue_name, "status": status, "cleared": cleared}

    def empty_queue(
        self, queue_name: str, confirm: bool = False, dry_run: bool = False
    ) -> dict[str, Any]:
        """Permanently delete every queued (not yet started) job in a queue.

        `dry_run=True` reports the count that would be emptied without
        acting (no `confirm` needed). Otherwise requires `confirm=True`.
        """
        queue = Queue(queue_name, connection=self._redis)

        if dry_run:
            count = queue.count
            log_action(
                "empty_queue", None, {"queue": queue_name, "dry_run": True, "would_empty": count}
            )
            return {"queue": queue_name, "dry_run": True, "would_empty": count}

        if not confirm:
            log_action("empty_queue", None, {"queue": queue_name, "rejected": "confirm not set"})
            raise ValueError(
                "empty_queue requires confirm=True to actually empty (or dry_run=True to preview)."
            )

        emptied = queue.empty()
        log_action("empty_queue", None, {"queue": queue_name, "emptied": emptied})
        return {"queue": queue_name, "emptied": emptied}

    def shutdown_worker(self, name: str, confirm: bool = False) -> dict[str, Any]:
        """Send a shutdown command to one named worker. Requires confirm=True."""
        key = Worker.redis_worker_namespace_prefix + name
        worker = Worker.find_by_key(key, connection=self._redis)
        if worker is None:
            raise ValueError(f"Worker {name!r} not found")

        if not confirm:
            log_action("shutdown_worker", None, {"worker": name, "rejected": "confirm not set"})
            raise ValueError("shutdown_worker requires confirm=True.")

        send_shutdown_command(self._redis, name)
        log_action("shutdown_worker", None, {"worker": name, "shutdown_requested": True})
        return {"name": name, "shutdown_requested": True}

    def suspend_workers(self, confirm: bool = False, ttl: int | None = None) -> dict[str, Any]:
        """Suspend ALL workers sharing this Redis connection. Global, not per-queue/worker.

        Requires confirm=True. `ttl` (seconds) auto-expires the
        suspension; omit for an indefinite suspension.
        """
        if not confirm:
            log_action("suspend_workers", None, {"rejected": "confirm not set"})
            raise ValueError(
                "suspend_workers requires confirm=True (this is GLOBAL, affects every worker)."
            )

        suspend(self._redis, ttl=ttl)
        log_action("suspend_workers", None, {"ttl": ttl})
        return {"suspended": True, "ttl": ttl}

    def resume_workers(self) -> dict[str, Any]:
        """Resume all workers sharing this Redis connection. Not destructive."""
        resume(self._redis)
        log_action("resume_workers", None, {})
        return {"resumed": True}
