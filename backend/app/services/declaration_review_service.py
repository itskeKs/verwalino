"""Review policy boundary for immutable declaration extraction proposals."""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Sequence

from fastapi import HTTPException
from pydantic import TypeAdapter, ValidationError
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.declarations.approval import ApprovalConflict, changed_targets
from app.declarations.policy import CandidateContext, CandidateDecision, classify_candidate
from app.declarations.review_schemas import (
    ApprovalPreviewOut,
    BulkCandidateReviewRequest,
    CandidateOut,
    CandidateReviewRequest,
    EvidenceOut,
    IssueOut,
    ReviewImportOut,
)
from app.declarations.schemas import (
    DocumentRelationPayload,
    EvidencePayload,
    FactPayload,
    NormalizedValue,
    RulePayload,
    core_subject_prefix,
)
from app.declarations.settlement import (
    SETTLEMENTS, TERMINAL, EffectiveGraph, PropertyScale, accept_refusal, effective_value, has_conflict, open_issues,
    settlement_hint,
)
from app.models.declaration_candidate import (
    DeclarationCandidate,
    DeclarationCandidateEvidence,
    DeclarationCandidateIssue,
)
from app.repositories.declaration_review_repo import DeclarationReviewRepository
from app.repositories.property_repo import PropertyRepository
from app.repositories.unit_repo import UnitRepository
from app.services.declaration_approval_service import DeclarationApprovalService, conflict_message
from app.services.idempotency_service import IdempotencyService

_REJECTION_COMMENT_TYPES = {
    "UPDATE", "RULE", "DOCUMENT_RELATION", "MEA_RESCALE", "WARNING", "BLOCKER"
}

# What each refusal of the review says, by its code.
_REFUSALS = {
    "INVALID_CANDIDATE_ID": "Die Auswahl enthält einen ungültigen Vorschlag. Bitte laden Sie die Seite neu.",
    "DUPLICATE_CANDIDATE_ID": "Die Auswahl enthält einen Vorschlag mehrfach. Bitte laden Sie die Seite neu.",
    "INDIVIDUAL_REVIEW_REQUIRED": "Mindestens ein Vorschlag muss einzeln geprüft werden.",
    "REVIEW_AUTHORITY_CHANGED": "Ihre Berechtigung für diese Prüfung hat sich inzwischen geändert. Bitte laden Sie die Seite neu.",
    "STALE_DRAFT_REVISION": "Der Entwurf wurde inzwischen geändert. Bitte prüfen Sie den aktuellen Stand erneut.",
    "IDEMPOTENCY_KEY_CONFLICT": "Dieser Vorgang wurde bereits mit anderen Angaben gesendet. "
                                "Bitte laden Sie die Seite neu und prüfen Sie den aktuellen Stand.",
    "IMPORT_NOT_REVIEWABLE": "Der Import steht derzeit nicht zur Prüfung bereit. Bitte laden Sie die Seite neu.",
    "REVIEW_CANDIDATE_NOT_FOUND": "Vorschlag nicht gefunden. Bitte laden Sie die Seite neu.",
    "INVALID_REVIEW_COMMAND": "Die Prüfentscheidung ist ungültig. Bitte prüfen Sie Ihre Angaben.",
    "EVIDENCE_REQUIRED": "Für mindestens einen Vorschlag fehlt die erforderliche Fundstelle.",
    "COMMENT_REQUIRED": "Bitte begründen Sie Ihre Entscheidung im Kommentarfeld.",
    "APPROVAL_NOT_IMPLEMENTED": "Die Freigabe ist auf diesem Weg nicht möglich.",
    "PROPOSAL_HAS_ALTERNATIVES": "Dieser Vorschlag enthält abweichende Fassungen. Bitte speichern Sie die richtige als Korrektur oder lehnen Sie ihn ab.",
    "INVALID_CORRECTION_VALUE": "Der korrigierte Wert ist ungültig oder passt nicht zu diesem Vorschlag. Bitte prüfen Sie Ihre Eingabe.",
}


