"""The "logical day" rules. Every date decision in the app goes through here.

The day ends at 3 AM Toronto time, not midnight: finishing the gym at
1 AM still counts for the day before.
"""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

TIMEZONE = ZoneInfo("America/Toronto")  # needs the tzdata package on Windows
DAY_ENDS_AT = timedelta(hours=3)

# Weekday codes in Monday-first order, matching date.weekday() (Mon = 0).
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def logical_today(now: datetime | None = None) -> date:
    """Today's date by the 3 AM rule: Toronto time minus 3 hours, then the date.

    `now` must be timezone-aware. Tests pass a fixed moment; the app leaves it
    out to use the current time.
    """
    if now is None:
        now = datetime.now(UTC)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware, e.g. datetime.now(UTC)")
    # Subtracting from a Toronto-local time works on the wall clock, which
    # is what "3 AM" means even on the nights the clocks change.
    return (now.astimezone(TIMEZONE) - DAY_ENDS_AT).date()


def weekday_code(d: date) -> str:
    """'mon' ... 'sun' for a date."""
    return WEEKDAYS[d.weekday()]


def parse_repeat_days(text: str) -> list[str]:
    """Turn user or AI input like ' Mon, tue ,MON' into ['mon', 'tue'].

    Lowercases, trims, removes duplicates and sorts Monday first. Raises
    ValueError with a message the AI can act on if the input is unusable.
    """
    codes = {part.strip().lower() for part in text.split(",") if part.strip()}
    if not codes:
        raise ValueError("repeat_days is empty; give days like 'mon,wed,fri'")
    unknown = sorted(codes - set(WEEKDAYS))
    if unknown:
        raise ValueError(
            f"unknown day(s) {', '.join(unknown)}; use {', '.join(WEEKDAYS)}"
        )
    return [d for d in WEEKDAYS if d in codes]
