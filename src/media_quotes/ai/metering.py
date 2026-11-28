"""Per-run call meter for live model calls, used by metered historical backfills."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from ..exceptions import BudgetExceededError

_meter: ContextVar[CallMeter | None] = ContextVar("mq_call_meter", default=None)
_last_billed: ContextVar[bool | None] = ContextVar("mq_call_billed", default=None)


@dataclass
class CallMeter:
    """Hard cap on billable provider calls within one run."""

    max_calls: int
    calls: int = 0
    attempted: int = 0
    billed: int = 0
    cache_hits: int = 0
    duplicate_billed_calls: int = 0
    _seen_keys: set[str] = field(default_factory=set, repr=False)

    def __post_init__(self) -> None:
        if self.max_calls <= 0:
            raise ValueError("max_calls must be positive")

    def record(self, cache_key: str | None = None) -> bool:
        """Reserve a billable call unless this key was already billed in this run."""
        self.attempted += 1
        if cache_key is not None and cache_key in self._seen_keys:
            self.duplicate_billed_calls += 1
            return False
        if self.billed >= self.max_calls:
            raise BudgetExceededError(f"live model call limit reached ({self.max_calls})")
        if cache_key is not None:
            self._seen_keys.add(cache_key)
        self.billed += 1
        self.calls += 1
        return True

    def release(self) -> None:
        """Undo a call that turned out to be a cache hit or a failed request."""
        self.calls = max(0, self.calls - 1)
        self.billed = max(0, self.billed - 1)

    def stats(self) -> dict[str, int]:
        return {
            "attempted_calls": self.attempted,
            "billed_calls": self.billed,
            "active_calls": self.calls,
            "cache_hits": self.cache_hits,
            "duplicate_billed_calls": self.duplicate_billed_calls,
        }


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


def record_call(cache_key: str | None = None) -> CallMeter | None:
    meter = _meter.get()
    if meter is None:
        _last_billed.set(None)
        return None
    billed = meter.record(cache_key)
    _last_billed.set(billed)
    return meter


def release_cached(meter: CallMeter | None, decision: Any) -> None:
    if meter is None:
        return
    if bool(getattr(decision, "cached", False)):
        meter.cache_hits += 1
        if _last_billed.get() is not False:
            meter.release()
