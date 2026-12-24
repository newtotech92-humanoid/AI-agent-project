"""ISO week helpers. Weeks are evaluated in IST (Asia/Kolkata) by default."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

DEFAULT_TZ = "Asia/Kolkata"

_WEEK_RE = re.compile(r"^(\d{4})-W(\d{2})$")


def parse_week(week: str) -> tuple[int, int]:
    """Parse 'YYYY-Www' into (year, week). Raises ValueError for invalid weeks."""
    m = _WEEK_RE.match(week)
    if not m:
        raise ValueError(f"invalid ISO week '{week}', expected format YYYY-Www (e.g. 2026-W51)")
    year, wk = int(m.group(1)), int(m.group(2))
    try:
        date.fromisocalendar(year, wk, 1)
    except ValueError as e:
        raise ValueError(f"invalid ISO week '{week}': {e}") from e
    return year, wk


def today_in(tz: str = DEFAULT_TZ) -> date:
    return datetime.now(ZoneInfo(tz)).date()


def week_of(d: date) -> str:
    year, wk, _ = d.isocalendar()
    return f"{year}-W{wk:02d}"


def current_week(today: date | None = None, tz: str = DEFAULT_TZ) -> str:
    return week_of(today or today_in(tz))


def previous_week(today: date | None = None, tz: str = DEFAULT_TZ) -> str:
    """The last complete ISO week (what the Monday scheduled run reports on)."""
    return week_of((today or today_in(tz)) - timedelta(days=7))


def week_range(week: str) -> tuple[date, date]:
    """Return (Monday, Sunday) for an ISO week."""
    year, wk = parse_week(week)
    start = date.fromisocalendar(year, wk, 1)
    return start, start + timedelta(days=6)


def review_window(week: str, weeks: int) -> tuple[date, date]:
    """Return the inclusive review window: `weeks` full ISO weeks ending with `week`."""
    _, end = week_range(week)
    return end - timedelta(days=7 * weeks - 1), end
