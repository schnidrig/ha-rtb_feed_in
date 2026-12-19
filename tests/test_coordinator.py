"""When prices are fetched."""

from datetime import date, datetime, time

from custom_components.rtb_feed_in.coordinator import day_slots, next_refresh

from .conftest import ZURICH


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2027, 1, day, hour, minute, tzinfo=ZURICH)


def test_before_publication_waits_for_17() -> None:
    """In the morning the next prices are due at 17:00."""
    assert next_refresh(at(5, 9), has_tomorrow=False).time() == time(17, 0, 30)


def test_after_publication_with_tomorrow_waits_a_day() -> None:
    """Once tomorrow is known, the next fetch is tomorrow at 17:00."""
    due = next_refresh(at(5, 17, 5), has_tomorrow=True)
    assert (due.day, due.time()) == (6, time(17, 0, 30))


def test_after_publication_without_tomorrow_retries() -> None:
    """Tomorrow missing after 17:00: retry soon."""
    assert next_refresh(at(5, 18), has_tomorrow=False) is None


def test_day_slots_follow_dst() -> None:
    """92, 96 and 100 slots."""
    assert len(day_slots(date(2027, 3, 28), ZURICH)) == 92
    assert len(day_slots(date(2027, 1, 5), ZURICH)) == 96
    assert len(day_slots(date(2027, 10, 31), ZURICH)) == 100
