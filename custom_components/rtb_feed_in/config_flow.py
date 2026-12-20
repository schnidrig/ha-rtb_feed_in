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
    CONF_CONSUMPTION,
    CONF_ENERGY_ENTITY,
    CONF_ENERGY_TARIFF,
    CONF_GRID_TARIFF,
    CONF_HKN,
    CONF_MUNICIPALITY,
    CONF_URL,
    CONF_VAT,
    DEFAULT_ENERGY_TARIFF,
    DEFAULT_GRID_TARIFF,
    DEFAULT_URL,
    DEFAULT_VAT,
    DOMAIN,
    TARIFF_PAGE,
    TIME_ZONE,
)
from .tariffs import choices, fetch_tariffs, municipalities

NO_MUNICIPALITY = "-"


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


def _select(options: list[str]) -> selector.SelectSelector:
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=options, mode=selector.SelectSelectorMode.DROPDOWN
        )
    )


class RtbFeedInOptionsFlow(OptionsFlow):
    """Options: HKN payment, feed-in meter and the consumption price."""

    def __init__(self) -> None:
        """Start with nothing chosen."""
        self._options: dict[str, Any] = {}
        self._tariffs: list[dict] = []

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Feed-in options, and whether to add the consumption price."""
        current = dict(self.config_entry.options)
        errors: dict[str, str] = {}
        if user_input is not None:
            self._options = user_input
            if not user_input.get(CONF_CONSUMPTION):
                return self.async_create_entry(data=user_input)
            try:
                self._tariffs = await fetch_tariffs(
                    async_get_clientsession(self.hass), TARIFF_PAGE
                )
            except PortalError:
                errors["base"] = "cannot_read_tariffs"
            else:
                return await self.async_step_consumption()
        schema = _options_schema(user_input or current).extend(
            {
                vol.Required(
                    CONF_CONSUMPTION,
                    default=(user_input or current).get(CONF_CONSUMPTION, False),
                ): bool
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)

    async def async_step_consumption(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the energy and grid tariffs, the municipality and VAT."""
        if user_input is not None:
            data = self._options | user_input
            if data.get(CONF_MUNICIPALITY) == NO_MUNICIPALITY:
                data.pop(CONF_MUNICIPALITY)
            return self.async_create_entry(data=data)
        current = dict(self.config_entry.options)
        today = dt_util.now(ZoneInfo(TIME_ZONE)).date()
        energy = choices(self._tariffs, "electricity", today)
        grid = choices(self._tariffs, "grid", today)
        towns = [NO_MUNICIPALITY, *municipalities(self._tariffs, today)]

        def default(key: str, fallback: str, allowed: list[str]) -> str:
            value = current.get(key, fallback)
            return value if value in allowed else allowed[0]

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_ENERGY_TARIFF,
                    default=default(CONF_ENERGY_TARIFF, DEFAULT_ENERGY_TARIFF, energy),
                ): _select(energy),
                vol.Required(
                    CONF_GRID_TARIFF,
                    default=default(CONF_GRID_TARIFF, DEFAULT_GRID_TARIFF, grid),
                ): _select(grid),
                vol.Required(
                    CONF_MUNICIPALITY,
                    default=default(CONF_MUNICIPALITY, NO_MUNICIPALITY, towns),
                ): _select(towns),
                vol.Required(
                    CONF_VAT, default=float(current.get(CONF_VAT, DEFAULT_VAT))
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=0,
                        max=30,
                        step=0.1,
                        unit_of_measurement="%",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
            }
        )
        return self.async_show_form(step_id="consumption", data_schema=schema)
