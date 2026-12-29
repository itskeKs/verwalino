"""A refusal that used to be a bare code answers `{code, message}`: the same code and a German sentence (#643).

The sites that a request reaches are asserted in the API tests of their routes; here each raise of the declaration
services is run with the database faked, so that the race and stale-view refusals are covered too.
"""
import ast
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.api.property_knowledge import _QUESTION_REFUSALS
from app.core import live_principal
from app.core.config import settings
from app.declarations.review_schemas import BulkCandidateReviewRequest
from app.services import ai_settings_service, declaration_import_service, declaration_review_service, property_knowledge_service, visual_extract_service
from app.services.declaration_approval_service import _conflict
from app.services.declaration_import_service import DeclarationImportService, _BLOCKER_MESSAGES
from app.services.declaration_review_service import DeclarationReviewService

pytestmark = pytest.mark.no_db

DUPLICATE_SEQUENCE = "Diese Position ist bereits mit einem anderen Dokument belegt. Bitte laden Sie die Seite neu."
NOT_CANCELLABLE = "Der Import kann nicht mehr abgebrochen werden. Bitte laden Sie die Seite neu."
NOT_REVIEWABLE = "Der Import steht derzeit nicht zur Prüfung bereit. Bitte laden Sie die Seite neu."
INVALID_CORRECTION = "Der korrigierte Wert ist ungültig oder passt nicht zu diesem Vorschlag. Bitte prüfen Sie Ihre Eingabe."
EVIDENCE_REQUIRED = "Für mindestens einen Vorschlag fehlt die erforderliche Fundstelle."
INDIVIDUAL_REVIEW = "Mindestens ein Vorschlag muss einzeln geprüft werden."
STALE_DRAFT = "Der Entwurf wurde inzwischen geändert. Bitte prüfen Sie den aktuellen Stand erneut."
KEY_CONFLICT = ("Dieser Vorgang wurde bereits mit anderen Angaben gesendet. "
                "Bitte laden Sie die Seite neu und prüfen Sie den aktuellen Stand.")


def refusal(error: HTTPException) -> tuple[int, dict]:
    return error.status_code, error.detail


def expected(status: int, code: str, message: str) -> tuple[int, dict]:
    return status, {"code": code, "message": message}


# --- review runtime ----------------------------------------------------------------------------------------------

async def test_a_review_without_its_runtime(monkeypatch):
    @asynccontextmanager
    async def unavailable(_organization_id):
        raise RuntimeError("Human reviews require the isolated app_review database role")
        yield

    monkeypatch.setattr(live_principal, "get_review_tenant_session", unavailable)
    with pytest.raises(HTTPException) as caught:
        await anext(live_principal.get_live_review_db(SimpleNamespace(organization_id=uuid.uuid4())))
    assert refusal(caught.value) == expected(
        503, "REVIEW_RUNTIME_UNAVAILABLE",
        "Die Prüfung ist derzeit nicht verfügbar. Bitte informieren Sie den Betreiber der Installation.")


# --- visual extract ----------------------------------------------------------------------------------------------

async def test_a_visual_extract_that_cannot_be_rendered(monkeypatch):
    failed = SimpleNamespace(status="timeout", error_code="render_timeout")
    monkeypatch.setattr(visual_extract_service, "get_store", MagicMock())
    monkeypatch.setattr(visual_extract_service, "verified_bytes", MagicMock(return_value=b"%PDF"))
    monkeypatch.setattr(visual_extract_service, "run_isolated_visual_extract", MagicMock(return_value=failed))
    service = visual_extract_service.VisualExtractService(MagicMock(), MagicMock())
    service.require_parents = AsyncMock()
    service.call = AsyncMock(return_value={"replay": None, "source_sha256": "", "page_start": 1, "page_end": 2, "verified_page_count": 2})
    with pytest.raises(HTTPException) as caught:
        await service.create(uuid.uuid4(), SimpleNamespace(partition_revision_id=uuid.uuid4(), reason="Prüfung"), uuid.uuid4())
    assert refusal(caught.value) == (422, {
        "code": "VISUAL_EXTRACT_UNAVAILABLE", "reason": "render_timeout",
        "message": "Aus den Seiten dieses Belegs konnte kein Auszug erzeugt werden. Es wurde kein Auszug gespeichert."})


# --- declaration import ------------------------------------------------------------------------------------------

