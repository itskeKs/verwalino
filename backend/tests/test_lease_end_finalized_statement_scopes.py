"""A lease end before a finalized statement of any Abrechnungskreis is refused (#977), whoever asks.

The statement of 2025 froze twelve advances of 100.00 (1.200,00) in one of two scopes; the lease ends on 31.12.2025.
Ending it on 30.09.2025 would take October to December out of the lease and change what the statement credited.
The clerk reads both scopes; the administrator holds no scope grant, so row security hides the statement from them
(0034) and the request selects no scope, which `lease_frozen_advance_credits` (0216) needs to see it. Red on main:
the clerk gets a 409 whose body is the scope-required text instead of the refusal, the others get 200.
"""
import asyncio
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.repositories.lease_agreement_repo import LeaseAgreementRepository
from tests.conftest import APP_RW_URL, MIGRATOR_URL
from tests.test_financial_scope_boundary import scope_seed as scope_seed, worker_tenant as worker_tenant  # noqa: F401
from tests.test_frozen_advance_credits_across_scopes import HK, NK, freeze_statement, frozen
from tests.test_property_source_enforcement import synthetic_enforcement
from tests.test_reversed_advance_frozen_months import months, paid
from tests.test_scoped_account_statements import add_payments, client, fetch, mutate, prepared_scopes
from tests.test_weg_finalize_previous_correction_draft import hold_lock, wait_for

pytestmark = pytest.mark.asyncio

REFUSAL = {'code': 'lease_end_conflicts_finalized_statement', 'message':
           'Das Mietende würde Vorauszahlungen der finalisierten Abrechnung vom 01.01.2025 bis 31.12.2025 ändern.'}


async def world(session, seed, frozen_in, *, kind=NK, changes=None, frozen_amounts=None, **run):
    """Twelve advances of 100.00 for 2025; the lease ends on 31.12.2025; the statement of the year froze them all."""
    ids = await paid(session, seed, kind, changes)
    await mutate(text('UPDATE lease_agreement SET valid_to=:end WHERE id=:lease'), {**ids, 'end': date(2026, 1, 1)})
    await freeze_statement(ids, frozen_in, '2025-01-01', '2025-12-31',
                           months(1, 12) if frozen_amounts is None else frozen_amounts,
                           kind=kind, lease_end='2025-12-31', **run)
    return ids


async def patch_end(ids, actor, end):
    async with client(ids, actor) as api:
        return await api.patch(f"/api/leases/{ids['lease']}", json={'valid_to': end})


async def lease_end(ids):
    return await fetch('SELECT CAST(valid_to AS text) FROM lease_agreement WHERE id=:lease', ids)


@pytest.mark.parametrize('frozen_in', ['scope', 'second_scope', None])
@pytest.mark.parametrize('actor', ['clerk', 'actor'])  # the clerk reads both scopes, the administrator holds no grant
@pytest.mark.parametrize('kind', [NK, HK])
async def test_a_lease_end_before_the_finalized_statement_is_refused(migrator_session, scope_seed, frozen_in, actor, kind):
    ids = await world(migrator_session, scope_seed, frozen_in, kind=kind)
    answer = await patch_end(ids, actor, '2025-09-30')
    assert (answer.status_code, answer.json().get('detail')) == (409, REFUSAL), answer.text
    assert await lease_end(ids) == '2026-01-01'


@pytest.mark.parametrize('frozen_in', ['scope', 'second_scope'])
@pytest.mark.parametrize('actor', ['clerk', 'actor'])
@pytest.mark.parametrize('end', ['2025-12-31', '2026-03-31'])
async def test_a_lease_end_on_or_after_the_statement_is_allowed(migrator_session, scope_seed, frozen_in, actor, end):
    ids = await world(migrator_session, scope_seed, frozen_in)
    answer = await patch_end(ids, actor, end)
    assert answer.status_code == 200, answer.text


