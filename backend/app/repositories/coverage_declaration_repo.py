"""Scoped append-only coverage and revision of financial source data."""
import hashlib
from sqlalchemy import text
from app.models.coverage_declaration import CoverageDeclaration
from app.repositories.base import TenantRepository
from app.repositories.weg_payment_year_repo import WegPaymentYearRepository, carries_credit


class CoverageDeclarationRepository(TenantRepository[CoverageDeclaration]):
    model = CoverageDeclaration

    async def latest(self, subject_id, kind):
        column = CoverageDeclaration.economic_plan_id if kind == "economic_plan" else CoverageDeclaration.settlement_run_id
        result = await self._session.execute(self._base_query().where(column == subject_id)
            .order_by(CoverageDeclaration.revision.desc(), CoverageDeclaration.id).limit(1))
        return result.scalar_one_or_none()

    async def lock_sources(self):
        # Shared with database triggers so direct writes cannot race finalization.
        await self._session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                                    {"key": f"financial-inputs:{self._org_id}"})

    async def source_revision(self, property_id, *, reserve=False):
        parts = []
        tables = ("property", "unit", "cost_entry", "payment", "bank_account")
        for table in (*tables, 'reserve_ledger_entry') if reserve else tables:
            column = "id" if table == "property" else "property_id"
            result = await self._session.execute(text(
                f"SELECT t::text FROM {table} t WHERE t.organization_id=:org AND t.{column}=:property ORDER BY t.id"),
                {"org": self._org_id, "property": property_id})
            parts.extend([table, *result.scalars()])
        for table in ("lease_agreement", "ownership_history"):
            result = await self._session.execute(text(
                f"SELECT t::text FROM {table} t JOIN unit u ON u.id=t.unit_id AND u.organization_id=t.organization_id "
                "WHERE t.organization_id=:org AND u.property_id=:property ORDER BY t.id"),
                {"org": self._org_id, "property": property_id})
            parts.extend([table, *result.scalars()])
        if reserve:
            result = await self._session.execute(text(
                "SELECT t::text FROM settlement_run t WHERE organization_id=:org AND property_id=:property "
                "AND run_type IN ('WEG_JAHRESABRECHNUNG','VERMOEGENSBERICHT') "
                "AND status='finalized' ORDER BY id"), {'org': self._org_id, 'property': property_id})
            parts.extend(['finalized_reserve_sources', *result.scalars()])
        return hashlib.sha256("\n".join(parts).encode()).hexdigest()

    async def unit_owners(self, subject):
        """Every owner of a unit of the property, by whether he holds one on a day of the subject's period (#917).

        The uncorrected ownership rows of the units the selected accounting scope shows (row-level security limits
        `unit` and `ownership_history` to the scope's units): an owner with a row anywhere in time is a key, `True`
        when a row overlaps the period.
        """
        result = await self._session.execute(text(
            "SELECT o.owner_profile_id, bool_or(o.valid_from<=:end AND (o.valid_to IS NULL OR o.valid_to>:start)) "
            "FROM ownership_history o JOIN unit u ON u.id=o.unit_id AND u.organization_id=o.organization_id "
            "WHERE o.organization_id=:org AND o.corrected_at IS NULL AND u.property_id=:property GROUP BY o.owner_profile_id"),
            {"org": self._org_id, "property": subject.property_id, "start": subject.period_start, "end": subject.period_end})
        return {str(owner): holds for owner, holds in result}

    async def owner_ids(self, subject):
        unit_owners = await self.unit_owners(subject)
        owners = {owner for owner, holds in unit_owners.items() if holds}
        is_plan = getattr(subject, '__tablename__', None) == 'economic_plan'
        is_statement = getattr(subject, 'run_type', None) == 'WEG_JAHRESABRECHNUNG'
        if is_plan or is_statement:
            result = await self._session.execute(text(
                "SELECT DISTINCT l.owner_profile_id FROM economic_plan_line l JOIN economic_plan p "
                "ON p.id=l.economic_plan_id AND p.organization_id=l.organization_id "
                "WHERE l.organization_id=:org AND p.property_id=:property AND p.id=:plan "
                "AND l.line_type='OWNER_ADVANCE' AND l.owner_profile_id IS NOT NULL"),
                {"org": self._org_id, "property": subject.property_id,
                 "plan": subject.id if is_plan else subject.economic_plan_id})
            owners.update(str(i) for i in result.scalars())
        if is_statement:
            # The statement counts a payment in the year it was received (#904), so an owner with such a payment
            # belongs to it without a unit in the period: a seller paying after the year of the sale, a buyer
            # paying before his first year. The payments are the ones `PaymentService.net_received_in_period` sums:
            # booked, not reversed, not a reversal, of the three types the statement credits, value date in the period.
            result = await self._session.execute(text(
                "SELECT DISTINCT p.owner_profile_id FROM payment p WHERE p.organization_id=:org "
                "AND p.property_id=:property AND p.owner_profile_id IS NOT NULL AND p.status='booked' "
                "AND p.reversed_by_id IS NULL AND p.reverses_id IS NULL "
                "AND p.payment_type IN ('HAUSGELD_VORSCHUSS','RUECKLAGENANTEIL','SONDERZAHLUNG') "
                "AND p.value_date BETWEEN :start AND :end"),
                {"org": self._org_id, "property": subject.property_id,
                 "start": subject.period_start, "end": subject.period_end})
            payers = {str(i) for i in result.scalars()}
            scope_id = (await self._session.scalar(text(
                "SELECT scope_id FROM accounting_scope_binding WHERE organization_id=:org AND settlement_run_id=:run"),
                {"org": self._org_id, "run": subject.id}) if getattr(subject, '__tablename__', None) == 'settlement_run'
                else subject.scope_id)
            years = WegPaymentYearRepository(self._session, self._org_id)
            previous = await years.previous_statement(subject.property_id, scope_id, subject.period_start)
            if carries_credit(previous):
                # A correction of the period counts a payment that an earlier statement of it credited and whose Storno
                # was booked after the period ended (#916): the payer belongs to it though that payment is reversed now.
                payers.update(str(i) for i in await years.carried_payers(
                    subject.property_id, scope_id, subject.period_start, subject.period_end))
            else:
                # After a year counted by the assigned month (#907) the transition decides who has a payment to settle:
                # a payer whose payments that year credited is left out of it, one with a payment caught up from that
                # year belongs to the statement as well, for the same reason.
                payers = {str(i) for i in await years.payers_to_settle(
                    subject.property_id, previous, subject.period_start, subject.period_end, known=owners,
                    ever_owned=set(unit_owners))}
            owners.update(payers)
            # A Storno booked in the period takes back what a finalized statement credited of the payment it reverses
            # (#916): the owner has a negative payment in this statement, though he holds no unit in it and made no
            # other payment. An owner whose finalized year cannot be reproduced is listed too, the calculation refuses.
            takebacks, refused = await years.takebacks(
                subject.property_id, scope_id, subject.period_start, subject.period_end, self.unit_owners)
            owners.update(str(i) for i in (*takebacks, *refused))
        return owners

    async def bank_accounts(self, property_id):
        result = await self._session.execute(text("SELECT id, account_type FROM bank_account WHERE organization_id=:org AND property_id=:property"),
            {"org": self._org_id, "property": property_id})
        return {str(row.id): row.account_type for row in result}

    async def linked_plan(self, plan_id):
        result = await self._session.execute(text(
            "SELECT t::text AS revision, status, superseded_by_id, property_id, period_start, period_end "
            "FROM economic_plan t WHERE organization_id=:org AND id=:id"),
            {"org": self._org_id, "id": plan_id})
        return result.mappings().first()