def import_service(monkeypatch, *, status="DRAFT", error_code=None, documents=0, sequence_taken=None, role="CLERK",
                   scalars=(), receipt=None, attempts=0) -> DeclarationImportService:
    monkeypatch.setattr(declaration_import_service, "require_declaration_import_enabled", AsyncMock())
    session = MagicMock()

    @asynccontextmanager
    async def nested():
        yield

    session.begin_nested = nested
    session.flush = AsyncMock()
    session.scalar = AsyncMock(side_effect=list(scalars) or [role, True])
    result = MagicMock()
    result.mappings.return_value.first.return_value = receipt
    session.execute = AsyncMock(return_value=result)
    service = DeclarationImportService(session, uuid.uuid4(), uuid.uuid4())
    service._imports = AsyncMock()
    service._imports.count_documents.return_value = documents
    service._imports.count_extraction_runs.return_value = attempts
    service._imports.get_by_sequence.return_value = sequence_taken
    service._imports.get_document_link.return_value = SimpleNamespace(id=uuid.uuid4(), document_role="ANNEX", sequence_no=1)
    service._documents = AsyncMock()
    service._documents.get_by_id.return_value = SimpleNamespace(title="Alt", doc_type="ANNEX")
    service._get_for_update = AsyncMock(return_value=SimpleNamespace(
        status=status, error_code=error_code, estimated_cost_usd=0, max_cost_usd=10))
    return service


def upload(service):
    return service.upload_document(uuid.uuid4(), b"%PDF", original_filename="a.pdf", mime_type="application/pdf",
                                   document_role="ANNEX", sequence_no=2)


def renumber(service):
    return service.update_document_metadata(uuid.uuid4(), uuid.uuid4(), title=None, document_role=None, sequence_no=2)


def unique_violation() -> IntegrityError:
    return IntegrityError("insert", {}, Exception('duplicate key value violates "uq_declaration_import_sequence"'))


async def refused(operation) -> tuple[int, dict]:
    with pytest.raises(HTTPException) as caught:
        await operation
    return refusal(caught.value)


async def test_an_upload_beyond_the_document_limit(monkeypatch):
    service = import_service(monkeypatch, documents=settings.declaration_max_documents)
    assert await refused(upload(service)) == expected(
        422, "DOCUMENT_LIMIT_REACHED", "Die Höchstzahl an Dokumenten für diesen Import ist erreicht.")


async def test_an_upload_to_a_taken_position(monkeypatch):
    service = import_service(monkeypatch, sequence_taken=SimpleNamespace(id=uuid.uuid4()))
    assert await refused(upload(service)) == expected(409, "DUPLICATE_DOCUMENT_SEQUENCE", DUPLICATE_SEQUENCE)


async def test_an_upload_that_loses_the_race_for_a_position(monkeypatch):
    service = import_service(monkeypatch)
    documents = MagicMock()
    documents.return_value.upload = AsyncMock(side_effect=unique_violation())
    monkeypatch.setattr(declaration_import_service, "PropertyDocumentService", documents)
    assert await refused(upload(service)) == expected(409, "DUPLICATE_DOCUMENT_SEQUENCE", DUPLICATE_SEQUENCE)


async def test_moving_a_document_to_a_taken_position(monkeypatch):
    service = import_service(monkeypatch, sequence_taken=SimpleNamespace(id=uuid.uuid4()))
    assert await refused(renumber(service)) == expected(409, "DUPLICATE_DOCUMENT_SEQUENCE", DUPLICATE_SEQUENCE)


async def test_moving_a_document_that_loses_the_race_for_a_position(monkeypatch):
    service = import_service(monkeypatch)
    service._session.flush = AsyncMock(side_effect=unique_violation())
    assert await refused(renumber(service)) == expected(409, "DUPLICATE_DOCUMENT_SEQUENCE", DUPLICATE_SEQUENCE)


async def test_a_started_import_takes_no_more_document_changes(monkeypatch):
    service = import_service(monkeypatch, status="QUEUED")
    assert await refused(upload(service)) == expected(
        409, "IMPORT_NOT_DRAFT", "Die Dokumente können nicht mehr geändert werden, weil der Import bereits gestartet oder beendet ist.")


async def test_a_request_key_used_for_another_command(monkeypatch):
    service = import_service(monkeypatch, receipt={"id": uuid.uuid4(), "actor_user_id": uuid.uuid4(), "operation": "START"})
    assert await refused(service.start(uuid.uuid4(), uuid.uuid4())) == expected(409, "QUEUE_COMMAND_CONFLICT", KEY_CONFLICT)