async def test_a_clerk_without_a_grant_for_the_scope_of_the_statement_is_refused_too(migrator_session, scope_seed):
    ids = await world(migrator_session, scope_seed, 'second_scope')
    await mutate(text('UPDATE scope_grant SET revoked_at=now(),revoked_by=:actor WHERE organization_id=:org AND user_id=:clerk AND scope_id=:second_scope AND revoked_at IS NULL'), ids)
    answer = await patch_end(ids, 'clerk', '2025-09-30')
    assert (answer.status_code, answer.json().get('detail')) == (409, REFUSAL), answer.text


@pytest.mark.parametrize('kind', [NK, HK])
@pytest.mark.parametrize('removed,frozen_october,expected', [
    ([('100.00', None), ('40.00', 'refund')], '60.00', 409),
    ([('30.00', None), ('40.00', 'refund')], '-10.00', 409),
    ([('100.00', None), ('100.00', 'refund')], '0.00', 200),
    ([('100.00', 'reversed')], None, 200),
    ([], None, 200),
])
async def test_a_lease_end_compares_the_net_credit_of_each_removed_bucket(
        migrator_session, scope_seed, kind, removed, frozen_october, expected):
    # September stays credited. Only the October bucket can change: 60, -10 or 0 euros.
    credits = months(1, 9)
    if frozen_october is not None:
        credits[2025, 10] = frozen_october
    ids = await world(migrator_session, scope_seed, 'second_scope', kind=kind,
        changes={10: removed, 11: [], 12: []}, frozen_amounts=credits)
    answer = await patch_end(ids, 'actor', '2025-09-30')
    assert answer.status_code == expected, answer.text
    if expected == 409:
        assert answer.json()['detail'] == REFUSAL
    assert await lease_end(ids) == ('2026-01-01' if expected == 409 else '2025-10-01')


async def test_offsetting_months_cannot_hide_changes_to_finalized_buckets(migrator_session, scope_seed):
    # The October advance and November refund net to zero over the period, but both month credits would change.
    ids = await world(migrator_session, scope_seed, 'scope',
        changes={11: [('100.00', 'refund')], 12: []}, frozen_amounts={**months(1, 10), (2025, 11): '-100.00'})
    answer = await patch_end(ids, 'actor', '2025-09-30')
    assert (answer.status_code, answer.json().get('detail')) == (409, REFUSAL), answer.text
    assert await lease_end(ids) == '2026-01-01'


@pytest.mark.parametrize('attribution', ['combined_amount', 'unallocated_amount'])
async def test_offsetting_attributions_cannot_hide_a_finalized_october_credit(migrator_session, scope_seed, attribution):
    # A 100 euro advance offsets an operating refund inside one bucket. The finalized breakdown still has
    # +100 euros of combined or unallocated credit and -100 euros of operating credit to protect.
    ids = await paid(migrator_session, scope_seed, NK, {10: [('100.00', None), ('100.00', 'refund')], 11: [], 12: []})
    await mutate(text("UPDATE lease_agreement SET valid_to='2026-01-01' WHERE id=:lease"), ids)
    await freeze_statement(ids, 'second_scope', '2025-01-01', '2025-12-31', {(2025, 10): '0.00'}, payload={'inputs': {
        'advance_payments_source': 'DERIVED',
        'lease_periods': [{'lease_agreement_id': str(ids['lease']), 'from': '2024-01-01', 'to': '2025-12-31'}],
        'advance_payment_credits': [{'year': 2025, 'month': 10, 'amount': '0.00', attribution: '100.00'}],
    }})
    answer = await patch_end(ids, 'actor', '2025-09-30')
    assert (answer.status_code, answer.json().get('detail')) == (409, REFUSAL), answer.text
    assert await lease_end(ids) == '2026-01-01'


