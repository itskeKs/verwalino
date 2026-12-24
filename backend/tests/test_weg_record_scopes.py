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

from app.engine.payment_record import HAUSGELD, NETTED, RECEIVED, TAKEN_BACK
from app.repositories.weg_payment_year_repo import WegPaymentYearRepository
from tests.test_financial_scope_boundary import actor, scope_seed as scope_seed, worker_tenant as worker_tenant  # noqa: F401
from tests.test_weg_standing_statement import reserve_scopes

pytestmark = pytest.mark.asyncio

D = Decimal
WEG = 'WEG_JAHRESABRECHNUNG'
KEYS = {'a': 'scope', 'b': 'second', 'u': 'partial', 'm': 'other_reserve', 'r': 'other_scope'}
MANDATE = {'a': None, 'b': None, 'u': None, 'm': 'mandate', 'r': None}


async def world(session, seed):
    """One property with its scopes, one owner and the payment `p` with its Storno `q`."""
    ids = await reserve_scopes(session, seed)
    ids.update(partial=uuid.uuid4(), unit=uuid.uuid4(), person=uuid.uuid4(), owner=uuid.uuid4(), p=uuid.uuid4(), q=uuid.uuid4())
    await session.execute(text("INSERT INTO unit(id,organization_id,property_id,number,usage_type,mea,area,heated_area) "
                               "VALUES (:unit,:org,:property,'1','WOHNUNG',1000,100,100)"), ids)
    await session.execute(text("""INSERT INTO accounting_scope(id,organization_id,property_id,scope_type,label,valid_from,
        whole_property,origin,created_by) VALUES (:partial,:org,:property,'WEG','Scope of one unit','2020-01-01',false,'REVIEWED',:actor)"""), ids)
    await session.execute(text("INSERT INTO accounting_scope_unit(organization_id,scope_id,property_id,unit_id) "
                               "VALUES (:org,:partial,:property,:unit)"), ids)
    for key in ('partial', 'other_scope'):
        await session.execute(text("""INSERT INTO scope_grant(organization_id,scope_id,user_id,capabilities,granted_by,reason)
            VALUES (:org,:scope,:actor,ARRAY['read','prepare','approve'],:actor,'Reviewed team assignment')"""), {**ids, 'scope': ids[key]})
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


async def freeze(session, ids, key, year, held=(), *, version='m4.18.0', day=20, listed=True):
    """A finalized WEG statement of `year` in the scope `key`, holding `held` (entries of its frozen payment record). With
    `listed=False` it is an assigned-month statement (`version` of m4.4.0 to m4.11.x, no record) whose roster does not name the owner."""
    scope = KEYS[key]
    entries = [{'owner_profile_id': str(ids['owner']), 'movement_id': str(ids[name]), 'type': HAUSGELD, 'role': role,
                'cash': cash, 'paid': cash, 'levy': '0.00', 'out': '0.00'} for name, role, cash in held]
    roster = [{'owner_profile_id': str(ids['owner']), 'paid_total': str(sum((D(cash) for _, _, cash in held), D('0.00')))}]
    payload = {'engine_version': version, 'reserve_ledger': {'closing_balance': '0.00', 'entries': []},
               'inputs': {**({'payment_record': entries} if listed else {}), 'plan_advances': [],
                          'paid_advances': roster if listed else []}}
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


@pytest.mark.engine_m4_19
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
        # the parts of a take-back are the negated parts that the statement of the reserve holds of the pair: a Hausgeld payment of
        # 600,00 has paid 600,00 and nothing leaves the reserve for it, so the take-back has paid -600,00 and out 0,00; a statement
        # of another reserve holds nothing of it (no take-back there, no parts)
        assert [(e.paid, e.levy, e.out) for e in record.entries] == [(D(cash), D('0.00'), D('0.00')) for _, _, cash in expected]
    finally:
        await migrator_session.execute(text('RESET ROLE'))


