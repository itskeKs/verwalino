"""Hold and read the reminder fees that the owners of a WEG property resolved (#1054).

Boundary discipline: the route validates the shape, this service resolves the property in the session's organization,
checks the rule of a fee and writes one audit event per changed row. The fees are read by `DunningService` when an owner
notice is made; nothing here computes an amount.
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenant import AuthContext
from app.engine.booking_day import booking_date
from app.engine.dunning import MAX_LEVEL
from app.models.audit_event import AuditEvent
from app.models.weg_dunning_fee import WegDunningFee
from app.repositories.audit_repo import AuditRepository
from app.repositories.property_repo import PropertyRepository
from app.repositories.weg_dunning_fee_repo import WegDunningFeeRepository
from app.services.property_master_service import require_property_master

# The management types whose owners hold a community: owner notices of the other types are not covered by a resolution.
WEG_TYPES = frozenset({"WEG", "MISCH"})
# An amount as a user types it: plain digits with at most two decimals, a comma or a point as the separator.
AMOUNT = re.compile(r"[0-9]{1,12}(?:[.,][0-9]{1,2})?")


def _refused(code: str, message: str) -> HTTPException:
    return HTTPException(422, {"code": code, "message": message})


def parse_amount(value: str, level: int) -> Decimal:
    """A held fee: not negative, at most two decimals (the sentence names the level, like the field)."""
    text = (value or "").strip()
    if AMOUNT.fullmatch(text) is None:
        raise _refused(
            "weg_dunning_fee_amount",
            f"Mahngebühr Stufe {level}: Bitte einen Betrag ab 0,00 € mit höchstens zwei Nachkommastellen eingeben.")
    return Decimal(text.replace(",", ".")).quantize(Decimal("0.01"))


class WegDunningFeeService:
    def __init__(self, session: AsyncSession, auth: AuthContext):
        self._session = session
        self._auth = auth
        self._org_id = auth.organization_id
        self._fees = WegDunningFeeRepository(session, self._org_id)

    async def _property(self, property_id: uuid.UUID):
        # A property of another organization looks like one that does not exist, as everywhere.
        prop = await PropertyRepository(self._session, self._org_id).get_by_id(property_id)
        if prop is None:
            raise HTTPException(404, "Objekt nicht gefunden.")
        return prop

    async def held(self, property_id: uuid.UUID) -> list[WegDunningFee]:
        await self._property(property_id)
        return await self._fees.list_for_property(property_id)

    async def save(self, property_id: uuid.UUID, fees: list) -> list[WegDunningFee]:
        """Hold the given levels (a level not named stays as it is); a row whose amount and date are unchanged is not written."""
        prop = await self._property(property_id)
        await require_property_master(self._session, self._org_id, property_id)
        if prop.management_type not in WEG_TYPES:
            raise _refused(
                "weg_dunning_fee_property",
                "Mahngebühren nach Beschluss der Eigentümer gibt es nur bei Objekten der Verwaltungsart WEG oder MISCH.")
        seen: set[int] = set()
        checked = []
        today = booking_date(datetime.now(timezone.utc))
        for fee in fees:
            if not 1 <= fee.level <= MAX_LEVEL:
                raise _refused("weg_dunning_fee_level", "Mahnstufe: Bitte 1, 2 oder 3 angeben.")
            if fee.level in seen:
                raise _refused("weg_dunning_fee_level", f"Mahnstufe {fee.level}: Jede Stufe darf nur einmal angegeben werden.")
            seen.add(fee.level)
            amount = parse_amount(fee.amount, fee.level)
            if fee.resolved_on > today:
                raise _refused(
                    "weg_dunning_fee_resolved_on",
                    f"Beschluss vom (Stufe {fee.level}): Das Datum des Eigentümerbeschlusses darf nicht in der Zukunft liegen.")
            checked.append((fee.level, amount, fee.resolved_on))
        audit = AuditRepository(self._session, self._org_id)
        for level, amount, resolved_on in checked:
            row = await self._fees.get_for_update(property_id, level)
            # The save refreshes this very row, so what it held before is read first.
            before = (row.amount, row.resolved_on) if row is not None else None
            if before == (amount, resolved_on):
                continue
            held = await self._fees.save(property_id, level, amount, resolved_on)
            await audit.create(AuditEvent(
                actor_user_id=self._auth.user_id, entity_type="weg_dunning_fee", entity_id=held.id,
                action="weg_dunning_fee.saved",
                payload_diff={
                    "property_id": str(property_id), "level": level,
                    "old_amount": str(before[0]) if before is not None else None, "amount": str(amount),
                    "old_resolved_on": before[1].isoformat() if before is not None else None,
                    "resolved_on": resolved_on.isoformat(),
                }))
        return await self._fees.list_for_property(property_id)
