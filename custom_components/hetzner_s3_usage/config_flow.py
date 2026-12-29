"""Config flow."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
import re
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import CONF_ACCESS_KEY, CONF_BUCKETS, CONF_SECRET_KEY, DEFAULT_PRICES, DOMAIN
from .s3 import LOCATIONS, S3Client, S3ConnectionError, S3Error

BUCKET_PATTERN = re.compile(rf"({'|'.join(LOCATIONS)})/[a-z0-9][a-z0-9.-]{{1,61}}[a-z0-9]")
AUTH_ERRORS = {"InvalidAccessKeyId", "SignatureDoesNotMatch"}

USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_ACCESS_KEY): TextSelector(),
        vol.Required(CONF_SECRET_KEY): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
    }
)


class UsageConfigFlow(ConfigFlow, domain=DOMAIN):
    """Ask for the S3 key, then for the buckets."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow."""
        self._credentials: dict[str, str] = {}
        self._found: list[str] = []

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> PriceOptionsFlow:
        """Return the options flow."""
        return PriceOptionsFlow()

    @property
    def _client(self) -> S3Client:
        return S3Client(
            async_get_clientsession(self.hass),
            self._credentials[CONF_ACCESS_KEY],
            self._credentials[CONF_SECRET_KEY],
        )

    async def _find_buckets(self) -> str | None:
        """Look for buckets at all locations; return an error key if none answers."""
        results = await asyncio.gather(
            *(self._client.list_buckets(location) for location in LOCATIONS),
            return_exceptions=True,
        )
        self._found = []
        errors = []
        for location, result in zip(LOCATIONS, results, strict=True):
            if isinstance(result, S3Error | S3ConnectionError):
                errors.append(result)
            elif isinstance(result, BaseException):
                raise result
            else:
                self._found += [f"{location}/{bucket}" for bucket in result]
        if len(errors) < len(LOCATIONS):
            return None
        if all(isinstance(err, S3ConnectionError) for err in errors):
            return "cannot_connect"
        if any(isinstance(err, S3Error) and err.code in AUTH_ERRORS for err in errors):
            return "invalid_auth"
        return None  # listing buckets may be forbidden, the names can be typed in

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the S3 key."""
        errors = {}
        if user_input is not None:
            self._credentials = {key: val.strip() for key, val in user_input.items()}
            if (error := await self._find_buckets()) is None:
                return await self.async_step_buckets()
            errors["base"] = error
        return self.async_show_form(
            step_id="user", data_schema=USER_SCHEMA, errors=errors
        )

    async def async_step_reconfigure(
        self, user_input: Mapping[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the key or the buckets."""
        return await self.async_step_user()

    async def async_step_buckets(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the buckets."""
        errors = {}
        placeholders = {"detail": ""}
        reconfigure = self.source == SOURCE_RECONFIGURE
        if user_input is not None:
            buckets = list(dict.fromkeys(b.strip() for b in user_input[CONF_BUCKETS]))
            if not buckets:
                errors["base"] = "no_buckets"
            for bucket in buckets:
                placeholders["detail"] = bucket
                if not BUCKET_PATTERN.fullmatch(bucket):
                    errors["base"] = "invalid_bucket"
                    break
                try:
                    await self._client.check_access(*bucket.split("/", 1))
                except S3Error as err:
                    placeholders["detail"] = f"{bucket}: {err}"
                    errors["base"] = "bucket_refused"
                    break
                except S3ConnectionError:
                    errors["base"] = "cannot_connect"
                    break
            if not errors:
                data = {**self._credentials, CONF_BUCKETS: buckets}
                if reconfigure:
                    return self.async_update_reload_and_abort(
                        self._get_reconfigure_entry(), data=data
                    )
                return self.async_create_entry(title="Hetzner Object Storage", data=data)

        if user_input is not None:
            default = user_input[CONF_BUCKETS]
        elif reconfigure:
            default = self._get_reconfigure_entry().data[CONF_BUCKETS]
        else:
            default = self._found
        return self.async_show_form(
            step_id="buckets",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_BUCKETS, default=default): SelectSelector(
                        SelectSelectorConfig(
                            options=self._found, multiple=True, custom_value=True
                        )
                    )
                }
            ),
            errors=errors,
            description_placeholders=placeholders,
        )


class PriceOptionsFlow(OptionsFlowWithReload):
    """Edit the prices."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the prices."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        prices = {**DEFAULT_PRICES, **self.config_entry.options}
        number = NumberSelector(
            NumberSelectorConfig(min=0, step="any", mode=NumberSelectorMode.BOX)
        )
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(key, default=prices[key]): number
                    for key in DEFAULT_PRICES
                }
            ),
        )
