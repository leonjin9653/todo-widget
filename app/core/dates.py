"""The "logical day" rules. Every date decision in the app goes through here.

The day ends at 3 AM local time, not midnight: finishing the gym at
1 AM still counts for the day before. "Local" is the TIMEZONE env var
(default America/Toronto), so each deployed copy can use its owner's zone.
"""

import os
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TIMEZONE = "America/Toronto"


def load_timezone(env=os.environ) -> ZoneInfo:
    """The configured time zone, from the TIMEZONE env var.

    Fails fast: an unknown name raises at startup, so the container exits
    and the logs say why, instead of every day being silently wrong.
    """
    name = env.get("TIMEZONE", "").strip() or DEFAULT_TIMEZONE
    try:
        return ZoneInfo(name)  # needs the tzdata package on Windows
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(
            f"TIMEZONE {name!r} isn't a known time zone; "
            "use an IANA name like America/Vancouver or Europe/London"
        ) from None


TIMEZONE = load_timezone()
DAY_ENDS_AT = timedelta(hours=3)

# Weekday codes in Monday-first order, matching date.weekday() (Mon = 0).
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def logical_today(now: datetime | None = None) -> date:
    """Today's date by the 3 AM rule: local time minus 3 hours, then the date.

    `now` must be timezone-aware. Tests pass a fixed moment; the app leaves it
    out to use the current time.
    """
    if now is None:
        now = datetime.now(UTC)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware, e.g. datetime.now(UTC)")
    # Subtracting from a local time works on the wall clock, which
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
