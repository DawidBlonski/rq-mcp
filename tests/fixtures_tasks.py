"""Task functions used only by tests/test_integration.py.

Must stay importable under this exact module path: RQ (and the
in-process SimpleWorker used in those tests) re-imports functions by
their dotted path to execute jobs, so these cannot be closures or
lambdas defined inside a test function.
"""

from __future__ import annotations


def add(a: int, b: int) -> int:
    return a + b


def echo(**kwargs: object) -> dict[str, object]:
    return kwargs


def raise_value_error() -> None:
    raise ValueError("bad input")


def raise_runtime_error() -> None:
    raise RuntimeError("boom")


def big_result(size: int = 10_000) -> str:
    return "x" * size
