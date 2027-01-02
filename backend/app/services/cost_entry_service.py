"""CostEntry service -- state machine, atomic confirm, correction versioning.

m2-gobd-belegfluss.md section 3, section 8.4.

Key invariant: the confirm() method is an ATOMIC transaction (section 3.6):
  cost_entry.confirmed + document.released + retention_until + hash re-verify
  + audit_event -- all in one session.begin().
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from fastapi import HTTPException
from app.core.rbac import ScopeCapability
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.storage import DocumentStore, get_store, verify_document_integrity
from app.models.audit_event import AuditEvent
from app.services.financial_scope_service import FinancialScopeService
from app.models.cost_entry import CostEntry
from app.repositories.property_repo import PropertyRepository
from app.repositories.vendor_repo import VendorRepository
from app.repositories.mandate_repo import MandateRepository
from app.repositories.cost_category_repo import CostCategoryRepository
from app.services.idempotency_service import IdempotencyService
from app.repositories.audit_repo import AuditRepository
from app.repositories.cost_entry_repo import CostEntryRepository
from app.repositories.invoice_document_repo import InvoiceDocumentRepository


# Allowed state transitions (m2-gobd-belegfluss.md section 3.2)
ALLOWED_TRANSITIONS = {
    "draft_extracted": {"needs_review", "confirmed", "rejected"},
    "needs_review": {"confirmed", "rejected"},
    # confirmed: NO further status change (correction = new row)
    # rejected: could be reopened to needs_review in the future, not in M2
}


def _compute_retention_until(invoice_date: date) -> date:
    """Compute retention_until for a document.

    PROVISIONALLY: end of calendar year of invoice_date + 8 years.
    (m2-gobd-belegfluss.md section 7.3, decision O-1)

    This is a PROVISIONAL assumption, clearly marked.
    The correct legal start date per document type is to be confirmed
    by tax advisor / lawyer before M9.
    """
    year_end = date(invoice_date.year, 12, 31)
    return year_end.replace(year=year_end.year + 8)


def _require_vat_within_gross(entry: CostEntry) -> None:
    """The VAT is a part of the gross amount, also of a negative one (the rule invoice reviews have in the database)."""
    if entry.vat_amount is not None and abs(entry.vat_amount) > abs(entry.gross_amount):
        raise HTTPException(422, {"code": "cost_vat_above_gross", "field": "vat_amount",
                                  "message": "Der „USt-Betrag“ darf nicht höher sein als der „Bruttobetrag“."})


class CostEntryService:
    def __init__(
        self,
        session: AsyncSession,
        org_id: uuid.UUID,
        user_id: uuid.UUID,
    ):
        self._session = session
        self._org_id = org_id
        self._user_id = user_id
        self._repo = CostEntryRepository(session, org_id)
        self._doc_repo = InvoiceDocumentRepository(session, org_id)
        self._audit = AuditRepository(session, org_id)

    async def _validate_scope(self, entry: CostEntry, *, selecting_vendor: bool = False) -> None:
        prop = await PropertyRepository(self._session, self._org_id).get_by_id(entry.property_id)
        if prop is None:
            raise HTTPException(404, "Objekt nicht gefunden.")
        if entry.vendor_id:
            vendor = await VendorRepository(self._session, self._org_id).get_by_id(entry.vendor_id)
            if vendor is None:
                raise HTTPException(404, "Dienstleister nicht gefunden.")
            if selecting_vendor and not vendor.is_active:
                raise HTTPException(409, "Der Dienstleister ist inaktiv. Bitte wählen Sie für neue Kosten einen aktiven Dienstleister.")
        if entry.vendor_id and not await self._session.scalar(text(
            "SELECT profile_reference_access(:org,'vendor',:vendor)"),
            {'org': self._org_id, 'vendor': entry.vendor_id}):
            raise HTTPException(404, "Dienstleister nicht gefunden.")
        if entry.management_mandate_id:
            mandate = await MandateRepository(self._session, self._org_id).get_by_id(entry.management_mandate_id)
            if mandate is None:
                raise HTTPException(404, "Mandat nicht gefunden.")
            if prop.management_type != "MISCH" and mandate.mandate_type != prop.management_type:
                raise HTTPException(422, "Das Mandat passt nicht zur Verwaltungsart des Objekts.")
        category = await CostCategoryRepository(self._session).get_by_id(entry.cost_category_id)
        if category is None or category.plan_version != entry.cost_category_plan_version:
            raise HTTPException(422, "Kategorie oder Kategorieversion nicht gefunden.")

    async def create(self, entry: CostEntry, *, accounting_scope_id: uuid.UUID | None = None, source_document_id: uuid.UUID | None = None,
                     idempotency_key: str | None = None, request_digest: str | None = None) -> CostEntry:
        """Create a new cost entry (manual or from import).

        Decision E-6: manual entries start as editable drafts;
        confirm is always an explicit second step.
        """
        if entry.status not in {"needs_review", "draft_extracted"}:
            raise HTTPException(422, "Neue Kostenpositionen können nur als Entwurf angelegt werden. Die Bestätigung ist ein eigener Schritt.")
        if entry.source != "MANUAL" and source_document_id is None:
            raise HTTPException(422, "Für importierte Kosten ist ein Beleg erforderlich.")
        await FinancialScopeService(self._session, self._org_id, self._user_id).lock_inputs()
        await self._validate_scope(entry, selecting_vendor=True)
        idem = IdempotencyService(self._session, self._org_id, self._user_id)
        if idempotency_key is not None:
            if request_digest is None:
                raise ValueError("Request digest required with idempotency key")
            previous_id = await idem.replay("cost_entry.create", idempotency_key, request_digest)
            if previous_id:
                previous = await self._repo.get_by_id(previous_id)
                if previous is None:
                    raise HTTPException(404, "Kostenposition nicht gefunden.")
                if source_document_id and await self._doc_repo.get_by_id(source_document_id) is None:
                    raise HTTPException(404, "Beleg nicht gefunden.")
                return previous
        doc = None
        if source_document_id:
            doc = await self._doc_repo.get_by_id_for_update(source_document_id)
            if doc is None:
                raise HTTPException(404, "Beleg nicht gefunden.")
            if doc.status != "active" or doc.released_at or doc.cost_entry_id:
                raise HTTPException(409, "Der Beleg ist bereits zugeordnet, freigegeben oder durch eine neue Version ersetzt. Bitte laden Sie die Seite neu.")
        sphere = await FinancialScopeService(self._session, self._org_id, self._user_id).prepare_new(entry, accounting_scope_id)
        _require_vat_within_gross(entry)
        entry.organization_id = self._org_id
        entry = await self._repo.create(entry)
        if doc:
            # This locked original was authorized before selecting the destination
            # sphere. Its old unclassified row must remain visible for the link;
            # the DB write guard checks the destination's prepare capability.
            # SET LOCAL rolls back with this savepoint if linking fails; a
            # finally-query would itself fail after a PostgreSQL flush error.
            async with self._session.begin_nested():
                if sphere is not None:
                    await self._session.execute(text("SELECT set_config('app.current_scope_id','',true)"))
                doc.cost_entry_id = entry.id
                await self._doc_repo.update(doc)
                if sphere is not None:
                    await self._session.execute(text("SELECT set_config('app.current_scope_id',:scope,true)"), {'scope': str(sphere.id)})
            await self._audit.create(AuditEvent(actor_user_id=self._user_id,
                entity_type="invoice_document", entity_id=doc.id, action="document.linked",
                payload_diff={"cost_entry_id": str(entry.id)}))
        if idempotency_key is not None:
            await idem.record("cost_entry.create", idempotency_key, request_digest, entry.id)

        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id,
                entity_type="cost_entry",
                entity_id=entry.id,
                action="cost_entry.created",
                payload_diff={
                    "source": entry.source,
                    "status": entry.status,
                    "gross_amount": str(entry.gross_amount),
                    "cost_category_id": str(entry.cost_category_id),
                },
            )
        )
        return entry

    async def _save_update(self, entry: CostEntry) -> CostEntry:
        try:
            return await self._repo.update(entry)
        except IntegrityError as error:
            constraint = getattr(error.orig.__cause__, 'constraint_name', None)
            if constraint == 'bank_cost_coverage_floor':
                raise HTTPException(409, 'Der Betrag darf nicht unter den bereits zugeordneten Bankumsätzen liegen.') from error
            if constraint == 'bank_cost_rejection':
                raise HTTPException(409, 'Eine Korrektur mit zugeordneten Bankumsätzen kann nicht verworfen werden.') from error
            if constraint == 'bank_cost_chain_boundary':
                raise HTTPException(409, 'Die Korrektur muss im selben Objekt und Abrechnungskreis bleiben.') from error
            raise

    async def update_draft(
        self, entry_id: uuid.UUID, updates: dict
    ) -> CostEntry:
        """Update a draft/needs_review entry. Confirmed entries cannot be updated."""
        await FinancialScopeService(self._session, self._org_id, self._user_id).lock_inputs()
        entry = await self._repo.get_by_id_for_update(entry_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="Kostenposition nicht gefunden.")

        if updates.get("vendor_id") is not None and await VendorRepository(
            self._session, self._org_id
        ).get_by_id(updates["vendor_id"]) is None:
            raise HTTPException(404, "Dienstleister nicht gefunden.")
        if entry.status == "confirmed":
            raise HTTPException(
                status_code=409,
                detail="Eine bestätigte Kostenposition kann nicht geändert werden. Änderungen sind nur über eine Korrektur möglich.",
            )

        selecting_vendor = "vendor_id" in updates and updates["vendor_id"] != entry.vendor_id
        changed = {}
        for field_name, value in updates.items():
            if hasattr(entry, field_name):
                old_val = getattr(entry, field_name)
                setattr(entry, field_name, value)
                changed[field_name] = {"old": str(old_val), "new": str(value)}

        with self._session.no_autoflush:
            await self._validate_scope(entry, selecting_vendor=selecting_vendor)
        if updates.keys() & {"gross_amount", "vat_amount"}:
            _require_vat_within_gross(entry)
        entry = await self._save_update(entry)

        if changed:
            await self._audit.create(
                AuditEvent(
                    actor_user_id=self._user_id,
                    entity_type="cost_entry",
                    entity_id=entry.id,
                    action="cost_entry.updated",
                    payload_diff=changed,
                )
            )

        return entry

    async def confirm(
        self,
        entry_id: uuid.UUID,
        store: DocumentStore | None = None,
    ) -> CostEntry:
        """Confirm a cost entry -- atomic transaction (section 3.6).

        1. Validate required fields (section 2.3).
        2. Set cost_entry.status = 'confirmed', confirmed_at, confirmed_by.
        3. If document attached: release it (released_at, released_by, retention_until),
           re-verify hash against stored file.
        4. Write audit events.
        5. All within one transaction (session.begin already active from get_db).

        Raises 422 on validation failure, 409 on illegal transition.
        """
        if store is None:
            store = get_store()

        await FinancialScopeService(self._session, self._org_id, self._user_id).lock_inputs()
        entry = await self._repo.get_by_id_for_update(entry_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="Kostenposition nicht gefunden.")

        # Check transition is allowed
        allowed = ALLOWED_TRANSITIONS.get(entry.status, set())
        if "confirmed" not in allowed:
            raise HTTPException(
                status_code=409,
                detail="Diese Kostenposition kann in ihrem aktuellen Status nicht bestätigt werden. Bitte laden Sie die Seite neu.",
            )

        # Validate required fields for confirmation (section 2.3)
        errors = []
        if entry.cost_category_id is None:
            errors.append("Bitte wählen Sie eine Kategorie.")
        if entry.gross_amount is None:
            errors.append("Bitte geben Sie den Bruttobetrag an.")
        if entry.invoice_date is None:
            errors.append("Bitte geben Sie das Rechnungsdatum an.")
        if entry.service_period_from is None:
            errors.append("Bitte geben Sie den Beginn des Leistungszeitraums an.")
        if entry.service_period_to is None:
            errors.append("Bitte geben Sie das Ende des Leistungszeitraums an.")
        if entry.tenant_apportionable is None:
            errors.append("Bitte geben Sie die Umlagefähigkeit an.")
        if errors:
            raise HTTPException(status_code=422, detail=" ".join(errors))

        now = datetime.now(timezone.utc)

        await self._validate_scope(entry)
        doc = await self._doc_repo.get_active_for_cost_entry(entry_id)
        if entry.source != "MANUAL" and doc is None:
            raise HTTPException(422, "Diese importierte Kostenposition hat keinen aktiven Beleg und kann deshalb nicht bestätigt werden.")

        # 2. Freeze the cost entry
        entry.status = "confirmed"
        entry.confirmed_at = now
        entry.confirmed_by = self._user_id
        entry = await self._save_update(entry)

        # 3. Release attached document if present
        doc = await self._doc_repo.get_active_for_cost_entry(entry_id)
        if doc is not None:
            # Re-verify hash (section 4.5, section 3.6 step 3)
            integrity_ok = verify_document_integrity(
                doc.content_sha256, doc.storage_uri, store
            )
            if not integrity_ok:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Die Integritätsprüfung des Belegs ist fehlgeschlagen, weil die gespeicherte Datei fehlt "
                        "oder nicht mehr mit der hochgeladenen Datei übereinstimmt. "
                        "Die Kostenposition wurde nicht bestätigt. "
                        "Bitte informieren Sie den Betreiber der Installation."
                    ),
                )

            doc.released_at = now
            doc.released_by = self._user_id
            # Provisional retention calculation (O-1)
            doc.retention_until = _compute_retention_until(entry.invoice_date)
            await self._doc_repo.update(doc)

            # Audit: document released
            await self._audit.create(
                AuditEvent(
                    actor_user_id=self._user_id,
                    entity_type="invoice_document",
                    entity_id=doc.id,
                    action="document.released",
                    payload_diff={
                        "released_by": str(self._user_id),
                        "sha256": doc.content_sha256,
                        "retention_until": str(doc.retention_until),
                    },
                )
            )

        # 4. Audit: cost entry confirmed
        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id,
                entity_type="cost_entry",
                entity_id=entry.id,
                action="cost_entry.confirmed",
                payload_diff={
                    "confirmed_by": str(self._user_id),
                    "gross_amount": str(entry.gross_amount),
                    "cost_category_id": str(entry.cost_category_id),
                    "invoice_date": str(entry.invoice_date),
                    "service_period": f"{entry.service_period_from} - {entry.service_period_to}",
                },
            )
        )

        return entry

    async def reject(self, entry_id: uuid.UUID) -> CostEntry:
        """Reject a cost entry (discard from workflow)."""
        await FinancialScopeService(self._session, self._org_id, self._user_id).lock_inputs()
        entry = await self._repo.get_by_id_for_update(entry_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="Kostenposition nicht gefunden.")

        allowed = ALLOWED_TRANSITIONS.get(entry.status, set())
        if "rejected" not in allowed:
            raise HTTPException(
                status_code=409,
                detail="Diese Kostenposition kann in ihrem aktuellen Status nicht verworfen werden. Bitte laden Sie die Seite neu.",
            )

        entry.status = "rejected"
        entry = await self._save_update(entry)

        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id,
                entity_type="cost_entry",
                entity_id=entry.id,
                action="cost_entry.rejected",
                payload_diff={"status": "rejected"},
            )
        )
        return entry

    async def _correction_anchor(self, entry: CostEntry) -> tuple[CostEntry, CostEntry]:
        """The item a correction is made from and the item the new one is linked from (issue #991).

        A correction can be asked for on the countable item of a chain (its last confirmed item) and on the
        rejected correction at its end; both mean: a correction of the last confirmed content. The new item
        is linked from the END of the chain: from the confirmed item itself while nothing follows it, from the
        rejected correction otherwise, which is not a confirmed row and so is the one that takes the pointer
        (no confirmed row is rewritten). Every item of the chain is locked, in chain order. Refused: a
        correction that is still open (confirm or reject it first), a confirmed item that a confirmed
        correction has replaced, a rejected item that was corrected already or was never a correction.
        """
        not_correctable = HTTPException(409, "Nur bestätigte Kostenpositionen und verworfene Korrekturen können durch eine neue Version korrigiert werden.")
        replaced = HTTPException(409, "Diese Kostenposition wurde bereits durch eine Korrektur ersetzt. Bitte laden Sie die Seite neu.")
        if entry.status not in ("confirmed", "rejected"):
            raise not_correctable
        chain, seen = [entry], {entry.id}
        while chain[-1].superseded_by_id is not None:
            next_id = chain[-1].superseded_by_id
            following = None if next_id in seen else await self._repo.get_by_id_for_update(next_id)
            if following is None:
                raise HTTPException(409, {"code": "cost_correction_chain_broken", "message":
                    "Die Korrekturkette dieser Kostenposition ist fehlerhaft: eine Position verweist auf sich selbst, auf "
                    "eine frühere Position der Kette oder auf eine Position, die nicht gelesen werden kann. Es wurde "
                    "nichts geändert. Bitte den Betreiber der Installation informieren."})
            chain.append(following)
            seen.add(following.id)
        tail = chain[-1]
        if entry.status == "confirmed":
            if any(item.status == "confirmed" for item in chain[1:]):
                raise replaced
            base = entry
        else:
            if entry.superseded_by_id is not None:
                raise replaced
            base, cursor = None, entry
            while base is None:
                previous = await self._repo.predecessor_for_update(cursor.id)
                if previous is None or previous.id in seen:
                    raise not_correctable
                seen.add(previous.id)
                base, cursor = (previous if previous.status == "confirmed" else None), previous
        if tail.status not in ("confirmed", "rejected"):
            raise HTTPException(409, {"code": "cost_correction_open", "message":
                "Zu dieser Kostenposition gibt es bereits eine Korrektur, die weder bestätigt noch verworfen ist. "
                "Bitte zuerst diese Korrektur bestätigen oder verwerfen."})
        return base, tail

    async def create_correction_version(
        self,
        original_id: uuid.UUID,
        corrections: dict,
    ) -> CostEntry:
        """Create a correction version of a confirmed entry (section 3.4).

        The confirmed item is linked via superseded_by_id; its content stays frozen. A rejected
        correction at the end of a chain can be corrected again: the new item is a correction of the
        last confirmed content and is linked from the rejected one (`_correction_anchor`).
        The new entry starts as needs_review with corrected values.
        """
        scope = FinancialScopeService(self._session, self._org_id, self._user_id)
        original = await self._repo.get_by_id(original_id)
        if original is None:
            raise HTTPException(404, "Zu korrigierender Datensatz nicht gefunden.")
        await scope.enter(original, capability=ScopeCapability.CONFIRM)
        await scope.lock_inputs()
        original = await self._repo.get_by_id_for_update(original_id)
        if original is None:
            raise HTTPException(status_code=404, detail="Kostenposition nicht gefunden.")

        base, tail = await self._correction_anchor(original)

        adopted = await self._session.scalar(text("""SELECT EXISTS(
            SELECT 1 FROM document_cost_link l JOIN allocation_set a
              ON a.organization_id=l.organization_id AND a.id=l.allocation_set_id
            WHERE l.organization_id=:org AND l.cost_entry_id=:cost AND a.kind='intake_reviewed')"""),
            {"org": self._org_id, "cost": base.id})
        if adopted:
            raise HTTPException(409, "Diese Kosten stammen aus einer geprüften Aufteilung. Bitte korrigieren Sie die gesamte Aufteilung statt der einzelnen Kostenposition.")

        # Create the new entry with corrected values
        new_entry = CostEntry(
            organization_id=self._org_id,
            property_id=corrections.get("property_id", base.property_id),
            management_mandate_id=corrections.get(
                "management_mandate_id", base.management_mandate_id
            ),
            cost_category_id=corrections.get(
                "cost_category_id", base.cost_category_id
            ),
            cost_category_plan_version=corrections.get(
                "cost_category_plan_version", base.cost_category_plan_version
            ),
            vendor_id=corrections.get("vendor_id", base.vendor_id),
            invoice_date=corrections.get("invoice_date", base.invoice_date),
            service_period_from=corrections.get(
                "service_period_from", base.service_period_from
            ),
            service_period_to=corrections.get(
                "service_period_to", base.service_period_to
            ),
            gross_amount=corrections.get("gross_amount", base.gross_amount),
            vat_amount=corrections.get("vat_amount", base.vat_amount),
            vat_rate=corrections.get("vat_rate", base.vat_rate),
            document_number=corrections.get(
                "document_number", base.document_number
            ),
            owner_distribution_key=corrections.get(
                "owner_distribution_key", base.owner_distribution_key
            ),
            tenant_distribution_key=corrections.get(
                "tenant_distribution_key", base.tenant_distribution_key
            ),
            tenant_apportionable=corrections.get(
                "tenant_apportionable", base.tenant_apportionable
            ),
            apportionable_tenant_amount=corrections.get(
                "apportionable_tenant_amount", base.apportionable_tenant_amount
            ),
            status="needs_review",
            source="MANUAL",
        )
        await self._validate_scope(new_entry, selecting_vendor=True)
        await scope.prepare_new(new_entry)
        _require_vat_within_gross(new_entry)
        new_entry = await self._repo.create(new_entry)

        # Link the end of the chain to the new version: the confirmed item itself (the only allowed mutation on a
        # confirmed row) or, after a rejection, the rejected correction (not a confirmed row).
        tail.superseded_by_id = new_entry.id
        await self._save_update(tail)

        # Audit events
        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id,
                entity_type="cost_entry",
                entity_id=tail.id,
                action="cost_entry.superseded",
                payload_diff={"superseded_by_id": str(new_entry.id)},
            )
        )
        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id,
                entity_type="cost_entry",
                entity_id=new_entry.id,
                action="cost_entry.created",
                payload_diff={
                    "source": "MANUAL",
                    "status": "needs_review",
                    "correction_of": str(base.id),
                    "gross_amount": str(new_entry.gross_amount),
                },
            )
        )

        return new_entry