# The owner of `p` is not on the roster of the assigned-month statement of 2025 (a buyer who holds the unit from 2026): it counted
# `p` and credited it to nobody (#1164), so the statement of 2026 of the same reserve carries it; with its Storno `q` of 2026 the pair
# nets there, 0,00 €. A statement of another reserve is never read: the reserve of the scope has no finalized statement of 2025 and
# the statement of 2026 shows neither of them.
NETTED_HERE = [('p', NETTED, '600.00'), ('q', NETTED, '-600.00')]
UNLISTED = {
    'own-scope': ('a', NETTED_HERE),
    'a-second-whole-property-scope-of-the-mandate-is-read': ('b', NETTED_HERE),
    'a-scope-of-one-unit-is-not-read-by-the-whole-property-scope': ('u', []),
    'a-whole-property-scope-of-another-mandate-is-not-read': ('m', []),
}


@pytest.mark.engine_m4_19
@pytest.mark.parametrize('case', sorted(UNLISTED))
async def test_the_payment_of_an_owner_the_year_did_not_list_is_placed_by_the_statements_of_its_reserve_only(migrator_session, scope_seed, case):
    holder, expected = UNLISTED[case]
    ids = await world(migrator_session, scope_seed)
    await freeze(migrator_session, ids, holder, 2025, version='m4.10.0', listed=False)
    try:
        record = await record_of(migrator_session, ids, 'a')
        assert [(str(e.movement_id), e.role, str(e.cash)) for e in record.entries] == [
            (str(ids[name]), role, cash) for name, role, cash in expected]
        assert record.paid(ids['owner']) == D('0.00')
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


# ---------------------------------------------------------------------------------------- a user who may read one scope only
async def revoke(session, ids, *keys):
    """The administrator loses his grant on these scopes: what is bound to them stays, and he cannot read it."""
    for key in keys:
        await session.execute(text("UPDATE scope_grant SET revoked_at=clock_timestamp(),revoked_by=:actor "
                                   "WHERE organization_id=:org AND scope_id=:scope AND user_id=:actor"), {**ids, 'scope': ids[KEYS[key]]})


async def asked(session, call):
    """The result of `call` and every statement the session executed for it, as (text, parameters)."""
    seen, original = [], session.execute

    async def spy(statement, parameters=None, *args, **kwargs):
        seen.append((str(statement), dict(parameters or {})))
        return await original(statement, parameters, *args, **kwargs)

    session.execute = spy
    try:
        return await call(), seen
    finally:
        del session.execute


async def draft_of_2025(session, ids, key):
    """The 2025 draft of the scope `key`, calculated now, by a user who holds one scope only: the scope has a statement of 2024
    and the other scope has a finalized statement of 2026 that holds the Storno `q`, a statement later than the draft."""
    repo = await repository(session, ids)
    return await repo.payment_record(
        ids['property'], date(2025, 1, 1), date(2025, 12, 31), previous=None, unit_owners={}, plan_soll={},
        scope_id=ids[KEYS[key]], mandate_id=mandate_of(ids, key), run_id=None)


@pytest.mark.engine_m4_19
async def test_a_user_who_may_read_only_his_scope_is_not_locked_out_of_an_earlier_draft_of_it(migrator_session, scope_seed):
    """Review round 2 of #1145: the history guard asked up to the end of time answered 404 here. The scope of one unit is its own
    reserve; the whole-property scope that the user cannot read is another one, and its statement of 2026 holds `q` of a
    payment that the unit scope never credited. By hand, the 2025 draft of the unit scope: `p` and its Storno `q` (booked
    10.02.2026, in the future of the draft) are both its own and net to nothing, paid 0,00 €."""
    ids = await world(migrator_session, scope_seed)
    await freeze(migrator_session, ids, 'u', 2024)
    await freeze(migrator_session, ids, 'a', 2026, [('q', TAKEN_BACK, '-600.00')], day=21)
    await revoke(migrator_session, ids, 'a')
    try:
        record = await draft_of_2025(migrator_session, ids, 'u')
        assert [(str(e.movement_id), e.role, str(e.cash)) for e in record.entries] == [
            (str(ids['p']), 'netted', '600.00'), (str(ids['q']), 'netted', '-600.00')]
        assert record.paid(ids['owner']) == D('0.00')
    finally:
        await migrator_session.execute(text('RESET ROLE'))


