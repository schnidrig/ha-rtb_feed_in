"""Energy values: meters priced per 15 minutes, added up per quarter."""

from datetime import UTC, datetime, timedelta

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache_with_extra_data,
)

from custom_components.rtb_feed_in.const import (
    CONF_CONSUMPTION,
    CONF_HKN,
    CONF_METER,
    CONF_PRICE,
    CONF_SUBTRACT,
    CONF_URL,
    DEFAULT_URL,
    DOMAIN,
    PRICE_CONSUMPTION,
    PRICE_FEED_IN,
    SUBENTRY_VALUE,
)
from custom_components.rtb_feed_in.sensor import spread
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.const import CONF_NAME, UnitOfEnergy
from homeassistant.core import HomeAssistant, State
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .conftest import Portal
from .test_consumption import CONSUMPTION

SOLAR = "sensor.solar"
EXPORT = "sensor.export"
SELF = "sensor.self_consumption"
LOST = "sensor.self_consumption_at_feed_in_price"
KWH = {"unit_of_measurement": UnitOfEnergy.KILO_WATT_HOUR}
# Monday 11 Jan 2027, 09:00 local: consumption 0.32376 (winter HT),
# feed-in by_hour 0.19 + 0.02 HKN.
CONSUMPTION_PRICE = 0.32376
FEED_IN_PRICE = 0.21


def value(name: str, price: str, subtract: str | None = EXPORT) -> ConfigSubentryData:
    data = {CONF_METER: SOLAR, CONF_PRICE: price}
    if subtract:
        data[CONF_SUBTRACT] = subtract
    return ConfigSubentryData(
        data=data, subentry_type=SUBENTRY_VALUE, title=name, unique_id=None
    )


async def setup(hass: HomeAssistant, options: dict, subentries=()) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="RTB feed-in tariff",
        data={CONF_URL: DEFAULT_URL},
        options=options,
        subentries_data=list(subentries),
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def meters(hass: HomeAssistant, solar: float, export: float) -> None:
    hass.states.async_set(SOLAR, str(solar), KWH)
    hass.states.async_set(EXPORT, str(export), KWH)
    await hass.async_block_till_done()


@pytest.fixture
def monday_9(freezer: FrozenDateTimeFactory) -> FrozenDateTimeFactory:
    freezer.move_to(datetime(2027, 1, 11, 8, 5, tzinfo=UTC))
    return freezer


async def test_self_consumption_at_both_prices(
    hass: HomeAssistant, portal: Portal, rtb_site, monday_9
) -> None:
    """Solar minus feed-in, priced at the consumption and the feed-in price."""
    await meters(hass, 10.0, 4.0)
    entry = await setup(
        hass,
        CONSUMPTION,
        [
            value("Self-consumption", PRICE_CONSUMPTION),
            value("Self-consumption at feed-in price", PRICE_FEED_IN),
        ],
    )
    await meters(hass, 13.0, 4.5)  # 3 kWh produced, 0.5 fed in: 2.5 used

    state = hass.states.get(SELF)
    assert float(state.state) == pytest.approx(2.5 * CONSUMPTION_PRICE, abs=1e-4)
    a = state.attributes
    assert (a["meter"], a["subtract"], a["price"]) == (SOLAR, EXPORT, "consumption")
    assert a["energy"] == pytest.approx(2.5)
    assert a["average_price"] == pytest.approx(CONSUMPTION_PRICE, abs=1e-5)
    assert a["unit_of_measurement"] == "CHF"
    assert a["previous_quarter"] is None
    state = hass.states.get(LOST)
    assert float(state.state) == pytest.approx(2.5 * FEED_IN_PRICE)

    devices = dr.async_get(hass)
    entity = er.async_get(hass).async_get(SELF)
    device = devices.async_get(entity.device_id)
    assert device.name == "Self-consumption"
    main = devices.async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    assert device.via_device_id == main.id


