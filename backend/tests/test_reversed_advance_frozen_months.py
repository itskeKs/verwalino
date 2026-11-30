"""An advance reversed after another statement froze its month is taken from the statement derived next (#966).

Twelve advances of 100.00 were paid for 2025. A statement for July to December was finalized and froze 600.00 of them.
When the advance of July is reversed afterwards, the payment and its Storno both drop out of the booked advances, so
the month used to show nothing and the 100.00 stayed credited: the statement for January to June credited 600.00
where 500.00 is right, and the two together 1.200,00 against 1.100,00 paid. The finalized statement is never
recomputed. The statements below are inserted as `finalize` leaves them (`freeze_statement` of the test of #805), in
the same Abrechnungskreis as the statement under test or in the other one, and the amounts are derived by hand in the
comments from the rule that the credits of all the statements of a lease add up to what was paid.
"""
import uuid
from datetime import date
from decimal import Decimal

import pytest

from tests.test_financial_scope_boundary import scope_seed as scope_seed, worker_tenant as worker_tenant  # noqa: F401
from tests.test_frozen_advance_credits_across_scopes import HK, NK, credit, derive, freeze_statement
from tests.test_scoped_account_statements import add_payments, client, fetch, prepared_scopes

pytestmark = pytest.mark.asyncio

KINDS = pytest.mark.parametrize('kind', [NK, HK])
FROZEN_IN = pytest.mark.parametrize('frozen_in', ['second_scope', 'scope'])  # the other Abrechnungskreis, then the same one
D = Decimal


def months(first, last, amount='100.00'):
    return {(2025, month): amount for month in range(first, last + 1)}


async def paid(session, seed, kind, changes=None):
    """The lease with one advance of 100.00 for each month of 2025 on the first scope's account.

    `changes` maps a month to what was booked for it instead: a list of (amount, how) with how None for an advance,
    'reversed' for an advance that was reversed afterwards (the payment and its Storno), 'refund' for a payment back.
    """
    ids = await prepared_scopes(session, seed)
    booked = {month: [('100.00', None)] for month in range(1, 13)}
    booked.update(changes or {})
    rows = []
    for month, entries in booked.items():
        for amount, how in entries:
            row = {'amount': amount, 'type': kind, 'month': month, 'value_date': date(2025, month, 1),
                   'bank': ids['bank'], 'scope': ids['scope'], 'direction': 'OUT' if how == 'refund' else 'IN'}
            if how == 'reversed':
                original, storno = uuid.uuid4(), uuid.uuid4()
                rows += [{**row, 'id': original, 'reversed_by': storno},
                         {**row, 'id': storno, 'direction': 'OUT', 'reverses': original}]
            else:
                rows.append(row)
    await add_payments(ids, *rows)
    return ids


async def credit_of(ids, start, end, kind):
    async with client(ids) as api:
        return await credit(api, ids, 'scope', start, end, kind)


# ---------------------------------------------------------------------------
# The user check of the issue.
# ---------------------------------------------------------------------------
@FROZEN_IN
@KINDS
async def test_a_reversed_advance_is_taken_from_the_statement_that_follows_the_one_that_froze_its_month(
        migrator_session, scope_seed, kind, frozen_in):
    ids = await paid(migrator_session, scope_seed, kind, {7: [('100.00', 'reversed')]})
    # July to December froze 6 x 100.00 while July's advance still stood; it was reversed afterwards.
    run = await freeze_statement(ids, frozen_in, '2025-07-01', '2025-12-31', months(7, 12), kind=kind)
    fingerprint = 'SELECT md5(settlement_run::text) FROM settlement_run WHERE id=:run'
    before = await fetch(fingerprint, {**ids, 'run': run})
    # Paid: 12 x 100.00 and July's reversed = 1.100,00, of which July to December froze 600,00: January to June credits
    # 500,00, its own 6 x 100,00 less the 100,00 that July holds against nothing, not 600,00.
    assert await credit_of(ids, '2025-01-01', '2025-06-30', kind) == D('500.00')
    # The finalized statement is the same row as before, byte for byte.
    assert await fetch(fingerprint, {**ids, 'run': run}) == before


