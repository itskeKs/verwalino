"""Dunning service -- create / issue / list / PDF for dunning notices (M7).

Boundary discipline (SDD section 16): the service loads ORM rows, calls the
pure engine (app.engine.dunning + app.engine.mietkonto), and persists.
The engine never sees the DB; the service never re-implements the math.

Lifecycle (mirrors payment_service / cost_entry_service):
  create_dunning_for_tenant / create_dunning_for_unit
    -> draft dunning notice (editable).
  issue -> draft -> issued (atomic; sets issued_at/by, audit).
    Immutable from commit (ADR-0003 trigger, 0019).
  Only issued notices can be rendered as PDF.
"""

from __future__ import annotations

import json
import uuid
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.engine.booking_day import booking_date
from app.engine.dunning import (
    COMMERCIAL_PREMIUM,
    DUE_DATE_KEYED_TYPES,
    PREMIUM_RULE_UNIT_USAGE,
    SPECIAL_LEVY_KEY,
    STANDARD_PREMIUM,
    MissingBaseInterestRate,
    OverdueItem,
    UnknownDueDate,
    assemble_dunning,
    dated_positions,
    due_day,
    find_overdue_items,
    frozen_soll_charges,
    index_position,
    is_dated_yearless,
    item_identity,
    item_key,
    next_dunning_level,
    open_principal_by_item,
)
from app.engine.unit_account import holders_on, owner_change_day
from app.models.accounting_scope import AccountingScopeBinding
from app.models.audit_event import AuditEvent
from app.models.bank_account import BankAccount
from app.models.dunning_notice import FEE_RESOLUTION_KEY, LEASE_SOURCE_KEY, DunningNotice
from app.models.dunning_scope_context import DunningScopeContext
from app.repositories.audit_repo import AuditRepository
from app.core.rbac import ScopeCapability
from app.services.dunning_scope_service import DunningScopeService
from app.services.special_levy_service import SpecialLevyService
from app.services.payment_service import PaymentService
from app.repositories.unit_repo import UnitRepository
from app.repositories.dunning_notice_repo import DunningNoticeRepository
from app.repositories.dunning_settings_repo import DunningSettingsRepository
from app.repositories.economic_plan_repo import (
    EconomicPlanRepository,
)
from app.repositories.lease_agreement_repo import LeaseAgreementRepository
from app.repositories.payment_repo import PaymentRepository
from app.repositories.pagination import german_order
from app.repositories.person_repo import PersonRepository
from app.repositories.tenant_profile_repo import TenantProfileRepository
from app.repositories.organization_repo import OrganizationRepository
from app.repositories.owner_profile_repo import OwnerProfileRepository
from app.repositories.property_repo import PropertyRepository
from app.repositories.weg_dunning_fee_repo import WegDunningFeeRepository
from app.services.render_names import freeze_block, read_frozen_values

# The way out of a draft that no longer holds (its levies or its level moved): the user makes the notice again.
ASK_FOR_A_NEW_DRAFT = "Löschen Sie diesen Entwurf und erstellen Sie die Mahnung neu."
# What a tenant draft is told on top of it when the account disagrees with it and it has neither a scope context nor a
# stored period (#973): a draft made before revision 0228 (#1070) is read over whole calendar years, so a new draft issues
# only over whole months. A draft in an Abrechnungskreis keeps its period in its scope context, one without stores it in
# `period_start` and `period_end`; both are read over it and need no hint.
WHOLE_MONTHS_HINT = "Wählen Sie dabei als Zeitraum ganze Monate."
# The way out of a draft whose paid amounts cannot be read when it is issued (#973): the assignments come first, then the
# same draft is issued or refused for its amounts. Only for a refusal of the read that has no sentence of its own.
OPEN_ASSIGNMENTS_FIRST = (
    "Die Mahnung kann nicht ausgegeben werden, weil sich die Zahlungen seit dem Anlegen des Entwurfs nicht sicher lesen "
    "lassen. Erledigen Sie zuerst die offenen Zuordnungen unter „Berechtigungen“ → „Bestand prüfen“ und geben Sie die "
    "Mahnung danach erneut aus."
)
# What an unscoped draft is told when no assignment can make its read possible again: the draft itself has to be made anew.
UNSCOPED_DRAFT_UNREADABLE = (
    "Dieser Entwurf wurde ohne Abrechnungskreis angelegt, seine Zahlungen lassen sich jetzt aber nicht mehr sicher lesen. "
    f"{ASK_FOR_A_NEW_DRAFT}"
)
# The refusals of the ledger read that already say what to assign and where (`FinancialScopeService.unclassified_refusal`:
# the account and „Bankkonten“, or „Berechtigungen“ → „Bestand prüfen“): the issue passes them on unchanged.
UNCLASSIFIED_REFUSAL_CODES = ("SCOPE_ACCOUNT_UNCLASSIFIED", "SCOPE_INPUTS_UNCLASSIFIED")
# What the refusals of a changed principal call the account the draft was compared with (#973, #1065).
LEASE_ACCOUNT = "Mietkonto"
OWNER_ACCOUNT = "Eigentümerkonto"


def _euro(value: Decimal) -> str:
    """An amount as the German sentences of the refusals write it: 1.234,56."""
    return f"{value:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


