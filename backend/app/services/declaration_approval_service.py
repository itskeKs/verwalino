"""One-transaction application of a reviewed declaration import."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from app.core.tenant import AuthContext
from app.services.authorization_service import AuthorizationService
from app.services.property_data_domain_service import PropertyDataDomainService
from app.services.idempotency_service import IdempotencyService

from app.declarations.approval import (
    ApprovalConflict,
    build_approval_plan,
    build_existing_approval_plan,
)
from app.declarations.review_schemas import ApprovalRequest
from app.models.audit_event import AuditEvent
from app.repositories.audit_repo import AuditRepository
from app.repositories.declaration_import_repo import DeclarationImportRepository
from app.repositories.declaration_review_repo import DeclarationReviewRepository
from app.repositories.property_knowledge_repo import PropertyKnowledgeRepository
from app.repositories.property_repo import PropertyRepository
from app.repositories.unit_repo import UnitRepository
from app.services.quota_service import lock_quota, require_counts

# What each refused approval says; a conflict code of `declarations/approval.py` without its own sentence gets the general one.
_CONFLICT_MESSAGE = ("Der Import kann in diesem Stand nicht übernommen werden. "
                     "Bitte laden Sie die Seite neu und prüfen Sie die Angaben und Entscheidungen des Entwurfs.")
_CONFLICT_MESSAGES = {
    "IDEMPOTENCY_PAYLOAD_MISMATCH": "Dieser Vorgang wurde bereits mit anderen Angaben gesendet. "
                                    "Bitte laden Sie die Seite neu und prüfen Sie den aktuellen Stand.",
    "ALREADY_APPLIED": "Dieser Import wurde bereits übernommen.",
    "IMPORT_NOT_REVIEWABLE": "Der Import steht derzeit nicht zur Prüfung bereit. Bitte laden Sie die Seite neu.",
    "STALE_DRAFT_REVISION": "Der Entwurf wurde inzwischen geändert. Bitte prüfen Sie den aktuellen Stand erneut.",
    "OPEN_BLOCKER": "Der Import kann nicht übernommen werden, weil es noch gesperrte Hinweise gibt. "
                    "Bitte klären Sie diese zuerst.",
    "PENDING_REVIEW": "Mindestens ein Vorschlag ist noch offen oder hat Klärungsbedarf. "
                      "Bitte akzeptieren oder korrigieren Sie jeden Vorschlag, oder lehnen Sie ihn ab.",
    "RULE_NEEDS_CLARIFICATION": "Mindestens eine Regel ist klärungsbedürftig oder nicht mehr gültig und kann nicht übernommen werden.",
    "EVIDENCE_REQUIRED": "Für mindestens einen Vorschlag fehlt die erforderliche Fundstelle.",
    "INDIVIDUAL_REVIEW_REQUIRED": "Mindestens ein Vorschlag muss einzeln geprüft werden.",
    "DOCUMENT_ARCHIVED": "Mindestens ein Dokument dieses Imports ist archiviert. "
                         "Der Import kann deshalb nicht übernommen werden.",
    "TARGET_CHANGED": "Mindestens eine Änderung passt nicht zum aktuellen Stand des Objekts, etwa weil das Feld dort leer ist oder inzwischen geändert wurde. "
                      "Lehnen Sie diesen Vorschlag ab oder laden Sie die Seite neu.",
    "DUPLICATE_UNIT_NUMBER": "Eine Einheitsnummer kommt mehrfach vor oder ist im Objekt bereits vergeben. "
                             "Bitte prüfen Sie die Nummern der vorgeschlagenen Einheiten.",
    "INVALID_MEA": "Mindestens ein Miteigentumsanteil fehlt oder ist ungültig. "
                   "Bitte prüfen Sie die Miteigentumsanteile der vorhandenen und der vorgeschlagenen Einheiten.",
    "INVALID_MEA_DENOMINATOR": "Der MEA-Nenner ist ungültig. Bitte prüfen Sie den vorgeschlagenen MEA-Nenner.",
    "MEA_NOT_EXACTLY_CONVERTIBLE": "Mindestens ein Miteigentumsanteil lässt sich nicht ohne Rundung "
                                   "auf den neuen MEA-Nenner umrechnen.",
    "MEA_SCALE_TOO_LARGE": "Der gemeinsame MEA-Nenner der Miteigentumsanteile ist zu groß.",
    "MEA_CANONICAL_SCALE_UNCONFIRMED": "Die MEA-Skala des Objekts ist noch nicht bestätigt. "
        "Miteigentumsanteile und neue Einheiten können erst übernommen werden, wenn die MEA-Skala bestätigt ist "
        "oder der Import den MEA-Nenner zugleich bestätigt.",
    "MIXED_MEA_SCALE": "Die Miteigentumsanteile passen nicht alle zum MEA-Nenner des Objekts. "
        "Wird der MEA-Nenner geändert, müssen die Anteile aller vorhandenen Einheiten vorliegen und genau umgerechnet sein.",
    "MIXED_MEA_DENOMINATOR": "Mindestens ein Miteigentumsanteil bezieht sich nicht auf den MEA-Nenner des Objekts.",
    "MEA_TOTAL_INVALID": "Die Summe der Miteigentumsanteile stimmt nicht mit dem MEA-Nenner überein.",
}


class DeclarationApprovalService:
    """Publish a reviewed import atomically in the request-owned transaction."""

    def __init__(self, session: AsyncSession, organization_id: uuid.UUID, user_id: uuid.UUID):
        self._session = session
        self._organization_id = organization_id
        self._user_id = user_id
        self._imports = DeclarationImportRepository(session, organization_id)
        self._reviews = DeclarationReviewRepository(session, organization_id)
        self._knowledge = PropertyKnowledgeRepository(session, organization_id)
        self._audit = AuditRepository(session, organization_id)

    async def approve(self, import_id: uuid.UUID, request: ApprovalRequest) -> dict:
        auth = AuthContext(self._user_id, self._organization_id, "")
        # Also protect direct service callers; the HTTP dependency takes this
        # exclusive lock before rechecking the live principal or source rows.
        await AuthorizationService(self._session, auth)._lock(exclusive=True)
        payload = request.model_dump(mode="json")
        if request.new_property_audience is not None:
            for grant in payload["new_property_audience"]["grants"]:
                grant["capabilities"] = sorted(grant["capabilities"])
            payload["new_property_audience"]["grants"].sort(key=lambda grant: grant["user_id"])
        digest = IdempotencyService.digest(payload)
        item = await self._reviews.lock_import(import_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Import nicht gefunden.")
        capability = 'prepare' if item.mode == 'NEW_PROPERTY' and item.status != 'APPLIED' else 'approve'
        if not await self._session.scalar(text('SELECT property_import_runtime_access(:org,:job,:capability)'),
                {'org': self._organization_id, 'job': item.id, 'capability': capability}):
            raise HTTPException(404, "Dieser Import ist nicht zugänglich.")
        if item.status == "APPLIED":
            # Explicit publication receipts already require current authority in
            # PREPARATION; the runtime gate adds this requirement for legacy rows
            # when source enforcement is enabled.
            if item.publication_domain_id is not None and not await self._session.scalar(text(
                    "SELECT property_source_access(:org,'declaration_import',:id,'approve')"),
                    {'org': self._organization_id, 'id': item.id}):
                raise HTTPException(404, "Dieser Import ist nicht zugänglich.")
            if item.approval_idempotency_key == request.idempotency_key and item.approval_result_json is not None:
                if (item.approval_request_digest is not None and item.approval_request_digest != digest
                        or item.approval_request_digest is None and request.new_property_audience is not None):
                    raise _conflict("IDEMPOTENCY_PAYLOAD_MISMATCH")
                return item.approval_result_json
            raise _conflict("ALREADY_APPLIED")
        if item.status != "NEEDS_REVIEW":
            raise _conflict("IMPORT_NOT_REVIEWABLE")
        if item.draft_revision != request.draft_revision:
            raise _conflict("STALE_DRAFT_REVISION")

        audience = request.new_property_audience
        domain_service = PropertyDataDomainService(self._session, auth)
        if item.mode == 'NEW_PROPERTY' and audience is None and await self._session.scalar(text(
                'SELECT property_source_security_mode(:org)'), {'org':self._organization_id}) != 'PREPARATION':
            raise HTTPException(422, 'Für das neue Objekt müssen die Gebäudedatenrechte ausdrücklich festgelegt werden. Dafür sind Administratorrechte erforderlich.')
        if audience is not None:
            await domain_service._require_administration()
            if item.mode != "NEW_PROPERTY":
                raise HTTPException(422, "Gebäudedatenrechte können hier nur beim Import eines neuen Objekts festgelegt werden.")
            if item.initiated_by != self._user_id or not await self._session.scalar(text(
                "SELECT property_source_access(:org,'declaration_import',:id,'prepare')"),
                {"org": self._organization_id, "id": item.id}):
                raise HTTPException(404, "Sie können die Gebäudedatenrechte bei diesem Import nicht festlegen. Das ist nur möglich, wenn Sie den Import selbst gestartet und alle Dokumente selbst hochgeladen haben und keines der Dokumente zu einem anderen Import oder schon zu einem Objekt gehört.")
            if not any(grant.user_id == self._user_id and {'read','prepare','approve'} <= grant.capabilities
                       for grant in audience.grants):
                raise HTTPException(422, "Bitte erteilen Sie sich selbst für das neue Objekt ausdrücklich die Rechte „Lesen“, „Bearbeiten“ und „Freigeben“.")

        await lock_quota(self._session, self._organization_id)
        candidates = await self._reviews.lock_all_candidates(import_id)
        evidence = await self._reviews.lock_evidence_for([candidate.id for candidate in candidates])
        issues = await self._reviews.issues_for_import(import_id, for_update=True)
        document_rows = await self._imports.lock_documents_for_approval(import_id)
        documents = [document for _link, document in document_rows]
        try:
            if item.mode == "EXISTING_PROPERTY":
                if item.target_property_id is None:
                    raise ApprovalConflict("EXISTING_PROPERTY_TARGET_REQUIRED")
                properties = PropertyRepository(
                    self._session, self._organization_id
                )
                property_row = await properties.get_by_id_for_update(item.target_property_id)
                if property_row is None:
                    raise ApprovalConflict("TARGET_PROPERTY_NOT_FOUND")
                units = await UnitRepository(self._session, self._organization_id).list_by_property_for_update(
                    property_row.id
                )
                rules = await properties.list_effective_rules_for_update(property_row.id)
                existing_assignments = await properties.list_assignments_for_update(
                    property_row.id
                )
                existing_document_relations = await properties.list_document_relations_for_update(
                    property_row.id
                )
                plan = build_existing_approval_plan(
                    item, candidates, evidence, issues, documents, property_row, units, rules,
                    existing_assignments, existing_document_relations,
                )
            else:
                plan = build_approval_plan(item, candidates, evidence, issues, documents)
        except ApprovalConflict as exc:
            raise _conflict(exc.code) from exc

        await require_counts(self._session, self._organization_id,
                             properties=plan.summary['properties_created'],
                             units=plan.summary['units_created'])
        approved_at = datetime.now(timezone.utc)
        if audience is not None:
            domain, publisher_grant_id = await domain_service.prepare_new_audience(plan.property_id, audience)
        if item.mode == "NEW_PROPERTY":
            await self._knowledge.create_destination(plan)
        if audience is not None:
            item.publication_domain_id = domain.id
            item.publication_grant_id = publisher_grant_id
        result = plan.response(item.draft_revision)
        # Publication context must exist before original/derived writes resolve
        # their audience. No intermediate state commits outside this transaction.
        item.approved_by = self._user_id
        item.approved_at = approved_at
        item.approval_idempotency_key = request.idempotency_key
        item.applied_property_id = plan.property_id
        item.approval_result_json = result
        item.approval_request_digest = digest
        item.status = "APPLIED"
        item.current_stage = "applied"
        await self._session.flush()
        if item.mode == "EXISTING_PROPERTY":
            await self._knowledge.apply_existing(plan, self._user_id, approved_at, documents)
        else:
            await self._knowledge.apply(plan, self._user_id, approved_at, documents)
        if item.mode == "EXISTING_PROPERTY" and plan.mea_scale_confirmed:
            await self._audit.create(AuditEvent(
                organization_id=self._organization_id,
                actor_user_id=self._user_id,
                entity_type="property",
                entity_id=plan.property_id,
                action="property.mea_scale_confirmed",
                payload_diff={
                    "old_scale": {
                        "mea_scale_status": plan.previous_mea_scale_status,
                        "mea_denominator": plan.previous_mea_denominator,
                    },
                    "new_scale": {
                        "mea_scale_status": "CONFIRMED",
                        "mea_denominator": plan.mea_denominator,
                    },
                    "existing_values_confirmed_as_numerators": True,
                },
            ))
        await self._audit.create(AuditEvent(
            organization_id=self._organization_id,
            actor_user_id=self._user_id,
            entity_type="declaration_import",
            entity_id=item.id,
            action="declaration_import.applied",
            payload_diff={
                "import_id": str(item.id),
                "property_id": str(plan.property_id),
                "summary": plan.summary,
            },
        ))
        await self._session.flush()
        return result


def _conflict(code: str) -> HTTPException:
    message = _CONFLICT_MESSAGES[code] if code in _CONFLICT_MESSAGES else _CONFLICT_MESSAGE
    return HTTPException(status_code=409, detail={"code": code, "message": message})