@KINDS
@pytest.mark.parametrize('start,end,frozen,paid_in_window', [
    ('2025-07-01', '2025-12-31', months(7, 12), '500.00'),   # July to December: 6 x 100,00 and July reversed
    ('2025-01-01', '2025-12-31', months(1, 12), '1100.00'),  # the whole year: 12 x 100,00 and July reversed
])
async def test_a_later_statement_of_the_same_days_in_the_other_scope_takes_the_reversed_advance_back(
        migrator_session, scope_seed, kind, start, end, frozen, paid_in_window):
    ids = await paid(migrator_session, scope_seed, kind, {7: [('100.00', 'reversed')]})
    await freeze_statement(ids, 'second_scope', start, end, frozen, kind=kind)
    # The first statement froze July's 100,00; of that month nothing was paid in the end: -100,00 where 0,00 was
    # credited. The API accepts a negative credit: a refund gives one today, and the balance subtracts it.
    second = await credit_of(ids, start, end, kind)
    assert second == D('-100.00')
    assert sum(D(amount) for amount in frozen.values()) + second == D(paid_in_window)


# ---------------------------------------------------------------------------
# What is reconciled and what is not.
# ---------------------------------------------------------------------------
@FROZEN_IN
@pytest.mark.parametrize('again,expected', [
    ('100.00', '600.00'),   # paid again in full: nothing to take back
    ('70.00', '570.00'),    # 70,00 net against 100,00 frozen: -30,00
    ('130.00', '630.00'),   # 130,00 net against 100,00 frozen: +30,00
])
async def test_a_reversal_followed_by_a_new_payment_for_the_month_reconciles_the_difference(
        migrator_session, scope_seed, frozen_in, again, expected):
    ids = await paid(migrator_session, scope_seed, NK, {7: [('100.00', 'reversed'), (again, None)]})
    await freeze_statement(ids, frozen_in, '2025-07-01', '2025-12-31', months(7, 12))
    # 6 x 100,00 for January to June plus July's net less the 100,00 frozen for it; together with the 600,00 that is
    # what was paid: 11 x 100,00 and `again`.
    result = await credit_of(ids, '2025-01-01', '2025-06-30', NK)
    assert result == D(expected)
    assert D('600.00') + result == D('1100.00') + D(again)


async def test_a_reversal_of_a_month_no_statement_froze_leaves_nothing_to_reconcile(migrator_session, scope_seed):
    ids = await paid(migrator_session, scope_seed, NK, {3: [('100.00', 'reversed')]})
    await freeze_statement(ids, 'second_scope', '2025-07-01', '2025-12-31', months(7, 12))
    # March's advance was reversed and no statement froze it: January to June credits the 5 months left.
    assert await credit_of(ids, '2025-01-01', '2025-06-30', NK) == D('500.00')


async def test_a_reversal_with_no_finalized_statement_at_all_credits_what_is_left(migrator_session, scope_seed):
    ids = await paid(migrator_session, scope_seed, NK, {9: [('100.00', 'reversed')]})
    assert await credit_of(ids, '2025-07-01', '2025-12-31', NK) == D('500.00')


async def test_two_finalized_statements_that_froze_different_months_are_each_reconciled(migrator_session, scope_seed):
    ids = await paid(migrator_session, scope_seed, NK, {7: [('100.00', 'reversed')], 11: [('100.00', 'reversed')]})
    await freeze_statement(ids, 'second_scope', '2025-07-01', '2025-09-30', months(7, 9))
    await freeze_statement(ids, 'scope', '2025-10-01', '2025-12-31', months(10, 12))
    # 6 x 100,00, less 100,00 for July (the first froze it) and 100,00 for November (the second froze it): 400,00.
    # Together with the 600,00 they froze: 1.000,00 = 12 x 100,00 paid and two reversed.
    result = await credit_of(ids, '2025-01-01', '2025-06-30', NK)
    assert result == D('400.00')
    assert D('600.00') + result == D('1000.00')


