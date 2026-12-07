"""A fixed clock for the guard rows that run through the API (#1118): bookings and finalizations read `at(...)` as now."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest


def at(text: str) -> datetime:
    """A moment from "2026-02-10" or "2026-02-10T23:30" (UTC); a day alone is noon."""
    text = text if "T" in text else text + "T12:00"
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


@pytest.fixture
def clock(monkeypatch):
    """The instant that bookings and finalizations read as now (UTC); returns the setter."""
    from app.services import payment_service, weg_settlement_service

    now = {"at": datetime.now(timezone.utc)}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now["at"]

    monkeypatch.setattr(payment_service, "datetime", Clock)
    monkeypatch.setattr(weg_settlement_service, "datetime", Clock)

    def set_clock(moment):
        now["at"] = moment

    return set_clock