async def test_consumption_price_needs_tariffs(
    hass: HomeAssistant, portal: Portal, monday_9
) -> None:
    """Without the consumption price the sensor is unavailable."""
    await setup(hass, {CONF_HKN: True}, [value("Self-consumption", PRICE_CONSUMPTION)])
    assert hass.states.get(SELF).state == "unavailable"


async def test_new_quarter_keeps_the_last(
    hass: HomeAssistant, portal: Portal, freezer: FrozenDateTimeFactory
) -> None:
    """At the start of April the totals restart; March's stay as last quarter."""
    freezer.move_to(datetime(2027, 3, 31, 21, 0, tzinfo=UTC))  # 23:00 local
    await meters(hass, 0.0, 0.0)
    await setup(
        hass, {CONF_HKN: False}, [value("Self-consumption", PRICE_FEED_IN, None)]
    )
    await meters(hass, 2.0, 0.0)
    march = float(hass.states.get(SELF).state)
    assert march == pytest.approx(2 * 0.33)  # by_hour at 23:00

    freezer.move_to(datetime(2027, 3, 31, 22, 0, 1, tzinfo=UTC))  # 1 April 00:00
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    state = hass.states.get(SELF)
    assert float(state.state) == 0
    assert state.attributes["previous_quarter"] == {
        "quarter": "2027-Q1",
        "value": pytest.approx(march),
        "energy": 2.0,
        "unpriced_energy": 0,
        "average_price": pytest.approx(0.33),
    }


async def test_add_and_change_in_the_dialog(
    hass: HomeAssistant, portal: Portal, rtb_site, monday_9
) -> None:
    """Values are added as subentries; a reconfigure keeps the totals."""
    entry = await setup(hass, {CONF_HKN: True})
    await meters(hass, 10.0, 4.0)

    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_VALUE), context={"source": "user"}
    )
    assert result["type"] is FlowResultType.FORM
    form = {
        CONF_NAME: "Self-consumption",
        CONF_METER: SOLAR,
        CONF_SUBTRACT: EXPORT,
        CONF_PRICE: PRICE_CONSUMPTION,
    }
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], form
    )
    assert result["errors"] == {CONF_PRICE: "no_consumption_price"}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], form | {CONF_SUBTRACT: SOLAR, CONF_PRICE: PRICE_FEED_IN}
    )
    assert result["errors"] == {CONF_SUBTRACT: "same_meter"}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], form | {CONF_PRICE: PRICE_FEED_IN}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    await meters(hass, 12.0, 4.0)
    assert float(hass.states.get(SELF).state) == pytest.approx(2 * FEED_IN_PRICE)

    subentry_id = next(iter(entry.subentries))
    result = await entry.start_subentry_reconfigure_flow(hass, subentry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {CONF_NAME: "Self-consumption", CONF_METER: SOLAR, CONF_PRICE: PRICE_FEED_IN},
    )
    assert result["type"] is FlowResultType.ABORT
    await hass.async_block_till_done()
    assert CONF_SUBTRACT not in entry.subentries[subentry_id].data
    state = hass.states.get(SELF)
    assert float(state.state) == pytest.approx(2 * FEED_IN_PRICE)
    assert state.attributes["subtract"] is None


async def test_needs_consumption_option(
    hass: HomeAssistant, portal: Portal, rtb_site, monday_9
) -> None:
    """With the consumption price on, it can be chosen."""
    entry = await setup(hass, CONSUMPTION | {CONF_CONSUMPTION: True})
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_VALUE), context={"source": "user"}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {CONF_NAME: "Grid", CONF_METER: SOLAR, CONF_PRICE: PRICE_CONSUMPTION},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_small_step_back_is_noise(
    hass: HomeAssistant, portal: Portal, monday_9
) -> None:
    """A meter that reads a few Wh lower is not reset; a drop to zero is."""
    await meters(hass, 1000.0, 0.0)
    await setup(
        hass, {CONF_HKN: True}, [value("Self-consumption", PRICE_FEED_IN, None)]
    )
    await meters(hass, 1001.0, 0.0)
    await meters(hass, 1000.991, 0.0)  # noise
    await meters(hass, 1001.5, 0.0)  # 0.5 kWh more than the highest reading
    assert hass.states.get(SELF).attributes["energy"] == pytest.approx(1.5)
    await meters(hass, 0.2, 0.0)  # reset, then counting from zero
    await meters(hass, 0.7, 0.0)
    assert hass.states.get(SELF).attributes["energy"] == pytest.approx(2.0)


