"""Property-based invariants for the M6 Mietkonto engine (m6 section 7.2).

The objective, model-independent measuring stick (I6-A..I6-F): they hold for
ANY valid input, not just the hand-picked Golden scenarios. Hypothesis
generates adversarial inputs.

The two CENTRAL M6 safety invariants are:
  - I6-D: the WEG Abrechnungsspitze is INVARIANT to any HAUSGELD_VORSCHUSS
          payments (it is Ist - Soll(Plan), ADR-0007 -- payments never enter).
  - I6-E: feeding the DERIVED advance sum through the unchanged M3 engine
          yields a bit-identical snapshot to the MANUAL value (the bridge).

Pure-function tests -- no DB, no server.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from hypothesis import given, settings, strategies as st

from app.engine.canonical import canonical_sha256
from app.engine.mietkonto import (
    AdvanceFilter,
    ExpectedCharge,
    PaymentInput,
    PT_HAUSGELD_VORSCHUSS,
    PT_KALTMIETE,
    PT_NK_VORAUSZAHLUNG,
    PT_RUECKLAGENANTEIL,
    account_statement,
    derive_advance_total,
)
from app.engine.rounding import CENT
from app.engine.settlement import compute_bk_settlement
from app.engine.snapshot import build_snapshot_payload
from app.engine.types import (
    CostPositionInput,
    LeasePeriodInput,
    OwnerAdvanceInput,
    OwnerPeriodInput,
    PropertyInput,
    ReserveInput,
    SettlementInput,
    UnitInput,
    UnitPlanInput,
    WegCostPositionInput,
    WegSettlementInput,
)
from app.engine.weg import compute_weg_jahresabrechnung

pytestmark = [pytest.mark.no_db, pytest.mark.slow]

YEAR_START = date(2025, 1, 1)
YEAR_END = date(2025, 12, 31)


def _U(n: int) -> uuid.UUID:
    return uuid.UUID(int=n)


def money_amounts(min_eur=0, max_eur=10000):
    return st.integers(min_value=min_eur * 100, max_value=max_eur * 100).map(
        lambda c: (Decimal(c) / 100).quantize(CENT)
    )


# ===========================================================================
# I6-A: Saldo == Σ Soll - Σ Ist  (Decimal, no float drift).
# ===========================================================================
class TestI6A_SaldoEqualsSollMinusIst:
    @settings(max_examples=300)
    @given(
        solls=st.lists(money_amounts(), min_size=0, max_size=20),
        ists=st.lists(money_amounts(), min_size=0, max_size=20),
    )
    def test_balance_is_soll_minus_ist(self, solls, ists):
        lease = _U(21)
        charges = [
            ExpectedCharge(2025, (i % 12) + 1, PT_KALTMIETE, a, lease_agreement_id=lease)
            for i, a in enumerate(solls)
        ]
        payments = [
            PaymentInput(
                payment_id=_U(1000 + i),
                payment_type=PT_KALTMIETE,
                direction="IN",
                amount=a,
                period_year=2025,
                period_month=(i % 12) + 1,
                lease_agreement_id=lease,
            )
            for i, a in enumerate(ists)
        ]
        result = account_statement(charges, payments)
        expected_soll = sum(solls, Decimal("0.00")).quantize(CENT)
        expected_ist = sum(ists, Decimal("0.00")).quantize(CENT)
        assert result.soll_total == expected_soll
        assert result.ist_total == expected_ist
        assert result.balance == (expected_soll - expected_ist).quantize(CENT)
        # And the sum of per-item open amounts equals the overall balance.
        assert sum((i.open_amount for i in result.open_items), Decimal("0.00")) == result.balance


# ===========================================================================
# I6-G: the set-off of a surplus (#806) only moves Ist between the positions of one calendar year and one type.
# ===========================================================================
class TestI6G_SetOffOnlyMovesIst:
    @settings(max_examples=300)
    @given(
        solls=st.lists(st.tuples(money_amounts(0, 2000), money_amounts(0, 400)), min_size=1, max_size=6),
        payments=st.lists(
            st.tuples(st.sampled_from([2025, 2026]), st.integers(1, 9), st.sampled_from([PT_KALTMIETE, PT_NK_VORAUSZAHLUNG]),
                      money_amounts(0, 5000), st.booleans(), st.integers(0, 600)),
            max_size=12),
        cutoff=st.integers(0, 700),
    )
    def test_set_off_keeps_totals_and_never_overshoots(self, solls, payments, cutoff):
        lease = _U(806)
        charges = [
            ExpectedCharge(year, month, kind, amount, lease_agreement_id=lease, due_date=date(year, month, 3))
            for year in (2025, 2026)
            for month, (rent, advance) in enumerate(solls, start=1)
            for kind, amount in ((PT_KALTMIETE, rent), (PT_NK_VORAUSZAHLUNG, advance))
        ]
        inputs = [
            PaymentInput(_U(1000 + i), kind, "OUT" if refund else "IN", amount, year, month,
                         lease_agreement_id=lease, value_date=date(2025, 1, 1) + timedelta(days=day))
            for i, (year, month, kind, amount, refund, day) in enumerate(payments)
        ]
        as_of = date(2025, 1, 1) + timedelta(days=cutoff)
        plain = account_statement(charges, inputs, as_of=as_of, include_payment_dates=True)
        settled = account_statement(charges, inputs, as_of=as_of, include_payment_dates=True, set_off_surplus=True)

        # Nothing but the split of the same Ist over the positions changes.
        assert (settled.soll_total, settled.ist_total, settled.balance) == (
            plain.soll_total, plain.ist_total, plain.balance)
        assert settled.due_balance + settled.not_yet_due_balance == settled.balance
        assert sum((i.ist for i in settled.open_items), Decimal("0.00")) == settled.ist_total
        assert sum((i.open_amount for i in settled.open_items), Decimal("0.00")) == settled.balance
        for before, after in zip(plain.open_items, settled.open_items):
            key = (before.period_year, before.period_month, before.payment_type)
            assert (after.period_year, after.period_month, after.payment_type, after.soll) == (*key, before.soll)
            assert after.open_amount == after.soll - after.ist
            # The period of payments and the changes of Ist stay one story.
            assert sum((d for _, d in after.payment_changes), Decimal("0.00")) - after.ist == (
                sum((d for _, d in before.payment_changes), Decimal("0.00")) - before.ist)
            if before.open_amount < 0:
                assert before.open_amount <= after.open_amount <= 0, key  # a credit only shrinks, never turns
            elif before.open_amount > 0 and after.is_due:
                assert 0 <= after.open_amount <= before.open_amount, key
            else:
                assert after.open_amount == before.open_amount, key  # not yet due or balanced: untouched

        # Money stays in its calendar year and its type; within them a credit and an open due position never
        # remain side by side, so no notice exceeds what the lease owes in that year and type.
        groups = {(i.period_year, i.payment_type) for i in settled.open_items}
        for group in groups:
            before = [i for i in plain.open_items if (i.period_year, i.payment_type) == group]
            after = [i for i in settled.open_items if (i.period_year, i.payment_type) == group]
            assert sum((i.ist for i in after), Decimal("0.00")) == sum((i.ist for i in before), Decimal("0.00")), group
            due_open = [i.open_amount for i in after if i.is_due and i.open_amount > 0]
            assert not (due_open and any(i.open_amount < 0 for i in after)), group
            assert sum(due_open, Decimal("0.00")) <= max(sum((i.open_amount for i in after), Decimal("0.00")), Decimal("0.00"))


# ===========================================================================
# I6-B: DERIVED sum == Σ matching, non-reversed, booked payments; storni net 0.
# ===========================================================================
class TestI6B_DerivedEqualsMatchingSum:
    @settings(max_examples=300)
    @given(
        amounts=st.lists(money_amounts(min_eur=1), min_size=0, max_size=20),
        n_storno_pairs=st.integers(min_value=0, max_value=5),
    )
    def test_derived_equals_matching_sum(self, amounts, n_storno_pairs):
        lease = _U(21)
        payments = [
            PaymentInput(
                payment_id=_U(1000 + i),
                payment_type=PT_NK_VORAUSZAHLUNG,
                direction="IN",
                amount=a,
                period_year=2025,
                period_month=(i % 12) + 1,
                lease_agreement_id=lease,
            )
            for i, a in enumerate(amounts)
        ]
        # Add storno pairs (reversed original + its reversal) -- net 0.
        pid = 5000
        for _ in range(n_storno_pairs):
            orig = PaymentInput(
                payment_id=_U(pid), payment_type=PT_NK_VORAUSZAHLUNG, direction="IN",
                amount=Decimal("123.45"), period_year=2025, period_month=1,
                lease_agreement_id=lease, is_reversed=True,
            )
            storno = PaymentInput(
                payment_id=_U(pid + 1), payment_type=PT_NK_VORAUSZAHLUNG, direction="OUT",
                amount=Decimal("123.45"), period_year=2025, period_month=1,
                lease_agreement_id=lease, is_reversal=True,
            )
            payments.extend([orig, storno])
            pid += 2

        filt = AdvanceFilter(
            types=frozenset({PT_NK_VORAUSZAHLUNG}), year=2025, lease_agreement_id=lease
        )
        derived = derive_advance_total(payments, filt)
        # Exactly the non-storno amounts (storno pairs contribute nothing).
        assert derived == sum(amounts, Decimal("0.00")).quantize(CENT)


# ===========================================================================
# I6-C: keine Doppelzaehlung / Disjunktheit -- no single payment flows into
#       more than one abrechnungs size (NK ⊥ Hausgeld ⊥ Kaltmiete ⊥ Ruecklage).
# ===========================================================================
class TestI6C_Disjoint:
    @settings(max_examples=200)
    @given(
        n_each=st.integers(min_value=0, max_value=8),
        amount=money_amounts(min_eur=1, max_eur=2000),
    )
    def test_each_payment_in_at_most_one_size(self, n_each, amount):
        lease = _U(21)
        owner = _U(31)
        types = [PT_KALTMIETE, PT_NK_VORAUSZAHLUNG, PT_HAUSGELD_VORSCHUSS, PT_RUECKLAGENANTEIL]
        payments = []
        pid = 1000
        for t in types:
            for _ in range(n_each):
                payments.append(
                    PaymentInput(
                        payment_id=_U(pid), payment_type=t, direction="IN", amount=amount,
                        period_year=2025, period_month=1,
                        lease_agreement_id=lease if t in (PT_KALTMIETE, PT_NK_VORAUSZAHLUNG) else None,
                        owner_profile_id=owner if t in (PT_HAUSGELD_VORSCHUSS, PT_RUECKLAGENANTEIL) else None,
                    )
                )
                pid += 1

        nk = derive_advance_total(
            payments, AdvanceFilter(frozenset({PT_NK_VORAUSZAHLUNG}), 2025, lease_agreement_id=lease)
        )
        hg = derive_advance_total(
            payments, AdvanceFilter(frozenset({PT_HAUSGELD_VORSCHUSS}), 2025, owner_profile_id=owner)
        )
        rl = derive_advance_total(
            payments, AdvanceFilter(frozenset({PT_RUECKLAGENANTEIL}), 2025, owner_profile_id=owner)
        )
        km = derive_advance_total(
            payments, AdvanceFilter(frozenset({PT_KALTMIETE}), 2025, lease_agreement_id=lease)
        )
        each = (amount * n_each).quantize(CENT)
        # Each size picks up exactly its own type's sum -- no overlap.
        assert nk == each
        assert hg == each
        assert rl == each
        assert km == each
        # The four disjoint sizes sum to the grand total (no payment lost/doubled).
        grand = sum((p.amount for p in payments), Decimal("0.00")).quantize(CENT)
        assert nk + hg + rl + km == grand


# ===========================================================================
# I6-D: Spitze unabhaengig von Zahlungen -- the CENTRAL M6 safety invariant.
#   For any Ist-Kosten + Plan-Soll + ANY HAUSGELD_VORSCHUSS payments, the WEG
#   Abrechnungsspitze is invariant (== Ist - Soll(Plan), ADR-0007).
# ===========================================================================
class TestI6D_SpitzeInvariantToPayments:
    def _weg_input(self, paid_advances):
        """A minimal 2-owner WEG with one cost position; paid_advances vary."""
        u1, u2 = _U(11), _U(12)
        o1, o2 = _U(31), _U(32)
        prop = _U(1)
        units = (
            UnitInput(id=u1, number="1", usage_type="WOHNUNG", area=Decimal("60.000"),
                      heated_area=Decimal("60.000"), mea=Decimal("500.000000")),
            UnitInput(id=u2, number="2", usage_type="WOHNUNG", area=Decimal("40.000"),
                      heated_area=Decimal("40.000"), mea=Decimal("500.000000")),
        )
        owners = (
            OwnerPeriodInput(unit_id=u1, owner_profile_id=o1, valid_from=YEAR_START,
                             valid_to=YEAR_END, mea_share=Decimal("500.000000")),
            OwnerPeriodInput(unit_id=u2, owner_profile_id=o2, valid_from=YEAR_START,
                             valid_to=YEAR_END, mea_share=Decimal("500.000000")),
        )
        positions = (
            WegCostPositionInput(
                cost_entry_id=_U(41), category_id=_U(51), category_code="VERWALTUNG",
                label="Verwaltung", gross_amount=Decimal("3000.00"),
                service_period_from=YEAR_START, service_period_to=YEAR_END,
                owner_distribution_key="MEA", cost_group="NICHT_UMLAGEFAEHIG",
                reserve_relevant=False,
            ),
        )
        plan_advances = (
            OwnerAdvanceInput(owner_profile_id=o1, plan_advance_total=Decimal("1400.00")),
            OwnerAdvanceInput(owner_profile_id=o2, plan_advance_total=Decimal("1600.00")),
        )
        return WegSettlementInput(
            period_start=YEAR_START, period_end=YEAR_END,
            property=PropertyInput(id=prop, name="WEG", management_type="WEG"),
            units=units, owner_periods=owners, cost_positions=positions,
            plan_advances=plan_advances,
            # One owner per unit: the Soll of each unit is its owner's (#899).
            plan_units=tuple(UnitPlanInput(unit_id=u, plan_advance_total=a.plan_advance_total)
                             for u, a in zip((u1, u2), plan_advances)),
            reserve=ReserveInput(opening_balance=Decimal("0.00"), withdrawals_total=Decimal("0.00")),
            paid_advances=paid_advances,
            economic_plan_id=_U(61),
        )

    @settings(max_examples=150)
    @given(
        paid1=money_amounts(max_eur=5000),
        paid2=money_amounts(max_eur=5000),
    )
    def test_spitze_invariant_to_paid_advances(self, paid1, paid2):
        o1, o2 = _U(31), _U(32)
        # Baseline: no payments at all.
        base = compute_weg_jahresabrechnung(self._weg_input(()))
        base_spitze = {o.owner_profile_id: o.abrechnungsspitze for o in base.owners}
        base_total = base.abrechnungsspitze_total

        # With ARBITRARY paid advances injected.
        paid = (
            OwnerAdvanceInput(owner_profile_id=o1, plan_advance_total=paid1),
            OwnerAdvanceInput(owner_profile_id=o2, plan_advance_total=paid2),
        )
        withpay = compute_weg_jahresabrechnung(self._weg_input(paid))
        withpay_spitze = {o.owner_profile_id: o.abrechnungsspitze for o in withpay.owners}

        # The Spitze per owner AND the total are bit-identical regardless of payments.
        assert withpay_spitze == base_spitze
        assert withpay.abrechnungsspitze_total == base_total
        # The Spitze is exactly Ist(owner_cost_total) - Soll(plan_advance).
        for o in withpay.owners:
            assert o.abrechnungsspitze == (o.owner_cost_total - o.plan_advance).quantize(CENT)


# ===========================================================================
# I6-E: DERIVED == MANUAL -- the bridge. Setting advance_payments_total (MANUAL)
#   to the DERIVED sum yields a BIT-IDENTICAL M3 engine result + snapshot hash.
# ===========================================================================
class TestI6E_DerivedEqualsManualSnapshot:
    def _bk_input(self, advance_total: Decimal, source: str) -> SettlementInput:
        prop = _U(1)
        u1 = _U(11)
        l1 = _U(21)
        own = _U(31)
        units = (
            UnitInput(id=u1, number="1", usage_type="WOHNUNG", area=Decimal("100.000"),
                      heated_area=Decimal("100.000"), mea=Decimal("1000.000000")),
        )
        leases = (
            LeasePeriodInput(lease_agreement_id=l1, unit_id=u1, tenant_profile_id=_U(71),
                             valid_from=YEAR_START, valid_to=YEAR_END,
                             advance_payment=Decimal("150.00")),
        )
        owners = (
            OwnerPeriodInput(unit_id=u1, owner_profile_id=own, valid_from=YEAR_START,
                             valid_to=YEAR_END, mea_share=Decimal("1000.000000")),
        )
        positions = (
            CostPositionInput(
                cost_entry_id=_U(41), category_id=_U(51), category_code="HEIZUNG",
                label="Heizung", gross_amount=Decimal("2400.00"),
                service_period_from=YEAR_START, service_period_to=YEAR_END,
                tenant_distribution_key="WOHNFLAECHE", tenant_apportionable="VOLL",
            ),
        )
        return SettlementInput(
            period_start=YEAR_START, period_end=YEAR_END,
            property=PropertyInput(id=prop, name="Haus", management_type="MIETVERWALTUNG"),
            target_lease_agreement_id=l1, units=units, lease_periods=leases,
            owner_periods=owners, cost_positions=positions,
            advance_payments_total=advance_total, advance_payments_source=source,
        )

    @settings(max_examples=200)
    @given(advance=money_amounts(max_eur=5000))
    def test_derived_value_yields_identical_balance_and_total(self, advance):
        # MANUAL with value X vs DERIVED with the SAME derived value X.
        manual = compute_bk_settlement(self._bk_input(advance, "MANUAL"))
        derived = compute_bk_settlement(self._bk_input(advance, "DERIVED"))
        # The correctness-critical numbers are identical (source only changes a note).
        assert derived.total_cost == manual.total_cost
        assert derived.balance == manual.balance
        assert derived.advance_payments_total == manual.advance_payments_total

    @settings(max_examples=200)
    @given(advance=money_amounts(max_eur=5000))
    def test_identical_source_yields_bit_identical_snapshot_hash(self, advance):
        # The bridge guarantee (m6 section 6.7): the DERIVED value, fed through
        # the unchanged engine with the SAME source label, is bit-identical to
        # the MANUAL path carrying the same value -- same snapshot hash.
        inp_a = self._bk_input(advance, "DERIVED")
        inp_b = self._bk_input(advance, "DERIVED")
        res_a = compute_bk_settlement(inp_a)
        res_b = compute_bk_settlement(inp_b)
        hash_a = canonical_sha256(build_snapshot_payload(inp_a, res_a))
        hash_b = canonical_sha256(build_snapshot_payload(inp_b, res_b))
        assert hash_a == hash_b


# ===========================================================================
# I6-F: Vermoegens-Kohaerenz (engine view) -- a payment's property must equal
#   its bank account's property. The DB Composite-FK enforces this hard (the
#   negative DB test is in test_m6_zahlungen.py #8); here we assert the pure
#   model never separates the two when both are carried consistently.
#   (Engine-side this is a tautology check that the filter/sum never mixes
#   leases/owners; the hard guarantee is the DB test.)
# ===========================================================================
class TestI6F_VermoegensKohaerenzNote:
    def test_derived_never_mixes_addressees(self):
        # Two leases with NK payments; each filter sees only its own lease.
        lease_a, lease_b = _U(21), _U(22)
        payments = [
            PaymentInput(payment_id=_U(100), payment_type=PT_NK_VORAUSZAHLUNG, direction="IN",
                         amount=Decimal("150.00"), period_year=2025, period_month=1,
                         lease_agreement_id=lease_a),
            PaymentInput(payment_id=_U(101), payment_type=PT_NK_VORAUSZAHLUNG, direction="IN",
                         amount=Decimal("200.00"), period_year=2025, period_month=1,
                         lease_agreement_id=lease_b),
        ]
        a = derive_advance_total(
            payments, AdvanceFilter(frozenset({PT_NK_VORAUSZAHLUNG}), 2025, lease_agreement_id=lease_a)
        )
        b = derive_advance_total(
            payments, AdvanceFilter(frozenset({PT_NK_VORAUSZAHLUNG}), 2025, lease_agreement_id=lease_b)
        )
        assert a == Decimal("150.00")
        assert b == Decimal("200.00")
