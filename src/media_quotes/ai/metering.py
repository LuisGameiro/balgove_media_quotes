"""Per-run call meter for live model calls, used by metered historical backfills."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from ..exceptions import BudgetExceededError

_meter: ContextVar[CallMeter | None] = ContextVar("mq_call_meter", default=None)


@dataclass
class CallMeter:
    """Hard cap on billable provider calls within one run."""

    max_calls: int
    calls: int = 0

    def __post_init__(self) -> None:
        if self.max_calls <= 0:
            raise ValueError("max_calls must be positive")

    def record(self) -> None:
        if self.calls >= self.max_calls:
            raise BudgetExceededError(f"live model call limit reached ({self.max_calls})")
        self.calls += 1

    def release(self) -> None:
        """Undo a call that turned out to be a cache hit or a failed request."""
        self.calls = max(0, self.calls - 1)


@contextmanager
def call_meter(meter: CallMeter | None) -> Iterator[CallMeter | None]:
    """Bind a meter for the duration of one run; ``None`` leaves calls unmetered."""
    if meter is None:
        yield None
        return
    token = _meter.set(meter)
    try:
        yield meter
    finally:
        _meter.reset(token)


def current_meter() -> CallMeter | None:
    return _meter.get()


def record_call() -> CallMeter | None:
    meter = _meter.get()
    if meter is not None:
        meter.record()
    return meter


def release_cached(meter: CallMeter | None, decision: Any) -> None:
    if meter is not None and bool(getattr(decision, "cached", False)):
        meter.release()
