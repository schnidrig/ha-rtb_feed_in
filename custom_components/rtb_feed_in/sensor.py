"""Sensors: feed-in price, consumption price, and values of this quarter."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
import logging
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN, UnitOfEnergy
from homeassistant.core import (
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_change,
)
from homeassistant.helpers.restore_state import RestoredExtraData, RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import EnergyConverter

from . import RtbFeedInConfigEntry
from .api import PortalError
from .const import (
    CONF_BACKUP,
    CONF_ENERGY_ENTITY,
    CONF_HKN,
    CONF_MAIN,
    CONF_METER,
    CONF_PRICE,
    CONF_SUBTRACT,
    CONF_TARIFF,
    DOMAIN,
    KEEP,
    PRICE_FEED_IN,
    SLOT,
    SUBENTRY_FALLBACK,
    SUBENTRY_VALUE,
    TARIFF_ALL,
    TARIFF_HIGH,
)
from .coordinator import PriceCoordinator, TariffCoordinator, day_slots, slot_start

_LOGGER = logging.getLogger(__name__)

CURRENCY = "CHF"
PRICE_UNIT = f"{CURRENCY}/{UnitOfEnergy.KILO_WATT_HOUR}"
QUARTER_HOURS = (0, 15, 30, 45)
# A meter reading below this share of the last one is a reset (e.g. a daily
# counter going back to zero); a smaller step back is reading noise.
RESET_SHARE = 0.9


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RtbFeedInConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors of a config entry."""
    coordinator = entry.runtime_data.prices
    hkn = entry.options.get(CONF_HKN, False)
    entities: list[SensorEntity] = [FeedInPriceSensor(coordinator, hkn)]
    if source := entry.options.get(CONF_ENERGY_ENTITY):
        entities.append(QuarterCompensationSensor(coordinator, hkn, source))
    if (tariffs := entry.runtime_data.tariffs) is not None:
        entities.append(ConsumptionPriceSensor(tariffs))
    async_add_entities(entities)
    main = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    main_id = main.id if main else None
    for subentry in entry.subentries.values():
        sensor: SensorEntity
        if subentry.subentry_type == SUBENTRY_VALUE:
            sensor = EnergyValueSensor(coordinator, tariffs, hkn, subentry, main_id)
        elif subentry.subentry_type == SUBENTRY_FALLBACK:
            sensor = FallbackMeterSensor(coordinator, tariffs, subentry, main_id)
        else:
            continue
        async_add_entities([sensor], config_subentry_id=subentry.subentry_id)


def subentry_device(subentry: ConfigSubentry, main_device: str | None) -> DeviceInfo:
    """One device per subentry, named like it, linked to the main device."""
    return DeviceInfo(
        identifiers={(DOMAIN, subentry.subentry_id)},
        name=subentry.title,
        entry_type=DeviceEntryType.SERVICE,
        **({"via_device_id": main_device} if main_device else {}),
    )


def spread(start: datetime, end: datetime) -> list[tuple[datetime, float]]:
    """The slots from ``start`` to ``end`` with each one's share of the time.

    Energy that arrives at ``end`` but was used since ``start`` is split in
    proportion to the time in each slot; without a gap it all goes to the
    slot of ``end``.
    """
    total = (end - start).total_seconds()
    if total <= 0:
        return [(slot_start(end), 1.0)]
    shares = []
    slot = slot_start(start)
    while slot < end:
        overlap = (min(end, slot + SLOT) - max(start, slot)).total_seconds()
        if overlap > 0:
            shares.append((slot, overlap / total))
        slot += SLOT
    return shares


def quarter_start(day: date) -> date:
    """The first day of the calendar quarter that contains ``day``."""
    return date(day.year, (day.month - 1) // 3 * 3 + 1, 1)


class _Base:
    """What both sensors share: device, names and the price lookup."""

    _attr_has_entity_name = True

    def _setup(self, coordinator: Any, hkn: bool, key: str) -> None:
        entry = coordinator.config_entry
        self._coordinator = coordinator
        self._hkn = hkn
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            entry_type=DeviceEntryType.SERVICE,
        )

    def _price(self, moment: datetime) -> float | None:
        price = self._coordinator.price_at(moment)
        return None if price is None else price.value(self._hkn)


