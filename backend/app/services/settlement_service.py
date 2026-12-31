"""SettlementRun service -- create draft / compute / finalize (atomic) / correct.

m3-abrechnungs-engine.md section 10.3.

Boundary discipline (SDD section 16): the service loads ORM rows, maps them to
the engine's frozen dataclasses, calls the PURE engine, and persists the result
(settlement_line + snapshot_payload + hash).  The engine never sees the DB; the
service never re-implements billing math.

finalize() is ONE atomic transaction (analogous to cost_entry_service.confirm):
  compute -> snapshot_payload -> snapshot_sha256 -> (re)write settlement_line ->
  status='finalized' + finalized_at/by + total_cost/balance -> audit_event.
The ADR-0003 trigger freezes the run from the moment of commit.

Provisional data sources (clearly marked, [OFFEN/§18]):
  - external/manual per-unit amounts and per-unit consumption/person counts are
    NOT stored in their own M3 table (that storage decision is O3-1/O3-5, left
    to a later fachliche round).  They are supplied as STRUCTURED INPUT at
    compute time (and then frozen into the immutable snapshot).  If a position
    needs such data and it is absent, the engine ESCALATES (no silent estimate).
"""

from __future__ import annotations

import uuid
import json
from calendar import monthrange
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from fractions import Fraction
from types import SimpleNamespace

from fastapi import HTTPException
from app.core.rbac import ScopeCapability
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database_refusal import constraint_of, sqlstate_of
from app.core.temporal import db_exclusive_to_engine_inclusive
from app.engine.canonical import canonical_json, sha256_hex
from app.engine.distribution import (
    ApportionableAmountExceedsCostError,
    DirectAmountsAcrossStatementsExceedCostError,
    DirectAmountsExceedCostError,
    DirectAmountFacts,
    ManualAmountDiffersAcrossStatementsError,
    direct_amount_facts,
    direct_amounts_cap,
    is_billable_to_tenant,
    require_charged_total_across_statements,
    require_direct_total_across_statements,
    require_same_manual_unit_amount,
)
from app.engine.periods import validate_settlement_period, period_for_date, build_unit_cover, property_period_windows
from app.engine.rounding import DistributionError
from app.engine.person_days import MissingHouseholdError
from app.engine.mietkonto import AdvanceMode, _money, advance_modes_for_period
from app.services.lease_rent_change_service import LeaseRentChangeService
from app.services.heating_input_service import HeatingConfig, HeatingSliceOverride, HeatingInputService, property_period_run
from app.engine.settlement import EngineValidationError, compute_bk_settlement
from app.engine.snapshot import build_snapshot_payload
from app.engine.types import DIRECT_KEYS, HEATING_CATEGORY_CODES
from app.engine.meter_consumption import MeterReadingInput, MeterConsumptionError, split_consumption
from app.repositories.meter_repo import MeterRepository, MeterReadingRepository
from app.services.render_names import (
    DISPLAY_NAMES_KEY,
    freeze_block,
    resolve_settlement_values,
)
from app.engine.types import (
    CostPositionInput,
    EngineResult,
    ExternalAmountInput,
    LeasePeriodInput,
    ManualAmountInput,
    OwnerPeriodInput,
    PeriodOverlapError,
    PropertyInput,
    SettlementInput,
    UnitInput,
    HouseholdInput,
)
from app.models.audit_event import AuditEvent
from app.models.cost_category import CostCategory
from app.models.cost_entry import CostEntry
from app.services.financial_scope_service import FinancialScopeService
from app.services.financial_computation_service import begin_computation, record_computation
from app.services.financial_input_policy import FinancialInputPolicy, rental_values
from app.models.property import Property
from app.models.settlement_line import SettlementLine
from app.models.settlement_run import SettlementRun
from app.repositories.audit_repo import AuditRepository
from app.repositories.cost_entry_repo import CostEntryRepository
from app.repositories.commercial_preallocation_repo import CommercialPreallocationRepository
from app.repositories.lease_agreement_repo import LeaseAgreementRepository
from app.repositories.lease_rent_change_repo import LeaseRentChangeRepository
from app.repositories.unit_repo import UnitRepository
from app.repositories.settlement_repo import (
    SettlementLineRepository,
    SettlementRunRepository,
)

ENGINE_VERSION = "m3.11.0"
# Bound the number of calculations and standing-set reads under one financial lock.
MAX_CORRECTION_GROUP_MEMBERS = 10


def _cost_position(entry: CostEntry, category: CostCategory | None, **distribution) -> CostPositionInput:
    code = category.code if category is not None else "UNBEKANNT"
    return CostPositionInput(
        cost_entry_id=entry.id,
        category_id=entry.cost_category_id,
        category_code=code,
        label=category.display_label if category is not None else code,
        gross_amount=entry.gross_amount,
        service_period_from=entry.service_period_from,
        service_period_to=entry.service_period_to,
        tenant_distribution_key=entry.tenant_distribution_key,
        tenant_apportionable=entry.tenant_apportionable,
        apportionable_tenant_amount=entry.apportionable_tenant_amount,
        **distribution,
    )


def _snapshot_cost_positions(snapshot: dict) -> list[dict]:
    inputs = snapshot.get("inputs") or {}
    parts = (inputs, *(part["inputs"] for part in inputs.get("property_periods", ())))
    return [position for part in parts for position in part.get("cost_positions", ())]


def _frozen_cost_charges(lines: list[dict] | None) -> dict[uuid.UUID, Decimal]:
    charges: dict[uuid.UUID, Decimal] = {}
    for line in lines or ():
        if line["line_type"] == "COST" and line["cost_entry_id"] is not None:
            cost_id = uuid.UUID(line["cost_entry_id"])
            charges[cost_id] = charges.get(cost_id, Decimal(0)) + Decimal(line["amount"])
    return charges


# Why a tenant statement draft cannot be deleted (#556): one table for the route and the detail response. The
# decision itself is the database function tenant_draft_delete_reason, which the delete trigger asks as well.
DISCARD_REFUSALS = {
    "SETTLEMENT_DELETE_NOT_DRAFT":
        "Nur Entwürfe können gelöscht werden. Eine finalisierte Abrechnung ändern Sie mit einer Korrekturabrechnung.",
    "SETTLEMENT_DELETE_CORRECTION":
        "Dieser Entwurf ersetzt eine finalisierte Abrechnung (Korrekturabrechnung) und kann nicht gelöscht werden.",
    "SETTLEMENT_DELETE_SOURCE_ACCESS_REQUIRED":
        "Zum Löschen dieses Entwurfs benötigen Sie Zugriff auf alle Finanzquellen des Objekts.",
    "SETTLEMENT_DELETE_HAS_PAYMENT":
        "Auf diesen Entwurf verweist eine Zahlung. Solange sie auf ihn verweist, kann der Entwurf nicht gelöscht werden; "
        "eine gebuchte Zahlung bleibt unverändert erhalten.",
    "SETTLEMENT_DELETE_ALLOCATION_CORRECTION":
        "Eine Korrektur der Kostenzuordnung hat diesen Entwurf als betroffen vermerkt. "
        "Dieser aufbewahrungspflichtige Vermerk verhindert das Löschen.",
}


def frozen_vacancy_attribution(run: SettlementRun, allowed_units: set[str], allowed_costs: set[str]) -> list[dict]:
    """Project only retained person-day results from an authorized run.

    The caller supplies readable source IDs and unit IDs read under the
    statement's exact current scope.
    No owner identity or live household/master data is added to that disclosure.
    Older snapshots without saved person-days keep their existing rendering.
    """
    payload = run.snapshot_payload or {}
    attribution = [v for v in payload.get('vacancy_attribution', []) if v.get('person_days') is not None]
    if not attribution:
        return []
    inputs = payload.get('inputs', {})
    units = {u['id']: u['number'] for u in inputs.get('units', [])}
    labels = {p['cost_entry_id']: p['category_code'] for p in inputs.get('cost_positions', [])}
    labels.update({line['cost_entry_id']: line['label'] for line in payload.get('result', {}).get('lines', [])
                   if line.get('cost_entry_id')})
    return [dict(unit_number=units[v['unit_id']], cost_label=labels[v['cost_entry_id']],
                 days=v['days'], person_days=v['person_days'], amount=v['amount'])
            for v in attribution if v['unit_id'] in allowed_units and v['unit_id'] in units
            and v['cost_entry_id'] in allowed_costs and v['cost_entry_id'] in labels]


class SettlementPeriodConflict(HTTPException):
    def __init__(self, message="Abrechnungszeitraum überschneidet eine finalisierte Abrechnung dieses Mietvertrags."):
        super().__init__(409, {
            "code": "settlement_period_conflict",
            "message": message,
        })


# The database also refuses overlaps with runs this user cannot see (other accounting scopes).
HIDDEN_PERIOD_OVERLAP = "Für diesen Mietvertrag existiert bereits eine Abrechnung mit überschneidendem Zeitraum."
# A WEG statement, or the correction of one, whose period meets a standing statement of another chain of its reserve (#1067).
WEG_PERIOD_CONFLICT = "Abrechnungszeitraum überschneidet eine finalisierte WEG-Abrechnung dieses Objekts."


def refused_period_overlap(error: DBAPIError) -> bool:
    """The guards of the database (0182 on a run, 0220 on a binding) refused an overlap, by sqlstate and constraint."""
    cause = getattr(error.orig, "__cause__", None)
    return (getattr(error.orig, "sqlstate", None), getattr(cause, "constraint_name", None)) == (
        "23P01", "settlement_run_active_period")


@dataclass
class ExternalAmountEntry:
    """A per-(cost_entry, unit, occupancy period) external tenant amount."""

    cost_entry_id: uuid.UUID
    unit_id: uuid.UUID
    tenant_amount: Decimal
    period_from: date | None = None
    period_to: date | None = None


@dataclass
class ManualAmountEntry:
    cost_entry_id: uuid.UUID
    unit_id: uuid.UUID
    amount: Decimal


@dataclass
class UnitMetric:
    """Consumption input plus legacy person-count data kept for frozen runs."""

    unit_id: uuid.UUID
    consumption: Decimal | None = None
    person_count: int | None = None


@dataclass
class CommercialPreallocationEntry:
    cost_entry_id: uuid.UUID
    commercial_share_percent: Decimal | None = None
    commercial_amount: Decimal | None = None
    commercial_reason: str | None = None


@dataclass
class ComputeExtras:
    """Structured extra inputs for one compute (provisional source, O3-1/O3-5)."""

    external_amounts: list[ExternalAmountEntry] = field(default_factory=list)
    manual_amounts: list[ManualAmountEntry] = field(default_factory=list)
    unit_metrics: list[UnitMetric] = field(default_factory=list)
    heating_inputs: list[HeatingConfig] = field(default_factory=list)
    commercial_preallocations: list[CommercialPreallocationEntry] | None = None


@dataclass
class CorrectionGroupMember:
    run_id: uuid.UUID
    manual_amounts: list[ManualAmountEntry] | None = None
    external_amounts: list[ExternalAmountEntry] | None = None


