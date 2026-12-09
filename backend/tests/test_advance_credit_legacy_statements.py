"""A statement finalized without a recorded breakdown, a reversal after it, and statements of identical bounds (#1036).

Twelve advances of 100.00 were paid for 2025. A statement for July to December finalized as the statements were before
they recorded a breakdown of what they credited (the total, 600.00, is all there is of it), in the same Abrechnungskreis
as the statement under test or in the sibling one. July's advance is reversed afterwards: its payment and its Storno
both drop out of the booked advances. Credited as it stands, January to June would take 600.00 and the two statements
1.200,00 for the 1.100,00 paid, and with no breakdown the credit of July cannot be taken back: the derivation is
refused (409 `advance_credit_history_missing`) with a German sentence that names the earlier statement by its period.
A finalized statement is never recomputed; the amounts are derived by hand in the comments.

Two statements of identical bounds that each froze the same days (before #943) are taken back by the statement that
follows, whichever scope holds them: that case cannot go wrong and is kept as a guard, with the figures of the engine
test next to it (`tests/engine/test_advance_credit_identical_bounds.py`).
"""
from decimal import Decimal

import pytest

from tests.test_financial_scope_boundary import scope_seed as scope_seed, worker_tenant as worker_tenant  # noqa: F401
from tests.test_frozen_advance_credits_across_scopes import HK, freeze_statement
from tests.test_reversed_advance_frozen_months import FROZEN_IN, KINDS, credit_of, months, paid
from tests.test_scoped_account_statements import client, fetch

pytestmark = pytest.mark.asyncio

D = Decimal


async def legacy_statement(ids, scope, start, end, covered, kind):
    """A finalized statement of the lease as it was before breakdowns were recorded: the total of `covered`, nothing else.

    The lease stays open in the snapshot (as in the books here), so only the reversal, not a changed lease end, can
    make the credit differ from what the statement froze.
    """
    prefix = 'heating_' if kind == HK else ''
    inputs = {prefix + 'advance_payments_source': 'DERIVED',
              'lease_periods': [{'lease_agreement_id': str(ids['lease']), 'from': '2024-01-01', 'to': None}]}
    return await freeze_statement(ids, scope, start, end, covered, kind=kind, breakdown=False, payload={'inputs': inputs})


async def derive_refused(ids, start, end):
    """Create the draft statement of the lease in the first scope and derive its advances: the answer of the derivation."""
    async with client(ids) as api:
        created = await api.post('/api/settlements', json={
            'property_id': str(ids['property']), 'lease_agreement_id': str(ids['lease']), 'period_start': start,
            'period_end': end, 'accounting_scope_id': str(ids['scope'])})
        assert created.status_code == 201, created.text
        return await api.patch(f"/api/settlements/{created.json()['id']}/advance-payments-derived", params={'period_year': 2025})


# ---------------------------------------------------------------------------
# The user check of the issue, behind a statement without a breakdown.
# ---------------------------------------------------------------------------
@FROZEN_IN
@KINDS
async def test_a_reversal_after_a_statement_without_breakdown_refuses_the_statement_that_follows_and_names_it(
        migrator_session, scope_seed, kind, frozen_in):
    ids = await paid(migrator_session, scope_seed, kind, {7: [('100.00', 'reversed')]})
    run = await legacy_statement(ids, frozen_in, '2025-07-01', '2025-12-31', months(7, 12), kind)
    fingerprint = 'SELECT md5(settlement_run::text) FROM settlement_run WHERE id=:run'
    before = await fetch(fingerprint, {**ids, 'run': run})

    answer = await derive_refused(ids, '2025-01-01', '2025-06-30')

    # 12 x 100,00 were paid and July's reversed: 1.100,00. July to December froze 600,00 with July still standing, so
    # January to June would credit 600,00 and the two 1.200,00; with no breakdown the 100,00 cannot be taken back.
    assert answer.status_code == 409, answer.text
    detail = answer.json()['detail']
    assert detail['code'] == 'advance_credit_history_missing'
    assert 'Abrechnung vom 01.07.2025 bis 31.12.2025' in detail['message']
    # The finalized statement is the same row as before, byte for byte.
    assert await fetch(fingerprint, {**ids, 'run': run}) == before


@KINDS
async def test_a_reversal_in_a_month_the_statement_without_breakdown_did_not_cover_is_credited_as_before(
        migrator_session, scope_seed, kind):
    ids = await paid(migrator_session, scope_seed, kind, {3: [('100.00', 'reversed')]})
    await legacy_statement(ids, 'second_scope', '2025-07-01', '2025-12-31', months(7, 12), kind)
    # March's advance was reversed and the statement covers July to December: January to June credits the 5 months left.
    assert await credit_of(ids, '2025-01-01', '2025-06-30', kind) == D('500.00')


# ---------------------------------------------------------------------------
# Statements of identical bounds that each froze the same days (before #943).
# ---------------------------------------------------------------------------
@KINDS
async def test_two_statements_of_identical_bounds_that_each_froze_the_days_are_taken_back_after_a_refund(
        migrator_session, scope_seed, kind):
    ids = await paid(migrator_session, scope_seed, kind, {7: [('100.00', None), ('40.00', 'refund')]})
    # What #943 changed: two statements of one lease that share their bounds in two scopes each froze 6 x 100,00.
    for scope in ('second_scope', 'scope'):
        await freeze_statement(ids, scope, '2025-07-01', '2025-12-31', months(7, 12), kind=kind)

    result = await credit_of(ids, '2025-01-01', '2025-06-30', kind)

    # 12 x 100,00 - 40,00 = 1.160,00 paid. January to June has its own 6 x 100,00 and takes back what the two froze
    # beyond what July to December holds: July 60,00 net against 200,00 (-140,00), August to December 100,00 against
    # 200,00 each (-500,00): -40,00. 600,00 + 600,00 - 40,00 = 1.160,00, nothing counted twice.
    assert result == D('-40.00')
    assert D('600.00') + D('600.00') + result == D('1160.00')
