"""The RTB feed-in tariff integration."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .const import CONF_CONSUMPTION
from .coordinator import PriceCoordinator, TariffCoordinator

PLATFORMS: list[Platform] = [Platform.SENSOR]


@dataclass
class RtbFeedInData:
    """The feed-in prices and, if chosen, the consumption tariffs."""

    prices: PriceCoordinator
    tariffs: TariffCoordinator | None


type RtbFeedInConfigEntry = ConfigEntry[RtbFeedInData]


async def async_setup_entry(hass: HomeAssistant, entry: RtbFeedInConfigEntry) -> bool:
    """Set up rtb_feed_in from a config entry."""
    prices = PriceCoordinator(hass, entry)
    await prices.async_config_entry_first_refresh()
    tariffs = None
    if entry.options.get(CONF_CONSUMPTION):
        tariffs = TariffCoordinator(hass, entry)
        # A failure only leaves the consumption price unknown until it works.
        await tariffs.async_refresh()
    entry.runtime_data = RtbFeedInData(prices, tariffs)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_reload(hass: HomeAssistant, entry: RtbFeedInConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: RtbFeedInConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
