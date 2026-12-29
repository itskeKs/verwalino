"""WEG-Jahresabrechnung + Vermoegensbericht service (m4 section 10.3).

Both are settlement_run run_types (E4-1, same hull as BK_MIETER). This service
adds the WEG compute/finalize paths alongside the M3 BK path:

  - WEG_JAHRESABRECHNUNG: ONE objektweite run per WEG (E4-4); per-owner lines via
    addressee_owner_profile_id. The SOLL advances come from the linked
    economic_plan (its OWNER_ADVANCE lines, aggregated per owner) and are FROZEN
    into the settlement snapshot (m4 section 1.5). [F4-1] economic_plan_id is
    required for a WEG run in M4 (provisional; fachlich abzunehmen).
  - VERMOEGENSBERICHT: reserve development automatic + manual bank/receivables/
    payables (ADR-0008).

Boundary discipline (SDD section 16): load ORM -> map to engine dataclasses ->
PURE engine -> persist (settlement_line + snapshot + hash). The read-edge for
ownership_history uses db_exclusive_to_engine_inclusive (ADR-0006), exactly as
the M3 BK path.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import NoReturn

from fastapi import HTTPException

from app.services.document_addressees import document_addressees
from app.engine.periods import validate_settlement_period
from app.core.rbac import ScopeCapability
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.temporal import db_exclusive_to_engine_inclusive
from app.engine.canonical import canonical_json, sha256_hex
from app.engine.rounding import DistributionError
from app.engine.payment_blocks import block_soll, reserve_paid_by_block
from app.engine.unit_account import Block, block_of, holders_on
from app.engine.payment_record import PaymentRecord
from app.engine.reserve_ledger import money, opening_note, planned_reserve_per_owner, planned_reserve_per_unit
from app.engine.snapshot import (
    build_asset_report_payload,
    build_weg_snapshot_payload,
)
from app.services.render_names import (
    DISPLAY_NAMES_KEY,
    freeze_block,
    resolve_vermoegensbericht_values,
    resolve_weg_values,
)
from app.engine.types import (
    CHARGE_PAYMENT_YEAR,
    CONSUMPTION_CATEGORY_CODES,
    AssetItemInput,
    BankBalanceInput,
    OwnerAdvanceInput,
    OwnerLevyInput,
    OwnerPeriodInput,
    PeriodOverlapError,
    PropertyInput,
    ReserveInput,
    UnitInput,
    UnitPlanInput,
    VermoegensberichtInput,
    WegCostPositionInput,
    BlockResult,
    WegBlockInput,
    WegResult,
    WegSettlementInput,
)
from app.engine.vermoegensbericht import AssetReportResult, build_vermoegensbericht
from app.engine.weg import (
    WegCostCapError, WegLevyOwnerError, WegOwnerOverlapError, WegShareSumError, WegSoleOwnerShareError,
    WegValidationError, compute_weg_jahresabrechnung,
)
from app.models.audit_event import AuditEvent
from app.models.cost_category import category_display_label
from app.services.financial_scope_service import FinancialScopeService
from app.services.financial_computation_service import begin_computation, record_computation
from app.services.financial_input_policy import FinancialInputPolicy, incomplete
from app.models.settlement_line import SettlementLine
from app.models.settlement_run import SettlementRun
from app.repositories.audit_repo import AuditRepository
from app.repositories.coverage_declaration_repo import CoverageDeclarationRepository
from app.repositories.bank_account_repo import BankAccountRepository
from app.repositories.reserve_ledger_repo import ReserveLedgerRepository
from app.repositories.weg_cost_payment_repo import WegCostPaymentRepository
from app.repositories.payment_repo import PaymentRepository
from app.repositories.weg_payment_year_repo import PreviousStatement, WegPaymentYearRepository
from app.repositories.economic_plan_repo import EconomicPlanRepository
from app.repositories.settlement_repo import (
    SettlementLineRepository,
    SettlementRunRepository,
)

from app.services.reserve_ledger_service import PAYMENT_LINK_STAYS, CorrectionEntries, ReserveLedgerService
from app.services.settlement_service import WEG_PERIOD_CONFLICT, SettlementPeriodConflict
from app.services.payment_service import dated_plan_soll, planned_soll_per_unit
from app.services.special_levy_service import SpecialLevyService

ENGINE_VERSION = "m4.19.1"

DELETE_MESSAGES = {
    'SETTLEMENT_DELETE_SOURCE_ACCESS_REQUIRED': 'Zum Löschen dieses Entwurfs benötigen Sie Zugriff auf alle Finanzquellen des Objekts.',
    'SETTLEMENT_DELETE_NOT_DRAFT': 'Nur nicht ersetzte Entwürfe können gelöscht werden.',
    'SETTLEMENT_DELETE_HAS_BOOKINGS': 'Entwürfe mit Buchungen können nicht gelöscht werden.',
    'SETTLEMENT_DELETE_HAS_LEDGER': 'Entwürfe mit Rücklagenbuch-Einträgen können nicht gelöscht werden.',
    'SETTLEMENT_DELETE_SCOPE_DEPENDENCY': 'Dieser Entwurf besitzt eine unveränderbare Zuordnung zu einem Abrechnungskreis und kann nicht gelöscht werden.',
    'SETTLEMENT_DELETE_HAS_EVIDENCE': 'Dieser Entwurf wird von aufbewahrungspflichtigen Nachweisen verwendet und kann nicht gelöscht werden.',
}


def correction_draft_ledger_message(entries: CorrectionEntries) -> str:
    """The sentence of the same code for the draft of a correction (#1137, #1178).

    The draft stays: its entries are never deleted. The way on is taking back the entries the Rücklagenbuch offers a button on, named by
    the labels of those buttons, and finalizing the correction, which then shows the figures of the statement it corrects. The link of
    a booked payment is taken back by no button, so a draft that has one can only be finalized with it. Only what the entries offer now
    is named: once every one is taken back, finalizing is all that is left.
    """
    base = 'Dieser Korrekturentwurf hat eigene Einträge im Rücklagenbuch und kann nicht gelöscht werden.'
    buttons = ' oder '.join(f'„{label}“' for label in entries.labels)
    if entries.payment_link:
        # The refusal of taking a link back, in its own words (`PAYMENT_LINK_STAYS`), and what follows from it.
        stays = PAYMENT_LINK_STAYS['message'].removesuffix('.') + '; der Korrekturentwurf kann nur mit ihr finalisiert werden.'
        others = f' Wenn die Korrektur nicht gewollt ist, heben Sie die übrigen Einträge im Rücklagenbuch mit {buttons} auf.' if buttons else ''
        return f'{base}{others} {stays}'
    if buttons:
        return f'{base} Wenn die Korrektur nicht gewollt ist, heben Sie die Einträge im Rücklagenbuch mit {buttons} auf und finalisieren Sie danach den Korrekturentwurf.'
    return f'{base} Finalisieren Sie den Korrekturentwurf.'


def _share_sum_refusal(exc: WegShareSumError) -> dict:
    """The structured 422 of a unit whose co-owner shares add up to neither 1 nor 100 (#404)."""
    total = format(exc.share_sum.normalize(), 'f')
    return {
        'code': 'weg_co_owner_shares_mismatch',
        'unit_id': str(exc.unit_id), 'unit_number': exc.unit_number,
        'span_start': exc.span_start.isoformat(), 'span_end': exc.span_end.isoformat(),
        'share_sum': total,
        'message': (
            f'Die Miteigentumsanteile der Eigentümer von Einheit {exc.unit_number} ergeben vom '
            f'{exc.span_start:%d.%m.%Y} bis {exc.span_end:%d.%m.%Y} zusammen {total.replace(".", ",")} '
            f'statt 1 oder 100. Bitte korrigieren Sie die MEA-Anteile mit „Korrigieren“ in der '
            f'Eigentümer-Historie der Einheit und berechnen Sie die Abrechnung erneut.'),
    }


def _sole_owner_share_refusal(exc: WegSoleOwnerShareError, owner_name: str) -> dict:
    """The structured 422 of a unit whose only owner on the key date has a share that is neither empty, 1 nor 100 (#747).

    The unit would be charged to that owner whole, which a stale share (a co-owner list with a gap, a buy-out) does not
    say; the statement names the unit, the owner and the period and leaves the decision to the manager.
    """
    share = format(exc.mea_share.normalize(), 'f').replace('.', ',')
    return {
        'code': 'weg_sole_owner_share_mismatch',
        'unit_id': str(exc.unit_id), 'unit_number': exc.unit_number, 'owner_profile_id': str(exc.owner_profile_id),
        'span_start': exc.span_start.isoformat(), 'span_end': exc.span_end.isoformat(),
        'mea_share': str(exc.mea_share),
        'message': (
            f'Laut Eigentümer-Historie ist {owner_name} vom {exc.span_start:%d.%m.%Y} bis zum Stichtag '
            f'{exc.span_end:%d.%m.%Y} der einzige Eigentümer von Einheit {exc.unit_number}, der MEA-Anteil ist aber '
            f'mit {share} eingetragen statt leer, 1 oder 100. Damit trüge {owner_name} die ganze Einheit. Bitte prüfen '
            f'Sie die Eigentümer-Historie der Einheit: Tragen Sie einen fehlenden Miteigentümer ein, oder beenden Sie '
            f'den Eintrag von {owner_name} am Tag vor dem Wechsel und tragen Sie {owner_name} ab dem Wechsel ohne Anteil '
            f'oder mit 100 neu ein; war der Anteil von Anfang an falsch, korrigieren Sie ihn mit „Korrigieren“. '
            f'Berechnen Sie die Abrechnung danach erneut.'),
    }


def _owner_overlap_refusal(exc: WegOwnerOverlapError, owner_name: str) -> dict:
    """The structured 422 of a unit whose ownership history holds one owner twice on the same days (#747).

    The database refuses such rows, so this only guards input that bypassed it; the statement names the unit, the
    owner and the days instead of reporting a co-ownership that does not exist.
    """
    return {
        'code': 'weg_owner_rows_overlap',
        'unit_id': str(exc.unit_id), 'unit_number': exc.unit_number, 'owner_profile_id': str(exc.owner_profile_id),
        'period_start': exc.period_start.isoformat(), 'period_end': exc.period_end.isoformat(),
        'message': (
            f'Laut Eigentümer-Historie ist {owner_name} für Einheit {exc.unit_number} vom {exc.period_start:%d.%m.%Y} '
            f'bis {exc.period_end:%d.%m.%Y} mehrfach zugleich eingetragen. Ein Eigentümer kann '
            f'eine Einheit an einem Tag nur einmal besitzen, deshalb kann die Abrechnung nicht berechnet werden. Bitte '
            f'korrigieren Sie die Einträge in der Eigentümer-Historie der Einheit und berechnen Sie die Abrechnung '
            f'erneut.'),
    }


def _levy_owner_refusal(exc: WegLevyOwnerError) -> dict:
    """The structured 422 of a levy whose allocation names other owners than its due date does (#405, #681)."""
    amount = f'{exc.levy_amount:,.2f}'.replace(',', '_').replace('.', ',').replace('_', '.')
    return {
        'code': 'weg_levy_owner_mismatch',
        'special_levy_id': str(exc.levy_id), 'unit_id': str(exc.unit_id), 'unit_number': exc.unit_number,
        'due_date': exc.due_date.isoformat(), 'levy_amount': str(exc.levy_amount),
        'message': (
            f'Die Sonderumlage über {amount} € mit Fälligkeit am {exc.due_date:%d.%m.%Y} ist Einheit '
            f'{exc.unit_number} noch einem früheren Eigentümer zugeordnet: Die zugeordneten Eigentümer sind nicht '
            f'die Eigentümer der Einheit am Fälligkeitstag laut Eigentümer-Historie. Die Abrechnung kann nicht '
            f'berechnet werden, weil sonst die Abrechnungsspitze des Eigentümers falsch wäre. Eine Sonderumlage '
            f'folgt dem Eigentümer, wenn die Eigentümer-Historie der Einheit geändert wird; diese wurde vorher '
            f'zugeordnet und wird nicht rückwirkend umgeschrieben.'),
    }


def _german_amount(amount: Decimal) -> str:
    return f'{amount:,.2f}'.replace(',', '_').replace('.', ',').replace('_', '.')


def _engine_refusal(exc: ValueError, inp: WegSettlementInput) -> str:
    """A refusal of the engine with the category labels as a user reads them, whichever spelling its input carries."""
    refusal = f"WEG-Berechnung nicht möglich: {exc}"
    for label in {position.label for position in inp.cost_positions}:
        refusal = refusal.replace(f'„{label}“', f'„{category_display_label(label)}“')
    return refusal


def _cost_cap_refusal(exc: WegCostCapError) -> dict:
    """The structured 422 of a cost that would be charged more than finalized statements left of it (#903)."""
    return {
        'code': 'weg_cost_payment_exceeds_cost',
        'cost_entry_id': str(exc.cost_entry_id), 'category_code': exc.category_code,
        'gross_amount': str(exc.gross_amount), 'charged': str(exc.charged),
        'charged_before': str(exc.charged_before),
        'message': (
            f'Die Kostenposition „{exc.label}“ über {_german_amount(exc.gross_amount)} € soll in diesem '
            f'Abrechnungszeitraum mit {_german_amount(exc.charged)} € umgelegt werden, und frühere finalisierte '
            f'Abrechnungen haben bereits {_german_amount(exc.charged_before)} € davon umgelegt. Zusammen wäre mehr '
            f'als der Rechnungsbetrag umgelegt. Bitte prüfen Sie die Bankzuordnungen und Zahlungserklärungen der '
            f'Position.'),
    }


def _payment_unknown_refusal(costs: list[dict], debits: list) -> HTTPException:
    """The 422 of a statement whose payments are not all known: unknown is not zero (#903).

    Names the first invoices and both ways out: assign a bank line, or declare the payment on the draft.
    """
    blockers = [{**cost, 'code': 'cost_payment_missing', 'component': 'cost_payments'} for cost in costs]
    if debits:
        blockers.append({'code': 'bank_transaction_unassigned', 'component': 'bank_transactions',
                         'count': len(debits), 'value_date': debits[0].value_date.isoformat(),
                         'amount': str(debits[0].amount)})
    parts = []
    if debits:
        first = debits[0]
        more = f' und {len(debits) - 1} weitere' if len(debits) > 1 else ''
        parts.append(
            f'Auf einem Gemeinschaftskonto ist der ausgehende Bankumsatz vom {first.value_date:%d.%m.%Y} über '
            f'{_german_amount(first.amount)} €{more} noch „Neu“. Bitte ordnen Sie ihn einer Kostenposition zu oder '
            f'markieren Sie ihn als ignoriert.')
    if costs:
        named = ', '.join(
            f'„{cost["label"]}“ ({"Rechnung " + cost["document_number"] + " " if cost["document_number"] else "Rechnung "}'
            f'vom {date.fromisoformat(cost["invoice_date"]):%d.%m.%Y} über {_german_amount(Decimal(cost["remainder"]))} €)'
            for cost in costs[:3])
        more = f' und {len(costs) - 3} weitere' if len(costs) > 3 else ''
        parts.append(
            f'Für {named}{more} liegt keine Zahlung vor. Bitte ordnen Sie einen ausgehenden Bankumsatz zu oder erklären '
            f'Sie die Zahlung mit Datum und Gemeinschaftskonto, oder dass sie im Jahr nicht gezahlt wurde.')
    return HTTPException(422, {
        'code': 'financial_inputs_incomplete', 'message': ' '.join(parts), 'blockers': blockers})


@dataclass
class ManualOwnerAdvance:
    """A manually-captured actually-paid advance of one owner (nachrichtlich)."""

    owner_profile_id: uuid.UUID
    paid_total: Decimal


@dataclass
class CostPaymentDeclaration:
    """The manager's declaration of when a cost without a bank line was paid (#903).

    It covers the whole remainder of the cost that no assigned bank line evidences: `paid_on` and the
    community account `bank_account_id` it was paid from, or neither for „im Jahr nicht gezahlt“.
    """

    cost_entry_id: uuid.UUID
    paid_on: date | None = None
    bank_account_id: uuid.UUID | None = None


@dataclass
class WegComputeExtras:
    """Structured extra inputs for one WEG compute (m4 section 2.4 / 3.3)."""

    reserve_opening_balance: Decimal | None = None
    reserve_withdrawals_total: Decimal | None = None
    paid_advances: list[ManualOwnerAdvance] | None = None
    reserve_override_reason: str = ""
    # Declared payments of costs that no bank line evidences (#903): part of the attested coverage.
    cost_payments: list[CostPaymentDeclaration] = field(default_factory=list)


@dataclass
class BankBalanceEntry:
    bank_account_id: uuid.UUID
    label: str
    account_type: str
    balance: Decimal


@dataclass
class AssetItemEntry:
    label: str
    amount: Decimal


@dataclass
class AssetReportInputs:
    """Report inputs, with optional reasoned reserve target overrides."""

    reserve_opening_balance: Decimal | None = None
    reserve_withdrawals_total: Decimal | None = None
    reserve_contributions_total: Decimal | None = None
    reserve_override_reason: str = ""
    bank_balances: list[BankBalanceEntry] | None = None
    receivables: list[AssetItemEntry] | None = None
    payables: list[AssetItemEntry] | None = None


class WegSettlementService:
    def __init__(self, session: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID):
        self._session = session
        self._org_id = org_id
        self._user_id = user_id
        self._runs = SettlementRunRepository(session, org_id)
        self._lines = SettlementLineRepository(session, org_id)
        self._plans = EconomicPlanRepository(session, org_id)
        self._audit = AuditRepository(session, org_id)

    async def delete_restriction(self, run_id: uuid.UUID) -> dict[str, str] | None:
        code = await self._runs.weg_delete_reason(run_id)
        if code == 'NOT_FOUND':
            raise HTTPException(404, 'Abrechnung oder Vermögensbericht nicht gefunden.')
        if code is None:
            return None
        message = DELETE_MESSAGES[code]
        if code == 'SETTLEMENT_DELETE_HAS_LEDGER' and await self._runs.corrected_run(run_id) is not None:
            message = correction_draft_ledger_message(
                await ReserveLedgerService(self._session, self._org_id, self._user_id).correction_entries(run_id))
        return {'code': code, 'message': message}

    async def delete_draft(self, run_id: uuid.UUID, *, asset_report=False) -> None:
        """Delete a WEG draft for good; nothing but one audit event remains.

        The rule is the database function behind `delete_restriction`, which the delete trigger asks as well. The draft of a
        correction (#1116) goes with its working data and the finalized statement it corrects stands again: the trigger removes
        the confirmation, the receipts and the assignment and clears the pointer of that statement (revision 0225), the
        computed lines go here first (the line guard cannot read the run from inside the trigger).
        """
        scope = FinancialScopeService(self._session, self._org_id, self._user_id)
        await scope.lock_inputs()
        run = await self._runs.get_by_id_for_update(run_id)
        if run is None or run.run_type not in ('WEG_JAHRESABRECHNUNG', 'VERMOEGENSBERICHT') or (
            asset_report and run.run_type != 'VERMOEGENSBERICHT'
        ):
            raise HTTPException(404, 'Abrechnung oder Vermögensbericht nicht gefunden.')
        await scope.enter(run, capability=ScopeCapability.PREPARE)
        restriction = await self.delete_restriction(run_id)
        if restriction is not None:
            raise HTTPException(409, restriction)
        details = {'run_type': run.run_type, 'property_id': str(run.property_id),
                   'period_start': run.period_start.isoformat(), 'period_end': run.period_end.isoformat()}
        corrected = await self._runs.corrected_run(run_id)
        if corrected is not None:
            # Taking a correction back asks for what making it asked for.
            await scope.enter(corrected, capability=ScopeCapability.APPROVE)
            details['corrected_run_id'] = str(corrected.id)
        await self._lines.delete_for_run(run.id)
        await self._runs.delete(run)
        await self._audit.create(AuditEvent(actor_user_id=self._user_id, entity_type='settlement_run',
            entity_id=run_id, action='settlement.draft.deleted', payload_diff=details))

    async def _plan_transition_run(self, run_id):
        scope = FinancialScopeService(self._session, self._org_id, self._user_id)
        await scope.lock_inputs()
        run = await self._runs.get_by_id_for_update(run_id)
        if run is None or run.run_type != 'WEG_JAHRESABRECHNUNG':
            raise HTTPException(404, 'WEG-Abrechnung nicht gefunden.')
        scope_id = await scope.enter(run, capability=ScopeCapability.PREPARE, computation=True)
        if run.status != 'draft' or run.superseded_by_id is not None:
            raise HTTPException(409, 'Einen Nachfolge-Wirtschaftsplan können Sie nur für einen aktuellen Entwurf auswählen.')
        return run, scope, scope_id

    async def _current_plan_successor(self, run, scope, scope_id, original_id):
        """Every frozen hop retains the original obligation context and access."""
        context_fields = ('property_id', 'management_mandate_id', 'period_start',
                          'period_end', 'plan_year', 'monthly_due_day')
        original_context = None
        seen = set()
        target = original_id
        while target is not None and target not in seen and len(seen) < 100:
            seen.add(target)
            plan = await self._plans.get_by_id(target)
            if plan is None:
                raise HTTPException(404, 'Der Wirtschaftsplan und seine Nachfolge-Wirtschaftspläne sind nicht '
                                         'vollständig zugänglich.')
            plan_scope = await scope.enter(plan, computation=True)
            if plan_scope != scope_id:
                raise HTTPException(409, 'Der verknüpfte Wirtschaftsplan und jeder Nachfolge-Wirtschaftsplan müssen zum '
                                         'Abrechnungskreis der Abrechnung gehören.')
            context = tuple(getattr(plan, field) for field in context_fields)
            if (plan.status != 'finalized' or plan.property_id != run.property_id
                    or plan.management_mandate_id != run.management_mandate_id
                    or plan.period_start != run.period_start or plan.period_end != run.period_end
                    or original_context is not None and context != original_context):
                raise HTTPException(409, 'Der verknüpfte Wirtschaftsplan und jeder Nachfolge-Wirtschaftsplan müssen finalisiert sein, in Objekt, '
                                         'Mandat und Zeitraum zur Abrechnung passen und in Wirtschaftsjahr und Fälligkeitstag '
                                         'übereinstimmen.')
            original_context = context
            if plan.superseded_by_id is None:
                return plan
            target = plan.superseded_by_id
        raise HTTPException(409, 'Die Kette der Nachfolge-Wirtschaftspläne lässt sich nicht bis zum aktuellen Wirtschaftsplan verfolgen.')

    async def plan_successor_preview(self, run_id):
        run, scope, scope_id = await self._plan_transition_run(run_id)
        plan = await self._current_plan_successor(run, scope, scope_id, run.economic_plan_id)
        return {'run_id': run.id, 'current_plan_id': run.economic_plan_id,
                'successor_id': plan.id if plan.id != run.economic_plan_id else None,
                'plan_year': plan.plan_year, 'period_start': plan.period_start,
                'period_end': plan.period_end, 'monthly_due_day': plan.monthly_due_day}

    async def select_plan_successor(self, run_id, expected_plan_id, successor_id, reason):
        run, scope, scope_id = await self._plan_transition_run(run_id)
        if run.economic_plan_id not in (expected_plan_id, successor_id):
            raise HTTPException(409, 'Der verknüpfte Wirtschaftsplan wurde inzwischen geändert. '
                                     'Bitte prüfen Sie den aktuellen Nachfolge-Wirtschaftsplan.')
        plan = await self._current_plan_successor(run, scope, scope_id, expected_plan_id)
        if plan.id != successor_id or expected_plan_id == successor_id:
            raise HTTPException(409, 'Bitte wählen Sie den geprüften aktuellen Nachfolge-Wirtschaftsplan.')
        if run.economic_plan_id == successor_id:
            # A lost reply must not erase a computation performed after selection.
            return run
        run.economic_plan_id = successor_id
        await self._lines.delete_for_run(run.id)
        run.snapshot_payload = None
        run.snapshot_sha256 = None
        run.total_cost = None
        run.balance = None
        await self._runs.update(run)
        await self._audit.create(AuditEvent(actor_user_id=self._user_id,
            entity_type='settlement_run', entity_id=run.id,
            action='settlement.plan_successor_selected', payload_diff={
                'previous_plan_id': str(expected_plan_id), 'economic_plan_id': str(successor_id),
                'reason': reason}))
        return run

    # ==================================================================
    # WEG-Jahresabrechnung
    # ==================================================================
    async def create_weg_draft(
        self,
        property_id: uuid.UUID,
        economic_plan_id: uuid.UUID,
        period_start: date,
        period_end: date,
        management_mandate_id: uuid.UUID | None = None,
        accounting_scope_id: uuid.UUID | None = None,
    ) -> SettlementRun:
        """Create a draft objektweite WEG_JAHRESABRECHNUNG run (E4-4).

        [F4-1] economic_plan_id is required (the Soll source). Validates the plan
        exists and belongs to the same property.
        """
        plan = await self._plans.get_by_id(economic_plan_id)
        if plan is None:
            raise HTTPException(status_code=404, detail="Wirtschaftsplan nicht gefunden.")
        await FinancialScopeService(self._session, self._org_id, self._user_id).enter(plan, capability=ScopeCapability.PREPARE)
        if plan.property_id != property_id:
            raise HTTPException(
                status_code=422,
                detail="Der Wirtschaftsplan gehört zu einem anderen Objekt. Bitte wählen Sie einen Wirtschaftsplan dieses Objekts.",
            )

        run = SettlementRun(
            organization_id=self._org_id,
            property_id=property_id,
            management_mandate_id=management_mandate_id,
            run_type="WEG_JAHRESABRECHNUNG",
            period_start=period_start,
            period_end=period_end,
            # objektweit: unit/lease/tenant NULL (E4-4).
            unit_id=None,
            lease_agreement_id=None,
            tenant_profile_id=None,
            economic_plan_id=economic_plan_id,
            advance_payments_source="MANUAL",
            status="draft",
            engine_version=ENGINE_VERSION,
        )
        sphere = await FinancialScopeService(self._session, self._org_id, self._user_id).prepare_new(run, accounting_scope_id)
        await ReserveLedgerService(self._session, self._org_id, self._user_id).require_period_creation(
            run, sphere.id if sphere is not None else None)
        try:
            validate_settlement_period(period_start, period_end)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if await self._runs.has_conflicting_period(run, sphere.id if sphere is not None else None):
            raise SettlementPeriodConflict(WEG_PERIOD_CONFLICT)
        run = await self._runs.create(run)
        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id, entity_type="settlement_run",
                entity_id=run.id, action="settlement.weg.created",
                payload_diff={"economic_plan_id": str(economic_plan_id),
                              "period": f"{period_start} - {period_end}"},
            )
        )
        return run

    async def compute_weg(
        self, run_id: uuid.UUID, extras: WegComputeExtras | None = None
    ) -> tuple[SettlementRun, WegResult]:
        run = await self._get_weg_draft_or_404(run_id)
        computation_basis = await begin_computation(self._session, self._org_id, run, 'compute')
        extras = extras or WegComputeExtras()
        coverage = await FinancialInputPolicy(self._session, self._org_id, self._user_id).require(run, "settlement", extras)
        inp, result = await self._compute_weg_engine(run, extras)

        await self._lines.delete_for_run(run.id)
        await self._write_weg_lines(run, result, inp.reserve_ledger)

        run.engine_version = ENGINE_VERSION
        run.snapshot_payload = {**build_weg_snapshot_payload(inp, result), "financial_input_coverage": coverage}
        # objektweit totals: total_cost = Σ Ist (excl. reserve); balance = Σ Spitze.
        run.total_cost = result.cost_total
        run.balance = result.abrechnungsspitze_total
        await self._runs.update(run)

        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id, entity_type="settlement_run",
                entity_id=run.id, action="settlement.weg.computed",
                payload_diff={"cost_total": str(result.cost_total),
                              "abrechnungsspitze_total": str(result.abrechnungsspitze_total)},
            )
        )
        await record_computation(self._session, self._org_id, self._user_id, run, 'compute', computation_basis)
        return run, result

    async def finalize_weg(
        self, run_id: uuid.UUID, extras: WegComputeExtras | None = None
    ) -> SettlementRun:
        run = await self._get_weg_draft_or_404(run_id)
        scope_id = await FinancialScopeService(self._session, self._org_id, self._user_id).enter(run)
        await self._require_reserve_source_settled(run)
        computation_basis = await begin_computation(self._session, self._org_id, run, 'finalize')
        if await self._runs.has_conflicting_period(run, scope_id):
            raise SettlementPeriodConflict(WEG_PERIOD_CONFLICT)
        extras = extras or WegComputeExtras()
        coverage = await FinancialInputPolicy(self._session, self._org_id, self._user_id).require(run, "settlement", extras)
        inp, result = await self._compute_weg_engine(run, extras)

        payload = build_weg_snapshot_payload(inp, result)
        payload["financial_input_coverage"] = coverage
        # Eigentümer-Anzeige-Namen einfrieren (ADR-0012), vor dem Hash -- s.
        # settlement_service.finalize. Noch OLD.status='draft', Schreiben erlaubt.
        payload[DISPLAY_NAMES_KEY] = freeze_block(
            await resolve_weg_values(self._session, self._org_id, run)
        )
        sha = sha256_hex(canonical_json(payload))

        await self._lines.delete_for_run(run.id)
        await self._write_weg_lines(run, result, inp.reserve_ledger)

        now = datetime.now(timezone.utc)
        run.engine_version = ENGINE_VERSION
        run.snapshot_payload = payload
        run.snapshot_sha256 = sha
        run.total_cost = result.cost_total
        run.balance = result.abrechnungsspitze_total
        run.status = "finalized"
        run.finalized_at = now
        run.finalized_by = self._user_id
        await self._runs.update(run)

        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id, entity_type="settlement_run",
                entity_id=run.id, action="settlement.weg.finalized",
                payload_diff={"snapshot_sha256": sha,
                              "abrechnungsspitze_total": str(result.abrechnungsspitze_total)},
            )
        )
        await record_computation(self._session, self._org_id, self._user_id, run, 'finalize', computation_basis)
        return run

    # ==================================================================
    # Vermoegensbericht
    # ==================================================================
    async def create_asset_report_draft(
        self,
        property_id: uuid.UUID,
        period_start: date,
        period_end: date,
        management_mandate_id: uuid.UUID | None = None,
        accounting_scope_id: uuid.UUID | None = None,
    ) -> SettlementRun:
        run = SettlementRun(
            organization_id=self._org_id,
            property_id=property_id,
            management_mandate_id=management_mandate_id,
            run_type="VERMOEGENSBERICHT",
            period_start=period_start,
            period_end=period_end,
            advance_payments_source="MANUAL",
            status="draft",
            engine_version=ENGINE_VERSION,
        )
        sphere = await FinancialScopeService(self._session, self._org_id, self._user_id).prepare_new(run, accounting_scope_id)
        if period_end < period_start:
            raise HTTPException(422, {"code": "asset_report_period_reversed", "field": "period_end",
                                      "message": "„Stichtag (bis)“ darf nicht vor „Zeitraum von“ liegen."})
        await ReserveLedgerService(self._session, self._org_id, self._user_id).require_period_creation(
            run, sphere.id if sphere is not None else None)
        run = await self._runs.create(run)
        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id, entity_type="settlement_run",
                entity_id=run.id, action="asset_report.created",
                payload_diff={"period": f"{period_start} - {period_end}"},
            )
        )
        return run

    async def compute_asset_report(
        self, run_id: uuid.UUID, inputs: AssetReportInputs
    ) -> tuple[SettlementRun, AssetReportResult]:
        run = await self._get_report_draft_or_404(run_id)
        await self._resolve_report_bank_accounts(inputs)
        computation_basis = await begin_computation(self._session, self._org_id, run, 'compute')
        coverage = await FinancialInputPolicy(self._session, self._org_id, self._user_id).require(run, "settlement", inputs)
        inp, result = await self._compute_report_engine(run, inputs)

        await self._lines.delete_for_run(run.id)
        self._write_report_lines(run, result)

        run.engine_version = ENGINE_VERSION
        run.snapshot_payload = {**build_asset_report_payload(inp, result), "financial_input_coverage": coverage,
            "addressees": await document_addressees(self._session, self._org_id, run.property_id, run.period_end)}
        await self._runs.update(run)
        await self._session.flush()
        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id, entity_type="settlement_run",
                entity_id=run.id, action="asset_report.computed",
                payload_diff={"reserve_closing": str(result.reserve.closing_balance)},
            )
        )
        await record_computation(self._session, self._org_id, self._user_id, run, 'compute', computation_basis)
        return run, result

    async def finalize_asset_report(
        self, run_id: uuid.UUID, inputs: AssetReportInputs
    ) -> SettlementRun:
        run = await self._get_report_draft_or_404(run_id)
        await self._require_reserve_source_settled(run)
        await self._resolve_report_bank_accounts(inputs)
        computation_basis = await begin_computation(self._session, self._org_id, run, 'finalize')
        coverage = await FinancialInputPolicy(self._session, self._org_id, self._user_id).require(run, "settlement", inputs)
        inp, result = await self._compute_report_engine(run, inputs)
        # A plan change can move the displayed opening without changing the coverage source revision (#466).
        if inputs.reserve_opening_balance is not None and money(inputs.reserve_opening_balance) != inp.reserve.opening_balance:
            incomplete("coverage_stale", coverage["component"])

        payload = build_asset_report_payload(inp, result)
        payload["addressees"] = await document_addressees(self._session, self._org_id, run.property_id, run.period_end)
        payload["financial_input_coverage"] = coverage
        # Freeze display data and dated recipients before the integrity hash.
        payload[DISPLAY_NAMES_KEY] = freeze_block(
            await resolve_vermoegensbericht_values(self._session, self._org_id, run)
        )
        sha = sha256_hex(canonical_json(payload))

        await self._lines.delete_for_run(run.id)
        self._write_report_lines(run, result)

        now = datetime.now(timezone.utc)
        run.engine_version = ENGINE_VERSION
        run.snapshot_payload = payload
        run.snapshot_sha256 = sha
        run.status = "finalized"
        run.finalized_at = now
        run.finalized_by = self._user_id
        await self._runs.update(run)
        await self._session.flush()

        await self._audit.create(
            AuditEvent(
                actor_user_id=self._user_id, entity_type="settlement_run",
                entity_id=run.id, action="asset_report.finalized",
                payload_diff={"snapshot_sha256": sha,
                              "reserve_closing": str(result.reserve.closing_balance)},
            )
        )
        await record_computation(self._session, self._org_id, self._user_id, run, 'finalize', computation_basis)
        return run

    # ------------------------------------------------------------------
    # internals -- WEG
    # ------------------------------------------------------------------
    async def _require_reserve_source_settled(self, run: SettlementRun) -> None:
        """Refuse to finalize `run` while the statement its reserve is taken from has a correction draft (issues #1117 and #1139;
        owner decisions on #916 and #1139).

        That statement is the year before, whose closing balance the reserve of `run` starts with, or, for a Vermögensbericht, the
        Jahresabrechnung of its own period whose ledger it copies (`ReserveLedgerService.source_correction_draft`, one function for
        both): a statement that stands while its correction is a draft would give `run` an opening balance, carried-over payments
        or a reserve that the correction changes once it is finalized. Called under the financial-inputs lock that the creation of
        a correction takes too. It reads and writes nothing else; calculating is not refused.
        """
        found = await ReserveLedgerService(self._session, self._org_id, self._user_id).source_correction_draft(run)
        if found is None:
            return
        source = found.statement
        period = f'{source.period_start:%d.%m.%Y} bis {source.period_end:%d.%m.%Y}'
        earlier = f'des Vermögensberichts {period}' if source.run_type == 'VERMOEGENSBERICHT' else f'der Abrechnung {period}'
        this, calculate = (('Dieser Vermögensbericht', 'diesen Vermögensbericht') if run.run_type == 'VERMOEGENSBERICHT'
                           else ('Diese Abrechnung', 'diese Abrechnung'))
        # The period of a statement that is copied is the run's own; the year before names `previous_period_*`, which would be wrong there.
        code, fields = (('weg_period_correction_draft', ('period_start', 'period_end')) if found.copied
                        else ('weg_previous_year_correction_draft', ('previous_period_start', 'previous_period_end')))
        raise HTTPException(409, {
            'code': code,
            **dict(zip(fields, (source.period_start.isoformat(), source.period_end.isoformat()))),
            'correction_draft_id': str(found.draft_id),
            'message': (f'{this} kann erst finalisiert werden, wenn der Korrekturentwurf {earlier} finalisiert oder gelöscht ist. '
                        f'Berechnen können Sie {calculate} schon jetzt.')})

    async def _get_weg_draft_or_404(self, run_id: uuid.UUID) -> SettlementRun:
        scope = FinancialScopeService(self._session, self._org_id, self._user_id)
        run = await self._runs.get_by_id(run_id)
        if run is None:
            raise HTTPException(404, "Entwurf nicht gefunden.")
        await scope.enter(run)
        await scope.lock_inputs()
        run = await self._runs.get_by_id_for_update(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Abrechnung nicht gefunden.")
        if run.run_type != "WEG_JAHRESABRECHNUNG":
            raise HTTPException(status_code=422, detail="Dieser Vorgang ist keine WEG-Jahresabrechnung.")
        if run.status != "draft":
            raise HTTPException(
                status_code=409,
                detail="Nur Entwürfe können berechnet oder finalisiert werden. Bitte laden Sie die Seite neu.",
            )
        return run

    async def _get_report_draft_or_404(self, run_id: uuid.UUID) -> SettlementRun:
        scope = FinancialScopeService(self._session, self._org_id, self._user_id)
        run = await self._runs.get_by_id(run_id)
        if run is None:
            raise HTTPException(404, "Entwurf nicht gefunden.")
        await scope.enter(run)
        await scope.lock_inputs()
        run = await self._runs.get_by_id_for_update(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Abrechnung nicht gefunden.")
        if run.run_type != "VERMOEGENSBERICHT":
            raise HTTPException(status_code=422, detail="Dieser Vorgang ist kein Vermögensbericht.")
        if run.status != "draft":
            raise HTTPException(
                status_code=409,
                detail="Nur Entwürfe können berechnet oder finalisiert werden. Bitte laden Sie die Seite neu.",
            )
        return run

    async def _compute_weg_engine(
        self, run: SettlementRun, extras: WegComputeExtras
    ) -> tuple[WegSettlementInput, WegResult]:
        inp = await self._load_weg_input(run, extras)
        try:
            result = compute_weg_jahresabrechnung(inp)
        except WegShareSumError as exc:
            raise HTTPException(status_code=422, detail=_share_sum_refusal(exc)) from exc
        except WegLevyOwnerError as exc:
            raise HTTPException(status_code=422, detail=_levy_owner_refusal(exc)) from exc
        except WegCostCapError as exc:
            raise HTTPException(status_code=422, detail=_cost_cap_refusal(exc)) from exc
        except WegSoleOwnerShareError as exc:
            raise HTTPException(
                status_code=422, detail=_sole_owner_share_refusal(exc, await self._owner_name(run, exc.owner_profile_id))
            ) from exc
        except WegOwnerOverlapError as exc:
            raise HTTPException(
                status_code=422, detail=_owner_overlap_refusal(exc, await self._owner_name(run, exc.owner_profile_id))
            ) from exc
        except (WegValidationError, DistributionError, PeriodOverlapError) as exc:
            raise HTTPException(status_code=422, detail=_engine_refusal(exc, inp))
        return inp, result

    async def _owner_name(self, run: SettlementRun, owner_id: uuid.UUID) -> str:
        """The name of an owner of the statement's property for a refusal, 'der Eigentümer' when it has none."""
        for owner, person in await self._runs.owner_profiles_for_property(run.property_id):
            if owner.id == owner_id and person is not None:
                return ' '.join(part for part in (person.first_name, person.last_name) if part) or 'der Eigentümer'
        return 'der Eigentümer'

    def _plan_reserve_per_owner(self, rows: list[dict]) -> tuple[OwnerAdvanceInput, ...]:
        """Sum canonical reserve plan rows without another owner distribution (#401).

        An owner whose planned reserve is 0.00 has no entry, as an owner whose dated Soll is 0.00
        has none in the plan advances (#449): the ledger plans 0.00 rows for every owner of a plan
        without reserve, and the engine input, the frozen payload and the plan advances agree.
        """
        return tuple(OwnerAdvanceInput(owner_profile_id=uuid.UUID(oid), plan_advance_total=amount)
                     for oid, amount in sorted(planned_reserve_per_owner(rows).items())
                     if amount != Decimal('0.00'))

    def _plan_units(self, shares: dict, rows: list[dict]) -> tuple[UnitPlanInput, ...]:
        """The Soll per unit the Abrechnungsspitze subtracts (#899).

        The Hausgeld Soll of a unit is its planned amount, the sum of what its owners owe whoever owed
        which installment (`planned_soll_per_unit`); the planned reserve is the sum of the unit's
        canonical PLANNED rows, whoever owns it. A unit without either has no entry, as an owner
        without Soll has none in the plan advances.
        """
        advances = planned_soll_per_unit(shares)
        reserves = {uuid.UUID(unit): amount for unit, amount in planned_reserve_per_unit(rows).items()}
        return tuple(
            UnitPlanInput(unit_id=unit, plan_advance_total=advances.get(unit, Decimal('0.00')),
                          plan_reserve_total=reserves.get(unit, Decimal('0.00')))
            for unit in sorted(set(advances) | {u for u, amount in reserves.items() if amount != Decimal('0.00')}, key=str))

    async def reject_paid_amount(self, run_id: uuid.UUID, owner_id: uuid.UUID, *, missing: bool, capability=ScopeCapability.PREPARE) -> NoReturn:
        """Resolve an input error only within the authorized draft and owner roster."""
        run = await self._get_weg_draft_or_404(run_id)
        await FinancialScopeService(self._session, self._org_id, self._user_id).enter(
            run, capability=capability, computation=True)
        owners = await CoverageDeclarationRepository(self._session, self._org_id).owner_ids(run)
        if str(owner_id) not in owners:
            raise HTTPException(404, 'Eigentümer der Abrechnung nicht gefunden.')
        name = 'den Eigentümer'
        for owner, person in await self._runs.owner_profiles_for_property(run.property_id):
            if owner.id == owner_id and person is not None:
                name = ' '.join(part for part in (person.first_name, person.last_name) if part) or name
                break
        detail = {
            'code': 'financial_inputs_incomplete' if missing else 'invalid_decimal',
            'field': 'paid_total', 'owner_profile_id': str(owner_id),
            'message': (f'Bitte geben Sie das tatsächlich gezahlte Hausgeld für {name} an, auch bei 0,00 €.'
                        if missing else f'Bitte geben Sie einen gültigen Hausgeldbetrag für {name} an.'),
        }
        if missing:
            detail['blockers'] = [{'code': 'owner_payment_coverage_missing', 'component': 'paid_advances'}]
        raise HTTPException(422, detail)

    async def _previous_assigned_month_statement(
        self, property_id: uuid.UUID, scope_id: uuid.UUID | None, start: date,
    ) -> PreviousStatement | None:
        """The statement that closes the day before `start` if it counted owner payments by their assigned month (#907).

        It gives the payload its `payment_transition` and the record its `rounding` cent and its payers. A statement counted
        by value date (engine m4.12.0 and later) or no statement at all leaves the period as it is; one before m4.4.0
        (its paid Hausgeld could be typed in) is no transition either: what it credited is read by the placement only where
        a movement needs it, and refused then (`weg_previous_year_payments_unknown`).
        """
        previous = await WegPaymentYearRepository(self._session, self._org_id).previous_statement(property_id, scope_id, start)
        return previous if previous is not None and previous.by_assigned_month else None

    async def derive_paid_advances(
        self, economic_plan_id: uuid.UUID, period_year: int,
        period_start: date | None = None, period_end: date | None = None, *, record: PaymentRecord | None = None,
        run_id: uuid.UUID | None = None,
    ) -> list["ManualOwnerAdvance"]:
        """Read net booked Hausgeld by assigned owner, object and period (value date, since m4.12.0, #904).

        The paid figure of each owner is the sum of the `paid` parts of the payment record of the statement
        (`app.engine.payment_record`, #1062): nothing here derives which payments count. The calculation passes the record
        it freezes (`record`), so that the figures and the frozen record cannot differ; the route reads it afresh for the
        draft it names (`run_id`, whose chain the placement needs).

        Reuse the existing advance request shape for the coverage workflow and
        the engine. Plan owners and owners active within the period both belong
        to the roster, including a successor with no OWNER_ADVANCE plan line.
        These payments affect only account_balance/payment_amount; the Spitze
        remains the unit's costs plus planned reserve Soll minus its plan advance (#899).
        """
        plan = await self._plans.get_by_id(economic_plan_id)
        if plan is None:
            raise HTTPException(404, "Wirtschaftsplan nicht gefunden.")
        scope_id = await FinancialScopeService(self._session, self._org_id, self._user_id).enter(plan, computation=True)
        start = period_start if period_start is not None else plan.period_start
        end = period_end if period_end is not None else plan.period_end
        if not start.year <= period_year <= end.year:
            raise HTTPException(422, "Das Bezugsjahr muss im Abrechnungszeitraum liegen.")
        subject = SimpleNamespace(property_id=plan.property_id, period_start=start, period_end=end,
                                  economic_plan_id=plan.id, run_type='WEG_JAHRESABRECHNUNG', scope_id=scope_id,
                                  run_id=run_id, id=run_id, management_mandate_id=plan.management_mandate_id)
        previous = await self._previous_assigned_month_statement(plan.property_id, scope_id, start)
        coverage = CoverageDeclarationRepository(self._session, self._org_id)
        owner_ids = await coverage.owner_ids(subject)
        # The payments of the roster are read under the financial-inputs lock this check takes, as they always were.
        await PaymentRepository(self._session, self._org_id).require_owners_computation_context(
            uuid.UUID(owner_id) for owner_id in owner_ids)
        if record is None:
            # Decision 1(b) caps reserve coverage with the same dated Soll the settlement shows.
            reserves = ReserveLedgerService(self._session, self._org_id, self._user_id)
            service = reserves.record_service()
            lam, blocks = await reserves.record_amounts(
                service, subject, scope_id, plan)
            shares = await service.owner_plan_charge_totals(plan, start, end)
            record = await WegPaymentYearRepository(self._session, self._org_id).payment_record(
                plan.property_id, start, end, engine=ENGINE_VERSION, blocks=blocks, lam=lam,
                previous=previous, unit_owners=await coverage.unit_owners(subject),
                plan_soll=dated_plan_soll(shares), scope_id=scope_id, mandate_id=plan.management_mandate_id, run_id=run_id)
        paid = record.paid_by_owner()
        return [ManualOwnerAdvance(owner_profile_id=uuid.UUID(owner_id),
                                   paid_total=paid.get(uuid.UUID(owner_id), Decimal('0.00')))
                for owner_id in sorted(owner_ids, key=str)]

    async def block_owners(self, run, scope_id, holdings, numbers, blocks):
        """Use current groups only at their actual start, otherwise read the frozen decision."""
        owners = {}
        for b in blocks:
            rows = holdings[b.unit_id]
            if block_of(rows, b.unit_id, b.since) == b:
                owners[b] = tuple(sorted(holders_on(rows, b.since)))
        missing = blocks - owners.keys()
        if missing:
            owners.update(await WegPaymentYearRepository(self._session, self._org_id).frozen_block_owners(
                run.property_id, scope_id, run.management_mandate_id, missing))
            for b in sorted(missing):
                if not owners.get(b):
                    raise HTTPException(422, {'code': 'weg_unit_owners_unknown', 'message':
                        f'Für Einheit {numbers[b.unit_id]} sind die Eigentümer am {b.since:%d.%m.%Y} nicht bekannt.'})
        return owners

    async def _load_weg_input(
        self, run: SettlementRun, extras: WegComputeExtras
    ) -> WegSettlementInput:
        from app.repositories.property_repo import PropertyRepository

        if run.economic_plan_id is None:
            # [F4-1] M4: a WEG run requires a linked plan (the Soll source).
            raise HTTPException(
                status_code=422,
                detail="Für die WEG-Jahresabrechnung ist ein Wirtschaftsplan erforderlich.",
            )

        prop_repo = PropertyRepository(self._session, self._org_id)
        prop = await prop_repo.get_by_id(run.property_id)
        if prop is None:
            raise HTTPException(status_code=404, detail="Objekt nicht gefunden.")

        units = await self._runs.units_for_property(run.property_id)
        ownership = await self._runs.ownership_for_property(run.property_id)
        position_inputs = await self._cost_positions(run, extras)

        unit_inputs = tuple(
            UnitInput(
                id=u.id, number=u.number, usage_type=u.usage_type,
                area=u.area, heated_area=u.heated_area, mea=u.mea,
            )
            for u in units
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

        plan = await self._plans.get_by_id(run.economic_plan_id)
        if plan is None:
            raise HTTPException(404, "Wirtschaftsplan nicht gefunden.")
        reserves = ReserveLedgerService(self._session, self._org_id, self._user_id)
        # The reserve ledger is computed from the payment record (#1120): one record, which the ledger, the paid Hausgeld, the
        # levy figures and the frozen snapshot all read (#1062).
        ledger, record = await reserves.read_with_record(run)
        if not ledger['frozen']:
            await reserves.require_contribution_backing(run)
        if any(row['kind'] == 'UNASSIGNED' for row in ledger['entries']):
            raise HTTPException(422, {'code': 'RESERVE_ASSIGNMENT_REQUIRED', 'message': 'Bitte klären Sie alle Zahlungen ohne Planbezug vor der Berechnung.'})
        if ledger.get('unlinked_payment_ids'):
            raise HTTPException(422, {'code': 'RESERVE_PAYOUT_EVIDENCE_REQUIRED', 'message': 'Bitte verknüpfen Sie alle Rücklagenentnahmen mit Kostenbeleg und Beschluss.'})
        coverage = CoverageDeclarationRepository(self._session, self._org_id)
        expected_owners = await coverage.owner_ids(run)
        # The Soll follows dated ownership: the Hausgeld ledger's month rule
        # (owner_plan_charge_totals) decides who owes which plan month (#402).
        pay_svc = reserves.record_service()
        shares = await pay_svc.owner_plan_charge_totals(plan, run.period_start, run.period_end)
        plan_advances = [
            OwnerAdvanceInput(owner_profile_id=owner_id, plan_advance_total=amount)
            for owner_id, amount in sorted(dated_plan_soll(shares).items(), key=lambda item: str(item[0]))
        ]
        provided_owners = [str(p.owner_profile_id) for p in extras.paid_advances]
        if set(provided_owners) != expected_owners or len(provided_owners) != len(set(provided_owners)):
            incomplete("owner_payment_coverage_missing", "paid_advances")
        scope = await reserves.repo.current_scope(run)
        previous = await self._previous_assigned_month_statement(
            run.property_id, scope.id if scope is not None else None, run.period_start)
        if record is None:      # a frozen ledger: the record is read afresh
            lam, blocks = await reserves.record_amounts(pay_svc, run, scope.id if scope is not None else None, plan)
            record = await WegPaymentYearRepository(self._session, self._org_id).payment_record(
                run.property_id, run.period_start, run.period_end, previous=previous, engine=ENGINE_VERSION, blocks=blocks, lam=lam,
                unit_owners=await coverage.unit_owners(run), plan_soll=dated_plan_soll(shares),
                scope_id=scope.id if scope is not None else None, mandate_id=run.management_mandate_id, run_id=run.id)
        # The payment amount reads booked ledger truth, never a manual declaration.
        booked = await self.derive_paid_advances(
            run.economic_plan_id, run.period_start.year, run.period_start, run.period_end, record=record, run_id=run.id)
        paid = tuple(
            OwnerAdvanceInput(owner_profile_id=p.owner_profile_id, plan_advance_total=p.paid_total)
            for p in booked
        )
        special_levies, levy_paid = await self._levy_inputs(run, reserves, record, expected_owners)
        plan_rows = await reserves.repo.plan_rows(plan)

        inputs = await pay_svc.record_blocks(run.property_id, scope, plan, run.period_start, run.period_end)
        statement_blocks = None
        paid_reserve = {}
        if inputs is None:
            for row in ledger['entries']:
                if row['kind'] == 'CONTRIBUTION' and row.get('owner_profile_id'):
                    oid = uuid.UUID(row['owner_profile_id'])
                    paid_reserve[oid] = paid_reserve.get(oid, Decimal('0.00')) + Decimal(row['amount'])
        else:
            soll = block_soll(inputs.history, inputs.soll)
            reserve_paid = reserve_paid_by_block(ledger['entries'], record.reserve_blocks)
            recorded = frozenset(record.blocks) | frozenset(e.block for e in record.entries)
            needed = set(recorded) | set(soll) | {b for b, amount in reserve_paid.items() if amount}
            numbers = {u.id: u.number for u in units}
            holdings = {u: [] for u in numbers}
            for h in owner_inputs:
                holdings[h.unit_id].append(h)
            for unit, day in [(u, run.period_end) for u in numbers] + [(a.unit_id, a.due_date) for a in special_levies]:
                if block := block_of(holdings[unit], unit, day):
                    needed.add(block)
            owners = await self.block_owners(run, scope.id if scope else None, holdings, numbers, needed)
            statement_blocks = WegBlockInput(
                hausgeld_soll=soll, paid=record.paid_by_block(), levy_paid=record.levy_by_block(),
                reserve_paid=reserve_paid, record_blocks=recorded, owners=owners)

        return WegSettlementInput(
            blocks=statement_blocks,
            period_start=run.period_start,
            period_end=run.period_end,
            property=PropertyInput(id=prop.id, name=prop.name, management_type=prop.management_type),
            units=unit_inputs,
            owner_periods=owner_inputs,
            cost_positions=tuple(position_inputs),
            plan_advances=tuple(plan_advances),
            plan_reserve=self._plan_reserve_per_owner(plan_rows),
            plan_units=self._plan_units(shares, plan_rows),
            previous_period=(previous.period_start, previous.period_end) if previous else None,
            payment_record=record.entries, payment_record_blocks=tuple(record.blocks_payload()),
            reserve=ReserveInput(
                opening_balance=Decimal(ledger['opening_balance']),
                withdrawals_total=Decimal(ledger['withdrawals_total']),
                contributions_total=Decimal(ledger['contributions_total']),
                overrides_total=Decimal(ledger['overrides_total']),
                late_cash_total=Decimal(ledger.get('late_cash_total', '0.00')),
            ),
            paid_advances=paid,
            special_levies=special_levies,
            levy_paid=levy_paid,
            reserve_ledger=ledger,
            reserve_paid_contributions=tuple(OwnerAdvanceInput(owner_profile_id=oid, plan_advance_total=amt)
                                             for oid, amt in paid_reserve.items()),
            economic_plan_id=run.economic_plan_id,
            engine_version=ENGINE_VERSION,
        )

    async def _cost_positions(self, run: SettlementRun, extras: WegComputeExtras) -> list[WegCostPositionInput]:
        """The cost positions of the statement, each by the rule that decides its year (#903, engine m4.15.0).

        A cost belongs to the year in which it was paid: its evidence is the assigned outgoing bank lines
        of the period on the community accounts of the run's scope (amount = minus the bank amount),
        following the cost's correction chain, plus a payment the manager declared for the remainder no
        bank line evidences. Heating and hot water follow their consumption period, and so does a cost
        chain that a finalized statement of an earlier engine charged by its service period. Unknown is
        not zero: an outgoing bank line of the period that is still „Neu“, or a cost invoiced up to the
        period end whose remainder has neither bank line nor declaration, refuses the calculation.
        """
        zero = Decimal('0.00')
        payments = WegCostPaymentRepository(self._session, self._org_id)
        scope = await ReserveLedgerRepository(self._session, self._org_id).current_scope(run)
        scope_id = scope.id if scope is not None else None
        start, end = run.period_start, run.period_end
        accounts = await payments.community_accounts(run.property_id, scope_id)
        current_cost_of = await payments.current_cost_of(run.property_id)
        evidence: dict[uuid.UUID, list] = {}
        for line in await payments.assigned_evidence(list(accounts)):
            cost = current_cost_of(line.cost_entry_id)
            if cost is not None:
                evidence.setdefault(cost, []).append(line)
        frozen = await payments.frozen_charges(run.property_id, scope_id, start, end, current_cost_of)
        entries = await self._runs.weg_cost_entries(run.property_id, start, end, [
            cost for cost, lines in evidence.items() if any(line.value_date <= end for line in lines)])
        declarations = {declaration.cost_entry_id: declaration for declaration in extras.cost_payments}

        positions: list[WegCostPositionInput] = []
        unknown: list[dict] = []
        declarable: set[uuid.UUID] = set()
        for entry, category in entries:
            if category is None:
                raise HTTPException(
                    status_code=422,
                    detail=f"Die Kostenposition vom {entry.invoice_date:%d.%m.%Y} über {_german_amount(entry.gross_amount)} € "
                           f"hat keine Kategorie. Bitte ordnen Sie ihr eine Kategorie zu und berechnen Sie die "
                           f"Abrechnung erneut.",
                )
            if category.reserve_relevant:
                continue  # a reserve contribution stays outside the costs
            charge = frozen.of(entry.id)
            base = dict(
                cost_entry_id=entry.id, category_id=entry.cost_category_id, category_code=category.code,
                label=category.display_label, gross_amount=entry.gross_amount,
                service_period_from=entry.service_period_from, service_period_to=entry.service_period_to,
                # The owner sphere reads owner_distribution_key (m4 section 4.2).
                owner_distribution_key=entry.owner_distribution_key or category.owner_distribution_key_default,
                cost_group=category.cost_group, reserve_relevant=False,
            )
            if category.code in CONSUMPTION_CATEGORY_CODES or charge.legacy:
                if entry.service_period_from <= end and entry.service_period_to >= start:
                    positions.append(WegCostPositionInput(**base))
                continue
            lines = evidence.get(entry.id, [])
            paid, caught_up, evidence_dates, evidence_lines = frozen.evidence(entry.id, lines, start, end)
            remainder = entry.gross_amount - sum((line.amount for line in lines), zero) - charge.declared
            declared_in, declared_on = zero, None
            # Something is open only on the side of the gross amount; a cost already covered above it is not
            # an unknown payment but the cap's to refuse (below, in the engine).
            if remainder * entry.gross_amount > 0:
                declarable.add(entry.id)
                declaration = declarations.get(entry.id)
                if declaration is None:
                    if entry.invoice_date <= end:
                        unknown.append({
                            'cost_entry_id': str(entry.id), 'category_code': category.code, 'label': category.display_label,
                            'document_number': entry.document_number, 'invoice_date': entry.invoice_date.isoformat(),
                            'gross_amount': str(entry.gross_amount), 'remainder': str(abs(remainder))})
                elif declaration.paid_on is not None and start <= declaration.paid_on <= end:
                    declared_in, declared_on = remainder, declaration.paid_on
                    paid += remainder
            if paid + caught_up == 0:
                continue
            positions.append(WegCostPositionInput(
                **base, charge_basis=CHARGE_PAYMENT_YEAR, paid_in_period=paid, declared_in_period=declared_in,
                caught_up=caught_up, declared_date=declared_on,
                evidence_dates=evidence_dates, evidence_lines=evidence_lines,
                charged_before=charge.charged, reserve_deducted_before=charge.reserve_deducted))

        for declaration in extras.cost_payments:
            if declaration.cost_entry_id not in declarable:
                raise HTTPException(422, {
                    'code': 'weg_cost_payment_not_declarable', 'cost_entry_id': str(declaration.cost_entry_id),
                    'message': 'Die Zahlungserklärung gehört zu keiner Kostenposition, deren Zahlung noch offen ist. '
                               'Bitte entfernen Sie die Erklärung und prüfen Sie die Bankzuordnungen.'})
            if declaration.paid_on is not None and declaration.paid_on < start:
                raise HTTPException(422, {
                    'code': 'weg_cost_payment_before_period', 'cost_entry_id': str(declaration.cost_entry_id),
                    'message': f'Die Zahlung kann nicht mit einem Datum vor dem Abrechnungszeitraum erklärt werden: '
                               f'{declaration.paid_on:%d.%m.%Y} liegt vor dem {start:%d.%m.%Y}. Eine früher gezahlte '
                               f'Position gehört in die Abrechnung des Jahres der Zahlung; bitte ordnen Sie einen '
                               f'Bankumsatz zu oder erklären Sie ein Datum im Abrechnungszeitraum.'})
            if declaration.bank_account_id is not None and declaration.bank_account_id not in accounts:
                raise HTTPException(422, {
                    'code': 'weg_cost_payment_account', 'cost_entry_id': str(declaration.cost_entry_id),
                    'message': 'Die Zahlung kann nur von einem Gemeinschaftskonto (Girokonto oder Rücklagenkonto) '
                               'dieses Abrechnungskreises erklärt werden.'})
        debits = await payments.unassigned_debits(list(accounts), start, end)
        if unknown or debits:
            raise _payment_unknown_refusal(unknown, debits)

        funded = await ReserveLedgerRepository(self._session, self._org_id).funded_amounts(
            [position.cost_entry_id for position in positions])
        return [replace(position, reserve_funded_amount=funded.get(position.cost_entry_id, zero))
                for position in positions]

    async def _levy_inputs(
        self, run: SettlementRun, reserves: ReserveLedgerService, record: PaymentRecord, roster: set[str],
    ) -> tuple[tuple[OwnerLevyInput, ...], tuple[OwnerAdvanceInput, ...]]:
        """The special levies falling due in the period and what each owner paid on them (#405).

        A levy is an additional Soll of the owner its frozen allocation names; it counts when its
        due date lies within the settlement period, wherever the cost it financed falls. The
        payments are the `levy` parts of the payment record of the statement (#1062): the owner's net booked
        SONDERZAHLUNG received in the period (value date). A scoped run
        reads the levies only when every levy of its scope is visible to the actor: a hidden levy
        must refuse the calculation, never shrink the Soll.
        """
        scope = await reserves.repo.current_scope(run)
        scope_id = scope.id if scope is not None else None
        if scope_id is not None:
            await FinancialScopeService(self._session, self._org_id, self._user_id).require_report_sources(scope_id)
        allocations = await SpecialLevyService(self._session, self._org_id, self._user_id).property_allocations(
            run.property_id, run.period_start, run.period_end, scope_id)
        levies = tuple(
            OwnerLevyInput(owner_profile_id=allocation.owner_profile_id, special_levy_id=allocation.special_levy_id,
                           unit_id=allocation.unit_id, due_date=due, amount=allocation.amount)
            for allocation, due in allocations)
        owners = sorted(roster | {str(levy.owner_profile_id) for levy in levies})
        await PaymentRepository(self._session, self._org_id).require_owners_computation_context(
            uuid.UUID(owner_id) for owner_id in owners)
        levy_paid = record.levy_by_owner()
        return levies, tuple(
            OwnerAdvanceInput(owner_profile_id=uuid.UUID(owner_id), plan_advance_total=levy_paid[uuid.UUID(owner_id)])
            for owner_id in owners if levy_paid.get(uuid.UUID(owner_id)))

    async def _write_weg_lines(self, run: SettlementRun, result: WegResult, ledger: dict | None = None) -> None:
        sort = 0
        for owner in result.blocks or sorted(result.owners, key=lambda o: str(o.owner_profile_id)):
            blocked = isinstance(owner, BlockResult)
            address = Block(owner.unit_id, owner.since) if blocked else owner.owner_profile_id
            # Per-cost-position lines for this owner.
            for ln in owner.cost_lines:
                self._session.add(self._line(run, address, ln.line_type, ln.label,
                                             ln.amount, sort, cost_category_id=ln.category_id,
                                             cost_category_code=ln.category_code,
                                             distribution_key=ln.distribution_key,
                                             total_amount=ln.total_amount,
                                             base_total=ln.distribution_base_total,
                                             base_share=ln.distribution_base_share,
                                             time_days=ln.time_share_days,
                                             time_total=ln.time_share_total_days,
                                             note=ln.note))
                sort += 1
            # Subtotals (umlagefaehig / nicht / reserve) + cost total + plan + Spitze.
            self._session.add(self._line(run, address, "SUBTOTAL",
                                         "Summe umlagefähige Kosten", owner.subtotal_umlagefaehig,
                                         sort, note="umlagefähig + gemischt")); sort += 1
            self._session.add(self._line(run, address, "SUBTOTAL",
                                         "Summe nicht umlagefähige Kosten",
                                         owner.subtotal_nicht_umlagefaehig, sort,
                                         note="nicht umlagefähig")); sort += 1
            self._session.add(self._line(run, address, "OWNER_COST_TOTAL",
                                         "Summe Ist-Kosten der Einheit" if blocked else "Summe anteilige Kosten (Ist)", owner.owner_cost_total,
                                         sort, note="umlagefähig + nicht umlagefähig (ohne Rücklage)")); sort += 1
            if owner.plan_reserve_soll != 0:
                self._session.add(self._line(run, address, "RESERVE_SOLL",
                                             "Rücklagenzuführung laut Wirtschaftsplan (Soll)",
                                             owner.plan_reserve_soll, sort,
                                             note="Soll-Position laut Wirtschaftsplan")); sort += 1
            self._session.add(self._line(run, address, "PLAN_ADVANCE",
                                         "Soll-Vorschüsse (Wirtschaftsplan)", owner.plan_advance,
                                         sort, note="beschlossenes Soll")); sort += 1
            # The key-date block receives the whole Spitze. Older statements show each owner's share.
            self._session.add(self._line(run, address, "ABRECHNUNGSSPITZE",
                                         "Abrechnungsspitze (Nachschuss/Guthaben)" ,
                                         owner.abrechnungsspitze, sort,
                                         note="Abrechnungsspitze der Einheit am Stichtag: Kosten + Rücklage-Soll - "
                                              "Vorschuss-Soll - Sonderumlage-Soll (WEMoG, vorläufig)" if blocked else
                                              "Anteil an der Abrechnungsspitze der Einheiten am Stichtag: Kosten + Rücklage-Soll - "
                                              "Vorschuss-Soll - Sonderumlage-Soll je Einheit (WEMoG, vorläufig)")); sort += 1
            if owner.subtotal_reserve != Decimal("0.00"):
                self._session.add(self._line(run, address, "RESERVE_CONTRIBUTION",
                                             "Zuführung Erhaltungsrücklage der Einheit" if blocked else "Zuführung Erhaltungsrücklage (Ihr Anteil)",
                                             owner.subtotal_reserve, sort,
                                             note=owner.reserve_notice or "Vermögensbildung (keine Kostenumlage)")); sort += 1
            if owner.paid_advances is not None:
                self._session.add(self._line(run, address, "ADVANCE_PAYMENT",
                                             "(nachrichtlich) geleistete Vorschüsse",
                                             owner.paid_advances, sort,
                                             note="Zahlungsstand, nicht beschlussrelevant")); sort += 1

        # Object-wide reserve development lines (addressee NULL).
        dev = result.reserve
        # The opening is the sum of the standing statements before this one (#1120): where a correction of an earlier year changed
        # it after the year before was finalized, the note names the difference (a line type of its own would need a migration).
        corrections = Decimal((ledger or {}).get('opening_corrections') or '0.00')
        self._session.add(self._line(run, None, "RESERVE_OPENING",
                                     "Erhaltungsrücklage Anfangsbestand", dev.opening_balance, sort,
                                     note=opening_note(corrections))); sort += 1
        if dev.late_cash_total:
            self._session.add(self._line(run, None, 'RESERVE_LATE_CASH', 'Nachträgliche Buchungen zum abgeschlossenen Jahr',
                                         dev.late_cash_total, sort, note='Rücklagenbuch · ursprüngliche Wertstellung')); sort += 1
        if dev.overrides_total:
            self._session.add(self._line(run, None, 'RESERVE_ADJUSTMENT', 'Begründete Rücklagenkorrekturen',
                                         dev.overrides_total, sort, note='Rücklagenbuch')); sort += 1
        self._session.add(self._line(run, None, "RESERVE_CONTRIBUTION",
                                     "Zuführung Erhaltungsrücklage (gesamt)", dev.contributions_total,
                                     sort)); sort += 1
        self._session.add(self._line(run, None, "RESERVE_WITHDRAWAL",
                                     "Entnahme Erhaltungsrücklage", dev.withdrawals_total, sort,
                                     note="Entnahme laut Rücklagenbuch")); sort += 1
        self._session.add(self._line(run, None, "RESERVE_CLOSING",
                                     "Erhaltungsrücklage Endbestand", dev.closing_balance, sort,
                                     note="Anfang + Zuführung − Entnahme ± Korrekturen + nachträgliche Buchungen")); sort += 1
        await self._session.flush()

    def _line(self, run, address, line_type, label, amount, sort_order, *,
              cost_category_id=None, cost_category_code=None, distribution_key=None,
              total_amount=None, base_total=None, base_share=None, time_days=None,
              time_total=None, note=None) -> SettlementLine:
        block = address if isinstance(address, Block) else None
        return SettlementLine(
            organization_id=self._org_id,
            settlement_run_id=run.id,
            line_type=line_type,
            addressee_owner_profile_id=None if block else address,
            addressee_unit_id=block.unit_id if block else None,
            addressee_since=block.since if block else None,
            cost_category_id=cost_category_id,
            cost_category_code=cost_category_code,
            label=label,
            distribution_key=distribution_key,
            total_amount=total_amount,
            distribution_base_total=base_total,
            distribution_base_share=base_share,
            time_share_days=time_days,
            time_share_total_days=time_total,
            amount=amount,
            sort_order=sort_order,
            note=note,
        )

    # ------------------------------------------------------------------
    # internals -- Vermoegensbericht
    # ------------------------------------------------------------------
    async def _resolve_report_bank_accounts(self, inputs: AssetReportInputs) -> None:
        accounts = BankAccountRepository(self._session, self._org_id)
        for balance in inputs.bank_balances or ():
            if await accounts.get_by_id(balance.bank_account_id) is None:
                raise HTTPException(404, "Bankkonto nicht gefunden.")

    async def _compute_report_engine(
        self, run: SettlementRun, inputs: AssetReportInputs
    ) -> tuple[VermoegensberichtInput, AssetReportResult]:
        from app.repositories.property_repo import PropertyRepository  # noqa: F401

        reserves = ReserveLedgerService(self._session, self._org_id, self._user_id)
        ledger = await reserves.read(run)
        if not ledger['frozen']:
            await reserves.require_contribution_backing(run)
        if any(row['kind'] == 'UNASSIGNED' for row in ledger['entries']):
            raise HTTPException(422, {'code': 'RESERVE_ASSIGNMENT_REQUIRED', 'message': 'Bitte klären Sie alle Zahlungen ohne Planbezug vor der Berechnung.'})
        if ledger.get('unlinked_payment_ids'):
            raise HTTPException(422, {'code': 'RESERVE_PAYOUT_EVIDENCE_REQUIRED', 'message': 'Bitte verknüpfen Sie alle Rücklagenentnahmen mit Kostenbeleg und Beschluss.'})
        # Freeze the Soll the reserve ledger was decided with, in the annual run's shape (#402).
        plans = await reserves.repo.plans(run)
        if run.economic_plan_id:
            plans = [p for p in plans if p.id == run.economic_plan_id]
        plan_advances: tuple[OwnerAdvanceInput, ...] = ()
        if len(plans) == 1:
            shares = await reserves.record_service().owner_plan_charge_totals(
                plans[0], run.period_start, run.period_end)
            plan_advances = tuple(
                OwnerAdvanceInput(owner_profile_id=owner_id, plan_advance_total=amount)
                for owner_id, amount in sorted(dated_plan_soll(shares).items(), key=lambda item: str(item[0])))
        inp = VermoegensberichtInput(
            period_start=run.period_start,
            period_end=run.period_end,
            property=PropertyInput(id=run.property_id, name="", management_type=""),
            reserve=ReserveInput(
                opening_balance=Decimal(ledger['opening_balance']),
                withdrawals_total=Decimal(ledger['withdrawals_total']),
                overrides_total=Decimal(ledger['overrides_total']),
                late_cash_total=Decimal(ledger.get('late_cash_total', '0.00')),
            ),
            reserve_contributions_total=Decimal(ledger["contributions_total"]),
            reserve_ledger=ledger,
            plan_advances=plan_advances,
            bank_balances=tuple(
                BankBalanceInput(
                    bank_account_id=b.bank_account_id, label=b.label,
                    account_type=b.account_type, balance=b.balance,
                )
                for b in inputs.bank_balances
            ),
            receivables=tuple(
                AssetItemInput(label=r.label, amount=r.amount) for r in inputs.receivables
            ),
            payables=tuple(
                AssetItemInput(label=p.label, amount=p.amount) for p in inputs.payables
            ),
            engine_version=ENGINE_VERSION,
        )
        try:
            result = build_vermoegensbericht(inp)
        except (WegValidationError, DistributionError) as exc:
            raise HTTPException(status_code=422, detail=f"Vermögensbericht nicht möglich: {exc}")
        return inp, result

    def _write_report_lines(self, run: SettlementRun, result: AssetReportResult) -> None:
        for ln in result.lines:
            self._session.add(
                SettlementLine(
                    organization_id=self._org_id,
                    settlement_run_id=run.id,
                    line_type=ln.line_type,
                    label=ln.label,
                    amount=ln.amount,
                    sort_order=ln.sort_order,
                    note=ln.note,
                )
            )