class FeedInPriceSensor(_Base, CoordinatorEntity[PriceCoordinator], SensorEntity):
    """What a kWh fed into the grid earns in the current 15 minutes."""

    _attr_native_unit_of_measurement = PRICE_UNIT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 4
    _unrecorded_attributes = frozenset({"prices"})

    def __init__(self, coordinator: PriceCoordinator, hkn: bool) -> None:
        """Set up the price sensor."""
        super().__init__(coordinator)
        self._setup(coordinator, hkn, "price")

    async def async_added_to_hass(self) -> None:
        """Update at the start of every 15-minute slot."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_track_time_change(
                self.hass, self._new_slot, minute=QUARTER_HOURS, second=0
            )
        )

    @callback
    def _new_slot(self, _now: datetime) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> float | None:
        """The price of the current slot."""
        return self._price(dt_util.utcnow())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Today's and tomorrow's prices, as far as published."""
        tz = self._coordinator.tz
        today = dt_util.now(tz).date()
        prices = []
        for day in (today, today + timedelta(days=1)):
            for start in day_slots(day, tz):
                if (price := self._price(start)) is not None:
                    prices.append(
                        {
                            "start": start.astimezone(tz).isoformat(),
                            "end": (start + SLOT).astimezone(tz).isoformat(),
                            "price": price,
                        }
                    )
        today_prices = [
            p for s in day_slots(today, tz) if (p := self._price(s)) is not None
        ]
        attrs: dict[str, Any] = {
            "hkn": self._hkn,
            "tomorrow_available": self._coordinator.has_day(today + timedelta(days=1)),
            "prices": prices,
        }
        if today_prices:
            attrs |= {
                "min_today": min(today_prices),
                "max_today": max(today_prices),
                "average_today": sum(today_prices) / len(today_prices),
            }
        return attrs


