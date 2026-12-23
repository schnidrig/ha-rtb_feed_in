"""Reads the 15-minute prices from dynamische-stromtarife.ch.

Two sources: the public embed page of the price chart, or, with a token from
the energy provider, the portal's API (``fetch_api_prices``).

Embed page:
The page carries its chart data as JSON in a ``data-chart-data-value``
attribute: ``labels`` are local times ("19.12.2026 00:15", one per 15 minutes,
two days from the requested date) and ``datasets`` hold the prices in CHF/kWh,
``price`` with the guarantee of origin (HKN) payment and ``standard_product``
without it. Slots not published yet are ``null``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
import html
import json
import re
from zoneinfo import ZoneInfo

import aiohttp

_DATA = re.compile(r'data-chart-data-value="([^"]*)"')


class PortalError(Exception):
    """The page could not be read or has no price data."""


class TokenError(PortalError):
    """The API refused the token for the metering point."""


@dataclass(frozen=True, slots=True)
class Price:
    """The feed-in price of one 15-minute slot, in CHF/kWh."""

    with_hkn: float
    without_hkn: float

    @classmethod
    def single(cls, value: float) -> Price:
        """A price from the API, which has only the tariff of its metering point."""
        return cls(value, value)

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


def parse_api_prices(data: object) -> dict[datetime, Price]:
    """The feed-in prices of an API response by slot start (UTC).

    The response lists published slots only: ``{"prices": [{"start_timestamp":
    "2027-01-05T00:00:00+01:00", "end_timestamp": …, "feed_in": {"energy":
    {"unit": "CHF/kWh", "value": 0.0812}}}, …]}``.
    """
    try:
        items = data["prices"]  # type: ignore[index]
        prices: dict[datetime, Price] = {}
        for item in items:
            energy = (item.get("feed_in") or {}).get("energy")
            if energy is None:
                continue
            if energy["unit"] != "CHF/kWh":
                raise PortalError(f"unexpected unit {energy['unit']!r}")
            start = datetime.fromisoformat(item["start_timestamp"])
            if start.tzinfo is None:
                raise PortalError(f"time without zone {item['start_timestamp']!r}")
            prices[start.astimezone(UTC)] = Price.single(float(energy["value"]))
    except (KeyError, TypeError, ValueError, AttributeError) as err:
        raise PortalError(f"unexpected API response: {err}") from err
    return prices


async def fetch_api_prices(
    session: aiohttp.ClientSession,
    url: str,
    token: str,
    metering_code: str,
    day: date,
    tz: ZoneInfo,
    days: int = 2,
) -> dict[datetime, Price]:
    """The prices of ``days`` days from ``day`` from the API, as far as published."""
    start = datetime.combine(day, datetime.min.time(), tz)
    end = datetime.combine(day + timedelta(days=days), datetime.min.time(), tz)
    try:
        async with session.get(
            url,
            params={
                "metering_code": metering_code,
                "tariff_type": "feed_in",
                "start_timestamp": start.isoformat(),
                "end_timestamp": end.isoformat(),
            },
            headers={"Authorization": f"Bearer {token}"},
            timeout=aiohttp.ClientTimeout(total=30),
        ) as response:
            if response.status in (401, 403):
                raise TokenError(f"token refused for {metering_code}")
            response.raise_for_status()
            data = await response.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        # The token is in a header, not in the message.
        raise PortalError(f"cannot read the price API: {err}") from err
    return parse_api_prices(data)
