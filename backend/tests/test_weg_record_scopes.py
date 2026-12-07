"""The reserve a statement is placed in: its own accounting scope and the whole-property WEG scopes of its mandate (#1118).

The placement reads the finalized statements of the reserve of the statement it places (`WegPaymentYearRepository.statements`):
those of its own accounting scope and, for a whole-property WEG scope, those of the other whole-property WEG scopes of the same
mandate (`ReserveLedgerService._history`). A statement of a scope that is not part of that reserve is never read: not what it
holds of a payment, not what it holds of a Storno. Rows are written directly, as the application binds them (the scope selected
while a run is inserted), and read as the scope's own user reads them.

Scopes of one property: `scope` (a) and `second` (b) are whole-property WEG scopes of no mandate, so one reserve; `other_reserve`
(m) is a whole-property WEG scope of another mandate; `partial` (u) is a WEG scope of one unit, not of the whole property.
The owner paid 600,00 € on 10.12.2025 (`p`) and the payment was returned on 10.02.2026 (`q`, its Storno, which carries the value
date of `p`). A statement of 2025
that counts `p` holds its 600,00 €; the statement of 2026 of the same reserve takes it back: -600,00 €.
"""
import json
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.engine.payment_record import HAUSGELD, RECEIVED, TAKEN_BACK
from app.repositories.weg_payment_year_repo import WegPaymentYearRepository
from tests.test_financial_scope_boundary import actor, scope_seed as scope_seed, worker_tenant as worker_tenant  # noqa: F401
from tests.test_weg_standing_statement import reserve_scopes

pytestmark = pytest.mark.asyncio

D = Decimal
WEG = 'WEG_JAHRESABRECHNUNG'
KEYS = {'a': 'scope', 'b': 'second', 'u': 'partial', 'm': 'other_reserve'}
MANDATE = {'a': None, 'b': None, 'u': None, 'm': 'mandate'}


async def world(session, seed):
    """One property with the four scopes, one owner and the payment `p` with its Storno `q`."""
    ids = await reserve_scopes(session, seed)
    ids.update(partial=uuid.uuid4(), unit=uuid.uuid4(), person=uuid.uuid4(), owner=uuid.uuid4(), p=uuid.uuid4(), q=uuid.uuid4())
    await session.execute(text("INSERT INTO unit(id,organization_id,property_id,number,usage_type,mea,area,heated_area) "
                               "VALUES (:unit,:org,:property,'1','WOHNUNG',1000,100,100)"), ids)
    await session.execute(text("""INSERT INTO accounting_scope(id,organization_id,property_id,scope_type,label,valid_from,
        whole_property,origin,created_by) VALUES (:partial,:org,:property,'WEG','Scope of one unit','2020-01-01',false,'REVIEWED',:actor)"""), ids)
    await session.execute(text("INSERT INTO accounting_scope_unit(organization_id,scope_id,property_id,unit_id) "
                               "VALUES (:org,:partial,:property,:unit)"), ids)
    await session.execute(text("""INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason)
        VALUES (:org,:partial,:actor,ARRAY['read','prepare','approve'],:actor,'Reviewed team assignment')"""), ids)
    await session.execute(text("INSERT INTO person(id,organization_id,first_name,last_name,street,zip_code,city) "
                               "VALUES (:person,:org,'Anna','Alt','','','')"), ids)
    await session.execute(text("INSERT INTO owner_profile(id,organization_id,person_id,notes) VALUES (:owner,:org,:person,'')"), ids)
    columns = ("id,organization_id,property_id,bank_account_id,direction,amount,value_date,payment_type,owner_profile_id,"
               "period_year,period_month,status,booked_at")
    await session.execute(text(f"INSERT INTO payment({columns}) VALUES (:p,:org,:property,:bank,'IN',600,'2025-12-10',"
                               "'HAUSGELD_VORSCHUSS',:owner,2025,12,'booked','2025-12-10 12:00+00')"), ids)
    await session.execute(text(f"INSERT INTO payment({columns},reverses_id) VALUES (:q,:org,:property,:bank,'OUT',600,'2025-12-10',"
                               "'HAUSGELD_VORSCHUSS',:owner,2025,12,'booked','2026-02-10 12:00+00',:p)"), ids)
    await session.execute(text("UPDATE payment SET reversed_by_id=:q WHERE id=:p"), ids)
    return ids


