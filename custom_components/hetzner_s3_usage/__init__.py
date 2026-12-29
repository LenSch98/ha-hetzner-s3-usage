"""Hetzner S3 Usage: size and cost of Hetzner Object Storage buckets."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import UsageConfigEntry, UsageCoordinator, usage_store

PLATFORMS = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: UsageConfigEntry) -> bool:
    """Set up the integration."""
    coordinator = UsageCoordinator(hass, entry)
    await coordinator.async_restore()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Listing a large bucket can take minutes, so it must not block the start.
    entry.async_create_background_task(
        hass, coordinator.async_refresh(), "hetzner_s3_usage first refresh"
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: UsageConfigEntry) -> bool:
    """Unload the integration."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: UsageConfigEntry) -> None:
    """Delete the stored usage."""
    await usage_store(hass, entry.entry_id).async_remove()
