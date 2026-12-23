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


SHAPES = ("annual", "twice", "quarterly-out", "monthly-out", "monthly", "five", "both")


def workload(years, shape, patch, *, count=60, competing=False):
    """One unnamed receipt per unit per month, with the specified outgoing payments."""
    w = Blocks()
    history, lines, units, planned, cells = [], [], [], [], []
    start, end = w.period(2026)
    for i in range(count):
        unit = UUID(int=i + 1)
        owner = UUID(int=i + 101)
        w.owner_ids["b"] = owner
        history.append(OwnerPeriodInput(unit, owner, date(2027 - years, 1, 1), None))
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
                )
                if m == 6 and shape == "twice":
                    extra = w.pay(50, unit, day=date(y, m, 6).isoformat())
                    w.reverse(extra, None)
                if (
                    (shape == "annual" and m == 12)
                    or (shape == "twice" and m in (6, 12))
                    or shape == "monthly"
                ):
                    w.pay(-10, unit, day=date(y, m, 20).isoformat())
                if shape in ("five", "both"):
                    for day in (10, 13, 16, 19, 22):
                        w.pay(-2, unit, day=date(y, m, day).isoformat())
                if shape in ("monthly-out", "both") or (
                    shape == "quarterly-out" and m % 3 == 0
                ):
                    day = 25 if shape == "both" else 20
                    w.pay(-10, unit, day=date(y, m, day).isoformat(), month=(y, m))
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
        return sum(map(len, blocks.parts.values()))

    return run


@pytest.mark.asyncio
@pytest.mark.parametrize("shape", SHAPES)
async def test_settlement_work_is_linear(shape, monkeypatch):
    from app.engine import unit_account as ua

    build, take = ua._placements, ua._take_money
    counts = {}

    def placements(*args):
        counts["build"] += 1
        advance = build(*args)

        def step(*args):
            counts["advance"] += 1
            return advance(*args)

        return step

    def money(*args):
        for item in take(*args):
            counts["take"] += 1
            yield item

    monkeypatch.setattr(ua, "_placements", placements)
    monkeypatch.setattr(ua, "_take_money", money)
    results = []
    for years in (10, 20):
        counts = dict(build=0, advance=0, take=0)
        parts = await workload(years, shape, monkeypatch, count=6)()
        assert counts["build"] == counts["advance"] == 6
        results.append((parts, counts["take"]))
    for short, long in zip(*results, strict=True):
        assert long <= 2.2 * short


@pytest.mark.asyncio
@pytest.mark.parametrize("shape", SHAPES[:-1])
async def test_block_cost(shape, monkeypatch):
    run = workload(10, shape, monkeypatch)
    gc.collect()
    before = process_time()
    await run()
    elapsed = process_time() - before
    gc.collect()
    tracemalloc.start()
    try:
        await run()
        peak = tracemalloc.get_traced_memory()[1] / 2**20
    finally:
        tracemalloc.stop()
    factor = 2 if shape == "five" else 1
    assert peak <= 64 * factor
    assert elapsed <= BUDGET * factor


@pytest.mark.asyncio
async def test_competing_plans_refuse_before_either_settlement(monkeypatch):
    from fastapi import HTTPException
    from app.services import payment_service
    from tests.settlement_reference import record_parts as reference

    for reader in (payment_service.record_parts, reference):
        monkeypatch.setattr(payment_service, "record_parts", reader)
        with pytest.raises(HTTPException) as error:
            await workload(2, "twice", monkeypatch, competing=True)()
        assert error.value.status_code == 422
        assert error.value.detail["code"] == "hausgeld_plan_ambiguous"


@pytest.mark.asyncio
async def test_record_payment_limit(monkeypatch):
    from app.engine import payment_blocks
    from fastapi import HTTPException

    assert payment_blocks.MAX_RECORD_PAYMENTS == 50_000
    run = workload(1, "annual", monkeypatch, count=1)
    monkeypatch.setattr(payment_blocks, "MAX_RECORD_PAYMENTS", 13)
    await run()
    monkeypatch.setattr(payment_blocks, "MAX_RECORD_PAYMENTS", 3)
    with pytest.raises(HTTPException) as error:
        await run()
    assert error.value.status_code == 422
    assert error.value.detail == {
        "code": "weg_payment_record_too_large",
        "message": "Für diese Liegenschaft sind 13 Eigentümerzahlungen gebucht. "
        "Die Zahlungsübersicht der Abrechnung wird für höchstens 50.000 Zahlungen berechnet. "
        "Bitte wenden Sie sich an den Betreiber dieser Verwalino-Installation.",
    }