@pytest.mark.parametrize("status,documents,refusal_", [
    ("CANCELLED", 1, expected(409, "IMPORT_CANCELLED", "Der Import wurde abgebrochen und kann nicht gestartet werden. Bitte laden Sie die Seite neu.")),
    ("FAILED", 1, expected(409, "USE_RETRY", "Der Import ist fehlgeschlagen. Bitte laden Sie die Seite neu und nutzen Sie, falls angeboten, „Erneut versuchen“.")),
    ("QUEUED", 1, expected(409, "INVALID_IMPORT_STATUS", "Der Import kann in seinem aktuellen Status nicht gestartet werden. Bitte laden Sie die Seite neu.")),
    ("DRAFT", 0, expected(422, "IMPORT_REQUIRES_DOCUMENT", "Bitte laden Sie vor dem Start mindestens ein Dokument hoch.")),
])
async def test_a_start_that_the_status_does_not_allow(monkeypatch, status, documents, refusal_):
    service = import_service(monkeypatch, status=status, documents=documents)
    assert await refused(service.start(uuid.uuid4(), uuid.uuid4())) == refusal_


async def test_a_retry_of_an_import_that_cannot_be_retried(monkeypatch):
    service = import_service(monkeypatch, status="NEEDS_REVIEW")
    assert await refused(service.retry(uuid.uuid4(), uuid.uuid4())) == expected(
        409, "IMPORT_NOT_RETRYABLE", "Der Import kann in seinem aktuellen Status nicht erneut versucht werden. Bitte laden Sie die Seite neu.")


async def test_a_retry_without_attempts_left(monkeypatch):
    service = import_service(monkeypatch, status="FAILED", error_code="PROVIDER_TIMEOUT",
                             attempts=settings.declaration_max_attempts)
    assert await refused(service.retry(uuid.uuid4(), uuid.uuid4())) == expected(
        409, "RETRY_BUDGET_EXHAUSTED",
        "Für diesen Import sind keine weiteren Versuche möglich, weil die Höchstzahl der Versuche oder das Kostenlimit erreicht ist. "
        "Bitte starten Sie einen neuen Import.")


@pytest.mark.parametrize("status,scalars", [("APPLIED", ()), ("QUEUED", (False,))])
async def test_an_import_that_can_no_longer_be_cancelled(monkeypatch, status, scalars):
    service = import_service(monkeypatch, status=status, scalars=scalars)
    assert await refused(service.cancel(uuid.uuid4())) == expected(409, "IMPORT_CANNOT_BE_CANCELLED", NOT_CANCELLABLE)


@pytest.mark.parametrize("code,message", [
    ("DECLARATION_IMPORT_DISABLED",
     "Der Import von Teilungserklärungen ist für Ihre Organisation nicht eingerichtet. Bitte wenden Sie sich an Ihre Administration."),
    ("DECLARATION_IMPORT_DOCUMENT_MODEL_MISSING",
     "Für den Import fehlt das Modell zum Einlesen von Dokumenten. Bitte wenden Sie sich an Ihre Administration: "
     "In den Einstellungen muss unter „Dokumente einlesen“ ein Modell ausgewählt werden."),
])
async def test_an_import_the_ai_settings_do_not_allow(monkeypatch, code, message):
    monkeypatch.setattr(ai_settings_service, "effective_ai_settings", AsyncMock())
    monkeypatch.setattr(ai_settings_service, "declaration_import_blocker", lambda _: code)
    assert await refused(declaration_import_service.require_declaration_import_enabled(None, uuid.uuid4())) == expected(503, code, message)


def test_every_blocker_of_the_import_has_a_sentence():
    assert set(_BLOCKER_MESSAGES) == {ai_settings_service.DECLARATION_IMPORT_DISABLED,
                                      ai_settings_service.DECLARATION_IMPORT_DOCUMENT_MODEL_MISSING}


# --- property knowledge ----------------------------------------------------------------------------------------

def test_every_code_the_query_service_raises_has_a_sentence():
    tree = ast.parse(Path(property_knowledge_service.__file__).read_text(encoding="utf-8"))
    raised = {constant.value
              for node in ast.walk(tree)
              if isinstance(node, ast.Call) and getattr(node.func, "id", None) in {"KnowledgeQueryUnavailable", "KnowledgeQueryBudgetExceeded"}
              for constant in ast.walk(node) if isinstance(constant, ast.Constant)}
    assert raised == set(_QUESTION_REFUSALS)


