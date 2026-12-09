"""Payment repository -- tenant-scoped.

Extends TenantRepository with booked/active queries and the DERIVED filter
queries (m6 section 6.1): the per-size payment loads (NK per lease/year,
Hausgeld per owner/year) that feed the abrechnungs-anbindung. The repository
only LOADS the right rows; the cent-summing is the pure engine
(app.engine.mietkonto.derive_advance_total) so the math stays testable.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Sequence

from sqlalchemy import case, func, select, text
from sqlalchemy.orm import aliased
from fastapi import HTTPException

from app.models.payment import Payment
from app.models.accounting_scope import AccountingScopeBinding
from app.models.reserve_ledger_entry import ReserveLedgerEntry
from app.repositories.base import TenantRepository


# What a read without an accounting scope answers when only a scope can say which payments it includes.
SCOPE_REQUIRED_MESSAGE = (
    'Wählen Sie einen eindeutigen Abrechnungskreis und prüfen Sie noch nicht zugeordnete Daten, '
    'bevor Sie die Zahlungen berechnen.'
)


class PaymentRepository(TenantRepository[Payment]):
    model = Payment

    async def require_computation_context(self, *, lease_id=None, owner_id=None):
        allowed = await self._session.scalar(text(
            'SELECT payment_computation_context_valid(:org,:lease,:owner)'),
            {'org': self._org_id, 'lease': lease_id, 'owner': owner_id})
        if not allowed:
            raise HTTPException(409, SCOPE_REQUIRED_MESSAGE)

    async def require_owners_computation_context(self, owner_ids) -> None:
        """`require_computation_context` for many owners in one statement (the owners of one statement's roster)."""
        owners = sorted({str(owner) for owner in owner_ids})
        if not owners:
            return
        allowed = await self._session.scalar(text(
            'SELECT COALESCE(bool_and(payment_computation_context_valid(:org, NULL, CAST(o AS uuid))), true) '
            'FROM unnest(CAST(:owners AS text[])) AS o'), {'org': self._org_id, 'owners': owners})
        if not allowed:
            raise HTTPException(409, SCOPE_REQUIRED_MESSAGE)

    # ------------------------------------------------------------------
    # General queries
    # ------------------------------------------------------------------
    @staticmethod
    def _newest_first():
        """The order of the payment list and its CSV export: newest value date first, then newest booking first.

        A Storno copies its original's value date and, for this order, its booking time too: it stays next to the
        payment it reverses, below it. The group id (the original's), the Storno flag and the payment's own id end
        the order, so rows that tie on every other key come out the same on every read.
        """
        original = aliased(Payment)
        original_created = (select(original.created_at)
            .where(original.organization_id == Payment.organization_id, original.id == Payment.reverses_id)
            .correlate(Payment).scalar_subquery())
        return (Payment.value_date.desc(), func.coalesce(original_created, Payment.created_at).desc(),
                func.coalesce(Payment.reverses_id, Payment.id), Payment.reverses_id.is_not(None), Payment.id)

    async def list_all_ordered(self) -> Sequence[Payment]:
        stmt = self._base_query().order_by(*self._newest_first())
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def list_by_filters(
        self,
        *,
        bank_account_id: uuid.UUID | None = None,
        lease_agreement_id: uuid.UUID | None = None,
        tenant_profile_id: uuid.UUID | None = None,
        owner_profile_id: uuid.UUID | None = None,
        payment_type: str | None = None,
        period_year: int | None = None,
        status: str | None = None,
    ) -> Sequence[Payment]:
        stmt = self._base_query()
        if bank_account_id is not None:
            stmt = stmt.where(Payment.bank_account_id == bank_account_id)
        if lease_agreement_id is not None:
            stmt = stmt.where(Payment.lease_agreement_id == lease_agreement_id)
        if tenant_profile_id is not None:
            stmt = stmt.where(Payment.tenant_profile_id == tenant_profile_id)
        if owner_profile_id is not None:
            stmt = stmt.where(Payment.owner_profile_id == owner_profile_id)
        if payment_type is not None:
            stmt = stmt.where(Payment.payment_type == payment_type)
        if period_year is not None:
            stmt = stmt.where(Payment.period_year == period_year)
        if status == "cancelled":
            stmt = stmt.where(Payment.cancelled_at.is_not(None))
        elif status is not None:
            stmt = stmt.where(Payment.status == status, Payment.cancelled_at.is_(None))
        stmt = stmt.order_by(*self._newest_first())
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def list_for_lease(self, lease_agreement_id: uuid.UUID) -> Sequence[Payment]:
        await self.require_computation_context(lease_id=lease_agreement_id)
        stmt = (
            self._base_query()
            .where(Payment.lease_agreement_id == lease_agreement_id)
            .order_by(Payment.value_date, Payment.created_at, Payment.id)
        )
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def list_outside_scope_for_lease(
        self, lease_agreement_id: uuid.UUID, listed: Sequence[uuid.UUID],
    ) -> list[Payment]:
        """Booked payments of the lease that the selected accounting scope does not let this session read (#803).

        `listed` are the ids `list_for_lease` returned, so no payment counts twice. The rows come from
        `lease_payments_outside_scope` (0194), which answers only where the statement itself is admitted, and
        hold what the calculation reads and nothing else: type, direction, amount, assigned month, value date and
        booking time. Never added to a session; id, account, counterparty and text stay empty, so such a payment
        can be summed and allocated but not named or opened. One query.
        """
        rows = await self._session.execute(text(
            'SELECT payment_type, direction, amount, period_year, period_month, value_date, booked_at '
            'FROM lease_payments_outside_scope(:org, :lease, CAST(:listed AS uuid[]))'),
            {'org': self._org_id, 'lease': lease_agreement_id, 'listed': list(listed)})
        return [Payment(organization_id=self._org_id, lease_agreement_id=lease_agreement_id, status='booked',
                        **row._mapping) for row in rows]

    async def list_outside_scope_for_leases(
        self, lease_agreement_ids: Sequence[uuid.UUID], listed: Sequence[uuid.UUID],
    ) -> dict[uuid.UUID, list[Payment]]:
        """`list_outside_scope_for_lease` for many leases in one query (#805).

        The same function (0194) answers for each lease, one round trip whatever the number of leases, so a
        property with many leases costs one query more, not one per lease. `listed` are the ids read for any of
        the leases; the function leaves out a lease's own payments only, so the others in it do no harm. Leases
        without such a payment are absent from the result.
        """
        found: dict[uuid.UUID, list[Payment]] = {}
        if not lease_agreement_ids:
            return found
        # The function returns no payment id (0194), so the rows of one lease that tie on date and booking time
        # end in `f.ordinality`: the function's own row number, in its order (value date, created_at, id).
        rows = await self._session.execute(text(
            'SELECT l.lease_id, f.payment_type, f.direction, f.amount, f.period_year, f.period_month, '
            'f.value_date, f.booked_at '
            'FROM unnest(CAST(:leases AS uuid[])) WITH ORDINALITY AS l(lease_id, ord) '
            'CROSS JOIN LATERAL lease_payments_outside_scope(:org, l.lease_id, CAST(:listed AS uuid[])) '
            'WITH ORDINALITY AS f '
            'ORDER BY l.ord, f.value_date, f.booked_at, f.ordinality'),
            {'org': self._org_id, 'leases': list(lease_agreement_ids), 'listed': list(listed)})
        for row in rows:
            columns = dict(row._mapping)
            lease_id = columns.pop('lease_id')
            found.setdefault(lease_id, []).append(Payment(
                organization_id=self._org_id, lease_agreement_id=lease_id, status='booked', **columns))
        return found

    async def list_for_owner(
        self, owner_profile_id: uuid.UUID, *, property_id: uuid.UUID | None = None,
    ) -> Sequence[Payment]:
        await self.require_computation_context(owner_id=owner_profile_id)
        stmt = (
            self._base_query()
            .where(Payment.owner_profile_id == owner_profile_id)
            .order_by(Payment.value_date, Payment.created_at, Payment.id)
        )
        if property_id is not None:
            stmt = stmt.where(Payment.property_id == property_id)
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def list_owner_payments_for_property(self, property_id: uuid.UUID) -> Sequence[Payment]:
        """Every payment an owner made on the property, in booking order: what the unit account credits to its units (#1125).

        The computation context is checked for every owner found, as `list_for_owner` does for one: a payment that an
        accounting scope hides must not become a zero in an account.
        """
        stmt = (
            self._base_query()
            .where(Payment.property_id == property_id, Payment.owner_profile_id.is_not(None))
            .order_by(Payment.value_date, Payment.created_at, Payment.id)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        await self.require_owners_computation_context({row.owner_profile_id for row in rows})
        return rows

    # ------------------------------------------------------------------
    # DERIVED filter queries (m6 section 6.1/6.2/6.3). booked + not reversed +
    # not a reversal row (Storno Variante A, section 6.6). The pure engine then
    # sums; we deliberately load the SAME rows the engine filters so the DB
    # query and the pure derivation are consistent.
    # ------------------------------------------------------------------
    def _booked_active(self):
        return (
            self._base_query()
            .where(Payment.status == "booked")
            .where(Payment.reversed_by_id.is_(None))
            .where(Payment.reverses_id.is_(None))
        )

    async def property_year_totals(self, property_id: uuid.UUID, start: date, end: date):
        """Actual active bookings by value date; refunds reduce their original type."""
        amount = func.sum(case((Payment.direction == 'IN', Payment.amount),
                               else_=-Payment.amount)).label('amount')
        stmt = (self._booked_active()
            .where(Payment.cancelled_at.is_(None), Payment.property_id == property_id,
                   Payment.value_date >= start, Payment.value_date <= end)
            .with_only_columns(Payment.payment_type, amount)
            .group_by(Payment.payment_type).order_by(Payment.payment_type))
        return (await self._session.execute(stmt)).all()

    async def derived_for_nk_for_lease(
        self, lease_agreement_id: uuid.UUID, *, payment_type: str = "NK_VORAUSZAHLUNG",
    ) -> Sequence[Payment]:
        """Booked component advances for crediting, including outside assignments for the notice.

        Keep the full assigned amounts; the engine selects month shares using
        the lease span as well as the statement span (also for year-only rows).
        Reversed advances and their Storno rows come with their flags (#1036): every sum drops them
        (`AdvanceFilter.matches`), and a finalized statement that froze no breakdown can only be told
        from them that one of its months was reversed.
        """
        await self.require_computation_context(lease_id=lease_agreement_id)
        stmt = (
            self._base_query()
            .where(Payment.status == "booked")
            .where(Payment.payment_type == payment_type)
            .where(Payment.lease_agreement_id == lease_agreement_id)
            .where(Payment.period_year.is_not(None))
        )
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def derived_for_hausgeld(
        self, owner_profile_id: uuid.UUID, period_year: int,
    ) -> Sequence[Payment]:
        """booked, active HAUSGELD_VORSCHUSS payments for one owner + year (§6.3)."""
        await self.require_computation_context(owner_id=owner_profile_id)
        stmt = (
            self._booked_active()
            .where(Payment.payment_type == "HAUSGELD_VORSCHUSS")
            .where(Payment.owner_profile_id == owner_profile_id)
            .where(Payment.period_year == period_year)
        )
        result = await self._session.execute(stmt)
        return result.scalars().all()

    # ------------------------------------------------------------------
    # Mutations
    # ------------------------------------------------------------------
    async def update(self, entity: Payment) -> Payment:
        """Flush changes on an already-tracked entity (trigger blocks booked)."""
        await self._session.flush()
        return entity

    async def delete(self, entity: Payment) -> None:
        """Delete a draft payment. Trigger blocks booked rows."""
        await self._session.delete(entity)
        await self._session.flush()

    async def is_scope_bound(self, payment_id: uuid.UUID) -> bool:
        return await self._session.scalar(select(AccountingScopeBinding.id).where(
            AccountingScopeBinding.organization_id == self._org_id,
            AccountingScopeBinding.payment_id == payment_id,
        )) is not None

    async def has_reserve_entry(self, payment_id: uuid.UUID) -> bool:
        return await self._session.scalar(select(ReserveLedgerEntry.id).where(
            ReserveLedgerEntry.organization_id == self._org_id,
            ReserveLedgerEntry.payment_id == payment_id,
        ).limit(1)) is not None

    async def has_other_bank_payments(self, payment: Payment) -> bool:
        return await self._session.scalar(self._base_query().with_only_columns(Payment.id).where(
            Payment.bank_transaction_id == payment.bank_transaction_id,
            Payment.id != payment.id, Payment.cancelled_at.is_(None),
        ).limit(1)) is not None
