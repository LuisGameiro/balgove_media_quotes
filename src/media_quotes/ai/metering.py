"""Per-run call meter for live model calls, used by metered historical backfills."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from ..exceptions import BudgetExceededError

_meter: ContextVar[CallMeter | None] = ContextVar("mq_call_meter", default=None)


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
        if self.max_calls < 0:
            raise ValueError("max_calls must not be negative")

    def record(self, cache_key: str | None = None) -> bool:
        """Reserve a billable call unless this key was already billed in this run."""
        self.attempted += 1
        if cache_key is not None and cache_key in self._seen_keys:
            self.duplicate_billed_calls += 1
            raise BudgetExceededError(f"duplicate billed cache key: {cache_key}")
        if self.billed >= self.max_calls:
            raise BudgetExceededError(f"live model call limit reached ({self.max_calls})")
        if cache_key is not None:
            self._seen_keys.add(cache_key)
        self.billed += 1
        self.calls += 1
        return True

    def release(self, cache_key: str | None = None) -> None:
        """Undo a failed call, freeing both the billed slot and its cache key for retry."""
        self.calls = max(0, self.calls - 1)
        self.billed = max(0, self.billed - 1)
        if cache_key is not None:
            self._seen_keys.discard(cache_key)

    def release_key(self, cache_key: str) -> None:
        """Free a billed key after a provider call that produced no usable decision."""
        self._seen_keys.discard(cache_key)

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
    """Reserve one provider call; duplicate keys fail closed before any network call."""
    meter = _meter.get()
    if meter is not None:
        meter.record(cache_key)
    return meter


def record_cache_hit() -> None:
    """Count a cache hit without billing a provider call."""
    meter = _meter.get()
    if meter is not None:
        meter.cache_hits += 1
