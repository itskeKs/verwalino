"""Explicit property/scope source queries for reserve development."""
from collections import defaultdict
import json
from decimal import Decimal, InvalidOperation
from sqlalchemy import select, text, and_, or_, func, bindparam

from app.models.payment import Payment
from app.models.cost_entry import CostEntry
from app.models.resolution import Resolution
from app.models.resolution_register_entry import ResolutionRegisterEntry
from app.models.reserve_ledger_entry import ReserveLedgerEntry
from app.models.economic_plan import EconomicPlan
from app.models.settlement_run import SettlementRun
from app.models.accounting_scope import AccountingScope, AccountingScopeBinding
from app.models.ownership_history import OwnershipHistory
from app.models.unit import Unit
from app.models.owner_profile import OwnerProfile
from app.models.person import Person
from app.repositories.base import TenantRepository
from app.repositories.person_repo import person_name
from app.repositories.unit_repo import unit_number_order
from app.repositories.weg_statement_chain import correction_draft_sql, counting, standing
from app.engine.payment_placement import signed
from app.engine.payment_record import NETTED, RECEIVED
from app.engine.reserve_ledger import hausgeld_instalment_reserve, hausgeld_paid_month, monthly_reserve_entries, override_row


def matches_frozen_override(line, entry, current_amount):
    return line == override_row(entry, current_amount)


def matches_frozen_payment(line, payment, entry, record):
    """Match the cash row and, for an assignment, the underlying payment decision."""
    if (not payment or payment.status != 'booked' or line.get('payment_id') != str(payment.id)
            or line.get('date') != str(payment.value_date)
            or line.get('owner_profile_id') != (str(payment.owner_profile_id) if payment.owner_profile_id else None)):
        return False
    kind = line.get('kind')
    component = line.get('component', kind)
    if kind not in (component, 'LATE_CASH'):
        return False
    if component == 'WITHDRAWAL':
        amount = signed(payment) if kind == 'LATE_CASH' else -signed(payment)
        return ('id' not in line and payment.payment_type == 'RUECKLAGENENTNAHME'
                and line.get('amount') == format(amount, '.2f')
                and line.get('cost_entry_id') == str(payment.reserve_cost_entry_id)
                and line.get('register_entry_id') == str(payment.reserve_register_entry_id)
                and line.get('reason') == (entry.reason if entry else payment.note))
    if (not entry or component != entry.component or entry.component != 'CONTRIBUTION'
            or payment.payment_type != 'HAUSGELD_VORSCHUSS' or entry.payment_id != (payment.reverses_id or payment.id)
            or line.get('id') != str(entry.id) or line.get('bank_account_id') != str(payment.bank_account_id)
            or line.get('amount') != format(-entry.amount if payment.reverses_id else entry.amount, '.2f')
            or line.get('reason') != entry.reason):
        return False
    if any(part.get('movement_id') != str(payment.id) or part.get('type') != payment.payment_type
           or part.get('owner_profile_id') != str(payment.owner_profile_id) for part in record):
        return False
    # Block credits freeze the full signed payment. Cash can be a remainder after
    # an earlier statement, so only use it for an older record of a whole receipt.
    if any('credit' in part for part in record):
        try:
            return sum(Decimal(part['credit']) for part in record) == signed(payment)
        except (InvalidOperation, KeyError, TypeError):
            return False
    return all(part.get('role') not in (RECEIVED, NETTED) or part.get('cash') == format(signed(payment), '.2f')
               for part in record)