@FROZEN_IN
async def test_a_refund_in_one_month_and_a_reversal_in_another_are_both_taken_from_the_statement_that_follows(
        migrator_session, scope_seed, frozen_in):
    ids = await paid(migrator_session, scope_seed, NK, {7: [('100.00', None), ('40.00', 'refund')],
                                                       9: [('100.00', 'reversed')]})
    await freeze_statement(ids, frozen_in, '2025-07-01', '2025-12-31', months(7, 12))
    # 6 x 100,00, less 40,00 for July (60,00 net against 100,00 frozen) and 100,00 for September (nothing net): 460,00.
    # Paid: 12 x 100,00 - 40,00 - 100,00 = 1.060,00 = 600,00 frozen + 460,00.
    result = await credit_of(ids, '2025-01-01', '2025-06-30', NK)
    assert result == D('460.00')
    assert D('600.00') + result == D('1060.00')


@pytest.mark.parametrize('reversed_parts,expected', [
    (['60.00', '40.00'], '500.00'),   # both parts reversed: July nets to zero, -100,00 for it
    (['60.00'], '540.00'),            # one part reversed: 40,00 net against 100,00 frozen, -60,00
])
async def test_a_month_paid_in_two_parts_that_are_reversed_is_reconciled(
        migrator_session, scope_seed, reversed_parts, expected):
    parts = [(amount, 'reversed' if amount in reversed_parts else None) for amount in ('60.00', '40.00')]
    ids = await paid(migrator_session, scope_seed, NK, {7: parts})
    await freeze_statement(ids, 'second_scope', '2025-07-01', '2025-12-31', months(7, 12))
    assert await credit_of(ids, '2025-01-01', '2025-06-30', NK) == D(expected)


async def test_a_superseded_statement_is_not_counted_twice(migrator_session, scope_seed):
    ids = await paid(migrator_session, scope_seed, NK, {7: [('100.00', 'reversed')]})
    # The first statement of July to December froze all six months; a correction of the same days replaced it after
    # July was reversed and froze the five that were left. Only the correction counts: 100,00 of July is not taken
    # back, and August to December are credited once (200,00 would be taken back if both counted).
    await freeze_statement(ids, 'second_scope', '2025-07-01', '2025-12-31', months(7, 12), superseded=True)
    await freeze_statement(ids, 'second_scope', '2025-07-01', '2025-12-31', months(8, 12))
    assert await credit_of(ids, '2025-01-01', '2025-06-30', NK) == D('600.00')


async def test_the_draft_of_another_statement_freezes_nothing(migrator_session, scope_seed):
    ids = await paid(migrator_session, scope_seed, NK, {7: [('100.00', 'reversed')]})
    await freeze_statement(ids, 'second_scope', '2025-07-01', '2025-12-31', months(7, 12), status='draft')
    # Nothing was frozen: January to June credits its own 6 x 100,00.
    assert await credit_of(ids, '2025-01-01', '2025-06-30', NK) == D('600.00')


async def test_a_negative_credit_is_derived_and_kept_on_the_draft(migrator_session, scope_seed):
    ids = await paid(migrator_session, scope_seed, NK, {7: [('100.00', 'reversed')]})
    await freeze_statement(ids, 'second_scope', '2025-07-01', '2025-12-31', months(7, 12))
    async with client(ids) as api:
        run, body = await derive(api, ids, 'scope', '2025-07-01', '2025-12-31')
        # July to December again, in the other scope: 600,00 frozen of 500,00 paid in these months.
        assert body['advance_payments_total'] == '-100.00'
        shown = await api.get(f'/api/settlements/{run}')
        assert shown.status_code == 200, shown.text
        assert shown.json()['advance_payments_total'] == '-100.00'
        assert shown.json()['advance_payments_source'] == 'DERIVED'
    stored = await fetch('SELECT advance_payments_total FROM settlement_run WHERE id=:run', {**ids, 'run': uuid.UUID(run)})
    assert stored == D('-100.00')
