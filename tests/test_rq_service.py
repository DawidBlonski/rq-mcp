"""Tests for RQService. No real Redis instance is required; the redis
connection and RQ classes are mocked."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import redis as redis_module
from rq.exceptions import DeserializationError, InvalidJobOperation, NoSuchJobError
from rq.job import JobStatus
from rq.results import Result

from rq_mcp.services import audit
from rq_mcp.services.helpers import MAX_LIMIT
from rq_mcp.services.rq_service import RQService

REDIS_URL = "redis://localhost:6379/0"


def make_service() -> RQService:
    with patch("rq_mcp.services.rq_service.redis.from_url") as from_url:
        from_url.return_value = MagicMock()
        return RQService(REDIS_URL)


def test_get_info_when_redis_unreachable() -> None:
    service = make_service()
    service._redis.info.side_effect = redis_module.exceptions.RedisError("down")

    info = service.get_info()

    assert info["connected"] is False
    assert info["redis_version"] is None
    assert info["queue_names"] == []
    assert info["worker_count"] == 0
    assert info["redis_url"] == REDIS_URL


def test_get_info_when_redis_reachable() -> None:
    service = make_service()
    service._redis.info.return_value = {"redis_version": "7.2.0"}

    fake_queue = MagicMock(name="default")
    fake_queue.name = "default"

    with (
        patch("rq_mcp.services.rq_service.Queue.all", return_value=[fake_queue]),
        patch("rq_mcp.services.rq_service.Worker.count", return_value=2),
    ):
        info = service.get_info()

    assert info["connected"] is True
    assert info["redis_version"] == "7.2.0"
    assert info["queue_names"] == ["default"]
    assert info["worker_count"] == 2


def _fake_queue(name: str = "default", *, count: int = 0) -> MagicMock:
    """A Queue mock with .count and every per-status registry's .count set to 0
    by default, so tests only need to override what they care about."""
    queue = MagicMock()
    queue.name = name
    queue.count = count
    queue.get_job_ids.return_value = []
    for status in ("started", "finished", "failed", "deferred", "scheduled", "canceled"):
        getattr(queue, f"{status}_job_registry").count = 0
    return queue


def test_list_queues_returns_per_status_counts_and_worker_count() -> None:
    service = make_service()

    fake_queue = _fake_queue("default", count=5)
    fake_queue.failed_job_registry.count = 2

    with (
        patch("rq_mcp.services.rq_service.Queue.all", return_value=[fake_queue]),
        patch("rq_mcp.services.rq_service.Worker.count", return_value=3),
    ):
        queues = service.list_queues()

    assert queues == [
        {
            "name": "default",
            "counts": {
                "queued": 5,
                "started": 0,
                "finished": 0,
                "failed": 2,
                "deferred": 0,
                "scheduled": 0,
                "canceled": 0,
            },
            "worker_count": 3,
        }
    ]


def test_list_queues_empty_when_no_queues() -> None:
    service = make_service()

    with patch("rq_mcp.services.rq_service.Queue.all", return_value=[]):
        queues = service.list_queues()

    assert queues == []


def test_get_queue_returns_counts_and_worker_count() -> None:
    service = make_service()

    fake_queue = _fake_queue("default", count=0)

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch("rq_mcp.services.rq_service.Worker.count", return_value=1),
    ):
        result = service.get_queue("default")

    assert result["name"] == "default"
    assert result["counts"]["queued"] == 0
    assert result["worker_count"] == 1
    assert result["oldest_queued_job_age_s"] is None
    assert result["default_timeout"] == fake_queue._default_timeout


def test_get_queue_computes_oldest_job_age() -> None:
    service = make_service()

    fake_queue = _fake_queue("default", count=1)
    fake_queue.get_job_ids.return_value = ["job-1"]

    fake_job = MagicMock()
    fake_job.enqueued_at = datetime.now(UTC) - timedelta(seconds=42)

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch("rq_mcp.services.rq_service.Worker.count", return_value=0),
        patch("rq_mcp.services.rq_service.Job.fetch", return_value=fake_job),
    ):
        result = service.get_queue("default")

    assert result["oldest_queued_job_age_s"] == pytest.approx(42, abs=2)
    fake_queue.get_job_ids.assert_called_once_with(0, 1)


def _fake_full_job(**overrides: Any) -> MagicMock:
    job = MagicMock()
    job.id = "job-1"
    job.get_status.return_value = JobStatus.FINISHED
    job.origin = "default"
    job.func_name = "tasks.add"
    job.args = (2, 3)
    job.kwargs = {}
    job.description = "tasks.add(2, 3)"
    job.timeout = 180
    job.ttl = None
    job.meta = {}
    job.dependency_ids = []
    job.worker_name = "worker-1"
    job.created_at = datetime(2026, 1, 1, 12, 0, 0)
    job.enqueued_at = datetime(2026, 1, 1, 12, 0, 1)
    job.started_at = datetime(2026, 1, 1, 12, 0, 2)
    job.ended_at = datetime(2026, 1, 1, 12, 0, 3)
    for key, value in overrides.items():
        setattr(job, key, value)
    return job


def test_get_job_returns_none_when_job_does_not_exist() -> None:
    service = make_service()

    with patch("rq_mcp.services.rq_service.Job.fetch", side_effect=NoSuchJobError("no such job")):
        job = service.get_job("missing")

    assert job is None


def test_get_job_returns_full_details() -> None:
    service = make_service()
    fake_job = _fake_full_job()

    with patch("rq_mcp.services.rq_service.Job.fetch", return_value=fake_job):
        job = service.get_job("job-1")

    assert job["status"] == "finished"
    assert job["args"] == [2, 3]
    assert job["args_truncated"] is False
    assert job["kwargs"] == {}
    assert job["timeout"] == 180
    assert job["ttl"] is None
    assert job["meta"] == {}
    assert job["dependency_ids"] == []
    assert job["worker_name"] == "worker-1"
    assert job["created_at"] == "2026-01-01T12:00:00"
    assert "result" not in job
    assert "exc_info" not in job


def test_get_job_redacts_sensitive_kwargs() -> None:
    service = make_service()
    fake_job = _fake_full_job(kwargs={"password": "hunter2", "user": "dawid"})

    with patch("rq_mcp.services.rq_service.Job.fetch", return_value=fake_job):
        job = service.get_job("job-1")

    assert job["kwargs"]["password"] == "***REDACTED***"
    assert job["kwargs"]["user"] == "dawid"


class _RaisingArgs:
    """Stand-in for `job.args` that raises like RQ does on a corrupt payload."""

    def __iter__(self) -> Any:
        raise DeserializationError("bad pickle")


def test_get_job_reports_deserialization_failure_for_args() -> None:
    service = make_service()
    fake_job = _fake_full_job()
    fake_job.args = _RaisingArgs()

    with patch("rq_mcp.services.rq_service.Job.fetch", return_value=fake_job):
        job = service.get_job("job-1")

    assert job["args"]["code"] == "DESERIALIZATION_FAILED"
    assert job["args_truncated"] is False


def test_get_job_reports_job_level_error_when_fetch_raises_unexpectedly() -> None:
    service = make_service()

    with patch("rq_mcp.services.rq_service.Job.fetch", side_effect=ValueError("corrupt meta blob")):
        job = service.get_job("job-1")

    assert job == {
        "id": "job-1",
        "error": "failed to load job: corrupt meta blob",
        "code": "DESERIALIZATION_FAILED",
    }


def test_get_job_result_returns_none_when_job_does_not_exist() -> None:
    service = make_service()

    with patch("rq_mcp.services.rq_service.Job.fetch", side_effect=NoSuchJobError("nope")):
        result = service.get_job_result("missing")

    assert result is None


def test_get_job_result_returns_result_for_finished_job() -> None:
    service = make_service()
    fake_job = _fake_full_job()
    fake_job.latest_result.return_value = MagicMock(type=Result.Type.SUCCESSFUL, return_value=5)

    with patch("rq_mcp.services.rq_service.Job.fetch", return_value=fake_job):
        result = service.get_job_result("job-1")

    assert result["result"] == 5
    assert result["exc_info"] is None
    assert result["truncated"] is False


def test_get_job_result_returns_exc_info_for_failed_job() -> None:
    service = make_service()
    fake_job = _fake_full_job()
    fake_job.latest_result.return_value = MagicMock(
        type=Result.Type.FAILED, exc_string="RuntimeError: boom"
    )

    with patch("rq_mcp.services.rq_service.Job.fetch", return_value=fake_job):
        result = service.get_job_result("job-1")

    assert result["result"] is None
    assert result["exc_info"] == "RuntimeError: boom"


def test_get_job_result_none_when_no_result_yet() -> None:
    service = make_service()
    fake_job = _fake_full_job()
    fake_job.latest_result.return_value = None

    with patch("rq_mcp.services.rq_service.Job.fetch", return_value=fake_job):
        result = service.get_job_result("job-1")

    assert result["result"] is None
    assert result["exc_info"] is None
    assert result["truncated"] is False


def test_get_job_result_truncates_large_result() -> None:
    service = make_service()
    fake_job = _fake_full_job()
    fake_job.latest_result.return_value = MagicMock(
        type=Result.Type.SUCCESSFUL, return_value="x" * 10_000
    )

    with patch("rq_mcp.services.rq_service.Job.fetch", return_value=fake_job):
        result = service.get_job_result("job-1", max_bytes=100)

    assert result["truncated"] is True
    assert len(result["result"].encode("utf-8")) <= 100 + len("... (truncated)")


def test_get_job_dependents_returns_none_when_job_does_not_exist() -> None:
    service = make_service()

    with patch("rq_mcp.services.rq_service.Job.fetch", side_effect=NoSuchJobError("nope")):
        result = service.get_job_dependents("missing")

    assert result is None


def test_get_job_dependents_returns_summaries_and_skips_missing() -> None:
    service = make_service()
    fake_job = _fake_full_job()
    fake_job.dependent_ids = ["id1", "id2"]

    with (
        patch("rq_mcp.services.rq_service.Job.fetch", return_value=fake_job),
        patch(
            "rq_mcp.services.rq_service.Job.fetch_many",
            return_value=[_fake_job_summary("id1"), None],
        ),
    ):
        result = service.get_job_dependents("job-1")

    assert result["total"] == 2
    assert len(result["dependents"]) == 1
    assert result["dependents"][0] == {"id": "id1", "func_name": "tasks.add", "status": "queued"}
    assert result["truncated"] is False


def test_get_job_dependents_clamps_limit_and_flags_truncation() -> None:
    service = make_service()
    fake_job = _fake_full_job()
    fake_job.dependent_ids = ["id1", "id2", "id3"]

    with (
        patch("rq_mcp.services.rq_service.Job.fetch", return_value=fake_job),
        patch(
            "rq_mcp.services.rq_service.Job.fetch_many",
            return_value=[_fake_job_summary("id1"), _fake_job_summary("id2")],
        ) as fetch_many,
    ):
        result = service.get_job_dependents("job-1", limit=2)

    fetch_many.assert_called_once_with(["id1", "id2"], connection=service._redis)
    assert result["total"] == 3
    assert result["truncated"] is True


def test_list_jobs_rejects_invalid_status() -> None:
    service = make_service()

    try:
        service.list_jobs("default", "bogus")
        raised = False
    except ValueError:
        raised = True

    assert raised


def test_list_jobs_rejects_unsupported_status() -> None:
    service = make_service()

    for status in ("stopped", "created"):
        try:
            service.list_jobs("default", status)
            raised = False
        except ValueError:
            raised = True
        assert raised, f"expected ValueError for status={status!r}"


def _fake_job_summary(job_id: str) -> MagicMock:
    job = MagicMock()
    job.id = job_id
    job.func_name = "tasks.add"
    job.description = "tasks.add(2, 3)"
    job.get_status.return_value = JobStatus.QUEUED
    job.enqueued_at = None
    job.started_at = None
    job.ended_at = None
    return job


def test_list_jobs_queued_uses_queue_get_job_ids() -> None:
    service = make_service()

    fake_queue = MagicMock()
    fake_queue.get_job_ids.return_value = ["id1", "id2"]
    fake_queue.count = 2

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch(
            "rq_mcp.services.rq_service.Job.fetch_many",
            return_value=[_fake_job_summary("id1"), _fake_job_summary("id2")],
        ),
    ):
        result = service.list_jobs("default", "queued")

    assert result["status"] == "queued"
    assert result["total"] == 2
    assert len(result["jobs"]) == 2
    fake_queue.get_job_ids.assert_called_once_with(0, 20)


def test_list_jobs_failed_uses_failed_job_registry() -> None:
    service = make_service()

    fake_registry = MagicMock()
    fake_registry.get_job_ids.return_value = ["id1"]
    fake_registry.count = 1
    fake_queue = MagicMock()
    fake_queue.failed_job_registry = fake_registry

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch(
            "rq_mcp.services.rq_service.Job.fetch_many",
            return_value=[_fake_job_summary("id1")],
        ),
    ):
        result = service.list_jobs("default", "failed")

    assert result["status"] == "failed"
    assert result["total"] == 1
    fake_registry.get_job_ids.assert_called_once_with(0, 19)


def test_list_jobs_skips_missing_jobs_from_fetch_many() -> None:
    service = make_service()

    fake_queue = MagicMock()
    fake_queue.get_job_ids.return_value = ["id1", "id2"]
    fake_queue.count = 2

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch(
            "rq_mcp.services.rq_service.Job.fetch_many",
            return_value=[_fake_job_summary("id1"), None],
        ),
    ):
        result = service.list_jobs("default", "queued")

    assert len(result["jobs"]) == 1
    assert result["jobs"][0]["id"] == "id1"


def test_list_jobs_empty_when_no_jobs_at_status() -> None:
    service = make_service()

    fake_queue = MagicMock()
    fake_queue.get_job_ids.return_value = []
    fake_queue.count = 0

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch("rq_mcp.services.rq_service.Job.fetch_many", return_value=[]),
    ):
        result = service.list_jobs("default", "queued")

    assert result["jobs"] == []
    assert result["total"] == 0


def test_list_jobs_respects_offset_for_queued() -> None:
    service = make_service()

    fake_queue = MagicMock()
    fake_queue.get_job_ids.return_value = []
    fake_queue.count = 0

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch("rq_mcp.services.rq_service.Job.fetch_many", return_value=[]),
    ):
        result = service.list_jobs("default", "queued", offset=10, limit=5)

    fake_queue.get_job_ids.assert_called_once_with(10, 5)
    assert result["offset"] == 10
    assert result["limit"] == 5


def test_list_jobs_respects_offset_for_registry_status() -> None:
    service = make_service()

    fake_registry = MagicMock()
    fake_registry.get_job_ids.return_value = []
    fake_registry.count = 0
    fake_queue = MagicMock()
    fake_queue.failed_job_registry = fake_registry

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch("rq_mcp.services.rq_service.Job.fetch_many", return_value=[]),
    ):
        service.list_jobs("default", "failed", offset=10, limit=5)

    fake_registry.get_job_ids.assert_called_once_with(10, 14)


def test_list_jobs_clamps_limit_above_max() -> None:
    service = make_service()

    fake_queue = MagicMock()
    fake_queue.get_job_ids.return_value = []
    fake_queue.count = 0

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch("rq_mcp.services.rq_service.Job.fetch_many", return_value=[]),
    ):
        result = service.list_jobs("default", "queued", limit=500)

    assert result["limit"] == 100
    fake_queue.get_job_ids.assert_called_once_with(0, 100)


def test_list_jobs_includes_status_and_timestamps_in_summary() -> None:
    service = make_service()

    fake_queue = MagicMock()
    fake_queue.get_job_ids.return_value = ["id1"]
    fake_queue.count = 1

    fake_job = _fake_job_summary("id1")
    fake_job.get_status.return_value = JobStatus.QUEUED
    fake_job.started_at = datetime(2026, 1, 1, 12, 0, 2)
    fake_job.ended_at = None

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch("rq_mcp.services.rq_service.Job.fetch_many", return_value=[fake_job]),
    ):
        result = service.list_jobs("default", "queued")

    summary = result["jobs"][0]
    assert summary["status"] == "queued"
    assert summary["started_at"] == "2026-01-01T12:00:02"
    assert summary["ended_at"] is None


def _fake_failed_job(
    job_id: str, func_name: str, exc_string: str | None, ended_at: datetime | None
) -> MagicMock:
    job = MagicMock()
    job.id = job_id
    job.func_name = func_name
    job.ended_at = ended_at
    job.latest_result.return_value = (
        MagicMock(exc_string=exc_string) if exc_string is not None else None
    )
    return job


def test_summarize_failures_groups_by_func_name_and_exception_type() -> None:
    service = make_service()

    fake_registry = MagicMock()
    fake_registry.get_job_ids.return_value = ["a", "b", "c"]
    fake_queue = MagicMock()
    fake_queue.failed_job_registry = fake_registry

    jobs = [
        _fake_failed_job("a", "tasks.add", "RuntimeError: boom", datetime(2026, 1, 1, 10, 0, 0)),
        _fake_failed_job("b", "tasks.add", "RuntimeError: boom", datetime(2026, 1, 1, 11, 0, 0)),
        _fake_failed_job("c", "tasks.add", "ValueError: bad input", datetime(2026, 1, 1, 12, 0, 0)),
    ]

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch("rq_mcp.services.rq_service.Job.fetch_many", return_value=jobs),
    ):
        result = service.summarize_failures("default")

    assert result["scanned"] == 3
    failures = {f["exc_type"]: f for f in result["failures"]}
    assert failures["RuntimeError"]["count"] == 2
    assert failures["RuntimeError"]["first_failure_at"] == "2026-01-01T10:00:00"
    assert failures["RuntimeError"]["last_failure_at"] == "2026-01-01T11:00:00"
    assert failures["ValueError"]["count"] == 1


def test_summarize_failures_respects_limit() -> None:
    service = make_service()

    fake_registry = MagicMock()
    fake_registry.get_job_ids.return_value = []
    fake_queue = MagicMock()
    fake_queue.failed_job_registry = fake_registry

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch("rq_mcp.services.rq_service.Job.fetch_many", return_value=[]),
    ):
        service.summarize_failures("default", limit=50)

    fake_registry.get_job_ids.assert_called_once_with(0, 49)


def test_summarize_failures_empty_registry() -> None:
    service = make_service()

    fake_registry = MagicMock()
    fake_registry.get_job_ids.return_value = []
    fake_queue = MagicMock()
    fake_queue.failed_job_registry = fake_registry

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch("rq_mcp.services.rq_service.Job.fetch_many", return_value=[]),
    ):
        result = service.summarize_failures("default")

    assert result == {"queue": "default", "scanned": 0, "failures": []}


def test_summarize_failures_handles_exception_with_no_message() -> None:
    service = make_service()

    fake_registry = MagicMock()
    fake_registry.get_job_ids.return_value = ["a"]
    fake_queue = MagicMock()
    fake_queue.failed_job_registry = fake_registry

    jobs = [_fake_failed_job("a", "tasks.add", "SystemExit", datetime(2026, 1, 1, 10, 0, 0))]

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch("rq_mcp.services.rq_service.Job.fetch_many", return_value=jobs),
    ):
        result = service.summarize_failures("default")

    assert result["failures"][0]["exc_type"] == "SystemExit"


def test_summarize_failures_handles_missing_result() -> None:
    service = make_service()

    fake_registry = MagicMock()
    fake_registry.get_job_ids.return_value = ["a"]
    fake_queue = MagicMock()
    fake_queue.failed_job_registry = fake_registry

    jobs = [_fake_failed_job("a", "tasks.add", None, None)]

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch("rq_mcp.services.rq_service.Job.fetch_many", return_value=jobs),
    ):
        result = service.summarize_failures("default")

    assert result["failures"][0]["exc_type"] == "Unknown"
    assert result["failures"][0]["first_failure_at"] is None


def _fake_worker(
    name: str,
    *,
    state: str = "idle",
    current_job_id: str | None = None,
    last_heartbeat: datetime | None = None,
) -> MagicMock:
    worker = MagicMock()
    worker.name = name
    worker.get_state.return_value = state
    worker.queue_names.return_value = ["default"]
    worker.get_current_job_id.return_value = current_job_id
    worker.last_heartbeat = last_heartbeat or (datetime.now(UTC) - timedelta(seconds=5))
    worker.successful_job_count = 3
    worker.failed_job_count = 1
    return worker


def test_list_workers_returns_summaries_for_each_worker() -> None:
    service = make_service()

    workers = [_fake_worker("w1"), _fake_worker("w2", state="busy", current_job_id="job-9")]

    with patch("rq_mcp.services.rq_service.Worker.all", return_value=workers):
        result = service.list_workers()

    assert len(result) == 2
    assert result[0]["name"] == "w1"
    assert result[0]["state"] == "idle"
    assert result[0]["queue_names"] == ["default"]
    assert result[0]["current_job_id"] is None
    assert result[0]["successful_job_count"] == 3
    assert result[0]["failed_job_count"] == 1
    assert result[1]["name"] == "w2"
    assert result[1]["state"] == "busy"
    assert result[1]["current_job_id"] == "job-9"


def test_list_workers_empty_when_no_workers() -> None:
    service = make_service()

    with patch("rq_mcp.services.rq_service.Worker.all", return_value=[]):
        result = service.list_workers()

    assert result == []


def test_list_workers_includes_current_job_id_when_busy() -> None:
    service = make_service()

    workers = [_fake_worker("w1", state="busy", current_job_id="job-42")]

    with patch("rq_mcp.services.rq_service.Worker.all", return_value=workers):
        result = service.list_workers()

    assert result[0]["state"] == "busy"
    assert result[0]["current_job_id"] == "job-42"


def test_list_workers_current_job_id_none_when_idle() -> None:
    service = make_service()

    workers = [_fake_worker("w1")]

    with patch("rq_mcp.services.rq_service.Worker.all", return_value=workers):
        result = service.list_workers()

    assert result[0]["current_job_id"] is None


def test_list_workers_includes_heartbeat_age() -> None:
    service = make_service()

    workers = [_fake_worker("w1", last_heartbeat=datetime.now(UTC) - timedelta(seconds=30))]

    with patch("rq_mcp.services.rq_service.Worker.all", return_value=workers):
        result = service.list_workers()

    assert result[0]["last_heartbeat_age_s"] == pytest.approx(30, abs=2)


def test_list_workers_filters_by_queue() -> None:
    service = make_service()

    with (
        patch("rq_mcp.services.rq_service.Queue") as queue_cls,
        patch("rq_mcp.services.rq_service.Worker.all", return_value=[]) as worker_all,
    ):
        fake_queue = MagicMock()
        queue_cls.return_value = fake_queue
        service.list_workers("reports")

    queue_cls.assert_called_once_with("reports", connection=service._redis)
    worker_all.assert_called_once_with(connection=service._redis, queue=fake_queue)


def test_list_workers_no_queue_filter_by_default() -> None:
    service = make_service()

    with patch("rq_mcp.services.rq_service.Worker.all", return_value=[]) as worker_all:
        service.list_workers()

    worker_all.assert_called_once_with(connection=service._redis, queue=None)


def test_get_worker_returns_none_when_worker_does_not_exist() -> None:
    service = make_service()

    with patch("rq_mcp.services.rq_service.Worker.find_by_key", return_value=None):
        worker = service.get_worker("missing")

    assert worker is None


def test_get_worker_returns_full_details_for_existing_worker() -> None:
    service = make_service()

    fake_worker = MagicMock()
    fake_worker.name = "w1"
    fake_worker.get_state.return_value = "idle"
    fake_worker.hostname = "host1"
    fake_worker.ip_address = "127.0.0.1"
    fake_worker.pid = 123
    fake_worker.queue_names.return_value = ["default", "reports"]
    fake_worker.get_current_job_id.return_value = None
    fake_worker.birth_date = datetime(2026, 1, 1, 9, 0, 0, tzinfo=UTC)
    fake_worker.last_heartbeat = datetime.now(UTC) - timedelta(seconds=42)
    fake_worker.successful_job_count = 5
    fake_worker.failed_job_count = 0
    fake_worker.total_working_time = 12.5

    with patch("rq_mcp.services.rq_service.Worker.find_by_key", return_value=fake_worker):
        worker = service.get_worker("w1")

    assert worker["name"] == "w1"
    assert worker["state"] == "idle"
    assert worker["hostname"] == "host1"
    assert worker["ip_address"] == "127.0.0.1"
    assert worker["pid"] == 123
    assert worker["queue_names"] == ["default", "reports"]
    assert worker["current_job_id"] is None
    assert worker["birth_date"] == "2026-01-01T09:00:00+00:00"
    assert worker["last_heartbeat_age_s"] == pytest.approx(42, abs=2)
    assert worker["successful_job_count"] == 5
    assert worker["failed_job_count"] == 0
    assert worker["total_working_time"] == 12.5


def test_get_worker_uses_correct_redis_key_prefix() -> None:
    service = make_service()

    with patch("rq_mcp.services.rq_service.Worker.find_by_key", return_value=None) as find_by_key:
        service.get_worker("myworker")

    find_by_key.assert_called_once_with("rq:worker:myworker", connection=service._redis)


def test_list_scheduled_jobs_returns_id_function_and_scheduled_time() -> None:
    service = make_service()

    fake_registry = MagicMock()
    fake_registry.get_job_ids.return_value = ["a", "b"]
    fake_registry.count = 2
    scheduled_times = {
        "a": datetime(2026, 2, 1, 9, 0, 0, tzinfo=UTC),
        "b": datetime(2026, 2, 1, 10, 0, 0, tzinfo=UTC),
    }
    fake_registry.get_scheduled_time.side_effect = lambda job_id: scheduled_times[job_id]

    fake_queue = MagicMock()
    fake_queue.scheduled_job_registry = fake_registry

    jobs = [_fake_job_summary("a"), _fake_job_summary("b")]

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch("rq_mcp.services.rq_service.Job.fetch_many", return_value=jobs),
    ):
        result = service.list_scheduled_jobs("default")

    assert result["total"] == 2
    assert result["jobs"] == [
        {"id": "a", "func_name": "tasks.add", "scheduled_time": "2026-02-01T09:00:00+00:00"},
        {"id": "b", "func_name": "tasks.add", "scheduled_time": "2026-02-01T10:00:00+00:00"},
    ]


def test_list_scheduled_jobs_respects_offset_and_limit() -> None:
    service = make_service()

    fake_registry = MagicMock()
    fake_registry.get_job_ids.return_value = []
    fake_registry.count = 0
    fake_queue = MagicMock()
    fake_queue.scheduled_job_registry = fake_registry

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch("rq_mcp.services.rq_service.Job.fetch_many", return_value=[]),
    ):
        result = service.list_scheduled_jobs("default", offset=5, limit=10)

    fake_registry.get_job_ids.assert_called_once_with(5, 14)
    assert result["offset"] == 5
    assert result["limit"] == 10


def test_list_scheduled_jobs_empty_when_none_scheduled() -> None:
    service = make_service()

    fake_registry = MagicMock()
    fake_registry.get_job_ids.return_value = []
    fake_registry.count = 0
    fake_queue = MagicMock()
    fake_queue.scheduled_job_registry = fake_registry

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch("rq_mcp.services.rq_service.Job.fetch_many", return_value=[]),
    ):
        result = service.list_scheduled_jobs("default")

    assert result["jobs"] == []
    assert result["total"] == 0


def test_list_scheduled_jobs_skips_job_that_vanishes_before_scheduled_time_lookup() -> None:
    service = make_service()

    fake_registry = MagicMock()
    fake_registry.get_job_ids.return_value = ["a"]
    fake_registry.count = 1
    fake_registry.get_scheduled_time.side_effect = NoSuchJobError("gone")
    fake_queue = MagicMock()
    fake_queue.scheduled_job_registry = fake_registry

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch("rq_mcp.services.rq_service.Job.fetch_many", return_value=[_fake_job_summary("a")]),
    ):
        result = service.list_scheduled_jobs("default")

    assert result["jobs"] == []


def _fake_redis_info(sections: dict[str, dict[str, Any]]) -> Any:
    def info(section: str | None = None) -> dict[str, Any]:
        return sections.get(section, {})

    return info


def test_redis_info_returns_default_sections() -> None:
    service = make_service()
    service._redis.info.side_effect = _fake_redis_info(
        {
            "memory": {"used_memory": 100, "maxmemory": 0, "maxmemory_policy": "noeviction"},
            "clients": {"connected_clients": 3},
            "stats": {"evicted_keys": 0},
            "keyspace": {"db0": {"keys": 5, "expires": 0}},
        }
    )

    result = service.redis_info()

    assert result == {
        "used_memory": 100,
        "maxmemory": 0,
        "maxmemory_policy": "noeviction",
        "connected_clients": 3,
        "evicted_keys": 0,
        "keyspace": {"db0": 5},
    }


def test_redis_info_respects_custom_sections() -> None:
    service = make_service()
    service._redis.info.side_effect = _fake_redis_info(
        {"clients": {"connected_clients": 7}},
    )

    result = service.redis_info(["clients"])

    assert result == {"connected_clients": 7}


def test_redis_info_ignores_unknown_sections() -> None:
    service = make_service()
    service._redis.info.side_effect = _fake_redis_info({})

    result = service.redis_info(["bogus"])

    assert result["ignored_sections"] == ["bogus"]


def _fake_health_queue(
    name: str = "default",
    *,
    queued: int = 0,
    failed: int = 0,
    started_job_ids: list[str] | None = None,
) -> MagicMock:
    queue = MagicMock()
    queue.name = name
    queue.count = queued
    queue.get_job_ids.return_value = []
    for status in ("started", "finished", "failed", "deferred", "scheduled", "canceled"):
        getattr(queue, f"{status}_job_registry").count = 0
    queue.failed_job_registry.count = failed
    ids = started_job_ids or []
    queue.started_job_registry.count = len(ids)
    queue.started_job_registry.get_job_ids.return_value = ids
    return queue


def _healthy_redis_info() -> Any:
    return _fake_redis_info(
        {
            "memory": {"maxmemory_policy": "noeviction"},
            "stats": {"evicted_keys": 0},
        }
    )


def test_health_check_ok_when_clean() -> None:
    service = make_service()
    service._redis.info.side_effect = _healthy_redis_info()

    with (
        patch("rq_mcp.services.rq_service.Queue.all", return_value=[]),
        patch("rq_mcp.services.rq_service.Worker.all", return_value=[]),
    ):
        result = service.health_check()

    assert result == {"ok": True, "findings": []}


def test_health_check_detects_queue_no_workers() -> None:
    service = make_service()
    service._redis.info.side_effect = _healthy_redis_info()
    queue = _fake_health_queue("default", queued=1)

    with (
        patch("rq_mcp.services.rq_service.Queue.all", return_value=[queue]),
        patch("rq_mcp.services.rq_service.Worker.all", return_value=[]),
        patch("rq_mcp.services.rq_service.Worker.count", return_value=0),
    ):
        result = service.health_check()

    codes = [f["code"] for f in result["findings"]]
    assert "QUEUE_NO_WORKERS" in codes
    assert result["ok"] is False


def test_health_check_no_queue_no_workers_finding_when_workers_present() -> None:
    service = make_service()
    service._redis.info.side_effect = _healthy_redis_info()
    queue = _fake_health_queue("default", queued=1)
    workers = [_fake_worker("w1")]

    with (
        patch("rq_mcp.services.rq_service.Queue.all", return_value=[queue]),
        patch("rq_mcp.services.rq_service.Worker.all", return_value=workers),
        patch("rq_mcp.services.rq_service.Worker.count", return_value=1),
    ):
        result = service.health_check()

    codes = [f["code"] for f in result["findings"]]
    assert "QUEUE_NO_WORKERS" not in codes


def test_health_check_detects_worker_stale_heartbeat() -> None:
    service = make_service()
    service._redis.info.side_effect = _healthy_redis_info()
    stale_worker = _fake_worker("w1", last_heartbeat=datetime.now(UTC) - timedelta(seconds=1000))

    with (
        patch("rq_mcp.services.rq_service.Queue.all", return_value=[]),
        patch("rq_mcp.services.rq_service.Worker.all", return_value=[stale_worker]),
    ):
        result = service.health_check()

    codes = [f["code"] for f in result["findings"]]
    assert "WORKER_STALE_HEARTBEAT" in codes


def test_health_check_detects_orphaned_started_job() -> None:
    service = make_service()
    service._redis.info.side_effect = _healthy_redis_info()
    queue = _fake_health_queue("default", started_job_ids=["a"])

    orphan_job = MagicMock()
    orphan_job.id = "a"
    orphan_job.worker_name = "ghost-worker"

    with (
        patch("rq_mcp.services.rq_service.Queue.all", return_value=[queue]),
        patch("rq_mcp.services.rq_service.Worker.all", return_value=[]),
        patch("rq_mcp.services.rq_service.Worker.count", return_value=0),
        patch("rq_mcp.services.rq_service.Job.fetch_many", return_value=[orphan_job]),
    ):
        result = service.health_check()

    finding = next(f for f in result["findings"] if f["code"] == "ORPHANED_STARTED_JOB")
    assert finding["details"]["job_id"] == "a"
    assert finding["details"]["worker_name"] == "ghost-worker"


def test_health_check_no_orphan_when_worker_still_registered() -> None:
    service = make_service()
    service._redis.info.side_effect = _healthy_redis_info()
    queue = _fake_health_queue("default", started_job_ids=["a"])

    live_job = MagicMock()
    live_job.id = "a"
    live_job.worker_name = "w1"

    with (
        patch("rq_mcp.services.rq_service.Queue.all", return_value=[queue]),
        patch("rq_mcp.services.rq_service.Worker.all", return_value=[_fake_worker("w1")]),
        patch("rq_mcp.services.rq_service.Worker.count", return_value=1),
        patch("rq_mcp.services.rq_service.Job.fetch_many", return_value=[live_job]),
    ):
        result = service.health_check()

    codes = [f["code"] for f in result["findings"]]
    assert "ORPHANED_STARTED_JOB" not in codes


def test_health_check_detects_oldest_job_too_old() -> None:
    service = make_service()
    service._redis.info.side_effect = _healthy_redis_info()
    queue = _fake_health_queue("default", queued=1)
    queue.get_job_ids.return_value = ["job-1"]

    old_job = MagicMock()
    old_job.id = "job-1"
    old_job.enqueued_at = datetime.now(UTC) - timedelta(seconds=1000)

    with (
        patch("rq_mcp.services.rq_service.Queue.all", return_value=[queue]),
        patch("rq_mcp.services.rq_service.Worker.all", return_value=[_fake_worker("w1")]),
        patch("rq_mcp.services.rq_service.Worker.count", return_value=1),
        patch("rq_mcp.services.rq_service.Job.fetch", return_value=old_job),
    ):
        result = service.health_check()

    finding = next(f for f in result["findings"] if f["code"] == "OLDEST_JOB_TOO_OLD")
    assert finding["details"]["job_id"] == "job-1"


def test_health_check_detects_high_failure_count() -> None:
    service = make_service()
    service._redis.info.side_effect = _healthy_redis_info()
    queue = _fake_health_queue("default", failed=100)

    with (
        patch("rq_mcp.services.rq_service.Queue.all", return_value=[queue]),
        patch("rq_mcp.services.rq_service.Worker.all", return_value=[_fake_worker("w1")]),
        patch("rq_mcp.services.rq_service.Worker.count", return_value=1),
    ):
        result = service.health_check()

    finding = next(f for f in result["findings"] if f["code"] == "HIGH_FAILURE_COUNT")
    assert finding["details"]["failed_count"] == 100


def test_health_check_detects_redis_eviction_risk_from_policy() -> None:
    service = make_service()
    service._redis.info.side_effect = _fake_redis_info(
        {"memory": {"maxmemory_policy": "allkeys-lru"}, "stats": {"evicted_keys": 0}}
    )

    with (
        patch("rq_mcp.services.rq_service.Queue.all", return_value=[]),
        patch("rq_mcp.services.rq_service.Worker.all", return_value=[]),
    ):
        result = service.health_check()

    finding = next(f for f in result["findings"] if f["code"] == "REDIS_EVICTION_RISK")
    assert finding["details"]["maxmemory_policy"] == "allkeys-lru"


def test_health_check_detects_redis_eviction_risk_from_evicted_keys() -> None:
    service = make_service()
    service._redis.info.side_effect = _fake_redis_info(
        {"memory": {"maxmemory_policy": "noeviction"}, "stats": {"evicted_keys": 3}}
    )

    with (
        patch("rq_mcp.services.rq_service.Queue.all", return_value=[]),
        patch("rq_mcp.services.rq_service.Worker.all", return_value=[]),
    ):
        result = service.health_check()

    finding = next(f for f in result["findings"] if f["code"] == "REDIS_EVICTION_RISK")
    assert finding["details"]["evicted_keys"] == 3


def test_list_task_functions_returns_empty_without_whitelist_path() -> None:
    service = make_service()
    assert service.list_task_functions() == []


def test_list_task_functions_loads_from_configured_path(tmp_path) -> None:
    toml_file = tmp_path / "whitelist.toml"
    toml_file.write_text('[[functions]]\nname = "tasks.add"\n')

    with patch("rq_mcp.services.rq_service.redis.from_url") as from_url:
        from_url.return_value = MagicMock()
        service = RQService(REDIS_URL, task_whitelist_path=str(toml_file))

    result = service.list_task_functions()

    assert result == [{"name": "tasks.add", "description": "", "args": []}]


def _service_with_whitelist(tmp_path, *names: str) -> RQService:
    toml_file = tmp_path / "whitelist.toml"
    toml_file.write_text("\n".join(f'[[functions]]\nname = "{n}"\n' for n in names))
    with patch("rq_mcp.services.rq_service.redis.from_url") as from_url:
        from_url.return_value = MagicMock()
        return RQService(REDIS_URL, task_whitelist_path=str(toml_file))


def test_enqueue_task_rejects_non_whitelisted_function(tmp_path) -> None:
    service = _service_with_whitelist(tmp_path, "tasks.add")

    with pytest.raises(ValueError, match="not in the enqueue whitelist"):
        service.enqueue_task("default", "tasks.danger")


def test_enqueue_task_audit_logs_rejected_attempt(
    tmp_path, caplog: pytest.LogCaptureFixture
) -> None:
    import logging

    service = _service_with_whitelist(tmp_path, "tasks.add")

    with (
        caplog.at_level(logging.INFO, logger="rq_mcp.audit"),
        pytest.raises(ValueError),
    ):
        service.enqueue_task("default", "tasks.danger")

    assert len(caplog.records) == 1
    assert "rejected" in caplog.records[0].message


def test_enqueue_task_rejects_both_at_and_in_seconds(tmp_path) -> None:
    service = _service_with_whitelist(tmp_path, "tasks.add")

    with pytest.raises(ValueError, match="at most one"):
        service.enqueue_task("default", "tasks.add", at="2026-01-01T00:00:00+00:00", in_seconds=5)


def test_enqueue_task_rejects_invalid_at(tmp_path) -> None:
    service = _service_with_whitelist(tmp_path, "tasks.add")

    with pytest.raises(ValueError, match="Invalid 'at' datetime"):
        service.enqueue_task("default", "tasks.add", at="not-a-datetime")


def test_enqueue_task_enqueues_immediately_when_whitelisted(tmp_path) -> None:
    service = _service_with_whitelist(tmp_path, "tasks.add")

    fake_job = MagicMock()
    fake_job.id = "job-1"
    fake_job.get_status.return_value = JobStatus.QUEUED
    fake_queue = MagicMock()
    fake_queue.enqueue_call.return_value = fake_job

    with patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue):
        result = service.enqueue_task(
            "default", "tasks.add", args=[2, 3], kwargs={}, job_timeout=60
        )

    fake_queue.enqueue_call.assert_called_once_with(
        func="tasks.add", args=[2, 3], kwargs={}, timeout=60, result_ttl=None
    )
    assert result == {
        "id": "job-1",
        "queue": "default",
        "func_name": "tasks.add",
        "status": "queued",
    }


def test_enqueue_task_schedules_at_absolute_time(tmp_path) -> None:
    service = _service_with_whitelist(tmp_path, "tasks.add")

    fake_job = MagicMock()
    fake_job.id = "job-2"
    fake_job.get_status.return_value = JobStatus.SCHEDULED
    fake_queue = MagicMock()
    fake_queue.enqueue_at.return_value = fake_job

    with patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue):
        result = service.enqueue_task("default", "tasks.add", at="2026-01-01T12:00:00+00:00")

    assert fake_queue.enqueue_at.call_args.args[0] == datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
    assert result["status"] == "scheduled"


def test_enqueue_task_schedules_in_seconds(tmp_path) -> None:
    service = _service_with_whitelist(tmp_path, "tasks.add")

    fake_job = MagicMock()
    fake_job.id = "job-3"
    fake_job.get_status.return_value = JobStatus.SCHEDULED
    fake_queue = MagicMock()
    fake_queue.enqueue_in.return_value = fake_job

    with patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue):
        service.enqueue_task("default", "tasks.add", in_seconds=30)

    fake_queue.enqueue_in.assert_called_once()
    assert fake_queue.enqueue_in.call_args.args[0] == timedelta(seconds=30)


def test_requeue_job_returns_none_error_when_job_does_not_exist() -> None:
    service = make_service()

    with patch("rq_mcp.services.rq_service.Job.fetch", side_effect=NoSuchJobError("nope")):
        with pytest.raises(ValueError, match="not found"):
            service.requeue_job("missing")


def test_requeue_job_requeues_a_failed_job() -> None:
    service = make_service()

    fake_job = MagicMock()
    # First call is the pre-check (refresh=False, must be 'failed');
    # second is the post-requeue status read (refresh=True).
    fake_job.get_status.side_effect = [JobStatus.FAILED, JobStatus.QUEUED]

    with patch("rq_mcp.services.rq_service.Job.fetch", return_value=fake_job):
        result = service.requeue_job("job-1")

    fake_job.requeue.assert_called_once()
    assert result == {"id": "job-1", "status": "queued"}


def test_requeue_job_rejects_job_not_in_failed_status() -> None:
    service = make_service()

    fake_job = MagicMock()
    fake_job.get_status.return_value = JobStatus.QUEUED

    with patch("rq_mcp.services.rq_service.Job.fetch", return_value=fake_job):
        with pytest.raises(ValueError, match="must be 'failed'"):
            service.requeue_job("job-1")

    fake_job.requeue.assert_not_called()


def test_requeue_job_wraps_unexpected_invalid_job_operation() -> None:
    """If RQ's requeue() still raises InvalidJobOperation despite our
    status pre-check (e.g. a race), it's wrapped as a ValueError too --
    RQ's exception here carries no message, so we don't rely on str(exc)."""
    service = make_service()

    fake_job = MagicMock()
    fake_job.get_status.return_value = JobStatus.FAILED
    fake_job.requeue.side_effect = InvalidJobOperation()

    with patch("rq_mcp.services.rq_service.Job.fetch", return_value=fake_job):
        with pytest.raises(ValueError, match="Cannot requeue"):
            service.requeue_job("job-1")


def _fake_failing_job_for_requeue(job_id: str, func_name: str, exc_string: str | None) -> MagicMock:
    job = MagicMock()
    job.id = job_id
    job.func_name = func_name
    job.latest_result.return_value = (
        MagicMock(exc_string=exc_string) if exc_string is not None else None
    )
    return job


def test_requeue_failed_dry_run_does_not_mutate() -> None:
    service = make_service()

    fake_registry = MagicMock()
    fake_registry.get_job_ids.return_value = ["a", "b"]
    fake_queue = MagicMock()
    fake_queue.failed_job_registry = fake_registry

    jobs = [
        _fake_failing_job_for_requeue("a", "tasks.add", "RuntimeError: boom"),
        _fake_failing_job_for_requeue("b", "tasks.add", "RuntimeError: boom"),
    ]

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch("rq_mcp.services.rq_service.Job.fetch_many", return_value=jobs),
    ):
        result = service.requeue_failed("default")

    assert result["dry_run"] is True
    assert result["matched"] == 2
    assert result["job_ids"] == ["a", "b"]
    for job in jobs:
        job.requeue.assert_not_called()


def test_requeue_failed_real_run_requeues_matching_jobs() -> None:
    service = make_service()

    fake_registry = MagicMock()
    fake_registry.get_job_ids.return_value = ["a", "b"]
    fake_queue = MagicMock()
    fake_queue.failed_job_registry = fake_registry

    jobs = [
        _fake_failing_job_for_requeue("a", "tasks.add", "RuntimeError: boom"),
        _fake_failing_job_for_requeue("b", "tasks.other", "ValueError: bad"),
    ]

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch("rq_mcp.services.rq_service.Job.fetch_many", return_value=jobs),
    ):
        result = service.requeue_failed("default", func_name="tasks.add", dry_run=False)

    assert result["dry_run"] is False
    assert result["matched"] == 1
    assert result["requeued"] == 1
    assert result["job_ids"] == ["a"]
    jobs[0].requeue.assert_called_once()
    jobs[1].requeue.assert_not_called()


def test_requeue_failed_filters_by_exc_type() -> None:
    service = make_service()

    fake_registry = MagicMock()
    fake_registry.get_job_ids.return_value = ["a", "b"]
    fake_queue = MagicMock()
    fake_queue.failed_job_registry = fake_registry

    jobs = [
        _fake_failing_job_for_requeue("a", "tasks.add", "RuntimeError: boom"),
        _fake_failing_job_for_requeue("b", "tasks.add", "ValueError: bad"),
    ]

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch("rq_mcp.services.rq_service.Job.fetch_many", return_value=jobs),
    ):
        result = service.requeue_failed("default", exc_type="ValueError")

    assert result["matched"] == 1
    assert result["job_ids"] == ["b"]


def test_requeue_failed_empty_when_no_matches() -> None:
    service = make_service()

    fake_registry = MagicMock()
    fake_registry.get_job_ids.return_value = []
    fake_queue = MagicMock()
    fake_queue.failed_job_registry = fake_registry

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch("rq_mcp.services.rq_service.Job.fetch_many", return_value=[]),
    ):
        result = service.requeue_failed("default")

    assert result["matched"] == 0
    assert result["job_ids"] == []


def test_cancel_job_returns_error_when_job_does_not_exist() -> None:
    service = make_service()

    with patch("rq_mcp.services.rq_service.Job.fetch", side_effect=NoSuchJobError("nope")):
        with pytest.raises(ValueError, match="not found"):
            service.cancel_job("missing")


@pytest.mark.parametrize("status", [JobStatus.QUEUED, JobStatus.SCHEDULED, JobStatus.DEFERRED])
def test_cancel_job_cancels_from_cancelable_statuses(status: JobStatus) -> None:
    service = make_service()

    fake_job = MagicMock()
    fake_job.get_status.side_effect = [status, JobStatus.CANCELED]

    with patch("rq_mcp.services.rq_service.Job.fetch", return_value=fake_job):
        result = service.cancel_job("job-1")

    fake_job.cancel.assert_called_once()
    assert result == {"id": "job-1", "status": "canceled"}


@pytest.mark.parametrize(
    "status", [JobStatus.STARTED, JobStatus.FINISHED, JobStatus.FAILED, JobStatus.CANCELED]
)
def test_cancel_job_rejects_non_cancelable_statuses(status: JobStatus) -> None:
    service = make_service()

    fake_job = MagicMock()
    fake_job.get_status.return_value = status

    with patch("rq_mcp.services.rq_service.Job.fetch", return_value=fake_job):
        with pytest.raises(ValueError, match="Cannot cancel"):
            service.cancel_job("job-1")

    fake_job.cancel.assert_not_called()


def _fake_queued_job(
    job_id: str, func_name: str, status: JobStatus = JobStatus.QUEUED
) -> MagicMock:
    job = MagicMock()
    job.id = job_id
    job.func_name = func_name
    job.get_status.return_value = status
    return job


def test_cancel_queued_dry_run_does_not_mutate() -> None:
    service = make_service()

    fake_queue = MagicMock()
    fake_queue.get_job_ids.return_value = ["a", "b"]

    jobs = [
        _fake_queued_job("a", "tasks.add"),
        _fake_queued_job("b", "tasks.add"),
    ]

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch("rq_mcp.services.rq_service.Job.fetch_many", return_value=jobs),
    ):
        result = service.cancel_queued("default")

    assert result["dry_run"] is True
    assert result["matched"] == 2
    assert result["job_ids"] == ["a", "b"]
    for job in jobs:
        job.cancel.assert_not_called()


def test_cancel_queued_real_run_cancels_matching_jobs_only() -> None:
    service = make_service()

    fake_queue = MagicMock()
    fake_queue.get_job_ids.return_value = ["a", "b"]

    jobs = [
        _fake_queued_job("a", "tasks.add"),
        _fake_queued_job("b", "tasks.other"),
    ]

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch("rq_mcp.services.rq_service.Job.fetch_many", return_value=jobs),
    ):
        result = service.cancel_queued("default", func_name="tasks.add", dry_run=False)

    assert result["dry_run"] is False
    assert result["matched"] == 1
    assert result["canceled"] == 1
    assert result["job_ids"] == ["a"]
    jobs[0].cancel.assert_called_once()
    jobs[1].cancel.assert_not_called()


def test_cancel_queued_filter_excludes_non_queued_status() -> None:
    service = make_service()

    fake_queue = MagicMock()
    fake_queue.get_job_ids.return_value = ["a", "b"]

    jobs = [
        _fake_queued_job("a", "tasks.add", status=JobStatus.QUEUED),
        _fake_queued_job("b", "tasks.add", status=JobStatus.STARTED),
    ]

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch("rq_mcp.services.rq_service.Job.fetch_many", return_value=jobs),
    ):
        result = service.cancel_queued("default")

    assert result["matched"] == 1
    assert result["job_ids"] == ["a"]


def test_cancel_queued_empty_when_no_matches() -> None:
    service = make_service()

    fake_queue = MagicMock()
    fake_queue.get_job_ids.return_value = []

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch("rq_mcp.services.rq_service.Job.fetch_many", return_value=[]),
    ):
        result = service.cancel_queued("default")

    assert result["matched"] == 0
    assert result["job_ids"] == []


def test_cancel_queued_skips_job_that_raced_out_of_queued_before_cancel() -> None:
    service = make_service()

    fake_queue = MagicMock()
    fake_queue.get_job_ids.return_value = ["a"]

    job = _fake_queued_job("a", "tasks.add")
    # Queued during the scan, but started by a worker before cancel() runs.
    job.get_status.side_effect = [JobStatus.QUEUED, JobStatus.STARTED]

    with (
        patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue),
        patch("rq_mcp.services.rq_service.Job.fetch_many", return_value=[job]),
    ):
        result = service.cancel_queued("default", dry_run=False)

    assert result["matched"] == 1
    assert result["canceled"] == 0
    job.cancel.assert_not_called()


def test_stop_running_job_returns_error_when_job_does_not_exist() -> None:
    service = make_service()

    with patch("rq_mcp.services.rq_service.Job.fetch", side_effect=NoSuchJobError("nope")):
        with pytest.raises(ValueError, match="not found"):
            service.stop_running_job("missing")


def test_stop_running_job_sends_stop_command_for_started_job() -> None:
    service = make_service()

    fake_job = MagicMock()
    fake_job.get_status.return_value = JobStatus.STARTED
    fake_job.worker_name = "worker-1"

    with (
        patch("rq_mcp.services.rq_service.Job.fetch", return_value=fake_job),
        patch("rq_mcp.services.rq_service.send_stop_job_command") as send_stop,
    ):
        result = service.stop_running_job("job-1")

    send_stop.assert_called_once_with(service._redis, "job-1")
    assert result == {"id": "job-1", "stop_requested": True}


@pytest.mark.parametrize(
    "status", [JobStatus.QUEUED, JobStatus.FINISHED, JobStatus.FAILED, JobStatus.SCHEDULED]
)
def test_stop_running_job_rejects_non_started_statuses(status: JobStatus) -> None:
    service = make_service()

    fake_job = MagicMock()
    fake_job.get_status.return_value = status

    with (
        patch("rq_mcp.services.rq_service.Job.fetch", return_value=fake_job),
        patch("rq_mcp.services.rq_service.send_stop_job_command") as send_stop,
    ):
        with pytest.raises(ValueError, match="must be 'started'"):
            service.stop_running_job("job-1")

    send_stop.assert_not_called()


def test_stop_running_job_wraps_invalid_job_operation_from_rq() -> None:
    service = make_service()

    fake_job = MagicMock()
    fake_job.get_status.return_value = JobStatus.STARTED

    with (
        patch("rq_mcp.services.rq_service.Job.fetch", return_value=fake_job),
        patch(
            "rq_mcp.services.rq_service.send_stop_job_command",
            side_effect=InvalidJobOperation("Job is not currently executing"),
        ),
    ):
        with pytest.raises(ValueError, match="Cannot stop"):
            service.stop_running_job("job-1")


def test_delete_job_returns_error_when_job_does_not_exist() -> None:
    service = make_service()

    with patch("rq_mcp.services.rq_service.Job.fetch", side_effect=NoSuchJobError("nope")):
        with pytest.raises(ValueError, match="not found"):
            service.delete_job("missing")


def test_delete_job_refused_without_confirm_or_dry_run() -> None:
    service = make_service()

    fake_job = MagicMock()
    with patch("rq_mcp.services.rq_service.Job.fetch", return_value=fake_job):
        with pytest.raises(ValueError, match="requires confirm=True"):
            service.delete_job("job-1")

    fake_job.delete.assert_not_called()


def test_delete_job_dry_run_does_not_mutate() -> None:
    service = make_service()

    fake_job = MagicMock()
    with patch("rq_mcp.services.rq_service.Job.fetch", return_value=fake_job):
        result = service.delete_job("job-1", dry_run=True)

    fake_job.delete.assert_not_called()
    assert result == {"id": "job-1", "dry_run": True, "would_delete": 1}


def test_delete_job_confirmed_deletes() -> None:
    service = make_service()

    fake_job = MagicMock()
    with patch("rq_mcp.services.rq_service.Job.fetch", return_value=fake_job):
        result = service.delete_job("job-1", confirm=True)

    fake_job.delete.assert_called_once()
    assert result == {"id": "job-1", "deleted": True}


def _fake_admin_queue(name: str = "default", *, count: int = 0) -> MagicMock:
    queue = MagicMock()
    queue.name = name
    queue.count = count
    for status in ("started", "finished", "failed", "deferred", "scheduled", "canceled"):
        registry = MagicMock()
        registry.get_job_ids.return_value = []
        setattr(queue, f"{status}_job_registry", registry)
    return queue


def test_clear_registry_rejects_invalid_status() -> None:
    service = make_service()

    with pytest.raises(ValueError, match="Invalid status"):
        service.clear_registry("default", "queued")


def test_clear_registry_refused_without_confirm_or_dry_run() -> None:
    service = make_service()

    fake_queue = _fake_admin_queue()
    fake_queue.failed_job_registry.get_job_ids.return_value = ["a", "b"]

    with patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue):
        with pytest.raises(ValueError, match="requires confirm=True"):
            service.clear_registry("default", "failed")

    fake_queue.failed_job_registry.remove.assert_not_called()


def test_clear_registry_dry_run_does_not_mutate() -> None:
    service = make_service()

    fake_queue = _fake_admin_queue()
    fake_queue.failed_job_registry.get_job_ids.return_value = ["a", "b"]

    with patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue):
        result = service.clear_registry("default", "failed", dry_run=True)

    fake_queue.failed_job_registry.remove.assert_not_called()
    assert result == {"queue": "default", "status": "failed", "dry_run": True, "would_clear": 2}


def test_clear_registry_confirmed_clears_matching_count() -> None:
    service = make_service()

    fake_queue = _fake_admin_queue()
    fake_queue.failed_job_registry.get_job_ids.return_value = ["a", "b", "c"]

    with patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue):
        dry_run_result = service.clear_registry("default", "failed", dry_run=True)
        result = service.clear_registry("default", "failed", confirm=True)

    assert fake_queue.failed_job_registry.remove.call_count == 3
    assert result["cleared"] == dry_run_result["would_clear"] == 3


def test_empty_queue_refused_without_confirm_or_dry_run() -> None:
    service = make_service()

    fake_queue = MagicMock()
    fake_queue.count = 5

    with patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue):
        with pytest.raises(ValueError, match="requires confirm=True"):
            service.empty_queue("default")

    fake_queue.empty.assert_not_called()


def test_empty_queue_dry_run_does_not_mutate() -> None:
    service = make_service()

    fake_queue = MagicMock()
    fake_queue.count = 5

    with patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue):
        result = service.empty_queue("default", dry_run=True)

    fake_queue.empty.assert_not_called()
    assert result == {"queue": "default", "dry_run": True, "would_empty": 5}


def test_empty_queue_confirmed_empties() -> None:
    service = make_service()

    fake_queue = MagicMock()
    fake_queue.count = 5
    fake_queue.empty.return_value = 5

    with patch("rq_mcp.services.rq_service.Queue", return_value=fake_queue):
        dry_run_result = service.empty_queue("default", dry_run=True)
        result = service.empty_queue("default", confirm=True)

    fake_queue.empty.assert_called_once()
    assert result == {"queue": "default", "emptied": 5}
    assert dry_run_result["would_empty"] == result["emptied"]


def test_shutdown_worker_rejects_unknown_worker() -> None:
    service = make_service()

    with patch("rq_mcp.services.rq_service.Worker.find_by_key", return_value=None):
        with pytest.raises(ValueError, match="not found"):
            service.shutdown_worker("ghost")


def test_shutdown_worker_refused_without_confirm() -> None:
    service = make_service()

    with (
        patch("rq_mcp.services.rq_service.Worker.find_by_key", return_value=MagicMock()),
        patch("rq_mcp.services.rq_service.send_shutdown_command") as send_shutdown,
    ):
        with pytest.raises(ValueError, match="requires confirm=True"):
            service.shutdown_worker("w1")

    send_shutdown.assert_not_called()


def test_shutdown_worker_confirmed_sends_command() -> None:
    service = make_service()

    with (
        patch("rq_mcp.services.rq_service.Worker.find_by_key", return_value=MagicMock()),
        patch("rq_mcp.services.rq_service.send_shutdown_command") as send_shutdown,
    ):
        result = service.shutdown_worker("w1", confirm=True)

    send_shutdown.assert_called_once_with(service._redis, "w1")
    assert result == {"name": "w1", "shutdown_requested": True}


def test_suspend_workers_refused_without_confirm() -> None:
    service = make_service()

    with patch("rq_mcp.services.rq_service.suspend") as suspend_fn:
        with pytest.raises(ValueError, match="requires confirm=True"):
            service.suspend_workers()

    suspend_fn.assert_not_called()


def test_suspend_workers_confirmed_calls_rq_suspend() -> None:
    service = make_service()

    with patch("rq_mcp.services.rq_service.suspend") as suspend_fn:
        result = service.suspend_workers(confirm=True, ttl=60)

    suspend_fn.assert_called_once_with(service._redis, ttl=60)
    assert result == {"suspended": True, "ttl": 60}


def test_resume_workers_calls_rq_resume_no_confirm_needed() -> None:
    service = make_service()

    with patch("rq_mcp.services.rq_service.resume") as resume_fn:
        result = service.resume_workers()

    resume_fn.assert_called_once_with(service._redis)
    assert result == {"resumed": True}


def _raw_audit_record(tool: str, job_id: str | None = None) -> str:
    return json.dumps({"timestamp": "2026-01-01T00:00:00+00:00", "tool": tool, "job_id": job_id})


def test_get_audit_log_returns_records_newest_first() -> None:
    service = make_service()
    service._redis.lrange.return_value = [
        _raw_audit_record("cancel_job"),
        _raw_audit_record("requeue_job"),
    ]

    result = service.get_audit_log()

    service._redis.lrange.assert_called_once_with(audit.AUDIT_LOG_KEY, 0, 49)
    assert result["count"] == 2
    assert [r["tool"] for r in result["records"]] == ["cancel_job", "requeue_job"]


def test_get_audit_log_filters_by_tool_and_job_id() -> None:
    service = make_service()
    service._redis.lrange.return_value = [
        _raw_audit_record("cancel_job", "job-1"),
        _raw_audit_record("cancel_job", "job-2"),
        _raw_audit_record("requeue_job", "job-1"),
    ]

    result = service.get_audit_log(tool="cancel_job", job_id="job-1")

    assert result["count"] == 1
    assert result["records"][0]["job_id"] == "job-1"


def test_get_audit_log_clamps_limit_to_max() -> None:
    service = make_service()
    service._redis.lrange.return_value = []

    service.get_audit_log(limit=10_000)

    service._redis.lrange.assert_called_once_with(audit.AUDIT_LOG_KEY, 0, MAX_LIMIT - 1)


def test_get_audit_log_empty_list() -> None:
    service = make_service()
    service._redis.lrange.return_value = []

    result = service.get_audit_log()

    assert result == {"records": [], "count": 0}


def test_get_audit_log_skips_unparseable_entries() -> None:
    service = make_service()
    service._redis.lrange.return_value = [_raw_audit_record("cancel_job"), b"not json"]

    result = service.get_audit_log()

    assert result["count"] == 1