class _QuarterValueSensor(_Base, SensorEntity, RestoreEntity):
    """Energy priced per 15-minute slot, added up since the start of the quarter.

    Each increase of the meter is priced at the slot it was reported in; an
    increase of the meter to subtract counts negative. Energy of slots without
    a price yet waits until the price is known (at most two days). When a new
    quarter begins, the totals start from zero and the last quarter's totals
    stay in the attributes.
    """

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_native_unit_of_measurement = CURRENCY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2
    _attr_should_poll = False

    def _start(self, meter: str, subtract: str | None) -> None:
        self._signs = {meter: 1.0} | ({subtract: -1.0} if subtract else {})
        self._value = 0.0
        self._energy = 0.0
        self._quarter = quarter_start(dt_util.now(self._coordinator.tz).date())
        self._last: dict[str, float] = {}
        self._pending: dict[datetime, float] = {}
        self._previous: dict[str, Any] | None = None
        self._away: dict[str, datetime] = {}

    def _slot_price(self, slot: datetime) -> float | None:
        """The price of a slot (UTC start), or None if not known yet."""
        raise NotImplementedError

    async def async_added_to_hass(self) -> None:
        """Restore the totals and follow the meters and the prices."""
        await super().async_added_to_hass()
        if (extra := await self.async_get_last_extra_data()) is not None:
            self._restore(extra.as_dict())
        self._roll(dt_util.now(self._coordinator.tz).date())
        self.async_on_remove(
            async_track_state_change_event(
                self.hass, list(self._signs), self._source_changed
            )
        )
        self.async_on_remove(self._coordinator.async_add_listener(self._prices_changed))
        self.async_on_remove(
            async_track_time_change(
                self.hass, self._new_slot, minute=QUARTER_HOURS, second=1
            )
        )
        for source in self._signs:
            state = self.hass.states.get(source)
            known = source in self._last or state is None
            if not known and (kwh := self._kwh(state)) is not None:
                self._last[source] = kwh
        self._settle()

    def _restore(self, data: dict[str, Any]) -> None:
        try:
            self._value = float(data["value"])
            self._energy = float(data["energy"])
            self._quarter = date.fromisoformat(data["quarter"])
            # Last readings by meter; a meter chosen since then starts afresh.
            # Before version 0.2 one reading was saved without its meter: it
            # may be another meter's, so it is not used.
            last = data["last"]
            if isinstance(last, dict):
                self._last = {s: float(v) for s, v in last.items() if s in self._signs}
            self._pending = {
                datetime.fromisoformat(s): float(kwh)
                for s, kwh in data["pending"].items()
            }
            self._previous = data.get("previous")
            self._away = {
                s: datetime.fromisoformat(t)
                for s, t in (data.get("away") or {}).items()
                if s in self._signs
            }
        except (KeyError, TypeError, ValueError):
            _LOGGER.warning("Could not restore the totals of %s", self.entity_id)

    @property
    def extra_restore_state_data(self) -> RestoredExtraData:
        """What survives a restart."""
        return RestoredExtraData(
            {
                "value": self._value,
                "energy": self._energy,
                "quarter": self._quarter.isoformat(),
                "last": self._last,
                "pending": {s.isoformat(): k for s, k in self._pending.items()},
                "previous": self._previous,
                "away": {s: t.isoformat() for s, t in self._away.items()},
            }
        )

    def _kwh(self, state: State) -> float | None:
        return _kwh(state)

    def _totals(self) -> dict[str, Any]:
        unpriced = sum(self._pending.values())
        priced = self._energy - unpriced
        return {
            "energy": round(self._energy, 3),
            "unpriced_energy": round(unpriced, 3),
            "average_price": (
                round(self._value / priced, 5) if abs(priced) > 1e-9 else None
            ),
        }

    def _roll(self, today: date) -> None:
        """Start from zero when a new quarter has begun."""
        quarter = quarter_start(today)
        if quarter != self._quarter:
            self._previous = {
                "quarter": f"{self._quarter.year}-Q{(self._quarter.month + 2) // 3}",
                "value": round(self._value, 4),
                **self._totals(),
            }
            self._quarter = quarter
            self._value = 0.0
            self._energy = 0.0

    @callback
    def _source_changed(self, event: Event[EventStateChangedData]) -> None:
        new = event.data["new_state"]
        if new is None:
            return
        source = event.data["entity_id"]
        if (kwh := self._kwh(new)) is None:
            # The meter is away: what it counts meanwhile arrives in one step
            # when it is back, and is spread over the time it was away.
            self._away.setdefault(source, new.last_updated)
            return
        away = self._away.pop(source, None)
        last = self._last.get(source)
        if last is not None and last * RESET_SHARE <= kwh < last:
            return  # a reading a little lower: noise, the meter goes on from last
        self._last[source] = kwh
        if last is None or kwh <= last:
            return  # first reading, no change, or the meter was reset
        self._roll(dt_util.now(self._coordinator.tz).date())
        delta = (kwh - last) * self._signs[source]
        for slot, share in spread(away or new.last_updated, new.last_updated):
            self._pending[slot] = self._pending.get(slot, 0.0) + delta * share
        self._energy += delta
        self._settle()
        self.async_write_ha_state()

    @callback
    def _prices_changed(self) -> None:
        if self._pending:
            self._settle()
            self.async_write_ha_state()

    @callback
    def _new_slot(self, now: datetime) -> None:
        quarter = self._quarter
        self._roll(now.astimezone(self._coordinator.tz).date())
        if quarter != self._quarter:
            self.async_write_ha_state()

    def _settle(self) -> None:
        """Price the waiting energy whose slots have a price now."""
        oldest = slot_start(dt_util.utcnow()) - KEEP
        for slot, kwh in list(self._pending.items()):
            if (price := self._slot_price(slot)) is not None:
                self._value += kwh * price
                del self._pending[slot]
            elif slot < oldest:
                _LOGGER.warning(
                    "%s: no price for %s; %.3f kWh left out", self.entity_id, slot, kwh
                )
                del self._pending[slot]

    @property
    def native_value(self) -> float:
        """CHF this quarter."""
        return round(self._value, 4)

    @property
    def last_reset(self) -> datetime:
        """The start of the quarter."""
        start = datetime.combine(
            self._quarter, datetime.min.time(), self._coordinator.tz
        )
        return start.astimezone(UTC)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Energy of this quarter, its average price and the last quarter."""
        return self._totals() | {"previous_quarter": self._previous}


class QuarterCompensationSensor(_QuarterValueSensor):
    """The feed-in compensation since the start of the calendar quarter.

    RTB pays out quarterly; the minimum remuneration premium is not included.
    """

    def __init__(self, coordinator: PriceCoordinator, hkn: bool, source: str) -> None:
        """Set up the compensation sensor for a feed-in energy meter."""
        self._setup(coordinator, hkn, "compensation_quarter")
        self._source = source
        self._start(source, None)

    def _slot_price(self, slot: datetime) -> float | None:
        return self._price(slot)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The meter and the HKN choice, too."""
        attrs = super().extra_state_attributes
        return {"source": self._source, "hkn": self._hkn} | attrs


