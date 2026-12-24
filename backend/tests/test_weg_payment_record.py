"""A WEG statement freezes which payments and Stornos it counted (#1062, engine m4.18.0, ADR 0018).

`snapshot_payload.inputs.payment_record` lists, per owner, one entry per movement the statement counted; the paid
Hausgeld and the paid levies of the statement are its sums. Nothing about an amount changes: every expected figure
below is the one the statement showed before the record existed, worked out by hand from the payments.
"""
from __future__ import annotations

import uuid
from decimal import Decimal

import psycopg2
import pytest
from sqlalchemy import event, text

from app.repositories.coverage_declaration_repo import CoverageDeclarationRepository
from app.repositories.settlement_repo import SettlementRunRepository
from tests.test_weg_payment_transition import _finalized_2025
from tests.test_m4_weg import (
    HV, RN, SYNC_URL, _compute_statement, _draft_run, _finalize_statement, _next_statement_run, _owner_payment,
    _single_unit_weg,
)

LEVY = 'SONDERZAHLUNG'


def _frozen(run):
    """(inputs, digest, engine version) of a statement as the database holds it."""
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT snapshot_payload->'inputs', snapshot_sha256, engine_version FROM settlement_run WHERE id=%s",
                       (run,))
        return cursor.fetchone()


def _storno_of(payment):
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT reversed_by_id FROM payment WHERE id=%s", (payment,))
        return str(cursor.fetchone()[0])


def _summary(inputs):
    """(role, type, cash, paid, levy) of each entry, with the movement it names."""
    return [(e['movement_id'], e['role'], e['type'], e['cash'], e['paid'], e['levy']) for e in inputs['payment_record']]


