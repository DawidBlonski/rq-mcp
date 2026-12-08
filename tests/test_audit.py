"""Tests for services/audit.py."""

from __future__ import annotations

import json
import logging
from unittest.mock import MagicMock

import fakeredis
import pytest

from rq_mcp.services import audit
from rq_mcp.services.audit import log_action


def test_log_action_emits_json_parseable_record(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="rq_mcp.audit"):
        log_action("enqueue_task", "job-1", {"func_name": "tasks.add"})

    assert len(caplog.records) == 1
    record = json.loads(caplog.records[0].message)
    assert record["tool"] == "enqueue_task"
    assert record["job_id"] == "job-1"
    assert record["details"] == {"func_name": "tasks.add"}
    assert "timestamp" in record


def test_log_action_uses_dedicated_audit_logger(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="rq_mcp.audit"):
        log_action("cancel_job", None, {})

    assert caplog.records[0].name == "rq_mcp.audit"


def test_log_action_handles_none_job_id(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="rq_mcp.audit"):
        log_action("suspend_workers", None, {"confirm": True})

    record = json.loads(caplog.records[0].message)
    assert record["job_id"] is None


def test_log_action_persists_to_redis_list() -> None:
    fake = fakeredis.FakeRedis()
    audit.configure(fake)

    log_action("cancel_job", "job-1", {"previous_status": "queued"})

    raw = fake.lrange(audit.AUDIT_LOG_KEY, 0, -1)
    assert len(raw) == 1
    assert json.loads(raw[0])["tool"] == "cancel_job"


def test_log_action_ltrim_caps_persisted_list() -> None:
    fake = fakeredis.FakeRedis()
    audit.configure(fake, max_entries=2)

    log_action("a", None, {})
    log_action("b", None, {})
    log_action("c", None, {})

    raw = fake.lrange(audit.AUDIT_LOG_KEY, 0, -1)
    assert len(raw) == 2
    # LPUSH prepends -- newest first, oldest ("a") trimmed off the tail.
    assert [json.loads(r)["tool"] for r in raw] == ["c", "b"]


def test_log_action_does_not_raise_when_redis_unreachable(
    caplog: pytest.LogCaptureFixture,
) -> None:
    broken = MagicMock()
    broken.pipeline.side_effect = ConnectionError("down")
    audit.configure(broken)

    with caplog.at_level(logging.INFO, logger="rq_mcp.audit"):
        log_action("cancel_job", "job-1", {})  # must not raise

    assert len(caplog.records) == 1
