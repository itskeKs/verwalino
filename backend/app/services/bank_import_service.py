"""Tenant-scoped statement preview and atomic, idempotent import."""
from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field, replace
from decimal import Decimal
from datetime import date
from calendar import monthrange
from contextlib import asynccontextmanager

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.engine.bank_import import BankImportError, BankImportRow, parse_camt053, parse_csv
from app.engine.bank_matching import (
    Identity, MatchTarget, UnitOpenItem, identities_meet, identity_of, matching_period, suggest_matches,
)
from app.engine.unit_account import UnitAccount
from app.core.rbac import ScopeCapability
from app.core.tenant import AuthContext
from app.models.lease_agreement import LeaseAgreement
from app.repositories.lease_agreement_repo import LeaseAgreementRepository
from app.repositories.owner_profile_repo import OwnerProfileRepository
from app.repositories.person_repo import PersonRepository
from app.repositories.tenant_profile_repo import TenantProfileRepository
from app.repositories.unit_repo import UnitRepository
from app.repositories.economic_plan_repo import EconomicPlanRepository
from app.services.authorization_service import AuthorizationService
from app.services.financial_scope_service import FinancialScopeService
from app.services.payment_service import (
    PaymentService, TENANT_TYPES, payment_account_type_warning, validate_payment_counterparty,
)
from app.repositories.bank_account_repo import BankAccountRepository
from app.repositories.bank_transaction_repo import BankTransactionRepository
from app.repositories.cost_entry_repo import CostEntryRepository
from app.models.audit_event import AuditEvent
from app.repositories.audit_repo import AuditRepository

PREVIEW_LIMIT = 100


def _receipt(transaction) -> BankImportRow:
    return BankImportRow(**{key: getattr(transaction, key) for key in (
        "booking_date", "value_date", "amount", "counterparty_name",
        "counterparty_iban", "purpose", "import_hash")})


@dataclass
class _PageReads:
    """What one list request has read, so that nothing is read twice and only what its receipts can use is read.

    `identities` holds the counterparties of the page's incoming receipts per account and month; a lease whose tenant
    meets none of them cannot be proposed for any receipt of the page, so its statement is not read (#982). The
    statement of a lease covers whole calendar years (#806): `leases` and `open_items` serve every month of one year. The
    same holds for the unit accounts of a plan: `unit_accounts` serves every month of the plan's year (#1236).
    """

    identities: dict[tuple[uuid.UUID, int, int], list[Identity]] = field(default_factory=dict)
    leases: dict[tuple[uuid.UUID | None, uuid.UUID, date, date], list] = field(default_factory=dict)
    targets: dict[tuple[uuid.UUID, int, int], list[MatchTarget]] = field(default_factory=dict)
    open_items: dict[tuple[uuid.UUID | None, uuid.UUID, date, date], tuple] = field(default_factory=dict)
    unit_accounts: dict[tuple[uuid.UUID, uuid.UUID | None, date, date], dict[uuid.UUID, UnitAccount]] = field(default_factory=dict)


