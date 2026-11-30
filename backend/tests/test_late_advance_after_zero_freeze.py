"""An advance booked after a statement froze its month with 0.00 is credited by the statement derived next (#995).

Twelve advances of 100.00 were paid for 2025, February's excepted. The statement for February was finalized and
credited 0.00 for it, and the breakdown it froze lists the eleven other months with 0.00 each and has no entry for
February, which held no advance. The advance of February was booked afterwards. The statement for January used to
credit its own 100.00 and nothing for February, and no statement ever gave the payment back. The finalized statement
is never recomputed. The statements below are inserted as `finalize` leaves them (`freeze_statement` of the test of
#805), in the same Abrechnungskreis as the statement under test or in the other one, and the amounts are derived by
hand in the comments from the rule that the credits of all the statements of a lease add up to what was paid.
"""
from datetime import date
from decimal import Decimal

import pytest

from tests.test_financial_scope_boundary import scope_seed as scope_seed, worker_tenant as worker_tenant  # noqa: F401
from tests.test_frozen_advance_credits_across_scopes import NK, freeze_statement
from tests.test_reversed_advance_frozen_months import FROZEN_IN, KINDS, credit_of, paid
from tests.test_scoped_account_statements import add_payments, fetch

pytestmark = pytest.mark.asyncio
D = Decimal
FEBRUARY = ('2025-02-01', '2025-02-28')
JANUARY = ('2025-01-01', '2025-01-31')
MARCH = ('2025-03-01', '2025-03-31')
FINGERPRINT = 'SELECT md5(settlement_run::text) FROM settlement_run WHERE id=:run'


def listed(*, without=(), credited=None):
    """The breakdown of a statement: every month of 2025 with 0.00 (or what `credited` maps it to), the `without` ones
    not at all, because they held no advance when it was finalized."""
    rows = {(2025, month): '0.00' for month in range(1, 13) if month not in without}
    rows.update({(2025, month): amount for month, amount in (credited or {}).items()})
    return rows


async def book(ids, kind, month, amount, *, direction='IN'):
    """One advance (or refund) for `month` of 2025 booked now, on the first scope's account."""
    await add_payments(ids, {'amount': amount, 'type': kind, 'month': month, 'value_date': date(2025, month, 1),
                             'bank': ids['bank'], 'scope': ids['scope'], 'direction': direction})


async def zero_february(ids, frozen_in, kind=NK):
    """The statement for February finalized while no advance was booked for it: 0.00, February not listed."""
    return await freeze_statement(ids, frozen_in, *FEBRUARY, listed(without=(2,)), kind=kind)


# ---------------------------------------------------------------------------
# The user check of the issue.
# ---------------------------------------------------------------------------
@FROZEN_IN
@KINDS
async def test_an_advance_booked_after_the_month_froze_at_zero_is_credited_by_the_next_statement(
        migrator_session, scope_seed, kind, frozen_in):
    ids = await paid(migrator_session, scope_seed, kind, {2: []})          # 11 x 100.00, February unpaid
    run = await zero_february(ids, frozen_in, kind)
    before = await fetch(FINGERPRINT, {**ids, 'run': run})
    await book(ids, kind, 2, '100.00')                                      # February's advance, booked afterwards

    # Paid for January and February: 100.00 + 100.00. February's statement credited 0.00, so January credits both.
    assert await credit_of(ids, *JANUARY, kind) == D('200.00')
    # The finalized statement is the same row as before, byte for byte (payload, digest and everything else).
    assert await fetch(FINGERPRINT, {**ids, 'run': run}) == before


@pytest.mark.parametrize('late,expected', [('0.01', '100.01'), ('100.00', '200.00')])
async def test_the_late_payment_is_credited_to_the_cent(migrator_session, scope_seed, late, expected):
    ids = await paid(migrator_session, scope_seed, NK, {2: []})
    await zero_february(ids, 'second_scope')
    await book(ids, NK, 2, late)
    assert await credit_of(ids, *JANUARY, NK) == D(expected)


# ---------------------------------------------------------------------------
# Exactly once.
# ---------------------------------------------------------------------------
@FROZEN_IN
async def test_the_statement_that_follows_the_one_that_caught_it_up_does_not_credit_it_again(
        migrator_session, scope_seed, frozen_in):
    ids = await paid(migrator_session, scope_seed, NK, {2: []})
    await zero_february(ids, 'second_scope')
    await book(ids, NK, 2, '100.00')
    # January finalized: its own 100.00 and the 100.00 of February, as the statement left them.
    await freeze_statement(ids, frozen_in, *JANUARY, listed(credited={1: '100.00', 2: '100.00'}))
    # March has its own 100.00 and nothing of February to take: January to March were paid 300.00 = 0 + 200 + 100.
    assert await credit_of(ids, *MARCH, NK) == D('100.00')


async def test_the_draft_that_would_catch_it_up_freezes_nothing(migrator_session, scope_seed):
    ids = await paid(migrator_session, scope_seed, NK, {2: []})
    await zero_february(ids, 'second_scope')
    await book(ids, NK, 2, '100.00')
    await freeze_statement(ids, 'second_scope', *JANUARY, listed(credited={1: '100.00', 2: '100.00'}), status='draft')
    # Only a finalized statement holds a credit: March still takes the 100.00 of February (and finalizes it, or not).
    assert await credit_of(ids, *MARCH, NK) == D('200.00')


