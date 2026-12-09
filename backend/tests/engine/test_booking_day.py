"""The booking calendar is German time: the booking date and booking year of an instant in Europe/Berlin (#749).

Every figure is written by hand from the calendar of Germany (CET = UTC+1 from the last Sunday of October,
CEST = UTC+2 from the last Sunday of March), never computed by the helper. The instant is always passed in.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from app.engine.booking_day import booking_date, booking_year

pytestmark = pytest.mark.no_db

UTC = timezone.utc


def utc(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=UTC)


class TestYearBoundary:
    """The statutory retention counts from the end of the booking year: the year turns at midnight in Germany."""

    def test_half_past_midnight_on_new_year_in_berlin_is_the_new_year(self):
        # 2027-01-01 00:30 Europe/Berlin (CET, +01:00) is 2026-12-31 23:30 UTC.
        moment = datetime.fromisoformat("2027-01-01T00:30:00+01:00")
        assert moment.astimezone(UTC) == utc(2026, 12, 31, 23, 30)
        assert booking_year(moment) == 2027
        assert booking_date(moment) == date(2027, 1, 1)
        assert booking_year(utc(2026, 12, 31, 23, 30)) == 2027
        assert booking_date(utc(2026, 12, 31, 23, 30)) == date(2027, 1, 1)

    def test_half_past_eleven_on_new_years_eve_in_berlin_is_still_the_old_year(self):
        # 2026-12-31 23:30 Europe/Berlin is 22:30 UTC.
        moment = datetime.fromisoformat("2026-12-31T23:30:00+01:00")
        assert moment.astimezone(UTC) == utc(2026, 12, 31, 22, 30)
        assert booking_year(moment) == 2026
        assert booking_date(moment) == date(2026, 12, 31)
        assert booking_year(utc(2026, 12, 31, 22, 30)) == 2026

    def test_the_last_and_the_first_second_of_the_year(self):
        assert booking_date(utc(2026, 12, 31, 22, 59, 59)) == date(2026, 12, 31)  # 23:59:59 in Berlin
        assert booking_date(utc(2026, 12, 31, 23, 0, 0)) == date(2027, 1, 1)  # 00:00:00 in Berlin
        assert booking_year(utc(2026, 12, 31, 22, 59, 59)) == 2026
        assert booking_year(utc(2026, 12, 31, 23, 0, 0)) == 2027

    def test_new_year_in_a_leap_year_and_the_first_of_march(self):
        assert booking_date(utc(2028, 2, 28, 23, 0)) == date(2028, 2, 29)  # 2028-02-29 00:00 in Berlin
        assert booking_date(utc(2028, 2, 29, 23, 0)) == date(2028, 3, 1)


class TestDaylightSavingEdges:
    """The day lasts 23 hours on the last Sunday of March and 25 hours on the last Sunday of October."""

    @pytest.mark.parametrize(
        ("instant", "expected"),
        [
            # 2027-03-28: CET (+1) turns into CEST (+2) at 01:00 UTC. Its day runs 2027-03-27 23:00 UTC .. 03-28 22:00 UTC.
            pytest.param(utc(2027, 3, 27, 22, 59, 59), date(2027, 3, 27), id="march-last-second-before-the-sunday"),
            pytest.param(utc(2027, 3, 27, 23, 0, 0), date(2027, 3, 28), id="march-first-second-of-the-sunday"),
            pytest.param(utc(2027, 3, 28, 0, 59, 59), date(2027, 3, 28), id="march-before-the-switch"),
            pytest.param(utc(2027, 3, 28, 1, 0, 0), date(2027, 3, 28), id="march-after-the-switch"),
            pytest.param(utc(2027, 3, 28, 21, 59, 59), date(2027, 3, 28), id="march-last-second-of-the-sunday"),
            pytest.param(utc(2027, 3, 28, 22, 0, 0), date(2027, 3, 29), id="march-first-second-of-the-monday"),
            # 2026-10-25: CEST (+2) turns into CET (+1) at 01:00 UTC. Its day runs 2026-10-24 22:00 UTC .. 10-25 23:00 UTC.
            pytest.param(utc(2026, 10, 24, 21, 59, 59), date(2026, 10, 24), id="october-last-second-before-the-sunday"),
            pytest.param(utc(2026, 10, 24, 22, 0, 0), date(2026, 10, 25), id="october-first-second-of-the-sunday"),
            pytest.param(utc(2026, 10, 25, 0, 59, 59), date(2026, 10, 25), id="october-before-the-switch"),
            pytest.param(utc(2026, 10, 25, 1, 0, 0), date(2026, 10, 25), id="october-after-the-switch"),
            pytest.param(utc(2026, 10, 25, 22, 59, 59), date(2026, 10, 25), id="october-last-second-of-the-sunday"),
            pytest.param(utc(2026, 10, 25, 23, 0, 0), date(2026, 10, 26), id="october-first-second-of-the-monday"),
        ],
    )
    def test_the_date_at_the_edges_of_the_switch_days(self, instant, expected):
        assert booking_date(instant) == expected
        assert booking_year(instant) == expected.year

    def test_the_sunday_of_the_switch_has_23_and_25_hours(self):
        march_start, march_end = utc(2027, 3, 27, 23, 0), utc(2027, 3, 28, 22, 0)
        october_start, october_end = utc(2026, 10, 24, 22, 0), utc(2026, 10, 25, 23, 0)
        assert (march_end - march_start, october_end - october_start) == (timedelta(hours=23), timedelta(hours=25))
        for start, end in ((march_start, march_end), (october_start, october_end)):
            first = booking_date(start)
            assert booking_date(end - timedelta(seconds=1)) == first
            assert booking_date(end) == first + timedelta(days=1)


class TestInstantIsExplicit:
    def test_a_moment_with_another_offset_is_read_as_the_instant_it_is(self):
        # 2026-07-01 02:00 at +05:00 is 2026-06-30 21:00 UTC and 23:00 CEST on 30 June in Berlin.
        assert booking_date(datetime.fromisoformat("2026-07-01T02:00:00+05:00")) == date(2026, 6, 30)

    def test_a_time_without_a_zone_is_refused_instead_of_read_as_some_zone(self):
        with pytest.raises(ValueError, match="time zone"):
            booking_date(datetime(2026, 12, 31, 23, 30))
        with pytest.raises(ValueError, match="time zone"):
            booking_year(datetime(2026, 12, 31, 23, 30))