async def freeze(session, ids, key, year, held=(), *, version='m4.18.0', day=20):
    """A finalized WEG statement of `year` in the scope `key`, holding `held` (entries of its frozen payment record)."""
    scope = KEYS[key]
    entries = [{'owner_profile_id': str(ids['owner']), 'movement_id': str(ids[name]), 'type': HAUSGELD, 'role': role,
                'cash': cash, 'paid': cash, 'levy': '0.00'} for name, role, cash in held]
    payload = {'engine_version': version, 'reserve_ledger': {'closing_balance': '0.00', 'entries': []},
               'inputs': {'payment_record': entries, 'plan_advances': [],
                          'paid_advances': [{'owner_profile_id': str(ids['owner']),
                                             'paid_total': str(sum((D(cash) for _, _, cash in held), D('0.00')))}]}}
    params = {**ids, 'run': uuid.uuid4(), 'start': date(year, 1, 1), 'end': date(year, 12, 31), 'kind': WEG, 'digest': 'a' * 64,
              'finalized_at': datetime(year + 1, 1, day, 12, tzinfo=timezone.utc), 'payload': json.dumps(payload),
              'mandate': ids[MANDATE[key]] if MANDATE[key] else None}
    await session.execute(text("SELECT set_config('app.current_org_id',:org,true),set_config('app.current_user_id',:actor,true),"
                               "set_config('app.current_scope_id',:scope,true)"),
                          {'org': str(ids['org']), 'actor': str(ids['actor']), 'scope': str(ids[scope])})
    await session.execute(text("""INSERT INTO settlement_run(id,organization_id,property_id,run_type,period_start,period_end,status,
        engine_version,snapshot_payload,snapshot_sha256,finalized_at,finalized_by,management_mandate_id)
        VALUES (:run,:org,:property,:kind,:start,:end,'finalized','test',CAST(:payload AS jsonb),:digest,:finalized_at,:actor,:mandate)"""),
        params)
    await session.execute(text("SELECT set_config('app.current_scope_id','',true)"))
    return params['run']


async def repository(session, ids):
    await actor(session, ids, 'actor')
    return WegPaymentYearRepository(session, ids['org'])


def mandate_of(ids, key):
    return ids[MANDATE[key]] if MANDATE[key] else None


async def record_of(session, ids, key):
    """The record of the statement of 2026 of the scope `key`, calculated now (no draft is stored: its chain is none)."""
    repo = await repository(session, ids)
    return await repo.payment_record(
        ids['property'], date(2026, 1, 1), date(2026, 12, 31), previous=None, unit_owners={}, plan_soll={},
        scope_id=ids[KEYS[key]], mandate_id=mandate_of(ids, key), run_id=None)


