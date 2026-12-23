"""One property, one CPU, no database or fixture construction in the timed region."""

import gc
import os
import tracemalloc
from datetime import date
from decimal import Decimal as D
from time import process_time
from types import SimpleNamespace as Row
from uuid import UUID

import pytest

from app.engine.mietkonto import OwnerAdvanceChargeInput
from app.services import weg_settlement_service
from app.services.payment_service import (
    PaymentService,
    SettlementRunRepository,
    SpecialLevyService,
    dated_plan_soll,
)
from app.engine.payment_record import build_payment_record
from app.engine.types import OwnerPeriodInput
from app.services.reserve_ledger_service import ReserveLedgerService
from tests.weg_block_rows import Blocks, NEW

pytestmark = pytest.mark.no_db
# Allow slower shared CI workers four times the one-CPU local budget.
BUDGET = 2 * (4 if os.getenv("CI") else 1)


def workload(years, named, refunds, patch, *, competing=False):
    """Refund counts are per unit and year. -1 means one in the last year only."""
    w = Blocks()
    history, lines, units, planned, cells = [], [], [], [], []
    start, end = w.period(2026)
    for i in range(60):
        unit = UUID(int=i + 1)
        owner = UUID(int=i + 101)
        w.owner_ids["b"] = owner
        history.append(OwnerPeriodInput(unit, owner, date(2017, 1, 1), None))
        cells.append(
            dict(
                unit_id=str(unit),
                owner_profile_id=str(owner),
                annual_advance="600",
                amount="120",
            )
        )
        units.append(Row(id=unit, mea=D(1)))
        lines.append(OwnerAdvanceChargeInput(owner, unit, D(600)))
        for y in range(2027 - years, 2027):
            for m in range(1, 13):
                due = date(y, m, 1)
                if y == 2026:
                    planned.append(
                        dict(unit_id=str(unit), date=due.isoformat(), amount="10")
                    )
                w.pay(
                    50,
                    unit,
                    day=date(y, m, 5).isoformat(),
                    month=(y, m) if named else None,
                )
                if m == 6 and refunds == 2:
                    extra = w.pay(50, unit, day=date(y, m, 6).isoformat())
                    w.reverse(extra, None)
                if (m == 12 and (refunds > 0 or refunds == -1 and y == 2026)) or (
                    m == 6 and refunds == 2
                ):
                    w.pay(-10, unit, day=date(y, m, 20).isoformat())
    payments = list(w.rows.values())
    plans = [
        Row(
            id=y,
            property_id=UUID(int=500),
            monthly_due_day=1,
            status="finalized",
            superseded_by_id=None,
            period_start=date(y, 1, 1),
            period_end=date(y, 12, 31),
            snapshot_payload={"result": {"owners": cells}},
        )
        for y in range(2027 - years, 2027)
    ]

    if competing:
        plans.insert(0, Row(**{**vars(plans[0]), "id": 0}))

    def returns(value):
        async def read(*args):
            return value

        return read

    patch.setattr(weg_settlement_service, "ENGINE_VERSION", NEW)
    patch.setattr(SettlementRunRepository, "ownership_for_property", returns(history))
    patch.setattr(SettlementRunRepository, "units_for_property", returns(units))
    patch.setattr(SpecialLevyService, "property_allocations", returns([]))
    session = Row(scalars=returns(Row(all=lambda: [u.id for u in units])))
    plan = plans[-1]

    async def run():
        ledger = ReserveLedgerService(session, UUID(int=600), UUID(int=700))
        ledger.repo = Row(cash_plans=returns(plans), plan_cells=returns(cells))
        service = PaymentService(session, ledger.org_id, ledger.user_id)
        service._plans = Row(list_by_property=returns(plans))
        service._repo = Row(list_owner_payments_for_property=returns(payments))
        service._owner_plan_inputs = returns((lines, history, Row(federal_state=None)))
        lam, blocks = await ledger.record_amounts(
            service,
            plan,
            None,
            plan,
            rows=planned,
            payments=payments,
            assignments={},
            history=[],
        )
        assert len(blocks.reserve_parts) == len(payments)
        shares = await service.owner_plan_charge_totals(plan, start, end)
        record = build_payment_record(
            payments,
            start,
            end,
            engine=NEW,
            blocks=blocks,
            lam=lam,
            plan_soll=dated_plan_soll(shares),
        )
        assert record.entries

    return run


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "named,refunds",
    [(False, 0), (True, -1), (False, -1), (True, 1), (False, 1), (False, 2)],
)
async def test_block_cost(named, refunds, monkeypatch):
    times = []
    for years in (5, 10):
        run = workload(years, named, refunds, monkeypatch)
        gc.collect()
        before = process_time()
        await run()
        times.append(process_time() - before)
    gc.collect()
    tracemalloc.start()
    try:
        await run()
        peak = tracemalloc.get_traced_memory()[1] / 2**20
    finally:
        tracemalloc.stop()
    print(named, refunds, times, peak, flush=True)
    assert peak <= 64
    assert times[1] <= min(BUDGET, 4 * times[0] + 0.1)


@pytest.mark.asyncio
async def test_competing_plans_refuse_before_either_settlement(monkeypatch):
    from fastapi import HTTPException
    from app.services import payment_service
    from tests.settlement_reference import record_parts as reference

    for reader in (payment_service.record_parts, reference):
        monkeypatch.setattr(payment_service, "record_parts", reader)
        with pytest.raises(HTTPException) as error:
            await workload(2, False, 2, monkeypatch, competing=True)()
        assert error.value.status_code == 422
        assert error.value.detail["code"] == "hausgeld_plan_ambiguous"
