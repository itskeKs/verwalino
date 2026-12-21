"""The deadline monitor counts the items a notice demands, also for money booked without a year (#1187).

A refund or payout without a period is due on its value date (owner decision of 2026-12-19), one item per value date, as in the
dunning notice. The monitor reads the same statement and the same engine rule (`find_overdue_items`), so both count the same items
overdue. A booking with neither a year nor a value date has no due date: the notice is refused for it with
`dunning_value_date_missing`, the monitor counts it (a reminder that misses nothing) and never answers 409 for the whole
organization because of one booking. Every figure is written by hand: a position is overdue the day after its due date.

The statements are the engine's, the service's reads of them are replaced (the same stand-in as `test_m9_fristen.py`).
"""
from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.engine.dunning import UnknownDueDate, dunning_account, find_overdue_items, select_dunning_period
from app.engine.mietkonto import ExpectedCharge, OpenItem, PaymentInput, account_statement
from app.engine.types import OwnerPeriodInput
from app.engine.unit_account import UnitCredit, UnitItem, unit_account
from app.services.fristen_service import FristenService
from app.services.payment_service import PaymentService, PropertyCredits

pytestmark = [pytest.mark.no_db, pytest.mark.asyncio]

D = Decimal
HAUSGELD = "HAUSGELD_VORSCHUSS"
OWNER = uuid.UUID(int=1187)


def hausgeld():
    """The Hausgeld of March 2026: 400.00, due on the 3rd."""
    return ExpectedCharge(2026, 3, HAUSGELD, D("400.00"), owner_profile_id=OWNER, due_date=date(2026, 3, 3))


def refund(amount, on):
    """A refund without a year or a month, as `unit_account` reads it."""
    return PaymentInput(payment_id=None, payment_type=HAUSGELD, direction="OUT", amount=D(amount),
                        period_year=None, period_month=None, owner_profile_id=OWNER, value_date=on)


def owner_service(monkeypatch, statement):
    """A service whose one finalized plan covers March 2026 and whose one unit has `statement` as its account."""
    org, unit, prop, plan_id = [uuid.uuid4() for _ in range(4)]
    plan = SimpleNamespace(id=plan_id, property_id=prop, period_start=date(2026, 3, 1), period_end=date(2026, 3, 31),
                           status="finalized")
    service = FristenService(None, org)
    service._repo = SimpleNamespace(finalized_plans=AsyncMock(return_value=[plan]))
    monkeypatch.setattr(PaymentService, "plan_unit_ids", AsyncMock(return_value=[unit]))
    account = SimpleNamespace(items=[UnitItem(item, frozenset({OWNER})) for item in statement.open_items])
    monkeypatch.setattr(PaymentService, "unit_account", AsyncMock(return_value=account))
    return service


@pytest.mark.parametrize("cutoff,expected", [
    (date(2026, 3, 3), 0),   # nothing is overdue on its due day
    (date(2026, 3, 4), 1),   # the Hausgeld, due on the 3rd
    (date(2026, 3, 10), 1),  # the refund is due on 10.03.: overdue from the 11th
    (date(2026, 3, 11), 2),
    (date(2026, 3, 16), 2),
    (date(2026, 3, 17), 3),  # a second refund, valued 16.03., is an item of its own
])
async def test_the_owner_count_is_one_per_value_date_of_a_refund_without_a_year(monkeypatch, cutoff, expected):
    statement = account_statement([hausgeld()], [refund("50.00", date(2026, 3, 10)), refund("30.00", date(2026, 3, 16))],
                                  as_of=cutoff)
    service = owner_service(monkeypatch, statement)
    assert await service._owner_overdue_count(cutoff) == expected
    # The notice demands the same items: the monitor and the letter are one rule.
    assert len(find_overdue_items(statement.open_items, cutoff, grace_days=0)) == expected