class EnergyValueSensor(_QuarterValueSensor):
    """What a meter's energy is worth this quarter at the feed-in or consumption price.

    For example self-consumption (solar production minus feed-in) at the
    consumption price: what the solar power used at home saved.
    """

    _attr_translation_key = "energy_value"

    def __init__(
        self,
        prices: PriceCoordinator,
        tariffs: TariffCoordinator | None,
        hkn: bool,
        subentry: ConfigSubentry,
        main_device: str | None,
    ) -> None:
        """Set up the value sensor of one subentry, linked to the main device."""
        kind = subentry.data[CONF_PRICE]
        coordinator = prices if kind == PRICE_FEED_IN else tariffs
        self._setup(coordinator or prices, hkn, "energy_value")
        entry_id = prices.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}_{subentry.subentry_id}"
        # The sensor is its device's main feature, so it takes the device's name.
        self._attr_name = None
        self._attr_device_info = subentry_device(subentry, main_device)
        self._kind = kind
        self._tariffs = tariffs
        self._start(subentry.data[CONF_METER], subentry.data.get(CONF_SUBTRACT))

    @property
    def available(self) -> bool:
        """The consumption price needs the consumption tariffs."""
        return self._kind == PRICE_FEED_IN or self._tariffs is not None

    def _slot_price(self, slot: datetime) -> float | None:
        if self._kind == PRICE_FEED_IN:
            return self._price(slot)
        if self._tariffs is None:
            return None
        local = slot.astimezone(self._tariffs.tz)
        tariff = self._tariffs.tariff(local.date())
        if tariff is None:
            return None
        try:
            return tariff.price(local).total
        except PortalError:
            return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The meters and the price used, too."""
        meters = list(self._signs)
        return {
            "meter": meters[0],
            "subtract": meters[1] if len(meters) > 1 else None,
            "price": self._kind,
        } | super().extra_state_attributes


class ConsumptionPriceSensor(_Base, CoordinatorEntity[TariffCoordinator], SensorEntity):
    """What a kWh drawn from the grid costs now: energy, grid, levy and VAT.

    Monthly fees (basic fee, metering) are not included.
    """

    _attr_native_unit_of_measurement = PRICE_UNIT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 4
    _unrecorded_attributes = frozenset({"prices"})

    def __init__(self, coordinator: TariffCoordinator) -> None:
        """Set up the consumption price sensor."""
        super().__init__(coordinator)
        self._setup(coordinator, False, "consumption_price")

    async def async_added_to_hass(self) -> None:
        """Update at the start of every 15-minute slot."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_track_time_change(
                self.hass, self._new_slot, minute=QUARTER_HOURS, second=0
            )
        )

    @callback
    def _new_slot(self, _now: datetime) -> None:
        self.async_write_ha_state()

    @property
    def available(self) -> bool:
        """Available as long as tariffs were read once (they change rarely)."""
        return self.coordinator.data is not None

    def _at(self, moment: datetime):
        local = moment.astimezone(self.coordinator.tz)
        tariff = self.coordinator.tariff(local.date())
        if tariff is None:
            return None, None
        try:
            return tariff, tariff.price(local)
        except PortalError as err:
            _LOGGER.warning("No consumption price: %s", err)
            return tariff, None

    @property
    def native_value(self) -> float | None:
        """The price now, including VAT."""
        _, price = self._at(dt_util.utcnow())
        return None if price is None else round(price.total, 6)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The parts of the price and today's and tomorrow's prices."""
        tariff, price = self._at(dt_util.utcnow())
        if tariff is None:
            return {"tariff_missing": True}
        attrs: dict[str, Any] = dict(tariff.names)
        if price is not None:
            attrs |= {
                "energy": price.energy,
                "grid": price.grid,
                "levy": price.levy,
                "vat_rate": price.vat_rate,
            }
        tz = self.coordinator.tz
        today = dt_util.now(tz).date()
        prices = []
        for day in (today, today + timedelta(days=1)):
            for start in day_slots(day, tz):
                _, p = self._at(start)
                if p is not None:
                    prices.append(
                        {
                            "start": start.astimezone(tz).isoformat(),
                            "end": (start + SLOT).astimezone(tz).isoformat(),
                            "price": round(p.total, 6),
                        }
                    )
        attrs["prices"] = prices
        return attrs


class FallbackMeterSensor(SensorEntity, RestoreEntity):
    """A main meter that a backup meter stands in for while it is away.

    While the main meter reports, this is its reading. While it is
    unavailable, the backup's increases are added (with a tariff, only those
    in HT or in NT by the grid tariff's clock). When the main meter is back,
    its reading takes over again; if the backup counted more, the value
    holds until the main meter catches up, so it never goes back.
    """

    _attr_has_entity_name = True
    _attr_name = None
    _attr_translation_key = "fallback_meter"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 3
    _attr_should_poll = False

    def __init__(
        self,
        prices: PriceCoordinator,
        tariffs: TariffCoordinator | None,
        subentry: ConfigSubentry,
        main_device: str | None,
    ) -> None:
        """Set up the meter of one subentry."""
        self._attr_unique_id = f"{prices.config_entry.entry_id}_{subentry.subentry_id}"
        self._attr_device_info = subentry_device(subentry, main_device)
        self._main = subentry.data[CONF_MAIN]
        self._backup = subentry.data[CONF_BACKUP]
        self._tariff = subentry.data.get(CONF_TARIFF, TARIFF_ALL)
        self._tariffs = tariffs
        self._tz = prices.tz
        self._value: float | None = None
        self._backup_last: float | None = None
        self._away = False
        self._from_backup = 0.0

    async def async_added_to_hass(self) -> None:
        """Restore the reading and follow both meters."""
        await super().async_added_to_hass()
        if (extra := await self.async_get_last_extra_data()) is not None:
            data = extra.as_dict()
            try:
                if data.get("main") == self._main:
                    self._value = data["value"]
                    self._away = bool(data["away"])
                    self._from_backup = float(data["from_backup"])
                if data.get("backup") == self._backup:
                    self._backup_last = data["backup_last"]
            except (KeyError, TypeError, ValueError):
                _LOGGER.warning("Could not restore %s", self.entity_id)
        self.async_on_remove(
            async_track_state_change_event(self.hass, [self._main], self._main_changed)
        )
        self.async_on_remove(
            async_track_state_change_event(
                self.hass, [self._backup], self._backup_changed
            )
        )
        if (state := self.hass.states.get(self._main)) is not None:
            self._take_main(state)
        if self._backup_last is None and (state := self.hass.states.get(self._backup)):
            self._backup_last = _kwh(state)

    @property
    def extra_restore_state_data(self) -> RestoredExtraData:
        """What survives a restart."""
        return RestoredExtraData(
            {
                "main": self._main,
                "backup": self._backup,
                "value": self._value,
                "away": self._away,
                "from_backup": self._from_backup,
                "backup_last": self._backup_last,
            }
        )

    def _take_main(self, state: State) -> None:
        kwh = _kwh(state)
        if kwh is None:
            if not self._away:  # a new absence
                self._away = True
                self._from_backup = 0.0
            return
        self._away = False
        value = self._value
        # Follow the main meter, except a little below: that is the backup
        # having counted more, or reading noise; hold until it catches up.
        if value is None or kwh >= value or kwh < value * RESET_SHARE:
            self._value = kwh

    @callback
    def _main_changed(self, event: Event[EventStateChangedData]) -> None:
        if (new := event.data["new_state"]) is not None:
            self._take_main(new)
            self.async_write_ha_state()

    @callback
    def _backup_changed(self, event: Event[EventStateChangedData]) -> None:
        new = event.data["new_state"]
        if new is None or (kwh := _kwh(new)) is None:
            return
        last = self._backup_last
        if last is not None and last * RESET_SHARE <= kwh < last:
            return  # noise
        self._backup_last = kwh
        if last is None or kwh <= last:
            return  # first reading, no change, or a reset
        if not self._away or self._value is None or not self._counts_now(new):
            return
        self._value += kwh - last
        self._from_backup += kwh - last
        self.async_write_ha_state()

    def _counts_now(self, state: State) -> bool:
        """Whether the backup's increase counts for this meter's tariff."""
        if self._tariff == TARIFF_ALL:
            return True
        if self._tariffs is None:
            return False
        local = state.last_updated.astimezone(self._tz)
        tariff = self._tariffs.tariff(local.date())
        if tariff is None:
            return False
        try:
            high = tariff.high_tariff(local)
        except PortalError:
            return False
        return high == (self._tariff == TARIFF_HIGH)

    @property
    def available(self) -> bool:
        """Known once the main meter has been read."""
        return self._value is not None

    @property
    def native_value(self) -> float | None:
        """The reading in kWh."""
        return None if self._value is None else round(self._value, 4)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The meters and whether the backup stands in now."""
        return {
            "main": self._main,
            "backup": self._backup,
            "tariff": self._tariff,
            "backup_active": self._away,
            "from_backup": round(self._from_backup, 4),
        }


def _kwh(state: State) -> float | None:
    """A meter reading in kWh, or None if it has none."""
    if state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
        return None
    try:
        return EnergyConverter.convert(
            float(state.state),
            state.attributes.get("unit_of_measurement"),
            UnitOfEnergy.KILO_WATT_HOUR,
        )
    except (ValueError, HomeAssistantError):
        return None
