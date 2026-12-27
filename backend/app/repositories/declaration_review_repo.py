"""Locked persistence primitives for revision-safe declaration reviews."""

from __future__ import annotations

import uuid
import json
from collections.abc import Sequence

from sqlalchemy import String, case, cast, collate, func, literal, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.declaration_candidate import (
    DeclarationCandidate,
    DeclarationCandidateEvidence,
    DeclarationCandidateIssue,
)
from app.models.declaration_import import DeclarationImport
from app.models.property_document import PropertyDocument
from app.repositories.declaration_import_repo import DeclarationImportRepository
from app.repositories.pagination import GERMAN_COLLATION
from app.repositories.unit_repo import natural_order


def _reading(field):
    """What a proposal reads for `field`; where the readings conflict, the first of them."""
    value = DeclarationCandidate.proposed_value_json
    return func.coalesce(value[(field, "value")].astext, value[(field, "alternatives", "0", "value")].astext)


def _title_of(key):
    """Title of the document that a proposal names by `key`. The review role may not read the documents."""
    return select(PropertyDocument.title).where(
        PropertyDocument.organization_id == DeclarationCandidate.organization_id,
        cast(PropertyDocument.id, String) == key,
    ).scalar_subquery()


def _heading_order():
    """ORDER BY keys of the review list: the heading a proposal is shown under, then the target a document relation names;
    digit runs by value, in German order.

    Follows `candidateView` of the frontend for the headings that name something of the source: a unit by its number (so
    „Einheit 2“ stands before „Einheit 10“), a rule by its title, an assignment by its designation, a document relation by the
    title of its document. The other headings are words of a fixed list („Rechtlicher Bezug: Grundbuch“, „Straße“,
    „Neue MEA-Skala“): those proposals have no key here and follow by stable key.
    """
    kind, value = DeclarationCandidate.candidate_type, DeclarationCandidate.proposed_value_json
    title = func.coalesce(value["title"].astext, value[("alternatives", "0", "title")].astext)
    relation = kind == "DOCUMENT_RELATION"
    heading = case(
        (kind == "UNIT_CREATE", literal("Einheit ") + _reading("number")),
        (kind == "UNIT_FIELD", literal("Einheit ") + func.regexp_replace(DeclarationCandidate.subject_key, "^[^:]*:", "")),
        (kind == "RULE", literal("Regel ") + title),
        (kind == "ASSIGNMENT", literal("Zuordnung ") + _reading("designation")),
        (relation, literal("Dokumentbeziehung ") + _title_of(DeclarationCandidate.subject_key)),
    )
    target = case((relation, _title_of(value["target_document_key"].astext)))
    return (collate(natural_order(heading), GERMAN_COLLATION), collate(natural_order(target), GERMAN_COLLATION))


