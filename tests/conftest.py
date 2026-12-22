"""Shared test fixtures: a fake price page served for any requested date."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
import html
import json
from zoneinfo import ZoneInfo

import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.rtb_feed_in.const import API_URL, DEFAULT_URL, METERING_CODES

ZURICH = ZoneInfo("Europe/Zurich")
HKN = 0.02
# Made-up tokens, one per metering point, as RTB hands them out.
TOKENS = {True: "token-with-hkn", False: "token-without-hkn"}

type PriceFn = Callable[[datetime], float | None]


def local_slots(day: date) -> list[datetime]:
    """The local slot starts of a day, as the portal lists them."""
    start = datetime.combine(day, datetime.min.time(), ZURICH).astimezone(UTC)
    end = datetime.combine(day + timedelta(days=1), datetime.min.time(), ZURICH)
    slots, t = [], start
    while t < end.astimezone(UTC):
        slots.append(t.astimezone(ZURICH))
        t += timedelta(minutes=15)
    return slots


def make_page(first: date, price: PriceFn, days: int = 2) -> str:
    """A portal embed page with the prices from ``price`` (without HKN)."""
    labels, with_hkn, without = [], [], []
    for n in range(days):
        for local in local_slots(first + timedelta(days=n)):
            p = price(local)
            labels.append(local.strftime("%d.%m.%Y %H:%M"))
            without.append(p)
            with_hkn.append(None if p is None else p + HKN)
    data = {
        "labels": labels,
        "datasets": [
            {"key": "price", "label": "mit HKN", "data": with_hkn},
            {"key": "standard_product", "label": "ohne HKN", "data": without},
        ],
    }
    attr = html.escape(json.dumps(data), quote=True)
    return f'<html><div data-controller="chart" data-chart-data-value="{attr}"></div>'


def by_hour(local: datetime) -> float:
    """Default prices: 0.10 + hour/100 CHF/kWh, so each hour is distinct."""
    return round(0.10 + local.hour / 100, 4)


class Portal:
    """Serves pages built from ``price``; ``price`` may be swapped in a test."""

    def __init__(self) -> None:
        self.price: PriceFn = by_hour
        self.fail = False
        self.requests: list[str] = []

    async def respond(self, method, url, data):
        day = date.fromisoformat(url.query["filter[date]"])
        self.requests.append(day.isoformat())
        if self.fail:
            return AiohttpClientMockResponse(method, url, status=500)
        return AiohttpClientMockResponse(method, url, text=make_page(day, self.price))


def make_api_response(start: date, end: date, price: PriceFn, hkn: bool) -> dict:
    """An API response with the prices from ``price`` from ``start`` to ``end``."""
    items, day = [], start
    while day < end:
        for local in local_slots(day):
            p = price(local)
            if p is None:  # the API leaves out unpublished slots
                continue
            items.append(
                {
                    "start_timestamp": local.isoformat(),
                    "end_timestamp": (
                        (local.astimezone(UTC) + timedelta(minutes=15))
                        .astimezone(ZURICH)
                        .isoformat()
                    ),
                    "feed_in": {
                        "tariff_name": "RTB.stromproduktion",
                        "energy": {"unit": "CHF/kWh", "value": p + HKN * hkn},
                    },
                }
            )
        day += timedelta(days=1)
    return {"publication_timestamp": "2027-01-04T16:00:00+01:00", "prices": items}


class Api:
    """RTB's price API: each token works for its own metering point only."""

    def __init__(self, mocker: AiohttpClientMocker) -> None:
        self.price: PriceFn = by_hour
        self.fail = False
        self.requests: list[dict[str, str]] = []
        self._mocker = mocker

    async def respond(self, method, url, data):
        headers = self._mocker.mock_calls[-1][3] or {}
        query = dict(url.query)
        self.requests.append(query)
        if self.fail:
            return AiohttpClientMockResponse(method, url, status=500)
        hkn = query["metering_code"] == METERING_CODES[True]
        if headers.get("Authorization") != f"Bearer {TOKENS[hkn]}":
            return AiohttpClientMockResponse(
                method, url, status=403, json={"error": "API token invalid"}
            )
        start = datetime.fromisoformat(query["start_timestamp"]).date()
        end = datetime.fromisoformat(query["end_timestamp"]).date()
        return AiohttpClientMockResponse(
            method, url, json=make_api_response(start, end, self.price, hkn)
        )


@pytest.fixture
def api(aioclient_mock: AiohttpClientMocker) -> Api:
    """The fake price API."""
    fake = Api(aioclient_mock)
    aioclient_mock.get(API_URL, side_effect=fake.respond)
    return fake


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Let Home Assistant load integrations from custom_components/."""
    return


@pytest.fixture
def portal(aioclient_mock: AiohttpClientMocker) -> Portal:
    """The fake price portal at RTB's address."""
    fake = Portal()
    aioclient_mock.get(DEFAULT_URL, side_effect=fake.respond)
    return fake


@pytest.fixture
def rtb_site(aioclient_mock: AiohttpClientMocker):
    """RTB's electricity page and its tariff files."""
    from .tariff_data import FILE_URL, PAGE, PAGE_URL, TARIFFS

    aioclient_mock.get(PAGE_URL, text=PAGE)
    old = [t for t in TARIFFS if t["startDate"] < "2027"]
    aioclient_mock.get(
        "https://rtb-wildegg.ch/media/files/20250827_tariffs.json",
        json={"dsoName": "RTB", "tariffs": old},
    )
    aioclient_mock.get(FILE_URL, json={"dsoName": "RTB", "tariffs": TARIFFS})
    return aioclient_mock