async def test_a_refund_that_was_paid_back_is_not_counted_though_the_position_keeps_its_item(monkeypatch):
    """The refund of 10.03. (50.00) was paid back on 12.03.: the position lists its item with 0.00 open (an issued draft finds it
    again), and the monitor counts what is owed, so only the Hausgeld, due on the 3rd. A second, unpaid refund counts."""
    payback = PaymentInput(payment_id=None, payment_type=HAUSGELD, direction="IN", amount=D("50.00"), period_year=None,
                           period_month=None, owner_profile_id=OWNER, value_date=date(2026, 3, 12))
    cutoff = date(2026, 3, 20)
    for payments, expected in (([refund("50.00", date(2026, 3, 10)), payback], 1),
                               ([refund("50.00", date(2026, 3, 10)), payback, refund("30.00", date(2026, 3, 15))], 2)):
        statement = account_statement([hausgeld()], payments, as_of=cutoff)
        assert await owner_service(monkeypatch, statement)._owner_overdue_count(cutoff) == expected
        assert len(find_overdue_items(statement.open_items, cutoff, grace_days=0)) == expected


async def test_a_booking_without_a_year_and_without_a_value_date_is_counted_and_never_a_409(monkeypatch):
    """No due date to read: the notice refuses it (`dunning_value_date_missing`), the monitor counts it and the Hausgeld next to
    it. The answer is 2, not an HTTP error for the organization."""
    undated = OpenItem(period_year=None, period_month=None, payment_type=HAUSGELD, soll=D("0.00"), ist=D("-50.00"),
                       open_amount=D("50.00"))
    paid_late = account_statement([hausgeld()], [], as_of=date(2026, 3, 20))
    statement = SimpleNamespace(open_items=[*paid_late.open_items, undated])
    with pytest.raises(UnknownDueDate):
        find_overdue_items(statement.open_items, date(2026, 3, 20), grace_days=0)
    service = owner_service(monkeypatch, statement)
    assert await service._owner_overdue_count(date(2026, 3, 20)) == 2


async def test_the_tenant_count_is_one_per_value_date_of_a_refund_without_a_year():
    """A lease of 500.00 a month from March 2026 (due on the 3rd) and two refunds without a year: 50.00 valued 10.03. and
    30.00 valued 16.03. As of 20.03.: the rent and both refunds are overdue, 3 items."""
    start, end = date(2026, 3, 1), date(2026, 3, 31)
    lease = SimpleNamespace(id=uuid.uuid4(), valid_from=start, valid_to=None)
    rent = ExpectedCharge(2026, 3, "KALTMIETE", D("500.00"), due_date=date(2026, 3, 3))
    payments = [PaymentInput(payment_id=None, payment_type="KALTMIETE", direction="OUT", amount=D(amount), period_year=None,
                             period_month=None, value_date=on)
                for amount, on in (("50.00", date(2026, 3, 10)), ("30.00", date(2026, 3, 16)))]
    statement = account_statement([rent], payments, as_of=date(2026, 3, 20), set_off_surplus=True, period=(start, end))
    service = FristenService(None, uuid.uuid4())
    service._repo = SimpleNamespace(all_leases=AsyncMock(return_value=[lease]))
    service._payments = SimpleNamespace(tenant_statement_in_current_scope=AsyncMock(return_value=statement))
    assert await service._overdue_count(date(2026, 3, 20)) == 3
    assert len(find_overdue_items(statement.open_items, date(2026, 3, 20), grace_days=0)) == 3


@pytest.mark.parametrize("paid,same_owner,expected", [("50", True, 0), ("20", True, 1), ("50", False, 1)])
async def test_the_monitor_settles_yearless_hausgeld_across_plans_only_for_the_same_debtors(monkeypatch, paid, same_owner, expected):
    unit, prop = uuid.uuid4(), uuid.uuid4()
    cutoff = date(2027, 1, 10)
    plans = [SimpleNamespace(id=uuid.uuid4(), property_id=prop, period_start=date(year, 1, 1), period_end=date(year, 12, 31))
             for year in (2026, 2027)]
    service = FristenService(None, uuid.uuid4())
    service._repo = SimpleNamespace(finalized_plans=AsyncMock(return_value=plans))
    monkeypatch.setattr(PaymentService, "plan_unit_ids", AsyncMock(return_value=[unit]))
    payer = OWNER if same_owner else uuid.uuid4()
    holdings = [OwnerPeriodInput(unit, OWNER, date(2026, 1, 1), date(2026, 12, 31)),
                OwnerPeriodInput(unit, payer, date(2027, 1, 1), None)]
    payments = [refund("50", date(2026, 12, 20)),
                replace(refund(paid, date(2027, 1, 5)), direction="IN", owner_profile_id=payer)]
    accounts = [unit_account([], payments, holdings, as_of=cutoff, period=(plan.period_start, min(cutoff, plan.period_end)),
                             for_dunning=True) for plan in plans]
    monkeypatch.setattr(PaymentService, "unit_account", AsyncMock(side_effect=accounts))
    assert await service._owner_overdue_count(cutoff) == expected


