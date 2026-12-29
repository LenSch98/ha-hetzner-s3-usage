"""Data update coordinator."""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
from datetime import datetime
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_ACCESS_KEY,
    CONF_BUCKETS,
    CONF_SECRET_KEY,
    DOMAIN,
    UPDATE_INTERVAL,
)
from .costs import Period, advance, backfill, month_start
from .s3 import S3Client, S3ConnectionError, S3Error, Usage

_LOGGER = logging.getLogger(__name__)

type UsageConfigEntry = ConfigEntry[UsageCoordinator]


@dataclass
class UsageData:
    """Latest measurement."""

    buckets: dict[str, Usage]
    period: Period

    @property
    def total(self) -> int:
        """Return the bytes stored in all buckets."""
        return sum(usage.total for usage in self.buckets.values())

    @property
    def billed(self) -> int:
        """Return the billed bytes of all buckets."""
        return sum(usage.billed for usage in self.buckets.values())


def usage_store(hass: HomeAssistant, entry_id: str) -> Store:
    """Return the store that keeps the TB-hours across restarts."""
    return Store(hass, 1, f"{DOMAIN}.{entry_id}")


class UsageCoordinator(DataUpdateCoordinator[UsageData | None]):
    """Measure all buckets and add up the TB-hours of the month."""

    config_entry: UsageConfigEntry

    def __init__(self, hass: HomeAssistant, entry: UsageConfigEntry) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self._client = S3Client(
            async_get_clientsession(hass),
            entry.data[CONF_ACCESS_KEY],
            entry.data[CONF_SECRET_KEY],
        )
        self._store = usage_store(hass, entry.entry_id)

    async def async_restore(self) -> None:
        """Load the last measurement."""
        if (stored := await self._store.async_load()) is None:
            return
        zone = dt_util.get_default_time_zone()
        self.data = UsageData(
            {bucket: Usage(**usage) for bucket, usage in stored["buckets"].items()},
            Period(
                datetime.fromisoformat(stored["since"]).astimezone(zone),
                datetime.fromisoformat(stored["until"]).astimezone(zone),
                stored["tb_hours"],
            ),
        )

    async def _async_update_data(self) -> UsageData:
        names = self.config_entry.data[CONF_BUCKETS]
        tracked_since = self.data.period.since if self.data else dt_util.now()
        try:
            async with asyncio.TaskGroup() as group:
                tasks = [
                    group.create_task(
                        self._client.usage(
                            *name.split("/", 1),
                            month_start(tracked_since),
                            tracked_since,
                        )
                    )
                    for name in names
                ]
        except* (S3Error, S3ConnectionError) as errors:
            raise UpdateFailed(str(errors.exceptions[0])) from errors

        buckets = {
            name: task.result() for name, task in zip(names, tasks, strict=True)
        }
        now = dt_util.now()
        if self.data is None:
            period = Period(tracked_since, tracked_since)
            old_billed = sum(usage.billed for usage in buckets.values())
        else:
            period = self.data.period
            old_billed = self.data.billed
        if first := [usage.first for usage in buckets.values() if usage.first]:
            # Runs once: afterwards nothing is older than the start of the period.
            period = backfill(
                period,
                dt_util.as_local(dt_util.utc_from_timestamp(min(first))),
                sum(usage.earlier_byte_hours for usage in buckets.values()),
            )
        data = UsageData(buckets, period)
        data.period = advance(period, now, old_billed, data.billed)
        await self._store.async_save(
            {
                "buckets": {name: asdict(usage) for name, usage in buckets.items()},
                "since": data.period.since.isoformat(),
                "until": data.period.until.isoformat(),
                "tb_hours": data.period.tb_hours,
            }
        )
        return data
