"""Call meter used by metered historical backfills."""

from __future__ import annotations

import pytest

from media_quotes.ai.metering import CallMeter, call_meter, current_meter, record_call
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


def test_unmetered_calls_are_free() -> None:
    with call_meter(None):
        assert record_call() is None
