"""A small tariff file shaped like RTB's (SEC-Energy format)."""

from __future__ import annotations

ALL_MONTHS = [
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
]
WINTER = ["Jan", "Feb", "Mar", "Oct", "Nov", "Dec"]
SUMMER = ["Apr", "May", "Jun", "Jul", "Aug", "Sep"]
WEEK = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
PAGE_URL = "https://rtb-wildegg.ch/de/services/moerikenwildegg/elektrizitaet"
FILE_URL = "https://rtb-wildegg.ch/media/files/20261209_tariffs.json"


def energy(year: int, name: str, winter: float, summer: float) -> dict:
    return {
        "tariffName": name,
        "tariffType": "electricity",
        "startDate": f"{year}-01-01",
        "endDate": f"{year}-12-31",
        "prices": {
            "base": {"price": 0, "priceUnit": "CHF/M"},
            "energy": [
                {
                    "months": WINTER,
                    "weekdays": WEEK,
                    "from": "00:00",
                    "to": "23:59",
                    "price": winter,
                    "priceUnit": "CHF/kWh",
                },
                {
                    "months": SUMMER,
                    "weekdays": WEEK,
                    "from": "00:00",
                    "to": "23:59",
                    "price": summer,
                    "priceUnit": "CHF/kWh",
                },
            ],
        },
    }


def grid(year: int, name: str, high: float, low: float) -> dict:
    wd = ["Mo", "Tu", "We", "Th", "Fr"]

    def e(days, a, b, p):
        return {
            "months": ALL_MONTHS,
            "weekdays": days,
            "from": a,
            "to": b,
            "price": p,
            "priceUnit": "CHF/kWh",
        }

    return {
        "tariffName": name,
        "tariffType": "grid",
        "startDate": f"{year}-01-01",
        "endDate": f"{year}-12-31",
        "prices": {
            "base": {"price": 5, "priceUnit": "CHF/M"},
            "energy": [
                e(wd, "00:00", "07:00", low),
                e(wd, "07:00", "12:00", high),
                e(wd, "12:00", "16:00", low),
                e(wd, "16:00", "21:00", high),
                e(wd, "21:00", "23:59", low),
                e(["Su"], "00:00", "23:59", low),
                e(["Sa"], "00:00", "07:00", low),
                e(["Sa"], "07:00", "12:00", high),
                e(["Sa"], "12:00", "23:59", low),
            ],
        },
    }


def levy(year: int, name: str, voltage: str, price: float) -> dict:
    return {
        "tariffName": name,
        "tariffType": "regional_fees",
        "startDate": f"{year}-01-01",
        "endDate": f"{year}-12-31",
        "customerType": f"Alle {voltage}stromkunden in Niederlenz",
        "prices": {
            "municipalityTaxes": [
                {
                    "municipalityNumber": 4204,
                    "municipalityName": "Niederlenz",
                    "municipalityBase": {"price": 0, "priceUnit": "CHF/M"},
                    "municipalityEnergy": [
                        {
                            "from": "00:00",
                            "to": "00:00",
                            "price": price,
                            "priceUnit": "CHF/kWh",
                        }
                    ],
                }
            ]
        },
    }


# RTB's 2027 household prices (tariff sheet D 2027); 2026 as in its 2026 file.
TARIFFS = [
    energy(2026, "RTB.basisstrom", 0.1525, 0.1375),
    grid(2026, "RTB.netznutzung D", 0.119, 0.095),
    levy(2026, "Konzessionsabgabe Niederlenz", "Niederspannung", 0.005),
    energy(2027, "RTB.basisstrom (1)", 0.137, 0.122),
    grid(2027, "RTB.netznutzung D (1)", 0.1575, 0.1335),
    levy(2027, "Konzessionsabgabe Niederlenz (2)", "Mittelspannung", 0.009),
    levy(2027, "Konzessionsabgabe Niederlenz (1)", "Niederspannung", 0.005),
    energy(2027, "RTB.gewerbestrom (1)", 0.137, 0.122),
]

PAGE = (
    '<a href="/media/files/20250827_tariffs.json">2026</a>'
    f' <a href="{FILE_URL}">2027</a>'
)
