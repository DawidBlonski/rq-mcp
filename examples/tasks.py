"""Example job functions enqueued by `seed_queues.py` and run by `worker.py`.

RQ stores a dotted import path for each job, so this module must stay
importable under the same name in both the process that enqueues jobs and
the process that runs the worker.
"""

from __future__ import annotations

import time


def add(a: int, b: int) -> int:
    return a + b


def slow_task(seconds: float = 2.0) -> str:
    time.sleep(seconds)
    return f"slept for {seconds}s"


def failing_task() -> None:
    raise RuntimeError("this task always fails (demo data for failed-job inspection)")
