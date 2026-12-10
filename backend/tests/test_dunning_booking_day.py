"""A dunning notice made without a reference date is dated on the German day (#749).

The reference date of a notice is its issue date, the day its overdue items are judged on, and the year its retention counts
from (a notice is retained to the end of its issue year plus eight years). It defaults to "today". The owner decided on
2026-12-01 that the booking calendar is German time, so a notice made at 23:30 UTC on 31.12.2026, which is 00:30 on
01.01.2027 in Berlin, is dated 2027-01-01, and the year the engine reads for an item without a year is 2027 too.

The clock is the `datetime` the service reads, set to one instant (the same stand-in as the other clock tests).
"""
from datetime import date, datetime as real_datetime, timezone
from decimal import Decimal

import pytest

from app.engine.dunning import OverdueItem
from tests.test_dunning_unit import cut_world
from tests.test_m7_dunning import isolated_batch_seed as isolated_batch_seed, m7_seed as m7_seed
from tests.test_ownership_change import ownership_client, ownership_world as ownership_world
from tests.test_rent_changes import rent_db as rent_db, rent_world as rent_world

LATE = "2026-12-31T23:30:00+00:00"  # 01.01.2027 00:30 in Berlin
EARLY = "2026-12-31T22:30:00+00:00"  # 23:30 on 31.12.2026 in Berlin


@pytest.fixture
def dunning_clock(monkeypatch):
    """Set the instant the dunning service reads as "now" and record the year it hands to the engine for undated items."""
    from app.services import dunning_service

    now = {"at": real_datetime.now(timezone.utc)}

    class Clock(real_datetime):
        @classmethod
        def now(cls, tz=None):
            return now["at"]

    years = []
    find_overdue_items = dunning_service.find_overdue_items

    def record_year(items, reference_date, *args, **kwargs):
        years.append(kwargs["current_year"])
        return find_overdue_items(items, reference_date, *args, **kwargs)

    monkeypatch.setattr(dunning_service, "datetime", Clock)
    monkeypatch.setattr(dunning_service, "find_overdue_items", record_year)

    def set_clock(iso: str) -> list[int]:
        now["at"] = real_datetime.fromisoformat(iso)
        years.clear()
        return years

    return set_clock


@pytest.mark.asyncio
@pytest.mark.parametrize("instant,issued,year", [(LATE, "2027-01-01", 2027), (EARLY, "2026-12-31", 2026)])
async def test_a_tenant_notice_without_a_reference_date_is_dated_on_the_german_day(isolated_batch_seed, dunning_clock, instant,
                                                                                    issued, year):
    """The lease of the M7 seed starts 2025-01-01 and nothing is paid for 2026, so a notice for 2026 has overdue items on
    both days; what differs is the day it is made on: 2027-01-01 at 23:30 UTC, 2026-12-31 an hour earlier."""
    api, seed = isolated_batch_seed
    years = dunning_clock(instant)
    response = await api.post("/api/dunning/tenant", json={
        "tenant_profile_id": str(seed["tenant_m7"]), "lease_agreement_id": str(seed["lease_m7"]),
        "period_start": "2026-01-01", "period_end": "2026-12-31"})
    assert response.status_code == 201, response.text
    assert response.json()["issue_date"] == issued
    assert set(years) == {year}


@pytest.mark.asyncio
@pytest.mark.parametrize("instant,issued,year", [(LATE, "2027-01-01", 2027), (EARLY, "2026-12-31", 2026)])
async def test_a_unit_notice_without_a_reference_date_is_dated_on_the_german_day(ownership_world, dunning_clock, instant,
                                                                                 issued, year):
    w = ownership_world
    async with ownership_client(w) as api:
        ids = await cut_world(api, w)
        years = dunning_clock(instant)
        response = await api.post("/api/dunning/owner", json={
            "unit_id": ids["units"]["2"], "economic_plan_id": ids["plan"],
            "period_start": "2026-01-01", "period_end": "2026-12-31"})
        assert response.status_code == 201, response.text
        assert response.json()["issue_date"] == issued
        assert set(years) == {year}


@pytest.mark.no_db
@pytest.mark.parametrize("instant,year", [(LATE, 2027), (EARLY, 2026)])
def test_the_due_day_of_an_item_without_a_year_is_read_in_the_german_year(dunning_clock, instant, year):
    """By hand: an item that has neither a due date nor a year is due on the first of its month (January without a month)
    of the current German year."""
    from app.services.dunning_service import DunningService

    dunning_clock(instant)
    item = OverdueItem(period_year=0, period_month=None, payment_type="KALTMIETE", soll=Decimal("10.00"),
                       ist=Decimal("0.00"), open_amount=Decimal("10.00"))
    assert DunningService._due_day(item) == date(year, 1, 1)
