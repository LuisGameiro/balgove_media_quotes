"""Call meter used by metered historical backfills."""

from __future__ import annotations

import pytest

from media_quotes.ai.metering import (
    CallMeter,
    call_meter,
    current_meter,
    record_cache_hit,
    record_call,
)
from media_quotes.exceptions import BudgetExceededError


def test_meter_counts_and_stops_at_cap() -> None:
    meter = CallMeter(max_calls=2)
    with call_meter(meter):
        assert record_call() is meter
        assert record_call() is meter
        with pytest.raises(BudgetExceededError, match="call limit reached"):
            record_call()
        assert meter.calls == 2
    assert current_meter() is None


def test_duplicate_cache_key_fails_closed_before_billing() -> None:
    meter = CallMeter(max_calls=2)
    with call_meter(meter):
        record_call(cache_key="same")
        with pytest.raises(BudgetExceededError, match="duplicate billed cache key"):
            record_call(cache_key="same")
        assert meter.calls == 1
        assert meter.billed == 1
        assert meter.attempted == 2
        assert meter.duplicate_billed_calls == 1


def test_cache_hits_are_counted_without_billing() -> None:
    meter = CallMeter(max_calls=1)
    with call_meter(meter):
        record_cache_hit()
        record_cache_hit()
        assert meter.cache_hits == 2
        assert meter.billed == 0
        assert meter.attempted == 0
        assert meter.calls == 0


def test_failed_call_releases_billed_slot_and_cache_key() -> None:
    meter = CallMeter(max_calls=1)
    with call_meter(meter):
        reserved = record_call(cache_key="retry-me")
        assert reserved is not None
        reserved.release("retry-me")
        assert meter.billed == 0
        assert meter.calls == 0
        assert record_call(cache_key="retry-me") is meter
        assert meter.billed == 1


def test_zero_budget_fails_closed() -> None:
    meter = CallMeter(max_calls=0)
    with call_meter(meter), pytest.raises(BudgetExceededError, match="call limit reached"):
        record_call()


def test_meter_stats_are_directly_reportable() -> None:
    meter = CallMeter(max_calls=2)

    assert meter.stats() == {
        "attempted_calls": 0,
        "billed_calls": 0,
        "active_calls": 0,
        "cache_hits": 0,
        "duplicate_billed_calls": 0,
    }


def test_unmetered_calls_are_free() -> None:
    with call_meter(None):
        assert record_call() is None
