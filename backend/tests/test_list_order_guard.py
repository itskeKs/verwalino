"""Unpaged lists come back in a stated order, and names sort in German order (#1538).

Static checks over `app/`: a new place fails here until it orders its rows or says why it need not.
"""
import ast
import inspect
import re
from pathlib import Path

import pytest

from app.repositories.base import TenantRepository

pytestmark = pytest.mark.no_db
APP = Path(__file__).resolve().parents[1] / "app"
NAMES = {"name", "label", "title", "topic", "number", "last_name", "first_name", "company_name",
         "display_name", "meter_number", "recipient_name", "unit_number", "property_name"}

# Functions that fetch rows without ORDER BY, by the reason their row order reaches no list.
UNORDERED = {
    "looked up by key or used as a set": """
        api/ownership.py:_correctors
        api/persons.py:_outputs
        api/users.py:user_roles
        diagnostics.py:collect_database
        repositories/bank_transaction_repo.py:BankTransactionRepository.existing_import_hashes
        repositories/cost_entry_repo.py:CostEntryRepository.bank_open_amounts
        repositories/cost_entry_repo.py:CostEntryRepository.readable_ids
        repositories/coverage_declaration_repo.py:CoverageDeclarationRepository.owner_ids
        repositories/declaration_import_repo.py:DeclarationImportRepository.page_reading_counts
        repositories/dsgvo_repo.py:DsgvoRepository._ids
        repositories/register_entry_repo.py:RegisterEntryRepository.resolution_results
        repositories/settlement_repo.py:SettlementRunRepository.owner_profiles_for_property
        repositories/unit_repo.py:UnitRepository.list_by_ids
        repositories/unit_repo.py:UnitRepository.list_numbers_by_property
        services/intake_service.py:IntakeService.require_parents
        services/weg_statement_resolution.py:resolution_links
        workers/declaration_import.py:DeclarationImportWorker.schema_ready
    """,
    "extra lookups beside a page that page_rows or a database function has ordered": """
        api/accounting_scopes.py:page_grants
        api/owner_profiles.py:page_owners
        api/person_data_domains.py:page_grants
        api/property_data_domains.py:page_grants
        services/property_source_admission_review_service.py:PropertySourceAdmissionReviewService.pending
        services/property_source_classification_service.py:PropertySourceClassificationService.pending
        services/scope_payment_reconciliation_service.py:ScopePaymentReconciliationService.preview
    """,
    "input of a computation, check or write": """
        admin_cli.py:quota_recount
        organization_deletion.py:retry_file_cleanup
        repositories/bank_account_repo.py:BankAccountRepository.list_by_property
        repositories/bank_transaction_repo.py:BankTransactionRepository.import_rows
        repositories/declaration_candidate_repo.py:DeclarationCandidateRepository.replace_for_import
        repositories/declaration_import_repo.py:DeclarationImportRepository.load_page_readings
        repositories/declaration_import_repo.py:DeclarationImportRepository.close_running_runs_for_import
        repositories/dunning_notice_repo.py:DunningNoticeRepository.highest_unit_item_demand_count
        repositories/dunning_settings_repo.py:DunningSettingsRepository.save
        repositories/fristen_repo.py:FristenRepository.confirmed_cost_periods
        repositories/fristen_repo.py:FristenRepository.finalized_runs
        repositories/fristen_repo.py:FristenRepository.all_leases
        repositories/fristen_repo.py:FristenRepository.finalized_plan_years
        repositories/fristen_repo.py:FristenRepository.finalized_plans
        repositories/lease_agreement_repo.py:LeaseAgreementRepository.end_credit_inputs
        repositories/payment_repo.py:PaymentRepository.derived_for_nk_for_lease
        repositories/payment_repo.py:PaymentRepository.derived_for_hausgeld
        repositories/property_knowledge_repo.py:PropertyKnowledgeRepository._supersede_and_insert_fact_source
        repositories/reserve_ledger_repo.py:ReserveLedgerRepository.chain_members
        repositories/reserve_ledger_repo.py:ReserveLedgerRepository.funded_amounts
        repositories/reserve_ledger_repo.py:ReserveLedgerRepository.cash_plans_on
        repositories/weg_dunning_fee_repo.py:WegDunningFeeRepository.save
        repositories/weg_payment_year_repo.py:WegPaymentYearRepository.payment_record
        repositories/weg_payment_year_repo.py:WegPaymentYearRepository.takeback_facts
        repositories/weg_payment_year_repo.py:WegPaymentYearRepository.late_booking_facts
        repositories/weg_payment_year_repo.py:WegPaymentYearRepository._periods
        services/dashboard_kpi_service.py:DashboardKpiService.monthly
        services/organization_deletion_service.py:scrub_retained_payloads
        services/organization_import_service.py:import_organization
        services/payment_service.py:PaymentService.record_blocks
        services/special_levy_service.py:SpecialLevyService.follow_ownership
    """,
    "ordered by the repository's base query": """
        repositories/meter_repo.py:MeterRepository.list_by_property
        repositories/meter_repo.py:MeterRepository.list_by_unit
        repositories/meter_repo.py:MeterRepository.list_by_property_and_unit
    """,
    "no route lists it": """
        repositories/organization_repo.py:OrganizationRepository.list_all
    """,
}

