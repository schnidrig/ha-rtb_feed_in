"""Reading the price page."""

from datetime import UTC, date, datetime

import pytest

from custom_components.rtb_feed_in.api import (
    PortalError,
    embed_url,
    parse_api_prices,
    parse_prices,
)
from custom_components.rtb_feed_in.const import DEFAULT_URL

from .conftest import HKN, ZURICH, by_hour, make_api_response, make_page


def test_parses_two_days_in_utc() -> None:
    """96 slots a day, keyed by UTC start, with and without HKN."""
    prices = parse_prices(make_page(date(2027, 1, 5), by_hour), ZURICH)
    assert len(prices) == 192
    first = min(prices)
    assert first == datetime(2027, 1, 4, 23, 0, tzinfo=UTC)
    assert prices[first].without_hkn == pytest.approx(0.10)
    assert prices[first].with_hkn == pytest.approx(0.10 + HKN)
    assert prices[first].value(True) == pytest.approx(0.12)


def test_skips_unpublished_slots() -> None:
    """Slots without a price (null) are left out."""
    page = make_page(date(2027, 1, 5), lambda t: by_hour(t) if t.day == 5 else None)
    assert len(parse_prices(page, ZURICH)) == 96


def test_clocks_go_back() -> None:
    """The repeated hour from 02:00 becomes four distinct slots."""
    prices = parse_prices(make_page(date(2026, 10, 25), by_hour, days=1), ZURICH)
    assert len(prices) == 100
    assert datetime(2026, 10, 25, 0, 0, tzinfo=UTC) in prices  # 02:00 summer time
    assert datetime(2026, 10, 25, 1, 0, tzinfo=UTC) in prices  # 02:00 winter time


def test_clocks_go_forward() -> None:
    """The day without 02:00–03:00 has 92 slots."""
    prices = parse_prices(make_page(date(2027, 3, 28), by_hour, days=1), ZURICH)
    assert len(prices) == 92


@pytest.mark.parametrize(
    "page",
    ["<html>no chart</html>", '<div data-chart-data-value="{&quot;x&quot;:1}">'],
)
def test_page_without_prices(page: str) -> None:
    """A page that is not a price chart raises PortalError."""
    with pytest.raises(PortalError):
        parse_prices(page, ZURICH)


def test_embed_url() -> None:
    """The address is normalised and must be an embed page."""
    assert embed_url(f" {DEFAULT_URL}?locale=de ") == DEFAULT_URL
    with pytest.raises(ValueError):
        embed_url("https://rtb-wildegg.ch/de/services")
    with pytest.raises(ValueError):
        embed_url("http://portal.dynamische-stromtarife.ch/embed/abc")


def test_api_prices_in_utc() -> None:
    """The API's slots are keyed by UTC start; the one price serves both choices."""
    data = make_api_response(date(2027, 1, 5), date(2027, 1, 7), by_hour, hkn=True)
    prices = parse_api_prices(data)
    assert len(prices) == 192
    first = prices[datetime(2027, 1, 4, 23, 0, tzinfo=UTC)]
    assert first.value(True) == first.value(False) == pytest.approx(0.10 + HKN)


def test_api_clocks_go_back() -> None:
    """The repeated hour is told apart by its UTC offset."""
    data = make_api_response(date(2026, 10, 25), date(2026, 10, 26), by_hour, False)
    assert len(parse_api_prices(data)) == 100


def test_api_skips_slots_without_feed_in() -> None:
    """A slot without a feed-in tariff is left out."""
    data = make_api_response(date(2027, 1, 5), date(2027, 1, 6), by_hour, False)
    del data["prices"][0]["feed_in"]
    assert len(parse_api_prices(data)) == 95


@pytest.mark.parametrize(
    "data",
    [
        {"error": "start_timestamp ist ungültig"},
        {
            "prices": [
                {
                    "start_timestamp": "2027-01-05T00:00:00",
                    "feed_in": {"energy": {"unit": "CHF/kWh", "value": 0.1}},
                }
            ]
        },
        {
            "prices": [
                {
                    "start_timestamp": "2027-01-05T00:00:00+01:00",
                    "feed_in": {"energy": {"unit": "CHF/m", "value": 5}},
                }
            ]
        },
        [],
    ],
)
def test_api_unexpected_response(data) -> None:
    """An answer that is not a list of feed-in prices raises PortalError."""
    with pytest.raises(PortalError):
        parse_api_prices(data)
