"""The consumption price sensor and its options."""

from datetime import UTC, datetime

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.rtb_feed_in.const import (
    CONF_CONSUMPTION,
    CONF_ENERGY_TARIFF,
    CONF_GRID_TARIFF,
    CONF_HKN,
    CONF_MUNICIPALITY,
    CONF_URL,
    CONF_VAT,
    DEFAULT_URL,
    DOMAIN,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from .conftest import Portal

PRICE = "sensor.rtb_feed_in_tariff_consumption_price"
CONSUMPTION = {
    CONF_HKN: True,
    CONF_CONSUMPTION: True,
    CONF_ENERGY_TARIFF: "RTB.basisstrom",
    CONF_GRID_TARIFF: "RTB.netznutzung D",
    CONF_MUNICIPALITY: "Niederlenz",
    CONF_VAT: 8.1,
}


async def setup(hass: HomeAssistant, options: dict) -> MockConfigEntry:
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


async def test_price_and_parts(
    hass: HomeAssistant, portal: Portal, rtb_site, freezer: FrozenDateTimeFactory
) -> None:
    """Monday 11 Jan 2027, 09:00: winter high tariff, 32.38 Rp. incl. VAT."""
    freezer.move_to(datetime(2027, 1, 11, 8, 0, tzinfo=UTC))
    await setup(hass, CONSUMPTION)
    state = hass.states.get(PRICE)
    assert float(state.state) == pytest.approx(0.32376, abs=1e-5)
    a = state.attributes
    assert (a["energy"], a["grid"], a["levy"], a["vat_rate"]) == (
        0.137,
        0.1575,
        0.005,
        8.1,
    )
    assert a["grid_tariff"] == "RTB.netznutzung D (1)"
    assert a["unit_of_measurement"] == "CHF/kWh"
    assert len(a["prices"]) == 192

    freezer.move_to(datetime(2027, 1, 11, 11, 0, tzinfo=UTC))  # 12:00: low tariff
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert float(hass.states.get(PRICE).state) == pytest.approx(0.29782, abs=1e-5)


async def test_not_added_without_option(
    hass: HomeAssistant, portal: Portal, rtb_site
) -> None:
    """Existing entries keep only the feed-in sensors."""
    await setup(hass, {CONF_HKN: True})
    assert hass.states.get(PRICE) is None


async def test_site_down_keeps_feed_in(
    hass: HomeAssistant, portal: Portal, aioclient_mock
) -> None:
    """Without the tariff page the consumption price is unavailable, rest works."""
    from .tariff_data import PAGE_URL

    aioclient_mock.get(PAGE_URL, status=500)
    entry = await setup(hass, CONSUMPTION)
    assert hass.states.get(PRICE).state == "unavailable"
    assert (
        hass.states.get("sensor.rtb_feed_in_tariff_feed_in_price").state
        != "unavailable"
    )
    assert entry.state.value == "loaded"


async def test_options_add_consumption(
    hass: HomeAssistant, portal: Portal, rtb_site, freezer: FrozenDateTimeFactory
) -> None:
    """The second step offers RTB's tariffs and municipalities."""
    freezer.move_to(datetime(2026, 12, 20, 12, 0, tzinfo=UTC))
    entry = await setup(hass, {CONF_HKN: True})
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_HKN: True, CONF_CONSUMPTION: True}
    )
    assert result["step_id"] == "consumption"
    schema = result["data_schema"].schema
    grid = next(k for k in schema if k == CONF_GRID_TARIFF)
    assert schema[grid].config["options"] == ["RTB.netznutzung D"]

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_ENERGY_TARIFF: "RTB.basisstrom",
            CONF_GRID_TARIFF: "RTB.netznutzung D",
            CONF_MUNICIPALITY: "Niederlenz",
            CONF_VAT: 8.1,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options[CONF_MUNICIPALITY] == "Niederlenz"
    # 20 Dec 2026 is a Sunday: 2026 low tariff, without the federal levies
    # that RTB's 2026 file leaves out.
    assert float(hass.states.get(PRICE).state) == pytest.approx(
        (0.1525 + 0.095 + 0.005) * 1.081, abs=1e-6
    )


async def test_options_without_municipality(
    hass: HomeAssistant, portal: Portal, rtb_site
) -> None:
    """Choosing "-" stores no municipality."""
    entry = await setup(hass, {CONF_HKN: False})
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_HKN: False, CONF_CONSUMPTION: True}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_ENERGY_TARIFF: "RTB.basisstrom",
            CONF_GRID_TARIFF: "RTB.netznutzung D",
            CONF_MUNICIPALITY: "-",
            CONF_VAT: 8.1,
        },
    )
    await hass.async_block_till_done()
    assert CONF_MUNICIPALITY not in entry.options