async def test_an_ambiguous_partial_month_names_the_period_and_missing_booking_history(migrator_session, scope_seed):
    # These retained records have no booking timestamps. October 2–16 could have frozen one cent with either
    # two or three cents already booked. October 2 alone preserves one cent in the former case only.
    ids = await paid(migrator_session, scope_seed, NK, {10: [('0.02', None), ('0.01', None)]})
    await mutate(text("UPDATE lease_agreement SET valid_to='2026-01-01' WHERE id=:lease"), ids)
    await freeze_statement(ids, 'second_scope', '2025-10-02', '2025-10-16', {(2025, 10): '0.01'}, lease_end='2025-12-31')
    response = await patch_end(ids, 'actor', '2025-10-02')
    assert response.status_code == 409, response.text
    assert response.json()['detail'] == {'code': 'lease_end_conflicts_finalized_statement', 'message':
        'Die Buchungshistorie der finalisierten Abrechnung vom 02.10.2025 bis 16.10.2025 ist unvollständig. '
        'Änderungen der Vorauszahlungen lassen sich daher nicht sicher prüfen.'}
    assert await lease_end(ids) == '2026-01-01'


async def test_an_absent_frozen_lease_span_cannot_be_substituted_with_the_live_end(migrator_session, scope_seed):
    ids = await paid(migrator_session, scope_seed, NK, {10: [('0.02', None)]})
    await mutate(text("UPDATE lease_agreement SET valid_to='2025-10-03' WHERE id=:lease"), ids)
    # A previous edit left the current end on October 2. Treating that as the original lease span would make both
    # ends seem fully covered. Only the October 1–16 credit survives, so the guard cannot establish that.
    await freeze_statement(ids, 'second_scope', '2025-10-01', '2025-10-16', {(2025, 10): '0.01'}, payload={'inputs': {
        'advance_payments_source': 'DERIVED', 'advance_payment_credits': [{'year': 2025, 'month': 10, 'amount': '0.01'}],
    }})
    answer = await patch_end(ids, 'actor', '2025-10-01')
    assert answer.status_code == 409, answer.text
    assert 'vom 01.10.2025 bis 16.10.2025 ist unvollständig' in answer.json()['detail']['message']
    assert await lease_end(ids) == '2025-10-03'


async def test_a_whole_credited_month_remains_unchanged_without_its_original_lease_end(migrator_session, scope_seed):
    ids = await paid(migrator_session, scope_seed, NK, {month: [] for month in range(2, 13)})
    await freeze_statement(ids, 'second_scope', '2025-01-01', '2025-12-31', {(2025, 1): '100.00'}, payload={'inputs': {
        'advance_payments_source': 'DERIVED',
        'lease_periods': [{'lease_agreement_id': str(ids['lease']), 'from': '2024-01-01'}],
        'advance_payment_credits': [{'year': 2025, 'month': 1, 'amount': '100.00'}],
    }})
    # Every old lease span that can credit January covers some of it. The statement covers all of those days,
    # so both the old and new lease spans credit the whole booked January amount.
    answer = await patch_end(ids, 'actor', '2025-09-30')
    assert answer.status_code == 200, answer.text
    assert await lease_end(ids) == '2025-10-01'


async def test_the_reader_omits_booking_amounts_outside_every_relevant_window(migrator_session, scope_seed):
    ids = await paid(migrator_session, scope_seed, NK, {10: [('123.45', None)]})
    await freeze_statement(ids, 'second_scope', '2025-01-01', '2025-06-30',
        {**months(1, 6), (2025, 10): '0.00'}, lease_end=None)
    engine = create_async_engine(APP_RW_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("SELECT set_config('app.current_org_id',:org,true), "
                                          "set_config('app.current_user_id',:actor,true)"),
                                     {key: str(ids[key]) for key in ('org', 'actor')})
            rows = (await connection.execute(text("SELECT period_month,bookings FROM lease_end_credit_inputs("
                ":org,:lease,DATE '2025-05-31')"), ids)).all()
            assert all(month != 10 or not booking for month, booking in rows)
    finally:
        await engine.dispose()


