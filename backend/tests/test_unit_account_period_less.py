"""Owner receipts counted in the period of each unit claim (#1180)."""
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.engine.mietkonto import ExpectedCharge, OwnerAdvanceChargeInput
from app.engine.unit_account import OwnerPeriodInput, UnitCredit
from app.services.payment_service import PaymentService, PropertyCredits, SettlementRunRepository, SpecialLevyService
from tests.test_bank_list_unit_accounts import build_world, listing, proposals_of, service_of
from tests.test_scope_grants import bind
from tests.test_special_levy import (
    client, create, levy_db as levy_db, levy_fixture as levy_fixture, scope_seed as scope_seed, worker_tenant as worker_tenant,
)
from tests.test_special_levy_dunning import book_payment

pytestmark = pytest.mark.asyncio
DECEMBER = date(2026, 12, 1)
JANUARY = date(2027, 1, 5)


@pytest.mark.no_db
async def test_a_single_receipt_can_supply_december_and_leave_a_january_credit(monkeypatch):
    unit, owner, prop = SimpleNamespace(id=uuid4(), mea=Decimal('100')), uuid4(), uuid4()
    p = SimpleNamespace(id=uuid4(), period_year=2025, period_month=None, payment_type='HAUSGELD_VORSCHUSS',
                        unit_id=unit.id, direction='IN', amount=Decimal('250'), status='booked', booked_at=datetime(2027, 1, 6),
                        owner_profile_id=owner, value_date=JANUARY, reversed_by_id=None, reverses_id=None)
    levy = SimpleNamespace(unit_id=unit.id, owner_profile_id=owner, special_levy_id=uuid4(), amount=Decimal('200'))
    holding = OwnerPeriodInput(unit.id, owner, DECEMBER, None)
    service = PaymentService(None, uuid4(), uuid4())
    monkeypatch.setattr(service._repo, 'list_owner_payments_for_property', AsyncMock(return_value=[p]))
    plans = [SimpleNamespace(id=uuid4(), period_start=date(year, 1, 1), period_end=date(year, 12, 31),
                             status='finalized', superseded_by_id=None) for year in (2026, 2027)]
    monkeypatch.setattr(service._plans, 'list_by_property', AsyncMock(return_value=plans))
    monkeypatch.setattr(service, '_owner_plan_inputs', AsyncMock(return_value=([], [], None)))
    monkeypatch.setattr(SettlementRunRepository, 'ownership_for_property', AsyncMock(return_value=[holding]))
    monkeypatch.setattr(SettlementRunRepository, 'units_for_property', AsyncMock(return_value=[unit]))
    monkeypatch.setattr(SpecialLevyService, 'property_allocations', AsyncMock(return_value=[(levy, DECEMBER)]))
    basis = await service._property_credits(prop, None, plans[0])
    assert await service._property_credits(prop, None, plans[1]) is basis
    assert await service._property_credits(prop, None) is basis
    service._repo.list_owner_payments_for_property.assert_awaited_once_with(prop)
    service._plans.list_by_property.assert_awaited_once_with(prop)
    for year, expected in [(2026, [(12, 'SONDERZAHLUNG', 200, 0)]), (2027, [(None, 'HAUSGELD_VORSCHUSS', 50, -50)])]:
        account, _ = service._unit_account_of(unit, basis, [], date(year, 1, 1), date(year, 12, 31), JANUARY, False)
        assert [(i.period_month, i.payment_type, i.ist, i.open_amount) for i in account.open_items] == expected


