"""Setup, sensors and flows in a real Home Assistant core."""

from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er

from custom_components.hetzner_s3_usage.const import DEFAULT_PRICES, DOMAIN
from custom_components.hetzner_s3_usage.s3 import S3Client, S3ConnectionError, S3Error, Usage

KEYS = {"access_key": "k", "secret_key": "s"}
TB = 10**12


def _entry(hass, **kwargs) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, data={**KEYS, "buckets": ["fsn1/demo"]}, **kwargs
    )
    entry.add_to_hass(hass)
    return entry


async def _setup(hass, entry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


def _state(hass, entry, key):
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_{key}"
    )
    return hass.states.get(entity_id)


async def test_flow_and_sensors(hass, filled) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], KEYS)
    assert result["step_id"] == "buckets"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"buckets": ["fsn1/missing"]}
    )
    assert result["errors"] == {"base": "bucket_refused"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"buckets": ["demo"]}
    )
    assert result["errors"] == {"base": "invalid_bucket"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"buckets": ["fsn1/demo"]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done(wait_background_tasks=True)

    entry = result["result"]
    assert float(_state(hass, entry, "fsn1/demo_storage").state) == pytest.approx(
        0.0009501
    )
    assert _state(hass, entry, "fsn1/demo_objects").state == "3"
    assert _state(hass, entry, "cost").attributes["unit_of_measurement"] == "EUR"
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (S3Error(403, "InvalidAccessKeyId"), "invalid_auth"),
        (S3ConnectionError(), "cannot_connect"),
    ],
)
async def test_flow_errors(hass, error, key) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    with patch.object(S3Client, "list_buckets", side_effect=error):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], KEYS)
    assert result["errors"] == {"base": key}


async def test_list_only_key_can_type_bucket(hass) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    with (
        patch.object(S3Client, "list_buckets", side_effect=S3Error(403, "AccessDenied")),
        patch.object(S3Client, "check_access"),
        patch.object(S3Client, "usage", return_value=Usage()),
    ):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], KEYS)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"buckets": ["nbg1/other"]}
        )
        await hass.async_block_till_done(wait_background_tasks=True)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_cost_survives_restart(hass, freezer) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2027-01-10 12:00:00+01:00")
    entry = _entry(hass)
    usage = Usage(objects=1, current=3 * TB, billed=3 * TB)
    with patch.object(S3Client, "usage", return_value=usage):
        await _setup(hass, entry)
        assert float(_state(hass, entry, "cost").state) == 0
        freezer.tick(timedelta(hours=6, seconds=30))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
        expected = 6 * (0.0104 + 2 * 0.0087) * 1.19
        assert float(_state(hass, entry, "cost").state) == pytest.approx(
            expected, rel=0.01
        )
        assert await hass.config_entries.async_unload(entry.entry_id)
        freezer.tick(timedelta(hours=4))
        await _setup(hass, entry)
    assert float(_state(hass, entry, "cost").state) == pytest.approx(
        expected * 10 / 6, rel=0.01
    )


async def test_time_before_installation_is_added_once(hass, freezer) -> None:
    """An existing 0.1.0 installation catches up and then matches the console."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    entry = _entry(hass)
    freezer.move_to("2026-12-29 20:25:00+01:00")
    plain = Usage(objects=1, current=920 * 10**9, billed=920 * 10**9)
    with patch.object(S3Client, "usage", return_value=plain):
        await _setup(hass, entry)
    assert float(_state(hass, entry, "cost").state) == 0

    first = datetime.fromisoformat("2026-12-24T16:51:00+01:00").timestamp()

    async def usage(self, location, bucket, start, end):
        late = first < end.timestamp()
        return Usage(
            objects=1,
            current=920 * 10**9,
            billed=920 * 10**9,
            first=first if late else None,
            earlier_byte_hours=920 * 10**9 * 123.5 if late else 0,
        )

    freezer.move_to("2026-12-29 20:29:00+01:00")
    with patch.object(S3Client, "usage", usage):
        for _ in range(2):
            await entry.runtime_data.async_refresh()
            await hass.async_block_till_done()
            assert float(_state(hass, entry, "cost").state) == pytest.approx(
                1.53, abs=0.005
            )
    assert entry.runtime_data.data.period.tb_hours == pytest.approx(
        0.92 * 123.6, rel=0.001
    )


async def test_failed_update_keeps_history(hass, freezer) -> None:
    entry = _entry(hass)
    usage = Usage(objects=1, current=TB, billed=TB)
    with patch.object(S3Client, "usage", return_value=usage):
        await _setup(hass, entry)
    with patch.object(S3Client, "usage", side_effect=S3ConnectionError("down")):
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    assert _state(hass, entry, "cost").state == "unavailable"
    assert entry.runtime_data.data.total == TB


async def test_options_and_reconfigure(hass) -> None:
    entry = _entry(hass)
    with (
        patch.object(S3Client, "usage", return_value=Usage()),
        patch.object(S3Client, "list_buckets", return_value=[]),
        patch.object(S3Client, "check_access"),
    ):
        await _setup(hass, entry)
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {**DEFAULT_PRICES, "vat": 0}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done(wait_background_tasks=True)
        assert entry.options["vat"] == 0

        result = await entry.start_reconfigure_flow(hass)
        result = await hass.config_entries.flow.async_configure(result["flow_id"], KEYS)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"buckets": ["fsn1/demo", "hel1/second"]}
        )
        assert result["reason"] == "reconfigure_successful"
        await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED
    assert _state(hass, entry, "hel1/second_storage").state == "0.0"