# --- approval ----------------------------------------------------------------------------------------------------

GENERAL_CONFLICT = ("Der Import kann in diesem Stand nicht übernommen werden. "
                    "Bitte laden Sie die Seite neu und prüfen Sie die Angaben und Entscheidungen des Entwurfs.")


@pytest.mark.parametrize("code,message", [
    ("IDEMPOTENCY_PAYLOAD_MISMATCH", KEY_CONFLICT),
    ("ALREADY_APPLIED", "Dieser Import wurde bereits übernommen."),
    ("IMPORT_NOT_REVIEWABLE", NOT_REVIEWABLE),
    ("STALE_DRAFT_REVISION", STALE_DRAFT),
    ("OPEN_BLOCKER", "Der Import kann nicht übernommen werden, weil es noch gesperrte Hinweise gibt. Bitte klären Sie diese zuerst."),
    ("PENDING_REVIEW", "Mindestens ein Vorschlag ist noch offen oder hat Klärungsbedarf. "
                       "Bitte akzeptieren oder korrigieren Sie jeden Vorschlag, oder lehnen Sie ihn ab."),
    ("RULE_NEEDS_CLARIFICATION", "Mindestens eine Regel ist klärungsbedürftig oder nicht mehr gültig und kann nicht übernommen werden."),
    ("EVIDENCE_REQUIRED", EVIDENCE_REQUIRED),
    ("INDIVIDUAL_REVIEW_REQUIRED", INDIVIDUAL_REVIEW),
    ("DOCUMENT_ARCHIVED", "Mindestens ein Dokument dieses Imports ist archiviert. Der Import kann deshalb nicht übernommen werden."),
    ("TARGET_CHANGED", "Mindestens eine Änderung passt nicht zum aktuellen Stand des Objekts, etwa weil das Feld dort leer ist oder inzwischen geändert wurde. "
                       "Lehnen Sie diesen Vorschlag ab oder laden Sie die Seite neu."),
    ("DUPLICATE_UNIT_NUMBER", "Eine Einheitsnummer kommt mehrfach vor oder ist im Objekt bereits vergeben. "
                              "Bitte prüfen Sie die Nummern der vorgeschlagenen Einheiten."),
    ("INVALID_MEA", "Mindestens ein Miteigentumsanteil fehlt oder ist ungültig. "
                    "Bitte prüfen Sie die Miteigentumsanteile der vorhandenen und der vorgeschlagenen Einheiten."),
    ("INVALID_MEA_DENOMINATOR", "Der MEA-Nenner ist ungültig. Bitte prüfen Sie den vorgeschlagenen MEA-Nenner."),
    ("MEA_NOT_EXACTLY_CONVERTIBLE", "Mindestens ein Miteigentumsanteil lässt sich nicht ohne Rundung auf den neuen MEA-Nenner umrechnen."),
    ("MEA_SCALE_TOO_LARGE", "Der gemeinsame MEA-Nenner der Miteigentumsanteile ist zu groß."),
    ("MEA_CANONICAL_SCALE_UNCONFIRMED",
     "Die MEA-Skala des Objekts ist noch nicht bestätigt. Miteigentumsanteile und neue Einheiten können erst übernommen werden, "
     "wenn die MEA-Skala bestätigt ist oder der Import den MEA-Nenner zugleich bestätigt."),
    ("MIXED_MEA_SCALE",
     "Die Miteigentumsanteile passen nicht alle zum MEA-Nenner des Objekts. Wird der MEA-Nenner geändert, "
     "müssen die Anteile aller vorhandenen Einheiten vorliegen und genau umgerechnet sein. "
     "Bitte korrigieren Sie die abweichenden Anteile oder lehnen Sie die betroffenen Vorschläge ab."),
    ("MIXED_MEA_DENOMINATOR", "Mindestens ein Miteigentumsanteil bezieht sich nicht auf den MEA-Nenner des Objekts."),
    ("MEA_TOTAL_INVALID", "Die Summe der Miteigentumsanteile stimmt nicht mit dem MEA-Nenner überein."),
    ("INCOMPLETE_UNIT", "Einer Einheit fehlt die Nummer, die Nutzungsart oder der Miteigentumsanteil."),
    ("INCOMPLETE_PROPERTY", "Für das neue Objekt fehlt eine Pflichtangabe: Name, Straße, PLZ, Ort, Verwaltungsart oder MEA-Nenner."),
    ("DANGLING_UNIT_REFERENCE", "Der Vorschlag bezieht sich auf eine Einheit, die nicht übernommen wird. Bitte korrigieren Sie ihn oder lehnen Sie ihn ab."),
    ("DANGLING_RULE_REFERENCE", "Die Regel bezieht sich auf eine Regel, die nicht übernommen wird. Bitte korrigieren Sie sie oder lehnen Sie sie ab."),
    ("CONFLICTING_PROPERTY_FIELD", "Für dasselbe Feld sind zwei Vorschläge akzeptiert. Bitte lehnen Sie einen davon ab."),
    ("APPROVAL_SCHEMA_UNSUPPORTED", GENERAL_CONFLICT),
    ("TARGET_PROPERTY_NOT_FOUND", GENERAL_CONFLICT),
])
def test_a_refused_approval_says_why(code, message):
    assert refusal(_conflict(code)) == expected(409, code, message)