class DunningService:
    def __init__(self, session: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID):
        self._session = session
        self._org_id = org_id
        self._user_id = user_id
        self._repo = DunningNoticeRepository(session, org_id)
        self._leases = LeaseAgreementRepository(session, org_id)
        self._payments = PaymentRepository(session, org_id)
        self._plans = EconomicPlanRepository(session, org_id)
        self._persons = PersonRepository(session, org_id)
        self._tenants = TenantProfileRepository(session, org_id)
        self._owners = OwnerProfileRepository(session, org_id)
        self._properties = PropertyRepository(session, org_id)
        self._audit = AuditRepository(session, org_id)
        self._settings = DunningSettingsRepository(session, org_id)
        self._terms = None

    async def terms(self):
        # A batch reuses one policy for preview, digest and every persisted draft.
        if self._terms is None:
            settings = await self._settings.get()
            self._terms = (settings.fees, await self._settings.rates() if settings.default_interest_enabled else None)
        return self._terms

    # ------------------------------------------------------------------
    # Create dunning for tenant (from lease open items)
    # ------------------------------------------------------------------
    async def create_dunning_for_tenant(
        self,
        tenant_profile_id: uuid.UUID,
        lease_agreement_id: uuid.UUID,
        period_start: date,
        period_end: date,
        reference_date: date | None = None,
        grace_days: int = 0,
        override_fee: Decimal | None = None,
        accounting_scope_id: uuid.UUID | None = None,
    ) -> DunningNotice:
        """Create a draft dunning notice for a tenant based on overdue open items.

        Reuses the M6 account_statement derivation -- does NOT duplicate it.
        """
        ref_date = reference_date or booking_date(datetime.now(timezone.utc))
        context = DunningScopeService(self._session, self._org_id, self._user_id)
        sphere = await context.prepare(accounting_scope_id, 'MIET', period_start, period_end, lease_id=lease_agreement_id)

        lease, tenant, result, dunning = await self.tenant_basis(
            tenant_profile_id, lease_agreement_id, period_start, period_end,
            ref_date, grace_days, override_fee, accounting_scope_id,
        )
        if dunning is None:
            raise HTTPException(422, "Auf dem Mietkonto des ausgewählten Mietvertrags gibt es zum Stichtag keine überfälligen Beträge außerhalb der Karenzzeit, die im gewählten Zeitraum fällig geworden sind.")

        # Scoped notices already carry their exact lease in the scope context.
        items = dunning.items_snapshot()
        if sphere is None:
            items[0][LEASE_SOURCE_KEY] = str(lease.id)
        notice = DunningNotice(
            organization_id=self._org_id,
            tenant_profile_id=tenant_profile_id,
            owner_profile_id=None,
            level=dunning.level,
            issue_date=dunning.issue_date,
            due_date=dunning.due_date,
            principal_amount=dunning.principal_amount,
            fee_amount=dunning.fee_amount,
            total_amount=dunning.total_amount,
            interest_amount=dunning.interest_amount,
            interest_snapshot=dunning.interest_snapshot,
            included_items=items,
            status="draft",
            **self._unscoped_columns(sphere, period_start, period_end),
        )
        await context.attach(notice, sphere, period_start, period_end, lease_id=lease_agreement_id)
        notice = await self._repo.create(notice)
        await self._session.refresh(notice)

        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id,
                entity_type="dunning_notice",
                entity_id=notice.id,
                action="dunning_notice.created",
                payload_diff={
                    "tenant_profile_id": str(tenant_profile_id),
                    "level": dunning.level,
                    "principal_amount": str(dunning.principal_amount),
                    "fee_amount": str(dunning.fee_amount),
                    "interest_amount": str(dunning.interest_amount),
                    "total_amount": str(dunning.total_amount),
                    "status": "draft",
                },
            )
        )
        return notice

    async def require_tenant_sources(self, lease_id, tenant_id, sphere):
        """Check the complete contract and active recipient, including legacy mode."""
        lease = await self._leases.get_by_id(lease_id)
        tenant = await self._tenants.get_by_id(tenant_id)
        if lease is None or tenant is None:
            raise HTTPException(404, "Die Daten für diese Mahnung sind nicht vollständig zugänglich.")
        if lease.tenant_profile_id != tenant_id:
            raise HTTPException(422, "Der Mietvertrag gehört nicht zum ausgewählten Mieter. Bitte wählen Sie den passenden Mietvertrag.")
        if sphere is not None and not await self._session.scalar(text(
                "SELECT unit_in_financial_context(:org,:unit)"),
                {'org': self._org_id, 'unit': lease.unit_id}):
            raise HTTPException(404, "Der Mietvertrag gehört nicht zum gewählten Abrechnungskreis.")
        if not await self._session.scalar(text(
                "SELECT dunning_contact_access(:org,:tenant,NULL,'prepare')"),
                {'org': self._org_id, 'tenant': tenant.id}):
            raise HTTPException(404, "Empfängerdaten dieser Mahnung nicht gefunden oder nicht zugänglich.")
        unit = await UnitRepository(self._session, self._org_id).get_by_id(lease.unit_id)
        person = await self._persons.get_by_id(tenant.person_id)
        if unit is None or person is None:
            raise HTTPException(404, "Die Daten für diese Mahnung sind nicht vollständig zugänglich.")
        if person.processing_restricted or person.anonymized_at is not None:
            raise HTTPException(409, "Die Verarbeitung der Empfängerdaten dieser Mahnung ist eingeschränkt, oder die Daten sind anonymisiert.")
        prop = await self._properties.get_by_id(unit.property_id)
        if prop is None:
            raise HTTPException(404, "Objektdaten für diese Mahnung nicht gefunden oder nicht zugänglich.")
        return lease, tenant, person, unit, prop

    async def tenant_basis(
        self, tenant_profile_id, lease_agreement_id, period_start, period_end,
        reference_date, grace_days=0, override_fee=None, accounting_scope_id=None,
    ):
        """One history-aware canonical statement and engine assembly, without writes."""
        context = DunningScopeService(self._session, self._org_id, self._user_id)
        sphere = await context.prepare(accounting_scope_id, 'MIET', period_start, period_end, lease_id=lease_agreement_id)
        lease, tenant, _, unit, _ = await self.require_tenant_sources(
            lease_agreement_id, tenant_profile_id, sphere)
        if lease.valid_from > period_end or (lease.valid_to is not None and lease.valid_to <= period_start):
            raise HTTPException(422, "Der Mietvertrag liegt außerhalb des gewählten Zeitraums. Bitte wählen Sie einen Zeitraum, der sich mit der Vertragslaufzeit überschneidet.")
        fees, rates = await self.terms()
        result = await PaymentService(self._session, self._org_id, self._user_id).account_statement_for_lease(
            lease.id, period_start, period_end, accounting_scope_id,
            as_of=reference_date, include_payment_dates=rates is not None, for_dunning=True,
        )
        overdue = self._engine_result(find_overdue_items, list(result.open_items), reference_date, grace_days=grace_days)
        if not overdue:
            return lease, tenant, result, None
        await context.history(tenant_id=tenant.id)
        demanded = await self._repo.highest_item_demand_count(
            item_keys=[item_key(item) for item in overdue], tenant_profile_id=tenant.id,
            lease_id=lease.id, scope_id=accounting_scope_id)
        dunning = self._engine_result(assemble_dunning, overdue_items=overdue,
            existing_notice_count=demanded, issue_date=reference_date,
            override_fee=override_fee, custom_fees=fees, rate_periods=rates,
            premium=COMMERCIAL_PREMIUM if unit.usage_type == "GEWERBE" else STANDARD_PREMIUM,
            premium_rule=PREMIUM_RULE_UNIT_USAGE)
        return lease, tenant, result, dunning

    # ------------------------------------------------------------------
    # Create dunning for a unit (the owners of the unit together, #1127)
    # ------------------------------------------------------------------
    async def create_dunning_for_unit(
        self,
        unit_id: uuid.UUID,
        period_start: date,
        period_end: date,
        economic_plan_id: uuid.UUID | None = None,
        reference_date: date | None = None,
        grace_days: int = 0,
        override_fee: Decimal | None = None,
        accounting_scope_id: uuid.UUID | None = None,
    ) -> DunningNotice:
        """Create a draft dunning notice for a unit based on its overdue open items.

        The co-owners of a unit are one party with one claim (owner decisions of 2026-12-01 and 2026-12-03 on #1051): the
        notice demands the open amount of each overdue item of the unit's account (`PaymentService.unit_account`) in full,
        counts its level per unit and item, and is addressed to the owners of the unit on the items' due days together.
        """
        ref_date = reference_date or booking_date(datetime.now(timezone.utc))
        unit = await UnitRepository(self._session, self._org_id).get_by_id(unit_id)
        if unit is None:
            raise HTTPException(status_code=404, detail="Einheit nicht gefunden.")
        context = DunningScopeService(self._session, self._org_id, self._user_id)
        sphere = await context.prepare(accounting_scope_id, 'WEG', period_start, period_end, property_id=unit.property_id)

        plan = None
        if economic_plan_id is not None:
            plan = await self._plans.get_by_id(economic_plan_id)
            if plan is None:
                raise HTTPException(404, "Wirtschaftsplan nicht gefunden.")
            plan_scope = await context.financial.enter(plan, computation=True)
            sphere = await context.prepare(accounting_scope_id, 'WEG', period_start, period_end, property_id=unit.property_id)
            if sphere is not None and plan_scope is None:
                raise HTTPException(422, 'Der Wirtschaftsplan ist nicht dem gewählten Abrechnungskreis zugeordnet. Bitte wählen Sie einen Wirtschaftsplan dieses Abrechnungskreises.')
            if sphere is not None and (plan.status != 'finalized' or period_start < plan.period_start or period_end > plan.period_end):
                raise HTTPException(422, 'Der gewählte Wirtschaftsplan muss finalisiert sein und den gesamten Zeitraum der Mahnung abdecken.')

        levies = sorted({allocation.special_levy_id for allocation, _ in await SpecialLevyService(
            self._session, self._org_id, self._user_id).property_allocations(
                unit.property_id, period_start, period_end, sphere.id if sphere is not None else None)
            if allocation.unit_id == unit.id}, key=str)
        if sphere is not None and economic_plan_id is None and not levies:
            raise HTTPException(422, 'Für eine Mahnung im Abrechnungskreis ist ein finalisierter Wirtschaftsplan oder eine im Zeitraum fällige Sonderumlage der Einheit erforderlich.')
        # The organization's fees are the tenants'; an owner owes the fee that the owners of the WEG resolved (#1054).
        _, rates = await self.terms()
        account = await PaymentService(self._session, self._org_id, self._user_id).unit_account(
            unit.id, economic_plan_id, period_start, period_end, accounting_scope_id,
            as_of=ref_date, include_payment_dates=rates is not None, for_dunning=True)

        # One overdue item per open item, with the debtors of its group: the rule is the engine's, applied item by item.
        overdue_entries = []
        for entry in account.items:
            overdue_entries += [(item, entry.debtors) for item in self._engine_result(
                find_overdue_items, [entry.item], ref_date, grace_days=grace_days)]
        overdue_entries.sort(key=lambda found: (found[0].period_year or 0, found[0].period_month or 0, found[0].payment_type))
        if not overdue_entries:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Für den ausgewählten Eigentümer gibt es im gewählten Zeitraum "
                    "zum Stichtag keine überfälligen Beträge."
                ),
            )
        overdue = [item for item, _ in overdue_entries]
        owners = self._require_one_group(unit, account, overdue_entries, refuse=422)

        # Use only this property's fees in force on the notice's Stichtag (#1191) for both the amount and the date.
        in_force = {row.level: row for row in await WegDunningFeeRepository(self._session, self._org_id).list_for_property(
            unit.property_id) if row.resolved_on <= ref_date}
        await context.history(unit_id=unit.id, owner_ids=sorted(owners))
        demanded = await self._repo.highest_unit_item_demand_count(
            item_keys=[item_key(item) for item in overdue], unit_id=unit.id, owner_ids=sorted(owners),
            property_id=unit.property_id)
        dunning = self._engine_result(
            assemble_dunning,
            overdue_items=overdue,
            existing_notice_count=demanded,
            issue_date=ref_date,
            override_fee=override_fee,
            custom_fees={level: row.amount for level, row in in_force.items()}, rate_periods=rates, premium=STANDARD_PREMIUM,
        )
        if dunning is None:
            raise HTTPException(status_code=422, detail="Die Mahnung konnte nicht erstellt werden.")

        items = dunning.items_snapshot()
        resolution = in_force.get(dunning.level)
        if resolution is not None and override_fee is None:
            # Only the resolved fee names its resolution: a free override fee is not it.
            items[0][FEE_RESOLUTION_KEY] = resolution.resolved_on.isoformat()
        # The database reads the same owners from the stored items (`dunning_notice_owner_ids`) for its access rule: money and
        # access follow one group.
        self._require_database_owners(unit, account, overdue_entries, owners,
                                      await self._owner_ids_of(unit.id, "draft", None, items), refuse=422)
        notice = DunningNotice(
            organization_id=self._org_id,
            unit_id=unit.id,
            owner_profile_id=None,
            tenant_profile_id=None,
            level=dunning.level,
            issue_date=dunning.issue_date,
            due_date=dunning.due_date,
            principal_amount=dunning.principal_amount,
            fee_amount=dunning.fee_amount,
            total_amount=dunning.total_amount,
            interest_amount=dunning.interest_amount,
            interest_snapshot=dunning.interest_snapshot,
            included_items=items,
            status="draft",
            **self._unscoped_columns(sphere, period_start, period_end, economic_plan_id),
        )
        await context.attach(notice, sphere, period_start, period_end, plan_id=economic_plan_id, levy_ids=levies)
        notice = await self._repo.create(notice)
        await self._session.refresh(notice)

        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id,
                entity_type="dunning_notice",
                entity_id=notice.id,
                action="dunning_notice.created",
                payload_diff={
                    "unit_id": str(unit.id),
                    "level": dunning.level,
                    "principal_amount": str(dunning.principal_amount),
                    "fee_amount": str(dunning.fee_amount),
                    "interest_amount": str(dunning.interest_amount),
                    "total_amount": str(dunning.total_amount),
                    "status": "draft",
                },
            )
        )
        return notice

    @staticmethod
    def _unscoped_columns(sphere, period_start: date, period_end: date, plan_id: uuid.UUID | None = None) -> dict:
        """The period and plan of an unscoped draft; a scoped draft keeps both in its scope context."""
        return {} if sphere is not None else {
            "period_start": period_start, "period_end": period_end, "economic_plan_id": plan_id,
        }

    # ------------------------------------------------------------------
    # The debtors of a unit notice (#1127)
    # ------------------------------------------------------------------
    @staticmethod
    def _due_day(item: OverdueItem) -> date:
        """The day the owners of a claim are read on: its due day (`due_day`, the engine's one rule, as `unit_account` reads it).

        A booking without a year is due on its value date, which the item carries as its due date; an item that nothing dates
        is refused with the code of `UnknownDueDate`, never dated by the clock.
        """
        day = due_day(item)
        if day is None:
            raise DunningService._engine_refusal(UnknownDueDate([item]))
        return day

    @staticmethod
    def _month_of(item: OverdueItem) -> str:
        day = DunningService._due_day(item)
        return f"{item.period_month or day.month:02d}/{item.period_year or day.year}"

    def _owners_unknown(self, unit, item: OverdueItem, *, refuse: int) -> HTTPException:
        return HTTPException(refuse, {"code": "dunning_unit_owners_unknown", "message":
            f"Für {self._month_of(item)} sind die Eigentümer der Einheit {unit.number} nicht bekannt."})

    def _owners_changed(self, unit, account, culprit: OverdueItem, *, refuse: int) -> HTTPException:
        """The refusal of a period whose items are owed by different owners: names the day the later group took over.

        `culprit` is the first item (by its due day) that is owed by another group than the first item or than the owners the
        database reads. The day is the last day up to its due day on which the owners of the unit changed, else its due day.
        """
        due = self._due_day(culprit)
        day = owner_change_day(account.owners, due) or due
        return HTTPException(refuse, {"code": "dunning_unit_owners_changed", "message":
            f"Im gewählten Zeitraum wechselten die Eigentümer der Einheit {unit.number} am {day:%d.%m.%Y}. "
            f"Bitte wählen Sie einen Zeitraum davor oder danach."})

    def _require_one_group(self, unit, account, entries, *, refuse: int) -> frozenset[uuid.UUID]:
        """The one group of debtors of every overdue item (#788): unknown debtors and several groups are refused.

        Never left out silently: an item whose debtors are unknown (a day in a gap of the ownership history) and a period
        in which the owners changed both refuse, and the user chooses another period.
        """
        ordered = sorted(entries, key=lambda found: self._due_day(found[0]))
        for item, debtors in ordered:
            if debtors is None:
                raise self._owners_unknown(unit, item, refuse=refuse)
        first = ordered[0][1]
        for item, debtors in ordered:
            if debtors != first:
                raise self._owners_changed(unit, account, item, refuse=refuse)
        return first

    def _require_database_owners(self, unit, account, entries, owners, stored, *, refuse: int) -> None:
        """The owners the database reads from the stored items are the group of the account (`dunning_notice_owner_ids`).

        Its access rule asks for exactly these owners, so a different answer would let money and access follow two groups.
        """
        if stored is not None and set(stored) == owners:
            return
        ordered = sorted(entries, key=lambda found: self._due_day(found[0]))
        culprit = next((item for item, _ in ordered if holders_on(account.owners, self._due_day(item)) != owners), ordered[0][0])
        raise self._owners_changed(unit, account, culprit, refuse=refuse)

    @staticmethod
    def _person_address(person) -> str:
        """The postal address of a person as the notice writes it: street, then zip and city."""
        parts = []
        if person.street:
            parts.append(person.street)
        if person.zip_code or person.city:
            parts.append(f"{person.zip_code} {person.city}".strip())
        return ", ".join(parts)

    @staticmethod
    def _person_name(person) -> str:
        return " ".join(p for p in (person.first_name, person.last_name) if p).strip() or person.company_name or "---"

    async def _owner_persons(self, owner_ids) -> list:
        """The (owner id, person) pairs of the given owner profiles, sorted by last name, first name and id (the order the notice
        names them in)."""
        persons = []
        for owner_id in owner_ids:
            profile = await self._owners.get_by_id(uuid.UUID(str(owner_id)))
            person = await self._persons.get_by_id(profile.person_id) if profile is not None else None
            if person is None:
                raise HTTPException(404, "Eigentümer nicht gefunden.")
            persons.append((person.last_name or "", person.first_name or "", str(owner_id), person))
        return [(owner_id, person) for _, _, owner_id, person in sorted(persons, key=lambda found: found[:3])]

    async def _address_copies(self, owner_ids) -> list[dict]:
        """The copies of the one letter of a unit notice: one for each distinct postal address of its owners (#1134, part K).

        The owners, in the order the notice names them, are grouped by the address their person has; addresses that read the
        same apart from spacing and case (street, zip code and city each) are one address. An owner without a stored address
        (`_person_address` gives "") is an address of his own: he is never merged into another owner's address and never
        given a guessed one, so two owners without an address get two copies, each addressed by name alone. A copy holds the
        owner ids, the names and the address of its group; the copies follow the order of the first owner of each group.
        Every copy is the same letter apart from this address block, so the notice is still one: its level counts once and
        its fee is held once.
        """
        groups: dict = {}
        for owner_id, person in await self._owner_persons(owner_ids):
            address = self._person_address(person)
            # Street, zip code and city each compare without spacing and case; an owner without an address is his own key.
            key = tuple(" ".join((part or "").split()).casefold() for part in (person.street, person.zip_code, person.city))
            group = groups.setdefault(key if address else owner_id, {"owner_profile_ids": [], "names": [], "person_address": address})
            group["owner_profile_ids"].append(owner_id)
            group["names"].append(self._person_name(person))
        return [{"owner_profile_ids": group["owner_profile_ids"], "person_name": self._joined(group["names"]),
                 "person_address": group["person_address"]} for group in groups.values()]

    async def _owner_ids_of(self, unit_id, status: str, frozen, items) -> list[uuid.UUID] | None:
        """`dunning_notice_owner_ids`: the owners a unit notice concerns, the frozen ones once issued, else the owners of the
        unit on the due day of every item; None where that is not known."""
        found = await self._session.scalar(text(
            "SELECT dunning_notice_owner_ids(:org,:unit,:status,CAST(:frozen AS jsonb),CAST(:items AS jsonb))"),
            {"org": self._org_id, "unit": unit_id, "status": status, "frozen": json.dumps(frozen), "items": json.dumps(items)})
        return sorted(found) if found is not None else None

    async def _draft_owner_ids(self, notice: DunningNotice) -> list[uuid.UUID] | None:
        return await self._owner_ids_of(notice.unit_id, notice.status, notice.frozen_display_names, notice.included_items)

    @staticmethod
    def _joined(names: list[str]) -> str:
        """Names as the notice writes them: „A“, „A und B“, „A, B und C“."""
        return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} und {names[-1]}"

    async def unit_addressee(self, notice: DunningNotice) -> str | None:
        """The owners' names of a unit notice as its letter writes them: frozen once issued, live for a draft; None for others."""
        if notice.unit_id is None:
            return None
        if notice.status == "issued":
            frozen = read_frozen_values(notice.frozen_display_names)
            return frozen.get("person_name") if frozen is not None else None
        owners = await self._draft_owner_ids(notice)
        if owners is None:
            return None
        try:
            persons = await self._owner_persons(owners)
        except HTTPException:
            return None
        return self._joined([self._person_name(person) for _, person in persons])

    # ------------------------------------------------------------------
    # Issue (freeze)
    # ------------------------------------------------------------------
    async def issue(self, dunning_id: uuid.UUID, bank_account_id: uuid.UUID | None = None) -> DunningNotice:
        """Issue a draft dunning notice -- atomic freeze (ADR-0003 pattern).

        Sets status='issued', issued_at/by + audit. The trigger (0019)
        freezes it from commit. Only issued notices can be rendered as PDF.
        A draft whose level moved since it was made is refused first
        (`_require_level_unchanged`, #755); a draft whose items no longer owe what it demanded, or whose paid amounts
        cannot be read, is refused next (`_require_principal_unchanged`, #973 for a tenant, #1065 for an owner, after the
        guards of its levies and its Hausgeld, #681 and #898). Everything is checked before the notice is frozen.

        Payment destination (Owner decision on #331): the single eligible
        active current account (LAUFEND) with IBAN for the notice's property
        and accounting scope is used automatically; with several eligible
        accounts an explicit per-notice selection is required; with none,
        issuance stops with actionable guidance. The chosen destination is
        frozen into the display block like the addressee names (ADR-0012);
        previously issued notices keep their established rendering.
        """
        context = DunningScopeService(self._session, self._org_id, self._user_id)
        await context.financial.lock_inputs()
        notice = await self._repo.get_by_id_for_update(dunning_id)
        if notice is None:
            raise HTTPException(status_code=404, detail="Mahnung nicht gefunden.")
        scope_context = await context.enter(notice, ScopeCapability.APPROVE)
        if notice.status != "draft" or notice.cancelled_at is not None:
            raise HTTPException(
                status_code=409,
                detail="Diese Mahnung kann in ihrem aktuellen Status nicht ausgegeben werden. Bitte laden Sie die Seite neu.",
            )
        if notice.owner_profile_id is not None:
            # A draft made before the unit decision of #1051 mahnt one owner, not the unit: the user makes it for the unit.
            raise HTTPException(409, {"code": "dunning_owner_draft_per_owner", "message":
                "Dieser Entwurf mahnt einen Eigentümer statt der Einheit. "
                "Bitte verwerfen Sie ihn und legen Sie die Mahnung für die Einheit neu an."})
        owned = owners = None
        if notice.unit_id is not None:
            owned = await UnitRepository(self._session, self._org_id).get_by_id(notice.unit_id)
            if owned is None:
                raise HTTPException(404, "Einheit nicht gefunden.")
            owners = await self._draft_owner_ids(notice)
            if owners is None:
                raise self._owners_unknown(owned, self._frozen_item(self._item_rows(notice)[0]), refuse=409)
        await self._require_level_unchanged(notice, scope_context, owned, owners)
        if notice.tenant_profile_id is not None:
            await self._require_principal_unchanged(notice, scope_context)
        if owned is not None:
            if scope_context is not None:
                await self._require_levies_count_for_unit(notice, scope_context, owned)
                await self._require_hausgeld_for_unit(notice, scope_context, owned)
            account = await self._unit_account_now(notice, scope_context, owned)
            await self._require_principal_unchanged(notice, scope_context, account)
            self._require_unit_group_unchanged(notice, owned, account, owners)

        values = await self._display_values(notice)
        # Owner notices are outside the destination rule (#578): they issue as
        # before, with the generic payment wording and no frozen destination.
        # They freeze their creditor, their owners and their unit instead (#799, #1127).
        if owned is not None:
            await self._freeze_owner_creditor(owned.property_id, values)
            values["owner_profile_ids"] = [str(owner) for owner in owners]
            values["unit_label"] = self._unit_label(owned)
            # Owners at different postal addresses: one copy of the letter per address, frozen with the notice (#1134).
            copies = await self._address_copies(owners)
            values["person_address"] = copies[0]["person_address"] if len(copies) == 1 else ""
            if len(copies) > 1:
                values["address_copies"] = copies
        if notice.tenant_profile_id is not None:
            account = await self._select_payment_account(notice, bank_account_id)
            prop, unit = await self._notice_property_unit(notice)
            if prop is not None:
                values["property_name"] = prop.name
                if unit is not None:
                    values["unit_label"] = self._unit_label(unit)
            values["bank_iban"] = account.iban
            values["bank_bic"] = account.bic or ""
            values["bank_name"] = account.bank_name or ""

        now = datetime.now(timezone.utc)
        # Adressat-Anzeige-Namen einfrieren (ADR-0012): noch als Entwurf
        # (OLD.status='draft', Trigger lässt das Schreiben zu) in derselben
        # Ausstell-UPDATE. Danach unveränderbar; ein späteres DSGVO-Anonymisieren
        # der Person verändert das ausgestellte Mahn-PDF nicht mehr.
        notice.frozen_display_names = freeze_block(values)
        notice.status = "issued"
        notice.issued_at = now
        notice.issued_by = self._user_id
        notice = await self._repo.update(notice)

        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id,
                entity_type="dunning_notice",
                entity_id=notice.id,
                action="dunning_notice.issued",
                payload_diff={
                    "issued_by": str(self._user_id),
                    "level": notice.level,
                    "total_amount": str(notice.total_amount),
                },
            )
        )
        return notice

    async def _require_level_unchanged(self, notice: DunningNotice, scope_context, unit=None, owners=()) -> None:
        """Refuse a draft whose level is no longer the one its items would get now (#755).

        The level of a draft counts the demands issued until the draft was made, so two drafts made for the same
        items are both level n+1, and the letter issued second would say a level its items no longer have. The demands
        of the notice's own items are counted again, by the function that counted them for the draft: the same lease in
        every accounting scope for a tenant notice (#818), the same unit and the legacy notices of its owners for an owner
        notice (`highest_unit_item_demand_count`, #1127). A moved
        level refuses the issue and the user makes the draft again; the level is never changed on the draft, because an
        issued notice is a document and a draft is what the user saw.
        """
        # A row without a payment type is no item (a hand-made draft keeps only its lease link in it).
        items = [self._frozen_item(row) for row in self._item_rows(notice)]
        if not items:
            return
        if unit is not None:
            demanded = await self._repo.highest_unit_item_demand_count(
                item_keys=[item_key(item) for item in items], unit_id=unit.id, owner_ids=list(owners),
                property_id=unit.property_id)
        else:
            demanded = await self._repo.highest_item_demand_count(
                item_keys=[item_key(item) for item in items], **self._demand_scope(notice, scope_context))
        level = next_dunning_level(demanded)
        if level != notice.level:
            raise HTTPException(409, {"code": "dunning_level_changed", "message":
                f"Seit dem Anlegen dieses Entwurfs hat sich geändert, wie oft dieselben Positionen schon angemahnt wurden: "
                f"Der Entwurf ist als Mahnstufe {notice.level} angelegt, wäre jetzt aber Mahnstufe {level}. "
                f"{ASK_FOR_A_NEW_DRAFT}"})

    async def _require_principal_unchanged(self, notice: DunningNotice, scope_context, account=None) -> None:
        """Refuse a draft whose items no longer owe what it demanded (#973 tenant drafts, #1065 and #1127 unit drafts).

        The open principal of every item (`open_principal`, the rule `find_overdue_items` made the draft with) is
        compared with the one the account holds for that item now: the lease's account for a tenant draft, as of the
        draft's issue date, and for a unit draft the account of the unit (`account`, `_unit_account_now`), in which the
        Hausgeld Soll of an item stays the one the draft froze, with the other months of its stored plan available for refund
        allocation, and the payments, levies and owners are read again.
        Any difference refuses the issue, whatever its direction and whatever caused it (a payment, a refund, a Storno,
        and for a tenant a rent change or a lease that ends): the draft is what the user saw, and issuing it would
        freeze a demand that is no longer right. Fees and interest are not looked at again, and an item whose due date
        moved is not refused for it: only the principal is compared. Where nothing can be assigned to make this draft
        issuable (the account holds no single position for an item, or the unscoped read of the draft is refused for
        good) the refusal asks for a new draft; where an assignment would do, the read's own sentence says which, or the
        open assignments are asked for first. Unknown is neither zero nor unchanged. A tenant draft is read over the
        period it was made for (its scope context's, or the one it stores without an Abrechnungskreis, #1070) and needs no
        hint; only a draft made before the period was stored is read over whole calendar years, which is the one place
        left that is told on top of the new draft to choose whole months. An owner draft's Soll is frozen and needs no hint.
        """
        rows = self._item_rows(notice)
        if not rows:
            return
        for_owner = account is not None
        # Each unit entry already holds all years for one debtor group. Date it separately, as at creation,
        # before looking up identities across groups. Only lease statements split one group's money by year.
        owed = (open_principal_by_item(position for entry in account.items for position in dated_positions(entry.item)) if for_owner
                else await self._open_principals_now(notice, scope_context, rows))
        account = OWNER_ACCOUNT if for_owner else LEASE_ACCOUNT
        # Only a tenant draft with neither a scope context nor a stored period (made before revision 0228) is read over
        # whole calendar years, the one reading in which a month it cut shows whole.
        read_over_years = not for_owner and scope_context is None and notice.period_start is None
        way_out = f"{ASK_FOR_A_NEW_DRAFT} {WHOLE_MONTHS_HINT}" if read_over_years else ASK_FOR_A_NEW_DRAFT
        for row in rows:
            item = self._frozen_item(row)
            now = owed.get(item_identity(item))
            if now is None:
                raise self._item_missing(row, item, way_out, account)
            if now != item.open_amount:
                raise self._principal_moved(row, item, now, way_out, account)

    async def _open_principals_now(self, notice: DunningNotice, scope_context, rows: list[dict]):
        """The open principal every position of the notice's lease holds now, by item identity (#973).

        The statement is the one the draft was made with: the same call over the same period, scope and date. A scoped
        draft reads the period of its scope context, an unscoped one the period it stored (`period_start`, `period_end`,
        #1070). The whole lease account is allocated first and the period selects claims by due date (#1439). A draft
        made before the period was stored selects dates in the complete calendar years of its items. Always as of the draft's issue date, which is the reference date the draft was made with. A
        refusal of the read is told by its structure, never by its sentence:
        a code that names unclassified inputs is passed on as it is; any other refusal of an unscoped draft cannot be
        undone by an assignment, the draft is made anew; any other refusal of a scoped one leaves the paid amounts
        unknown until what it forbids is done.
        """
        lease_id = self._demand_scope(notice, scope_context)["lease_id"]
        if lease_id is None:
            raise self._unscoped_draft_unreadable()
        if scope_context is not None:
            start, end, scope_id = scope_context.period_start, scope_context.period_end, scope_context.scope_id
        elif notice.period_start is not None:
            start, end, scope_id = notice.period_start, notice.period_end, None
        else:
            years = [row["period_year"] or (date.fromisoformat(row["due_date"]).year if row.get("due_date")
                                            else notice.issue_date.year) for row in rows]
            start, end, scope_id = date(min(years), 1, 1), date(max(years), 12, 31), None
        try:
            statement = await PaymentService(self._session, self._org_id, self._user_id).account_statement_for_lease(
                lease_id, start, end, scope_id, as_of=notice.issue_date, for_dunning=True)
        except HTTPException as refusal:
            detail = refusal.detail
            if isinstance(detail, dict) and detail.get("code") in UNCLASSIFIED_REFUSAL_CODES:
                raise
            if scope_context is None:
                raise self._unscoped_draft_unreadable() from refusal
            raise self._payments_unknown() from refusal
        return open_principal_by_item(statement.open_items)

    async def _unit_account_now(self, notice: DunningNotice, scope_context, unit):
        """The account of the notice's unit as it stands now, for the re-read of a unit draft at issue (#1065, #1127).

        The account is read the way `create_dunning_for_unit` made it, with the Hausgeld Soll the draft froze for every
        item (`frozen_soll_charges`), the other months of a selected plan for refund allocation, and the Soll of a special levy
        read from the live allocations of the unit; the credits
        of the unit's payments are read now (`PaymentService.unit_account`, the selection of the creation): a scoped draft
        reads the period and plan of its scope context, an unscoped one the period it stored (`_unscoped_period`) and its
        stored plan. A null plan means a plan-less read, including drafts made before revision 0249. A
        refusal of the read is told by its structure, never by its sentence: a code that names unclassified inputs is
        passed on as it is; any other refusal of an unscoped draft cannot be undone by an assignment, the draft is made
        anew; any other refusal of a scoped one leaves the paid amounts unknown until what it forbids is done.
        """
        items = [self._frozen_item(row) for row in self._item_rows(notice)]
        if scope_context is not None:
            start, end, scope_id, plan_id = (scope_context.period_start, scope_context.period_end, scope_context.scope_id,
                                             scope_context.economic_plan_id)
        else:
            (start, end), scope_id, plan_id = self._unscoped_period(notice, items), None, notice.economic_plan_id
        try:
            return await PaymentService(self._session, self._org_id, self._user_id).unit_account(
                unit.id, plan_id, start, end, scope_id, as_of=notice.issue_date, frozen_charges=frozen_soll_charges(items),
                for_dunning=True)
        except HTTPException as refusal:
            detail = refusal.detail
            if isinstance(detail, dict) and detail.get("code") in UNCLASSIFIED_REFUSAL_CODES:
                raise
            if scope_context is None:
                raise self._unscoped_draft_unreadable() from refusal
            raise self._payments_unknown() from refusal

    def _require_unit_group_unchanged(self, notice: DunningNotice, unit, account, stored: list[uuid.UUID]) -> None:
        """Refuse a draft whose items are no longer owed by one group of owners.

        The group rule of the creation (#788) read again: every frozen item is owed by the same owners now, the owners are
        known, and they are the ones the database reads from the items (`stored`, `dunning_notice_owner_ids`). Refusals are
        409 with the codes and sentences of the creation. The owners' postal addresses never refuse: the issue freezes one copy
        of the letter per address (#1134).
        """
        debtors_of = {}
        for entry in account.items:
            for position in dated_positions(entry.item):
                index_position(debtors_of, position, entry.debtors)
        entries = []
        for row in self._item_rows(notice):
            item = self._frozen_item(row)
            entries.append((item, debtors_of.get(item_identity(item))))
        owners = self._require_one_group(unit, account, entries, refuse=409)
        self._require_database_owners(unit, account, entries, owners, stored, refuse=409)

    def _unscoped_period(self, notice: DunningNotice, items: list[OverdueItem]) -> tuple[date, date]:
        """The period a draft without an accounting scope was made for: the one it stored (#1065, #1070).

        The draft read the account over that period, so the issue reads it over the same dates. The columns hold both
        dates or none (a CHECK), so a half or a reversed period cannot reach this reader. A draft made before the period
        was stored has none: its items with a year are read over the complete calendar years of those items, but an item
        without a year says nothing about the value dates of the payments the draft read, so such a draft cannot be read
        again and is made anew, like any draft whose read is refused for good.
        """
        if notice.period_start is not None:
            return notice.period_start, notice.period_end
        if not all(item.period_year for item in items):
            raise self._unscoped_draft_unreadable()
        years = [item.period_year for item in items]
        return date(min(years), 1, 1), date(max(years), 12, 31)

    @staticmethod
    def _payments_unknown() -> HTTPException:
        return HTTPException(409, {"code": "dunning_payments_unknown", "message": OPEN_ASSIGNMENTS_FIRST})

    @staticmethod
    def _unscoped_draft_unreadable() -> HTTPException:
        return HTTPException(409, {"code": "dunning_scope_required", "message": UNSCOPED_DRAFT_UNREADABLE})

    @staticmethod
    def _item_name(row: dict, item: OverdueItem) -> str:
        """The item as the refusals name it: its label, its month or year and, for a levy or an item without a year, its due date.

        An item without a year is a booking without a period (a refund or payout) and is one item per value date, so the date is
        what tells two of them apart (#1187, `is_dated_yearless`). The row of an earlier notice stores the year 0 and the first of
        a year nobody booked, which no sentence names.
        """
        from app.services.dunning_pdf import _payment_label

        year, month = row.get("period_year"), row.get("period_month")
        when = f" {month:02d}/{year}" if year and month else f" {year}" if year else ""
        dated = item.payment_type in DUE_DATE_KEYED_TYPES or is_dated_yearless(item.period_year, item.due_date)
        due = f" (fällig am {item.due_date:%d.%m.%Y})" if dated and item.due_date else ""
        return f"{_payment_label(row)}{when}{due}"

    def _principal_moved(self, row: dict, item: OverdueItem, now: Decimal, way_out: str, account: str) -> HTTPException:
        """The refusal of a draft that demands another amount than its account holds open: names both.

        The sentence says only what is always true: the draft and the account disagree. It does not say that anything
        changed since the draft was made, because a tenant draft made before its period was stored (#1070) that cut a
        month disagrees from the start (#973). A credit (an overpaid item) is named as the negative open amount it is.
        """
        return HTTPException(409, {"code": "dunning_principal_changed", "message":
            f"Die Mahnung stimmt nicht mit dem {account} überein: Sie fordert für "
            f"{self._item_name(row, item)} {_euro(item.open_amount)} €, im {account} sind dafür {_euro(now)} € offen. "
            f"{way_out}"})

    def _item_missing(self, row: dict, item: OverdueItem, way_out: str, account: str) -> HTTPException:
        """The refusal of a draft whose item the account does not hold as one position: a new draft is the way out."""
        return HTTPException(409, {"code": "dunning_item_missing", "message":
            f"Die Mahnung stimmt nicht mit dem {account} überein: Sie fordert für "
            f"{self._item_name(row, item)} {_euro(item.open_amount)} €, dafür gibt es im {account} keine eindeutige "
            f"Position. {way_out}"})

    @staticmethod
    def _frozen_item(row: dict) -> OverdueItem:
        """A frozen item row of a notice as the engine's item, for its identity (`item_key`)."""
        return OverdueItem(
            period_year=row["period_year"], period_month=row["period_month"], payment_type=row["payment_type"],
            soll=Decimal(row["soll"]), ist=Decimal(row["ist"]), open_amount=Decimal(row["open_amount"]),
            special_levy_id=uuid.UUID(row[SPECIAL_LEVY_KEY]) if row.get(SPECIAL_LEVY_KEY) else None,
            due_date=date.fromisoformat(row["due_date"]) if row.get("due_date") else None)

    @staticmethod
    def _demand_scope(notice: DunningNotice, scope_context) -> dict:
        """Whose demands `highest_item_demand_count` reads for a tenant notice, as when it was made."""
        first = notice.included_items[0]
        lease = scope_context.lease_agreement_id if scope_context is not None else first.get(LEASE_SOURCE_KEY)
        return {"tenant_profile_id": notice.tenant_profile_id, "lease_id": uuid.UUID(str(lease)) if lease else None,
                "scope_id": scope_context.scope_id if scope_context is not None else None}

    @staticmethod
    def _item_rows(notice: DunningNotice) -> list[dict]:
        """The frozen item rows of a notice; a row without a payment type is no item (a hand-made draft keeps only its lease link)."""
        return [row for row in notice.included_items or () if "payment_type" in row]

    @staticmethod
    def _unit_label(unit) -> str:
        """The unit as the letter names it: its number and, where it has one, its location."""
        label = unit.number or ""
        if unit.location:
            label += f" ({unit.location})"
        return label

    @staticmethod
    def _weg_designation(prop) -> str:
        """Name and address of the property that designates its community of owners (#799).

        A name that is the street line (a property named after its street) is not said twice; a name
        that only begins like it ("Garten" at "Gartenstraße 5") stays.
        """
        address = ", ".join(part for part in (prop.street, f"{prop.zip_code} {prop.city}".strip()) if part)
        if not address:
            return prop.name
        return address if prop.name == prop.street else f"{prop.name}, {address}"

    async def _freeze_owner_creditor(self, property_id: uuid.UUID, values: dict) -> None:
        """Add the creditor of an owner notice to the values frozen at issue (#799).

        The community of owners is the property of the notice's unit; the organization writes for it. Only a
        property managed as a community of owners has one: WEG and MISCH. A rental (MIET) or single-owner (SEV)
        property has none and issues without a creditor, like the notices issued before.
        """
        prop = await self._properties.get_by_id(property_id)
        organization = await OrganizationRepository(self._session).get_by_id(self._org_id)
        if prop is None or organization is None or prop.management_type not in {"WEG", "MISCH"}:
            return
        values["weg_property"] = self._weg_designation(prop)
        values["organization_name"] = organization.name

    async def _require_levies_count_for_unit(self, notice: DunningNotice, scope_context, unit) -> None:
        """Refuse a draft whose special levy items no longer match what is allocated to its unit (#681, #1127).

        Compare the whole unit share per levy. Only an older draft without a reference compares the day's
        sum. Its principal check then requires a single matching position. Yearless refunds have no levy.
        """
        demanded = [self._frozen_item(row) for row in self._item_rows(notice)
                    if row["payment_type"] == "SONDERZAHLUNG" and row.get("period_year") and row.get("due_date")]
        if not demanded:
            return
        counting = defaultdict(Decimal)
        for allocation, due in await SpecialLevyService(self._session, self._org_id, self._user_id).property_allocations(
                unit.property_id, scope_context.period_start, scope_context.period_end, scope_context.scope_id):
            if allocation.unit_id == unit.id:
                counting[due, allocation.special_levy_id] += allocation.amount
                counting[due, None] += allocation.amount
        for item in sorted(demanded, key=lambda item: item.due_date):
            due, soll = item.due_date, item.soll
            current = counting[due, item.special_levy_id]
            if current != soll:
                raise HTTPException(409, {"code": "dunning_levy_moved", "message":
                    f"Die Mahnung fordert für die Sonderumlage mit Fälligkeit am {due:%d.%m.%Y} {_euro(soll)} €, "
                    f"der Einheit {unit.number} sind nach einer Korrektur aber nur noch {_euro(current)} € zugeordnet. "
                    f"{ASK_FOR_A_NEW_DRAFT}"})

    async def _require_hausgeld_for_unit(self, notice: DunningNotice, scope_context, unit) -> None:
        """Refuse a draft whose Hausgeld items no longer equal what the plan charges its unit (#898, #1127).

        An installment of a unit is owed in full whoever owns it, so only a correction of the plan lines or of the due day
        can move a month: each Hausgeld item of the notice (its month and Soll) is compared with the unit's charge of that
        month, and any difference refuses the issue. Months the notice does not contain are not looked at, and issued
        notices are documents and stay.
        """
        demanded = {(item["period_year"], item["period_month"]): item for item in notice.included_items or []
                    if item.get("payment_type") == "HAUSGELD_VORSCHUSS" and item.get("period_month")}
        if not demanded or scope_context.economic_plan_id is None:
            return
        plan = await self._plans.get_by_id(scope_context.economic_plan_id)
        if plan is None:
            return
        counting = {(charge.period_year, charge.period_month): charge.amount
                    for charge in await PaymentService(self._session, self._org_id, self._user_id).unit_plan_charges(
                        plan, unit.id, plan.period_start, plan.period_end)}
        for (year, month), item in sorted(demanded.items()):
            soll, now = Decimal(item["soll"]), counting.get((year, month), Decimal("0.00"))
            if now != soll:
                due = f" (fällig am {date.fromisoformat(item['due_date']):%d.%m.%Y})" if item.get("due_date") else ""
                raise HTTPException(409, {"code": "dunning_hausgeld_moved", "message":
                    f"Die Mahnung fordert für das Hausgeld {month:02d}/{year}{due} {_euro(soll)} €, der Einheit {unit.number} "
                    f"sind nach einer Korrektur aber nur noch {_euro(now)} € zugeordnet. {ASK_FOR_A_NEW_DRAFT}"})

    # ------------------------------------------------------------------
    # Payment destination selection (Owner decision on #331)
    # ------------------------------------------------------------------
    async def _notice_property_unit(self, notice: DunningNotice):
        """(property, unit) behind a tenant notice, or (None, None).

        Scoped notices carry their lease in the scope context; unscoped ones
        store it in the first snapshot row (LEASE_SOURCE_KEY).
        """
        if not notice.tenant_profile_id:
            return None, None
        lease_id = await self._session.scalar(
            select(DunningScopeContext.lease_agreement_id).where(
                DunningScopeContext.organization_id == self._org_id,
                DunningScopeContext.dunning_notice_id == notice.id,
            )
        )
        if lease_id is None and notice.included_items:
            lease_id = notice.included_items[0].get(LEASE_SOURCE_KEY)
        if lease_id is None:
            return None, None
        lease = await self._leases.get_by_id(uuid.UUID(str(lease_id)))
        if lease is None:
            return None, None
        unit = await UnitRepository(self._session, self._org_id).get_by_id(lease.unit_id)
        if unit is None:
            return None, None
        prop = await self._properties.get_by_id(unit.property_id)
        return prop, unit

    async def _payment_account_candidates(self, notice: DunningNotice):
        """(property, eligible accounts) for the notice's destination.

        Eligible: active LAUFEND account with IBAN of the notice's property;
        for a scoped notice additionally bound to its accounting scope. Never
        an account of another property or scope.
        """
        prop, _ = await self._notice_property_unit(notice)
        if prop is None:
            return None, []
        query = (
            select(BankAccount)
            .where(
                BankAccount.organization_id == self._org_id,
                BankAccount.property_id == prop.id,
                BankAccount.is_active.is_(True),
                BankAccount.account_type == "LAUFEND",
                # "with an IBAN" means a non-blank one; whitespace-only values
                # stored by the bank-account API are not a destination (#331).
                BankAccount.iban.isnot(None),
                func.length(func.trim(BankAccount.iban)) > 0,
            )
            .order_by(german_order(BankAccount.label), BankAccount.id)
        )
        if notice.accounting_scope_id is not None:
            query = query.where(
                select(AccountingScopeBinding.id)
                .where(
                    AccountingScopeBinding.organization_id == self._org_id,
                    AccountingScopeBinding.bank_account_id == BankAccount.id,
                    AccountingScopeBinding.scope_id == notice.accounting_scope_id,
                )
                .exists()
            )
        return prop, list((await self._session.scalars(query)).all())

    async def _select_payment_account(self, notice: DunningNotice, bank_account_id):
        """Resolve the destination account per the Owner decision on #331."""
        prop, eligible = await self._payment_account_candidates(notice)
        if bank_account_id is not None:
            account = next((a for a in eligible if a.id == bank_account_id), None)
            if account is not None:
                return account
            exists = await self._session.scalar(
                select(BankAccount.id).where(
                    BankAccount.organization_id == self._org_id,
                    BankAccount.id == bank_account_id,
                )
            )
            if exists is None:
                raise HTTPException(status_code=404, detail="Bankkonto nicht gefunden.")
            raise HTTPException(status_code=409, detail={
                "code": "dunning_bank_account_ineligible",
                "message": (
                    "Das gewählte Konto ist für das Objekt und den Abrechnungskreis "
                    "dieser Mahnung nicht zulässig. Wählen Sie ein aktives laufendes "
                    "Konto mit IBAN für dieses Objekt."
                ),
            })
        if not eligible:
            if prop is None:
                message = (
                    "Dieser Mahnung ist kein Objekt zugeordnet, daher kann kein "
                    "Zielkonto bestimmt werden."
                )
            else:
                message = (
                    f"Für das Objekt '{prop.name}' ist kein aktives laufendes Konto "
                    "(LAUFEND) mit IBAN hinterlegt. Legen Sie für das Objekt ein "
                    "aktives laufendes Konto mit IBAN an, bevor Sie die Mahnung "
                    "ausgeben."
                )
            raise HTTPException(status_code=409, detail={
                "code": "dunning_bank_account_missing",
                "message": message,
            })
        if len(eligible) > 1:
            raise HTTPException(status_code=409, detail={
                "code": "dunning_bank_selection_required",
                "message": (
                    f"Für das Objekt '{prop.name}' sind mehrere laufende Konten mit "
                    "IBAN hinterlegt. Wählen Sie das Zielkonto aus, bevor Sie die "
                    "Mahnung ausgeben."
                ),
                "bank_accounts": [
                    {"id": str(a.id), "label": a.label, "iban": a.iban}
                    for a in eligible
                ],
            })
        return eligible[0]

    # ------------------------------------------------------------------
    # Delete draft
    # ------------------------------------------------------------------
    async def delete_draft(self, dunning_id: uuid.UUID) -> None:
        """Delete a draft dunning notice. Issued notices are protected by trigger."""
        context = DunningScopeService(self._session, self._org_id, self._user_id)
        await context.financial.lock_inputs()
        notice = await self._repo.get_by_id_for_update(dunning_id)
        if notice is None:
            raise HTTPException(status_code=404, detail="Mahnung nicht gefunden.")
        scope = await context.enter(notice, ScopeCapability.PREPARE)
        if notice.status == "issued":
            raise HTTPException(
                status_code=409,
                detail="Eine ausgestellte Mahnung kann nicht gelöscht werden.",
            )
        if scope is not None:
            if notice.cancelled_at is not None:
                return
            notice.cancelled_at = datetime.now(timezone.utc)
            await self._repo.update(notice)
        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id,
                entity_type="dunning_notice",
                entity_id=dunning_id,
                action="dunning_notice.cancelled" if scope is not None else "dunning_notice.deleted",
                payload_diff={"status": "draft"},
            )
        )
        if scope is None:
            # INSERT RETURNING audits need the original recipient for the live
            # read policy; persist the event before removing its legacy source.
            await self._repo.delete(notice)

    # ------------------------------------------------------------------
    # Name resolution for PDF
    # ------------------------------------------------------------------
    async def resolve_person_name(self, notice: DunningNotice) -> str:
        """Resolve the person name behind a dunning notice's counterparty; for a unit notice the names of its owners together."""
        if notice.unit_id:
            return await self.unit_addressee(notice) or "---"
        if notice.tenant_profile_id:
            tp = await self._tenants.get_by_id(notice.tenant_profile_id)
            if tp:
                person = await self._persons.get_by_id(tp.person_id)
                if person:
                    parts = [person.first_name, person.last_name]
                    return " ".join(p for p in parts if p).strip() or "---"
        if notice.owner_profile_id:
            op = await self._owners.get_by_id(notice.owner_profile_id)
            if op:
                person = await self._persons.get_by_id(op.person_id)
                if person:
                    parts = [person.first_name, person.last_name]
                    return " ".join(p for p in parts if p).strip() or "---"
        return "---"

    async def resolve_person_address(self, notice: DunningNotice) -> str:
        """Resolve the address of the counterparty for the PDF; for a unit notice the address its owners have in common, none
        where they have several (the copies, `_address_copies`, freeze them)."""
        if notice.unit_id:
            copies = await self._address_copies(await self._draft_owner_ids(notice) or ())
            return copies[0]["person_address"] if len(copies) == 1 else ""
        profile_id = notice.tenant_profile_id or notice.owner_profile_id
        if not profile_id:
            return ""
        if notice.tenant_profile_id:
            tp = await self._tenants.get_by_id(notice.tenant_profile_id)
            person_id = tp.person_id if tp else None
        else:
            op = await self._owners.get_by_id(notice.owner_profile_id)
            person_id = op.person_id if op else None
        if not person_id:
            return ""
        person = await self._persons.get_by_id(person_id)
        if not person:
            return ""
        return self._person_address(person)

    async def _display_values(self, notice: DunningNotice) -> dict:
        """Aufgelöste Adressat-Anzeige-Werte -- EINE Quelle für Einfrieren + Live.

        Die eingefrorene und die live aufgelöste Form haben dieselbe Struktur
        (person_name, person_address, organization_name); Einfrieren heißt,
        dieses dict beim Ausstellen zu persistieren. Der Ausstell-Pfad ergänzt
        Objekt-/Einheit-Identität und das gewählte Zielkonto (#331) bzw. bei
        Eigentümer-Mahnungen den Gläubiger (#799); diese Werte gibt es nur
        eingefroren, damit Altbestand unverändert rendert.
        """
        return {
            "person_name": await self.resolve_person_name(notice),
            "person_address": await self.resolve_person_address(notice),
            "organization_name": "",
        }

    async def render_display_names(self, notice: DunningNotice, person_id: uuid.UUID | None = None):
        """DunningDisplayNames für den Renderer: eingefroren (issued), sonst live.

        Ausgestellte Mahnung mit eingefrorenen Namen -> eingefrorene Werte
        (selbsttragend, immun gegen spätere Anonymisierung). Entwurf oder
        Altbestand ohne eingefrorene Namen -> Live-Auflösung wie bisher.

        `person_id` is the one person the PDF goes to (the mail): of the copies of a unit notice at different postal addresses
        it keeps the copy of the address that person lives at, so a co-owner never receives the address of another (#1134).
        """
        from app.services.dunning_pdf import DunningDisplayNames

        frozen = (
            read_frozen_values(notice.frozen_display_names)
            if notice.status == "issued"
            else None
        )
        values = frozen if frozen is not None else await self._display_values(notice)
        allowed = {
            "person_name", "person_address", "organization_name", "weg_property",
            "property_name", "unit_label", "bank_iban", "bank_bic", "bank_name", "address_copies",
        }
        names = DunningDisplayNames(**{k: v for k, v in values.items() if k in allowed})
        if person_id is not None and names.address_copies:
            names.address_copies = [await self._copy_of_person(names.address_copies, person_id)]
        return names

    async def _copy_of_person(self, copies: list[dict], person_id: uuid.UUID) -> dict:
        """The copy of the letter that lists an owner profile of the person; a person none of them belongs to gets none."""
        for copy in copies:
            for owner_id in copy["owner_profile_ids"]:
                profile = await self._owners.get_by_id(uuid.UUID(owner_id))
                if profile is not None and profile.person_id == person_id:
                    return copy
        raise HTTPException(404, "Diese Person ist kein Empfänger der Mahnung.")

    @staticmethod
    def _engine_result(compute, *args, **kwargs):
        try:
            return compute(*args, **kwargs)
        except MissingBaseInterestRate as exc:
            start = exc.valid_from.strftime("%d.%m.%Y")
            raise HTTPException(409, {
                "code": "base_interest_rate_missing",
                "message": f"Für das Halbjahr ab {start} ist kein amtlicher Basiszinssatz hinterlegt.",
            }) from exc
        except UnknownDueDate as exc:
            raise DunningService._engine_refusal(exc) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @staticmethod
    def _engine_refusal(error: UnknownDueDate) -> HTTPException:
        """The refusal of a claim that nothing dates (#1187): money booked without a year and without a value date.

        Its due date is not guessed, and the clock does not give it: the notice is not made, and the sentence names the claims.
        """
        from app.services.dunning_pdf import _payment_label

        names = "; ".join(f"{_payment_label({'payment_type': item.payment_type})} {_euro(item.open_amount)} €"
                          for item in error.undated)
        return HTTPException(422, {"code": error.code, "message":
            f"Die Fälligkeit ist nicht bekannt für: {names}. Die Buchung hat weder einen Zeitraum noch ein Wertstellungsdatum. "
            "Bitte korrigieren Sie die Buchung."})