async def test_an_unknown_finalization_time_does_not_exclude_a_possible_prior_window(migrator_session, scope_seed):
    ids = await paid(migrator_session, scope_seed, NK, {10: [('100.00', None)]})
    # A late October advance may have been reconciled by the earlier calendar statement while the October
    # statement was still active. The later statement never occupied October by itself.
    await freeze_statement(ids, 'scope', '2025-10-01', '2025-12-31', {(2025, 10): '0.00'}, superseded=True, lease_end=None)
    await freeze_statement(ids, 'second_scope', '2025-01-01', '2025-06-30', {(2025, 10): '100.00'},
                           lease_end=None, has_finalized_at=False)
    answer = await patch_end(ids, 'actor', '2025-05-31')
    assert answer.status_code == 409, answer.text
    assert 'vom 01.01.2025 bis 30.06.2025 ist unvollständig' in answer.json()['detail']['message']


@pytest.mark.parametrize('engine,receipt,refund,status', [
    ('m3.4.0', '0.03', '0.01', 'changed'),
    ('m3.5.0', '0.03', '0.01', 'incomplete'),
    ('m3.5.0', '0.04', '0.02', 'unchanged'),
    ('m3.6.0', '0.03', '0.01', 'unchanged'),
    ('m3.6.0', '0.04', '0.01', 'changed'),
    # From m3.6.0 on only the all-scope basis is read, whatever the number of digits of the minor.
    ('m3.10.0', '0.03', '0.01', 'unchanged'),
    ('m3.10.0', '0.04', '0.01', 'changed'),
    ('m3.12.0', '0.03', '0.01', 'unchanged'),
])
async def test_historical_scope_bases_must_agree_on_whether_the_frozen_cent_changes(
        migrator_session, scope_seed, monkeypatch, engine, receipt, refund, status):
    ids = await prepared_scopes(migrator_session, scope_seed)
    booking = {'type': NK, 'month': 10, 'value_date': date(2025, 10, 1),
               'booked_at': datetime(2025, 10, 1, tzinfo=timezone.utc)}
    await add_payments(ids, {**booking, 'amount': receipt, 'bank': ids['bank'], 'scope': ids['scope']},
                       {**booking, 'amount': refund, 'direction': 'OUT'})
    await freeze_statement(ids, 'scope', '2025-10-02', '2025-10-16', {(2025, 10): '0.01'},
                           lease_end=None, engine_version=engine)
    # 3 cents in this scope and 2 cents across scopes both originally credit 1 cent. With October 2 as the end,
    # 3 cents credit 2 cents, while 2 cents still credit 1 cent. A scoped booking of 4 cents would originally
    # credit 2 cents, so in that case the frozen 1 cent establishes the cross-scope basis even on m3.5.0.
    if status != 'incomplete':
        async def unneeded(*args, **kwargs):
            pytest.fail('A conclusive result does not need additional historical evidence')

        monkeypatch.setattr(LeaseAgreementRepository, 'incompatible_end_credit_bases', unneeded)
    answer = await patch_end(ids, 'actor', '2025-10-02')
    assert answer.status_code == (200 if status == 'unchanged' else 409), answer.text
    if status != 'unchanged':
        message = answer.json()['detail']['message']
        assert 'vom 02.10.2025 bis 16.10.2025' in message
        assert ('Buchungshistorie' in message) is (status == 'incomplete')


@pytest.mark.parametrize('version,minor', [('m3.9.0', 9), ('m3.10.0', 10), ('m3.12.0', 12), ('m3.123.0', 123)])
async def test_the_reader_reads_an_engine_minor_of_any_number_of_digits(migrator_session, scope_seed, version, minor):
    # The pattern of 0242 matched one digit, so m3.10.0 read as an unknown minor and every edit was refused (#1367).
    ids = await world(migrator_session, scope_seed, 'second_scope', engine_version=version)
    engine = create_async_engine(APP_RW_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("SELECT set_config('app.current_org_id',:org,true), "
                                          "set_config('app.current_user_id',:actor,true)"),
                                     {key: str(ids[key]) for key in ('org', 'actor')})
            assert (await connection.execute(text("SELECT DISTINCT engine_minor FROM lease_end_credit_inputs("
                ":org,:lease,DATE '2025-09-30')"), ids)).scalars().all() == [minor]
    finally:
        await engine.dispose()
    answer = await patch_end(ids, 'actor', '2025-09-30')
    assert (answer.status_code, answer.json().get('detail')) == (409, REFUSAL), answer.text


