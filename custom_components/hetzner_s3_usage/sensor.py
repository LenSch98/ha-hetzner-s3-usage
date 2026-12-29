"""Sensors."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfInformation
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_BUCKETS, DEFAULT_PRICES, DOMAIN
from .coordinator import UsageConfigEntry, UsageCoordinator, UsageData
from .costs import cost, forecast, month_start
from .s3 import Usage

PARALLEL_UPDATES = 0


def _size(key: str) -> dict:
    return {
        "key": key,
        "translation_key": key,
        "device_class": SensorDeviceClass.DATA_SIZE,
        "state_class": SensorStateClass.MEASUREMENT,
        "native_unit_of_measurement": UnitOfInformation.BYTES,
        "suggested_unit_of_measurement": UnitOfInformation.GIGABYTES,
        "suggested_display_precision": 1,
    }


@dataclass(frozen=True, kw_only=True)
class BucketDescription(SensorEntityDescription):
    """Describes a sensor of one bucket."""

    value: Callable[[Usage], int]


@dataclass(frozen=True, kw_only=True)
class AccountDescription(SensorEntityDescription):
    """Describes a sensor for all buckets together."""

    value: Callable[[UsageData, Mapping[str, float]], float]


BUCKET_SENSORS = (
    BucketDescription(**_size("storage"), value=lambda u: u.total),
    BucketDescription(**_size("hidden_storage"), value=lambda u: u.hidden),
    BucketDescription(
        key="objects",
        translation_key="objects",
        state_class=SensorStateClass.MEASUREMENT,
        value=lambda u: u.objects,
    ),
)

ACCOUNT_SENSORS = (
    AccountDescription(**_size("storage"), value=lambda d, _: d.total),
    AccountDescription(
        key="cost",
        translation_key="cost",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement="EUR",
        suggested_display_precision=2,
        value=lambda d, prices: cost(d.period.hours, d.period.tb_hours, prices),
    ),
    AccountDescription(
        key="cost_forecast",
        translation_key="cost_forecast",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="EUR",
        suggested_display_precision=2,
        value=lambda d, prices: forecast(d.period, d.billed, prices),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: UsageConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            *(AccountSensor(coordinator, desc) for desc in ACCOUNT_SENSORS),
            *(
                BucketSensor(coordinator, desc, bucket)
                for bucket in entry.data[CONF_BUCKETS]
                for desc in BUCKET_SENSORS
            ),
        ]
    )


class AccountSensor(CoordinatorEntity[UsageCoordinator], SensorEntity):
    """Sensor for all buckets together."""

    _attr_has_entity_name = True
    entity_description: AccountDescription

    def __init__(
        self, coordinator: UsageCoordinator, description: AccountDescription
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self.entity_description = description
        self._prices = {**DEFAULT_PRICES, **entry.options}
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="Hetzner Object Storage",
            manufacturer="Hetzner",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def available(self) -> bool:
        """Return False until the first measurement."""
        return super().available and self.coordinator.data is not None

    @property
    def native_value(self) -> float:
        """Return the value."""
        return self.entity_description.value(self.coordinator.data, self._prices)

    @property
    def last_reset(self) -> datetime | None:
        """Return the start of the month for the running cost."""
        if self.entity_description.key != "cost" or self.coordinator.data is None:
            return None
        return month_start(self.coordinator.data.period.until)

    @property
    def extra_state_attributes(self) -> dict[str, datetime] | None:
        """Show from when on the running cost is counted."""
        if self.entity_description.key != "cost" or self.coordinator.data is None:
            return None
        return {"tracked_since": self.coordinator.data.period.since}


class BucketSensor(CoordinatorEntity[UsageCoordinator], SensorEntity):
    """Sensor for one bucket."""

    _attr_has_entity_name = True
    entity_description: BucketDescription

    def __init__(
        self, coordinator: UsageCoordinator, description: BucketDescription, bucket: str
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self.entity_description = description
        self._bucket = bucket
        location, name = bucket.split("/", 1)
        self._attr_unique_id = f"{entry.entry_id}_{bucket}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry.entry_id}_{bucket}")},
            name=name,
            manufacturer="Hetzner",
            model=f"Object Storage Bucket ({location})",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def available(self) -> bool:
        """Return False until the bucket was measured."""
        data = self.coordinator.data
        return super().available and data is not None and self._bucket in data.buckets

    @property
    def native_value(self) -> int:
        """Return the value."""
        return self.entity_description.value(self.coordinator.data.buckets[self._bucket])
