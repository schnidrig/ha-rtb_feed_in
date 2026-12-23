"""The price and compensation sensors."""

from datetime import UTC, datetime, timedelta

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache_with_extra_data,
)

from custom_components.rtb_feed_in.const import (
    CONF_API_TOKEN,
    CONF_ENERGY_ENTITY,
    CONF_HKN,
    CONF_URL,
    DEFAULT_URL,
    DOMAIN,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant, State

from .conftest import TOKENS, Api, Portal

PRICE = "sensor.rtb_feed_in_tariff_feed_in_price"
EARNED = "sensor.rtb_feed_in_tariff_feed_in_compensation_this_quarter"
METER = "sensor.export"
KWH = {"unit_of_measurement": UnitOfEnergy.KILO_WATT_HOUR}


async def setup(
    hass: HomeAssistant, hkn: bool = False, meter: bool = True, token: bool = False
):
    options = {CONF_HKN: hkn} | ({CONF_ENERGY_ENTITY: METER} if meter else {})
    if token:
        options[CONF_API_TOKEN] = TOKENS[hkn]
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="RTB feed-in tariff",
        data={CONF_URL: DEFAULT_URL},
        options=options,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def feed(hass: HomeAssistant, kwh: float, unit=KWH) -> None:
    hass.states.async_set(METER, str(kwh), unit)
    await hass.async_block_till_done()


@pytest.fixture
def jan5_1012(freezer: FrozenDateTimeFactory) -> FrozenDateTimeFactory:
    """5 Jan 2027, 10:12 in Zurich: the 10:00 price is 0.20 CHF/kWh."""
    freezer.move_to(datetime(2027, 1, 5, 9, 12, tzinfo=UTC))
    return freezer


async def test_price_now(hass: HomeAssistant, portal: Portal, jan5_1012) -> None:
    """The state is the current slot's price; attributes list the slots."""
    await setup(hass, meter=False)
    state = hass.states.get(PRICE)
    assert float(state.state) == pytest.approx(0.20)
    assert state.attributes["unit_of_measurement"] == "CHF/kWh"
    assert state.attributes["tomorrow_available"] is True
    assert len(state.attributes["prices"]) == 192
    assert state.attributes["prices"][0]["start"] == "2027-01-05T00:00:00+01:00"
    assert state.attributes["min_today"] == pytest.approx(0.10)
    assert state.attributes["max_today"] == pytest.approx(0.33)
    assert hass.states.get(EARNED) is None


async def test_price_with_hkn(hass: HomeAssistant, portal: Portal, jan5_1012) -> None:
    """With HKN assigned, 2 Rp. more."""
    await setup(hass, hkn=True, meter=False)
    assert float(hass.states.get(PRICE).state) == pytest.approx(0.22)


async def test_price_follows_the_clock(
    hass: HomeAssistant, portal: Portal, jan5_1012
) -> None:
    """At the next full hour the next price shows, without a new request."""
    await setup(hass, meter=False)
    requests = len(portal.requests)
    jan5_1012.move_to(datetime(2027, 1, 5, 10, 0, tzinfo=UTC))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert float(hass.states.get(PRICE).state) == pytest.approx(0.21)
    assert len(portal.requests) == requests


async def test_negative_price(hass: HomeAssistant, portal: Portal, jan5_1012) -> None:
    """Negative prices are shown as they are."""
    portal.price = lambda t: -0.05
    await setup(hass, meter=False)
    assert float(hass.states.get(PRICE).state) == pytest.approx(-0.05)


async def test_compensation(hass: HomeAssistant, portal: Portal, jan5_1012) -> None:
    """Each meter increase is priced at its slot."""
    await feed(hass, 1000.0)
    await setup(hass)
    assert float(hass.states.get(EARNED).state) == 0

    await feed(hass, 1002.0)  # 2 kWh at 0.20
    jan5_1012.move_to(datetime(2027, 1, 5, 10, 30, tzinfo=UTC))  # 11:30, 0.21
    await feed(hass, 1003.0)
    state = hass.states.get(EARNED)
    assert float(state.state) == pytest.approx(0.61)
    assert state.attributes["energy"] == pytest.approx(3.0)
    assert state.attributes["average_price"] == pytest.approx(0.61 / 3, abs=1e-5)
    assert state.attributes["unit_of_measurement"] == "CHF"
    assert state.attributes["last_reset"] == "2026-12-31T23:00:00+00:00"


async def test_compensation_in_wh(
    hass: HomeAssistant, portal: Portal, jan5_1012
) -> None:
    """Meters in Wh are converted."""
    wh = {"unit_of_measurement": UnitOfEnergy.WATT_HOUR}
    await feed(hass, 1000, wh)
    await setup(hass, hkn=True)
    await feed(hass, 3000, wh)  # 2 kWh at 0.22
    assert float(hass.states.get(EARNED).state) == pytest.approx(0.44)


async def test_negative_price_costs(
    hass: HomeAssistant, portal: Portal, jan5_1012
) -> None:
    """Feeding in at a negative price lowers the compensation."""
    portal.price = lambda t: -0.05
    await feed(hass, 0.0)
    await setup(hass)
    await feed(hass, 4.0)
    assert float(hass.states.get(EARNED).state) == pytest.approx(-0.2)


async def test_meter_reset_and_unavailable(
    hass: HomeAssistant, portal: Portal, jan5_1012
) -> None:
    """A meter going back or unavailable does not count."""
    await feed(hass, 10.0)
    await setup(hass)
    hass.states.async_set(METER, "unavailable")
    await feed(hass, 12.0)  # +2 against the last good reading
    await feed(hass, 0.5)  # reset
    await feed(hass, 1.5)  # +1
    assert float(hass.states.get(EARNED).state) == pytest.approx(0.6)


async def test_waits_for_missing_price(
    hass: HomeAssistant, portal: Portal, jan5_1012
) -> None:
    """Energy of a slot without a price is priced once it is published."""
    portal.price = lambda t: None if (t.day, t.hour) == (5, 10) else 0.30
    await feed(hass, 0.0)
    await setup(hass)
    await feed(hass, 1.0)
    state = hass.states.get(EARNED)
    assert float(state.state) == 0
    assert state.attributes["unpriced_energy"] == pytest.approx(1.0)

    portal.price = lambda t: 0.30
    await hass.config_entries.async_entries(DOMAIN)[
        0
    ].runtime_data.prices.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get(EARNED)
    assert float(state.state) == pytest.approx(0.30)
    assert state.attributes["unpriced_energy"] == 0


async def test_new_quarter_starts_at_zero(
    hass: HomeAssistant, portal: Portal, freezer: FrozenDateTimeFactory
) -> None:
    """At the start of April the compensation begins again."""
    freezer.move_to(datetime(2027, 3, 31, 21, 0, tzinfo=UTC))  # 23:00 local
    await feed(hass, 0.0)
    await setup(hass)
    await feed(hass, 1.0)
    assert float(hass.states.get(EARNED).state) > 0

    freezer.move_to(datetime(2027, 3, 31, 22, 0, 1, tzinfo=UTC))  # 1 April 00:00
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    state = hass.states.get(EARNED)
    assert float(state.state) == 0
    assert state.attributes["last_reset"] == "2027-03-31T22:00:00+00:00"


async def test_restores_after_restart(
    hass: HomeAssistant, portal: Portal, jan5_1012
) -> None:
    """Totals and the last meter reading survive a restart."""
    mock_restore_cache_with_extra_data(
        hass,
        [
            (
                State(EARNED, "5.0"),
                {
                    "value": 5.0,
                    "energy": 20.0,
                    "quarter": "2027-01-01",
                    "last": {METER: 100.0},
                    "pending": {},
                },
            )
        ],
    )
    await feed(hass, 101.0)  # fed in while Home Assistant was down
    await setup(hass)
    await feed(hass, 102.0)
    state = hass.states.get(EARNED)
    assert float(state.state) == pytest.approx(5.0 + 2 * 0.20)
    assert state.attributes["energy"] == pytest.approx(22.0)


async def test_old_saved_reading_is_not_used(
    hass: HomeAssistant, portal: Portal, jan5_1012
) -> None:
    """Before 0.2 the reading was saved without its meter; it may be another's.

    Here the meter was changed from a daily counter (0.06 kWh) to the
    utility meter's register (35000 kWh): that is not 35000 kWh fed in.
    """
    mock_restore_cache_with_extra_data(
        hass,
        [
            (
                State(EARNED, "5.0"),
                {
                    "value": 5.0,
                    "energy": 20.0,
                    "quarter": "2027-01-01",
                    "last": 0.06,
                    "pending": {},
                },
            )
        ],
    )
    await feed(hass, 35000.0)
    await setup(hass)
    await feed(hass, 35001.0)
    state = hass.states.get(EARNED)
    assert float(state.state) == pytest.approx(5.0 + 0.20)
    assert state.attributes["energy"] == pytest.approx(21.0)


async def test_other_meter_starts_afresh(
    hass: HomeAssistant, portal: Portal, jan5_1012
) -> None:
    """A reading saved for another meter is not taken for the new one."""
    mock_restore_cache_with_extra_data(
        hass,
        [
            (
                State(EARNED, "5.0"),
                {
                    "value": 5.0,
                    "energy": 20.0,
                    "quarter": "2027-01-01",
                    "last": {"sensor.old_meter": 0.06},
                    "pending": {},
                },
            )
        ],
    )
    await feed(hass, 35000.0)
    await setup(hass)
    await feed(hass, 35001.0)
    assert hass.states.get(EARNED).attributes["energy"] == pytest.approx(21.0)


async def test_refetches_after_publication(
    hass: HomeAssistant, portal: Portal, freezer: FrozenDateTimeFactory
) -> None:
    """Before 17:00 without tomorrow; at 17:00 it is fetched."""
    portal.price = lambda t: 0.1 if t.day == 5 else None
    freezer.move_to(datetime(2027, 1, 5, 12, 0, tzinfo=UTC))  # 13:00 local
    await setup(hass, meter=False)
    assert hass.states.get(PRICE).attributes["tomorrow_available"] is False
    requests = len(portal.requests)

    portal.price = lambda t: 0.1
    freezer.tick(timedelta(hours=3, minutes=30))  # 16:30 local: not yet
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(portal.requests) == requests

    freezer.tick(timedelta(minutes=31))  # 17:01
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(portal.requests) == requests + 1
    assert hass.states.get(PRICE).attributes["tomorrow_available"] is True


@pytest.mark.parametrize("hkn", [False, True])
async def test_price_from_api(
    hass: HomeAssistant, api: Api, jan5_1012, hkn: bool
) -> None:
    """With a token the price comes from the API, for today and tomorrow."""
    await setup(hass, hkn=hkn, meter=False, token=True)
    state = hass.states.get(PRICE)
    assert float(state.state) == pytest.approx(0.20 + 0.02 * hkn)
    assert state.attributes["hkn"] is hkn
    assert len(state.attributes["prices"]) == 192
    # After a start from yesterday on, for energy that arrives late.
    assert api.requests[0]["start_timestamp"] == "2027-01-04T00:00:00+01:00"
    assert api.requests[0]["end_timestamp"] == "2027-01-07T00:00:00+01:00"


async def test_token_refused_later(
    hass: HomeAssistant, api: Api, jan5_1012, caplog: pytest.LogCaptureFixture
) -> None:
    """A refused token makes setup retry, and the log says what to check."""
    entry = await setup(hass, meter=False, token=True)
    hass.config_entries.async_update_entry(
        entry, options=entry.options | {CONF_API_TOKEN: "revoked"}
    )
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert "check the API token under Configure" in caplog.text


async def test_page_from_yesterday_after_start(
    hass: HomeAssistant, portal: Portal, jan5_1012
) -> None:
    """The first fetch also reads yesterday's page; later ones only today's."""
    entry = await setup(hass, meter=False)
    assert portal.requests == ["2027-01-04", "2027-01-05"]
    await entry.runtime_data.prices.async_refresh()
    assert portal.requests[2:] == ["2027-01-05"]