async def test_heating_and_operating_credits_share_a_historical_scope_basis(migrator_session, scope_seed):
    ids = await prepared_scopes(migrator_session, scope_seed)
    booking = {'month': 10, 'value_date': date(2025, 10, 1), 'booked_at': datetime(2025, 10, 1, tzinfo=timezone.utc)}
    await add_payments(ids,
        {**booking, 'type': NK, 'amount': '0.03', 'bank': ids['bank'], 'scope': ids['scope']},
        {**booking, 'type': NK, 'amount': '0.01', 'direction': 'OUT'},
        {**booking, 'type': HK, 'amount': '0.04', 'bank': ids['bank'], 'scope': ids['scope']},
        {**booking, 'type': HK, 'amount': '0.02', 'direction': 'OUT'})
    await freeze_statement(ids, 'scope', '2025-10-02', '2025-10-16', {(2025, 10): '0.01'},
                           heating_credits={(2025, 10): '0.01'}, lease_end=None, engine_version='m3.5.0')
    # The heating component could have frozen one cent only on the all-scope basis. The same reader
    # fed the operating component, whose frozen cent alone cannot distinguish the two bases.
    answer = await patch_end(ids, 'actor', '2025-10-02')
    assert answer.status_code == 200, answer.text


@pytest.mark.parametrize('september_scope', ['outside', 'same', 'unknown_booking'])
async def test_an_unchanged_month_can_corroborate_a_signed_historical_credit(
        migrator_session, scope_seed, seed_data, september_scope):
    ids = await prepared_scopes(migrator_session, scope_seed)
    booked_at = datetime(2025, 10, 1, tzinfo=timezone.utc)
    selected = {'bank': ids['bank'], 'scope': ids['scope']}
    paid_september = {} if september_scope == 'outside' else selected
    september_booked_at = None if september_scope == 'unknown_booking' else booked_at
    await add_payments(ids,
        {**paid_september, 'type': NK, 'amount': '1.00', 'month': 9, 'booked_at': september_booked_at},
        {**selected, 'type': NK, 'amount': '0.02', 'month': 10, 'direction': 'OUT', 'booked_at': booked_at},
        {'type': NK, 'amount': '0.01', 'month': 10, 'booked_at': booked_at})
    if september_scope == 'unknown_booking':
        # If the uncertain receipt was booked, the scoped total is 1 euro. Otherwise the all-scope total is 1 euro.
        await add_payments(ids, {'type': NK, 'amount': '1.00', 'month': 9, 'booked_at': booked_at})
    await freeze_statement(ids, 'scope', '2025-09-01', '2025-10-15', {(2025, 9): '1.00', (2025, 10): '-0.01'},
                           lease_end=None, engine_version='m3.5.0')
    # Both signed bases froze -1 cent in October. Shortening would reallocate the selected scope's full refund
    # (2 cents) but keeps the all-scope net (1 cent). September can establish whether the latter was used.
    answer = await patch_end(ids, 'actor', '2025-10-02')
    assert answer.status_code == (200 if september_scope == 'outside' else 409), answer.text
    if september_scope != 'outside':
        assert 'vom 01.09.2025 bis 15.10.2025 ist unvollständig' in answer.json()['detail']['message']
        return

    await mutate(text("UPDATE membership SET role='READ_ONLY' WHERE organization_id=:org AND user_id=:clerk"), ids)
    engine = create_async_engine(APP_RW_URL)
    try:
        async with engine.begin() as connection:
            async def context(org, actor):
                await connection.execute(text("SELECT set_config('app.current_org_id',:org,true), "
                                              "set_config('app.current_user_id',:actor,true)"),
                                         {'org': str(org), 'actor': str(actor)})

            async def corroborate(window=1, formats=None):
                return (await connection.execute(text("SELECT * FROM lease_end_credit_inputs("
                    ":org,:lease,DATE '2025-10-02',:window,:formats)"),
                    {**ids, 'window': window, 'formats': formats or
                     ['all:attributed', 'scoped:attributed', 'scoped:signed']})).mappings().all()

            await context(ids['org'], ids['actor'])
            direct = (await connection.execute(text("SELECT period_month FROM lease_end_credit_inputs("
                ":org,:lease,DATE '2025-10-02')"), ids)).scalars().all()
            assert set(direct) == {10}
            row, = await corroborate()
            assert {key: value for key, value in row.items() if value is not None} == {
                'window_number': 1, 'incompatible_formats': ['scoped:attributed', 'scoped:signed']}
            assert await corroborate(window=2) == []
            assert await corroborate(formats=['all:attributed']) == []

            await context(ids['org'], ids['clerk'])
            assert await corroborate() == []
            await context(seed_data['org_b_id'], seed_data['user_b_admin_id'])
            assert await corroborate() == []
    finally:
        await engine.dispose()