# --- review ------------------------------------------------------------------------------------------------------

def review_service(*, status="NEEDS_REVIEW") -> DeclarationReviewService:
    service = DeclarationReviewService(MagicMock(), uuid.uuid4(), uuid.uuid4())
    service._reviews = AsyncMock()
    service._reviews.lock_import.return_value = SimpleNamespace(status=status, draft_revision=3, id=uuid.uuid4())
    return service


def bulk(ids) -> BulkCandidateReviewRequest:
    return BulkCandidateReviewRequest(draft_revision=3, candidate_ids=ids, decision="ACCEPTED")


@pytest.mark.parametrize("ids,code,message", [
    (["not-an-id"], "INVALID_CANDIDATE_ID", "Die Auswahl enthält einen ungültigen Vorschlag. Bitte laden Sie die Seite neu."),
    (["2b3f0c1e-0d5e-4d0b-9a3a-5d8c1f0e7a11"] * 2, "DUPLICATE_CANDIDATE_ID",
     "Die Auswahl enthält einen Vorschlag mehrfach. Bitte laden Sie die Seite neu."),
])
async def test_a_bulk_selection_that_is_malformed(ids, code, message):
    assert await refused(review_service().review_bulk(uuid.uuid4(), bulk(ids))) == expected(422, code, message)


async def test_a_bulk_selection_with_a_proposal_for_single_review(monkeypatch):
    service = review_service()
    service._reviews.lock_candidates.return_value = [SimpleNamespace(id=uuid.uuid4())]
    service._candidate_context = AsyncMock(return_value=({}, {}))
    monkeypatch.setattr(declaration_review_service, "_policy", lambda *_: SimpleNamespace(requires_individual_review=True))
    assert await refused(service.review_bulk(uuid.uuid4(), bulk([str(uuid.uuid4())]))) == expected(
        409, "INDIVIDUAL_REVIEW_REQUIRED", INDIVIDUAL_REVIEW)


@pytest.mark.parametrize("state,database_text,status,code,message", [
    ("42501", "permission denied", 409, "REVIEW_AUTHORITY_CHANGED",
     "Ihre Berechtigung für diese Prüfung hat sich inzwischen geändert. Bitte laden Sie die Seite neu."),
    ("40001", "serialization failure", 409, "STALE_DRAFT_REVISION", STALE_DRAFT),
    ("22023", "IDEMPOTENCY_KEY_CONFLICT", 409, "IDEMPOTENCY_KEY_CONFLICT", KEY_CONFLICT),
    ("22023", "IMPORT_NOT_REVIEWABLE", 409, "IMPORT_NOT_REVIEWABLE", NOT_REVIEWABLE),
    ("22023", "REVIEW_CANDIDATE_NOT_FOUND", 422, "REVIEW_CANDIDATE_NOT_FOUND", "Vorschlag nicht gefunden. Bitte laden Sie die Seite neu."),
    ("22023", "INVALID_REVIEW_COMMAND", 422, "INVALID_REVIEW_COMMAND", "Die Prüfentscheidung ist ungültig. Bitte prüfen Sie Ihre Angaben."),
    ("22023", "EVIDENCE_REQUIRED", 422, "EVIDENCE_REQUIRED", EVIDENCE_REQUIRED),
    ("22023", "COMMENT_REQUIRED", 422, "COMMENT_REQUIRED", "Bitte begründen Sie Ihre Entscheidung im Kommentarfeld."),
    ("22023", "INDIVIDUAL_REVIEW_REQUIRED", 409, "INDIVIDUAL_REVIEW_REQUIRED", INDIVIDUAL_REVIEW),
])
async def test_a_refusal_of_the_database_command(state, database_text, status, code, message):
    class DatabaseRefusal(Exception):
        sqlstate = state

    command = AsyncMock(side_effect=DBAPIError("select", {}, DatabaseRefusal(database_text)))
    assert await refused(review_service()._review_command(command)) == expected(status, code, message)