async def test_january_pays_only_december_in_the_selected_scope(levy_db, levy_fixture):
    ids = levy_fixture
    sibling = dict(ids, scope=uuid4(), bank=uuid4())
    await levy_db.execute(text("""INSERT INTO accounting_scope
        (id,organization_id,property_id,scope_type,label,valid_from,whole_property,origin,created_by)
        VALUES (:scope,:org,:property,'WEG','Sibling','2025-01-01',true,'REVIEWED',:actor)"""), sibling)
    await levy_db.execute(text("""INSERT INTO scope_grant
        (organization_id,scope_id,user_id,capabilities,granted_by,reason)
        VALUES (:org,:scope,:clerk,ARRAY['read','prepare','confirm'],:actor,'Sibling levy')"""), sibling)
    await levy_db.execute(text("""INSERT INTO bank_account(id,organization_id,property_id,account_type,label)
        VALUES (:bank,:org,:property,'LAUFEND','Sibling')"""), sibling)
    await bind(levy_db, sibling)
    await levy_db.commit()
    async with client(ids) as api:
        # The third unit has 400/1000 MEA, hence 200 of 500. A sibling has an earlier, partly paid claim.
        for scope, due, amount in [(sibling, '2026-11-01', '10.00'), (ids, '2026-12-01', '200.00')]:
            await create(api, scope, due_date=due, amount='500.00')
            await book_payment(api, scope, amount, owner=ids['owners'][2], unit_id=str(ids['units'][2]),
                               period_year=None, period_month=None, value_date='2027-01-05')
    async with service_of(SimpleNamespace(org=ids['org'], user=ids['clerk'])) as service:
        for dunning in (False, True):
            account = await service.unit_account(ids['units'][2], None, date(2026, 1, 1), date(2026, 12, 31),
                                                 ids['scope'], as_of=JANUARY, for_dunning=dunning)
            assert [(i.due_date, i.ist, i.open_amount) for i in account.open_items] == [(DECEMBER, 200, 0)]
        later = await service.unit_account(ids['units'][2], None, date(2027, 1, 1), date(2027, 12, 31), ids['scope'])
        assert not later.open_items


async def test_batch_and_draft_recheck_agree_with_the_live_unit_account(worker_tenant):
    world = await build_world(worker_tenant, units=6, months=3)
    unit = world.unit[1]
    await book_payment(world.api, {'bank': world.bank}, '150.00', owner=world.owner[1], unit_id=str(unit),
                       period_year=None, period_month=None, value_date='2026-01-05')
    # January is settled even though the receipt came a year later.
    assert proposals_of(world, await listing(world))['owner 1'] == []
    period = (world.plan[world.property], date(2025, 1, 1), date(2025, 2, 28))
    async with service_of(world) as service:
        batch = await service.unit_accounts([unit, world.unit[2]], *period)
        for key in (unit, world.unit[2]):
            assert batch[key] == await service.unit_account(key, *period)
        assert [(i.ist, i.open_amount) for i in batch[unit].open_items] == [(100, 0), (50, 50)]
        frozen = [ExpectedCharge(2025, 2, 'HAUSGELD_VORSCHUSS', Decimal('100.00'), due_date=batch[unit].open_items[1].due_date)]
        draft = await service.unit_account(unit, *period, for_dunning=True)
        assert draft == await service.unit_account(unit, *period, for_dunning=True, frozen_charges=frozen)
        assert [(i.ist, i.open_amount) for i in draft.open_items if i.open_amount] == [(50, 50)]