async def test_unchanged_january_heating_can_corroborate_the_october_operating_basis(migrator_session, scope_seed):
    ids = await prepared_scopes(migrator_session, scope_seed)
    booked_at = datetime(2025, 10, 1, tzinfo=timezone.utc)
    selected = {'bank': ids['bank'], 'scope': ids['scope']}
    await add_payments(ids,
        {**selected, 'type': HK, 'month': 1, 'amount': '0.04', 'booked_at': booked_at},
        {'type': HK, 'month': 1, 'amount': '0.02', 'direction': 'OUT', 'booked_at': booked_at},
        {**selected, 'type': NK, 'month': 10, 'amount': '0.02', 'booked_at': booked_at},
        {'type': NK, 'month': 10, 'amount': '0.02', 'direction': 'OUT', 'booked_at': booked_at})
    await freeze_statement(ids, 'scope', '2025-01-01', '2025-10-15', {(2025, 10): '0.00'},
                           heating_credits={(2025, 1): '0.02'}, lease_end=None, engine_version='m3.5.0')
    answer = await patch_end(ids, 'actor', '2025-10-02')
    assert answer.status_code == 200, answer.text


@pytest.mark.parametrize('engine,incomplete', [('m3.1.0', False), ('m3.4.0', False), ('m3.5.0', True)])
async def test_historical_unsigned_and_signed_inputs_use_their_own_cent_basis(
        migrator_session, scope_seed, engine, incomplete):
    ids = await prepared_scopes(migrator_session, scope_seed)
    booking = {'type': NK, 'month': 10, 'value_date': date(2025, 10, 1), 'bank': ids['bank'], 'scope': ids['scope'],
               'booked_at': datetime(2025, 10, 1, tzinfo=timezone.utc)}
    await add_payments(ids, {**booking, 'amount': '0.04'}, {**booking, 'amount': '0.01', 'direction': 'OUT'})
    await freeze_statement(ids, 'scope', '2025-10-04', '2025-10-11', {(2025, 10): '0.01'},
                           lease_end=None, engine_version=engine)
    # The original window credited 1 cent under both rules. On October 4 the gross basis credits 2 cents,
    # but the signed basis still credits 1 cent. The unsigned reader treated even a standalone OUT as gross.
    answer = await patch_end(ids, 'actor', '2025-10-04')
    assert answer.status_code == 409, answer.text
    assert ('Buchungshistorie' in answer.json()['detail']['message']) is incomplete


