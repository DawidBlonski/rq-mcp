"""Tests for RQService. No real Redis instance is required; the redis
connection and RQ classes are mocked."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import redis as redis_module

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


def test_list_queues_returns_name_and_job_count() -> None:
    service = make_service()

    fake_queue = MagicMock()
    fake_queue.name = "default"
    fake_queue.count = 5

    with patch("rq_mcp.services.rq_service.Queue.all", return_value=[fake_queue]):
        queues = service.list_queues()

    assert queues == [{"name": "default", "job_count": 5}]


def test_list_queues_empty_when_no_queues() -> None:
    service = make_service()

    with patch("rq_mcp.services.rq_service.Queue.all", return_value=[]):
        queues = service.list_queues()

    assert queues == []
