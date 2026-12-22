"""A notice checks source access before it hides credits outside the selected claims."""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.engine.unit_account import UnitCredit
from app.services.payment_service import PaymentService, PropertyCredits, UnitRepository

pytestmark = [pytest.mark.no_db, pytest.mark.asyncio]


@pytest.mark.parametrize("day", [date(2026, 3, 5), date(2027, 1, 5)])
async def test_unit_notice_refuses_an_unreadable_payer_even_without_a_displayed_claim(monkeypatch, day):
    unit = SimpleNamespace(id=uuid4(), property_id=uuid4())
    payment = SimpleNamespace(id=uuid4(), owner_profile_id=uuid4(), payment_type="HAUSGELD_VORSCHUSS",
                              value_date=day, period_year=None, period_month=None, reversed_by_id=None, reverses_id=None)
    basis = PropertyCredits({payment.id: payment}, {payment.id: (UnitCredit(unit.id, Decimal("50")),)}, [], {})
    session = AsyncMock()
    session.scalar.return_value = False
    service = PaymentService(session, uuid4(), uuid4())
    monkeypatch.setattr(UnitRepository, "get_by_id", AsyncMock(return_value=unit))
    monkeypatch.setattr(service, "_unit_report_scope", AsyncMock(return_value=None))
    monkeypatch.setattr(service, "_property_credits", AsyncMock(return_value=basis))
    with pytest.raises(HTTPException) as refusal:
        await service.unit_account(unit.id, None, date(2026, 3, 1), date(2026, 3, 31),
                                   as_of=date(2026, 4, 1), for_dunning=True)
    assert refusal.value.status_code == 404
    assert session.scalar.await_args.args[1]["profiles"] == [payment.owner_profile_id]
