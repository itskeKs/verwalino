"""Link a finalized WEG annual statement once to the accepted resolution that resolved its Abrechnungsspitze (#900).

The statement is finalized first and the resolution is linked afterwards (owner decision on #788, 2026-11-23); the
link is a row of ``settlement_run_resolution`` (migration 0214), never a change of the frozen statement. Only with a
link do the page and the PDF say „beschlossen am <Tag des Beschlusses>“. Only a resolution whose day is settled can be
linked: one that is entered in the Beschluss-Sammlung or belongs to a meeting that was held.

From engine m4.14.0 the statement gives each unit's Abrechnungsspitze to the owners of the unit on the day of the
resolution (#901): they are frozen beside the link, in the same transaction, as rows of ``settlement_run_recipient``
(migration 0218): the owner, the owner's name on that day and the owner's cent-exact share of the Spitze.
"""
from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import date
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import exists, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rbac import ScopeCapability
from app.core.temporal import db_exclusive_to_engine_inclusive
from app.engine.payment_placement import BLOCKS_FROM, at_least
from app.engine.periods import owner_at
from app.engine.rounding import DistributionError
from app.engine.types import OwnerPeriodInput, UnitInput
from app.engine.weg import WegShareSumError, WegSoleOwnerShareError, WegValidationError, spitze_recipients_on
from app.models.audit_event import AuditEvent
from app.models.owners_meeting import OwnersMeeting
from app.models.resolution import Resolution
from app.models.resolution_register_entry import ResolutionRegisterEntry
from app.models.settlement_run import SettlementRun
from app.models.settlement_run_recipient import SettlementRunRecipient
from app.models.settlement_run_resolution import SettlementRunResolution
from app.repositories.settlement_repo import SettlementRunRepository
from app.services.financial_scope_service import FinancialScopeService


BLOCK_PENDING = 'Diese Abrechnung kann noch nicht als PDF erzeugt oder mit einem Beschluss verknüpft werden.'


async def resolution_links(db: AsyncSession, org_id: uuid.UUID,
                           run_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, SettlementRunResolution]:
    """The resolution link of each statement that has one, visible with its statement."""
    ids = list(run_ids)
    if not ids:
        return {}
    rows = await db.scalars(select(SettlementRunResolution).where(
        SettlementRunResolution.organization_id == org_id, SettlementRunResolution.settlement_run_id.in_(ids)))
    return {row.settlement_run_id: row for row in rows}


async def resolution_recipients(db: AsyncSession, org_id: uuid.UUID,
                                run_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, list[SettlementRunRecipient]]:
    """The owners on the day of the resolution that each statement froze with its link (#901), in a fixed order."""
    ids = list(run_ids)
    found: dict[uuid.UUID, list[SettlementRunRecipient]] = {}
    if ids:
        rows = await db.scalars(select(SettlementRunRecipient).where(
            SettlementRunRecipient.organization_id == org_id, SettlementRunRecipient.settlement_run_id.in_(ids)
        ).order_by(SettlementRunRecipient.settlement_run_id, SettlementRunRecipient.unit_id,
                   SettlementRunRecipient.owner_profile_id))
        for row in rows:
            found.setdefault(row.settlement_run_id, []).append(row)
    return found


def _sole_owner_share_refusal(exc: WegSoleOwnerShareError, owner_name: str) -> dict:
    """The structured 422 of a unit whose only owner on the day of the resolution has a share that is neither empty, 1 nor 100 (#1219).

    The code and the fields are those of the statement's refusal of the key date (#747); the message names the day of the
    resolution and the way on of this action: the statement is final, so the resolution is linked again afterwards.
    """
    share = format(exc.mea_share.normalize(), 'f').replace('.', ',')
    return {
        'code': 'weg_sole_owner_share_mismatch',
        'unit_id': str(exc.unit_id), 'unit_number': exc.unit_number, 'owner_profile_id': str(exc.owner_profile_id),
        'span_start': exc.span_start.isoformat(), 'span_end': exc.span_end.isoformat(), 'mea_share': str(exc.mea_share),
        'message': (
            f'Laut Eigentümer-Historie ist {owner_name} am {exc.span_start:%d.%m.%Y} der einzige Eigentümer von Einheit '
            f'{exc.unit_number}, der MEA-Anteil ist aber mit {share} eingetragen statt leer, 1 oder 100. Damit erhielte '
            f'{owner_name} die ganze Abrechnungsspitze der Einheit. Bitte prüfen Sie die Eigentümer-Historie der Einheit: '
            f'Tragen Sie einen fehlenden Miteigentümer ein, oder beenden Sie den Eintrag von {owner_name} am Tag vor dem '
            f'Wechsel und tragen Sie {owner_name} ab dem Wechsel ohne Anteil oder mit 100 neu ein; war der Anteil von '
            f'Anfang an falsch, korrigieren Sie ihn mit „Korrigieren“. Ordnen Sie den Beschluss danach zu.'),
    }