def _sums(inputs, key):
    totals: dict[str, Decimal] = {}
    for entry in inputs['payment_record']:
        totals[entry['owner_profile_id']] = totals.get(entry['owner_profile_id'], Decimal('0.00')) + Decimal(entry[key])
    return totals


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_finalized_payload_holds_the_record_and_its_sums_are_the_frozen_figures(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    anna = w['anna']
    hausgeld = await _owner_payment(api, w, anna, '11500.00', HV, '2025-06-01', assigned=(2025, 6))
    early = await _owner_payment(api, w, anna, '600.00', RN, '2025-03-10', assigned=(2025, 3))
    late = await _owner_payment(api, w, anna, '400.00', RN, '2025-09-10', assigned=(2025, 9))
    duplicate = await _owner_payment(api, w, anna, '300.00', HV, '2025-10-05', assigned=(2025, 10), reverse=True)
    levy = await _owner_payment(api, w, anna, '800.00', LEVY, '2025-04-01', assigned=(2025, 4))
    run = await _draft_run(api, w, w['plan'], 2025)
    await _finalize_statement(api, run)

    inputs, sha, engine = _frozen(run)
    assert engine == 'm4.20.0'
    # By hand: Hausgeld 11.500 received; the duplicate and its Storno net to nothing; of the reserve shares (600 and 400)
    # only the 500 the Hausgeld left unpaid of the Soll 12.000 count, the earlier share takes them; the levy 800.
    assert _summary(inputs) == [
        (hausgeld, 'received', HV, '11500.00', '11500.00', '0.00'),
        (duplicate, 'netted', HV, '300.00', '300.00', '0.00'),
        (_storno_of(duplicate), 'netted', HV, '-300.00', '-300.00', '0.00'),
        (early, 'received', RN, '600.00', '500.00', '0.00'),
        (late, 'received', RN, '400.00', '0.00', '0.00'),
        (levy, 'received', LEVY, '800.00', '0.00', '800.00')]
    assert {e['owner_profile_id'] for e in inputs['payment_record']} == {anna}
    # The figures the statement froze are the sums of the record, exactly.
    assert _sums(inputs, 'paid') == {row['owner_profile_id']: Decimal(row['paid_total']) for row in inputs['paid_advances']
                                     if row['owner_profile_id'] in _sums(inputs, 'paid')} == {anna: Decimal('12000.00')}
    assert _sums(inputs, 'levy') == {anna: Decimal('800.00')} == {
        row['owner_profile_id']: Decimal(row['paid_total']) for row in inputs['levy_paid']}
    assert sha

    # A statement without movements freezes an empty record, not a missing one.
    run_2026 = await _next_statement_run(api, w)
    await _finalize_statement(api, run_2026)
    assert _frozen(run_2026)[0]['payment_record'] == []


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_finalized_record_and_digest_never_change_when_a_later_payment_or_storno_is_booked(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    first = await _owner_payment(api, w, w['anna'], '600.00', HV, '2025-03-05', assigned=(2025, 3))
    run = await _draft_run(api, w, w['plan'], 2025)
    await _finalize_statement(api, run)
    before = _frozen(run)
    assert [row[1:3] for row in _summary(before[0])] == [('received', HV)]
    await _owner_payment(api, w, w['anna'], '500.00', HV, '2025-07-01', assigned=(2025, 7))
    assert (await api.post(f'/api/payments/{first}/reverse', json={'note': 'Synthetic duplicate'})).status_code == 201
    assert _frozen(run) == before
    assert (await api.get(f'/api/weg-settlements/{run}')).json()['snapshot_sha256'] == before[1]


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_draft_recalculated_twice_freezes_the_same_record_in_the_same_order(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    for amount, payment_type, day, month in (('1000.00', HV, '2025-02-10', 2), ('300.00', HV, '2025-02-10', 2),
                                             ('700.00', RN, '2025-05-10', 5), ('200.00', LEVY, '2025-08-10', 8)):
        await _owner_payment(api, w, w['anna'], amount, payment_type, day, assigned=(2025, month))
    run = await _draft_run(api, w, w['plan'], 2025)
    await _compute_statement(api, run)
    first = _frozen(run)[0]['payment_record']
    await _compute_statement(api, run)
    assert first and _frozen(run)[0]['payment_record'] == first


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_a_sibling_property_and_another_owner_do_not_leak_into_the_record(client_a_admin, seed_data):
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    sibling = await _single_unit_weg(api, seed_data)
    mine = await _owner_payment(api, w, w['anna'], '600.00', HV, '2025-03-05', assigned=(2025, 3))
    await _owner_payment(api, sibling, sibling['anna'], '900.00', HV, '2025-03-05', assigned=(2025, 3))
    # The same person paying into the account of the other property is a payment of that property.
    await _owner_payment(api, sibling, w['anna'], '700.00', HV, '2025-04-05', assigned=(2025, 4))
    run = await _draft_run(api, w, w['plan'], 2025)
    await _compute_statement(api, run)
    inputs = _frozen(run)[0]
    assert [(e['owner_profile_id'], e['movement_id']) for e in inputs['payment_record']] == [(w['anna'], mine)]


def _organization_of(run):
    with psycopg2.connect(SYNC_URL) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT organization_id FROM settlement_run WHERE id=%s", (run,))
        return uuid.UUID(str(cursor.fetchone()[0]))


@pytest.mark.engine_m4_20
@pytest.mark.asyncio
async def test_the_roster_reads_the_record_in_a_constant_number_of_statements(client_a_admin, seed_data, app_rw_session):
    """No query per owner or per payment: after a year counted by the assigned month (where each payer outside the units
    used to cost statements of its own) the roster costs the same with one payer and with five."""
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    # 600,00 paid on 28.12.2025 for January 2026: the year 2025 could not count it, the statement 2026 catches it up.
    await _finalized_2025(api, w, [('600.00', HV, 'IN', '2025-12-28', (2026, 1), False)], '0.00')
    run = await _next_statement_run(api, w)
    org = _organization_of(run)
    actor = text("SELECT set_config('app.current_org_id',:org,true), set_config('app.current_user_id',:actor,true)")
    context = {'org': str(org), 'actor': str(seed_data['user_a_admin_id'])}
    await app_rw_session.execute(actor, context)
    subject = await SettlementRunRepository(app_rw_session, org).get_by_id(uuid.UUID(run))

    async def counted():
        statements = []
        bind = app_rw_session.sync_session.get_bind()

        def listener(conn, cursor, statement, *args):
            statements.append(statement)

        event.listen(bind, 'before_cursor_execute', listener)
        try:
            owners = await CoverageDeclarationRepository(app_rw_session, org).owner_ids(subject)
        finally:
            event.remove(bind, 'before_cursor_execute', listener)
        return len(statements), owners

    one, owners = await counted()
    assert owners == {w['anna']}
    for index in range(4):
        person = await api.post('/api/persons', json={'first_name': f'Payer{index}', 'last_name': 'Extra'})
        profile = await api.post('/api/owner-profiles', json={'person_id': person.json()['id']})
        await _owner_payment(api, w, profile.json()['id'], '100.00', HV, '2026-05-05', assigned=(2026, 5))
    await app_rw_session.execute(actor, context)
    many, owners = await counted()
    assert len(owners) == 5 and many == one


@pytest.mark.engine_m4_19
@pytest.mark.asyncio
async def test_a_statement_of_an_older_engine_is_read_as_before_and_never_gains_a_record(client_a_admin, seed_data):
    """Payload, digest and PDF of a statement an older engine froze stay as they were, whatever is booked and computed
    afterwards; the statement after it carries the record."""
    api = client_a_admin
    w = await _single_unit_weg(api, seed_data)
    run_2025 = await _finalized_2025(api, w, [('600.00', HV, 'IN', '2025-12-28', (2026, 1), False)], '0.00')
    old = _frozen(run_2025)
    assert old[2] == 'm4.11.0' and 'payment_record' not in old[0]
    detail, pdf = (await api.get(f'/api/weg-settlements/{run_2025}')).json(), (await api.get(f'/api/weg-settlements/{run_2025}/pdf')).content
    assert detail['engine_version'] == 'm4.11.0'
    run_2026 = await _next_statement_run(api, w)
    await _finalize_statement(api, run_2026)
    await _owner_payment(api, w, w['anna'], '700.00', HV, '2025-11-05', assigned=(2025, 11))
    assert _frozen(run_2025) == old
    reloaded = (await api.get(f'/api/weg-settlements/{run_2025}')).json()
    assert (reloaded['owner_results'], reloaded['snapshot_sha256'], reloaded['engine_version']) == (
        detail['owner_results'], detail['snapshot_sha256'], 'm4.11.0')
    assert (await api.get(f'/api/weg-settlements/{run_2025}/pdf')).content == pdf
    # By hand: the 600,00 of 28.12.2025 for January 2026 is carried by the statement 2026, which counts by value date.
    inputs = _frozen(run_2026)[0]
    assert [(e['role'], e['cash'], e['paid']) for e in inputs['payment_record']] == [('carried', '600.00', '600.00')]
    assert [row['paid_total'] for row in inputs['paid_advances']] == ['600.00']


@pytest.mark.engine_m4_19
@pytest.mark.no_db
@pytest.mark.asyncio
async def test_the_feeder_reads_the_payments_of_a_property_once_whatever_the_number_of_owners_and_payments():
    from datetime import date
    from types import SimpleNamespace

    from app.repositories.weg_payment_year_repo import WegPaymentYearRepository
    from tests.test_weg_payment_transition import _row

    class Session:
        def __init__(self, rows):
            self.rows, self.queries = rows, []

        async def execute(self, statement, params=None):
            sql = str(statement)
            self.queries.append(sql)
            return SimpleNamespace(all=lambda: self.rows if 'FROM payment p' in sql else [], first=lambda: None)

        async def scalar(self, statement, params=None):
            self.queries.append(str(statement))

    counts = []
    for owners, payments in ((2, 1), (60, 12)):
        rows = []
        for index in range(owners):
            for month in range(1, payments + 1):
                row = _row(HV, '100.00', f'2026-{month:02d}-05', (2026, month))
                row.owner_profile_id = uuid.UUID(int=1000 + index)
                rows.append(row)
        session = Session(rows)
        record = await WegPaymentYearRepository(session, uuid.uuid4()).payment_record(
            uuid.uuid4(), date(2026, 1, 1), date(2026, 12, 31), previous=None, unit_owners={}, plan_soll={},
            scope_id=None, mandate_id=None, run_id=None)
        # The payments are read once; the statements of the reserve are read once too (#1118): a constant number of reads
        # however many owners and payments there are.
        assert sum('FROM payment p' in query for query in session.queries) == 1
        counts.append(len(session.queries))
        assert (len(record.entries), len(record.payers)) == (owners * payments, owners)
    assert counts[0] == counts[1]
