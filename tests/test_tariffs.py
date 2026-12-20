"""Reading and applying the consumption tariffs."""

from datetime import datetime

import pytest

from custom_components.rtb_feed_in.tariffs import (
    base_name,
    choices,
    consumption_tariff,
    municipalities,
    tariff_links,
)

from .conftest import ZURICH
from .tariff_data import PAGE, PAGE_URL, TARIFFS


def price(moment: datetime, municipality="Niederlenz", vat=8.1) -> float:
    t = consumption_tariff(
        TARIFFS, "RTB.basisstrom", "RTB.netznutzung D", municipality, vat, moment.date()
    )
    return t.price(moment).total * 100


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        (datetime(2027, 1, 11, 9, 0), 32.38),  # Monday, winter high tariff
        (datetime(2027, 1, 11, 13, 0), 29.78),  # Monday noon: low tariff
        (datetime(2027, 6, 7, 17, 0), 30.75),  # summer high tariff
        (datetime(2027, 6, 6, 10, 0), 28.16),  # Sunday: low tariff
        (datetime(2027, 1, 9, 11, 59), 32.38),  # Saturday morning: high
        (datetime(2027, 1, 9, 12, 0), 29.78),  # Saturday afternoon: low
        (datetime(2027, 1, 11, 23, 59), 29.78),  # last minute of the day
    ],
)
def test_rtb_household_prices_2027(moment: datetime, expected: float) -> None:
    """The totals of RTB's 2027 tariff sheet D, Niederlenz, incl. 8.1% VAT."""
    assert price(moment.replace(tzinfo=ZURICH)) == pytest.approx(expected, abs=0.005)


def test_year_switch_by_name_without_suffix() -> None:
    """31 Dec uses the 2026 tariffs, 1 Jan the "(1)" ones of 2027."""
    dec = consumption_tariff(
        TARIFFS,
        "RTB.basisstrom",
        "RTB.netznutzung D",
        None,
        0,
        datetime(2026, 12, 31).date(),
    )
    jan = consumption_tariff(
        TARIFFS,
        "RTB.basisstrom",
        "RTB.netznutzung D",
        None,
        0,
        datetime(2027, 1, 1).date(),
    )
    assert dec.names["grid_tariff"] == "RTB.netznutzung D"
    assert jan.names["grid_tariff"] == "RTB.netznutzung D (1)"
    assert jan.names["valid_until"] == "2027-12-31"


def test_low_voltage_levy_and_without_municipality() -> None:
    """The low-voltage levy is used; without municipality there is none."""
    moment = datetime(2027, 1, 11, 9, 0, tzinfo=ZURICH)
    with_levy = price(moment, vat=0)
    assert with_levy - price(moment, municipality=None, vat=0) == pytest.approx(0.5)


def test_missing_tariff() -> None:
    """No tariff for the year: None."""
    assert (
        consumption_tariff(
            TARIFFS,
            "RTB.basisstrom",
            "RTB.netznutzung D",
            None,
            8.1,
            datetime(2028, 1, 1).date(),
        )
        is None
    )


def test_choices_and_links() -> None:
    """Names without suffix, municipalities, linked files."""
    day = datetime(2026, 12, 20).date()
    assert choices(TARIFFS, "electricity", day) == [
        "RTB.basisstrom",
        "RTB.gewerbestrom",
    ]
    assert choices(TARIFFS, "grid", day) == ["RTB.netznutzung D"]
    assert municipalities(TARIFFS, day) == ["Niederlenz"]
    assert base_name("RTB.netznutzung D (12)") == "RTB.netznutzung D"
    assert tariff_links(PAGE, PAGE_URL) == [
        "https://rtb-wildegg.ch/media/files/20250827_tariffs.json",
        "https://rtb-wildegg.ch/media/files/20261209_tariffs.json",
    ]