async def test_a_preview_of_an_import_that_is_not_in_review():
    assert await refused(review_service(status="APPLIED").preview(uuid.uuid4())) == expected(409, "IMPORT_NOT_REVIEWABLE", NOT_REVIEWABLE)


async def test_a_decision_on_an_import_that_is_not_in_review():
    assert await refused(review_service(status="APPLIED")._lock_reviewable(uuid.uuid4(), 3)) == expected(
        409, "IMPORT_NOT_REVIEWABLE", NOT_REVIEWABLE)


async def test_a_decision_on_an_older_draft():
    assert await refused(review_service()._lock_reviewable(uuid.uuid4(), 2)) == expected(409, "STALE_DRAFT_REVISION", STALE_DRAFT)


async def test_the_old_approval_entry():
    assert await refused(review_service().approval_not_implemented(uuid.uuid4())) == expected(
        409, "APPROVAL_NOT_IMPLEMENTED", "Die Freigabe ist auf diesem Weg nicht möglich.")


@pytest.mark.parametrize("candidate_type,field_key,value", [
    ("PROPERTY_FIELD", "unknown_field", "x"),  # no kind to read a plain value as
    ("PROPERTY_FIELD", "name", {"kind": "MEA"}),  # not a value at all
    ("PROPERTY_FIELD", "name", {"kind": "INTEGER", "value": 1}),  # a value of another kind than the field
    ("RULE", None, "x"),  # a composite proposal needs an object
    ("UNIT_CREATE", None, {}),  # an empty composite
    ("LAND_PARCEL", None, {"a": 1}),  # a type that cannot be corrected
])
def test_a_correction_that_does_not_fit_the_proposal(candidate_type, field_key, value):
    candidate = SimpleNamespace(candidate_type=candidate_type, field_key=field_key, subject_key="property:name",
                                proposed_value_json={})
    with pytest.raises(HTTPException) as caught:
        review_service()._canonical_correction(candidate, value)
    assert refusal(caught.value) == expected(422, "INVALID_CORRECTION_VALUE", INVALID_CORRECTION)


@pytest.mark.parametrize("decision,risk,code,message", [
    ("ACCEPTED", "CRITICAL", "EVIDENCE_REQUIRED", EVIDENCE_REQUIRED),
    ("NEEDS_CLARIFICATION", "LOW", "COMMENT_REQUIRED", "Bitte begründen Sie Ihre Entscheidung im Kommentarfeld."),
    ("REJECTED", "LOW", "COMMENT_REQUIRED", "Bitte begründen Sie Ihre Entscheidung im Kommentarfeld."),
])
def test_a_decision_that_misses_what_it_needs(monkeypatch, decision, risk, code, message):
    monkeypatch.setattr(declaration_review_service, "_policy", lambda *_: SimpleNamespace(risk_class=risk))
    candidate = SimpleNamespace(id=uuid.uuid4(), operation="UPDATE", candidate_type="RULE", proposed_value_json={})
    with pytest.raises(HTTPException) as caught:
        review_service()._validate_decision(candidate, decision, None, {}, {})
    assert refusal(caught.value) == expected(422, code, message)


def test_accepting_alternatives_requires_a_correction_or_rejection():
    candidate = SimpleNamespace(
        id=uuid.uuid4(), candidate_type="UNIT_CREATE", operation="CREATE",
        proposed_value_json={"location": {"alternatives": [{"value": "links"}, {"value": "rechts"}]}},
    )
    with pytest.raises(HTTPException) as caught:
        review_service()._validate_decision(candidate, "ACCEPTED", None, {}, {})
    assert refusal(caught.value) == expected(
        422, "PROPOSAL_HAS_ALTERNATIVES",
        "Dieser Vorschlag enthält abweichende Fassungen. Bitte speichern Sie die richtige als Korrektur oder lehnen Sie ihn ab.",
    )