@contextmanager
def _engine_refusals():
    try:
        yield
    except MissingHouseholdError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (DirectAmountsExceedCostError, DirectAmountsAcrossStatementsExceedCostError,
            ApportionableAmountExceedsCostError, ManualAmountDiffersAcrossStatementsError) as exc:
        raise HTTPException(status_code=422, detail=exc.refusal()) from exc
    except (EngineValidationError, DistributionError, PeriodOverlapError) as exc:
        raise HTTPException(status_code=422, detail=f"Berechnung nicht möglich: {exc}") from exc


@contextmanager
def _group_member_refusals(run_id: uuid.UUID):
    try:
        yield
    except HTTPException as exc:
        if exc.status_code == 404:
            raise
        detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
        raise HTTPException(exc.status_code, {**detail, "settlement_run_id": str(run_id)}) from exc


def _merge_group_amounts[T: (ManualAmountEntry, ExternalAmountEntry)](
    saved: list[T], edited: list[T] | None, unit_id: uuid.UUID,
) -> list[T]:
    """Replace the member's amounts and any explicitly supplied other-unit amounts."""
    if edited is None:
        return saved
    edited_keys = {(entry.cost_entry_id, entry.unit_id) for entry in edited}
    return [entry for entry in saved if entry.unit_id != unit_id
            and (entry.cost_entry_id, entry.unit_id) not in edited_keys] + edited


def _require_group_direct_amounts(inp: SettlementInput, unit_id: uuid.UUID, result: EngineResult | None = None) -> None:
    """A missing member amount must never silently remove a billable position."""
    parts = (zip(result.period_inputs or (inp,), result.period_results or (result,), strict=True)
             if result is not None else ((part, None) for part in inp.allocation_inputs or (inp,)))
    for part, part_result in parts:
        unit = next((unit for unit in part.units if unit.id == unit_id), None)
        lease = next((lease for lease in part.lease_periods if lease.lease_agreement_id == part.target_lease_agreement_id), None)
        if unit is None or lease is None:
            continue  # The engine validates missing lease or unit data.
        counted = {line.cost_entry_id for line in part_result.lines if line.line_type == "COST"} if part_result is not None else None
        for position in part.cost_positions:
            key = position.tenant_distribution_key
            if (key not in DIRECT_KEYS or position.heating is not None
                    or not is_billable_to_tenant(position)):
                continue
            if counted is None:
                # Refuse blank input before the engine validates the amount set.
                amounts = position.manual_amounts if key == "MANUELLER_BETRAG" else position.external_amounts
                present = any(amount.unit_id == unit_id for amount in amounts)
            else:
                # The engine chooses occupancy slices and the statement window.
                # A line for an explicitly entered zero also counts as present.
                present = position.cost_entry_id in counted
            if present:
                continue
            name = "Manueller Betrag" if key == "MANUELLER_BETRAG" else "Externe Abrechnung"
            raise HTTPException(422, {
                "code": "correction_group_direct_amount_required",
                "cost_entry_id": str(position.cost_entry_id),
                "message": f"Einheit {unit.number}, Mietbeginn {lease.valid_from:%d.%m.%Y}: "
                           f"{name} für die Kostenposition „{position.label}“ fehlt. "
                           "Bitte geben Sie einen Betrag ein, auch wenn dieser 0,00 € beträgt.",
            })


def decode_compute_extras(payload: dict) -> ComputeExtras:
    """Restore typed user intent; automatic meter values are never cached here."""
    def day(value):
        return date.fromisoformat(value) if value is not None else None

    return ComputeExtras(
        commercial_preallocations=[CommercialPreallocationEntry(uuid.UUID(e['cost_entry_id']),
            Decimal(e['commercial_share_percent']) if e.get('commercial_share_percent') is not None else None,
            Decimal(e['commercial_amount']) if e.get('commercial_amount') is not None else None,
            e.get('commercial_reason')) for e in payload['commercial_preallocations']]
            if payload.get('commercial_preallocations') is not None else None,
        external_amounts=[ExternalAmountEntry(uuid.UUID(e['cost_entry_id']),uuid.UUID(e['unit_id']),
            Decimal(e['tenant_amount']),day(e.get('period_from')),day(e.get('period_to')))
            for e in payload.get('external_amounts',[])],
        manual_amounts=[ManualAmountEntry(uuid.UUID(e['cost_entry_id']),uuid.UUID(e['unit_id']),Decimal(e['amount']))
            for e in payload.get('manual_amounts',[])],
        unit_metrics=[UnitMetric(uuid.UUID(e['unit_id']),Decimal(e['consumption']) if e.get('consumption') is not None else None,e.get('person_count'))
            for e in payload.get('unit_metrics',[])],
        heating_inputs=[HeatingConfig(uuid.UUID(e['cost_entry_id']),e['kind'],Decimal(e['consumption_fraction']),
            e['base_key'],e['consumption_recorded'],e['mandatory_seventy_percent'],e['meter_type'],
            [HeatingSliceOverride(uuid.UUID(r['unit_id']),day(r['period_from']),day(r['period_to']),
                Decimal(r['consumption']) if r.get('consumption') is not None else None,
                Decimal(r['base_quantity']) if r.get('base_quantity') is not None else None) for r in e.get('slices',[])])
            for e in payload.get('heating_inputs',[])],
    )


# `db_exclusive_to_engine_inclusive` is imported at the top from the canonical
# single-source-of-truth module (app.core.temporal, ADR-0006): the [)<->inclusive
# rule has exactly ONE definition, shared by the engine settlement read-edge (the
# two call sites in _load_engine_input below) AND the M1 API write/display edges
# (leases.py / ownership.py). Storage stays HALF-OPEN `[valid_from, valid_to)`
# (valid_to = first NON-occupied day); the engine (ADR-0004 / periods.py) is
# TAG-INCLUSIVE [from, to] (valid_to = last occupied day). The conversion = stored
# exclusive bound - 1 day; NULL stays open-ended. Only the [)-EXCLUDE temporal
# columns (lease_agreement, ownership_history) pass through; service_period_* (no
# EXCLUDE, fachlich inclusive) and the UI-supplied settlement-period bounds are NOT
# converted. Without it the engine would re-count the shared boundary day of two
# adjacent records and raise PeriodOverlapError (the live 500 on a
# DB-legal Auszug-D / Einzug-D adjacency).


