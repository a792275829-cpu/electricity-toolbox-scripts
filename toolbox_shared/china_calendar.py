"""Official holiday periods and adjusted workdays published by the State Council."""

import json
from datetime import date, timedelta
from pathlib import Path

_DATA = json.loads(Path(__file__).with_name("data").joinpath("china_holidays.json").read_text(encoding="utf-8"))
CALENDAR_SOURCES = {int(year): entry["source"] for year, entry in _DATA.items()}
HOLIDAY_PERIODS = tuple(
    (kind, date.fromisoformat(start), date.fromisoformat(end))
    for entry in _DATA.values()
    for kind, start, end in entry["holidays"]
)
_HOLIDAYS = frozenset(
    start + timedelta(days=offset)
    for _, start, end in HOLIDAY_PERIODS
    for offset in range((end - start).days + 1)
)
ADJUSTED_WORKDAYS = frozenset(
    date.fromisoformat(day)
    for entry in _DATA.values()
    for day in entry["adjusted_workdays"]
)


def is_adjusted_workday(day: date) -> bool:
    return day in ADJUSTED_WORKDAYS


def is_workday(day: date) -> bool:
    """Use weekdays as the fallback outside the published calendar."""
    return is_adjusted_workday(day) or (day.weekday() < 5 and day not in _HOLIDAYS)


def date_status(day: date) -> str | None:
    if is_adjusted_workday(day):
        return "调休工作日（补班）"
    if day in _HOLIDAYS:
        return "节假日"
    if day.year not in CALENDAR_SOURCES:
        return None
    return "工作日" if is_workday(day) else "周末休息日"
