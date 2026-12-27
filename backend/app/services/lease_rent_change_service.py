"""The single append-only rental-rate mutation path (T23)."""
from __future__ import annotations

import uuid
from calendar import monthrange
from datetime import UTC, date, datetime
from decimal import Decimal, ROUND_HALF_UP

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from app.engine.mietkonto import AdvanceMode, rate_on
from app.engine.index_rent import calculate_index_rent, index_effective_date
from app.models.audit_event import AuditEvent
from app.models.lease_rent_change import LeaseRentChange
from app.repositories.audit_repo import AuditRepository
from app.repositories.lease_agreement_repo import LeaseAgreementRepository
from app.repositories.lease_rent_change_repo import LeaseRentChangeRepository
from app.services.financial_scope_service import FinancialScopeService
from app.services.history_source_access import require_history_prepare


def require_matching_advance_amounts(mode: AdvanceMode | None, heating: Decimal) -> None:
    if mode == "COMBINED" and heating != 0:
        raise HTTPException(422, "Eine gemeinsame Vorauszahlung darf keine separate Heizkosten-Vorauszahlung enthalten.")


class LeaseRentChangeService:
    def __init__(self, session, org_id, user_id):
        self.session, self.org_id, self.user_id = session, org_id, user_id

    async def rate_on(self, lease, valid_from: date):
        """Resolve the full rate in effect on a date, including that day's change."""
        history = await LeaseRentChangeRepository(self.session, self.org_id).list_for_lease(lease.id)
        return rate_on(lease, history, valid_from)

    async def create(self, lease_id: uuid.UUID, valid_from: date,
                     advance_payment: Decimal, *, base_rent: Decimal | None = None,
                     heating_advance_payment: Decimal | None = None, advance_mode: AdvanceMode | None = None):
        # All callers serialize financial inputs BEFORE locking a contract.
        await FinancialScopeService(self.session, self.org_id, self.user_id).lock_inputs()
        lease = await LeaseAgreementRepository(self.session, self.org_id).get_by_id_for_update(lease_id)
        if lease is None:
            raise HTTPException(404, "Mietvertrag nicht gefunden.")
        await require_history_prepare(self.session, self.org_id, "lease_agreement", lease)
        if valid_from < lease.valid_from or (lease.valid_to is not None and valid_from >= lease.valid_to):
            raise HTTPException(422, "Jede Mietänderung muss innerhalb der Laufzeit des Mietvertrags liegen.")
        source = await self.rate_on(lease, valid_from)
        if base_rent is None:
            base_rent = source.base_rent
        advance_mode = advance_mode or source.advance_mode
        if heating_advance_payment is None:
            heating_advance_payment = Decimal("0.00") if advance_mode == "COMBINED" else source.heating_advance_payment
        require_matching_advance_amounts(advance_mode, heating_advance_payment)
        row = LeaseRentChange(
            id=uuid.uuid4(), lease_agreement_id=lease.id, valid_from=valid_from,
            base_rent=base_rent, advance_payment=advance_payment, heating_advance_payment=heating_advance_payment,
            advance_mode=advance_mode, created_at=datetime.now(UTC),
        )
        try:
            async with self.session.begin_nested():
                await LeaseRentChangeRepository(self.session, self.org_id).create(row)
        except IntegrityError as exc:
            if getattr(exc.orig, "sqlstate", None) == "23505":
                raise HTTPException(409, "Für diesen Mietvertrag besteht zu diesem Datum bereits eine Mietänderung.") from exc
            raise
        await AuditRepository(self.session, self.org_id).create(AuditEvent(
            actor_user_id=self.user_id, entity_type="lease_agreement", entity_id=lease.id,
            action="lease.rent_change_created", payload_diff={
                "rent_change_id": str(row.id), "valid_from": row.valid_from.isoformat(),
                "base_rent": f"{row.base_rent:.2f}", "advance_payment": f"{row.advance_payment:.2f}",
                "heating_advance_payment": f"{row.heating_advance_payment:.2f}",
                **({"advance_mode": row.advance_mode} if row.advance_mode is not None else {}),
            },
        ))
        return row

    async def create_staffel(self, lease_id: uuid.UUID, start: date, interval: int, steps: int,
                             *, increase_amount: Decimal | None, increase_percent: Decimal | None):
        # Lock before reading history; otherwise concurrent batches could use a stale base rate.
        await FinancialScopeService(self.session, self.org_id, self.user_id).lock_inputs()
        lease = await LeaseAgreementRepository(self.session, self.org_id).get_by_id_for_update(lease_id)
        if lease is None:
            raise HTTPException(404, "Mietvertrag nicht gefunden.")
        await require_history_prepare(self.session, self.org_id, "lease_agreement", lease)
        history = await LeaseRentChangeRepository(self.session, self.org_id).list_for_lease(lease_id)
        if any(row.valid_from >= start for row in history):
            raise HTTPException(409, "Zum Beginn der Staffelmiete oder danach besteht bereits eine Mietänderung. Bitte wählen Sie ein späteres Startdatum.")
        source = next((row for row in reversed(history) if row.valid_from < start), lease)
        rent, advance = source.base_rent, source.advance_payment
        try:
            earliest = source.valid_from.replace(
                year=source.valid_from.year + 1,
                day=min(source.valid_from.day, monthrange(source.valid_from.year + 1, source.valid_from.month)[1]),
            )
        except ValueError as exc:
            raise HTTPException(422, "Die Termine der Staffelmiete liegen außerhalb des unterstützten Kalenderbereichs. Bitte prüfen Sie den Vertragsbeginn, die bisherigen Mietänderungen und die Angaben zur Staffelmiete.") from exc
        if start < earliest:
            raise HTTPException(422, "Die erste Staffel kann frühestens ein Jahr nach Vertragsbeginn und ein Jahr nach der letzten Mietänderung beginnen. Bitte wählen Sie ein späteres Startdatum.")
        planned = []
        for step in range(steps):
            # Anchor every date to the requested start, not to a previously clamped month.
            absolute_month = start.year * 12 + start.month - 1 + step * interval
            year, month = divmod(absolute_month, 12)
            month += 1
            try:
                effective = date(year, month, min(start.day, monthrange(year, month)[1]))
            except ValueError as exc:
                raise HTTPException(422, "Die Termine der Staffelmiete liegen außerhalb des unterstützten Kalenderbereichs. Bitte prüfen Sie den Vertragsbeginn, die bisherigen Mietänderungen und die Angaben zur Staffelmiete.") from exc
            if effective < lease.valid_from or (lease.valid_to is not None and effective >= lease.valid_to):
                raise HTTPException(422, "Jede Mietänderung muss innerhalb der Laufzeit des Mietvertrags liegen.")
            rent = (rent + increase_amount if increase_amount is not None else
                    rent * (Decimal("1") + increase_percent)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if rent >= Decimal("1000000000000"):
                raise HTTPException(422, "Die berechnete Miete übersteigt den unterstützten Höchstbetrag. Bitte verringern Sie die Erhöhung oder die Anzahl der Erhöhungen.")
            planned.append((effective, rent))
        rows = []
        for effective, rent in planned:
            rows.append(await self.create(lease_id, effective, advance, base_rent=rent, heating_advance_payment=source.heating_advance_payment))
        return rows

    async def calculate_index(self, lease_id: uuid.UUID, *, old_index: Decimal, new_index: Decimal,
                              declaration_received_on: date):
        await FinancialScopeService(self.session, self.org_id, self.user_id).lock_inputs()
        lease = await LeaseAgreementRepository(self.session, self.org_id).get_by_id_for_update(lease_id)
        if lease is None:
            raise HTTPException(404, "Mietvertrag nicht gefunden.")
        await require_history_prepare(self.session, self.org_id, "lease_agreement", lease)
        try:
            effective = index_effective_date(declaration_received_on)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if effective < lease.valid_from or (lease.valid_to is not None and effective >= lease.valid_to):
            raise HTTPException(422, "Jede Mietänderung muss innerhalb der Laufzeit des Mietvertrags liegen.")
        history = await LeaseRentChangeRepository(self.session, self.org_id).list_for_lease(lease_id)
        if any(row.valid_from >= effective for row in history):
            raise HTTPException(409, "Zum Wirksamkeitstermin der Indexmiete oder danach besteht bereits eine Mietänderung.")
        source = next((row for row in reversed(history) if row.valid_from < effective), lease)
        # §557b(2) excludes §560 advance-payment changes from the base-rent year.
        base_from, previous_base = lease.valid_from, lease.base_rent
        for change in history:
            if change.valid_from >= effective:
                break
            if change.base_rent != previous_base:
                base_from = change.valid_from
                previous_base = change.base_rent
        try:
            return calculate_index_rent(base_rent=source.base_rent, advance_payment=source.advance_payment,
                                        heating_advance_payment=source.heating_advance_payment,
                                        previous_valid_from=base_from, old_index=old_index,
                                        new_index=new_index, declaration_received_on=declaration_received_on)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    async def adopt_index(self, lease_id: uuid.UUID, *, old_index: Decimal, new_index: Decimal,
                          declaration_received_on: date, expected_base_rent: Decimal,
                          expected_advance_payment: Decimal, expected_previous_valid_from: date):
        preview = await self.calculate_index(lease_id, old_index=old_index, new_index=new_index,
                                              declaration_received_on=declaration_received_on)
        if (preview.base_rent, preview.advance_payment, preview.previous_valid_from) != (
                expected_base_rent, expected_advance_payment, expected_previous_valid_from):
            raise HTTPException(409, "Die Vorschau der Indexmiete ist nicht mehr aktuell. Bitte erstellen Sie die Vorschau erneut.")
        row = await self.create(lease_id, preview.valid_from, preview.advance_payment, base_rent=preview.base_rent,
                                heating_advance_payment=preview.heating_advance_payment)
        await AuditRepository(self.session, self.org_id).create(AuditEvent(
            actor_user_id=self.user_id, entity_type="lease_agreement", entity_id=lease_id,
            action="lease.index_rent_created", payload_diff={
                "rent_change_id": str(row.id), "old_index": str(old_index), "new_index": str(new_index),
                "declaration_received_on": declaration_received_on.isoformat(),
                "previous_valid_from": preview.previous_valid_from.isoformat(),
                "previous_base_rent": f"{preview.previous_base_rent:.2f}",
                "base_rent": f"{preview.base_rent:.2f}", "valid_from": preview.valid_from.isoformat(),
            },
        ))
        return row
