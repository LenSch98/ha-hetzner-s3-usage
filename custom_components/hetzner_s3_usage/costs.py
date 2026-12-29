"""Hetzner Object Storage cost model (storage only, no egress traffic)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from .const import CONF_BASE_CAP, CONF_BASE_HOUR, CONF_STORAGE_TB_HOUR, CONF_VAT

TB = 10**12
INCLUDED_TB = 1  # quota grows by 1 TB-hour per billed hour


@dataclass(frozen=True)
class Period:
    """Tracked usage of one calendar month."""

    since: datetime  # month start, or later in the month of installation
    until: datetime
    tb_hours: float = 0.0

    @property
    def hours(self) -> float:
        """Return the tracked hours."""
        return _hours(self.since, self.until)


def _hours(start: datetime, end: datetime) -> float:
    return (end.timestamp() - start.timestamp()) / 3600


def month_start(now: datetime) -> datetime:
    """Return the start of the month of a local datetime."""
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def month_end(now: datetime) -> datetime:
    """Return the start of the following month."""
    start = month_start(now)
    if start.month == 12:
        return start.replace(year=start.year + 1, month=1)
    return start.replace(month=start.month + 1)


def advance(period: Period, now: datetime, old_bytes: int, new_bytes: int) -> Period:
    """Add the time since the last measurement, using the mean of both sizes."""
    start = month_start(now)
    mean_tb = (old_bytes + new_bytes) / 2 / TB
    if period.until < start:
        return Period(start, now, _hours(start, now) * mean_tb)
    return Period(
        period.since, now, period.tb_hours + _hours(period.until, now) * mean_tb
    )


def backfill(period: Period, first: datetime, byte_hours: float) -> Period:
    """Add the time from the first upload until the tracking started."""
    return Period(first, period.until, period.tb_hours + byte_hours / TB)


def cost(hours: float, tb_hours: float, prices: Mapping[str, float]) -> float:
    """Return the gross cost in EUR."""
    base = min(hours * prices[CONF_BASE_HOUR], prices[CONF_BASE_CAP])
    extra = max(0.0, tb_hours - hours * INCLUDED_TB) * prices[CONF_STORAGE_TB_HOUR]
    return (base + extra) * (1 + prices[CONF_VAT] / 100)


def forecast(period: Period, current_bytes: int, prices: Mapping[str, float]) -> float:
    """Return the gross cost at month end if the size stays as it is."""
    remaining = _hours(period.until, month_end(period.until))
    return cost(
        period.hours + remaining,
        period.tb_hours + remaining * current_bytes / TB,
        prices,
    )