# SQL that orders a name by the database's default order.
BYTE_ORDER = {
    "repositories/settlement_repo.py:Unit.number": "input order of the computations: it hands out spare cents (ADR-0005)",
    "repositories/reserve_ledger_repo.py:u.number": "picks one unit for a refusal message",
}

# Python sorts by a name: the order inside frozen statements, plans and reports.
FROZEN_SORTS = {
    "engine/snapshot.py:build_asset_report_payload",
    "engine/snapshot.py:build_plan_snapshot_payload",
    "engine/snapshot.py:build_weg_snapshot_payload",
    "engine/vermoegensbericht.py:build_vermoegensbericht",
    "engine/weg.py:compute_weg_jahresabrechnung",
    "engine/wirtschaftsplan.py:compute_wirtschaftsplan",
}


def _trees():
    for path in sorted(APP.rglob("*.py")):
        source = path.read_text()
        yield path.relative_to(APP).as_posix(), source, ast.parse(source)


def _functions(node, prefix=()):
    for child in ast.iter_child_nodes(node):
        named = isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        path = (*prefix, child.name) if named else prefix
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield ".".join(path), child
        yield from _functions(child, path)


def _method_calls(node, *names):
    return (call for call in ast.walk(node) if isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute) and call.func.attr in names)


def test_list_all_cannot_be_called_without_an_order():
    with pytest.raises(TypeError):
        inspect.signature(TenantRepository.list_all).bind(None)
    bare = [f"{file}:{call.lineno}" for file, _, tree in _trees()
            for call in _method_calls(tree, "list_all") if not call.args]
    assert bare == []


def test_every_row_fetch_is_ordered_or_says_why_not():
    unordered = set()
    for file, source, tree in _trees():
        for name, function in _functions(tree):
            body = ast.get_source_segment(source, function)
            if any(_method_calls(function, "all", "fetchall", "scalars")) and not re.search("order_by|ORDER BY", body):
                unordered.add(f"{file}:{name}")
    listed = {site for sites in UNORDERED.values() for site in sites.split()}
    assert sorted(unordered - listed) == [], "order these rows, or list the function above with the reason"
    assert sorted(listed - unordered) == [], "ordered or gone: remove it from the list above"


def test_sql_orders_names_by_the_german_key():
    found = set()
    for file, _, tree in _trees():
        for call in _method_calls(tree, "order_by"):
            for argument in call.args:
                column = argument.func.value if isinstance(argument, ast.Call) and isinstance(
                    argument.func, ast.Attribute) and argument.func.attr in ("asc", "desc") else argument
                if isinstance(column, ast.Attribute) and column.attr in NAMES:
                    found.add(f"{file}:{ast.unparse(column)}")
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                for clause in node.value.split("ORDER BY")[1:]:
                    for term in re.split(r"\bLIMIT\b|\bOFFSET\b|\bFOR\b|\)", clause)[0].split(","):
                        words = term.split()
                        if words and words[0].split(".")[-1] in NAMES and "COLLATE" not in words:
                            found.add(f"{file}:{words[0]}")
    assert sorted(found) == sorted(BYTE_ORDER)


def test_python_sorts_do_not_order_names_by_code_point():
    found = set()
    for file, _, tree in _trees():
        for name, function in _functions(tree):
            for call in (node for node in ast.walk(function) if isinstance(node, ast.Call)):
                if ast.unparse(call.func).split(".")[-1] in ("sorted", "sort") and any(
                        isinstance(node, ast.Attribute) and node.attr in NAMES
                        or isinstance(node, ast.Constant) and node.value in NAMES
                        for keyword in call.keywords if keyword.arg == "key" for node in ast.walk(keyword.value)):
                    found.add(f"{file}:{name}")
    assert sorted(found) == sorted(FROZEN_SORTS)