@pytest.mark.engine_m4_20
@pytest.mark.no_db
@pytest.mark.parametrize('amount, pinned, named, conflict', [
    ('60', '0', True, False),    # Earlier levy consumes the receipt.
    ('100', '0', True, True),   # Receipt reaches the ambiguous Hausgeld claim.
    ('100', '50', True, False),  # Both candidate claims are covered by pinned money.
    ('100', '40', True, True),  # Only one candidate claim is covered by pinned money.
    ('60', '0', False, True),   # Unit-less Hausgeld needs the ambiguous monthly weights.
])
async def test_whole_plans_compete_only_when_a_receipt_needs_claims(monkeypatch, amount, pinned, named, conflict):
    service = PaymentService(None, uuid4(), uuid4())
    unit, owner, prop = uuid4(), uuid4(), uuid4()

    def plan(year, **kwargs):
        return SimpleNamespace(id=uuid4(), period_start=date(year, 1, 1), period_end=date(year, 12, 31),
                               monthly_due_day=5, status='finalized', superseded_by_id=kwargs.get('replacement'))

    old, first, other, next_year = plan(2025, replacement=uuid4()), plan(2026), plan(2026), plan(2027)
    plans = AsyncMock(return_value=[old, first, other, next_year])
    monkeypatch.setattr(service._plans, 'list_by_property', plans)
    holding = OwnerPeriodInput(unit, owner, DECEMBER.replace(year=2025), None)

    async def inputs(selected):
        assert selected is not old
        annual = Decimal('480') if selected is first else Decimal('600')
        return [OwnerAdvanceChargeInput(owner, unit, annual)], [holding], SimpleNamespace(federal_state=None)

    def receipt(value, kind, day, *, month=None, unit_id=unit):
        return SimpleNamespace(id=uuid4(), period_year=day.year if month else None, period_month=month,
                               payment_type=kind, unit_id=unit_id, direction='IN', amount=Decimal(value),
                               status='booked', booked_at=datetime.combine(day, datetime.min.time()),
                               owner_profile_id=owner, value_date=day, reversed_by_id=None, reverses_id=None)

    monkeypatch.setattr(service, '_owner_plan_inputs', inputs)
    day = date(2026, 1, 20)
    payment = receipt(amount, 'SONDERZAHLUNG' if named else 'HAUSGELD_VORSCHUSS', day, unit_id=unit if named else None)
    rows = [payment]
    if Decimal(pinned):
        rows.append(receipt(pinned, 'HAUSGELD_VORSCHUSS', day, month=1))
    levy = SimpleNamespace(unit_id=unit, owner_profile_id=owner, special_levy_id=uuid4(), amount=Decimal('60'))
    monkeypatch.setattr(service._repo, 'list_owner_payments_for_property', AsyncMock(return_value=rows))
    monkeypatch.setattr(SettlementRunRepository, 'ownership_for_property', AsyncMock(return_value=[holding]))
    monkeypatch.setattr(SettlementRunRepository, 'units_for_property', AsyncMock(return_value=[SimpleNamespace(id=unit, mea=Decimal('100'))]))
    monkeypatch.setattr(SpecialLevyService, 'property_allocations', AsyncMock(return_value=[(levy, date(2026, 1, 1))]))
    if named:
        assert (await service._hausgeld_basis(prop, [payment], None, allocate=False))[:2] == ([], {})
        plans.assert_not_awaited()
    if conflict:
        with pytest.raises(HTTPException) as error:
            await service._property_credits(prop, None)
        assert error.value.status_code == 409 and error.value.detail['code'] == 'hausgeld_plan_ambiguous'
    else:
        basis = await service._property_credits(prop, None)
        assert basis.credits[payment.id][0].amount == 60
        assert basis.credits[payment.id][0].claim == (2026, 1)
        assert basis.credits[payment.id][0].claim_type == 'SONDERZAHLUNG'
    # The record uses the same allocation basis even when a booked month's
    # covering plans compete. Only an actually reached claim refuses.
    from app.services import weg_settlement_service
    monkeypatch.setattr(weg_settlement_service, 'ENGINE_VERSION', 'm4.20.0')
    monkeypatch.setattr(service, '_session', SimpleNamespace(scalars=AsyncMock(
        return_value=SimpleNamespace(all=lambda: [unit]))))
    if conflict:
        with pytest.raises(HTTPException) as error:
            await service.record_blocks(prop, None, next_year, next_year.period_start, next_year.period_end)
        assert error.value.status_code == 422 and error.value.detail['code'] == 'hausgeld_plan_ambiguous'
    else:
        result = await service.record_blocks(prop, None, next_year, next_year.period_start, next_year.period_end)
        assert sum(part.amount for part in result.parts[payment.id]) == Decimal(amount)
    if named and conflict:
        own, claims = (await service._hausgeld_basis(prop, rows, first, allocate=True))[:2]
        assert own == []
        assert [(c.period_year, c.period_month, c.amount) for c in claims[unit]] == [
            (year, month, value) for year, value in [(2026, 40), (2027, 50)] for month in range(1, 13)]
        # A due day of 1 in January 2026 moves past New Year's Day.
        first.monthly_due_day = 1
        claims = (await service._hausgeld_basis(prop, rows, first, allocate=True))[1]
        assert claims[unit][0].due_date == date(2026, 1, 2)
        first.monthly_due_day = 5
        preferred = await service._property_credits(prop, None, first)
        assert [(share.claim_type, share.amount) for share in preferred.credits[payment.id]] == [
            ('SONDERZAHLUNG', 60), (None if Decimal(pinned) else 'HAUSGELD_VORSCHUSS', 40)]