class DeclarationReviewService:
    def __init__(self, session: AsyncSession, organization_id: uuid.UUID, user_id: uuid.UUID):
        self._session = session
        self._organization_id = organization_id
        self._user_id = user_id
        self._reviews = DeclarationReviewRepository(session, organization_id)

    async def list_candidates(self, import_id: uuid.UUID) -> list[CandidateOut]:
        item = await self._reviews.lock_import(import_id)
        if item is None:
            raise _not_found()
        candidates = await self._reviews.list_candidates(import_id)
        graph, changes = await self._read_graph(item, candidates)
        cards = await self._out_candidates(import_id, candidates, graph=graph)
        for card in cards:
            if card.id in changes:
                card.issues.append(changes[card.id])
        return cards

    async def review_one(
        self, import_id: uuid.UUID, candidate_id: uuid.UUID, request: CandidateReviewRequest,
        idempotency_key: uuid.UUID | None = None,
    ) -> ReviewImportOut:
        digest = IdempotencyService.digest({'import_id': str(import_id), 'candidate_id': str(candidate_id),
                                             'request': request.model_dump(mode='json')})
        replay = await self._request_replay(import_id, 'single', idempotency_key, digest)
        if replay is not None:
            return replay
        item = await self._lock_reviewable(import_id, request.draft_revision)
        candidates = await self._reviews.lock_candidates(import_id, [candidate_id])
        if not candidates:
            raise _not_found()
        candidate = candidates[0]
        normalized_comment = _normalize_comment(request.comment)
        corrected = self._canonical_correction(candidate, request.corrected_value) if request.decision == "CORRECTED" else None
        evidence, issues = await self._candidate_context(import_id, candidates)
        self._validate_decision(candidate, request.decision, normalized_comment, evidence, issues)
        await self._apply_review(import_id, request.draft_revision, [candidate.id],
                                         request.decision, corrected, normalized_comment, bulk=False)
        await self._session.refresh(item)
        await self._session.refresh(candidate)
        await self._revalidate_managed_issues(import_id, item.draft_revision, item.mode)
        await self._session.flush()
        result = ReviewImportOut(draft_revision=item.draft_revision, candidate=(await self._out_candidates(import_id, [candidate]))[0])
        return await self._record_request(import_id, 'single', idempotency_key, digest, result)

    async def review_bulk(self, import_id: uuid.UUID, request: BulkCandidateReviewRequest,
                          idempotency_key: uuid.UUID | None = None) -> ReviewImportOut:
        try:
            ids = [uuid.UUID(value) for value in request.candidate_ids]
        except ValueError as exc:
            raise _refused(422, "INVALID_CANDIDATE_ID") from exc
        if len(ids) != len(set(ids)):
            raise _refused(422, "DUPLICATE_CANDIDATE_ID")
        digest = IdempotencyService.digest({'import_id': str(import_id),
            'request': {**request.model_dump(mode='json'), 'candidate_ids': sorted(str(value) for value in ids)}})
        replay = await self._request_replay(import_id, 'bulk', idempotency_key, digest)
        if replay is not None:
            return replay
        item = await self._lock_reviewable(import_id, request.draft_revision)
        candidates = await self._reviews.lock_candidates(import_id, ids)
        if not candidates:
            raise _not_found()
        comment = _normalize_comment(request.comment)
        evidence, issues = await self._candidate_context(import_id, candidates)
        policies = {candidate.id: _policy(candidate, evidence.get(candidate.id, []), issues.get(candidate.id, [])) for candidate in candidates}
        if any(policy.requires_individual_review for policy in policies.values()):
            raise _refused(409, "INDIVIDUAL_REVIEW_REQUIRED")
        for candidate in candidates:
            self._validate_decision(candidate, request.decision, comment, evidence, issues)
        await self._apply_review(import_id, request.draft_revision, [candidate.id for candidate in candidates],
                                         request.decision, None, comment, bulk=True)
        await self._session.refresh(item)
        for candidate in candidates:
            await self._session.refresh(candidate)
        await self._revalidate_managed_issues(import_id, item.draft_revision, item.mode)
        await self._session.flush()
        result = ReviewImportOut(draft_revision=item.draft_revision, candidates=await self._out_candidates(import_id, candidates))
        return await self._record_request(import_id, 'bulk', idempotency_key, digest, result)

    async def _request_replay(self, import_id, kind, key, digest):
        if key is None:
            return None
        if await self._reviews.lock_import(import_id, capability='prepare') is None:
            raise _not_found()
        result = await self._review_command(self._reviews.review_request, import_id, kind, key, digest)
        return ReviewImportOut.model_validate(result) if result is not None else None

    async def _record_request(self, import_id, kind, key, digest, result):
        if key is not None:
            await self._review_command(self._reviews.review_request, import_id, kind, key, digest,
                                       result.model_dump(mode='json'))
        return result

    async def _apply_review(self, *args, **kwargs):
        return await self._review_command(self._reviews.apply_review, *args, **kwargs)

    async def _review_command(self, command, *args, **kwargs):
        try:
            return await command(*args, **kwargs)
        except DBAPIError as exc:
            # Authority/expiry may change after application validation. Preserve
            # actionable HTTP semantics without returning SQL or source values.
            state = getattr(exc.orig, 'sqlstate', None)
            if state == '42501':
                raise _refused(409, 'REVIEW_AUTHORITY_CHANGED') from exc
            if state == '40001':
                raise _stale() from exc
            if state == '22023':
                if 'IDEMPOTENCY_KEY_CONFLICT' in str(exc.orig):
                    raise _refused(409, 'IDEMPOTENCY_KEY_CONFLICT') from exc
                for code in ('IMPORT_NOT_REVIEWABLE', 'REVIEW_CANDIDATE_NOT_FOUND', 'INVALID_REVIEW_COMMAND',
                             'EVIDENCE_REQUIRED', 'COMMENT_REQUIRED', 'INDIVIDUAL_REVIEW_REQUIRED'):
                    if code in str(exc.orig):
                        raise _refused(409 if code in {'IMPORT_NOT_REVIEWABLE', 'INDIVIDUAL_REVIEW_REQUIRED'} else 422, code) from exc
            raise

    async def preview(self, import_id: uuid.UUID) -> ApprovalPreviewOut:
        item = await self._reviews.lock_import(import_id)
        if item is None:
            raise _not_found()
        if item.status != "NEEDS_REVIEW":
            raise _refused(409, "IMPORT_NOT_REVIEWABLE")
        candidates = await self._reviews.list_candidates(import_id)
        graph, changes = await self._read_graph(item, candidates)
        issues = await self._reviews.issues_for_import(import_id)
        current = open_issues(issues, graph)
        lines = [_evaluated_issue(issue, graph, preview=True) for issue in current]
        pending = [candidate for candidate in candidates if candidate.review_status not in TERMINAL]
        rule_warnings = [
            _rule_needs_clarification_issue(candidate)
            for candidate in candidates
            if _rule_needs_clarification(candidate)
        ]
        lines.extend(changes.values())
        lines.extend(rule_warnings)
        can_approve = not pending and not changes and not rule_warnings and not any(issue.severity == "BLOCKER" for issue in current)
        if can_approve:
            evidence = await self._reviews.evidence_for([candidate.id for candidate in candidates])
            approval = DeclarationApprovalService(self._session, self._organization_id, self._user_id)
            try:
                await approval.load_plan(item, candidates, evidence, issues, for_update=False)
            except ApprovalConflict as exc:
                can_approve = False
                lines.append(IssueOut(
                    id=f"preview-approval:{exc.code}", code=exc.code, severity="BLOCKER", resolution_status="OPEN",
                    candidate_id=str(exc.candidate_id) if exc.candidate_id else None,
                    message=conflict_message(exc.code, exc.values),
                ))
        return ApprovalPreviewOut(
            import_id=str(item.id), draft_revision=item.draft_revision,
            import_mode=item.mode, can_approve=can_approve,
            issues=sorted(lines, key=lambda value: (value.severity, value.code, value.candidate_id or "", value.id)),
            pending_candidate_ids=[str(candidate.id) for candidate in pending],
        )

    async def _read_graph(
        self, item, candidates: Sequence[DeclarationCandidate],
    ) -> tuple[EffectiveGraph, dict[str, IssueOut]]:
        """Only the web role can read the property. Review mutations use the stored graph."""
        scale = None
        changes = {}
        if item.mode == "EXISTING_PROPERTY" and item.target_property_id is not None:
            prop = await PropertyRepository(self._session, self._organization_id).get_by_id(item.target_property_id)
            if prop is None:
                raise _not_found()
            units = await UnitRepository(self._session, self._organization_id).list_by_property(prop.id)
            confirmable = prop.mea_scale_status == "LEGACY_UNCONFIRMED"
            if confirmable and prop.management_type == "MIET":
                confirmable = any(unit.mea is not None for unit in units)
            scale = PropertyScale.from_property(prop, units, confirmable=confirmable)
            if item.status == "NEEDS_REVIEW":
                for candidate_id in changed_targets(candidates, prop, units):
                    changes[str(candidate_id)] = IssueOut(
                        id=f"preview-target:{candidate_id}", candidate_id=str(candidate_id),
                        code="TARGET_CHANGED", severity="BLOCKER", resolution_status="OPEN",
                        message=conflict_message("TARGET_CHANGED"),
                    )
        return EffectiveGraph.from_candidates(candidates, mode=item.mode, scale=scale), changes

    async def approval_not_implemented(self, import_id: uuid.UUID) -> None:
        """Tenant-scoped authorization boundary; approval writes start in Task 4."""
        if await self._reviews.lock_import(import_id) is None:
            raise _not_found()
        raise _refused(409, "APPROVAL_NOT_IMPLEMENTED")

    async def _lock_reviewable(self, import_id: uuid.UUID, revision: int):
        item = await self._reviews.lock_import(import_id, capability='prepare')
        if item is None:
            raise _not_found()
        if item.status != "NEEDS_REVIEW":
            raise _refused(409, "IMPORT_NOT_REVIEWABLE")
        if revision != item.draft_revision:
            raise _stale()
        return item

    async def _candidate_context(
        self, import_id: uuid.UUID, candidates: Sequence[DeclarationCandidate]
    ) -> tuple[dict[uuid.UUID, list[DeclarationCandidateEvidence]], dict[uuid.UUID, list[DeclarationCandidateIssue]]]:
        evidence = await self._reviews.evidence_for([candidate.id for candidate in candidates])
        values: dict[uuid.UUID, list[DeclarationCandidateIssue]] = defaultdict(list)
        all_issues = await self._reviews.issues_for_import(import_id)
        for issue in all_issues:
            if issue.candidate_id is not None:
                values[issue.candidate_id].append(issue)
        return evidence, values

    async def _out_candidates(
        self, import_id: uuid.UUID, candidates: Sequence[DeclarationCandidate], *, graph: EffectiveGraph | None = None,
    ) -> list[CandidateOut]:
        evidence, issues = await self._candidate_context(import_id, candidates)
        return [
            _candidate_out(candidate, evidence.get(candidate.id, []), issues.get(candidate.id, []), graph=graph)
            for candidate in candidates
        ]

    def _canonical_correction(self, candidate: DeclarationCandidate, value: Any) -> dict:
        proposed = candidate.proposed_value_json or {}
        if candidate.candidate_type in {"PROPERTY_FIELD", "UNIT_FIELD", "MEA_RESCALE"}:
            raw = value
            if not isinstance(raw, dict):
                kind = proposed.get("kind") if isinstance(proposed, dict) else None
                kind = kind or _expected_kind(candidate.field_key)
                if kind == "TEXT":
                    raw = {"kind": "TEXT", "value": raw.strip() if isinstance(raw, str) else raw}
                elif kind == "INTEGER":
                    raw = {"kind": "INTEGER", "value": raw}
                elif kind == "DECIMAL":
                    raw = {"kind": "DECIMAL", "value": raw, "unit": proposed.get("unit")}
                else:
                    raise _refused(422, "INVALID_CORRECTION_VALUE")
            try:
                parsed = TypeAdapter(NormalizedValue).validate_python(raw)
                # The discriminator alone accepts valid values for an unrelated
                # field. FactPayload is the canonical field/type authority.
                parsed = FactPayload(
                    subject_key=_fact_subject(candidate), field=candidate.field_key or "",
                    raw_value="review", normalized_value=parsed, confidence=1,
                    evidence=[EvidencePayload(document_key="review", pdf_page=1, quote="review")],
                ).normalized_value
            except (ValidationError, ValueError) as exc:
                raise _refused(422, "INVALID_CORRECTION_VALUE") from exc
            normalized = parsed.model_dump(mode="json")
            expected_kind = _expected_kind(candidate.field_key)
            if expected_kind is not None and normalized.get("kind") != expected_kind:
                raise _refused(422, "INVALID_CORRECTION_VALUE")
            return normalized
        if not isinstance(value, dict):
            raise _refused(422, "INVALID_CORRECTION_VALUE")
        evidence = [EvidencePayload(document_key="review", pdf_page=1, quote="review")]
        try:
            if candidate.candidate_type in {"UNIT_CREATE", "LEGAL_REFERENCE", "ASSIGNMENT"}:
                if not value:
                    raise ValueError("empty composite")
                return {
                    field: FactPayload(subject_key=candidate.subject_key, field=field, raw_value="review", normalized_value=raw, confidence=1, evidence=evidence).normalized_value.model_dump(mode="json")
                    for field, raw in sorted(value.items())
                }
            if candidate.candidate_type == "RULE":
                payload = dict(value)
                payload["subject_key"] = candidate.subject_key
                payload["evidence"] = evidence
                payload["confidence"] = 1
                payload.setdefault("clarification_needed", False)
                return RulePayload.model_validate(payload).model_dump(mode="json", exclude={"evidence", "confidence", "subject_key"})
            if candidate.candidate_type == "DOCUMENT_RELATION":
                return DocumentRelationPayload(evidence=evidence, **value).model_dump(mode="json", exclude={"evidence"})
        except (ValidationError, ValueError, TypeError) as exc:
            raise _refused(422, "INVALID_CORRECTION_VALUE") from exc
        raise _refused(422, "INVALID_CORRECTION_VALUE")

    def _validate_decision(self, candidate, decision, comment, evidence, issues) -> None:
        if decision == "ACCEPTED" and (refusal := accept_refusal(candidate)):
            raise _refused(422, refusal)
        policy = _policy(candidate, evidence.get(candidate.id, []), issues.get(candidate.id, []))
        if decision in {"ACCEPTED", "CORRECTED"} and policy.risk_class == "CRITICAL" and not evidence.get(candidate.id):
            raise _refused(422, "EVIDENCE_REQUIRED")
        if decision == "NEEDS_CLARIFICATION" and not comment:
            raise _refused(422, "COMMENT_REQUIRED")
        has_flagged_issue = any(issue.severity in {"WARNING", "BLOCKER"} and issue.resolution_status == "OPEN" for issue in issues.get(candidate.id, []))
        if decision == "REJECTED" and (candidate.operation == "UPDATE" or candidate.candidate_type in _REJECTION_COMMENT_TYPES or has_flagged_issue) and not comment:
            raise _refused(422, "COMMENT_REQUIRED")

    async def _revalidate_managed_issues(self, import_id: uuid.UUID, revision: int, mode: str) -> None:
        """Record changes inside the review command. Reads also check the current property scale."""
        candidates = await self._reviews.graph_candidates(import_id)
        issues = await self._reviews.issues_for_import(import_id, for_update=True)
        effective = EffectiveGraph.from_candidates(candidates, mode=mode, scale=None)
        now = datetime.now(timezone.utc)
        for issue in issues:
            if issue.severity != "BLOCKER" or issue.code not in SETTLEMENTS:
                continue
            if SETTLEMENTS[issue.code].settled(effective, issue):
                if issue.resolution_status == "OPEN":
                    issue.resolution_status = "RESOLVED"
                    issue.resolved_by = self._user_id
                    issue.resolved_at = now
            elif issue.resolution_status == "RESOLVED":
                issue.resolution_status = "OPEN"
                issue.resolved_by = None
                issue.resolved_at = None
        self._add_allocation_issues(import_id, issues, effective)
        await self._review_command(self._reviews.apply_issue_revalidation, import_id, revision)

    def _add_allocation_issues(
        self,
        import_id: uuid.UUID,
        issues: Sequence[DeclarationCandidateIssue],
        effective: EffectiveGraph,
    ) -> None:
        """A correction can introduce a new allocation error."""
        existing = {(issue.candidate_id, issue.code) for issue in issues}
        for candidate_id, current in effective.allocation_issues.items():
            if current is None:
                continue
            for code, result in current.items():
                if (candidate_id, code) in existing:
                    continue
                self._session.add(
                    DeclarationCandidateIssue(
                        organization_id=self._organization_id,
                        import_id=import_id,
                        candidate_id=candidate_id,
                        code=code,
                        severity=result.severity,
                        message=result.message,
                        resolution_status="OPEN",
                    )
                )


