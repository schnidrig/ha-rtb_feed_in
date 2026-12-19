"""Config flow for the rtb_feed_in integration."""

from __future__ import annotations

from typing import Any
from zoneinfo import ZoneInfo

import voluptuous as vol

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .api import PortalError, embed_url, fetch_prices
from .const import (
    CONF_ENERGY_ENTITY,
    CONF_HKN,
    CONF_URL,
    DEFAULT_URL,
    DOMAIN,
    TIME_ZONE,
)


def _options_schema(options: dict[str, Any]) -> vol.Schema:
    energy = options.get(CONF_ENERGY_ENTITY)
    return vol.Schema(
        {
            vol.Required(CONF_HKN, default=options.get(CONF_HKN, False)): bool,
            vol.Optional(
                CONF_ENERGY_ENTITY,
                description={"suggested_value": energy} if energy else None,
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(
                    domain="sensor", device_class=SensorDeviceClass.ENERGY
                )
            ),
        }
    )


class RtbFeedInConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for rtb_feed_in."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the price page, the HKN choice and the feed-in meter."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                url = embed_url(user_input[CONF_URL])
            except ValueError:
                errors[CONF_URL] = "invalid_url"
            else:
                tz = ZoneInfo(TIME_ZONE)
                try:
                    prices = await fetch_prices(
                        async_get_clientsession(self.hass),
                        url,
                        dt_util.now(tz).date(),
                        tz,
                    )
                except PortalError:
                    errors["base"] = "cannot_connect"
                else:
                    if not prices:
                        errors["base"] = "no_prices"
            if not errors:
                options = {k: v for k, v in user_input.items() if k != CONF_URL}
                return self.async_create_entry(
                    title="RTB feed-in tariff",
                    data={CONF_URL: url},
                    options=options,
                )
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_URL,
                    default=(user_input or {}).get(CONF_URL, DEFAULT_URL),
                ): str
            }
        ).extend(_options_schema(user_input or {}).schema)
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Change the HKN choice and the feed-in meter."""
        return RtbFeedInOptionsFlow()


class RtbFeedInOptionsFlow(OptionsFlow):
    """Options: HKN payment and feed-in meter."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and save the options."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init", data_schema=_options_schema(dict(self.config_entry.options))
        )