class SettlementService:
    def __init__(
        self,
        session: AsyncSession,
        org_id: uuid.UUID,
        user_id: uuid.UUID,
    ):
        self._session = session
        self._org_id = org_id
        self._user_id = user_id
        self._runs = SettlementRunRepository(session, org_id)
        self._lines = SettlementLineRepository(session, org_id)
        self._audit = AuditRepository(session, org_id)
        self._meter_sources: list[dict] = []

    async def vacancy_disclosure(self, run: SettlementRun) -> list[dict]:
        attribution = [v for v in (run.snapshot_payload or {}).get('vacancy_attribution', [])
                       if v.get('person_days') is not None]
        if not attribution:
            return []
        # Source read grants are independent of a detail write's selected scope.
        # RLS still checks the live actor and each original source's exact grant.
        selected = await self._session.scalar(text("SELECT current_setting('app.current_scope_id',true)"))
        if selected:
            await self._session.execute(text("SELECT set_config('app.current_scope_id','',true)"))
        readable = await CostEntryRepository(self._session, self._org_id).readable_ids(
            {uuid.UUID(v['cost_entry_id']) for v in attribution})
        # Restore only after a successful read; on failure the request rolls back
        # SET LOCAL rather than issuing SQL in a possibly aborted transaction.
        if selected:
            await self._session.execute(text("SELECT set_config('app.current_scope_id',:scope,true)"),
                                        {'scope': selected})
        # A finalized legacy output can later receive a partial classification.
        # Select that exact current scope before applying unit/source RLS; the
        # frozen property's wider input universe is not a disclosure grant.
        async with FinancialScopeService(self._session, self._org_id, self._user_id).using(run):
            allowed = {str(u.id) for u in await self._runs.units_for_property(run.property_id)}
            return frozen_vacancy_attribution(run, allowed, {str(entry_id) for entry_id in readable})

    async def advance_proposal(self, run_id: uuid.UUID, *, accept_from: date | None = None):
        run = await self._load_advance_proposal(run_id, ScopeCapability.READ)
        accept_from = accept_from if accept_from is not None else run.period_end + timedelta(days=1)
        return await self._advance_proposal_at(run, accept_from)

    async def _advance_proposal_at(self, run: SettlementRun, accept_from: date):
        lease = await LeaseAgreementRepository(self._session, self._org_id).get_by_id(run.lease_agreement_id)
        if lease is None:
            raise HTTPException(404, "Mietvertrag nicht gefunden.")
        current = await LeaseRentChangeService(self._session, self._org_id, self._user_id).rate_on(lease, accept_from)
        return self._advance_proposal(run, current.advance_mode) | {
            "accept_from": accept_from.isoformat(),
            "advance_mode": current.advance_mode,
            "current_monthly_amount": f"{current.advance_payment:.2f}",
            "current_heating_monthly_amount": f"{current.heating_advance_payment:.2f}",
        }

    async def accept_advance_proposal(self, run_id: uuid.UUID, *, accept_from: date):
        run = await self._load_advance_proposal(run_id, ScopeCapability.PREPARE)
        proposal = await self._advance_proposal_at(run, accept_from)
        return await LeaseRentChangeService(self._session, self._org_id, self._user_id).create(
            run.lease_agreement_id, accept_from, Decimal(proposal["monthly_amount"]),
            heating_advance_payment=Decimal(proposal["heating_monthly_amount"]),
        )

    async def _load_advance_proposal(self, run_id: uuid.UUID, capability: ScopeCapability):
        scope = FinancialScopeService(self._session, self._org_id, self._user_id)
        # Serialize with corrections, ACL/source changes and T23 writes. Re-read
        # under the lock so a concurrent correction cannot accept a stale run.
        await scope.lock_inputs()
        run = await self._runs.get_by_id(run_id)
        if run is None:
            raise HTTPException(404, "Abrechnung nicht gefunden.")
        await scope.enter(run, capability=capability)
        if run.status != "finalized" or run.superseded_by_id is not None or run.run_type != "BK_MIETER":
            raise HTTPException(409, "Einen Vorschlag für die Vorauszahlung gibt es nur zu einer finalisierten, nicht durch eine Korrektur ersetzten Betriebskostenabrechnung. Bitte laden Sie die Seite neu.")
        return run

    @staticmethod
    def _advance_proposal(run: SettlementRun, mode: AdvanceMode | None = None) -> dict:
        """Use only frozen inclusive engine dates and finalized tenant costs."""
        try:
            payload = run.snapshot_payload
            if payload["run_type"] != "BK_MIETER" or run.lease_agreement_id is None:
                raise ValueError("Not a tenant settlement")
            period_start = date.fromisoformat(payload["period"]["start"])
            period_end = date.fromisoformat(payload["period"]["end"])
            if (period_start, period_end) != (run.period_start, run.period_end):
                raise ValueError("Inconsistent frozen period")
            leases = [lease for lease in payload["inputs"]["lease_periods"]
                      if lease["lease_agreement_id"] == str(run.lease_agreement_id)]
            if len(leases) != 1:
                raise ValueError("Missing unique frozen tenancy")
            lease = leases[0]
            start = max(period_start, date.fromisoformat(lease["from"]))
            end = min(period_end, date.fromisoformat(lease["to"]) if lease["to"] is not None else period_end)
            if not isinstance(payload["result"]["total_cost"], str):
                raise ValueError("Invalid frozen monetary representation")
            cost = Decimal(payload["result"]["total_cost"])
            if not cost.is_finite() or cost < 0 or cost != run.total_cost or start > end:
                raise ValueError("Invalid finalized cost or tenancy")
            if 'heating_cost_total' in payload['result']:
                heating_cost = Decimal(payload['result']['heating_cost_total'])
            else:
                # Pre-split statements still contain their immutable cost
                # lines and configured heating pools. Never infer from live
                # costs, or turn an unavailable split into heating zero.
                frozen_lines = payload['result']['lines']
                if not isinstance(frozen_lines, list):
                    raise ValueError('Missing frozen cost lines')
                heating_ids = {pool['cost_entry_id'] for pool in payload.get('heating_costs', [])}
                heating_cost = frozen_total = Decimal('0.00')
                for line in frozen_lines:
                    if not isinstance(line, dict):
                        raise ValueError('Invalid frozen cost line')
                    if line['line_type'] != 'COST':
                        continue
                    amount = Decimal(line['amount'])
                    if not amount.is_finite() or amount < 0:
                        raise ValueError('Invalid frozen cost amount')
                    frozen_total += amount
                    if line['category_code'] in HEATING_CATEGORY_CODES or line.get('cost_entry_id') in heating_ids:
                        heating_cost += amount
                if frozen_total != cost:
                    raise ValueError('Incomplete frozen cost lines')
            if not heating_cost.is_finite() or not 0 <= heating_cost <= cost:
                raise ValueError("Invalid frozen heating cost")
            operating_cost = cost - heating_cost
            if mode == "COMBINED":
                operating_cost, heating_cost = cost, Decimal("0.00")
            # Calendar weights remain exact even across different partial
            # months. Only the DTO renders a repeating fraction as a Decimal.
            month_weight = Fraction(0)
            year, month = start.year, start.month
            while (year, month) <= (end.year, end.month):
                days = monthrange(year, month)[1]
                first = start.day if (year, month) == (start.year, start.month) else 1
                last = end.day if (year, month) == (end.year, end.month) else days
                month_weight += Fraction(last - first + 1, days)
                year, month = (year + 1, 1) if month == 12 else (year, month + 1)
            with localcontext() as context:
                context.prec = 28
                context.rounding = ROUND_HALF_UP
                months = Decimal(month_weight.numerator) / Decimal(month_weight.denominator)
                amount = _money(operating_cost * Decimal(month_weight.denominator) / Decimal(month_weight.numerator))
                heating_amount = _money(heating_cost * Decimal(month_weight.denominator) / Decimal(month_weight.numerator))
            if max(amount, heating_amount) >= Decimal("1000000000000"):
                raise ValueError("Proposed advance exceeds rental amount storage")
        except (KeyError, TypeError, ValueError, InvalidOperation, OverflowError) as exc:
            raise HTTPException(409, "Aus den festgeschriebenen Daten dieser Abrechnung lässt sich kein Vorschlag für die Vorauszahlung berechnen.") from exc
        return {
            "lease_agreement_id": str(run.lease_agreement_id),
            "tenant_cost": f"{operating_cost:.2f}", "heating_tenant_cost": f"{heating_cost:.2f}", "months": format(months, "f"),
            "monthly_amount": f"{amount:.2f}", "heating_monthly_amount": f"{heating_amount:.2f}",
            "period_start": period_start, "period_end": period_end,
        }

    # ------------------------------------------------------------------
    # create draft
    # ------------------------------------------------------------------
    @staticmethod
    def _validate_period(start: date, end: date) -> None:
        try:
            validate_settlement_period(start, end)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @staticmethod
    def _lease_period(lease, start: date, end: date) -> tuple[date, date]:
        """Intersect inclusive run dates with the stored half-open lease span."""
        last = db_exclusive_to_engine_inclusive(lease.valid_to)
        clipped = max(start, lease.valid_from), min(end, last) if last is not None else end
        if clipped[0] > clipped[1]:
            raise SettlementService._outside_lease()
        return clipped

    @staticmethod
    def _outside_lease() -> HTTPException:
        return HTTPException(422, {
            "code": "settlement_period_outside_lease",
            "message": "Der Abrechnungszeitraum muss innerhalb der Mietdauer liegen.",
        })

    async def create_draft(
        self,
        property_id: uuid.UUID,
        lease_agreement_id: uuid.UUID,
        period_start: date,
        period_end: date,
        advance_payments_total: Decimal | None = None,
        heating_advance_payments_total: Decimal | None = None,
        management_mandate_id: uuid.UUID | None = None,
        accounting_scope_id: uuid.UUID | None = None,
    ) -> SettlementRun:
        """Create a draft BK_MIETER run for one lease/addressee."""

        lease_repo = LeaseAgreementRepository(self._session, self._org_id)
        lease = await lease_repo.get_by_id(lease_agreement_id)
        if lease is None:
            raise HTTPException(status_code=404, detail="Mietvertrag nicht gefunden.")
        if lease.unit_id is None:
            raise HTTPException(status_code=422, detail="Diesem Mietvertrag ist keine Einheit zugeordnet.")

        run = SettlementRun(
            organization_id=self._org_id,
            property_id=property_id,
            management_mandate_id=management_mandate_id,
            run_type="BK_MIETER",
            period_start=period_start,
            period_end=period_end,
            unit_id=lease.unit_id,
            lease_agreement_id=lease_agreement_id,
            tenant_profile_id=lease.tenant_profile_id,
            advance_payments_total=advance_payments_total,
            heating_advance_payments_total=heating_advance_payments_total,
            heating_advance_payments_source="MANUAL",
            advance_payments_source="MANUAL",
            status="draft",
            engine_version=ENGINE_VERSION,
        )
        await FinancialScopeService(self._session, self._org_id, self._user_id).prepare_new(run, accounting_scope_id)
        # prepare_new holds the existing organization financial-input lock.
        self._validate_period(period_start, period_end)
        clipped = self._lease_period(lease, period_start, period_end)
        if clipped != (period_start, period_end):
            from app.repositories.property_repo import PropertyRepository

            prop = await PropertyRepository(self._session, self._org_id).get_by_id(property_id)
            if prop is None or (period_start, period_end) != period_for_date(prop.fiscal_year_start_month, period_start):
                raise self._outside_lease()
        run.period_start, run.period_end = period_start, period_end = clipped
        if (advance_payments_total is not None and heating_advance_payments_total is None
                and await self._advance_modes_for_run(run, lease) == {"COMBINED"}):
            run.heating_advance_payments_total = Decimal("0.00")
        if await self._runs.has_conflicting_period(run):
            raise SettlementPeriodConflict()
        run = await self._insert_run(run)

        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id,
                entity_type="settlement_run",
                entity_id=run.id,
                action="settlement.created",
                payload_diff={
                    "run_type": "BK_MIETER",
                    "lease_agreement_id": str(lease_agreement_id),
                    "period": f"{period_start} - {period_end}",
                },
            )
        )
        return run

    async def _insert_run(self, run: SettlementRun) -> SettlementRun:
        """Insert under a savepoint so a refused overlap leaves the transaction usable (batches continue)."""
        try:
            async with self._session.begin_nested():
                return await self._runs.create(run)
        except DBAPIError as error:
            if refused_period_overlap(error):
                raise SettlementPeriodConflict(HIDDEN_PERIOD_OVERLAP) from None
            raise

    async def create_batch(
        self,
        property_id: uuid.UUID,
        period_start: date,
        period_end: date,
        accounting_scope_id: uuid.UUID | None = None,
    ) -> tuple[list[SettlementRun], list[tuple[SettlementRun, str | None]], list[tuple[uuid.UUID, dict[str, str]]]]:
        """Create missing lease drafts in the ambient, serialized transaction."""
        scope = FinancialScopeService(self._session, self._org_id, self._user_id)
        # Validate even an empty property/period before returning an empty batch.
        context = SettlementRun(
            property_id=property_id, run_type="BK_MIETER",
            period_start=period_start, period_end=period_end,
        )
        sphere = await scope.prepare_new(context, accounting_scope_id)
        self._validate_period(period_start, period_end)
        if not await self._session.scalar(text(
            "SELECT property_financial_source_access(:org,:property)"
        ), {"org": self._org_id, "property": property_id}):
            raise HTTPException(404, "Sie haben keinen Zugriff auf alle Finanzquellen des Objekts.")
        scope_id = sphere.id if sphere is not None else None
        leases = await self._runs.leases_for_period(property_id, period_start, period_end)
        existing = await self._runs.active_bk_for_period(
            property_id, period_start, period_end, scope_id,
        )
        by_period = {(run.lease_agreement_id, run.period_start, run.period_end): run for run in existing}
        created, skipped, errors = [], [], []
        for lease in leases:
            start, end = self._lease_period(lease, period_start, period_end)
            existing_run = by_period.get((lease.id, start, end))
            reason = None
            if existing_run is None:
                existing_run = next((run for run in existing
                    if run.lease_agreement_id == lease.id and run.status == "finalized"
                    and run.period_start <= start and run.period_end >= end), None)
                if existing_run is not None:
                    reason = "Eine finalisierte Abrechnung deckt den gekürzten Mietzeitraum bereits ab."
            if existing_run is not None:
                skipped.append((existing_run, reason))
            else:
                overlapping = next((run for run in existing
                    if run.lease_agreement_id == lease.id
                    and run.period_start <= end and run.period_end >= start), None)
                if overlapping is not None:
                    conflict = SettlementPeriodConflict(
                        "Abrechnungszeitraum überschneidet einen bestehenden Entwurf dieses Mietvertrags."
                    ) if overlapping.status == "draft" else SettlementPeriodConflict()
                    errors.append((lease.id, conflict.detail))
                    continue
                try:
                    created.append(await self.create_draft(
                        property_id, lease.id, start, end,
                        accounting_scope_id=scope_id,
                    ))
                except SettlementPeriodConflict as exc:
                    errors.append((lease.id, exc.detail))
        if errors and not created and not skipped:
            raise HTTPException(409, errors[0][1])
        return created, skipped, errors

    async def set_advance_payments(
        self, run_id: uuid.UUID, amount: Decimal | None = None, *, heating_amount: Decimal | None = None
    ) -> SettlementRun:
        """Set the manual advance-payment total on a draft run (section 7.2)."""
        run = await self._get_tenant_advance_draft(run_id)
        previous = rental_values(run)
        if amount is not None:
            run.advance_payments_total = amount
            run.advance_payments_source = "MANUAL"
        if (amount is not None and heating_amount is None and run.heating_advance_payments_total is None
                and await self._advance_modes_for_run(run) == {"COMBINED"}):
            heating_amount = Decimal("0.00")
        if heating_amount is not None:
            run.heating_advance_payments_total = heating_amount
            run.heating_advance_payments_source = "MANUAL"
        if rental_values(run) != previous:
            await self._invalidate_advance_calculation(run)
        await self._runs.update(run)
        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id,
                entity_type="settlement_run",
                entity_id=run.id,
                action="settlement.advance_payments_set",
                payload_diff={key: str(value) if isinstance(value, Decimal) else value
                    for key, value in rental_values(run).items()},
            )
        )
        return run

    async def set_advance_payments_derived(
        self, run_id: uuid.UUID, period_year: int
    ) -> SettlementRun:
        """Derive both component totals from active bookings within the lease period."""
        from app.services.payment_service import PaymentService

        run = await self._get_tenant_advance_draft(run_id)
        if not run.period_start.year <= period_year <= run.period_end.year:
            raise HTTPException(422, "Das Bezugsjahr muss im Abrechnungszeitraum liegen.")
        if run.lease_agreement_id is None:
            raise HTTPException(
                status_code=422,
                detail="Vorauszahlungen lassen sich nur für eine Abrechnung mit Mietvertrag aus den Zahlungen ableiten.",
            )
        await FinancialScopeService(self._session, self._org_id, self._user_id).enter(run, computation=True)
        pay_svc = PaymentService(self._session, self._org_id, self._user_id)
        total = await pay_svc.derive_nk_advance_total_for_period(
            run.lease_agreement_id, run.period_start, run.period_end
        )
        run.heating_advance_payments_total = await pay_svc.derive_nk_advance_total_for_period(
            run.lease_agreement_id, run.period_start, run.period_end, payment_type="HK_VORAUSZAHLUNG")
        run.heating_advance_payments_source = "DERIVED"
        run.advance_payments_total = total
        run.advance_payments_source = "DERIVED"
        # The attribution can change even when the derived amounts stay equal.
        await self._invalidate_advance_calculation(run)
        await self._runs.update(run)
        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id,
                entity_type="settlement_run",
                entity_id=run.id,
                action="settlement.advance_payments_derived",
                payload_diff={
                    "advance_payments_total": str(total),
                    "advance_payments_source": "DERIVED",
                    "heating_advance_payments_total": str(run.heating_advance_payments_total),
                    "heating_advance_payments_source": "DERIVED",
                    "period_year": str(period_year),
                },
            )
        )
        return run

    # ------------------------------------------------------------------
    # discard: delete a draft for good (owner decision on #556)
    # ------------------------------------------------------------------
    async def discard_restriction(self, run: SettlementRun) -> dict[str, str] | None:
        """Why this statement cannot be deleted, or None: the one rule of the route and the detail response."""
        code = await self._runs.tenant_delete_reason(run.id)
        if code is None:
            return None
        if code not in DISCARD_REFUSALS:  # NOT_FOUND: the draft is not this session's to see
            raise HTTPException(404, "Abrechnung nicht gefunden.")
        return {"code": code, "message": DISCARD_REFUSALS[code]}

    async def discard_draft(self, run_id: uuid.UUID) -> None:
        """Delete a draft tenant statement outright; nothing but one audit event remains.

        The draft's working data goes with it: its lines are deleted here, the confirmation of its data basis, the
        receipts of its calculations and its Abrechnungskreis assignment by the delete trigger of the database, which
        refuses a draft that a payment or an allocation correction names even when the rule above says nothing.
        """
        scope = FinancialScopeService(self._session, self._org_id, self._user_id)
        await scope.lock_inputs()
        run = await self._runs.get_by_id_for_update(run_id)
        if run is None or run.run_type != "BK_MIETER":
            raise HTTPException(404, "Abrechnung nicht gefunden.")
        await scope.enter(run, capability=ScopeCapability.PREPARE)
        refusal = await self.discard_restriction(run)
        if refusal is not None:
            raise HTTPException(409, refusal)
        details = {
            "run_type": run.run_type,
            "property_id": str(run.property_id),
            "lease_agreement_id": str(run.lease_agreement_id),
            "period_start": run.period_start.isoformat(),
            "period_end": run.period_end.isoformat(),
        }
        try:
            async with self._session.begin_nested():
                await self._lines.delete_for_run(run.id)
                await self._runs.delete(run)
                # Deferred references surface here, inside the savepoint, and not at commit.
                await self._session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        except DBAPIError as error:
            code = (constraint_of(error) or "").upper()
            if sqlstate_of(error) != "23514" or code not in DISCARD_REFUSALS:
                raise
            raise HTTPException(409, {"code": code, "message": DISCARD_REFUSALS[code]}) from None
        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id,
                entity_type="settlement_run",
                entity_id=run_id,
                action="settlement.draft.deleted",
                payload_diff=details,
            )
        )

    async def _get_tenant_advance_draft(self, run_id: uuid.UUID) -> SettlementRun:
        run = await self._get_draft_or_404(run_id)
        if run.run_type != "BK_MIETER":
            raise HTTPException(404, "Entwurf nicht gefunden.")
        return run

    async def _invalidate_advance_calculation(self, run: SettlementRun) -> None:
        # Keep the inputs for the next calculation and the last computed direct reservations.
        snapshot = run.snapshot_payload or {}
        extras = snapshot.get("extra_inputs")
        saved = None
        if extras is not None:
            saved = {"extra_inputs": extras}
            inputs = snapshot.get("inputs")
            if inputs is not None:
                positions = {
                    position["cost_entry_id"]: {
                        key: position[key] for key in ("cost_entry_id", "tenant_distribution_key", "tenant_apportionable")
                    }
                    for position in _snapshot_cost_positions(snapshot)
                    if position["tenant_distribution_key"] in DIRECT_KEYS
                }
                saved["inputs"] = {"cost_positions": list(positions.values())}
            if "computation" in snapshot:
                saved["computation"] = [
                    {key: step[key] for key in ("cost_entry_id", "distribution_key", "rounded_amount")}
                    for step in snapshot["computation"] if step["distribution_key"] == "EXTERNE_ABRECHNUNG"
                ]
        run.snapshot_payload = saved
        run.snapshot_sha256 = None
        run.total_cost = None
        run.balance = None
        await self._lines.delete_for_run(run.id)

    # ------------------------------------------------------------------
    # compute (draft, repeatable) and preview
    # ------------------------------------------------------------------
    async def compute(
        self,
        run_id: uuid.UUID,
        extras: ComputeExtras | None = None,
    ) -> tuple[SettlementRun, EngineResult]:
        """Run the engine on a draft, (re)write its lines + snapshot_payload.

        Repeatable: each call deletes the previous draft lines and re-writes
        them. Does NOT finalize (status stays 'draft', snapshot_sha256 stays
        NULL until finalize). Escalates (422) on any engine validation error
        rather than persisting a partial/wrong result.
        """
        run = await self._get_draft_or_404(run_id)
        await self._save_commercial_preallocations(run, extras)
        computation_basis = await begin_computation(self._session, self._org_id, run, 'compute')
        inp, result = await self._compute_engine(run, extras)

        # Rewrite the draft lines from the fresh result.
        await self._lines.delete_for_run(run.id)
        await self._write_lines(run, result)

        run.snapshot_payload = {**self._snapshot_with_meter_sources(inp, result), "financial_input_coverage": self._coverage}
        run.engine_version = inp.engine_version
        run.total_cost = result.total_cost
        run.balance = result.balance
        await self._runs.update(run)

        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id,
                entity_type="settlement_run",
                entity_id=run.id,
                action="settlement.computed",
                payload_diff={
                    "total_cost": str(result.total_cost),
                    "balance": str(result.balance),
                },
            )
        )
        await record_computation(self._session, self._org_id, self._user_id, run, 'compute', computation_basis)
        return run, result

    async def preview(
        self,
        run_id: uuid.UUID,
        extras: ComputeExtras | None = None,
    ) -> EngineResult:
        """Compute the engine result WITHOUT persisting (read-only preview)."""
        run = await self._get_draft_or_404(run_id)
        _inp, result = await self._compute_engine(run, extras)
        return result

    # ------------------------------------------------------------------
    # finalize (atomic snapshot + hash)
    # ------------------------------------------------------------------
    async def finalize(
        self,
        run_id: uuid.UUID,
        extras: ComputeExtras | None = None,
    ) -> SettlementRun:
        """Finalize a run -- atomic snapshot + hash (section 10.3).

        One transaction (session.begin already active from get_db):
          engine final compute -> snapshot_payload -> snapshot_sha256 ->
          (re)write settlement_line -> status='finalized', finalized_at/by,
          total_cost/balance -> audit_event. The ADR-0003 trigger freezes the
          run from commit. Any error -> rollback (no half-finalized run).
        """
        run = await self._get_draft_or_404(run_id)
        await self._save_commercial_preallocations(run, extras)
        computation_basis = await begin_computation(self._session, self._org_id, run, 'finalize')
        if await self._runs.has_conflicting_period(run):
            raise SettlementPeriodConflict()
        inp, result = await self._compute_engine(run, extras, finalizing=True)

        payload = self._snapshot_with_meter_sources(inp, result)
        payload["financial_input_coverage"] = self._coverage
        # Anzeige-Namen einfrieren (ADR-0012): noch als Entwurf (OLD.status =
        # 'draft', der ADR-0003-Trigger lässt das Schreiben zu) werden die für
        # das PDF nötigen Klartext-Namen in den Snapshot geschrieben -- VOR dem
        # Hash, damit sie Teil der eingefrorenen, gehashten Wahrheit sind. Ein
        # späteres DSGVO-Anonymisieren der Person verändert das finalisierte
        # Dokument dann nicht mehr (der Renderer nutzt die eingefrorenen Namen).
        payload[DISPLAY_NAMES_KEY] = freeze_block(
            await resolve_settlement_values(self._session, self._org_id, run)
        )
        payload_bytes = canonical_json(payload)
        sha = sha256_hex(payload_bytes)

        # Re-write lines from the final result.
        await self._lines.delete_for_run(run.id)
        await self._write_lines(run, result)

        now = datetime.now(timezone.utc)
        run.snapshot_payload = payload
        run.engine_version = inp.engine_version
        run.snapshot_sha256 = sha
        run.total_cost = result.total_cost
        run.balance = result.balance
        run.status = "finalized"
        run.finalized_at = now
        run.finalized_by = self._user_id
        await self._runs.update(run)

        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id,
                entity_type="settlement_run",
                entity_id=run.id,
                action="settlement.finalized",
                payload_diff={
                    "snapshot_sha256": sha,
                    "total_cost": str(result.total_cost),
                    "balance": str(result.balance),
                },
            )
        )
        await record_computation(self._session, self._org_id, self._user_id, run, 'finalize', computation_basis)
        return run

    async def _freeze_finalized_run(self, run: SettlementRun, payload: dict, *, group_audit: dict | None = None) -> None:
        # Freeze the names needed by the PDF before hashing the immutable payload (ADR-0012).
        payload = {**payload, DISPLAY_NAMES_KEY: freeze_block(
            await resolve_settlement_values(self._session, self._org_id, run)
        )}
        sha = sha256_hex(canonical_json(payload))
        run.snapshot_payload = payload
        run.snapshot_sha256 = sha
        run.status = "finalized"
        run.finalized_at = datetime.now(timezone.utc)
        run.finalized_by = self._user_id
        await self._runs.update(run)

        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id,
                entity_type="settlement_run",
                entity_id=run.id,
                action="settlement.finalized",
                payload_diff={
                    "snapshot_sha256": sha,
                    "total_cost": str(run.total_cost),
                    "balance": str(run.balance),
                    **(group_audit or {}),
                },
            )
        )

    async def preview_correction_group(self, members: list[CorrectionGroupMember]) -> dict:
        # Stage the proposed drafts for the existing standing-amount query, then
        # roll them back. No preview lines, snapshots, receipts or audit persist.
        point = await self._session.begin_nested()
        try:
            return await self._correction_group(members, preview_digest=None)
        finally:
            await point.rollback()

    async def finalize_correction_group(self, members: list[CorrectionGroupMember], preview_digest: str) -> dict:
        return await self._correction_group(members, preview_digest=preview_digest)

    async def _correction_group(self, members: list[CorrectionGroupMember], *, preview_digest: str | None) -> dict:
        by_id = {member.run_id: member for member in members}
        if not 2 <= len(members) <= MAX_CORRECTION_GROUP_MEMBERS or len(by_id) != len(members):
            raise HTTPException(422, "Bitte wählen Sie zwei bis zehn unterschiedliche Korrekturabrechnungen.")
        # Resolve every requested ID before exposing any membership or state error.
        for member in members:
            if await self._runs.get_by_id(member.run_id) is None:
                raise HTTPException(404, "Entwurf nicht gefunden.")

        scope = FinancialScopeService(self._session, self._org_id, self._user_id)
        locked = {}
        context = None
        for run_id in sorted(by_id):
            with _group_member_refusals(run_id):
                # Lookup each candidate with the same unselected scope context.
                await self._session.execute(text("SELECT set_config('app.current_scope_id','',true)"))
                run = await self._get_draft_or_404(run_id)
                # Draft staging and the final approval are distinct capabilities.
                await scope.enter(run, capability=ScopeCapability.PREPARE)
                scope_id = await scope.enter(run, capability=ScopeCapability.APPROVE)
                original = await self._runs.corrected_run(run.id)
                if run.run_type != "BK_MIETER" or original is None or original.status != "finalized":
                    raise HTTPException(422, {
                        "code": "correction_group_not_correction",
                        "message": "Nur Korrekturabrechnungen im Entwurf können gemeinsam finalisiert werden.",
                    })
                current = (run.property_id, scope_id)
                if context is not None and current != context:
                    raise HTTPException(422, {
                        "code": "correction_group_mixed",
                        "message": "Gemeinsam finalisiert werden können nur Korrekturabrechnungen desselben Objekts "
                                   "und desselben Abrechnungskreises.",
                    })
                context = current
                locked[run_id] = (run, original.id)

        staged = {}
        for run_id, (run, original_id) in locked.items():
            with _group_member_refusals(run_id):
                await scope.enter(run, capability=ScopeCapability.APPROVE, computation=True)
                basis = None
                if preview_digest is not None:
                    basis = await begin_computation(self._session, self._org_id, run, 'finalize')
                    if await self._runs.has_conflicting_period(run):
                        raise SettlementPeriodConflict()
                extras = decode_compute_extras((run.snapshot_payload or {}).get("extra_inputs", {}))
                extras.commercial_preallocations = None
                member = by_id[run_id]
                extras.manual_amounts = _merge_group_amounts(extras.manual_amounts, member.manual_amounts, run.unit_id)
                extras.external_amounts = _merge_group_amounts(extras.external_amounts, member.external_amounts, run.unit_id)
                inp, result = await self._compute_engine(run, extras, finalizing=True, across_statements=False)
                payload = self._snapshot_with_meter_sources(inp, result)
                payload["financial_input_coverage"] = self._coverage
                await self._lines.delete_for_run(run.id)
                await self._write_lines(run, result)
                run.snapshot_payload = payload
                run.engine_version = inp.engine_version
                run.total_cost = result.total_cost
                run.balance = result.balance
                await self._runs.update(run)
                staged[run_id] = (run, original_id, inp, result, payload, basis)
        await self._session.flush()

        # All proposed versions are now visible within this transaction. Treat
        # them as the effective versions together, while retaining the usual
        # alternatives for any statement outside the group.
        links = {}
        for run_id, (run, _original_id, inp, result, _payload, _basis) in staged.items():
            with _group_member_refusals(run_id), _engine_refusals():
                links[run_id] = await self._require_direct_amounts_across_statements(
                    run, inp, result, finalizing=True, joint=frozenset(by_id) - {run_id})

        connected = {next(iter(staged))}
        while True:
            expanded = connected | {run_id for run_id, chains in links.items()
                                   if any(chains & links[other] for other in connected)}
            if expanded == connected:
                break
            connected = expanded
        if connected != set(by_id):
            with _group_member_refusals(min(set(by_id) - connected)):
                raise HTTPException(422, {
                    "code": "correction_group_unlinked",
                    "message": "Diese Korrekturabrechnung teilt keine Kostenposition mit manuellem Betrag oder "
                               "externer Abrechnung mit den anderen Korrekturen. Bitte finalisieren Sie sie einzeln.",
                })

        summaries = []
        digest_members = []
        for run_id, (run, original_id, _inp, result, _payload, _basis) in staged.items():
            summary = {"run_id": str(run_id), "total_cost": str(result.total_cost), "balance": str(result.balance)}
            summaries.append(summary)
            digest_members.append({**summary, "original_id": str(original_id), "lines": [
                {"cost_entry_id": str(line.cost_entry_id) if line.cost_entry_id else "",
                 "line_type": str(line.line_type), "amount": str(line.amount)} for line in result.lines]})
        digest = sha256_hex(canonical_json({"members": digest_members}))
        if preview_digest is None:
            return {"members": summaries, "preview_digest": digest}
        if digest != preview_digest:
            raise HTTPException(409, {
                "code": "correction_group_stale",
                "message": "Die Vorschau ist nicht mehr aktuell. Bitte prüfen Sie die Korrekturen erneut.",
            })

        audit = {"correction_group": [str(run_id) for run_id in staged], "preview_digest": digest}
        for run_id, (run, _original_id, _inp, _result, payload, _basis) in staged.items():
            with _group_member_refusals(run_id):
                await self._freeze_finalized_run(run, payload, group_audit=audit)
        # Attest the actual persisted final state, only after every replacement
        # has been written successfully. All writes share the outer transaction.
        for run_id, (run, _original_id, _inp, _result, _payload, basis) in staged.items():
            with _group_member_refusals(run_id):
                await record_computation(self._session, self._org_id, self._user_id, run, 'finalize', basis)
        return {"members": summaries}

    # ------------------------------------------------------------------
    # correction = new run (never a mutation; section 1.6)
    # ------------------------------------------------------------------
    async def create_correction_run(self, run_id: uuid.UUID) -> SettlementRun:
        """Storno/Neuberechnung: a NEW draft run; link the old via superseded_by_id.

        The finalized original stays frozen; the only allowed mutation on it is
        setting superseded_by_id (the ADR-0003 trigger permits exactly this).
        """
        scope = FinancialScopeService(self._session, self._org_id, self._user_id)
        original = await self._runs.get_by_id(run_id)
        if original is None:
            raise HTTPException(404, "Zu korrigierender Datensatz nicht gefunden.")
        await scope.enter(original, capability=ScopeCapability.APPROVE)
        await scope.lock_inputs()
        original = await self._runs.get_by_id_for_update(run_id)
        if original is None:
            raise HTTPException(status_code=404, detail="Abrechnung nicht gefunden.")
        if original.status != "finalized":
            raise HTTPException(
                status_code=409,
                detail="Eine Korrektur gibt es nur zu einem finalisierten Vorgang. Einen Entwurf können Sie direkt bearbeiten.",
            )
        if original.superseded_by_id is not None:
            raise HTTPException(status_code=409, detail="Zu diesem Vorgang gibt es bereits eine Korrektur. Bitte laden Sie die Seite neu.")

        new_run = SettlementRun(
            organization_id=self._org_id,
            property_id=original.property_id,
            management_mandate_id=original.management_mandate_id,
            run_type=original.run_type,
            economic_plan_id=original.economic_plan_id,
            period_start=original.period_start,
            period_end=original.period_end,
            unit_id=original.unit_id,
            lease_agreement_id=original.lease_agreement_id,
            tenant_profile_id=original.tenant_profile_id,
            advance_payments_total=original.advance_payments_total,
            advance_payments_source=original.advance_payments_source,
            heating_advance_payments_total=original.heating_advance_payments_total,
            heating_advance_payments_source=original.heating_advance_payments_source,
            status="draft",
            engine_version=original.engine_version,
        )
        sphere = await scope.prepare_new(new_run)
        new_run = await self._insert_run(new_run)

        # The single allowed mutation on the finalized original.
        original.superseded_by_id = new_run.id
        await self._runs.update(original)
        # A correction of a WEG statement has the original's period, which only the counting chain of it may correct; the
        # original stands while the correction is a draft, so the check runs once the pointer is set (#1067).
        if new_run.run_type == "WEG_JAHRESABRECHNUNG" and await self._runs.has_conflicting_period(
                new_run, sphere.id if sphere is not None else None):
            raise SettlementPeriodConflict(WEG_PERIOD_CONFLICT)

        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id,
                entity_type="settlement_run",
                entity_id=original.id,
                action="settlement.superseded",
                payload_diff={"superseded_by_id": str(new_run.id),
                              **({"superseded_after_lock_at": datetime.now(timezone.utc).isoformat()}
                                 if original.run_type == "BK_MIETER" else {})},
            )
        )
        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id,
                entity_type="settlement_run",
                entity_id=new_run.id,
                action="settlement.created",
                payload_diff={"correction_of": str(original.id)},
            )
        )
        return new_run

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------
    @staticmethod
    def _commercial_values(rule):
        return {name: getattr(rule, name) for name in (
            'commercial_share_percent', 'commercial_amount', 'commercial_reason')}

    async def current_extra_inputs(self, run):
        """Drafts read the shared position rules; finalized evidence stays literal."""
        frozen = (run.snapshot_payload or {}).get('extra_inputs')
        if run.status != 'draft':
            return frozen
        async with FinancialScopeService(self._session, self._org_id, self._user_id).using(run):
            entries = await self._runs.active_cost_entries_for_period(run.property_id, run.period_start, run.period_end)
            rules = await CommercialPreallocationRepository(self._session, self._org_id).for_costs([e.id for e, _ in entries])
        values = [{'cost_entry_id': str(rule.cost_entry_id), **{key: str(value) if isinstance(value, Decimal) else value
            for key, value in self._commercial_values(rule).items()}} for rule in rules.values()]
        return {**(frozen or {}), 'commercial_preallocations': values}

    async def _commercial_command_sources(self, run, extras):
        commands = extras.commercial_preallocations or []
        ids = [rule.cost_entry_id for rule in commands]
        if len(ids) != len(set(ids)):
            raise HTTPException(422, 'Vorwegabzug Gewerbe: eine Kostenposition darf nur einmal vorkommen.')
        entries = await self._runs.active_cost_entries_for_period(run.property_id, run.period_start, run.period_end)
        sources = {entry.id: entry for entry, _ in entries}
        if not set(ids) <= sources.keys():
            raise HTTPException(404, 'Kostenposition nicht gefunden.')
        return sources

    async def _save_commercial_preallocations(self, run, extras):
        if extras is None or not extras.commercial_preallocations:
            return
        await FinancialScopeService(self._session, self._org_id, self._user_id).enter(
            run, capability=ScopeCapability.PREPARE, computation=True)
        sources = await self._commercial_command_sources(run, extras)
        repo = CommercialPreallocationRepository(self._session, self._org_id)
        existing = await repo.for_costs([rule.cost_entry_id for rule in extras.commercial_preallocations])
        for rule in extras.commercial_preallocations:
            values = self._commercial_values(rule)
            old = existing.get(rule.cost_entry_id)
            if old is not None and self._commercial_values(old) == values:
                continue
            if old is None and rule.commercial_share_percent is None and rule.commercial_amount is None:
                continue
            try:
                await repo.save(sources[rule.cost_entry_id], values)
            except DBAPIError as error:
                if getattr(error.orig, 'sqlstate', None) == '42501':
                    raise HTTPException(404, 'Kostenposition nicht gefunden.') from None
                if getattr(error.orig, 'sqlstate', None) == 'P2020':
                    raise HTTPException(409, {'code': 'commercial_preallocation_finalized', 'message':
                        'Vorwegabzug Gewerbe bereits finalisiert. Die Regel dieser Kostenposition kann nicht mehr geändert werden.'}) from None
                raise
            await self._audit.create(AuditEvent(actor_user_id=self._user_id, entity_type='cost_entry',
                entity_id=rule.cost_entry_id, action='settlement.commercial_preallocation_changed',
                payload_diff={key: str(value) if isinstance(value, Decimal) else value for key, value in values.items()}))

    async def _get_draft_or_404(self, run_id: uuid.UUID) -> SettlementRun:
        scope = FinancialScopeService(self._session, self._org_id, self._user_id)
        run = await self._runs.get_by_id(run_id)
        if run is None:
            raise HTTPException(404, "Entwurf nicht gefunden.")
        await scope.enter(run)
        await scope.lock_inputs()
        run = await self._runs.get_by_id_for_update(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Abrechnung nicht gefunden.")
        if run.status != "draft":
            raise HTTPException(
                status_code=409,
                detail="Nur Entwürfe können berechnet oder finalisiert werden. Bitte laden Sie die Seite neu.",
            )
        return run

    async def consumption_suggestions(self, run_id: uuid.UUID):
        scope = FinancialScopeService(self._session, self._org_id, self._user_id)
        await scope.lock_inputs()
        run = await self._runs.get_by_id(run_id)
        if run is None or run.run_type != "BK_MIETER":
            raise HTTPException(404, "Abrechnung nicht gefunden.")
        await scope.enter(run, capability=ScopeCapability.READ, computation=True)
        if run.status != "draft":
            raise HTTPException(409, "Zähler-Vorbelegung ist nur für Entwürfe verfügbar; finalisierte Eingaben bleiben eingefroren.")
        units = await UnitRepository(self._session, self._org_id).list_by_property(run.property_id)
        allocation_run = await property_period_run(self._session, self._org_id, run)
        entries = await self._runs.active_cost_entries_for_period(run.property_id, allocation_run.period_start, allocation_run.period_end)
        return await self._consumption_candidates(run, units, entries)

    def _snapshot_with_meter_sources(self, inp, result):
        payload = build_snapshot_payload(inp, result)
        if inp.advance_payments_source == "DERIVED":
            payload["inputs"]["advance_payment_credits"] = [
                {"year": c.year, "month": c.month, "amount": str(c.amount),
                 **({"combined_amount": str(c.combined_amount)} if c.combined_amount else {}),
                 **({"unallocated_amount": str(c.unallocated_amount)} if c.unallocated_amount else {})}
                for c in self._advance_credits]
        if inp.heating_advance_payments_source == "DERIVED":
            payload["inputs"]["heating_advance_payment_credits"] = [
                {"year": c.year, "month": c.month, "amount": str(c.amount)} for c in self._heating_advance_credits]
        if inp.advance_layout is not None:
            payload["inputs"]["advance_layout"] = inp.advance_layout
        if self._meter_sources:
            payload["inputs"]["meter_consumption_sources"] = self._meter_sources
        payload['extra_inputs'] = self._extra_payload
        if result.heating_costs:
            for allocation in payload['heating_costs']:
                for row in allocation['rows']:
                    row['meter_source'] = self._heating_sources[row['slice_id']]
        return payload

    async def heating_suggestions(self, run_id, cost_entry_id, meter_type, base_key):
        scope = FinancialScopeService(self._session,self._org_id,self._user_id)
        await scope.lock_inputs()
        run = await self._runs.get_by_id(run_id)
        if run is None or run.run_type != 'BK_MIETER':
            raise HTTPException(404,'Abrechnung nicht gefunden.')
        await scope.enter(run,capability=ScopeCapability.READ,computation=True)
        if run.status != 'draft':
            raise HTTPException(409,'Heizkosten-Vorbelegung nur für Entwürfe')
        allocation_run = await property_period_run(self._session, self._org_id, run)
        entries = await self._runs.active_cost_entries_for_period(run.property_id,allocation_run.period_start,allocation_run.period_end)
        found = next(((entry,category) for entry,category in entries if entry.id==cost_entry_id),None)
        if found is None or found[1] is None or found[1].code not in {'HEIZUNG_ZENTRAL','WARMWASSER_ZENTRAL'}:
            raise HTTPException(404,'Kostenposition für Heizung oder Warmwasser nicht gefunden.')
        units = await UnitRepository(self._session,self._org_id).list_by_property(run.property_id)
        kind = 'HEATING' if found[1].code == 'HEIZUNG_ZENTRAL' else 'HOT_WATER'
        return await HeatingInputService(self._session,self._org_id,self._runs).candidates(
            run,found[0],units,meter_type,base_key,kind=kind)

    async def _consumption_candidates(self, run, units, entries):
        kinds = {category.code for entry, category in entries
                 if entry.tenant_distribution_key == "VERBRAUCH"
                 and entry.tenant_apportionable != "NICHT_UMLAGEFAEHIG" and category is not None}
        if not kinds:
            return []
        run = await property_period_run(self._session, self._org_id, run)
        meters = await MeterRepository(self._session, self._org_id).list_by_property(run.property_id)
        kind = next(iter(kinds)) if len(kinds) == 1 else None
        by_unit = {unit.id: [meter for meter in meters
                   if meter.unit_id == unit.id and meter.meter_type.strip().upper() == kind]
                   for unit in units}
        meter_ids = [rows[0].id for rows in by_unit.values() if len(rows) == 1]
        readings = await MeterReadingRepository(self._session, self._org_id).list_boundary_readings(
            meter_ids, run.period_start, run.period_end, include_interim=True)
        by_meter = {}
        for row in readings:
            by_meter.setdefault(row.meter_id, []).append(MeterReadingInput(row.id, row.reading_date, row.value))

        def boundary(row):
            return {"id": str(row.id), "reading_date": row.reading_date.isoformat(), "value": f"{row.value:.4f}"}

        leases = [LeasePeriodInput(l.id, l.unit_id, l.tenant_profile_id, l.valid_from,
                  db_exclusive_to_engine_inclusive(l.valid_to))
                  for l in await self._runs.leases_for_property(run.property_id)]
        candidates = []
        self._consumption_periods = {}
        for unit in units:
            item = {"unit_id": str(unit.id), "unit_label": unit.number,
                    "consumption": None, "meter_id": None, "start_reading": None,
                    "end_reading": None, "reason": None}
            matches = by_unit[unit.id]
            if kind is None:
                item["reason"] = "Handeingabe erforderlich: Unterschiedliche Verbrauchsarten sind nicht automatisch kombinierbar."
            elif len(matches) != 1:
                item["reason"] = "Handeingabe erforderlich: Kein eindeutig passender Einheitszähler; Zuordnung oder Zählerwechsel prüfen."
            else:
                meter = matches[0]
                try:
                    covers = build_unit_cover(unit.id, run.period_start, run.period_end, leases, [])
                    split = split_consumption(by_meter.get(meter.id, ()), run.period_start, run.period_end, covers)
                    measured, periods = split.measured, split.periods
                except MeterConsumptionError as exc:
                    item["reason"] = str(exc)
                else:
                    if len(covers) > 1:
                        self._consumption_periods[unit.id] = periods
                        item["occupant_consumption"] = [
                            {"from": a.isoformat(), "to": b.isoformat(), "consumption": str(q)} for a,b,q in periods]
                        item["interim_readings"] = [boundary(r) for r in by_meter[meter.id]
                                                   if run.period_start < r.reading_date < run.period_end]
                    item.update(consumption=f"{measured.consumption:.4f}", meter_id=str(meter.id),
                                start_reading=boundary(measured.start_reading), end_reading=boundary(measured.end_reading),
                                reason=split.reason)
            candidates.append(item)
        return candidates

    async def _compute_engine(
        self, run: SettlementRun, extras: ComputeExtras | None, *, finalizing: bool = False, across_statements: bool = True,
    ) -> tuple[SettlementInput, EngineResult]:
        self._coverage = await FinancialInputPolicy(self._session, self._org_id, self._user_id).require(run, "settlement", rental_values(run))
        if extras is None:
            extras = decode_compute_extras((run.snapshot_payload or {}).get('extra_inputs',{}))
            # Saved extras are evidence of the last run, never a command to
            # overwrite a position rule subsequently changed by another draft.
            extras.commercial_preallocations = None
        if extras.commercial_preallocations:
            await self._commercial_command_sources(run, extras)
        self._extra_payload = json.loads(json.dumps(asdict(extras),default=str))
        self._commercial_payload = {}
        self._heating_sources = {}
        inp = await self._load_engine_input(run, extras)
        self._extra_payload['commercial_preallocations'] = list(self._commercial_payload.values())
        from app.services.payment_service import PaymentService

        payments = PaymentService(self._session, self._org_id, self._user_id)
        self._advance_credits = ()
        if run.advance_payments_source == "DERIVED":
            self._advance_credits, excluded = await payments.nk_advance_credits_for_period(
                run.lease_agreement_id, run.period_start, run.period_end)
        else:
            excluded = await payments.uncredited_nk_advance_total(
                run.lease_agreement_id, run.period_start, run.period_end)
        self._heating_advance_credits = ()
        if run.heating_advance_payments_source == "DERIVED":
            self._heating_advance_credits, heating_excluded = await payments.nk_advance_credits_for_period(
                run.lease_agreement_id, run.period_start, run.period_end, payment_type="HK_VORAUSZAHLUNG")
        else:
            heating_excluded = await payments.uncredited_nk_advance_total(
                run.lease_agreement_id, run.period_start, run.period_end, payment_type="HK_VORAUSZAHLUNG")
        modes = await self._advance_modes_for_run(run)
        layout = None
        combined = sum((credit.combined_amount for credit in self._advance_credits), Decimal("0.00"))
        unallocated = sum((credit.unallocated_amount for credit in self._advance_credits), Decimal("0.00"))
        if "COMBINED" in modes or combined or unallocated:
            full_combined = modes == {"COMBINED"} and not unallocated and (
                run.advance_payments_source == "MANUAL" or combined == run.advance_payments_total)
            layout = "COMBINED" if full_combined and not run.heating_advance_payments_total else "MIXED"
        elif "SEPARATE" in modes:
            layout = "SEPARATE"
        inp = replace(inp, uncredited_advance_payments_total=excluded + heating_excluded,
            advance_layout=layout, combined_advance_payments_total=combined,
            unallocated_advance_payments_total=unallocated)
        with _engine_refusals():
            if not across_statements:
                _require_group_direct_amounts(inp, run.unit_id)
            result = compute_bk_settlement(inp)
            # After the check of the statement itself, so that one statement's own refusal keeps its message (#1357).
            if across_statements:
                await self._require_direct_amounts_across_statements(run, inp, result, finalizing=finalizing)
            else:
                _require_group_direct_amounts(inp, run.unit_id, result)
        return inp, result

    async def _require_direct_amounts_across_statements(
        self, run: SettlementRun, inp: SettlementInput, result: EngineResult, *, finalizing: bool,
        joint: frozenset[uuid.UUID] = frozenset(),
    ) -> set[frozenset[uuid.UUID]]:
        """Check rounded charges and reserved inputs for costs with a direct version in this scope."""
        own_charges: dict[uuid.UUID, Decimal] = {}
        for line in result.lines:
            if line.line_type == "COST" and line.cost_entry_id is not None:
                own_charges[line.cost_entry_id] = own_charges.get(line.cost_entry_id, Decimal(0)) + line.amount

        positions: dict[uuid.UUID, CostPositionInput] = {}
        available: dict[uuid.UUID, CostPositionInput] = {}
        own_inputs: dict[uuid.UUID, DirectAmountFacts] = {}
        for part in result.period_inputs or (inp,):
            for position in part.cost_positions:
                cost_id = position.cost_entry_id
                available[cost_id] = position
                if cost_id in positions:
                    continue
                if (position.tenant_distribution_key in DIRECT_KEYS and position.heating is None
                        and is_billable_to_tenant(position)
                        and position.service_period_from <= part.period_end
                        and position.service_period_to >= part.period_start):
                    own_inputs[cost_id] = direct_amount_facts(
                        position, run.id, external_charge=own_charges.get(cost_id, Decimal(0)))
                if cost_id in own_charges or own_inputs.get(cost_id):
                    positions[cost_id] = position

        proposed_cost_ids = set(positions)
        costs = CostEntryRepository(self._session, self._org_id)
        if finalizing:
            original = await self._runs.corrected_run(run.id)
            if original is not None:
                snapshot = original.snapshot_payload or {}
                source_ids = set(_frozen_cost_charges(snapshot.get("result", {}).get("lines")))
                # A recorded manual position can reserve a cost without producing a tenant line.
                # The standing facts below establish which of these candidates the original participated in.
                source_ids.update(uuid.UUID(position["cost_entry_id"]) for position in _snapshot_cost_positions(snapshot)
                                  if position["tenant_distribution_key"] == "MANUELLER_BETRAG")
                counted_ids = await costs.counted_entry_ids(source_ids - available.keys())
                current_ids = (source_ids & available.keys()) | {cost_id for cost_id in counted_ids.values() if cost_id}
                for cost_id in sorted(current_ids & available.keys()):
                    positions.setdefault(cost_id, available[cost_id])
                for entry, category in await costs.cost_entries_with_categories(run.property_id, current_ids - available.keys()):
                    positions[entry.id] = _cost_position(entry, category)
        if not positions:
            return set()

        cost_members = await costs.confirmed_chain_members(positions)
        chains = {cost_id: members for cost_id, members in cost_members.items()
                  if any(member.tenant_distribution_key in DIRECT_KEYS for member in members)}
        versions = [member for chain in chains.values() for member in chain]
        if not versions:
            return set()
        standing = await self._runs.standing_direct_amounts(
            run.property_id, run.id,
            min(member.service_period_from for member in versions), max(member.service_period_to for member in versions))
        other_inputs: dict[uuid.UUID, dict[uuid.UUID, list[DirectAmountFacts]]] = {cost_id: {} for cost_id in chains}
        other_charges: dict[uuid.UUID, dict[uuid.UUID, list[Decimal | None]]] = {cost_id: {} for cost_id in chains}
        uncertain_costs: set[uuid.UUID] = set()
        standing = [replace(row, finalized=True) if row.statement_id in joint else row
                    for row in standing if not (row.statement_id in joint and row.finalized)]
        finalized_rows = {row.statement_id: row for row in standing if row.finalized}
        for row in standing:
            legacy_reset = row.result_lines is None and row.cost_positions is None and row.reset_computation is None
            original_reservations = finalizing and row.finalized and row.statement_id == run.id and row.cost_positions is not None
            saved = None
            recorded = {old["cost_entry_id"]: old for old in row.cost_positions or ()}
            if own_inputs or original_reservations:
                # Older statements froze the same inputs on their positions before `extra_inputs` was introduced.
                legacy_manual = [{**amount, "cost_entry_id": old["cost_entry_id"]}
                                 for old in recorded.values() for amount in old.get("manual_amounts", ())]
                saved = decode_compute_extras({"manual_amounts": row.manual_amounts or legacy_manual,
                                               "external_amounts": row.external_amounts})
            reset_external = None
            if row.reset_computation is not None:
                reset_external = _frozen_cost_charges([
                    {"line_type": "COST", "cost_entry_id": step["cost_entry_id"], "amount": step["rounded_amount"]}
                    for step in row.reset_computation if step["distribution_key"] == "EXTERNE_ABRECHNUNG"
                ])
            charges = _frozen_cost_charges(row.result_lines)
            for cost_id, chain in chains.items():
                amounts = [charges[member.id] for member in chain if member.id in charges]
                charged = sum(amounts, Decimal(0)) if amounts else None
                charge_versions = other_charges[cost_id].setdefault(row.statement_id, [])
                charge_versions.append(charged)
                if saved is None or (cost_id not in own_inputs and not original_reservations):
                    continue
                position = positions[cost_id]
                direction = -1 if legacy_reset and direct_amounts_cap(position) < 0 else 1
                stated: DirectAmountFacts = {}
                for member in chain:
                    if (member.tenant_distribution_key not in DIRECT_KEYS or member.service_period_from > row.period_end
                            or member.service_period_to < row.period_start):
                        continue
                    selected = recorded.get(str(member.id))
                    charge = charges.get(member.id)
                    manual = member.tenant_distribution_key == "MANUELLER_BETRAG"
                    if manual and row.cost_positions is not None:
                        if selected is None or selected["tenant_distribution_key"] != member.tenant_distribution_key:
                            continue  # The version was outside the inputs of this calculation.
                    elif row.result_lines is not None and charge is None:
                        continue
                    if not manual and reset_external is not None:
                        charge = reset_external.get(member.id, Decimal(0))
                    previous = replace(
                        position, tenant_distribution_key=member.tenant_distribution_key,
                        tenant_apportionable=selected["tenant_apportionable"] if selected else position.tenant_apportionable,
                        service_period_from=member.service_period_from, service_period_to=member.service_period_to,
                        manual_amounts=tuple(ManualAmountInput(m.unit_id, m.amount)
                                             for m in saved.manual_amounts if m.cost_entry_id == member.id),
                        external_amounts=tuple(ExternalAmountInput(e.unit_id, e.tenant_amount, e.period_from, e.period_to)
                                               for e in saved.external_amounts if e.cost_entry_id == member.id))
                    if not is_billable_to_tenant(previous):
                        continue
                    if (run.unit_id is not None and run.unit_id == row.unit_id
                            and run.lease_agreement_id != row.lease_agreement_id):
                        try:
                            require_same_manual_unit_amount(position, previous, run.unit_id)
                        except ManualAmountDiffersAcrossStatementsError as exc:
                            if not joint and row.statement_id in finalized_rows:
                                # A conflicting draft may precede its finalized original in the query.
                                finalized = finalized_rows[row.statement_id]
                                if row.finalized:
                                    frozen_versions = {str(member.id)}
                                elif finalized.cost_positions is not None:
                                    frozen_versions = {old["cost_entry_id"] for old in finalized.cost_positions}
                                elif finalized.result_lines is not None:
                                    frozen_versions = {str(entry_id) for entry_id in _frozen_cost_charges(finalized.result_lines)}
                                else:
                                    frozen_versions = {amount["cost_entry_id"] for amount in
                                                       (*finalized.manual_amounts, *finalized.external_amounts)}
                                frozen_versions.intersection_update(str(version.id) for version in chain)
                                if frozen_versions == {str(cost_id)}:
                                    raise
                                original = await self._runs.corrected_run(run.id)
                                if original is not None and original.status == "finalized":
                                    guidance = (
                                        f"{exc.conflict_message} Die andere Abrechnung enthält noch die frühere Fassung "
                                        "der Kostenposition. Erstellen oder öffnen Sie auch"
                                        if frozen_versions and str(cost_id) not in frozen_versions else
                                        f"{exc} Falls die Kostenposition korrigiert wurde, erstellen oder öffnen Sie auch"
                                    )
                                    raise HTTPException(422, {**exc.refusal(), "message": (
                                        f"{guidance} die Korrekturabrechnung "
                                        f"des anderen Mietvertrags für den Zeitraum {row.period_start:%d.%m.%Y} "
                                        f"bis {row.period_end:%d.%m.%Y} und finalisieren Sie beide über "
                                        "„Korrekturen gemeinsam finalisieren“."
                                    )}) from exc
                            raise
                    if legacy_reset and not manual:
                        charge = sum((entry.tenant_amount for entry in previous.external_amounts
                                      if entry.tenant_amount * direction > 0), Decimal(0))
                    for fact, amount in direct_amount_facts(previous, row.statement_id, external_charge=charge).items():
                        if not legacy_reset or amount * direction > 0:
                            stated[fact] = stated.get(fact, Decimal(0)) + amount
                if original_reservations and charged is None and any(stated.values()):
                    charge_versions[-1] = Decimal(0)  # Proven participation with no rounded charge.
                if legacy_reset and stated:
                    uncertain_costs.add(cost_id)
                other_inputs[cost_id].setdefault(row.statement_id, []).append(stated)

        checked_chains: set[frozenset[uuid.UUID]] = set()
        for cost_id in chains:
            position = positions[cost_id]
            charges, reserved = other_charges[cost_id], other_inputs[cost_id]
            if cost_id not in proposed_cost_ids and all(amount is None for amount in charges.get(run.id, ())):
                continue  # The original did not participate in this candidate cost.
            checked_chains.add(frozenset(member.id for member in chains[cost_id]))
            for statement_id, versions in charges.items():
                if statement_id not in finalized_rows:
                    # An independent draft may never be finalized. It cannot offset a committed amount.
                    versions.append(None)
                    if statement_id in reserved:
                        reserved[statement_id].append({})
            require_charged_total_across_statements(
                position, run.id, own_charges.get(cost_id, Decimal(0)), charges, finalizing=finalizing)
            require_direct_total_across_statements(
                position, run.id, own_inputs.get(cost_id, {}), reserved,
                finalizing=finalizing, uncertain=cost_id in uncertain_costs)
        return checked_chains

    async def _advance_modes_for_run(self, run: SettlementRun, lease=None):
        if lease is None:
            lease = await LeaseAgreementRepository(self._session, self._org_id).get_by_id(run.lease_agreement_id)
        if lease is None:
            raise HTTPException(404, "Mietvertrag nicht gefunden.")
        history = await LeaseRentChangeRepository(self._session, self._org_id).list_for_lease(lease.id)
        start = max(run.period_start, lease.valid_from)
        end = min(run.period_end, db_exclusive_to_engine_inclusive(lease.valid_to) or run.period_end)
        return advance_modes_for_period(lease, history, start, end) if start <= end else frozenset()

    async def _load_engine_input(
        self, run: SettlementRun, extras: ComputeExtras
    ) -> SettlementInput:
        """Load ORM rows and map them to the engine's frozen dataclasses."""
        if run.lease_agreement_id is None:
            raise HTTPException(status_code=422, detail="Dieser Abrechnung ist kein Mietvertrag zugeordnet.")

        # Property (frozen copy).
        from app.repositories.property_repo import PropertyRepository

        prop_repo = PropertyRepository(self._session, self._org_id)
        prop: Property | None = await prop_repo.get_by_id(run.property_id)
        if prop is None:
            raise HTTPException(status_code=404, detail="Objekt nicht gefunden.")

        windows = property_period_windows(run.period_start, run.period_end, prop.fiscal_year_start_month)
        if len(windows) > 1:
            parts, sources = [], []
            first_start = period_for_date(prop.fiscal_year_start_month, run.period_start)[0]
            last_end = period_for_date(prop.fiscal_year_start_month, run.period_end)[1]
            entries = await self._runs.active_cost_entries_for_period(run.property_id, first_start, last_end)
            if not {c.cost_entry_id for c in extras.heating_inputs} <= {e.id for e,_ in entries}:
                raise HTTPException(422, 'Heizkosten: unbekannte aktive Kostenquelle')
            for start, end in windows:
                year_start, year_end = period_for_date(prop.fiscal_year_start_month, start)
                ids = {e.id for e,_ in entries if e.service_period_from <= year_end and e.service_period_to >= year_start}
                heating = [replace(c, slices=[s for s in c.slices
                    if s.period_from >= year_start and s.period_to <= year_end])
                    for c in extras.heating_inputs if c.cost_entry_id in ids]
                context = SimpleNamespace(property_id=run.property_id, lease_agreement_id=run.lease_agreement_id,
                    period_start=start, period_end=end, advance_payments_total=Decimal(0),
                    heating_advance_payments_total=Decimal(0), heating_advance_payments_source=run.heating_advance_payments_source,
                    advance_payments_source=run.advance_payments_source)
                parts.append(await self._load_engine_input(context, replace(extras, heating_inputs=heating)))
                sources.extend(self._meter_sources)
            self._meter_sources = sources
            return replace(parts[0], period_start=run.period_start, period_end=run.period_end,
                advance_payments_total=run.advance_payments_total, heating_advance_payments_total=run.heating_advance_payments_total,
                allocation_inputs=tuple(parts))

        units = await self._runs.units_for_property(run.property_id)
        leases = await self._runs.leases_for_property(run.property_id)
        ownership = await self._runs.ownership_for_property(run.property_id)
        allocation_run = await property_period_run(self._session, self._org_id, run)
        entries = await self._runs.active_cost_entries_for_period(
            run.property_id, min(allocation_run.period_start, run.period_start),
            max(allocation_run.period_end, run.period_end)
        )
        # Annual consumption weights do not widen invoice service periods.
        # Sources outside this statement need no manual quantities or extras.
        heating_configs = {c.cost_entry_id:c for c in extras.heating_inputs}
        if len(heating_configs)!=len(extras.heating_inputs) or not set(heating_configs)<= {e.id for e,_ in entries}:
            raise HTTPException(422,'Heizkosten: doppelte oder unbekannte aktive Kostenquelle')
        entries = [(e,c) for e,c in entries
                   if e.service_period_from <= run.period_end and e.service_period_to >= run.period_start]
        generic_entries = [(e,c) for e,c in entries if e.id not in heating_configs]

        # Only consumption uses per-run metric overrides.
        metric_by_unit = {m.unit_id: m for m in extras.unit_metrics}
        self._meter_sources = []
        needs_consumption = any(entry.tenant_distribution_key == "VERBRAUCH"
                                and entry.tenant_apportionable != "NICHT_UMLAGEFAEHIG"
                                for entry, _category in generic_entries)
        consumptions = {}
        self._consumption_periods = {}
        if needs_consumption:
            missing = [unit for unit in units if metric_by_unit.get(unit.id) is None
                       or metric_by_unit[unit.id].consumption is None]
            suggestions = {row["unit_id"]: row for row in
                           await self._consumption_candidates(run, missing, generic_entries)} if missing else {}
            for unit in units:
                metric = metric_by_unit.get(unit.id)
                if metric is not None and metric.consumption is not None:
                    # Manual unit quantities describe the property year,
                    # including when this lease's statement is clipped.
                    value = metric.consumption
                    if not value.is_finite() or value < 0:
                        raise HTTPException(422, f"Der von Hand eingegebene Verbrauch der Einheit {unit.number} muss eine Zahl ab 0 sein.")
                else:
                    source = suggestions.get(str(unit.id))
                    if source is None or source["consumption"] is None:
                        reason = source["reason"] if source else "Handeingabe erforderlich: Verbrauchsbasis fehlt."
                        raise HTTPException(422, f"Verbrauch für Einheit {unit.number}: {reason}")
                    value = Decimal(source["consumption"])
                    self._meter_sources.append(source)
                consumptions[unit.id] = value

        from app.repositories.unit_household_repo import UnitHouseholdRepository
        household_by_unit = {}
        for row in await UnitHouseholdRepository(self._session, self._org_id).for_units([u.id for u in units]):
            household_by_unit.setdefault(row.unit_id, []).append(HouseholdInput(row.valid_from, row.persons, row.is_vacancy))

        def unit_input(u) -> UnitInput:
            m = metric_by_unit.get(u.id)
            return UnitInput(
                id=u.id,
                number=u.number,
                usage_type=u.usage_type,
                area=u.area,
                heated_area=u.heated_area,
                mea=u.mea,
                household=tuple(household_by_unit.get(u.id, [])),
                consumption=consumptions.get(u.id, m.consumption if m else None),
                consumption_periods=self._consumption_periods.get(u.id, ()),
            )

        unit_inputs = tuple(unit_input(u) for u in units)

        # Read-edge conversion of the half-open [) DB upper bound to the engine's
        # tag-inclusive last-occupied-day (ADR-0004 #6 / m3 section 3.4). Only the
        # EXCLUDE temporal tables (lease_agreement, ownership_history) carry [)
        # semantics; service_period_* and the settlement-period bounds are already
        # inclusive and are passed through unchanged below.
        lease_inputs = tuple(
            LeasePeriodInput(
                lease_agreement_id=l.id,
                unit_id=l.unit_id,
                tenant_profile_id=l.tenant_profile_id,
                valid_from=l.valid_from,
                valid_to=db_exclusive_to_engine_inclusive(l.valid_to),
                advance_payment=l.advance_payment, heating_advance_payment=l.heating_advance_payment,
            )
            for l in leases
        )
        owner_inputs = tuple(
            OwnerPeriodInput(
                unit_id=o.unit_id,
                owner_profile_id=o.owner_profile_id,
                valid_from=o.valid_from,
                valid_to=db_exclusive_to_engine_inclusive(o.valid_to),
                mea_share=o.mea_share,
            )
            for o in ownership
        )

        # Group extra amounts per cost_entry.
        ext_by_entry: dict[uuid.UUID, list[ExternalAmountEntry]] = {}
        for e in extras.external_amounts:
            ext_by_entry.setdefault(e.cost_entry_id, []).append(e)
        man_by_entry: dict[uuid.UUID, list[ManualAmountEntry]] = {}
        for m in extras.manual_amounts:
            man_by_entry.setdefault(m.cost_entry_id, []).append(m)

        position_inputs = []
        commercial_rules = await CommercialPreallocationRepository(self._session, self._org_id).for_costs([e.id for e, _ in entries])
        commercial_rules.update({rule.cost_entry_id: rule for rule in extras.commercial_preallocations or []})
        for entry, category in entries:
            ext = tuple(
                ExternalAmountInput(
                    unit_id=e.unit_id,
                    tenant_amount=e.tenant_amount,
                    period_from=e.period_from,
                    period_to=e.period_to,
                )
                for e in ext_by_entry.get(entry.id, [])
            )
            man = tuple(
                ManualAmountInput(unit_id=m.unit_id, amount=m.amount)
                for m in man_by_entry.get(entry.id, [])
            )
            heating = None
            rule = commercial_rules.get(entry.id)
            commercial = self._commercial_values(rule) if rule is not None else {}
            if rule is not None and (rule.commercial_share_percent is not None or rule.commercial_amount is not None):
                self._commercial_payload[str(entry.id)] = {'cost_entry_id': str(entry.id), **{
                    key: str(value) if isinstance(value, Decimal) else value for key, value in commercial.items()}}
            if entry.id in heating_configs:
                if ext or man:
                    raise HTTPException(422,'Heizkosten intern und externe/manuelle Geldbeträge dürfen nicht kombiniert werden')
                heating, sources = await HeatingInputService(self._session,self._org_id,self._runs).resolve(
                    run,entry,category,units,heating_configs[entry.id])
                self._heating_sources.update(sources)
            position_inputs.append(_cost_position(
                entry, category, external_amounts=ext, manual_amounts=man, heating=heating, **commercial))

        return SettlementInput(
            period_start=run.period_start,
            period_end=run.period_end,
            property=PropertyInput(
                id=prop.id, name=prop.name, management_type=prop.management_type,
                fiscal_year_start_month=prop.fiscal_year_start_month
            ),
            target_lease_agreement_id=run.lease_agreement_id,
            units=unit_inputs,
            lease_periods=lease_inputs,
            owner_periods=owner_inputs,
            cost_positions=tuple(position_inputs),
            advance_payments_total=run.advance_payments_total,
            advance_payments_source=run.advance_payments_source,
            heating_advance_payments_total=run.heating_advance_payments_total,
            heating_advance_payments_source=run.heating_advance_payments_source,
            engine_version=ENGINE_VERSION,
        )

    async def _write_lines(self, run: SettlementRun, result: EngineResult) -> None:
        for ln in result.lines:
            self._session.add(
                SettlementLine(
                    organization_id=self._org_id,
                    settlement_run_id=run.id,
                    line_type=ln.line_type,
                    cost_category_id=ln.category_id,
                    cost_category_code=ln.category_code,
                    label=ln.label,
                    distribution_key=ln.distribution_key,
                    total_amount=ln.total_amount,
                    distribution_base_total=ln.distribution_base_total,
                    distribution_base_share=ln.distribution_base_share,
                    time_share_days=ln.time_share_days,
                    time_share_total_days=ln.time_share_total_days,
                    amount=ln.amount,
                    sort_order=ln.sort_order,
                    note=ln.note,
                )
            )
        await self._session.flush()
