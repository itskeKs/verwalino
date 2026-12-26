"""Draft lifecycle rules for declaration imports; no extraction runs in HTTP."""

from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.declaration_import import DeclarationImport, DeclarationImportDocument
from app.core.config import settings
from app.models.property_document import PropertyDocument
from app.repositories.declaration_candidate_repo import DeclarationCandidateRepository
from app.repositories.declaration_import_repo import DeclarationImportRepository
from app.repositories.property_document_repo import PropertyDocumentRepository
from app.repositories.property_repo import PropertyRepository
from app.services.property_document_service import PropertyDocumentService

ACTIVE_OR_COMPLETE_STATUSES = {
    "QUEUED", "PREFLIGHT", "EXTRACTING", "RECONCILING", "RETRY_WAIT",
    "NEEDS_REVIEW", "APPLYING", "APPLIED",
}

# What `declaration_import_blocker` tells the person, by its code.
_BLOCKER_MESSAGES = {
    "DECLARATION_IMPORT_DISABLED": "Der Import von Teilungserklärungen ist für Ihre Organisation nicht eingerichtet. "
                                   "Bitte wenden Sie sich an Ihre Administration.",
    "DECLARATION_IMPORT_DOCUMENT_MODEL_MISSING": "Für den Import fehlt das Modell zum Einlesen von Dokumenten. "
        "Bitte wenden Sie sich an Ihre Administration: In den Einstellungen muss unter „Dokumente einlesen“ "
        "ein Modell ausgewählt werden.",
}
_DUPLICATE_SEQUENCE = {"code": "DUPLICATE_DOCUMENT_SEQUENCE", "message": (
    "Diese Position ist bereits mit einem anderen Dokument belegt. Bitte laden Sie die Seite neu.")}
_NOT_CANCELLABLE = {"code": "IMPORT_CANNOT_BE_CANCELLED", "message": (
    "Der Import kann nicht mehr abgebrochen werden. Bitte laden Sie die Seite neu.")}


async def require_declaration_import_enabled(db, organization_id) -> None:
    """Reject write-side import work unless the organization's AI settings allow the import to run."""
    from app.services.ai_settings_service import declaration_import_blocker, effective_ai_settings
    blocker = declaration_import_blocker(await effective_ai_settings(db, organization_id))
    if blocker is not None:
        raise HTTPException(status_code=503, detail={"code": blocker, "message": _BLOCKER_MESSAGES[blocker]})


