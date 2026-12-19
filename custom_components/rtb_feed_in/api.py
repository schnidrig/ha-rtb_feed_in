"""Reads the 15-minute prices from a dynamische-stromtarife.ch embed page.

The page carries its chart data as JSON in a ``data-chart-data-value``
attribute: ``labels`` are local times ("19.12.2026 00:15", one per 15 minutes,
two days from the requested date) and ``datasets`` hold the prices in CHF/kWh,
``price`` with the guarantee of origin (HKN) payment and ``standard_product``
without it. Slots not published yet are ``null``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
import html
import json
import re
from zoneinfo import ZoneInfo

import aiohttp

_DATA = re.compile(r'data-chart-data-value="([^"]*)"')


class PortalError(Exception):
    """The page could not be read or has no price data."""


@dataclass(frozen=True, slots=True)
class Price:
    """The feed-in price of one 15-minute slot, in CHF/kWh."""

    with_hkn: float
    without_hkn: float

    def value(self, hkn: bool) -> float:
        """The price that applies with or without the HKN payment."""
        return self.with_hkn if hkn else self.without_hkn


def embed_url(url: str) -> str:
    """The page address without query or fragment; checks that it is an embed page."""
    url = url.strip().split("#")[0].split("?")[0].rstrip("/")
    if not re.fullmatch(r"https://[^/]+/embed/[A-Za-z0-9_-]+", url):
        raise ValueError(url)
    return url


def parse_prices(page: str, tz: ZoneInfo) -> dict[datetime, Price]:
    """The published prices of the page by slot start (UTC)."""
    match = _DATA.search(page)
    if match is None:
        raise PortalError("no price data on the page")
    try:
        data = json.loads(html.unescape(match.group(1)))
        series = {ds.get("key"): ds["data"] for ds in data["datasets"]}
        with_hkn, without_hkn = series["price"], series["standard_product"]
        labels = data["labels"]
    except (ValueError, KeyError, TypeError) as err:
        raise PortalError(f"unexpected price data: {err}") from err

    prices: dict[datetime, Price] = {}
    seen: set[datetime] = set()
    for label, a, b in zip(labels, with_hkn, without_hkn, strict=False):
        try:
            local = datetime.strptime(label, "%d.%m.%Y %H:%M")
        except (TypeError, ValueError) as err:
            raise PortalError(f"unexpected time label {label!r}") from err
        # When the clocks go back, the hour from 02:00 is listed twice:
        # the second time it is the later (standard time) one.
        start = local.replace(tzinfo=tz, fold=1 if local in seen else 0)
        seen.add(local)
        if a is None or b is None:
            continue
        prices[start.astimezone(UTC)] = Price(float(a), float(b))
    return prices


async def fetch_prices(
    session: aiohttp.ClientSession, url: str, day: date, tz: ZoneInfo
) -> dict[datetime, Price]:
    """The prices of ``day`` and the day after, as far as published."""
    try:
        async with session.get(
            url,
            params={"filter[date]": day.isoformat(), "locale": "de"},
            timeout=aiohttp.ClientTimeout(total=30),
        ) as response:
            response.raise_for_status()
            page = await response.text()
    except (aiohttp.ClientError, TimeoutError) as err:
        raise PortalError(f"cannot read {url}: {err}") from err
    return parse_prices(page, tz)
