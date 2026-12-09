"""The booking calendar: the booking date and the booking year of an instant, in German time (#749).

The owner decided on 2026-12-01 (#749) that German time decides the calendar day of a booking. The statutory
retention counts from the end of the booking year in Germany, so a booking in the first hour of 1 January (German
time, which is still 31 December in UTC) belongs to the new year and is retained one year longer than the UTC date
would say. One function pair gives that day and that year; every date default, every retention anchor and the
day on which the erasure run compares a retention end read it, and nothing derives a booking year from a UTC date.
`backend/tests/test_booking_day_guard.py` fails for a day or year read from the UTC or the server clock.

The instant is passed in (pure, no implicit clock): a caller that needs "today" passes the instant it already read,
`booking_date(datetime.now(timezone.utc))`, and a test passes the instant it wants.
"""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

BERLIN = ZoneInfo("Europe/Berlin")


def booking_date(at: datetime) -> date:
    """The calendar day of the instant `at` in Europe/Berlin (CET, UTC+1; CEST, UTC+2 in summer time).

    `at` carries its time zone; a time without one is refused, because reading it as some zone would move the booking
    year of a booking in the first or last hour of the year.
    """
    if at.tzinfo is None:
        raise ValueError("The instant needs a time zone: the booking date is its calendar day in Europe/Berlin")
    return at.astimezone(BERLIN).date()


def booking_year(at: datetime) -> int:
    """The calendar year of the instant `at` in Europe/Berlin: the year a booking belongs to."""
    return booking_date(at).year