@pytest.mark.engine_m4_19
@pytest.mark.parametrize('case', ['hidden-unit-scope', 'hidden-other-mandate', 'hidden-sibling-of-the-reserve'])
async def test_a_whole_property_scope_still_needs_every_scope_of_the_property_readable(migrator_session, scope_seed, case):
    """The guard stays for a whole-property WEG scope (it cannot tell what a scope it may not read belongs to): the three other
    probes of the review, each with a hidden scope that has a later finalized statement than the draft, are still refused."""
    hidden = {'hidden-unit-scope': 'u', 'hidden-other-mandate': 'm', 'hidden-sibling-of-the-reserve': 'b'}[case]
    ids = await world(migrator_session, scope_seed)
    await freeze(migrator_session, ids, 'a', 2025)
    await freeze(migrator_session, ids, hidden, 2026, day=21)
    await revoke(migrator_session, ids, hidden)
    try:
        with pytest.raises(HTTPException) as refused:
            async with migrator_session.begin_nested():
                await draft_of_2025(migrator_session, ids, 'a')
        assert refused.value.status_code == 404
        assert refused.value.detail == {'code': 'RESERVE_NOT_FOUND', 'message': 'Rücklagenabrechnung nicht gefunden.'}
    finally:
        await migrator_session.execute(text('RESET ROLE'))


async def test_a_scope_that_is_not_a_whole_property_weg_scope_reads_its_own_rows_only_and_asks_no_guard(migrator_session, scope_seed):
    """The statement that finds the finalized runs carries the scope itself, so that no row of another scope is read (under the
    scope setting the database hides those the user may not read; this one asks for none of the others), and the guard over every
    scope of the property is not asked."""
    ids = await world(migrator_session, scope_seed)
    await freeze(migrator_session, ids, 'u', 2024)
    for other in 'abm':
        await freeze(migrator_session, ids, other, 2026, day=21)
    try:
        repo = await repository(migrator_session, ids)
        found, seen = await asked(migrator_session, lambda: repo.statements(ids['property'], ids['partial'], None))
        assert len(found) == 1 and found[0].period_start.year == 2024
        assert not any('reserve_history_access' in sql for sql, _ in seen)
        runs = [params for sql, params in seen if "r.run_type='WEG_JAHRESABRECHNUNG'" in sql]
        assert len(runs) == 1 and runs[0]['scope'] == ids['partial']
    finally:
        await migrator_session.execute(text('RESET ROLE'))


async def test_a_whole_property_weg_scope_asks_the_guard_and_reads_every_scope_of_the_property(migrator_session, scope_seed):
    ids = await world(migrator_session, scope_seed)
    await freeze(migrator_session, ids, 'a', 2025)
    await freeze(migrator_session, ids, 'u', 2026, day=21)
    try:
        repo = await repository(migrator_session, ids)
        found, seen = await asked(migrator_session, lambda: repo.statements(ids['property'], ids['scope'], None))
        assert [s.period_start.year for s in found] == [2025]
        assert sum('reserve_history_access' in sql for sql, _ in seen) == 1
        runs = [params for sql, params in seen if "r.run_type='WEG_JAHRESABRECHNUNG'" in sql]
        assert len(runs) == 1 and 'scope' not in runs[0]
    finally:
        await migrator_session.execute(text('RESET ROLE'))


async def test_a_finalized_weg_statement_cannot_belong_to_a_scope_of_another_type(migrator_session, scope_seed):
    """Why `compatible` has no case for a scope of another type than WEG: there is none to tell. The database refuses to bind a
    Jahresabrechnung to a scope of another type (`validate_accounting_binding`, migration 0032: "Binding accounting type
    mismatch"), so the two `scope_type == "WEG"` conditions of `compatible` are defence in depth, and a mutant that drops them
    gives the same answer on every row that can exist. The same insert into a WEG scope of the property goes through."""
    from sqlalchemy.exc import DBAPIError

    ids = await world(migrator_session, scope_seed)
    with pytest.raises(DBAPIError) as refused:
        async with migrator_session.begin_nested():
            await freeze(migrator_session, ids, 'r', 2025)                   # `other_scope`: a whole-property scope of type MIET
            await migrator_session.execute(text('SET CONSTRAINTS ALL IMMEDIATE'))    # the binding is checked now, not at the commit
    assert refused.value.orig.sqlstate == '23514'
    async with migrator_session.begin_nested():
        await freeze(migrator_session, ids, 'a', 2025)                       # the same in a WEG scope of the property
        await migrator_session.execute(text('SET CONSTRAINTS ALL IMMEDIATE'))
