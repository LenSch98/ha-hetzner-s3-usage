"""Cost model."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from custom_components.hetzner_s3_usage.const import DEFAULT_PRICES
from custom_components.hetzner_s3_usage.costs import (
    TB,
    Period,
    advance,
    cost,
    forecast,
)

BERLIN = ZoneInfo("Europe/Berlin")


@pytest.mark.parametrize(
    ("tb", "net"),
    [(0, 6.49), (1, 6.49), (3, 6.49 + 2 * 744 * 0.0087)],
)
def test_full_month(tb, net) -> None:
    assert cost(744, 744 * tb, DEFAULT_PRICES) == pytest.approx(net * 1.19)


def test_base_price_before_cap() -> None:
    assert cost(10, 0, DEFAULT_PRICES) == pytest.approx(0.104 * 1.19)


def test_advance_uses_mean_size() -> None:
    start = datetime(2026, 12, 10, tzinfo=BERLIN)
    period = advance(
        Period(start, start), start.replace(hour=6), 1 * TB, 3 * TB
    )
    assert period.hours == 6
    assert period.tb_hours == pytest.approx(12)


def test_new_month_starts_at_midnight() -> None:
    old = Period(
        datetime(2026, 12, 1, tzinfo=BERLIN),
        datetime(2026, 12, 31, 22, tzinfo=BERLIN),
        999,
    )
    period = advance(old, datetime(2027, 1, 1, 4, tzinfo=BERLIN), 2 * TB, 2 * TB)
    assert period.since == datetime(2027, 1, 1, tzinfo=BERLIN)
    assert period.tb_hours == pytest.approx(8)


def test_dst_change_counts_real_hours() -> None:
    start = datetime(2027, 3, 1, tzinfo=BERLIN)
    now = datetime(2027, 3, 31, tzinfo=BERLIN)
    assert Period(start, now).hours == 30 * 24 - 1


def test_forecast_equals_full_month() -> None:
    start = datetime(2027, 1, 1, tzinfo=BERLIN)
    now = datetime(2027, 1, 11, tzinfo=BERLIN)
    period = Period(start, now, 240 * 3)
    assert forecast(period, 3 * TB, DEFAULT_PRICES) == pytest.approx(
        (6.49 + 2 * 744 * 0.0087) * 1.19
    )
