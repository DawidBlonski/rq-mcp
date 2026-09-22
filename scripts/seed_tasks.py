"""Task functions enqueued by `seed_demo_data.py`.

RQ stores a dotted import path for each job, so this module must stay
importable under the same name in both the process that enqueues jobs
and any worker process that executes them.
"""

from __future__ import annotations


def add(a: int, b: int) -> int:
    return a + b


def raise_value_error() -> None:
    raise ValueError("bad input (demo data for exception-type grouping)")


def raise_runtime_error() -> None:
    raise RuntimeError("boom (demo data for exception-type grouping)")