async def test_a_superseded_statement_that_caught_it_up_does_not_count(migrator_session, scope_seed):
    ids = await paid(migrator_session, scope_seed, NK, {2: []})
    await zero_february(ids, 'second_scope')
    await book(ids, NK, 2, '100.00')
    await freeze_statement(ids, 'second_scope', *JANUARY, listed(credited={1: '100.00', 2: '100.00'}), superseded=True)
    # A correction replaced January: its credits are not frozen any more, so the late payment is open again, and
    # the statement of the same days in the other scope (the correction) credits it again, once.
    assert await credit_of(ids, *JANUARY, NK) == D('200.00')


# ---------------------------------------------------------------------------
# Several payments, a reversal, a refund.
# ---------------------------------------------------------------------------
async def test_a_partial_late_payment_followed_by_a_second_one_is_credited_in_two_steps(migrator_session, scope_seed):
    ids = await paid(migrator_session, scope_seed, NK, {2: []})
    await zero_february(ids, 'second_scope')
    await book(ids, NK, 2, '40.00')
    assert await credit_of(ids, *JANUARY, NK) == D('140.00')
    await freeze_statement(ids, 'second_scope', *JANUARY, listed(credited={1: '100.00', 2: '40.00'}))
    await book(ids, NK, 2, '60.00')
    # March's own 100.00 and the 60.00 of February that January did not credit: 40.00 + 60.00 = the 100.00 paid.
    assert await credit_of(ids, *MARCH, NK) == D('160.00')


@FROZEN_IN
async def test_a_late_payment_that_is_reversed_afterwards_nets_to_nothing(migrator_session, scope_seed, frozen_in):
    # February's advance was booked and reversed (the payment and its Storno).
    ids = await paid(migrator_session, scope_seed, NK, {2: [('100.00', 'reversed')]})
    await zero_february(ids, 'second_scope')
    # January caught it up while it stood: 200.00, February listed with 100.00.
    await freeze_statement(ids, frozen_in, *JANUARY, listed(credited={1: '100.00', 2: '100.00'}))
    # Paid for January to March: 100.00 + 0.00 + 100.00. January credited 200.00, so March credits 0.00: its own
    # 100.00 less the 100.00 that January holds for February.
    assert await credit_of(ids, *MARCH, NK) == D('0.00')


async def test_a_late_payment_reversed_before_any_statement_followed_credits_nothing(migrator_session, scope_seed):
    ids = await paid(migrator_session, scope_seed, NK, {2: [('100.00', 'reversed')]})
    await zero_february(ids, 'second_scope')
    assert await credit_of(ids, *JANUARY, NK) == D('100.00')


async def test_a_refund_of_the_same_month_leaves_the_net_to_the_next_statement(migrator_session, scope_seed):
    ids = await paid(migrator_session, scope_seed, NK, {2: [('100.00', None), ('30.00', 'refund')]})
    await zero_february(ids, 'second_scope')
    # 100.00 paid for February less 30.00 paid back: 70.00, and January's own 100.00.
    assert await credit_of(ids, *JANUARY, NK) == D('170.00')


# ---------------------------------------------------------------------------
# Two statements for the month, unknown versus zero, other leases.
# ---------------------------------------------------------------------------
async def test_a_month_two_finalized_statements_of_the_same_days_froze_is_credited_once(migrator_session, scope_seed):
    ids = await paid(migrator_session, scope_seed, NK, {2: []})
    # Identical bounds in the two Abrechnungskreise (the database allows them, 0182; it refuses any other overlap):
    # both froze February at 0.00.
    await zero_february(ids, 'second_scope')
    await zero_february(ids, 'scope')
    await book(ids, NK, 2, '100.00')
    assert await credit_of(ids, *JANUARY, NK) == D('200.00')


async def test_a_month_no_finalized_statement_covered_behaves_as_before(migrator_session, scope_seed):
    ids = await paid(migrator_session, scope_seed, NK, {2: []})
    # March froze its 100.00 and 0.00 for the months before and after it; February was not covered by anything.
    await freeze_statement(ids, 'second_scope', *MARCH, listed(without=(2,), credited={3: '100.00'}))
    await book(ids, NK, 2, '100.00')
    # January credits its own month, February's statement the 100.00 of its own: as without March's statement.
    assert await credit_of(ids, *JANUARY, NK) == D('100.00')
    assert await credit_of(ids, *FEBRUARY, NK) == D('100.00')


async def test_a_statement_of_another_lease_freezes_nothing_of_this_one(migrator_session, scope_seed):
    ids = await paid(migrator_session, scope_seed, NK, {2: []})
    await freeze_statement(ids, 'second_scope', *FEBRUARY, listed(without=(2,)), lease='excluded_lease')
    await book(ids, NK, 2, '100.00')
    # This lease has no finalized statement: January credits its own month and February's statement February's.
    assert await credit_of(ids, *JANUARY, NK) == D('100.00')


async def test_an_advance_of_another_lease_is_not_credited_by_this_ones_frozen_month(migrator_session, scope_seed):
    ids = await paid(migrator_session, scope_seed, NK, {2: []})
    await zero_february(ids, 'second_scope')
    await add_payments(ids, {'amount': '555.00', 'type': NK, 'month': 2, 'value_date': date(2025, 2, 1),
                             'bank': ids['bank'], 'scope': ids['scope'], 'lease': ids['excluded_lease']})
    # What the tenant's other lease received for February is not this lease's: nothing to catch up.
    assert await credit_of(ids, *JANUARY, NK) == D('100.00')