class DeclarationImportService:
    def __init__(self, session: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID):
        self._session = session
        self._org_id = org_id
        self._user_id = user_id
        self._imports = DeclarationImportRepository(session, org_id)
        self._documents = PropertyDocumentRepository(session, org_id)
        self._candidates = DeclarationCandidateRepository(session, org_id)

    async def create(
        self, mode: str, target_property_id: uuid.UUID | None
    ) -> DeclarationImport:
        await require_declaration_import_enabled(self._session, self._org_id)
        if mode not in {"NEW_PROPERTY", "EXISTING_PROPERTY"}:
            raise HTTPException(status_code=422, detail="Die Importart ist ungültig. Bitte starten Sie den Import erneut.")
        if mode == "EXISTING_PROPERTY" and target_property_id is None:
            raise HTTPException(status_code=422, detail="Bitte wählen Sie das Objekt aus, für das importiert werden soll.")
        if mode == "NEW_PROPERTY" and target_property_id is not None:
            raise HTTPException(status_code=422, detail="Beim Import eines neuen Objekts darf kein bestehendes Objekt angegeben werden.")
        await self._imports.lock_acl()
        draft_id = uuid.uuid4()
        if not await self._session.scalar(text("SELECT property_import_row_access(:org,jsonb_build_object("
                "'id',CAST(:id AS uuid),'organization_id',CAST(:org AS uuid),'mode',CAST(:mode AS text),"
                "'initiated_by',CAST(:actor AS uuid),'status','DRAFT','target_property_id',CAST(:target AS uuid)),"
                "'prepare',true)"),
                {'org': self._org_id, 'id': draft_id, 'mode': mode, 'actor': self._user_id, 'target': target_property_id}):
            raise HTTPException(status_code=404, detail="Der Import kann nicht gestartet werden, weil das Objekt nicht zugänglich ist, Ihnen das Recht „Bearbeiten“ fehlt oder Quellen- und Finanzaktionen derzeit pausiert sind.")
        if target_property_id is not None and await PropertyRepository(
            self._session, self._org_id
        ).get_by_id(target_property_id) is None:
            raise HTTPException(status_code=404, detail="Objekt nicht gefunden.")
        return await self._imports.create(
            DeclarationImport(
                id=draft_id,
                organization_id=self._org_id,
                mode=mode,
                target_property_id=target_property_id,
                applied_property_id=None,
                status="DRAFT",
                initiated_by=self._user_id,
                max_cost_usd=settings.declaration_max_cost_usd,
            )
        )

    async def get(self, import_id: uuid.UUID) -> DeclarationImport:
        await self._imports.lock_acl()
        if not await self._session.scalar(text("SELECT property_import_runtime_access(:org,:job,'read')"),
                {'org': self._org_id, 'job': import_id}):
            raise HTTPException(status_code=404, detail="Import nicht gefunden.")
        item = await self._imports.get_by_id(import_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Import nicht gefunden.")
        return item

    async def list_documents(
        self, import_id: uuid.UUID
    ) -> list[tuple[DeclarationImportDocument, PropertyDocument]]:
        await self.get(import_id)
        return list(await self._imports.list_documents(import_id))

    async def upload_document(
        self,
        import_id: uuid.UUID,
        file_bytes: bytes,
        *,
        original_filename: str,
        mime_type: str,
        document_role: str,
        sequence_no: int,
    ) -> PropertyDocument:
        await require_declaration_import_enabled(self._session, self._org_id)
        item = await self._get_for_update(import_id)
        self._require_draft(item)
        if await self._imports.count_documents(import_id) >= settings.declaration_max_documents:
            raise HTTPException(status_code=422, detail={
                "code": "DOCUMENT_LIMIT_REACHED",
                "message": "Die Höchstzahl an Dokumenten für diesen Import ist erreicht.",
            })
        if await self._imports.get_by_sequence(import_id, sequence_no) is not None:
            raise HTTPException(status_code=409, detail=_DUPLICATE_SEQUENCE)
        try:
            async with self._session.begin_nested():
                document, _link = await PropertyDocumentService(
                    self._session, self._org_id, self._user_id
                ).upload(
                    import_id,
                    file_bytes,
                    original_filename=original_filename,
                    mime_type=mime_type,
                    document_role=document_role,
                    sequence_no=sequence_no,
                )
        except IntegrityError as exc:
            if "uq_declaration_import_sequence" in str(exc.orig):
                raise HTTPException(status_code=409, detail=_DUPLICATE_SEQUENCE) from None
            raise
        return document

    async def update_document_metadata(
        self,
        import_id: uuid.UUID,
        document_id: uuid.UUID,
        *,
        title: str | None,
        document_role: str | None,
        sequence_no: int | None,
    ) -> tuple[PropertyDocument, DeclarationImportDocument]:
        item = await self._get_for_update(import_id)
        self._require_draft(item)
        link = await self._imports.get_document_link(import_id, document_id)
        document = await self._documents.get_by_id(document_id)
        if link is None or document is None:
            raise HTTPException(status_code=404, detail="Dokument dieses Imports nicht gefunden.")
        if document_role is not None:
            from app.services.property_document_service import DOCUMENT_ROLES

            if document_role not in DOCUMENT_ROLES:
                raise HTTPException(status_code=422, detail="Der Dokumenttyp ist ungültig. Bitte wählen Sie einen der angebotenen Dokumenttypen.")
        next_document_role = document_role or link.document_role
        next_title = title if title is not None else document.title
        next_sequence_no = link.sequence_no
        if sequence_no is not None:
            if sequence_no < 1:
                raise HTTPException(status_code=422, detail="Die Position des Dokuments muss mindestens 1 sein.")
            other = await self._imports.get_by_sequence(import_id, sequence_no)
            if other is not None and other.id != link.id:
                raise HTTPException(status_code=409, detail=_DUPLICATE_SEQUENCE)
            next_sequence_no = sequence_no
        try:
            async with self._session.begin_nested():
                link.document_role = next_document_role
                document.doc_type = next_document_role
                document.title = next_title
                link.sequence_no = next_sequence_no
                await self._session.flush()
        except IntegrityError as exc:
            if "uq_declaration_import_sequence" in str(exc.orig):
                raise HTTPException(status_code=409, detail=_DUPLICATE_SEQUENCE) from None
            raise
        return document, link

    async def _queue_command(self, import_id: uuid.UUID, key: uuid.UUID, operation: str):
        await require_declaration_import_enabled(self._session, self._org_id)
        await self._imports.lock_acl()
        role = await self._session.scalar(text("SELECT scope_actor_role(:org)"), {"org": self._org_id})
        if role not in {"OWNER_ADMIN", "CLERK"}:
            raise HTTPException(status_code=403, detail="Sie dürfen keine Daten ändern. Bitte wenden Sie sich an Ihre Administration.")
        if not await self._session.scalar(text("SELECT property_source_permitted(:org,'declaration_import',:job,'prepare')"),
            {"org":self._org_id,"job":import_id}):
            raise HTTPException(status_code=404,detail="Import nicht gefunden oder nicht zugänglich.")
        item = await self._get_for_update(import_id)
        receipt = (await self._session.execute(text("SELECT id,actor_user_id,operation FROM declaration_queue_request WHERE organization_id=:org AND import_id=:job AND request_key=:key"),
            {"org": self._org_id, "job": import_id, "key": key})).mappings().first()
        if receipt:
            if receipt['actor_user_id'] != self._user_id or receipt['operation'] != operation:
                raise HTTPException(status_code=409, detail={"code": "QUEUE_COMMAND_CONFLICT", "message": (
                    "Dieser Vorgang wurde bereits mit anderen Angaben gesendet. "
                    "Bitte laden Sie die Seite neu und prüfen Sie den aktuellen Stand.")})
            item.command_receipt_id = receipt['id']
            return item
        if operation == 'START':
            if item.status == 'CANCELLED':
                raise HTTPException(status_code=409, detail={"code": "IMPORT_CANCELLED", "message": (
                    "Der Import wurde abgebrochen und kann nicht gestartet werden. Bitte laden Sie die Seite neu.")})
            if item.status == 'FAILED':
                raise HTTPException(status_code=409, detail={"code": "USE_RETRY", "message": (
                    "Der Import ist fehlgeschlagen. "
                    "Bitte laden Sie die Seite neu und nutzen Sie, falls angeboten, „Erneut versuchen“.")})
            if item.status != 'DRAFT':
                raise HTTPException(status_code=409, detail={"code": "INVALID_IMPORT_STATUS", "message": (
                    "Der Import kann in seinem aktuellen Status nicht gestartet werden. Bitte laden Sie die Seite neu.")})
            if await self._imports.count_documents(import_id) == 0:
                raise HTTPException(status_code=422, detail={
                    "code": "IMPORT_REQUIRES_DOCUMENT",
                    "message": "Bitte laden Sie vor dem Start mindestens ein Dokument hoch.",
                })
        else:
            retryable = item.status in {'FAILED', 'RETRY_WAIT'} and item.error_code in {
                'PROVIDER_TIMEOUT', 'PROVIDER_INCOMPLETE', 'PROVIDER_RATE_LIMIT',
                'PROVIDER_SERVER_ERROR', 'PROVIDER_CONNECTION_ERROR', 'OCR_TIMEOUT', 'WORKER_INTERRUPTED'}
            permission_cancelled = item.status == 'CANCELLED' and item.error_code in {
                'JOB_PRINCIPAL_UNVERIFIED', 'JOB_PERMISSION_CHANGED'}
            if not (retryable or permission_cancelled):
                raise HTTPException(status_code=409, detail={"code": "IMPORT_NOT_RETRYABLE", "message": (
                    "Der Import kann in seinem aktuellen Status nicht erneut versucht werden. Bitte laden Sie die Seite neu.")})
            if (await self._imports.count_extraction_runs(import_id) >= settings.declaration_max_attempts
                or item.estimated_cost_usd >= item.max_cost_usd):
                raise HTTPException(status_code=409, detail={"code": "RETRY_BUDGET_EXHAUSTED", "message": (
                    "Für diesen Import sind keine weiteren Versuche möglich, weil die Höchstzahl der Versuche "
                    "oder das Kostenlimit erreicht ist. Bitte starten Sie einen neuen Import.")})
        from app.repositories.organization_ai_settings_repo import OrganizationAiSettingsRepository
        from app.services.ai_settings_service import require_organization_ai_budget
        await require_organization_ai_budget(self._session, self._org_id, item.max_cost_usd)
        # The worker holds the import's cap against the monthly limit for the reading model as well; refusing here
        # keeps an import it would end terminally from being accepted.
        ai_row = await OrganizationAiSettingsRepository(self._session, self._org_id).get()
        if ai_row is not None and ai_row.document_model:
            await require_organization_ai_budget(self._session, self._org_id, item.max_cost_usd, model=ai_row.document_model)
        receipt_id = await self._session.scalar(text("SELECT record_declaration_queue_request(:org,:job,:key,:operation)"),
            {"org": self._org_id, "job": import_id, "key": key, "operation": operation})
        await self._session.refresh(item)
        item.command_receipt_id = receipt_id
        return item

    async def start(self, import_id: uuid.UUID, key: uuid.UUID) -> DeclarationImport:
        return await self._queue_command(import_id, key, 'START')

    async def cancel(self, import_id: uuid.UUID) -> DeclarationImport:
        item = await self._get_for_update(import_id)
        if item.status == "CANCELLED":
            return item
        if item.status in {"APPLYING", "APPLIED"}:
            raise HTTPException(status_code=409, detail=_NOT_CANCELLABLE)
        if not await self._session.scalar(text("SELECT cancel_declaration_work(:org,:job)"),
            {"org": self._org_id, "job": import_id}):
            raise HTTPException(status_code=409, detail=_NOT_CANCELLABLE)
        await self._session.refresh(item)
        return item

    async def retry(self, import_id: uuid.UUID, key: uuid.UUID) -> DeclarationImport:
        return await self._queue_command(import_id, key, 'RETRY')

    async def list_candidates(self, import_id: uuid.UUID):
        await self.get(import_id)
        return await self._candidates.list_by_import(import_id)

    @staticmethod
    def _require_draft(item: DeclarationImport) -> None:
        if item.status != "DRAFT":
            raise HTTPException(status_code=409, detail={"code": "IMPORT_NOT_DRAFT", "message": (
                "Die Dokumente können nicht mehr geändert werden, weil der Import bereits gestartet oder beendet ist.")})

    async def _get_for_update(self, import_id: uuid.UUID) -> DeclarationImport:
        await self._imports.lock_acl()
        if not await self._session.scalar(text("SELECT property_import_runtime_access(:org,:job,'prepare')"),
                {'org': self._org_id, 'job': import_id}):
            raise HTTPException(status_code=404, detail="Import nicht gefunden.")
        item = await self._imports.get_by_id_for_update(import_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Import nicht gefunden.")
        return item