# (the scope calculated, the scope whose statement of 2025 holds `p`, the scope whose statement of 2026 holds `q`) -> the entries
# of the calculated statement of 2026, by hand. In the reserve of the scope the finalized statement of 2025 credited `p` with
# 600,00 € and `q` is booked in 2026: the statement of 2026 takes it back, -600,00 €, unless a statement of the same reserve
# holds `q` already. Where the statement of 2025 that holds `p` is of another reserve, the reserve of the scope has no finalized
# statement of 2025: `p` and `q` belong to its (unfinished) 2025 and the statement of 2026 shows neither of them.
TAKEN_BACK_HERE = [('q', TAKEN_BACK, '-600.00')]
CASES = {
    'own-scope': (('a', 'a', None), TAKEN_BACK_HERE),
    'a-second-whole-property-scope-of-the-mandate-is-read': (('a', 'b', None), TAKEN_BACK_HERE),
    'the-second-scope-reads-the-first': (('b', 'a', None), TAKEN_BACK_HERE),
    'a-scope-of-one-unit-is-not-read-by-the-whole-property-scope': (('a', 'u', None), []),
    'a-whole-property-scope-of-another-mandate-is-not-read': (('a', 'm', None), []),
    'the-storno-of-a-scope-of-one-unit-is-not-read': (('a', 'a', 'u'), TAKEN_BACK_HERE),
    'the-storno-of-another-mandate-is-not-read': (('a', 'a', 'm'), TAKEN_BACK_HERE),
    'a-scope-of-one-unit-reads-its-own-statements': (('u', 'u', None), TAKEN_BACK_HERE),
    'the-whole-property-scope-is-not-read-by-the-scope-of-one-unit': (('u', 'a', None), []),
    'the-second-whole-property-scope-is-not-read-by-the-scope-of-one-unit': (('u', 'b', None), []),
    'the-storno-of-the-whole-property-scope-is-not-read-by-the-scope-of-one-unit': (('u', 'u', 'a'), TAKEN_BACK_HERE),
    'another-mandate-reads-its-own-statements': (('m', 'm', None), TAKEN_BACK_HERE),
    'another-mandate-does-not-read-the-whole-property-scope': (('m', 'a', None), []),
}


@pytest.mark.parametrize('case', sorted(CASES))
async def test_the_statement_of_a_scope_reads_the_statements_of_its_reserve_only(migrator_session, scope_seed, case):
    (calculated, holder_of_p, holder_of_q), expected = CASES[case]
    ids = await world(migrator_session, scope_seed)
    await freeze(migrator_session, ids, holder_of_p, 2025, [('p', RECEIVED, '600.00')])
    if holder_of_q:
        await freeze(migrator_session, ids, holder_of_q, 2026, [('q', TAKEN_BACK, '-600.00')], day=21)
    try:
        record = await record_of(migrator_session, ids, calculated)
        assert [(str(e.movement_id), e.role, str(e.cash)) for e in record.entries] == [
            (str(ids[name]), role, cash) for name, role, cash in expected]
        assert record.paid(ids['owner']) == sum((D(cash) for _, _, cash in expected), D('0.00'))
    finally:
        await migrator_session.execute(text('RESET ROLE'))


async def test_the_statements_read_are_those_of_the_reserve(migrator_session, scope_seed):
    ids = await world(migrator_session, scope_seed)
    held = {key: await freeze(migrator_session, ids, key, 2025 - index, day=20 + index) for index, key in enumerate('abum')}
    try:
        repo = await repository(migrator_session, ids)
        read = {key: {s.id for s in await repo.statements(ids['property'], ids[KEYS[key]], mandate_of(ids, key))} for key in 'abum'}
        assert read['a'] == read['b'] == {held['a'], held['b']}
        assert read['u'] == {held['u']}
        assert read['m'] == {held['m']}
    finally:
        await migrator_session.execute(text('RESET ROLE'))


async def test_a_whole_property_scope_of_the_reserve_that_the_user_cannot_read_refuses_the_statement(migrator_session, scope_seed):
    """What the user cannot see could hold a payment of the figure: he gets the answer of a ledger that does not exist."""
    ids = await world(migrator_session, scope_seed)
    await freeze(migrator_session, ids, 'a', 2025, [('p', RECEIVED, '600.00')])
    await freeze(migrator_session, ids, 'b', 2024)
    await migrator_session.execute(text("UPDATE scope_grant SET revoked_at=clock_timestamp(),revoked_by=:actor "
                                        "WHERE organization_id=:org AND scope_id=:second AND user_id=:actor"), ids)
    try:
        repo = await repository(migrator_session, ids)
        with pytest.raises(HTTPException) as refused:
            async with migrator_session.begin_nested():
                await repo.statements(ids['property'], ids['scope'], None)
        assert refused.value.status_code == 404
        assert refused.value.detail == {'code': 'RESERVE_NOT_FOUND', 'message': 'Rücklagenabrechnung nicht gefunden.'}
    finally:
        await migrator_session.execute(text('RESET ROLE'))