class BankImportService:
    def __init__(self, session: AsyncSession, organization_id: uuid.UUID, user_id: uuid.UUID | None = None):
        self._session = session
        self._org_id = organization_id
        self._user_id = user_id
        self._accounts = BankAccountRepository(session, organization_id)
        self._transactions = BankTransactionRepository(session, organization_id)

    async def import_statement(
        self, account_id: uuid.UUID, content: bytes, filename: str, *, dry_run: bool
    ) -> dict:
        # Follow the same lock order as account edits before taking row locks.
        await FinancialScopeService(self._session, self._org_id, self._user_id).lock_inputs()
        # Serialize imports on the same account. RLS + explicit org filter apply
        # to this lock too; another tenant's account is never a writable target.
        account = await (
            self._accounts.get_by_id(account_id) if dry_run
            else self._accounts.get_by_id_for_update(account_id)
        )
        if account is None:
            raise HTTPException(status_code=404, detail="Bankkonto nicht gefunden.")
        if not account.is_active:
            raise HTTPException(409, "Das Bankkonto ist inaktiv. Bitte wählen Sie für neue Importe ein aktives Bankkonto.")
        extension = filename.rsplit(".", 1)[-1].lower()
        if extension == "csv":
            parser = parse_csv
        elif extension in {"xml", "zip"}:
            parser = parse_camt053
        else:
            raise BankImportError("Unbekanntes Dateiformat: CSV, CAMT-XML oder ZIP erwartet.")
        rows = await run_in_threadpool(parser, content, account_iban=account.iban)
        existing = await self._transactions.existing_import_hashes(
            account_id, [row.import_hash for row in rows],
        )
        new_rows = [row for row in rows if row.import_hash not in existing]
        imported: set[str] = set()
        if not dry_run:
            imported = await self._transactions.import_rows(account_id, [asdict(row) for row in new_rows])
            # ON CONFLICT remains the final safeguard if a different writer
            # bypasses our account-lock protocol. Report actual inserts only.
            existing.update(row.import_hash for row in new_rows if row.import_hash not in imported)
            new_rows = [row for row in new_rows if row.import_hash in imported]
        dates = [row.booking_date for row in rows]
        return {
            "count": len(rows), "new_count": len(new_rows),
            "duplicate_count": len(rows) - len(new_rows), "imported_count": len(imported),
            "total_amount": sum((row.amount for row in rows), Decimal("0.00")),
            "new_total_amount": sum((row.amount for row in new_rows), Decimal("0.00")),
            "date_from": min(dates) if dates else None,
            "date_to": max(dates) if dates else None,
            "transactions": [
                {**asdict(row), "is_duplicate": row.import_hash in existing}
                for row in rows[:PREVIEW_LIMIT]
            ],
            "preview_truncated": len(rows) > PREVIEW_LIMIT,
        }

    def _context(self):
        if self._user_id is None:
            raise ValueError("Matching and booking require an authenticated actor")
        return FinancialScopeService(self._session, self._org_id, self._user_id)

    async def list_transactions(self, *, bank_account_id=None, status="NEU", limit=50, offset=0):
        if bank_account_id is not None and await self._accounts.get_by_id(bank_account_id) is None:
            raise HTTPException(404, "Bankkonto nicht gefunden.")
        rows = await self._transactions.list_page(
            bank_account_id=bank_account_id, status=status, limit=limit, offset=offset)
        items = []
        reads = _PageReads()
        for row in rows[:limit]:
            receipt = _receipt(row)
            period = matching_period(receipt)
            if row.status == "NEU" and period is not None and receipt.amount > 0:
                reads.identities.setdefault((row.bank_account_id, period[0], period[1]), []).append(
                    identity_of(receipt.counterparty_name, receipt.counterparty_iban))
        for row in rows[:limit]:
            suggestions = await self._suggestions(row, reads) if row.status == "NEU" else ()
            items.append({key: getattr(row, key) for key in (
                "id", "bank_account_id", "booking_date", "value_date", "amount",
                "counterparty_name", "counterparty_iban", "purpose", "status", "cost_entry_id")}
                | {"suggestions": suggestions})
        # ACL locks stabilize inputs, but time-limited grants can still expire.
        # Check all matching accounts before releasing any cached suggestions.
        for account_id in dict.fromkeys(key[0] for key in reads.targets):
            async with self._matching_scope(account_id):
                pass
        return {"items": items, "next_offset": offset + limit if len(rows) > limit else None}

    @asynccontextmanager
    async def _matching_scope(self, account_id):
        account = await self._accounts.get_by_id(account_id)
        if account is None:
            raise HTTPException(404, "Bankkonto nicht gefunden.")
        context = self._context()
        async with context.using(account, computation=True) as scope_id:
            sphere = await context.select_read_scope(scope_id, property_id=account.property_id)
            yield account, context, scope_id, sphere

    async def _suggestions(self, transaction, reads: _PageReads):
        row = _receipt(transaction)
        period = matching_period(row)
        if period is None or row.amount <= 0:
            return ()
        year, month, _ = period
        key = (transaction.bank_account_id, year, month)
        if key in reads.targets:
            return suggest_matches(row, reads.targets[key])
        month_start = date(year, month, 1)
        month_end = date(year, month, monthrange(year, month)[1])
        payments = PaymentService(self._session, self._org_id, self._user_id)
        targets = []
        async with self._matching_scope(transaction.bank_account_id) as (account, context, scope_id, sphere):
            if sphere is not None and (month_end < sphere.valid_from
                    or sphere.valid_to is not None and month_start > sphere.valid_to):
                reads.targets[key] = []
                return ()
            start, end = date(year, 1, 1), date(year, 12, 31)
            if sphere is not None:
                start = max(start, sphere.valid_from)
                end = min(end, sphere.valid_to or end)
            if sphere is None or sphere.scope_type == "MIET":
                # One read of the property's leases per scope and year; the month keeps the leases `matching_targets`
                # names for it (its predicate, applied to the month).
                leases_key = (scope_id, account.property_id, start, end)
                if leases_key not in reads.leases:
                    reads.leases[leases_key] = await LeaseAgreementRepository(
                        self._session, self._org_id).matching_targets(
                            account.property_id, start, end, LeaseAgreement.id)
                for lease, person in reads.leases[leases_key]:
                    if lease.valid_from > month_end or lease.valid_to is not None and lease.valid_to <= month_start:
                        continue
                    name = f"{person.first_name} {person.last_name}".strip()
                    tenant = identity_of(name, person.iban)
                    if not any(identities_meet(receipt, tenant) is not None for receipt in reads.identities[key]):
                        continue
                    statement_key = (scope_id, lease.id, start, end)
                    if statement_key not in reads.open_items:
                        # The scope of the account is admitted above for every lease of its property; the grants are
                        # checked again before the page is released.
                        statement = await payments.tenant_statement_in_current_scope(lease, start, end)
                        reads.open_items[statement_key] = statement.open_items
                    targets.append((person, MatchTarget(
                        name=name, iban=person.iban, open_items=reads.open_items[statement_key],
                        lease_agreement_id=lease.id, tenant_profile_id=lease.tenant_profile_id)))
            if sphere is None or sphere.scope_type == "WEG":
                plans = [plan for plan in await EconomicPlanRepository(
                    self._session, self._org_id).list_by_property(account.property_id)
                    if plan.status == "finalized" and plan.superseded_by_id is None
                    and plan.period_start <= month_end and plan.period_end >= month_start]
                if len(plans) > 1:
                    raise HTTPException(409, "Für den Monat eines Umsatzes gibt es mehrere finalisierte Wirtschaftspläne. Bitte prüfen Sie die Wirtschaftspläne des Objekts.")
                if plans:
                    plan = plans[0]
                    # A visible plan in another authorized sphere must never
                    # replace the bank account's selected calculation context.
                    async with context.using(plan) as plan_scope:
                        if plan_scope != scope_id:
                            raise HTTPException(409, "Der Wirtschaftsplan und das Bankkonto sind nicht demselben Abrechnungskreis zugeordnet. Bitte prüfen Sie die Zuordnung der Abrechnungskreise.")
                    owners = await OwnerProfileRepository(self._session, self._org_id).matching_targets(
                        account.property_id, month_start, month_end)
                    # The account of a unit is one claim whoever pays (#1125): an owner's target holds the open items of the
                    # units whose debtor he is, each with its unit. The accounts cover the plan's year, so one batch read of
                    # the plan's units serves every month of the page (#1236).
                    accounts_key = (plan.id, scope_id, max(start, plan.period_start), min(end, plan.period_end))
                    if accounts_key not in reads.unit_accounts:
                        reads.unit_accounts[accounts_key] = await payments.unit_accounts(
                            await payments.plan_unit_ids(plan), plan.id, accounts_key[2], accounts_key[3], scope_id)
                    accounts = reads.unit_accounts[accounts_key]
                    for owner, person in owners:
                        name = f"{person.first_name} {person.last_name}".strip()
                        owner_identity = identity_of(name, person.iban)
                        if not any(identities_meet(receipt, owner_identity) is not None for receipt in reads.identities[key]):
                            continue  # only an owner that meets a receipt of the month can be proposed: no target is built
                        merged: dict[tuple, UnitOpenItem] = {}
                        for unit_id, account_of_unit in accounts.items():
                            for entry in account_of_unit.items:
                                if entry.debtors is None or owner.id not in entry.debtors:
                                    continue
                                item = entry.item
                                item_key = (unit_id, item.period_year, item.period_month, item.payment_type)
                                if item_key in merged:
                                    # Claims of one month that fall in two groups: the target needs one item per key.
                                    first = merged[item_key].item
                                    item = replace(first, soll=first.soll + item.soll, ist=first.ist + item.ist,
                                                   open_amount=first.open_amount + item.open_amount)
                                merged[item_key] = UnitOpenItem(unit_id, item)
                        targets.append((person, MatchTarget(
                            name=name, iban=person.iban, unit_items=tuple(merged.values()), owner_profile_id=owner.id)))
            if len(targets) > 1:
                # Several targets of one receipt are a pick list: by name; the engine keeps this order within a confidence.
                # A suggestion shows the contact's name, so a company stands under it.
                people = await PersonRepository(self._session, self._org_id).in_name_order(
                    [person for person, _ in targets], shows_company=False)
                rank = {person.id: index for index, person in enumerate(people)}
                targets.sort(key=lambda found: rank[found[0].id])
        # This request holds the source locks while it uses these targets.
        # Match each receipt separately, including its amount and purpose.
        reads.targets[key] = [target for _, target in targets]
        return suggest_matches(row, reads.targets[key])

    async def _transaction_for_update(self, transaction_id):
        # Tenant filter + populate_existing in the shared repository are
        # essential after waiting for a concurrent assignment/ignore to commit.
        transaction = await self._transactions.get_by_id_for_update(transaction_id)
        if transaction is None:
            raise HTTPException(404, "Bankumsatz nicht gefunden.")
        account = await self._accounts.get_by_id(transaction.bank_account_id)
        if account is None:
            raise HTTPException(404, "Bankkonto nicht gefunden.")
        return transaction, account

    async def _pending_transaction(self, transaction_id):
        transaction, account = await self._transaction_for_update(transaction_id)
        if transaction.status != 'NEU':
            raise HTTPException(409, "Der Bankumsatz wurde bereits bearbeitet. Bitte laden Sie die Umsätze neu.")
        return transaction, account

    async def assign_cost(self, transaction_id, cost_entry_id):
        context = self._context()
        await context.lock_inputs()
        transaction, account = await self._transaction_for_update(transaction_id)
        scope_id = await context.enter(account, capability=ScopeCapability.PREPARE)
        costs = CostEntryRepository(self._session, self._org_id)
        cost = await costs.get_by_id_for_update(cost_entry_id)
        if cost is None:
            raise HTTPException(404, 'Kostenposition nicht gefunden.')
        retry = transaction.status == 'ZUGEORDNET' and transaction.cost_entry_id == cost.id
        if transaction.status != 'NEU' and not retry:
            raise HTTPException(409, "Der Bankumsatz wurde bereits bearbeitet. Bitte laden Sie die Umsätze neu.")
        if scope_id is not None:
            sphere = await AuthorizationService(self._session, AuthContext(
                self._user_id, self._org_id, 'live database role required')).require(scope_id, ScopeCapability.CONFIRM)
            if sphere.scope_type not in {'MIET', 'WEG'}:
                raise HTTPException(422, 'Dieser Abrechnungskreis unterstützt keine Bankzuordnung.')
            if transaction.value_date < sphere.valid_from or sphere.valid_to is not None and transaction.value_date > sphere.valid_to:
                raise HTTPException(422, 'Das Wertstellungsdatum liegt außerhalb des Abrechnungskreises.')
        async with context.using(cost, capability=ScopeCapability.PREPARE) as cost_scope:
            if cost_scope != scope_id:
                raise HTTPException(422, 'Kostenposition und Bankkonto müssen zum selben Abrechnungskreis gehören.')
            if cost_scope is not None:
                await AuthorizationService(self._session, AuthContext(
                    self._user_id, self._org_id, 'live database role required')).require(cost_scope, ScopeCapability.CONFIRM)
        if transaction.amount >= 0 or cost.property_id != account.property_id:
            raise HTTPException(422, 'Kostenposition und ausgehender Umsatz müssen zum selben Objekt gehören.')
        if retry:
            return transaction, []
        if cost.status != 'confirmed' or cost.superseded_by_id is not None:
            raise HTTPException(409, 'Bitte eine aktuelle bestätigte Kostenposition wählen.')
        remaining = (await costs.bank_open_amounts([cost.id]))[cost.id]
        if remaining is None:
            raise HTTPException(404, 'Kostenposition nicht gefunden.')
        if -transaction.amount > remaining:
            raise HTTPException(409, 'Der Umsatz überschreitet den offenen Betrag der Kostenposition. Bitte laden Sie die Kostenpositionen neu.')
        transaction.cost_entry_id = cost.id
        transaction.status = 'ZUGEORDNET'
        await self._transactions.update(transaction)
        await AuditRepository(self._session, self._org_id).create(AuditEvent(
            actor_user_id=self._user_id, entity_type='cost_entry', entity_id=cost.id,
            action='cost_entry.bank_transaction_assigned', payload_diff={'bank_transaction_id': str(transaction.id)}))
        return transaction, []

    async def _validate_target(self, account, line):
        if line["payment_type"] == "RUECKLAGENENTNAHME":
            return
        start = date(line["period_year"], line["period_month"], 1)
        end = date(start.year, start.month, monthrange(start.year, start.month)[1])
        if line.get("lease_agreement_id") is not None:
            lease = await LeaseAgreementRepository(self._session, self._org_id).get_by_id(line["lease_agreement_id"])
            if lease is None:
                raise HTTPException(404, "Mietvertrag nicht gefunden.")
            profile_id = line.get("tenant_profile_id") or lease.tenant_profile_id
            if await TenantProfileRepository(self._session, self._org_id).get_by_id(profile_id) is None:
                raise HTTPException(404, "Mieter nicht gefunden.")
            unit = await UnitRepository(self._session, self._org_id).get_by_id(lease.unit_id)
            if unit is None:
                raise HTTPException(404, "Einheit nicht gefunden.")
            if unit.property_id != account.property_id or profile_id != lease.tenant_profile_id:
                raise HTTPException(422, "Mietvertrag, Mieter und Bankkonto müssen zusammengehören. Bitte wählen Sie einen Mietvertrag aus dem Objekt des Bankkontos und den Mieter dieses Vertrags.")
            if lease.valid_from > end or lease.valid_to is not None and lease.valid_to <= start:
                raise HTTPException(422, "Der Zahlungsmonat liegt außerhalb der Laufzeit des Mietvertrags. Bitte wählen Sie einen anderen Monat oder Mietvertrag.")
            line["tenant_profile_id"] = profile_id
        elif line.get("owner_profile_id") is not None:
            owners = OwnerProfileRepository(self._session, self._org_id)
            if await owners.get_by_id(line["owner_profile_id"]) is None:
                raise HTTPException(404, "Eigentümer nicht gefunden.")
            eligible = await owners.matching_targets(account.property_id, start, end)
            if not any(owner.id == line["owner_profile_id"] for owner, _ in eligible):
                raise HTTPException(422, "Der Eigentümer gehört im Zahlungsmonat nicht zum Objekt des Bankkontos. Bitte prüfen Sie Eigentümer und Monat.")

    async def assign(self, transaction_id, lines):
        await self._context().lock_inputs()
        transaction, account = await self._pending_transaction(transaction_id)
        if sum((line["amount"] for line in lines), Decimal("0.00")) != abs(transaction.amount):
            raise HTTPException(422, "Die Teilbeträge müssen zusammen genau dem Betrag des Bankumsatzes entsprechen.")
        context = self._context()
        scope_id = await context.enter(account, capability=ScopeCapability.PREPARE)
        if scope_id is not None:
            sphere = await AuthorizationService(self._session, AuthContext(
                self._user_id, self._org_id, "live database role required")).require(scope_id, ScopeCapability.CONFIRM)
            if sphere.scope_type not in {"MIET", "WEG"}:
                raise HTTPException(422, "Dieser Abrechnungskreis unterstützt keine Bankzuordnung.")
            if transaction.value_date < sphere.valid_from or sphere.valid_to is not None and transaction.value_date > sphere.valid_to:
                raise HTTPException(422, "Das Wertstellungsdatum liegt außerhalb des Zeitraums des Abrechnungskreises.")
            for line in lines:
                tenant_line = line["payment_type"] in TENANT_TYPES or line.get("lease_agreement_id") is not None
                if tenant_line != (sphere.scope_type == "MIET"):
                    raise HTTPException(422, "Zahlungstyp oder Zielart passt nicht zum Abrechnungskreis des Bankkontos. Bitte prüfen Sie beide Angaben.")
                start = date(line["period_year"], line["period_month"], 1)
                end = date(start.year, start.month, monthrange(start.year, start.month)[1])
                if end < sphere.valid_from or sphere.valid_to is not None and start > sphere.valid_to:
                    raise HTTPException(422, "Der Zahlungsmonat liegt außerhalb des Zeitraums des Abrechnungskreises.")
        payments = PaymentService(self._session, self._org_id, self._user_id)
        for line in lines:
            await self._validate_target(account, line)
            validate_payment_counterparty(
                line["payment_type"], line.get("tenant_profile_id"), line.get("owner_profile_id"),
            )
            # Every unit is checked before the first payment is created, so a refused line books nothing of the split.
            await payments.require_payment_unit(
                payment_type=line["payment_type"], owner_profile_id=line.get("owner_profile_id"),
                property_id=account.property_id, unit_id=line.get("unit_id"))
        assigned = []
        for line in lines:
            payment = await payments.create_draft(
                **line, bank_account_id=account.id, bank_transaction_id=transaction.id,
                direction="IN" if transaction.amount > 0 else "OUT", value_date=transaction.value_date)
            needs_evidence = payment.payment_type == 'RUECKLAGENENTNAHME' and not (
                payment.reserve_cost_entry_id and payment.reserve_register_entry_id)
            if not needs_evidence:
                payment = await payments.book(payment.id)
            assigned.append((payment, payment_account_type_warning(payment.payment_type, account.account_type)))
        transaction.status = "ZUGEORDNET"
        await self._transactions.update(transaction)
        return transaction, assigned

    async def ignore(self, transaction_id):
        transaction, account = await self._pending_transaction(transaction_id)
        await self._context().enter(account, capability=ScopeCapability.PREPARE)
        transaction.status = "IGNORIERT"
        await self._transactions.update(transaction)
        return transaction
