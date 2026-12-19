"""Reading the price page."""

from datetime import UTC, date, datetime

import pytest

from custom_components.rtb_feed_in.api import PortalError, embed_url, parse_prices
from custom_components.rtb_feed_in.const import DEFAULT_URL

from .conftest import HKN, ZURICH, by_hour, make_page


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