class ReserveLedgerRepository(TenantRepository[ReserveLedgerEntry]):
    model = ReserveLedgerEntry

    async def display_entries(self, entries):
        """Enrich this read without changing retained ledger snapshots or amounts.

        Each source query remains subject to its own RLS and organization filter.
        Resolve each source type once rather than once per monthly plan row.
        """
        fields = {}
        for model, reference, display, column in (
            (Payment, 'payment_id', 'payment_note', Payment.note),
            (CostEntry, 'cost_entry_id', 'cost_document_number', CostEntry.document_number),
            (ResolutionRegisterEntry, 'register_entry_id', 'register_sequence_number', ResolutionRegisterEntry.sequence_number),
            (Unit, 'unit_id', 'unit_number', Unit.number),
        ):
            identifiers = {row[reference] for row in entries if row.get(reference)}
            values = await self._session.execute(select(model.id, column).where(
                model.organization_id == self._org_id, model.id.in_(identifiers))) if identifiers else []
            fields[reference] = (display, {str(identifier): value for identifier, value in values})
        owners = {row['owner_profile_id'] for row in entries if row.get('owner_profile_id') not in (None, 'None')}
        people = await self._session.execute(select(OwnerProfile.id, person_name(Person).label)
            .join(Person, (Person.organization_id == OwnerProfile.organization_id) & (Person.id == OwnerProfile.person_id))
            .where(OwnerProfile.organization_id == self._org_id, OwnerProfile.id.in_(owners))) if owners else []
        names = {str(identifier): label for identifier, label in people}
        return [{**row, 'owner_name': names.get(row.get('owner_profile_id')),
                 **{display: values.get(row.get(reference)) for reference, (display, values) in fields.items()
                    if reference != 'unit_id' or row.get(reference)}}
                for row in entries]

    async def require_sources(self, run):
        return await self._session.scalar(text(
            "SELECT property_financial_disclosure_access(:org,:property,'read')"),
            {'org': self._org_id, 'property': run.property_id})

    async def entries(self, run):
        return list((await self._session.scalars(self._base_query().join(SettlementRun,
            (SettlementRun.organization_id == ReserveLedgerEntry.organization_id)
            & (SettlementRun.id == ReserveLedgerEntry.settlement_run_id)).where(
            ReserveLedgerEntry.property_id == run.property_id,
            or_(ReserveLedgerEntry.payment_id.is_not(None), and_(
                SettlementRun.period_start == run.period_start, SettlementRun.period_end == run.period_end)))
            .order_by(ReserveLedgerEntry.entry_date, ReserveLedgerEntry.created_at, ReserveLedgerEntry.id))).all())

    async def payments(self, run, start=None):
        return list((await self._session.scalars(select(Payment).where(
            Payment.organization_id == self._org_id, Payment.property_id == run.property_id,
            Payment.status == 'booked', Payment.cancelled_at.is_(None),
            Payment.payment_type.in_(('HAUSGELD_VORSCHUSS', 'RUECKLAGENANTEIL', 'RUECKLAGENENTNAHME')),
            Payment.value_date.between(start or run.period_start, run.period_end))
            .order_by(Payment.value_date, Payment.created_at, Payment.id))).all())

    async def plans(self, run):
        return list((await self._session.scalars(select(EconomicPlan).where(
            EconomicPlan.organization_id == self._org_id, EconomicPlan.property_id == run.property_id,
            EconomicPlan.status == 'finalized', EconomicPlan.superseded_by_id.is_(None),
            EconomicPlan.period_start == run.period_start, EconomicPlan.period_end == run.period_end)
            .order_by(EconomicPlan.id))).all())

    async def payment_plans(self, payment):
        return list((await self._session.scalars(select(EconomicPlan).where(
            EconomicPlan.organization_id == self._org_id, EconomicPlan.property_id == payment.property_id,
            EconomicPlan.status == 'finalized',
            EconomicPlan.period_start <= payment.value_date, EconomicPlan.period_end >= payment.value_date)
            .order_by(EconomicPlan.superseded_by_id.is_not(None), EconomicPlan.created_at.desc(), EconomicPlan.id))).all())

    async def cash_plans(self, run, start):
        return list((await self._session.scalars(select(EconomicPlan).where(
            EconomicPlan.organization_id == self._org_id, EconomicPlan.property_id == run.property_id,
            EconomicPlan.status == 'finalized',
            EconomicPlan.period_start <= run.period_end, EconomicPlan.period_end >= start)
            .order_by(EconomicPlan.superseded_by_id.is_not(None), EconomicPlan.period_start.desc(), EconomicPlan.id))).all())

    async def owner_units(self, payments):
        """The units each payment is credited to: the unit it names, else those its payer holds on its value date (#1124).

        A payment that names a unit pays that unit alone, whatever else the payer holds (the payer decided it with the
        purpose of the transfer); the others are derived from the payer's ownership at their individual cash value dates.
        """
        if not payments:
            return {}
        ids = [p.id for p in payments]
        stated = await self._session.execute(select(Payment.id, Payment.unit_id).where(
            Payment.organization_id == self._org_id, Payment.id.in_(ids), Payment.unit_id.is_not(None)))
        result = {payment: {str(unit)} for payment, unit in stated}
        rows = await self._session.execute(select(Payment.id, OwnershipHistory.unit_id)
            .join(OwnershipHistory, (OwnershipHistory.organization_id == Payment.organization_id)
                  & (OwnershipHistory.owner_profile_id == Payment.owner_profile_id)
                  & OwnershipHistory.corrected_at.is_(None)
                  & (OwnershipHistory.valid_from <= Payment.value_date)
                  & or_(OwnershipHistory.valid_to.is_(None), OwnershipHistory.valid_to > Payment.value_date))
            .join(Unit, (Unit.organization_id == OwnershipHistory.organization_id)
                  & (Unit.id == OwnershipHistory.unit_id)).where(
                Payment.organization_id == self._org_id, Payment.id.in_(ids), Payment.unit_id.is_(None),
                Unit.property_id == Payment.property_id))
        for payment, unit in rows:
            result.setdefault(payment, set()).add(str(unit))
        return result

    async def finalized(self, run, guard_end=None):
        """The standing statements of the property, each with its accounting scope (#1067), any period: the ledger of the
        record reads what the later ones list too (#1120).

        A statement stands while its correction is a draft (`weg_statement_chain.standing`), and of two chains of one
        period in one scope only the one finalized first counts (`weg_statement_chain.counting`). The actor must be able to
        read the history up to `guard_end` (default: the run's period end); the caller keeps what belongs to its reserve.
        """
        # Prior-year scopes need their own live read grant, independently of the
        # selected computation scope. The narrow DB helper fails on hidden history.
        previous = await self._session.scalar(text("SELECT current_setting('app.current_scope_id',true)"))
        await self._session.execute(text("SELECT set_config('app.current_scope_id','',true)"))
        await self._session.execute(text('SELECT reserve_history_access(:org,:property,:end)'),
            {'org': self._org_id, 'property': run.property_id, 'end': guard_end or run.period_end})
        rows = list((await self._session.execute(select(SettlementRun, AccountingScope)
            .outerjoin(AccountingScopeBinding, (AccountingScopeBinding.organization_id == SettlementRun.organization_id)
                       & (AccountingScopeBinding.settlement_run_id == SettlementRun.id))
            .outerjoin(AccountingScope, (AccountingScope.organization_id == SettlementRun.organization_id)
                       & (AccountingScope.id == AccountingScopeBinding.scope_id)).where(
            SettlementRun.organization_id == self._org_id, SettlementRun.property_id == run.property_id,
            standing(), counting())
            .order_by(SettlementRun.period_end.desc(), SettlementRun.run_type.desc(), SettlementRun.id))).all())
        await self._session.execute(text("SELECT set_config('app.current_scope_id',:scope,true)"), {'scope': previous or ''})
        return rows

    async def chain_members(self, run_ids):
        """The finalized members of the chain of each run, oldest first: {run id: [(finalized_at, created_at, closing balance,
        the run)]} (#1120: the root a late withdrawal is measured against, the member that stood when a later year was
        finalized). A run's predecessor is the run whose `superseded_by_id` names it."""
        ids = list(run_ids)
        if not ids:
            return {}
        previous = await self._session.scalar(text("SELECT current_setting('app.current_scope_id',true)"))
        await self._session.execute(text("SELECT set_config('app.current_scope_id','',true)"))
        try:
            found = (await self._session.execute(text(
                "WITH RECURSIVE chain(head, id) AS ("
                "  SELECT r.id, r.id FROM settlement_run r WHERE r.organization_id=:org AND r.id = ANY(:ids)"
                "  UNION SELECT c.head, p.id FROM chain c JOIN settlement_run p"
                "    ON p.organization_id=:org AND p.superseded_by_id=c.id) "
                "SELECT c.head, r.id FROM chain c JOIN settlement_run r ON r.organization_id=:org AND r.id=c.id "
                "WHERE r.status='finalized'"), {'org': self._org_id, 'ids': ids})).all()
            runs = {run.id: run for run in (await self._session.scalars(select(SettlementRun).where(
                SettlementRun.organization_id == self._org_id, SettlementRun.id.in_({row.id for row in found})))).all()}
        finally:
            await self._session.execute(text("SELECT set_config('app.current_scope_id',:scope,true)"), {'scope': previous or ''})
        members = {}
        for head, member in found:
            run = runs.get(member)
            if run is not None:
                members.setdefault(head, []).append(run)
        return {head: sorted(chain, key=lambda r: (r.finalized_at, str(r.id))) for head, chain in members.items()}

    async def correction_draft_id(self, statement_id):
        """The correction draft of the standing statement `statement_id`, None where it has none (`weg_statement_chain`, #1117).

        Read like the history it belongs to: the draft lies in the accounting scope of the statement it corrects, which another
        scope selected for the computation would hide; the history guard (`finalized`) has already checked the user may read it.
        """
        previous = await self._session.scalar(text("SELECT current_setting('app.current_scope_id',true)"))
        await self._session.execute(text("SELECT set_config('app.current_scope_id','',true)"))
        try:
            return await self._session.scalar(text(
                f"SELECT {correction_draft_sql('r')} FROM settlement_run r WHERE r.organization_id=:org AND r.id=:statement"),
                {'org': self._org_id, 'statement': statement_id})
        finally:
            await self._session.execute(text("SELECT set_config('app.current_scope_id',:scope,true)"), {'scope': previous or ''})

    async def own_entries(self, run_id):
        """The entries a draft holds of its own: those written against it, with the counter-entries that take them back (#1178)."""
        return list((await self._session.scalars(self._base_query().where(ReserveLedgerEntry.settlement_run_id == run_id)
            .order_by(ReserveLedgerEntry.created_at, ReserveLedgerEntry.id))).all())

    async def takeable_entries(self, entry_ids):
        """The entries of `entry_ids` that a draft can take back: the one predicate of a take-back (#1143).

        The run the entry belongs to is a draft, and no finalized statement of its period lists the entry in its frozen
        reserve ledger. For a period without a finalized statement that is every entry of a draft; for the correction draft
        of a finalized statement it is exactly its own entries, not those of the statement it corrects nor of earlier members
        of its chain, which are listed in their frozen ledgers. `guard_reserve_ledger()` (0227) decides the same rows with
        the same text. Read across the accounting scopes, like the history it belongs to (`finalized`, `correction_draft_id`).
        """
        ids = list(entry_ids)
        if not ids:
            return set()
        previous = await self._session.scalar(text("SELECT current_setting('app.current_scope_id',true)"))
        await self._session.execute(text("SELECT set_config('app.current_scope_id','',true)"))
        try:
            rows = await self._session.execute(text("""SELECT e.id FROM reserve_ledger_entry e
                JOIN settlement_run own ON own.organization_id=e.organization_id AND own.id=e.settlement_run_id
                WHERE e.organization_id=:org AND e.id IN :ids AND own.status='draft'
                  AND NOT EXISTS(SELECT 1 FROM settlement_run r WHERE r.organization_id=e.organization_id
                    AND r.property_id=e.property_id AND r.status='finalized'
                    AND r.run_type IN ('WEG_JAHRESABRECHNUNG','VERMOEGENSBERICHT')
                    AND r.period_start=own.period_start AND r.period_end=own.period_end
                    AND r.snapshot_payload->'reserve_ledger'->'entries' @> jsonb_build_array(jsonb_build_object('id',CAST(e.id AS text))))
                """).bindparams(bindparam('ids', expanding=True)), {'org': self._org_id, 'ids': ids})
            return {row[0] for row in rows}
        finally:
            await self._session.execute(text("SELECT set_config('app.current_scope_id',:scope,true)"), {'scope': previous or ''})

    async def take_back_ceiling(self, cost_id):
        """Read the same cost-chain ceiling as the insert guard (0252)."""
        return await self._session.scalar(text('SELECT reserve_take_back_ceiling(:org,:cost)'),
            {'org': self._org_id, 'cost': cost_id})

    async def current_scope(self, run):
        return await self._session.scalar(select(AccountingScope).join(AccountingScopeBinding,
            (AccountingScopeBinding.organization_id == AccountingScope.organization_id)
            & (AccountingScopeBinding.scope_id == AccountingScope.id)).where(
                AccountingScopeBinding.organization_id == self._org_id,
                AccountingScopeBinding.settlement_run_id == run.id))

    async def funding_sources(self, payment_id, cost_id, register_id):
        result = []
        for model, identifier in ((Payment, payment_id), (CostEntry, cost_id), (ResolutionRegisterEntry, register_id)):
            result.append(await self._session.scalar(select(model).where(
                model.organization_id == self._org_id, model.id == identifier)))
        return result


    async def evidence_sources(self, cost_id, register_id):
        cost = await self._session.scalar(select(CostEntry).where(
            CostEntry.organization_id == self._org_id, CostEntry.id == cost_id)) if cost_id else None
        register = await self._session.scalar(select(ResolutionRegisterEntry).where(
            ResolutionRegisterEntry.organization_id == self._org_id, ResolutionRegisterEntry.id == register_id)) if register_id else None
        result = await self._session.scalar(select(Resolution.result).where(
            Resolution.organization_id == self._org_id, Resolution.id == register.resolution_id)) if register else None
        return cost, register, result

    async def restored_history(self):
        """Compare entries with frozen ledgers under the importing administrator's RLS.

        Only the frozen lists prove relative order. Binding dates can excuse a
        scope match, and booking dates reproduce the live late-cash test.
        """
        rows = await self._session.execute(text("""
            WITH RECURSIVE deleted_draft AS (
              SELECT DISTINCT a.entity_id AS id FROM audit_event a WHERE a.organization_id=:org
                 AND a.entity_type='settlement_run' AND a.action='settlement.superseded'
                 AND a.payload_diff->>'superseded_by_id' IS NOT NULL AND NOT EXISTS(SELECT 1 FROM settlement_run r
                   WHERE r.organization_id=:org AND r.id::text=a.payload_diff->>'superseded_by_id')
            ), run AS MATERIALIZED (
              SELECT r.id, r.property_id, r.period_start, r.period_end, r.status, r.superseded_by_id, r.run_type,
                     r.management_mandate_id, r.created_at, r.finalized_at, b.scope_id, b.created_at AS bound_at,
                     d.id IS NOT NULL AS reopened
                FROM settlement_run r LEFT JOIN deleted_draft d ON d.id=r.id LEFT JOIN accounting_scope_binding b
                  ON b.organization_id=r.organization_id AND b.settlement_run_id=r.id
               WHERE r.organization_id=:org AND r.run_type IN ('WEG_JAHRESABRECHNUNG','VERMOEGENSBERICHT')
            ), lineage(head,id) AS (
              SELECT id,id FROM run
              UNION
              SELECT l.head,p.id FROM lineage l JOIN run p ON p.superseded_by_id=l.id
            ), statement AS MATERIALIZED (
              SELECT s.*, next.created_at AS corrected_at, s.run_type='VERMOEGENSBERICHT' AND EXISTS(
                       SELECT 1 FROM run j WHERE j.reopened AND j.status='finalized' AND j.run_type='WEG_JAHRESABRECHNUNG'
                         AND j.property_id=s.property_id AND j.period_start=s.period_start AND j.period_end=s.period_end
                         AND j.scope_id IS NOT DISTINCT FROM s.scope_id AND j.finalized_at<=s.finalized_at) AS copied_reopened
                FROM run s LEFT JOIN run next ON next.id=s.superseded_by_id
            ), line AS MATERIALIZED (
              SELECT r.id AS statement_id, r.property_id, x->>'id' AS id, x->>'component' AS component, x->>'amount' AS amount,
                     x->>'payment_id' AS payment_id, x->>'cost_entry_id' AS cost_entry_id, x->>'register_entry_id' AS register_entry_id
                FROM settlement_run r CROSS JOIN LATERAL jsonb_array_elements(
                  CASE WHEN jsonb_typeof(r.snapshot_payload->'reserve_ledger'->'entries')='array'
                       THEN r.snapshot_payload->'reserve_ledger'->'entries' ELSE '[]' END) x
               WHERE r.organization_id=:org AND r.status='finalized'
                 AND r.run_type IN ('WEG_JAHRESABRECHNUNG','VERMOEGENSBERICHT')
            ), held AS MATERIALIZED (
              -- A payment link is named through the cash row, not by an override ID.
              SELECT e.id AS entry_id, array_agg(DISTINCT l.statement_id) AS statements
                FROM reserve_ledger_entry e JOIN statement own ON own.id=e.settlement_run_id
                LEFT JOIN payment cash ON cash.organization_id=e.organization_id AND COALESCE(cash.reverses_id,cash.id)=e.payment_id
                JOIN line l ON l.property_id=e.property_id AND (
                    e.component<>'FUNDING' AND l.id=e.id::text
                      AND (e.payment_id IS NULL AND l.component=e.component AND l.amount=e.amount::text
                           OR l.payment_id=cash.id::text AND l.amount=(CASE WHEN cash.reverses_id IS NULL THEN e.amount ELSE -e.amount END)::text)
                    OR e.component='FUNDING' AND l.payment_id=cash.id::text
                      AND l.cost_entry_id=e.cost_entry_id::text AND l.register_entry_id=e.register_entry_id::text)
                JOIN statement s ON s.id=l.statement_id AND s.period_start=own.period_start AND s.period_end=own.period_end
                  AND reserve_ledger_scope_matches(:org,s.scope_id,own.scope_id,s.management_mandate_id,own.management_mandate_id)
                  AND (own.run_type<>s.run_type OR EXISTS(
                    SELECT 1 FROM lineage p WHERE (p.head,p.id) IN ((s.id,own.id),(own.id,s.id))))
               WHERE e.organization_id=:org GROUP BY e.id
            ), entry AS (
              SELECT e.*, own.status, own.period_start, own.period_end, own.scope_id, own.bound_at, own.management_mandate_id,
                     COALESCE(h.statements,'{}') AS held, COALESCE(first.statements,'{}') AS original_held,
                     e.payment_id IS NOT NULL AND h.entry_id IS NOT NULL AS cash_held, cash.value_date, cash.booked_at,
                     own.id=ANY(h.statements) OR own.copied_reopened AND e.created_at<own.finalized_at AS held_by_own
                FROM reserve_ledger_entry e JOIN statement own ON own.id=e.settlement_run_id
                  LEFT JOIN held h ON h.entry_id=e.id LEFT JOIN held first ON first.entry_id=e.reverses_entry_id
                  LEFT JOIN payment cash ON cash.organization_id=e.organization_id AND cash.id=e.payment_id
               WHERE e.organization_id=:org
            ), pair AS (
              SELECT e.id,
                     -- A replaced statement still binds an opening. A deleted draft reopens ordinary entries.
                     bool_or(s.status='finalized' AND NOT e.cash_held AND s.id<>ALL(e.held)
                       AND s.period_start=e.period_start AND s.period_end=e.period_end AND s.scope_id IS NOT DISTINCT FROM e.scope_id
                       AND COALESCE(s.bound_at<=GREATEST(e.created_at,s.finalized_at),false)
                         = COALESCE(e.bound_at<=GREATEST(e.created_at,s.finalized_at),false)
                       AND (e.component='OPENING' OR s.superseded_by_id IS NULL AND NOT s.reopened
                         AND NOT (s.copied_reopened AND e.created_at<s.finalized_at))) AS late,
                     -- At the time both rows existed, two unbound runs matched and one binding separated them.
                     bool_or(e.component='OPENING' AND s.id<>e.settlement_run_id
                       AND (s.period_start<e.period_start OR s.period_start<=e.period_end AND s.period_end>=e.period_start
                         AND (s.period_start,s.period_end) IS DISTINCT FROM (e.period_start,e.period_end))
                       AND CASE COALESCE(s.bound_at<=GREATEST(e.created_at,s.created_at),false)::int
                                + COALESCE(e.bound_at<=GREATEST(e.created_at,s.created_at),false)::int
                             WHEN 0 THEN true WHEN 1 THEN false ELSE reserve_ledger_scope_matches(
                               :org,s.scope_id,e.scope_id,s.management_mandate_id,e.management_mandate_id) END) AS not_first,
                     bool_or(s.status='finalized' AND e.value_date BETWEEN s.period_start AND s.period_end
                       AND s.period_end<e.period_start AND e.booked_at>s.finalized_at
                       AND (s.superseded_by_id IS NULL OR e.booked_at<s.corrected_at)) AS linkable,
                     bool_or(s.id=ANY(e.held) AND s.period_start=e.period_start AND s.period_end=e.period_end) AS counted
                FROM entry e JOIN statement s ON s.property_id=e.property_id GROUP BY e.id
            )
            SELECT e.id, e.component, e.amount, e.reverses_entry_id, e.cost_entry_id, e.payment_id, e.unit_id, e.property_id, e.created_at,
                   e.period_start, e.period_end, e.entry_date, e.reason, e.register_entry_id, e.held, pair.not_first, e.status='draft' AND NOT pair.counted AS drafted,
                   e.status='finalized' AND NOT COALESCE(e.held_by_own OR e.cash_held,false) OR pair.late
                     OR NOT e.original_held<@e.held
                     OR COALESCE(e.value_date NOT BETWEEN e.period_start AND e.period_end,false) AND pair.linkable IS NOT TRUE AS unlisted
              FROM entry e JOIN pair USING(id)
        """), {'org': self._org_id})
        payments = await self._session.execute(select(
            Payment.id, Payment.reserve_cost_entry_id, Payment.amount, Payment.status, Payment.reverses_id, Payment.reversed_by_id,
            Payment.reserve_register_entry_id, Payment.payment_type, Payment.direction, Payment.note, Payment.value_date, Payment.property_id,
            Payment.owner_profile_id, Payment.bank_account_id,
        ).where(Payment.organization_id == self._org_id))
        return {row.id: row for row in rows}, {row.id: row for row in payments}

    async def statements_missing_entries(self, entries, payments):
        """Check each frozen movement against its archived source, including replaced statements."""
        rows = await self._session.execute(text("""
            SELECT r.id AS statement_id, r.property_id, r.finalized_at, x AS line,
                   CASE WHEN COALESCE(x->>'component',x->>'kind')='WITHDRAWAL' THEN EXISTS(
                     SELECT 1 FROM audit_event a JOIN settlement_run owner
                       ON owner.organization_id=a.organization_id AND owner.id=a.entity_id
                     WHERE a.organization_id=r.organization_id AND a.entity_type='settlement_run'
                       AND a.action='reserve.override_added' AND a.payload_diff->>'component'='FUNDING'
                       AND a.payload_diff->>'reason'=x->>'reason' AND owner.property_id=r.property_id
                       AND owner.period_start=r.period_start AND owner.period_end=r.period_end
                       AND NOT EXISTS(SELECT 1 FROM reserve_ledger_entry e WHERE e.organization_id=r.organization_id
                         AND e.id::text=a.payload_diff->>'entry_id' AND e.component='FUNDING')
                   ) END AS missing_funding
            FROM settlement_run r CROSS JOIN LATERAL jsonb_array_elements(
              CASE WHEN jsonb_typeof(r.snapshot_payload->'reserve_ledger'->'entries')='array'
                   THEN r.snapshot_payload->'reserve_ledger'->'entries' ELSE '[]' END) x
            WHERE r.organization_id=:org AND r.status='finalized' AND r.run_type IN ('WEG_JAHRESABRECHNUNG','VERMOEGENSBERICHT')
              AND (x->>'kind'='OVERRIDE' OR x ? 'id' OR x ? 'payment_id')
        """), {'org': self._org_id})
        by_id = {str(entry.id): entry for entry in entries.values()}
        cash = {str(payment.id): payment for payment in payments.values()}
        funding = {entry.payment_id: entry for entry in entries.values() if entry.component == 'FUNDING'}
        records = defaultdict(list)
        if any(entry.component == 'CONTRIBUTION' and entry.payment_id for entry in entries.values()):
            parts = await self._session.execute(text("""
                SELECT r.id, x->>'movement_id', x
                FROM settlement_run r CROSS JOIN LATERAL jsonb_array_elements(
                  CASE WHEN jsonb_typeof(r.snapshot_payload->'inputs'->'payment_record')='array'
                       THEN r.snapshot_payload->'inputs'->'payment_record' ELSE '[]' END) x
                WHERE r.organization_id=:org AND r.status='finalized' AND r.run_type='WEG_JAHRESABRECHNUNG'
                  AND x->>'movement_id' IN (
                    SELECT p.id::text FROM payment p JOIN reserve_ledger_entry e
                      ON e.organization_id=p.organization_id AND e.payment_id=COALESCE(p.reverses_id,p.id)
                    WHERE p.organization_id=:org AND e.component='CONTRIBUTION')
            """), {'org': self._org_id})
            for statement_id, payment_id, part in parts:
                records[statement_id, payment_id].append(part)
        counters = defaultdict(list)
        for entry in entries.values():
            if entry.reverses_entry_id:
                counters[entry.reverses_entry_id].append(entry)
        failed = set()
        for statement_id, property_id, finalized_at, line, missing_funding in rows:
            if missing_funding:
                # The funding link may have the same reason as the payment note.
                failed.add(statement_id)
                continue
            if line.get('kind') == 'OVERRIDE':
                entry = by_id.get(str(line.get('id')))
                if not entry or statement_id not in entry.held:
                    failed.add(statement_id)
                    continue
                current = entry.amount + sum(c.amount for c in counters[entry.id] if statement_id in c.held)
                if not matches_frozen_override(line, entry, current):
                    failed.add(statement_id)
            elif 'id' in line or line.get('component', line.get('kind')) == 'WITHDRAWAL':
                payment_id = str(line.get('payment_id'))
                payment = cash.get(payment_id)
                entry = by_id.get(str(line.get('id')))
                if payment and 'id' not in line:
                    link = funding.get(payment.reverses_id or payment.id)
                    if link and link.created_at <= finalized_at:
                        entry = link
                if (not payment or payment.property_id != property_id or entry and statement_id not in entry.held
                        or not matches_frozen_payment(line, payment, entry, records.get((statement_id, payment_id), ()))):
                    failed.add(statement_id)
        return failed

    async def restored_contribution_limits(self, original_units=None, original_plans=None):
        """Bound historical headroom by payment, including replaced plans and former owners.

        Unassigned cash consumes its entire share. Split assigned cash and its
        reserve share across all units held at booking, using the live cent allocation.
        Keep positive historical room even if a later Storno consumed it.
        """
        rows = await self._session.execute(text("""
            WITH needed AS (
              SELECT DISTINCT e.property_id, r.period_start, r.period_end, e.unit_id FROM reserve_ledger_entry e
                JOIN settlement_run r ON r.organization_id=e.organization_id AND r.id=e.settlement_run_id
               WHERE e.organization_id=:org AND e.unit_id IS NOT NULL
            ), assigned AS (
              SELECT p.id, p.property_id, p.value_date, p.owner_profile_id,
                     CASE WHEN p.reverses_id IS NULL THEN a.amount ELSE -a.amount END AS credited,
                     CASE WHEN p.direction='IN' THEN p.amount ELSE -p.amount END AS signed
                FROM reserve_ledger_entry a JOIN payment p ON p.organization_id=a.organization_id AND COALESCE(p.reverses_id,p.id)=a.payment_id
                 AND p.status='booked'
               WHERE a.organization_id=:org AND a.component='CONTRIBUTION'
            ), plan AS MATERIALIZED (
              SELECT s.id, s.property_id, s.period_start, s.period_end, original.payload->'result'->'owners' AS owners,
                     reserve_plan_cells(original.payload,s.reserve_contribution_total,s.period_start) AS planned
                FROM economic_plan s CROSS JOIN LATERAL (
                  SELECT COALESCE(CAST(:plans AS jsonb)->s.id::text,s.snapshot_payload) AS payload
                ) original WHERE s.organization_id=:org AND s.status='finalized'
                 AND EXISTS(SELECT 1 FROM assigned p WHERE p.property_id=s.property_id
                   AND p.value_date BETWEEN s.period_start AND s.period_end)
            ), held AS (
              SELECT p.*, ARRAY(
                SELECT DISTINCT COALESCE(CAST(:units AS jsonb)->>h.unit_id::text,h.unit_id::text)
                FROM ownership_history h JOIN unit u
                  ON u.organization_id=h.organization_id AND u.id=h.unit_id
                WHERE h.organization_id=:org AND u.property_id=p.property_id AND h.owner_profile_id=p.owner_profile_id
                  AND h.valid_from<=p.value_date AND (h.valid_to IS NULL OR h.valid_to>p.value_date)
              ) AS units FROM assigned p
            ), split AS (
              SELECT n.property_id, n.period_start, n.period_end, n.unit_id, p.id AS payment_id,
                     plan.id AS plan_id, GREATEST(booked.amount-credited.amount,0) AS amount
                FROM needed n JOIN held p ON p.property_id=n.property_id AND p.value_date BETWEEN n.period_start AND n.period_end
                JOIN plan ON plan.property_id=p.property_id AND p.value_date BETWEEN plan.period_start AND plan.period_end
                CROSS JOIN LATERAL reserve_unit_cash(p.signed,p.units,plan.planned,plan.owners) booked
                JOIN LATERAL reserve_unit_cash(p.credited,p.units,plan.planned,
                  (SELECT jsonb_agg(jsonb_build_object('unit_id',c->>'unit_id','annual_advance',c->>'amount'))
                     FROM jsonb_array_elements(plan.planned) c)) credited ON credited.unit_id=booked.unit_id
               WHERE booked.unit_id=COALESCE(CAST(:units AS jsonb)->>n.unit_id::text,n.unit_id::text)
            ), totals AS (
              SELECT *, sum(amount) OVER (PARTITION BY property_id,period_start,period_end,payment_id,plan_id) AS total
                FROM split
            ), room AS (
              SELECT property_id, period_start, period_end, unit_id, payment_id, max(amount) AS amount, max(total) AS total
                FROM totals GROUP BY 1,2,3,4,5
            )
            SELECT n.property_id, n.period_start, n.period_end, n.unit_id, room.payment_id, room.amount, room.total
              FROM needed n LEFT JOIN room USING (property_id,period_start,period_end,unit_id)
        """), {'org': self._org_id, 'units': json.dumps(original_units or {}), 'plans': json.dumps(original_plans or {})})
        limits = defaultdict(Decimal)
        shares = defaultdict(dict)
        totals = {}
        for row in rows:
            unit = tuple(row[:4])
            limits[unit] += row.amount or Decimal(0)
            if row.payment_id:
                payment = (*unit[:3], row.payment_id)
                shares[payment][unit] = row.amount
                totals[payment] = row.total
        # The best room for each unit may come from different versions of the
        # plan. A payment must also fit within its largest whole split.
        return limits, [(totals[payment], room) for payment, room in shares.items()]

    async def restored_costs(self):
        rows = await self._session.execute(select(
            CostEntry.id, CostEntry.superseded_by_id, CostEntry.status, CostEntry.gross_amount
        ).where(CostEntry.organization_id == self._org_id))
        return {row.id: row for row in rows}

    async def funded_amount(self, cost_id, exclude_payment_id=None):
        return await self._session.scalar(text('SELECT reserve_funded_amount(:org,:cost,:payment)'),
            {'org': self._org_id, 'cost': cost_id, 'payment': exclude_payment_id})

    async def funded_amounts(self, cost_ids):
        """Read net financing in one round trip, reusing the receipt-chain rule."""
        if not cost_ids:
            return {}
        rows = await self._session.execute(select(
            CostEntry.id, func.reserve_funded_amount(self._org_id, CostEntry.id, None)
        ).where(CostEntry.organization_id == self._org_id, CostEntry.id.in_(cost_ids)))
        return dict(rows.all())

    async def payout_cost(self, payment):
        return payment.reserve_cost_entry_id or await self._session.scalar(select(ReserveLedgerEntry.cost_entry_id).where(
            ReserveLedgerEntry.organization_id == self._org_id, ReserveLedgerEntry.payment_id == payment.id,
            ReserveLedgerEntry.component == 'FUNDING'))

    async def plan_cells(self, plan):
        return await self._session.scalar(text('SELECT reserve_plan_cells(CAST(:payload AS jsonb),:total,:starts)'),
            {'payload': json.dumps(plan.snapshot_payload), 'total': plan.reserve_contribution_total, 'starts': plan.period_start})

    async def plan_rows(self, plan):
        cells = await self.plan_cells(plan)
        rows = monthly_reserve_entries(
            [(c['unit_id'], c['owner_profile_id'], Decimal(c['amount'])) for c in cells],
            plan.period_start, plan.period_end)
        numbers = {c['unit_id']: c['unit_number'] for c in cells}
        return [{**row, 'unit_number': numbers[row['unit_id']]} for row in rows]

    async def hausgeld_share(self, amount, units, plan):
        """The reserve part of an amount of Hausgeld of `units` by the ratio of the whole year of `plan`: the amount times the units'
        reserve over their Hausgeld, rounded once (None where the units have no Hausgeld in the plan)."""
        planned, owners = await self.plan_cells(plan), plan.snapshot_payload['result']['owners']
        return await self._session.scalar(text('SELECT reserve_hausgeld_share(:amount,:units,CAST(:planned AS jsonb),CAST(:owners AS jsonb))'),
            {'amount': amount, 'units': list(units), 'planned': json.dumps(planned), 'owners': json.dumps(owners)})

    async def hausgeld_shares(self, plan, items):
        """The reserve part of each Hausgeld payment of one plan, `items` being (payment, signed amount, units): {payment id: share}.

        A payment that is exactly an instalment of the plan carries the plan's reserve instalment of the month it pays (#1156), so
        that twelve instalments carry the yearly reserve to the cent; every other amount the ratio of the whole year
        (`hausgeld_share`). The plan's cells are read once and the ratios are evaluated by the same SQL function in one statement,
        so the cost is the plan's, not the payments' (a Rücklagenbuch of 15 years reads thousands of payments, #1120).
        """
        planned, owners = await self.plan_cells(plan), plan.snapshot_payload['result']['owners']
        shares, ratio = {}, []
        for payment, amount, units in items:
            exact = hausgeld_instalment_reserve(
                amount, str(payment.owner_profile_id), set(units), planned, owners, plan.period_start, plan.period_end,
                *hausgeld_paid_month(payment.period_year, payment.period_month, payment.value_date))
            if exact is None:
                ratio.append({'key': str(payment.id), 'amount': str(amount), 'units': sorted(units)})
            else:
                shares[payment.id] = exact
        if ratio:
            rows = await self._session.execute(text(
                'SELECT x.key, reserve_hausgeld_share(x.amount, ARRAY(SELECT jsonb_array_elements_text(x.units)),'
                ' CAST(:planned AS jsonb), CAST(:owners AS jsonb))'
                ' FROM jsonb_to_recordset(CAST(:items AS jsonb)) AS x(key text, amount numeric, units jsonb)'),
                {'items': json.dumps(ratio), 'planned': json.dumps(planned), 'owners': json.dumps(owners)})
            by_key = {str(payment.id): payment.id for payment, _, _ in items}
            shares.update({by_key[key]: share for key, share in rows})
        return shares

    async def cash_plans_on(self, run, days):
        """The plan `reserve_cash_plan` picks for each date of `days` for the draft `run`: {date: plan, None where there is none}.

        The SQL function `reserve_cash_plan` (the one the database guards use) is asked for all dates in one statement and the
        plans are read by id in a second, so the cost is one pair, not one per payment.
        """
        if not days:
            return {}
        rows = (await self._session.execute(text(
            'SELECT t.d, reserve_cash_plan(:org,:property,:starts,:ends,CAST(:selected AS uuid),t.d)'
            ' FROM unnest(CAST(:days AS date[])) AS t(d)'),
            {'org': self._org_id, 'property': run.property_id, 'starts': run.period_start, 'ends': run.period_end,
             'selected': run.economic_plan_id, 'days': sorted(days)})).all()
        ids = {plan_id for _, plan_id in rows if plan_id}
        plans = {plan.id: plan for plan in (await self._session.scalars(select(EconomicPlan).where(
            EconomicPlan.organization_id == self._org_id, EconomicPlan.id.in_(ids)))).all()} if ids else {}
        return {day: plans.get(plan_id) for day, plan_id in rows}

    async def unit(self, run, unit_id):
        return await self._session.scalar(select(Unit).where(Unit.organization_id == self._org_id,
            Unit.property_id == run.property_id, Unit.id == unit_id))

    async def current_contribution_amount(self, entry):
        reversed_amount = await self._session.scalar(select(func.coalesce(func.sum(ReserveLedgerEntry.amount), 0)).where(
            ReserveLedgerEntry.organization_id == self._org_id, ReserveLedgerEntry.reverses_entry_id == entry.id))
        return entry.amount + reversed_amount

    async def contribution_headroom(self, run, unit_id):
        return await self._session.scalar(text('SELECT reserve_contribution_headroom(:org,:run,:unit)'),
            {'org': self._org_id, 'run': run.id, 'unit': unit_id})

    async def unsupported_contribution_unit(self, run):
        return await self._session.scalar(text('''SELECT u.number
            FROM reserve_ledger_entry e JOIN settlement_run r
              ON r.organization_id=e.organization_id AND r.id=e.settlement_run_id
            JOIN unit u ON u.organization_id=e.organization_id AND u.id=e.unit_id
            WHERE e.organization_id=:org AND e.property_id=:property AND e.unit_id IS NOT NULL
              AND r.period_start=:starts AND r.period_end=:ends
              AND reserve_contribution_headroom(:org,:run,e.unit_id)<0
            ORDER BY u.number,u.id LIMIT 1'''),
            {'org': self._org_id, 'run': run.id, 'property': run.property_id,
             'starts': run.period_start, 'ends': run.period_end})

    async def contribution_options(self, run):
        rows = await self._session.execute(select(Unit.id, Unit.number,
            text('reserve_contribution_headroom(unit.organization_id,:run,unit.id)')).where(
                Unit.organization_id == self._org_id, Unit.property_id == run.property_id).order_by(unit_number_order(), Unit.id),
            {'run': run.id})
        return [{'unit_id': str(unit), 'unit_number': number, 'remaining': format(max(Decimal('0'), remaining), '.2f')}
                for unit, number, remaining in rows]

    async def _opening_period_exists(self, run, scope_id, query):
        # A selected calculation scope hides compatible prior/next WEG scopes.
        # Keep live organization/source RLS while comparing all readable scopes.
        previous = await self._session.scalar(text("SELECT current_setting('app.current_scope_id',true)"))
        await self._session.execute(text("SELECT set_config('app.current_scope_id','',true)"))
        exists = await self._session.scalar(text(query),
            {'org': self._org_id, 'property': run.property_id, 'start': run.period_start, 'end': run.period_end,
             'scope': scope_id, 'mandate': run.management_mandate_id})
        await self._session.execute(text("SELECT set_config('app.current_scope_id',:scope,true)"), {'scope': previous or ''})
        return exists

    async def has_earlier_ledger(self, run):
        scope = await self.current_scope(run)
        return await self._opening_period_exists(run, scope.id if scope else None,
            """SELECT EXISTS(SELECT 1 FROM settlement_run r
            WHERE r.organization_id=:org AND r.property_id=:property AND r.period_start<:start
              AND r.run_type IN ('WEG_JAHRESABRECHNUNG','VERMOEGENSBERICHT')
              AND r.superseded_by_id IS NULL
              AND reserve_ledger_scope_matches(:org,
                (SELECT b.scope_id FROM accounting_scope_binding b WHERE b.organization_id=r.organization_id AND b.settlement_run_id=r.id),
                CAST(:scope AS uuid),r.management_mandate_id,CAST(:mandate AS uuid)))""")

    async def has_later_opening_import(self, run, scope_id):
        return await self._opening_period_exists(run, scope_id,
            """SELECT EXISTS(SELECT 1 FROM settlement_run r
            JOIN reserve_ledger_entry e ON e.organization_id=r.organization_id AND e.settlement_run_id=r.id
            WHERE r.organization_id=:org AND r.property_id=:property
              AND (r.period_start>:start OR (
                r.period_start<=:end AND r.period_end>=:start
                AND (r.period_start<>:start OR r.period_end<>:end)))
              AND r.run_type IN ('WEG_JAHRESABRECHNUNG','VERMOEGENSBERICHT') AND e.component='OPENING'
              AND reserve_ledger_scope_matches(:org,
                (SELECT b.scope_id FROM accounting_scope_binding b WHERE b.organization_id=r.organization_id AND b.settlement_run_id=r.id),
                CAST(:scope AS uuid),r.management_mandate_id,CAST(:mandate AS uuid)))""")

    async def has_finalized_opening_period(self, run):
        scope = await self.current_scope(run)
        return await self._opening_period_exists(run, scope.id if scope else None,
            """SELECT EXISTS(SELECT 1 FROM settlement_run r
            WHERE r.organization_id=:org AND r.property_id=:property AND r.status='finalized'
              AND r.period_start=:start AND r.period_end=:end
              AND r.run_type IN ('WEG_JAHRESABRECHNUNG','VERMOEGENSBERICHT')
              AND reserve_ledger_scope_matches(:org,
                (SELECT b.scope_id FROM accounting_scope_binding b WHERE b.organization_id=r.organization_id AND b.settlement_run_id=r.id),
                CAST(:scope AS uuid),r.management_mandate_id,CAST(:mandate AS uuid)))""")

    async def has_overlapping_ledger(self, run):
        scope = await self.current_scope(run)
        return await self._opening_period_exists(run, scope.id if scope else None,
            """SELECT EXISTS(SELECT 1 FROM settlement_run r
            WHERE r.organization_id=:org AND r.property_id=:property
              AND r.period_start<=:end AND r.period_end>=:start
              AND (r.period_start<>:start OR r.period_end<>:end)
              AND r.run_type IN ('WEG_JAHRESABRECHNUNG','VERMOEGENSBERICHT')
              AND r.superseded_by_id IS NULL
              AND reserve_ledger_scope_matches(:org,
                (SELECT b.scope_id FROM accounting_scope_binding b WHERE b.organization_id=r.organization_id AND b.settlement_run_id=r.id),
                CAST(:scope AS uuid),r.management_mandate_id,CAST(:mandate AS uuid)))""")