async def test_the_monitor_selects_an_ended_leases_claim_when_its_due_date_is_after_the_lease_end():
    start, end, cutoff = date(2026, 1, 1), date(2026, 1, 2), date(2026, 1, 7)
    lease = SimpleNamespace(id=uuid.uuid4(), valid_from=start, valid_to=end)
    # The lease's one day of January costs 22.58, and the third working day is January 6.
    rent = ExpectedCharge(2026, 1, 'KALTMIETE', D('22.58'), due_date=date(2026, 1, 6))

    async def ledger(_lease, first, last, *, as_of, for_dunning):
        assert for_dunning
        return select_dunning_period(dunning_account([rent], [], as_of=as_of, set_off_surplus=True), (first, last))

    service = FristenService(None, uuid.uuid4())
    service._repo = SimpleNamespace(all_leases=AsyncMock(return_value=[lease]))
    service._payments = SimpleNamespace(tenant_statement_in_current_scope=ledger)
    assert await service._overdue_count(cutoff) == 1


@pytest.mark.parametrize('has_plan', [True, False])
async def test_the_monitor_counts_levy_refunds_before_and_after_the_first_levy_only_once(monkeypatch, has_plan):
    unit, prop = uuid.uuid4(), uuid.uuid4()
    start, end, due = date(2026, 1, 1), date(2026, 12, 31), date(2026, 3, 15)
    plan = SimpleNamespace(id=uuid.uuid4(), property_id=prop, period_start=start, period_end=end)
    sphere = SimpleNamespace(id=uuid.uuid4(), property_id=prop, valid_from=start, valid_to=end)
    service = FristenService(None, uuid.uuid4())
    service._repo = SimpleNamespace(finalized_plans=AsyncMock(return_value=[plan] if has_plan else []),
                                    levy_unit_starts=AsyncMock(return_value={unit: due}))
    monkeypatch.setattr(PaymentService, 'plan_unit_ids', AsyncMock(return_value=[unit]))
    holdings = [OwnerPeriodInput(unit, OWNER, start, None)]
    charges = [ExpectedCharge(2026, 3, 'SONDERZAHLUNG', D('100.00'), due_date=due)]
    refunds = [replace(refund('50', day), payment_type='SONDERZAHLUNG')
               for day in (date(2026, 2, 10), date(2026, 4, 10))]

    async def account(_service, _unit, _plan, first, last, _scope, *, as_of, for_dunning):
        return unit_account(charges, refunds, holdings, as_of=as_of, period=(first, last), for_dunning=for_dunning)

    monkeypatch.setattr(PaymentService, 'unit_account', account)
    assert await service._owner_overdue_count(end, sphere) == 3


@pytest.mark.parametrize('cutoff', [date(2026, 6, 18), date(2026, 6, 22)])
async def test_a_yearless_receipt_credited_to_a_levy_counts_on_either_side_of_its_value_date(cutoff):
    unit, payment_id, levy = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    payment = SimpleNamespace(id=payment_id, period_year=None, period_month=None, payment_type='SONDERZAHLUNG',
                              value_date=date(2026, 6, 20), owner_profile_id=OWNER, reversed_by_id=None, reverses_id=None)
    basis = PropertyCredits({payment_id: payment}, {payment_id: (UnitCredit(unit, D('300.00'), (2026, 6)),)},
                            [OwnerPeriodInput(unit, OWNER, date(2026, 1, 1), None)],
                            [(SimpleNamespace(unit_id=unit, special_levy_id=levy, amount=D('300.00')), date(2026, 6, 15))])
    service = PaymentService(None, uuid.uuid4(), uuid.uuid4())
    result, _ = service._unit_account_of(SimpleNamespace(id=unit), basis, [], date(2026, 6, 1), date(2026, 6, 30),
                                         cutoff, False, for_dunning=True)
    [item] = result.open_items
    assert item.open_amount == D('0.00')
    assert find_overdue_items(result.open_items, cutoff) == []