class WegStatementResolutionService:
    def __init__(self, db: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID):
        self.db, self.org, self.user = db, org_id, user_id

    async def _recipients_on(self, run: SettlementRun, day: date) -> list[SettlementRunRecipient]:
        """The owners of each unit of the statement on `day` with their shares of the unit's Abrechnungsspitze (#901).

        Read from the live ownership history, uncorrected rows only, once: what is frozen is what the owners' meeting
        resolved on, so a later ownership correction moves none of them. A statement of an engine before m4.14.0 has
        no Spitze per unit (``result.units``) and freezes none. A unit without an owner who has a name on that day
        refuses the link, as does one whose co-owner shares add up to neither 1 nor 100, and one whose only owner
        of that day has a MEA-Anteil that is neither empty, 1 nor 100 (#1219).
        """
        entries = ((run.snapshot_payload or {}).get('result') or {}).get('units')
        if entries is None:
            return []
        repo = SettlementRunRepository(self.db, self.org)
        units = {str(unit.id): UnitInput(id=unit.id, number=unit.number, usage_type=unit.usage_type)
                 for unit in await repo.units_for_property(run.property_id)}
        history = [OwnerPeriodInput(o.unit_id, o.owner_profile_id, o.valid_from, db_exclusive_to_engine_inclusive(o.valid_to),
                                    o.mea_share) for o in await repo.ownership_for_property(run.property_id)]
        names = {profile.id: ' '.join(filter(None, [person.first_name, person.last_name]))
                 for profile, person in await repo.owner_profiles_for_property(run.property_id) if person}
        rows = []
        for entry in entries:
            unit, number = units[entry['unit_id']], entry['unit_number']
            owners = owner_at(history, unit.id, day)
            if not owners or any(not names.get(owner.owner_profile_id) for owner in owners):
                raise HTTPException(422, f'Für Einheit {number} fehlt ein Eigentümer mit Namen am {day:%d.%m.%Y}. '
                                         'Bitte tragen Sie den Eigentümer in der Eigentümer-Historie der Einheit ein '
                                         'und ordnen Sie den Beschluss danach zu.')
            try:
                shares = spitze_recipients_on(unit, history, Decimal(entry['abrechnungsspitze']), day)
            except WegShareSumError as exc:
                total = format(exc.share_sum.normalize(), 'f').replace('.', ',')
                raise HTTPException(422, f'Die Miteigentumsanteile der Eigentümer von Einheit {number} ergeben am '
                                         f'{day:%d.%m.%Y} zusammen {total} statt 1 oder 100. Bitte korrigieren Sie die '
                                         'MEA-Anteile mit „Korrigieren“ in der Eigentümer-Historie der Einheit und '
                                         'ordnen Sie den Beschluss danach zu.') from exc
            except WegSoleOwnerShareError as exc:
                raise HTTPException(422, _sole_owner_share_refusal(exc, names[exc.owner_profile_id])) from exc
            except (WegValidationError, DistributionError) as exc:
                raise HTTPException(422, f'Die Abrechnungsspitze von Einheit {number} kann nicht zugeordnet werden: {exc}') from exc
            rows.extend(SettlementRunRecipient(
                settlement_run_id=run.id, organization_id=self.org, unit_id=unit.id, owner_profile_id=share.owner_profile_id,
                owner_name=names[share.owner_profile_id], amount=share.amount) for share in shares)
        return rows

    async def link(self, run_id: uuid.UUID, resolution_id: uuid.UUID) -> tuple[SettlementRun, SettlementRunResolution]:
        run = await SettlementRunRepository(self.db, self.org).get_by_id(run_id)
        if run is None or run.run_type != 'WEG_JAHRESABRECHNUNG':
            raise HTTPException(404, 'WEG-Abrechnung nicht gefunden.')
        # Finalizing needs the approve capability of the statement's scope; so does saying it was resolved.
        await FinancialScopeService(self.db, self.org, self.user).enter(run, capability=ScopeCapability.APPROVE)
        if at_least(run.engine_version, BLOCKS_FROM):
            raise HTTPException(409, {'code': 'weg_statement_link_pending', 'message': BLOCK_PENDING})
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
        # The database guard sets the day of the resolution (Beschluss-Sammlung, else the meeting) and freezes the row;
        # the owners of the unit on that day are frozen with it. A refusal on either leaves nothing written.
        async with self.db.begin_nested():
            day = await self.db.scalar(text(
                'INSERT INTO settlement_run_resolution(settlement_run_id,organization_id,resolution_id) '
                'VALUES (:run,:org,:resolution) RETURNING resolution_date'),
                {'run': run.id, 'org': self.org, 'resolution': resolution_id})
            self.db.add_all(await self._recipients_on(run, day))
        self.db.add(AuditEvent(organization_id=self.org, actor_user_id=self.user, entity_type='settlement_run',
            entity_id=run.id, action='settlement.weg.resolution_linked',
            payload_diff={'resolution_id': str(resolution_id), 'resolution_date': day.isoformat()}))
        await self.db.flush()
        return run, (await resolution_links(self.db, self.org, [run.id]))[run.id]
