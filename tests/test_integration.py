"""Integration tests against a real (in-memory) Redis via fakeredis.

Unlike tests/test_rq_service.py (which mocks every redis/rq call), these
tests run real RQService methods against a real redis-py-compatible
client and real RQ Queue/Job/Worker objects, using a non-forking
SimpleWorker so job execution stays in-process and visible to the test
(a forking Worker would execute in a child process with its own memory,
invisible to fakeredis's in-process fake server). Covers scenarios that
are awkward to fully exercise with mocks: an orphaned started-job
registry entry (real composite-key format), real registry semantics,
and mixed-exception grouping.
"""

from __future__ import annotations

import time

import fakeredis
import pytest
from rq import Queue, SimpleWorker

from rq_mcp.services import audit
from rq_mcp.services.rq_service import RQService
from tests import fixtures_tasks as tasks


@pytest.fixture
def service() -> RQService:
    svc = RQService("redis://localhost:6379/0")
    svc._redis = fakeredis.FakeRedis()
    # audit.configure() ran in __init__ against the real (unconnected)
    # client above -- re-point it at the fake one so log_action's
    # persistence lands where this test's assertions can see it.
    audit.configure(svc._redis, svc._audit_log_max)
    return svc


def _queue(service: RQService, name: str = "default") -> Queue:
    return Queue(name, connection=service._redis)


def _run_worker(service: RQService, *queue_names: str) -> None:
    worker = SimpleWorker(list(queue_names) or ["default"], connection=service._redis)
    worker.work(burst=True)


def test_empty_redis_is_healthy_and_empty(service: RQService) -> None:
    assert service.list_queues() == []
    assert service.health_check() == {"ok": True, "findings": []}
    # fakeredis doesn't implement the INFO command (ResponseError: unknown
    # command 'info'), so get_info() takes its RedisError fallback path
    # here -- this is a fakeredis limitation, not an RQService bug (the
    # same call against real Redis returns connected=True; see the
    # RQ-003/RQ-007 real-Redis smoke tests). worker_count/queue_names
    # still come out correct via that fallback's defaults.
    info = service.get_info()
    assert info["connected"] is False
    assert info["worker_count"] == 0
    assert info["queue_names"] == []


def test_queue_with_no_workers_flagged_by_health_check(service: RQService) -> None:
    queue = _queue(service)
    queue.enqueue(tasks.add, 1, 2)

    result = service.health_check()

    codes = [f["code"] for f in result["findings"]]
    assert "QUEUE_NO_WORKERS" in codes


def test_failed_jobs_with_different_exceptions_are_grouped_separately(
    service: RQService,
) -> None:
    queue = _queue(service)
    queue.enqueue(tasks.raise_value_error)
    queue.enqueue(tasks.raise_value_error)
    queue.enqueue(tasks.raise_runtime_error)
    _run_worker(service)

    result = service.summarize_failures("default")

    exc_types = {f["exc_type"]: f["count"] for f in result["failures"]}
    assert exc_types == {"ValueError": 2, "RuntimeError": 1}


def test_orphaned_started_job_detected(service: RQService) -> None:
    queue = _queue(service)
    job = queue.enqueue(tasks.add, 1, 2)
    job.worker_name = "ghost-worker"
    job.save()
    # RQ 2.x stores started-registry entries as "{job_id}:{execution_id}"
    # composite keys (StartedJobRegistry.add() itself is unimplemented in
    # this version -- the worker writes this directly), so we replicate
    # that format here rather than going through a higher-level API.
    service._redis.zadd(queue.started_job_registry.key, {f"{job.id}:fake-exec": time.time() + 3600})
    service._redis.lrem(queue.key, 0, job.id)

    result = service.health_check()

    finding = next(f for f in result["findings"] if f["code"] == "ORPHANED_STARTED_JOB")
    assert finding["details"]["job_id"] == job.id
    assert finding["details"]["worker_name"] == "ghost-worker"


def test_pagination_returns_correct_page(service: RQService) -> None:
    queue = _queue(service)
    job_ids = [queue.enqueue(tasks.add, i, 1).id for i in range(25)]

    first_page = service.list_jobs("default", "queued", offset=0, limit=10)
    second_page = service.list_jobs("default", "queued", offset=10, limit=10)
    third_page = service.list_jobs("default", "queued", offset=20, limit=10)

    assert first_page["total"] == 25
    assert len(first_page["jobs"]) == 10
    assert len(second_page["jobs"]) == 10
    assert len(third_page["jobs"]) == 5
    all_returned_ids = {
        j["id"] for page in (first_page, second_page, third_page) for j in page["jobs"]
    }
    assert all_returned_ids == set(job_ids)


def test_truncation_applies_to_large_result(service: RQService) -> None:
    queue = _queue(service)
    job = queue.enqueue(tasks.big_result, size=10_000)
    _run_worker(service)

    result = service.get_job_result(job.id, max_bytes=100)

    assert result["truncated"] is True
    assert len(result["result"].encode("utf-8")) <= 100 + len("... (truncated)")


def test_job_dependents_returns_jobs_waiting_on_it(service: RQService) -> None:
    queue = _queue(service)
    parent = queue.enqueue(tasks.add, 1, 2)
    dep1 = queue.enqueue(tasks.add, 3, 4, depends_on=parent)
    dep2 = queue.enqueue(tasks.add, 5, 6, depends_on=parent)

    result = service.get_job_dependents(parent.id)

    assert result["total"] == 2
    ids = {d["id"] for d in result["dependents"]}
    assert ids == {dep1.id, dep2.id}
    assert all(d["status"] == "deferred" for d in result["dependents"])


def test_job_with_no_dependents_returns_empty(service: RQService) -> None:
    queue = _queue(service)
    job = queue.enqueue(tasks.add, 1, 2)

    result = service.get_job_dependents(job.id)

    assert result == {"id": job.id, "total": 0, "dependents": [], "truncated": False}


def test_job_dependents_skips_a_vanished_dependent(service: RQService) -> None:
    queue = _queue(service)
    parent = queue.enqueue(tasks.add, 1, 2)
    service._redis.sadd(parent.dependents_key, "ghost-job-id")

    result = service.get_job_dependents(parent.id)

    assert result["total"] == 1
    assert result["dependents"] == []


def test_redaction_applies_to_sensitive_kwargs(service: RQService) -> None:
    queue = _queue(service)
    job = queue.enqueue(tasks.echo, password="hunter2", user="dawid")

    result = service.get_job(job.id)

    assert result["kwargs"]["password"] == "***REDACTED***"
    assert result["kwargs"]["user"] == "dawid"


def test_audit_log_round_trips_through_real_redis(service: RQService) -> None:
    service.resume_workers()
    service.resume_workers()

    result = service.get_audit_log()

    assert result["count"] == 2
    assert all(r["tool"] == "resume_workers" for r in result["records"])


def test_audit_log_ltrim_caps_persisted_entries(service: RQService) -> None:
    service._audit_log_max = 2
    audit.configure(service._redis, service._audit_log_max)

    for _ in range(5):
        service.resume_workers()

    assert service._redis.llen(audit.AUDIT_LOG_KEY) == 2