async def test_energy_after_an_outage_is_spread(
    hass: HomeAssistant, portal: Portal, freezer: FrozenDateTimeFactory
) -> None:
    """A meter away from 09:10 to 10:40 local: its 3 kWh spread over 90 minutes."""
    freezer.move_to(datetime(2027, 1, 11, 8, 5, tzinfo=UTC))  # 09:05 local
    await meters(hass, 10.0, 0.0)
    await setup(
        hass, {CONF_HKN: False}, [value("Self-consumption", PRICE_FEED_IN, None)]
    )

    freezer.move_to(datetime(2027, 1, 11, 8, 10, tzinfo=UTC))
    hass.states.async_set(SOLAR, "unavailable", KWH)
    await hass.async_block_till_done()
    freezer.move_to(datetime(2027, 1, 11, 8, 30, tzinfo=UTC))
    hass.states.async_set(SOLAR, "unknown", KWH)
    await hass.async_block_till_done()
    freezer.move_to(datetime(2027, 1, 11, 9, 40, tzinfo=UTC))  # 10:40 local
    await meters(hass, 13.0, 0.0)

    # 50 of the 90 minutes at 09:xx (0.19), 40 at 10:xx (0.20)
    expected = 3 * (50 / 90 * 0.19 + 40 / 90 * 0.20)
    state = hass.states.get(SELF)
    assert float(state.state) == pytest.approx(expected, abs=1e-4)
    assert state.attributes["energy"] == pytest.approx(3.0)


async def test_outage_survives_a_restart(
    hass: HomeAssistant, portal: Portal, freezer: FrozenDateTimeFactory
) -> None:
    """The time the meter went away is saved with the totals."""
    freezer.move_to(datetime(2027, 1, 11, 9, 40, tzinfo=UTC))  # 10:40 local
    mock_restore_cache_with_extra_data(
        hass,
        [
            (
                State(SELF, "0.0"),
                {
                    "value": 0.0,
                    "energy": 0.0,
                    "quarter": "2027-01-01",
                    "last": {SOLAR: 10.0},
                    "pending": {},
                    "previous": None,
                    "away": {SOLAR: "2027-01-11T08:10:00+00:00"},
                },
            )
        ],
    )
    await setup(
        hass, {CONF_HKN: False}, [value("Self-consumption", PRICE_FEED_IN, None)]
    )
    await meters(hass, 13.0, 0.0)
    expected = 3 * (50 / 90 * 0.19 + 40 / 90 * 0.20)
    assert float(hass.states.get(SELF).state) == pytest.approx(expected, abs=1e-4)


def test_spread_shares() -> None:
    """Shares follow the time in each slot and add up to one."""
    start = datetime(2027, 1, 11, 8, 10, tzinfo=UTC)
    shares = spread(start, start + timedelta(minutes=90))
    assert [s.strftime("%H:%M") for s, _ in shares] == [
        "08:00",
        "08:15",
        "08:30",
        "08:45",
        "09:00",
        "09:15",
        "09:30",
    ]
    assert shares[0][1] == pytest.approx(5 / 90)
    assert shares[-1][1] == pytest.approx(10 / 90)
    assert sum(x for _, x in shares) == pytest.approx(1)
    assert spread(start, start) == [(datetime(2027, 1, 11, 8, 0, tzinfo=UTC), 1.0)]
