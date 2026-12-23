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
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .api import PortalError, TokenError, embed_url, fetch_api_prices, fetch_prices
from .const import (
    API_URL,
    CONF_API_TOKEN,
    CONF_BACKUP,
    CONF_CONSUMPTION,
    CONF_ENERGY_ENTITY,
    CONF_ENERGY_TARIFF,
    CONF_GRID_TARIFF,
    CONF_HKN,
    CONF_MAIN,
    CONF_METER,
    CONF_MUNICIPALITY,
    CONF_PRICE,
    CONF_SUBTRACT,
    CONF_TARIFF,
    CONF_URL,
    CONF_VAT,
    DEFAULT_ENERGY_TARIFF,
    DEFAULT_GRID_TARIFF,
    DEFAULT_URL,
    DEFAULT_VAT,
    DOMAIN,
    METERING_CODES,
    PRICE_CONSUMPTION,
    PRICE_FEED_IN,
    SUBENTRY_FALLBACK,
    SUBENTRY_VALUE,
    TARIFF_ALL,
    TARIFF_HIGH,
    TARIFF_LOW,
    TARIFF_PAGE,
    TIME_ZONE,
)
from .tariffs import choices, fetch_tariffs, municipalities

NO_MUNICIPALITY = "-"


def _options_schema(options: dict[str, Any]) -> vol.Schema:
    energy = options.get(CONF_ENERGY_ENTITY)
    token = options.get(CONF_API_TOKEN)
    return vol.Schema(
        {
            vol.Required(CONF_HKN, default=options.get(CONF_HKN, False)): bool,
            vol.Optional(
                CONF_API_TOKEN,
                description={"suggested_value": token} if token else None,
            ): selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
            ),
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


def _clean(user_input: dict[str, Any]) -> dict[str, Any]:
    """The input without an empty API token."""
    data = dict(user_input)
    token = str(data.pop(CONF_API_TOKEN, "") or "").strip()
    if token:
        data[CONF_API_TOKEN] = token
    return data


async def _check_prices(
    hass: HomeAssistant, url: str, options: dict[str, Any]
) -> dict[str, str]:
    """Errors for the form if today's prices cannot be read with these settings."""
    tz = ZoneInfo(TIME_ZONE)
    session = async_get_clientsession(hass)
    today = dt_util.now(tz).date()
    try:
        if token := options.get(CONF_API_TOKEN):
            code = METERING_CODES[options.get(CONF_HKN, False)]
            prices = await fetch_api_prices(session, API_URL, token, code, today, tz)
        else:
            prices = await fetch_prices(session, url, today, tz)
    except TokenError:
        return {CONF_API_TOKEN: "invalid_token"}
    except PortalError:
        return {"base": "cannot_connect"}
    return {} if prices else {"base": "no_prices"}


class RtbFeedInConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for rtb_feed_in."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the price page, the HKN choice and the feed-in meter."""
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input = _clean(user_input)
            options = {k: v for k, v in user_input.items() if k != CONF_URL}
            try:
                url = embed_url(user_input[CONF_URL])
            except ValueError:
                errors[CONF_URL] = "invalid_url"
            else:
                errors = await _check_prices(self.hass, url, options)
            if not errors:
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

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Energy values and meters with fallback are subentries."""
        return {SUBENTRY_VALUE: EnergyValueFlow, SUBENTRY_FALLBACK: FallbackMeterFlow}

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
            user_input = _clean(user_input)
            self._options = user_input
            if user_input.get(CONF_API_TOKEN):
                errors = await _check_prices(
                    self.hass, self.config_entry.data[CONF_URL], user_input
                )
            if not errors and not user_input.get(CONF_CONSUMPTION):
                return self.async_create_entry(data=user_input)
            if not errors:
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


def _energy_meter() -> selector.EntitySelector:
    return selector.EntitySelector(
        selector.EntitySelectorConfig(
            domain="sensor", device_class=SensorDeviceClass.ENERGY
        )
    )


class EnergyValueFlow(ConfigSubentryFlow):
    """Add or change an energy value: a meter priced per 15 minutes."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Name, meters and price of a new energy value."""
        return await self._form("user", user_input, {})

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change an energy value; its totals stay."""
        subentry = self._get_reconfigure_subentry()
        current = {CONF_NAME: subentry.title, **subentry.data}
        return await self._form("reconfigure", user_input, current)

    async def _form(
        self, step: str, user_input: dict[str, Any] | None, current: dict[str, Any]
    ) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {k: v for k, v in user_input.items() if v not in (None, "")}
            entry = self._get_entry()
            if data.get(CONF_SUBTRACT) == data[CONF_METER]:
                errors[CONF_SUBTRACT] = "same_meter"
            consumption = entry.options.get(CONF_CONSUMPTION)
            if data[CONF_PRICE] == PRICE_CONSUMPTION and not consumption:
                errors[CONF_PRICE] = "no_consumption_price"
            if not errors:
                title = data.pop(CONF_NAME).strip()
                if step == "user":
                    return self.async_create_entry(title=title, data=data)
                return self.async_update_and_abort(
                    entry, self._get_reconfigure_subentry(), title=title, data=data
                )
            current = user_input
        meter = current.get(CONF_METER)
        subtract = current.get(CONF_SUBTRACT)
        schema = vol.Schema(
            {
                vol.Required(CONF_NAME, default=current.get(CONF_NAME, "")): str,
                vol.Required(
                    CONF_METER,
                    description={"suggested_value": meter} if meter else None,
                ): _energy_meter(),
                vol.Optional(
                    CONF_SUBTRACT,
                    description={"suggested_value": subtract} if subtract else None,
                ): _energy_meter(),
                vol.Required(
                    CONF_PRICE, default=current.get(CONF_PRICE, PRICE_CONSUMPTION)
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[PRICE_CONSUMPTION, PRICE_FEED_IN],
                        translation_key=CONF_PRICE,
                    )
                ),
            }
        )
        return self.async_show_form(step_id=step, data_schema=schema, errors=errors)


class FallbackMeterFlow(ConfigSubentryFlow):
    """Add or change a meter with fallback: a main meter and a backup."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Name, main meter, backup meter and tariff."""
        return await self._form("user", user_input, {})

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change a meter with fallback."""
        subentry = self._get_reconfigure_subentry()
        current = {CONF_NAME: subentry.title, **subentry.data}
        return await self._form("reconfigure", user_input, current)

    async def _form(
        self, step: str, user_input: dict[str, Any] | None, current: dict[str, Any]
    ) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            data = dict(user_input)
            entry = self._get_entry()
            if data[CONF_BACKUP] == data[CONF_MAIN]:
                errors[CONF_BACKUP] = "same_meter"
            consumption = entry.options.get(CONF_CONSUMPTION)
            if data[CONF_TARIFF] != TARIFF_ALL and not consumption:
                errors[CONF_TARIFF] = "no_consumption_price"
            if not errors:
                title = data.pop(CONF_NAME).strip()
                if step == "user":
                    return self.async_create_entry(title=title, data=data)
                return self.async_update_and_abort(
                    entry, self._get_reconfigure_subentry(), title=title, data=data
                )
            current = user_input

        def meter(key: str) -> vol.Required:
            value = current.get(key)
            return vol.Required(
                key, description={"suggested_value": value} if value else None
            )

        schema = vol.Schema(
            {
                vol.Required(CONF_NAME, default=current.get(CONF_NAME, "")): str,
                meter(CONF_MAIN): _energy_meter(),
                meter(CONF_BACKUP): _energy_meter(),
                vol.Required(
                    CONF_TARIFF, default=current.get(CONF_TARIFF, TARIFF_ALL)
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[TARIFF_ALL, TARIFF_HIGH, TARIFF_LOW],
                        translation_key=CONF_TARIFF,
                    )
                ),
            }
        )
        return self.async_show_form(step_id=step, data_schema=schema, errors=errors)