def _policy(candidate: DeclarationCandidate, evidence, issues) -> CandidateDecision:
    return classify_candidate(CandidateContext(
        candidate.candidate_type, candidate.operation, float(candidate.confidence),
        tuple(issue.severity for issue in issues if issue.resolution_status == "OPEN"),
        has_conflict(candidate.proposed_value_json), candidate.field_key, bool(evidence),
    ))


def _normalize_comment(value: str | None) -> str | None:
    normalized = value.strip() if isinstance(value, str) else None
    return normalized or None


def _expected_kind(field_key: str | None) -> str | None:
    if field_key == "mea":
        return "MEA"
    if field_key == "mea_denominator":
        return "INTEGER"
    if field_key in {"area", "heated_area"}:
        return "DECIMAL"
    if field_key in {
        "name", "street", "zip_code", "city", "management_type", "number",
        "location", "usage_type", "type", "building_part",
    }:
        return "TEXT"
    return None


def _fact_subject(candidate: DeclarationCandidate) -> str:
    """Reject schema-incompatible field candidates rather than inventing a type."""
    if core_subject_prefix(candidate.subject_key) in {"property", "unit"}:
        return candidate.subject_key
    raise ValueError("field correction requires a fixed-core subject")


def _rule_needs_clarification(candidate: DeclarationCandidate) -> bool:
    """Keep unresolved rules visible in preview before final approval rejects them."""
    if candidate.candidate_type != "RULE" or candidate.review_status == "REJECTED":
        return False
    value = effective_value(candidate)
    return isinstance(value, dict) and (
        value.get("clarification_needed") is True
        or value.get("proposed_status") == "NEEDS_CLARIFICATION"
    )


