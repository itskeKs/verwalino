"""Link a finalized WEG annual statement once to the accepted resolution that resolved its Abrechnungsspitze (#900).

The statement is finalized first and the resolution is linked afterwards (owner decision on #788, 2026-11-23); the
link is a row of ``settlement_run_resolution`` (migration 0212), never a change of the frozen statement. Only with a
link do the page and the PDF say „beschlossen am <Tag des Beschlusses>“. Only a resolution whose day is settled can be
linked: one that is entered in the Beschluss-Sammlung or belongs to a meeting that was held.
"""
from __future__ import annotations

import uuid
from collections.abc import Iterable

from fastapi import HTTPException
from sqlalchemy import exists, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rbac import ScopeCapability
from app.models.audit_event import AuditEvent
from app.models.owners_meeting import OwnersMeeting
from app.models.resolution import Resolution
from app.models.resolution_register_entry import ResolutionRegisterEntry
from app.models.settlement_run import SettlementRun
from app.models.settlement_run_resolution import SettlementRunResolution
from app.repositories.settlement_repo import SettlementRunRepository
from app.services.financial_scope_service import FinancialScopeService


async def resolution_links(db: AsyncSession, org_id: uuid.UUID,
                           run_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, SettlementRunResolution]:
    """The resolution link of each statement that has one, visible with its statement."""
    ids = list(run_ids)
    if not ids:
        return {}
    rows = await db.scalars(select(SettlementRunResolution).where(
        SettlementRunResolution.organization_id == org_id, SettlementRunResolution.settlement_run_id.in_(ids)))
    return {row.settlement_run_id: row for row in rows}


class WegStatementResolutionService:
    def __init__(self, db: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID):
        self.db, self.org, self.user = db, org_id, user_id

    async def link(self, run_id: uuid.UUID, resolution_id: uuid.UUID) -> tuple[SettlementRun, SettlementRunResolution]:
        run = await SettlementRunRepository(self.db, self.org).get_by_id(run_id)
        if run is None or run.run_type != 'WEG_JAHRESABRECHNUNG':
            raise HTTPException(404, 'WEG-Abrechnung nicht gefunden.')
        # Finalizing needs the approve capability of the statement's scope; so does saying it was resolved.
        await FinancialScopeService(self.db, self.org, self.user).enter(run, capability=ScopeCapability.APPROVE)
        await self.db.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:key,0))'),
                              {'key': f'settlement-resolution:{run.id}'})
        existing = (await resolution_links(self.db, self.org, [run.id])).get(run.id)
        if existing is not None:
            if existing.resolution_id != resolution_id:
                raise HTTPException(409, 'Der Beschlussbezug ist bereits festgeschrieben.')
            return run, existing
        if run.status != 'finalized':
            raise HTTPException(422, 'Ein Beschluss wird erst der finalisierten Jahresabrechnung zugeordnet.')
        # A resolution of a meeting of this property that the user may read (RLS); the guard checks it again on insert.
        found = (await self.db.execute(select(Resolution, OwnersMeeting).join(OwnersMeeting,
            (OwnersMeeting.id == Resolution.meeting_id) & (OwnersMeeting.organization_id == Resolution.organization_id),
        ).where(Resolution.organization_id == self.org, Resolution.id == resolution_id,
                OwnersMeeting.property_id == run.property_id))).first()
        if found is None:
            raise HTTPException(404, 'Beschluss in diesem Objekt nicht gefunden.')
        resolution, meeting = found
        if resolution.result != 'ANGENOMMEN':
            raise HTTPException(422, 'Die Abrechnungsspitze braucht einen angenommenen Beschluss.')
        # The day is frozen with the link, so it must be settled: the date of a planned meeting can still change.
        if meeting.status != 'HELD' and not await self.db.scalar(select(exists().where(
                ResolutionRegisterEntry.organization_id == self.org,
                ResolutionRegisterEntry.resolution_id == resolution_id))):
            raise HTTPException(422, 'Der Beschluss ist weder in die Beschluss-Sammlung eingetragen noch gehört er zu '
                                     'einer abgehaltenen Versammlung.')
        # The database guard sets the day of the resolution (Beschluss-Sammlung, else the meeting) and freezes the row.
        day = await self.db.scalar(text(
            'INSERT INTO settlement_run_resolution(settlement_run_id,organization_id,resolution_id) '
            'VALUES (:run,:org,:resolution) RETURNING resolution_date'),
            {'run': run.id, 'org': self.org, 'resolution': resolution_id})
        self.db.add(AuditEvent(organization_id=self.org, actor_user_id=self.user, entity_type='settlement_run',
            entity_id=run.id, action='settlement.weg.resolution_linked',
            payload_diff={'resolution_id': str(resolution_id), 'resolution_date': day.isoformat()}))
        await self.db.flush()
        return run, (await resolution_links(self.db, self.org, [run.id]))[run.id]
