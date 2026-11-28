"""Call meter used by metered historical backfills."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from media_quotes.ai.metering import (
    CallMeter,
    call_meter,
    current_meter,
    record_call,
    release_cached,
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


def test_cache_hits_release_the_call() -> None:
    meter = CallMeter(max_calls=1)
    with call_meter(meter):
        release_cached(record_call(), SimpleNamespace(cached=True))
        assert meter.calls == 0
        assert meter.cache_hits == 1
        release_cached(record_call(), SimpleNamespace(cached=False))
        assert meter.calls == 1
        assert meter.cache_hits == 1


def test_duplicate_cache_keys_are_not_billed_twice() -> None:
    meter = CallMeter(max_calls=2)
    with call_meter(meter):
        release_cached(record_call(cache_key="same"), SimpleNamespace(cached=False))
        release_cached(record_call(cache_key="same"), SimpleNamespace(cached=True))
        assert meter.calls == 1
        assert meter.billed == 1
        assert meter.attempted == 2
        assert meter.duplicate_billed_calls == 1
        assert meter.cache_hits == 1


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