def _rule_needs_clarification_issue(candidate: DeclarationCandidate) -> IssueOut:
    return IssueOut(
        id=f"preview-rule-needs-clarification:{candidate.id}",
        code="RULE_NEEDS_CLARIFICATION",
        severity="WARNING",
        message="Die Regel ist als klärungsbedürftig markiert und kann nicht freigegeben werden.",
        resolution_status="OPEN",
        candidate_id=str(candidate.id),
    )


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="Import nicht gefunden.")


def _refused(status_code: int, code: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": _REFUSALS[code]})


def _stale() -> HTTPException:
    return _refused(409, "STALE_DRAFT_REVISION")


def _evidence_out(item: DeclarationCandidateEvidence) -> EvidenceOut:
    return EvidenceOut(id=str(item.id), document_id=str(item.document_id), field_path=item.field_path, pdf_page=item.pdf_page, printed_page=item.printed_page, section_ref=item.section_ref, quote=item.quote)


def _issue_out(item: DeclarationCandidateIssue) -> IssueOut:
    return IssueOut(id=str(item.id), code=item.code, severity=item.severity, message=item.message, resolution_status=item.resolution_status, candidate_id=str(item.candidate_id) if item.candidate_id else None)


def _evaluated_issue(issue: DeclarationCandidateIssue, graph: EffectiveGraph, *, preview: bool) -> IssueOut:
    line = _issue_out(issue)
    settlement = SETTLEMENTS.get(issue.code) if issue.severity == "BLOCKER" else None
    if settlement is None:
        return line
    if settlement.settled(graph, issue):
        line.resolution_status = "RESOLVED"
        return line
    line.resolution_status = "OPEN"
    if preview and issue.candidate_id is not None and issue.code != "MEA_CANONICAL_SCALE_UNCONFIRMED":
        return line
    values = settlement.values(graph, issue) if preview and settlement.values else None
    if issue.code == "MEA_TOTAL_INVALID" and graph.no_units_read():
        return line
    hint = settlement_hint(graph, issue)
    line.message = " ".join(filter(None, (issue.message, values, hint)))
    return line


def _candidate_out(candidate, evidence, issues, *, graph: EffectiveGraph | None = None) -> CandidateOut:
    policy = _policy(candidate, evidence, issues)
    notices = [
        _evaluated_issue(issue, graph, preview=False) if graph is not None else _issue_out(issue)
        for issue in issues
    ]
    return CandidateOut(id=str(candidate.id), stable_key=candidate.stable_key, candidate_type=candidate.candidate_type, subject_key=candidate.subject_key, field_key=candidate.field_key, operation=candidate.operation, previous_value_json=candidate.previous_value_json, proposed_value_json=candidate.proposed_value_json, corrected_value_json=candidate.corrected_value_json, confidence=candidate.confidence, risk_class=policy.risk_class, requires_individual_review=policy.requires_individual_review, review_status=candidate.review_status, review_comment=candidate.review_comment, evidence=[_evidence_out(item) for item in evidence], issues=notices)