@pytest.mark.no_db
async def test_a_partial_month_counts_only_the_segment_of_the_levy_in_the_report():
    unit, owner = SimpleNamespace(id=uuid4()), uuid4()
    p = SimpleNamespace(id=uuid4(), period_year=None, period_month=None, payment_type='SONDERZAHLUNG',
                        owner_profile_id=owner, value_date=date(2026, 6, 25), reversed_by_id=None, reverses_id=None)
    first, second = date(2026, 6, 1), date(2026, 6, 20)
    levies = [(SimpleNamespace(unit_id=unit.id, special_levy_id=uuid4(), amount=Decimal('200')), due)
              for due in (first, second)]
    key = (2026, 6)
    shares = (UnitCredit(unit.id, Decimal('200'), key, claim_due_date=first), UnitCredit(unit.id, Decimal('50'), key, claim_due_date=second))
    basis = PropertyCredits({p.id: p}, {p.id: shares}, [OwnerPeriodInput(unit.id, owner, first, None)],
                            levies)
    service = PaymentService(None, uuid4(), uuid4())
    for dunning in (False, True):
        account, _ = service._unit_account_of(unit, basis, [], date(2026, 6, 10), date(2026, 6, 30),
                                              p.value_date, False, for_dunning=dunning)
        assert [(i.due_date, i.ist, i.open_amount) for i in account.open_items] == [(second, 50, 150)]


@pytest.mark.no_db
@pytest.mark.parametrize('for_dunning', [False, True])
async def test_cached_receipt_reopens_only_at_the_readers_reference_date(for_dunning):
    unit, owner = SimpleNamespace(id=uuid4()), uuid4()
    kind = 'HAUSGELD_VORSCHUSS'
    due, paid, refunded = [date(2026, 12, day) for day in (6, 10, 20)]
    charges = [ExpectedCharge(2026, 12, kind, Decimal('400'), due_date=due)]
    history = [OwnerPeriodInput(unit.id, owner, DECEMBER, None)]
    rows = [SimpleNamespace(id=uuid4(), payment_type=kind, period_year=None, period_month=None,
                            owner_profile_id=owner, value_date=d, reversed_by_id=None, reverses_id=None)
            for d in (paid, refunded)]
    shares = {rows[0].id: (UnitCredit(unit.id, Decimal('400'), (2026, 12), claim_due_date=due, rank=0),),
              rows[1].id: (UnitCredit(unit.id, Decimal('-50'), rank=1),)}
    basis = PropertyCredits({p.id: p for p in rows}, shares, history, [], {unit.id: charges})
    service = PaymentService(None, uuid4(), uuid4())
    for cutoff, expected in [(21, 50), (15, 0)]:
        account, _ = service._unit_account_of(unit, basis, charges, DECEMBER, date(2026, 12, 31),
                                              date(2026, 12, cutoff), True, for_dunning=for_dunning)
        december = [i for i in account.open_items if i.due_date == due]
        assert [i.open_amount for i in december] == [expected]
        changes = ((paid, 400),)
        if expected:
            changes += ((date(2026, 12, 21), -50),)
        assert december[0].payment_changes == changes
