from datetime import UTC, date, datetime

import pytest

from app.core.dates import TIMEZONE, load_timezone, logical_today, parse_repeat_days, weekday_code


def toronto(y, m, d, hh, mm=0):
    """A moment on Toronto's wall clock."""
    return datetime(y, m, d, hh, mm, tzinfo=TIMEZONE)


@pytest.mark.parametrize(
    "moment, expected",
    [
        (toronto(2026, 12, 21, 2, 59), date(2026, 12, 20)),  # before 3 AM: still yesterday
        (toronto(2026, 12, 21, 3, 0), date(2026, 12, 21)),   # 3 AM: new day starts
        (toronto(2026, 12, 21, 23, 0), date(2026, 12, 21)),  # late evening: same day
        (toronto(2026, 12, 21, 0, 30), date(2026, 12, 20)),  # just after midnight
        (toronto(2027, 1, 1, 1, 0), date(2026, 12, 31)),     # New Year's: still Dec 31
    ],
)
def test_logical_today_3am_cutoff(moment, expected):
    assert logical_today(moment) == expected


def test_utc_input_is_converted_to_toronto():
    # 04:00 UTC on Dec 22 is 23:00 on Dec 21 in Toronto (UTC-5 in winter).
    assert logical_today(datetime(2026, 12, 22, 4, 0, tzinfo=UTC)) == date(2026, 12, 21)
    # 08:30 UTC is 3:30 AM Toronto: the new day has started.
    assert logical_today(datetime(2026, 12, 22, 8, 30, tzinfo=UTC)) == date(2026, 12, 22)


def test_dst_spring_forward():
    # Mar 8, 2026: clocks jump from 2:00 to 3:00 AM.
    # 06:59 UTC = 1:59 AM EST -> still Mar 7. 07:00 UTC = 3:00 AM EDT -> Mar 8.
    assert logical_today(datetime(2026, 3, 8, 6, 59, tzinfo=UTC)) == date(2026, 3, 7)
    assert logical_today(datetime(2026, 3, 8, 7, 0, tzinfo=UTC)) == date(2026, 3, 8)


def test_dst_fall_back():
    # Nov 1, 2026: clocks fall back from 2:00 to 1:00 AM, so 1-2 AM happens twice.
    # 05:30 UTC = 1:30 AM EDT, 06:30 UTC = 1:30 AM EST: both still Oct 31.
    assert logical_today(datetime(2026, 11, 1, 5, 30, tzinfo=UTC)) == date(2026, 10, 31)
    assert logical_today(datetime(2026, 11, 1, 6, 30, tzinfo=UTC)) == date(2026, 10, 31)
    # 08:00 UTC = 3:00 AM EST -> Nov 1.
    assert logical_today(datetime(2026, 11, 1, 8, 0, tzinfo=UTC)) == date(2026, 11, 1)


def test_naive_datetime_is_rejected():
    with pytest.raises(ValueError, match="timezone-aware"):
        logical_today(datetime(2026, 12, 21, 12, 0))


def test_default_is_now():
    assert isinstance(logical_today(), date)


def test_weekday_code_all_days():
    # Dec 21, 2026 is a Monday.
    codes = [weekday_code(date(2026, 12, 21 + i)) for i in range(7)]
    assert codes == ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("mon,tue,wed,thu,fri", ["mon", "tue", "wed", "thu", "fri"]),
        (" Mon, tue ,MON", ["mon", "tue"]),      # messy: spaces, case, duplicate
        ("sun,mon", ["mon", "sun"]),             # sorted Monday first
        ("fri,", ["fri"]),                       # trailing comma ignored
    ],
)
def test_parse_repeat_days_valid(text, expected):
    assert parse_repeat_days(text) == expected


@pytest.mark.parametrize(
    "text, message",
    [
        ("", "empty"),
        (" , ", "empty"),
        ("mon,funday", "unknown day"),
        ("monday", "unknown day"),
    ],
)
def test_parse_repeat_days_invalid(text, message):
    with pytest.raises(ValueError, match=message):
        parse_repeat_days(text)


def test_timezone_defaults_to_toronto():
    assert load_timezone({}).key == "America/Toronto"
    assert load_timezone({"TIMEZONE": "  "}).key == "America/Toronto"


def test_timezone_can_be_overridden():
    assert load_timezone({"TIMEZONE": " Europe/London "}).key == "Europe/London"


def test_unknown_timezone_fails_fast():
    for bad in ("Mars/Base", "../etc/passwd"):
        with pytest.raises(ValueError, match="isn't a known time zone"):
            load_timezone({"TIMEZONE": bad})
