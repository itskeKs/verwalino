"""Payment-service history regressions with scoped repository results."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from fastapi import HTTPException

from app.engine.mietkonto import PaymentInput, PT_HK_VORAUSZAHLUNG, PT_NK_VORAUSZAHLUNG
from app.repositories.settlement_repo import FrozenAdvanceBucket, FrozenAdvanceWindow, SettlementRunRepository
from app.services.payment_service import PaymentService

# Scoped repository results and no session: the file needs no database (and so no lock, #782).
pytestmark = pytest.mark.no_db

LEASE_ID = UUID(int=1)
YEAR_START = date(2025, 1, 1)
YEAR_END = date(2025, 12, 31)


@pytest.fixture(params=[PT_NK_VORAUSZAHLUNG, PT_HK_VORAUSZAHLUNG])
def advance_history(request, monkeypatch):
    kind = request.param
    service = PaymentService(None, UUID(int=2), UUID(int=3))
    lease = SimpleNamespace(id=LEASE_ID, valid_from=YEAR_START, valid_to=None)
    inputs = []
    windows = []
    monkeypatch.setattr(service, '_nk_advance_inputs', AsyncMock(return_value=(lease, inputs)))
    monkeypatch.setattr(SettlementRunRepository, 'frozen_advance_windows', AsyncMock(return_value=windows))

    def payment(direction, amount, month, *, stornoed=False):
        def row(row_direction, **flags):
            return PaymentInput(UUID(int=10 + len(inputs)), kind, row_direction, Decimal(amount), 2025, month,
                                lease_agreement_id=LEASE_ID, **flags)

        # A reversed payment is the original, marked reversed, and the Storno of the opposite direction.
        if stornoed:
            inputs.append(row(direction, is_reversed=True))
            inputs.append(row('OUT' if direction == 'IN' else 'IN', is_reversal=True))
        else:
            inputs.append(row(direction))

    def finalize(start, end, total, buckets):
        # What `lease_frozen_advance_credits` (0216) answers for a statement: the credit per month, or for a
        # snapshot without a breakdown the lease end and the total it froze.
        start, end = date.fromisoformat(start), date.fromisoformat(end)
        if buckets is None:
            windows.append(FrozenAdvanceWindow(start, end, None, None, Decimal(total)))
        else:
            windows.append(FrozenAdvanceWindow(start, end, tuple(
                FrozenAdvanceBucket(2025, month, Decimal(amount), Decimal('0.00'), Decimal('0.00'))
                for month, amount in buckets), None, None))

    async def derive(start, end=YEAR_END):
        return await service.derive_nk_advance_total_for_period(LEASE_ID, start, end, payment_type=kind)

    return payment, finalize, derive


@pytest.mark.parametrize('buckets', [[], [(8, '0.00')]])
async def test_a_late_refund_accounts_for_an_omitted_zero_in_known_history(advance_history, buckets):
    payment, finalize, derive = advance_history
    payment('IN', '50.00', 8)
    finalize('2025-07-01', '2025-07-31', '0.00', buckets)
    payment('OUT', '70.00', 7)

    assert await derive(date(2025, 8, 1)) == Decimal('-20.00')


@pytest.mark.parametrize('before,buckets,expected', [
    # Nothing was paid when February froze: its breakdown is empty, and January credits only the late advance.
    ([], [], '100.00'),
    # January and March were paid and listed with 0.00 (their shares of February's days); February is not listed.
    ([1, 3], [(1, '0.00'), (3, '0.00')], '200.00'),
])
async def test_an_advance_booked_after_a_statement_froze_its_month_at_zero_is_credited_by_the_next_one(
        advance_history, before, buckets, expected):
    payment, finalize, derive = advance_history
    for month in before:
        payment('IN', '100.00', month)
    finalize('2025-02-01', '2025-02-28', '0.00', buckets)
    payment('IN', '100.00', 2)   # booked after the statement credited 0.00 for February

    # January's own 100.00 if it was paid, and the 100.00 of February that the finalized statement did not credit.
    assert await derive(date(2025, 1, 1), date(2025, 1, 31)) == Decimal(expected)


async def test_an_advance_for_a_month_a_finalized_statement_did_not_cover_is_credited_as_before(advance_history):
    payment, finalize, derive = advance_history
    payment('IN', '100.00', 1)
    finalize('2025-03-01', '2025-03-31', '0.00', [(1, '0.00')])
    payment('IN', '100.00', 2)

    # March never covered February: January credits its own 100.00 and February's statement credits its own.
    assert await derive(date(2025, 1, 1), date(2025, 1, 31)) == Decimal('100.00')
    assert await derive(date(2025, 2, 1), date(2025, 2, 28)) == Decimal('100.00')


async def test_a_refund_requires_the_affected_legacy_breakdown_even_with_fixed_lease_dates(advance_history):
    payment, finalize, derive = advance_history
    payment('IN', '50.00', None)
    finalize('2025-01-01', '2025-06-30', '24.96', None)
    payment('OUT', '70.00', None)

    with pytest.raises(HTTPException) as caught:
        await derive(date(2025, 7, 1))
    assert caught.value.status_code == 409
    assert caught.value.detail['code'] == 'advance_credit_history_missing'


async def test_a_refund_assigned_outside_the_legacy_window_can_be_derived(advance_history):
    payment, finalize, derive = advance_history
    payment('IN', '50.00', 6)
    finalize('2025-01-01', '2025-06-30', '50.00', None)
    payment('OUT', '70.00', 7)

    assert await derive(date(2025, 7, 1)) == Decimal('-70.00')


# ---------------------------------------------------------------------------
# A reversal after a statement that froze no breakdown (#1036).
# ---------------------------------------------------------------------------
def twelve_advances(payment, *, reversed_months=()):
    """One advance of 100.00 for each month of 2025, those of `reversed_months` reversed afterwards."""
    for month in range(1, 13):
        payment('IN', '100.00', month, stornoed=month in reversed_months)


async def refusal(derive, start, end=YEAR_END):
    with pytest.raises(HTTPException) as caught:
        await derive(start, end)
    assert caught.value.status_code == 409
    assert caught.value.detail['code'] == 'advance_credit_history_missing'
    return caught.value.detail['message']


async def test_a_reversal_after_a_statement_without_breakdown_is_refused_naming_that_statement(advance_history):
    payment, finalize, derive = advance_history
    twelve_advances(payment, reversed_months=[7])
    finalize('2025-07-01', '2025-12-31', '600.00', None)   # July to December froze 6 x 100.00, July's still standing

    # July's 100.00 was reversed afterwards. Credited as it stands, January to June would take 600.00 and the two
    # statements 1.200,00 for the 1.100,00 paid; the statement cannot be reconciled, so the derivation is refused.
    message = await refusal(derive, date(2025, 1, 1), date(2025, 6, 30))
    assert 'Abrechnung vom 01.07.2025 bis 31.12.2025' in message
    assert message.endswith('Bitte erstellen Sie für diese Abrechnung eine Korrekturabrechnung und leiten Sie '
                            'die Vorauszahlungen danach erneut ab.')


@pytest.mark.parametrize('direction', ['IN', 'OUT'])
async def test_a_reversed_advance_and_a_reversed_refund_both_refuse_the_statement_that_follows(advance_history, direction):
    payment, finalize, derive = advance_history
    payment('IN', '100.00', 7)
    payment(direction, '40.00', 7, stornoed=True)
    finalize('2025-07-01', '2025-12-31', '600.00', None)

    await refusal(derive, date(2025, 1, 1), date(2025, 6, 30))


async def test_a_chain_of_corrected_bookings_in_a_covered_month_is_refused_though_the_month_nets_alike(advance_history):
    payment, finalize, derive = advance_history
    # July: booked, reversed, booked again, reversed again, booked a third time. It nets to 100.00 as it did, but
    # without a breakdown nobody can tell which of the reversals came after the statement froze it.
    payment('IN', '100.00', 7, stornoed=True)
    payment('IN', '100.00', 7, stornoed=True)
    payment('IN', '100.00', 7)
    finalize('2025-07-01', '2025-12-31', '100.00', None)

    await refusal(derive, date(2025, 1, 1), date(2025, 6, 30))


async def test_a_legacy_statement_that_froze_zero_is_refused_as_well(advance_history):
    payment, finalize, derive = advance_history
    payment('IN', '100.00', 7, stornoed=True)
    # 0.00 in a snapshot without a breakdown is what the total reads when none was recorded, as well as a true zero.
    finalize('2025-07-01', '2025-12-31', '0.00', None)

    await refusal(derive, date(2025, 1, 1), date(2025, 6, 30))


async def test_a_reversal_in_a_month_the_legacy_statement_did_not_cover_is_derived(advance_history):
    payment, finalize, derive = advance_history
    twelve_advances(payment, reversed_months=[8])
    finalize('2025-01-01', '2025-06-30', '600.00', None)

    # August is outside January to June: July to December credits the five advances left.
    assert await derive(date(2025, 7, 1), date(2025, 12, 31)) == Decimal('500.00')


async def test_a_reversal_in_a_covered_month_of_a_statement_with_a_breakdown_is_reconciled_not_refused(advance_history):
    payment, finalize, derive = advance_history
    twelve_advances(payment, reversed_months=[7])
    finalize('2025-07-01', '2025-12-31', '600.00', [(month, '100.00') for month in range(7, 13)])

    # The breakdown lists July at 100.00 against a net of 0.00: -100.00, and January to June credits 500.00.
    assert await derive(date(2025, 1, 1), date(2025, 6, 30)) == Decimal('500.00')


@pytest.mark.parametrize('buckets', [[], [(7, '0.00')]])
async def test_a_reversal_of_a_month_a_breakdown_credited_at_zero_has_nothing_to_take_back(advance_history, buckets):
    payment, finalize, derive = advance_history
    for month in range(1, 7):
        payment('IN', '100.00', month)
    payment('IN', '100.00', 7, stornoed=True)   # booked after the statement froze July at zero, then reversed
    finalize('2025-07-01', '2025-07-31', '0.00', buckets)

    # Zero credited, nothing now: January to June credits its own 6 x 100.00 and the reversal changes nothing.
    assert await derive(date(2025, 1, 1), date(2025, 6, 30)) == Decimal('600.00')