class DeclarationReviewRepository:
    """Uses the caller transaction; it never commits or creates a session."""

    def __init__(self, session: AsyncSession, organization_id: uuid.UUID):
        self._session = session
        self._organization_id = organization_id
        self._imports = DeclarationImportRepository(session, organization_id)
        self._graph_locked_by_command = False

    async def lock_import(self, import_id: uuid.UUID, *, capability: str = 'read') -> DeclarationImport | None:
        if capability == 'prepare':
            self._graph_locked_by_command = bool(await self._session.scalar(text(
                'SELECT lock_declaration_review_graph(:org,:job)'), {'org': self._organization_id, 'job': import_id}))
            return await self._imports.get_by_id(import_id) if self._graph_locked_by_command else None
        await self._imports.lock_acl()
        if not await self._session.scalar(text('SELECT property_import_runtime_access(:org,:job,:capability)'),
                {'org': self._organization_id, 'job': import_id, 'capability': capability}):
            return None
        return await self._imports.get_by_id_for_update(import_id)

    async def review_request(self, import_id: uuid.UUID, kind: str, key: uuid.UUID,
                             digest: str, result: dict | None = None) -> dict | None:
        return await self._session.scalar(text(
            'SELECT declaration_review_request(:org,:job,:kind,:key,:digest,CAST(:result AS jsonb))'),
            {'org': self._organization_id, 'job': import_id, 'kind': kind, 'key': key,
             'digest': digest, 'result': json.dumps(result) if result is not None else None})

    async def apply_review(self, import_id: uuid.UUID, revision: int,
                           candidate_ids: Sequence[uuid.UUID], decision: str,
                           correction: dict | None, comment: str | None, *, bulk: bool) -> int:
        result = await self._session.scalar(text(
            'SELECT apply_declaration_review(:org,:job,:revision,CAST(:ids AS uuid[]),'
            ':decision,CAST(:correction AS jsonb),:comment,:bulk)'),
            {'org': self._organization_id, 'job': import_id, 'revision': revision,
             'ids': list(candidate_ids), 'decision': decision,
             'correction': json.dumps(correction) if correction is not None else None,
             'comment': comment, 'bulk': bulk})
        # The command owns candidate/parent state and conservatively reopens
        # managed issues. Do not reuse pre-command ORM snapshots of those rows.
        self._session.expire_all()
        return int(result)

    async def apply_issue_revalidation(self, import_id: uuid.UUID, revision: int) -> None:
        effects = []
        with self._session.no_autoflush:
            for issue in list(self._session.new):
                if isinstance(issue, DeclarationCandidateIssue):
                    if issue.import_id != import_id or issue.organization_id != self._organization_id:
                        raise ValueError('Issue revalidation crossed import context')
                    effects.append({'candidate_id': str(issue.candidate_id), 'code': issue.code})
                    self._session.expunge(issue)
            for issue in list(self._session.dirty):
                if isinstance(issue, DeclarationCandidateIssue):
                    if issue.import_id != import_id or issue.organization_id != self._organization_id:
                        raise ValueError('Issue revalidation crossed import context')
                    effects.append({'id': str(issue.id), 'resolution_status': issue.resolution_status})
                    self._session.expire(issue)
            await self._session.execute(text(
                'SELECT apply_declaration_issue_revalidation(:org,:job,:revision,CAST(:effects AS jsonb))'),
                {'org': self._organization_id, 'job': import_id, 'revision': revision, 'effects': json.dumps(effects)})

    async def lock_candidates(
        self, import_id: uuid.UUID, candidate_ids: Sequence[uuid.UUID]
    ) -> list[DeclarationCandidate]:
        ids = sorted(set(candidate_ids), key=str)
        if not ids:
            return []
        statement = (
            select(DeclarationCandidate)
            .where(DeclarationCandidate.organization_id == self._organization_id)
            .where(DeclarationCandidate.import_id == import_id)
            .where(DeclarationCandidate.id.in_(ids))
            .order_by(DeclarationCandidate.id)
        )
        if not self._graph_locked_by_command:
            statement = statement.with_for_update()
        result = await self._session.execute(statement)
        rows = result.scalars().all()
        return rows if len(rows) == len(ids) else []

    async def list_candidates(self, import_id: uuid.UUID) -> list[DeclarationCandidate]:
        """The proposals in the order of the review list (`_heading_order`), which reads the documents."""
        result = await self._session.execute(
            select(DeclarationCandidate)
            .where(DeclarationCandidate.organization_id == self._organization_id)
            .where(DeclarationCandidate.import_id == import_id)
            .order_by(*_heading_order(), DeclarationCandidate.stable_key, DeclarationCandidate.id)
        )
        return result.scalars().all()

    async def graph_candidates(self, import_id: uuid.UUID) -> list[DeclarationCandidate]:
        """The same proposals for the revalidation after a decision, which shows no order. It runs as the review role, which
        may not read the documents and so cannot run `list_candidates`."""
        result = await self._session.execute(
            select(DeclarationCandidate)
            .where(DeclarationCandidate.organization_id == self._organization_id)
            .where(DeclarationCandidate.import_id == import_id)
            .order_by(DeclarationCandidate.stable_key, DeclarationCandidate.id)
        )
        return result.scalars().all()

    async def lock_all_candidates(self, import_id: uuid.UUID) -> list[DeclarationCandidate]:
        result = await self._session.execute(
            select(DeclarationCandidate)
            .where(DeclarationCandidate.organization_id == self._organization_id)
            .where(DeclarationCandidate.import_id == import_id)
            .order_by(DeclarationCandidate.stable_key, DeclarationCandidate.id)
            .with_for_update()
        )
        return result.scalars().all()

    async def evidence_for(self, candidate_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, list[DeclarationCandidateEvidence]]:
        if not candidate_ids:
            return {}
        result = await self._session.execute(
            select(DeclarationCandidateEvidence)
            .where(DeclarationCandidateEvidence.organization_id == self._organization_id)
            .where(DeclarationCandidateEvidence.candidate_id.in_(candidate_ids))
            .order_by(DeclarationCandidateEvidence.candidate_id, DeclarationCandidateEvidence.id)
        )
        values: dict[uuid.UUID, list[DeclarationCandidateEvidence]] = {}
        for row in result.scalars():
            values.setdefault(row.candidate_id, []).append(row)
        return values

    async def lock_evidence_for(
        self, candidate_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, list[DeclarationCandidateEvidence]]:
        if not candidate_ids:
            return {}
        result = await self._session.execute(
            select(DeclarationCandidateEvidence)
            .where(DeclarationCandidateEvidence.organization_id == self._organization_id)
            .where(DeclarationCandidateEvidence.candidate_id.in_(candidate_ids))
            .order_by(DeclarationCandidateEvidence.candidate_id, DeclarationCandidateEvidence.id)
            .with_for_update()
        )
        values: dict[uuid.UUID, list[DeclarationCandidateEvidence]] = {}
        for row in result.scalars():
            values.setdefault(row.candidate_id, []).append(row)
        return values

    async def issues_for_import(
        self, import_id: uuid.UUID, *, for_update: bool = False
    ) -> list[DeclarationCandidateIssue]:
        statement = (
            select(DeclarationCandidateIssue)
            .where(DeclarationCandidateIssue.organization_id == self._organization_id)
            .where(DeclarationCandidateIssue.import_id == import_id)
            .order_by(DeclarationCandidateIssue.created_at, DeclarationCandidateIssue.id)
        )
        if for_update and not self._graph_locked_by_command:
            statement = statement.with_for_update()
        result = await self._session.execute(statement)
        return result.scalars().all()
