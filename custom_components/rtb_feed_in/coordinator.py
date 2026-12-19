"""Keeps the feed-in prices of today and tomorrow."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import logging
from zoneinfo import ZoneInfo

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import PortalError, Price, fetch_prices
from .const import CONF_URL, DOMAIN, KEEP, PUBLISH, RETRY, SLOT, TIME_ZONE

_LOGGER = logging.getLogger(__name__)


def slot_start(moment: datetime) -> datetime:
    """The start (UTC) of the 15-minute slot that contains ``moment``."""
    moment = moment.astimezone(UTC)
    return moment.replace(minute=moment.minute // 15 * 15, second=0, microsecond=0)


def day_slots(day, tz: ZoneInfo) -> list[datetime]:
    """The slot starts (UTC) of a local day: 92, 96 or 100 of them."""
    start = datetime.combine(day, datetime.min.time(), tz).astimezone(UTC)
    end = datetime.combine(day + timedelta(days=1), datetime.min.time(), tz)
    end = end.astimezone(UTC)
    return [start + i * SLOT for i in range((end - start) // SLOT)]


def next_refresh(now: datetime, has_tomorrow: bool) -> datetime | None:
    """When new prices are due (local ``now``), or None to retry soon."""
    publish = datetime.combine(now.date(), PUBLISH, now.tzinfo)
    if now >= publish and has_tomorrow:
        publish = datetime.combine(now.date() + timedelta(days=1), PUBLISH, now.tzinfo)
    return publish if now < publish else None


class PriceCoordinator(DataUpdateCoordinator[dict[datetime, Price]]):
    """The published prices by slot start (UTC), from yesterday on."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Set up the coordinator for one config entry."""
        super().__init__(
            hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=RETRY
        )
        self.tz = ZoneInfo(TIME_ZONE)
        self._session = async_get_clientsession(hass)

    def price_at(self, moment: datetime) -> Price | None:
        """The price of the slot that contains ``moment``, if published."""
        return (self.data or {}).get(slot_start(moment))

    def has_day(self, day) -> bool:
        """Whether every slot of a local day has a price."""
        data = self.data or {}
        return all(s in data for s in day_slots(day, self.tz))

    async def _async_update_data(self) -> dict[datetime, Price]:
        now = dt_util.now(self.tz)
        try:
            fresh = await fetch_prices(
                self._session, self.config_entry.data[CONF_URL], now.date(), self.tz
            )
        except PortalError as err:
            self.update_interval = RETRY
            raise UpdateFailed(str(err)) from err

        cutoff = slot_start(now) - KEEP
        data = {s: p for s, p in (self.data or {}).items() if s >= cutoff}
        data.update(fresh)

        tomorrow = now.date() + timedelta(days=1)
        has_tomorrow = all(s in data for s in day_slots(tomorrow, self.tz))
        due = next_refresh(now, has_tomorrow)
        self.update_interval = (
            RETRY if due is None else max(due - now, timedelta(minutes=1))
        )
        return data
