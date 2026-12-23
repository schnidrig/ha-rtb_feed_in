"""Meters with fallback: a backup meter stands in while the main one is away."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.rtb_feed_in.const import (
    CONF_BACKUP,
    CONF_HKN,
    CONF_MAIN,
    CONF_TARIFF,
    CONF_URL,
    DEFAULT_URL,
    DOMAIN,
    SUBENTRY_FALLBACK,
    TARIFF_ALL,
    TARIFF_HIGH,
    TARIFF_LOW,
)
from custom_components.rtb_feed_in.tariffs import consumption_tariff
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.const import CONF_NAME, UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from .conftest import Portal
from .tariff_data import TARIFFS
from .test_consumption import CONSUMPTION

MAIN = "sensor.utility_meter"
BACKUP = "sensor.inverter_daily"
GRID = "sensor.grid"
KWH = {"unit_of_measurement": UnitOfEnergy.KILO_WATT_HOUR}
ZURICH = ZoneInfo("Europe/Zurich")


def fallback(tariff: str = TARIFF_ALL) -> ConfigSubentryData:
    return ConfigSubentryData(
        data={CONF_MAIN: MAIN, CONF_BACKUP: BACKUP, CONF_TARIFF: tariff},
        subentry_type=SUBENTRY_FALLBACK,
        title="Grid",
        unique_id=None,
    )


async def setup(hass: HomeAssistant, options: dict, tariff: str = TARIFF_ALL):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="RTB feed-in tariff",
        data={CONF_URL: DEFAULT_URL},
        options=options,
        subentries_data=[fallback(tariff)],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def put(hass: HomeAssistant, entity: str, state: str) -> None:
    hass.states.async_set(entity, state, KWH)
    await hass.async_block_till_done()


def grid(hass: HomeAssistant) -> float:
    return float(hass.states.get(GRID).state)


@pytest.fixture
def monday_9(freezer: FrozenDateTimeFactory) -> FrozenDateTimeFactory:
    """Monday 11 Jan 2027, 09:05 local: high tariff."""
    freezer.move_to(datetime(2027, 1, 11, 8, 5, tzinfo=UTC))
    return freezer


async def test_follows_main_and_falls_back(
    hass: HomeAssistant, portal: Portal, monday_9
) -> None:
    """The backup counts while the main meter is away; then the main takes over."""
    await put(hass, MAIN, "1000.0")
    await put(hass, BACKUP, "5.0")
    await setup(hass, {CONF_HKN: False})
    assert grid(hass) == 1000.0
    a = hass.states.get(GRID).attributes
    assert (a["device_class"], a["state_class"]) == ("energy", "total_increasing")

    await put(hass, MAIN, "1001.0")
    await put(hass, BACKUP, "6.0")  # main reports: backup not used
    assert grid(hass) == 1001.0

    await put(hass, MAIN, "unavailable")
    await put(hass, BACKUP, "7.5")
    await put(hass, BACKUP, "0.2")  # the backup's daily reset
    await put(hass, BACKUP, "0.7")
    assert grid(hass) == pytest.approx(1003.0)
    a = hass.states.get(GRID).attributes
    assert a["backup_active"] is True
    assert a["from_backup"] == pytest.approx(2.0)

    await put(hass, MAIN, "1003.4")  # back, a little ahead of the backup
    assert grid(hass) == pytest.approx(1003.4)
    a = hass.states.get(GRID).attributes
    assert a["backup_active"] is False
    assert a["from_backup"] == pytest.approx(2.0)  # kept until the next absence

    await put(hass, MAIN, "unavailable")
    assert hass.states.get(GRID).attributes["from_backup"] == 0


async def test_never_goes_back(hass: HomeAssistant, portal: Portal, monday_9) -> None:
    """If the backup counted more, the value holds until the main catches up."""
    await put(hass, MAIN, "1000.0")
    await put(hass, BACKUP, "5.0")
    await setup(hass, {CONF_HKN: False})
    await put(hass, MAIN, "unknown")
    await put(hass, BACKUP, "7.0")
    await put(hass, MAIN, "1001.5")
    assert grid(hass) == pytest.approx(1002.0)
    await put(hass, MAIN, "1002.5")
    assert grid(hass) == pytest.approx(1002.5)


@pytest.mark.parametrize(
    ("tariff", "counted"), [(TARIFF_HIGH, 1.0), (TARIFF_LOW, 0.0), (TARIFF_ALL, 1.0)]
)
async def test_tariff_by_the_clock(
    hass: HomeAssistant,
    portal: Portal,
    rtb_site,
    monday_9,
    tariff: str,
    counted: float,
) -> None:
    """At 09:05 on a Monday it is HT: only an HT meter takes the backup's energy."""
    await put(hass, MAIN, "1000.0")
    await put(hass, BACKUP, "5.0")
    await setup(hass, CONSUMPTION, tariff)
    await put(hass, MAIN, "unavailable")
    await put(hass, BACKUP, "6.0")
    assert grid(hass) == pytest.approx(1000.0 + counted)


async def test_dialog(hass: HomeAssistant, portal: Portal, rtb_site, monday_9) -> None:
    """Added as a subentry; HT/NT needs the consumption price."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="RTB feed-in tariff",
        data={CONF_URL: DEFAULT_URL},
        options={CONF_HKN: False},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_FALLBACK), context={"source": "user"}
    )
    form = {CONF_NAME: "Grid", CONF_MAIN: MAIN, CONF_BACKUP: BACKUP}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], form | {CONF_TARIFF: TARIFF_HIGH}
    )
    assert result["errors"] == {CONF_TARIFF: "no_consumption_price"}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], form | {CONF_BACKUP: MAIN, CONF_TARIFF: TARIFF_ALL}
    )
    assert result["errors"] == {CONF_BACKUP: "same_meter"}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], form | {CONF_TARIFF: TARIFF_ALL}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await put(hass, MAIN, "12.5")
    await hass.async_block_till_done()
    assert grid(hass) == 12.5


@pytest.mark.parametrize(
    ("local", "high"),
    [
        (datetime(2027, 1, 11, 9, 0), True),  # Monday morning
        (datetime(2027, 1, 11, 13, 0), False),  # Monday midday
        (datetime(2027, 1, 11, 18, 0), True),  # Monday evening
        (datetime(2027, 1, 11, 22, 0), False),  # Monday night
        (datetime(2027, 1, 16, 9, 0), True),  # Saturday morning
        (datetime(2027, 1, 16, 18, 0), False),  # Saturday evening
        (datetime(2027, 1, 17, 10, 0), False),  # Sunday
    ],
)
def test_high_tariff(local: datetime, high: bool) -> None:
    """HT is when the grid price is above the day's lowest."""
    moment = local.replace(tzinfo=ZURICH)
    tariff = consumption_tariff(
        TARIFFS, "RTB.basisstrom", "RTB.netznutzung D", None, 8.1, moment.date()
    )
    assert tariff.high_tariff(moment) is high
