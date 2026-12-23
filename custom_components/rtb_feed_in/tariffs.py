"""The consumption tariff: RTB's tariff file in the SEC-Energy JSON format.

RTB links its tariff files (``<date>_tariffs.json``) from its electricity
pages. A file lists tariffs by type (``electricity`` = energy, ``grid`` = grid
use, ``regional_fees`` = municipal levies, ``metering``), each valid from
``startDate`` to ``endDate``. Names may carry a suffix such as " (1)" in a
later year, so tariffs are matched by name without it. Prices by time of use
are entries with optional ``months`` and ``weekdays`` and a ``from``-``to``
time; "23:59" ends the day and "00:00"-"00:00" means the whole day.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
import re
from typing import Any
from urllib.parse import urljoin

import aiohttp

from .api import PortalError

_LINK = re.compile(r"""href=["']([^"']*_tariffs\.json)["']""")
_SUFFIX = re.compile(r"\s*\(\d+\)$")
_MONTHS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)
_DAYS = ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")


def base_name(name: str) -> str:
    """A tariff name without a year suffix like " (1)"."""
    return _SUFFIX.sub("", name)


def tariff_links(page: str, page_url: str) -> list[str]:
    """The tariff file addresses linked from a page, newest name last."""
    return sorted({urljoin(page_url, href) for href in _LINK.findall(page)})


async def fetch_tariffs(session: aiohttp.ClientSession, page_url: str) -> list[dict]:
    """All tariffs of all files linked from the page; later files win."""
    try:
        async with session.get(page_url, timeout=aiohttp.ClientTimeout(total=30)) as r:
            r.raise_for_status()
            page = await r.text()
        links = tariff_links(page, page_url)
        if not links:
            raise PortalError(f"no tariff file linked from {page_url}")
        tariffs: list[dict] = []
        for link in links:
            async with session.get(link, timeout=aiohttp.ClientTimeout(total=30)) as r:
                r.raise_for_status()
                data = await r.json(content_type=None)
            tariffs.extend(data["tariffs"])
    except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError) as err:
        raise PortalError(f"cannot read the tariff files: {err}") from err
    return tariffs


def _valid(tariff: dict, day: date) -> bool:
    try:
        return (
            date.fromisoformat(tariff["startDate"])
            <= day
            <= date.fromisoformat(tariff["endDate"])
        )
    except (KeyError, TypeError, ValueError):
        return False


def choices(tariffs: list[dict], kind: str, day: date) -> list[str]:
    """Names (without suffix) of the tariffs of a type, valid on ``day`` or later."""
    return sorted(
        {
            base_name(t["tariffName"])
            for t in tariffs
            if t.get("tariffType") == kind and date.fromisoformat(t["endDate"]) >= day
        }
    )


def municipalities(tariffs: list[dict], day: date) -> list[str]:
    """Municipalities with their own levies, valid on ``day`` or later."""
    return sorted(
        {
            m["municipalityName"]
            for t in tariffs
            if t.get("tariffType") == "regional_fees"
            and date.fromisoformat(t["endDate"]) >= day
            for m in t["prices"].get("municipalityTaxes", [])
        }
    )


def find(tariffs: list[dict], kind: str, name: str, day: date) -> dict | None:
    """The tariff of a type and name valid on ``day``; the last listed wins."""
    found = None
    for t in tariffs:
        if (
            t.get("tariffType") == kind
            and base_name(t["tariffName"]) == name
            and _valid(t, day)
        ):
            found = t
    return found


def _end(text: str) -> time | None:
    """The end of an interval; None for the end of the day."""
    return None if text in ("23:59", "24:00") else time.fromisoformat(text)


def _applies(entry: dict, moment: datetime) -> bool:
    if (months := entry.get("months")) and _MONTHS[moment.month - 1] not in months:
        return False
    if (days := entry.get("weekdays")) and _DAYS[moment.weekday()] not in days:
        return False
    start = time.fromisoformat(entry.get("from", "00:00"))
    end_text = entry.get("to", "00:00")
    if entry.get("from", "00:00") == end_text == "00:00":
        return True
    end = _end(end_text)
    now = moment.time()
    return start <= now and (end is None or now < end)


def _applies_on_day(entry: dict, moment: datetime) -> bool:
    if (months := entry.get("months")) and _MONTHS[moment.month - 1] not in months:
        return False
    days = entry.get("weekdays")
    return not days or _DAYS[moment.weekday()] in days


def energy_price(entries: list[dict], moment: datetime) -> float:
    """The CHF/kWh of the entry that applies at local ``moment``."""
    for entry in entries:
        if _applies(entry, moment):
            unit = entry.get("priceUnit", "CHF/kWh")
            if unit != "CHF/kWh":
                raise PortalError(f"unsupported price unit {unit}")
            return float(entry["price"])
    raise PortalError(f"no price for {moment:%a %d.%m. %H:%M}")


def municipal_levy(tariffs: list[dict], municipality: str, day: date) -> list[dict]:
    """The municipality's energy levy entries valid on ``day`` (low voltage)."""
    candidates = []
    for t in tariffs:
        if t.get("tariffType") != "regional_fees" or not _valid(t, day):
            continue
        for m in t["prices"].get("municipalityTaxes", []):
            if m.get("municipalityName") == municipality:
                low = "Niederspannung" in t.get("customerType", "")
                candidates.append((not low, m.get("municipalityEnergy", [])))
    candidates.sort(key=lambda c: c[0])  # low-voltage customers first
    return candidates[0][1] if candidates else []


@dataclass(frozen=True, slots=True)
class ConsumptionPrice:
    """What a kWh drawn from the grid costs at one moment, in CHF/kWh."""

    energy: float
    grid: float
    levy: float
    vat_rate: float

    @property
    def total(self) -> float:
        """Energy, grid and levy, plus VAT."""
        return (self.energy + self.grid + self.levy) * (1 + self.vat_rate / 100)


@dataclass(frozen=True, slots=True)
class ConsumptionTariff:
    """The chosen tariffs of one day."""

    energy: dict
    grid: dict
    levy: list[dict]
    vat_rate: float

    def price(self, moment: datetime) -> ConsumptionPrice:
        """The price at local ``moment``."""
        return ConsumptionPrice(
            energy_price(self.energy["prices"]["energy"], moment),
            energy_price(self.grid["prices"]["energy"], moment),
            energy_price(self.levy, moment) if self.levy else 0.0,
            self.vat_rate,
        )

    def high_tariff(self, moment: datetime) -> bool:
        """Whether the grid tariff is in its high tariff (HT) at local ``moment``.

        HT is any time the grid price is above the lowest price of that day.
        """
        entries = self.grid["prices"]["energy"]
        today = [float(e["price"]) for e in entries if _applies_on_day(e, moment)]
        return bool(today) and energy_price(entries, moment) > min(today)

    @property
    def names(self) -> dict[str, Any]:
        """The tariffs used, for the attributes."""
        return {
            "energy_tariff": self.energy["tariffName"],
            "grid_tariff": self.grid["tariffName"],
            "valid_until": min(self.energy["endDate"], self.grid["endDate"]),
        }


def consumption_tariff(
    tariffs: list[dict],
    energy: str,
    grid: str,
    municipality: str | None,
    vat_rate: float,
    day: date,
) -> ConsumptionTariff | None:
    """The chosen tariffs valid on ``day``, or None if one is missing."""
    e = find(tariffs, "electricity", energy, day)
    g = find(tariffs, "grid", grid, day)
    if e is None or g is None:
        return None
    levy = municipal_levy(tariffs, municipality, day) if municipality else []
    return ConsumptionTariff(e, g, levy, vat_rate)