@pytest.mark.parametrize('case', ['january', 'empty', 'annual', 'before_lease_proration'])
async def test_legacy_proven_invariance_does_not_require_booking_times_or_amounts(migrator_session, scope_seed, case):
    ids = await prepared_scopes(migrator_session, scope_seed)
    await mutate(text("UPDATE lease_agreement SET valid_to='2026-01-01' WHERE id=:lease"), ids)
    if case == 'january':
        await add_payments(ids, {'type': NK, 'month': 1, 'amount': '100.00', 'value_date': date(2025, 1, 1)})
        await freeze_statement(ids, 'second_scope', '2025-01-01', '2025-12-31', months(1, 1),
                               breakdown=False, lease_end='2025-12-31')
        last_day = '2025-09-30'
    elif case == 'empty':
        await freeze_statement(ids, 'second_scope', '2025-01-01', '2025-12-31', {}, breakdown=False,
                               payload={'inputs': {'advance_payments_source': 'DERIVED'}})
        last_day = '2025-06-30'
    elif case == 'annual':
        await add_payments(ids, {'type': NK, 'month': None, 'amount': '1200.00'})
        await freeze_statement(ids, 'second_scope', '2025-01-01', '2025-03-31', {(2025, None): '300.00'},
                               breakdown=False, lease_end='2025-12-31')
        await freeze_statement(ids, 'second_scope', '2025-04-01', '2025-12-31', {(2025, None): '900.00'},
                               breakdown=False, lease_end='2025-12-31')
        last_day = '2025-12-30'
    else:
        await add_payments(ids, {'type': NK, 'month': 10, 'amount': '100.00', 'value_date': date(2025, 10, 1)})
        await freeze_statement(ids, 'second_scope', '2025-01-01', '2025-12-31', {(2025, 10): '100.00'},
                               breakdown=False, lease_end='2025-12-31', engine_version='m3.1.0')
        last_day = '2025-09-30'

    engine = create_async_engine(APP_RW_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("SELECT set_config('app.current_org_id',:org,true), "
                                          "set_config('app.current_user_id',:actor,true)"),
                                     {key: str(ids[key]) for key in ('org', 'actor')})
            assert (await connection.execute(text("SELECT * FROM lease_end_credit_inputs(:org,:lease,:last_day)"),
                {**ids, 'last_day': date.fromisoformat(last_day)})).all() == []
    finally:
        await engine.dispose()
    answer = await patch_end(ids, 'actor', last_day)
    assert answer.status_code == 200, answer.text


@pytest.mark.parametrize('run', [{'superseded': True}, {'source': 'MANUAL'}, {'status': 'draft'}])
async def test_an_inactive_or_manual_statement_does_not_block_the_lease_end(migrator_session, scope_seed, run):
    ids = await world(migrator_session, scope_seed, 'second_scope', **run)
    answer = await patch_end(ids, 'clerk', '2025-09-30')
    assert answer.status_code == 200, answer.text
    assert await lease_end(ids) == '2025-10-01'


async def test_another_organization_cannot_probe_the_lease_period_with_an_end_edit(migrator_session, scope_seed, client_b_admin):
    ids = await world(migrator_session, scope_seed, 'second_scope')
    response = await client_b_admin.patch(f"/api/leases/{ids['lease']}", json={'valid_to': '2025-09-30'})
    assert response.status_code == 404
    assert await lease_end(ids) == '2026-01-01'


async def test_the_period_and_aggregate_reader_requires_live_write_access_to_the_lease(migrator_session, scope_seed, seed_data):
    ids = await world(migrator_session, scope_seed, 'second_scope', changes={10: [('100.00', None), ('40.00', 'refund')]})
    await mutate(text("UPDATE membership SET role='READ_ONLY' WHERE organization_id=:org AND user_id=:clerk"), ids)
    engine = create_async_engine(APP_RW_URL)
    try:
        async with engine.begin() as connection:
            async def context(org, actor):
                await connection.execute(text("SELECT set_config('app.current_org_id',:org,true), "
                                              "set_config('app.current_user_id',:actor,true)"),
                                         {'org': str(org), 'actor': str(actor)})

            async def inputs(org=ids['org'], lease=ids['lease']):
                return await connection.execute(text('SELECT * FROM lease_end_credit_inputs(:org,:lease,:last_day)'),
                    {'org': org, 'lease': lease, 'last_day': date(2025, 9, 30)})

            await context(ids['org'], ids['actor'])
            result = await inputs()
            assert tuple(result.keys()) == ('window_number', 'window_start', 'window_end', 'payment_type', 'lease_start',
                'lease_end', 'period_year', 'period_month', 'credit', 'legacy_total', 'bookings', 'prior_credits',
                'incomplete', 'prior_incomplete', 'span_incomplete', 'withdrawn', 'engine_minor', 'scoped_basis',
                'attribution_recorded', 'mode_incomplete', 'incompatible_formats')
            rows = result.all()
            assert {(row.window_start, row.window_end, row.payment_type) for row in rows} == {
                (date(2025, 1, 1), date(2025, 12, 31), NK)}
            assert {row.period_month for row in rows} == {10, 11, 12}
            assert all(row.legacy_total is None for row in rows)
            assert (await inputs(lease=ids['excluded_lease'])).all() == []

            await context(seed_data['org_b_id'], seed_data['user_b_admin_id'])
            assert (await inputs()).all() == []
            assert (await inputs(org=seed_data['org_b_id'])).all() == []

            await context(ids['org'], seed_data['user_b_admin_id'])
            assert (await inputs()).all() == []

            await context(ids['org'], ids['clerk'])
            assert (await inputs()).all() == []
    finally:
        await engine.dispose()


async def test_the_reader_hides_a_qualifying_lease_without_source_access(migrator_session, scope_seed):
    ids = await world(migrator_session, scope_seed, 'second_scope')
    engine = create_async_engine(APP_RW_URL)
    try:
        async def inputs():
            async with engine.begin() as connection:
                await connection.execute(text("SELECT set_config('app.current_org_id',:org,true), "
                                              "set_config('app.current_user_id',:actor,true)"),
                                         {key: str(ids[key]) for key in ('org', 'actor')})
                return (await connection.execute(text("SELECT * FROM lease_end_credit_inputs(:org,:lease,DATE '2025-09-30')"), ids)).all()

        assert await inputs()
        async with synthetic_enforcement(scope_seed):
            assert await inputs() == []
            assert (await patch_end(ids, 'actor', '2025-09-30')).status_code == 404
        assert await lease_end(ids) == '2026-01-01'
    finally:
        await engine.dispose()


async def test_a_lease_end_waits_for_a_concurrent_statement_to_finalize(migrator_session, scope_seed):
    ids = await paid(migrator_session, scope_seed, NK)
    engine = create_async_engine(MIGRATOR_URL)
    task = None
    try:
        async with engine.begin() as holder:
            blocker = await hold_lock(holder, ids['org'])
            task = asyncio.create_task(patch_end(ids, 'actor', '2025-09-30'))
            await wait_for(holder, blocker, 1)
            # Insert the same finalized row under the shared lock that a finalizer holds. The PATCH must read it
            # after that lock releases, even when the caller has no scope grant.
            await freeze_statement(ids, 'second_scope', '2025-01-01', '2025-12-31', months(1, 12), lease_end=None)
        answer = await asyncio.wait_for(task, timeout=10)
        assert (answer.status_code, answer.json().get('detail')) == (409, REFUSAL), answer.text
        assert await lease_end(ids) is None
    finally:
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await engine.dispose()


# What the guard can reach from a lease PATCH, which selects no scope (evidence, not the fix).
@pytest.mark.parametrize('actor,visible_runs', [('clerk', 1), ('actor', 0)])
async def test_evidence_the_runs_row_security_shows_a_request_without_a_selected_scope(
        migrator_session, scope_seed, actor, visible_runs):
    ids = await world(migrator_session, scope_seed, 'second_scope')
    (_, rows), count = await frozen(ids, scope=None, user=actor,
                                    reading='SELECT count(*) FROM settlement_run WHERE lease_agreement_id=:lease')
    assert (count, rows) == (visible_runs, [])


async def test_evidence_the_definer_function_needs_a_scope_the_caller_may_read(migrator_session, scope_seed):
    ids = await world(migrator_session, scope_seed, 'second_scope')
    (_, rows), _ = await frozen(ids, scope=ids['scope'], user='actor', reading='SELECT count(*) FROM lease_agreement WHERE id=:lease')
    assert rows == []
    (_, rows), _ = await frozen(ids, scope=ids['scope'], user='clerk', reading='SELECT count(*) FROM lease_agreement WHERE id=:lease')
    assert len(rows) == 1
