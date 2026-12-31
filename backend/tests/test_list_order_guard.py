"""Unpaged lists come back in a stated order, and names sort in German order (#1538).

Static checks over `app/`. A sort key passes only when the check can follow it to what it orders by: a key that it cannot
follow fails like a wrong one, until the place is listed here with its reason. What the checks cannot see stands in
`docs/operations/selector-pages.md`.
"""
import ast
import builtins
import re
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import NamedTuple

import pytest
from sqlalchemy import String
from sqlalchemy.dialects import postgresql

from app.models.base import Base
from app.models.person import Person
from app.models.vendor import Vendor
from app.repositories.lease_agreement_repo import tenant_name_order
from app.repositories.pagination import german_order
from app.repositories.person_repo import BLANKS, MERGE_SEPARATOR, person_name_order

pytestmark = pytest.mark.no_db
APP = Path(__file__).resolve().parents[1] / "app"
TEXTS = {column.name for table in Base.metadata.tables.values() for column in table.c if isinstance(column.type, String)}
# Text columns that hold a code, a key or a digest: nobody looks a row up by reading down a list of them.
CODES = set("""
    account_type code entity_type field_key field_path key mode model model_name payment_type period printed_page quote relation_type
    request_key result role run_type section section_ref sequence_type severity source source_kind stage status subject_kind
    tenant_apportionable value_fingerprint
""".split())
# Keys whose text holds what a user reads, such as the number of a unit („unit:10“): their text order is no order of that,
# so like an id they may end an order but not start it.
READ_KEYS = {"stable_key", "subject_key"}
# Every other text column of the models counts as a name, and so do two fields that only the answers have.
NAMES = TEXTS - CODES - READ_KEYS | {"property_name", "unit_number"}
# What raw SQL orders by beside the columns of the models: tables without a model, functions and the catalog. No names.
UNMODELLED = set("""
    assented_at attnum data document entity field_name kind ord ordinality relname revision_number sequence until_date
""".split())
COLUMNS = {column.name for table in Base.metadata.tables.values() for column in table.c} | NAMES | UNMODELLED

# Functions that fetch rows of a statement without ORDER BY, by the reason their row order reaches no list; `:2` counts
# such statements where a function has more than one, so a new one beside them fails.
UNORDERED = {
    "looked up by key or used as a set": """
        api/ownership.py:_correctors
        api/persons.py:_outputs
        api/users.py:user_roles
        diagnostics.py:collect_database:4
        repositories/bank_transaction_repo.py:BankTransactionRepository.existing_import_hashes
        repositories/cost_entry_repo.py:CostEntryRepository.bank_open_amounts
        repositories/cost_entry_repo.py:CostEntryRepository.counted_entry_ids
        repositories/cost_entry_repo.py:CostEntryRepository.readable_ids
        repositories/coverage_declaration_repo.py:CoverageDeclarationRepository.owner_ids
        repositories/coverage_declaration_repo.py:CoverageDeclarationRepository.bank_accounts
        repositories/coverage_declaration_repo.py:CoverageDeclarationRepository.unit_owners
        repositories/declaration_import_repo.py:DeclarationImportRepository.page_reading_counts
        repositories/dsgvo_repo.py:DsgvoRepository._ids
        repositories/fristen_repo.py:FristenRepository.levy_unit_starts
        repositories/reserve_ledger_repo.py:ReserveLedgerRepository.display_entries:2
        repositories/reserve_ledger_repo.py:ReserveLedgerRepository.hausgeld_shares:2
        repositories/reserve_ledger_repo.py:ReserveLedgerRepository.owner_units:2
        repositories/reserve_ledger_repo.py:ReserveLedgerRepository.restored_costs
        repositories/reserve_ledger_repo.py:ReserveLedgerRepository.restored_history:3
        repositories/reserve_ledger_repo.py:ReserveLedgerRepository.statements_missing_entries
        repositories/reserve_ledger_repo.py:ReserveLedgerRepository.takeable_entries
        repositories/register_entry_repo.py:RegisterEntryRepository.resolution_results
        repositories/settlement_repo.py:SettlementRunRepository.owner_profiles_for_property
        repositories/unit_repo.py:UnitRepository.list_by_ids
        repositories/unit_repo.py:UnitRepository.list_numbers_by_property
        repositories/weg_cost_payment_repo.py:WegCostPaymentRepository.community_accounts
        repositories/weg_cost_payment_repo.py:WegCostPaymentRepository.current_cost_of
        services/access_coverage_labels.py:record_names:2
        services/intake_service.py:IntakeService.require_parents
        services/organization_export_service.py:visible_snapshot
        services/organization_import_service.py:foreign_keys
        services/person_data_domain_service.py:PersonDataDomainService.shown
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
        organization_deletion.py:retry_file_cleanup:3
        repositories/bank_account_repo.py:BankAccountRepository.list_by_property
        repositories/bank_transaction_repo.py:BankTransactionRepository.import_rows
        repositories/cost_entry_repo.py:CostEntryRepository.confirmed_chain_members
        repositories/declaration_evaluation_repo.py:DeclarationEvaluationRepository.read:7
        repositories/declaration_import_repo.py:DeclarationImportRepository.load_page_readings
        repositories/declaration_import_repo.py:DeclarationImportRepository.close_running_runs_for_import
        repositories/dunning_notice_repo.py:DunningNoticeRepository.highest_unit_item_demand_count
        repositories/fristen_repo.py:FristenRepository.confirmed_cost_periods
        repositories/fristen_repo.py:FristenRepository.finalized_runs
        repositories/fristen_repo.py:FristenRepository.all_leases
        repositories/fristen_repo.py:FristenRepository.finalized_plan_years
        repositories/fristen_repo.py:FristenRepository.finalized_plans
        repositories/lease_agreement_repo.py:LeaseAgreementRepository.end_credit_inputs
        repositories/payment_repo.py:PaymentRepository.derived_for_nk_for_lease
        repositories/payment_repo.py:PaymentRepository.derived_for_hausgeld
        repositories/payment_repo.py:PaymentRepository.list_outside_scope_for_lease
        repositories/property_knowledge_repo.py:PropertyKnowledgeRepository._supersede_and_insert_fact_source
        repositories/reserve_ledger_repo.py:ReserveLedgerRepository.chain_members:2
        repositories/reserve_ledger_repo.py:ReserveLedgerRepository.funded_amounts
        repositories/reserve_ledger_repo.py:ReserveLedgerRepository.cash_plans_on:2
        repositories/reserve_ledger_repo.py:ReserveLedgerRepository.restored_contribution_limits:2
        repositories/settlement_repo.py:SettlementRunRepository.frozen_advance_windows
        repositories/weg_payment_year_repo.py:WegPaymentYearRepository.takeback_facts
        repositories/weg_payment_year_repo.py:WegPaymentYearRepository.late_booking_facts
        repositories/weg_payment_year_repo.py:
        repositories/weg_payment_year_repo.py:WegPaymentYearRepository._periods
        services/dashboard_kpi_service.py:DashboardKpiService.monthly:4
        services/organization_deletion_service.py:run_deletion:5
        services/organization_deletion_service.py:scrub_retained_payloads:2
        services/organization_import_service.py:import_organization:2
        services/payment_service.py:PaymentService.record_blocks
        services/special_levy_service.py:SpecialLevyService.follow_ownership:2
    """,
    "no route lists it": """
        repositories/organization_repo.py:OrganizationRepository.list_all
    """,
    "an HTTP request, no query": """
        declarations/provider_runtime.py:ProviderClient._request
    """,
}

# `place key` of the SQL that orders a name by the database's default order, or by a key that the guard cannot follow.
BYTE_ORDER = {
    "repositories/settlement_repo.py:SettlementRunRepository.units_for_property Unit.number":
        "input order of the computations: it hands out spare cents (ADR-0005)",
    "repositories/reserve_ledger_repo.py:ReserveLedgerRepository.unsupported_contribution_unit u.number":
        "picks one unit for a refusal message",
    "operator_notice.py:run u.email": "one mail after the other",
}

# Python sorts by a name, or by a key that the guard cannot follow, with the reason the code-point order stays.
FROZEN_SORTS = {
    "declarations/share_total.py:_ordered_units": "refusal messages use unit number length, then printed text (#1594)",
    "declarations/units.py:_groups": "a fixed order of the unit rows, whatever order the answers came in",
    "declarations/units.py:_unnumbered": "unit rows by page, then by what they quote there and state",
    "engine/snapshot.py:build_asset_report_payload": "the frozen asset report and its checksum",
    "engine/snapshot.py:build_plan_snapshot_payload": "the frozen economic plan and its checksum",
    "engine/snapshot.py:build_weg_snapshot_payload": "the frozen annual statement and its checksum",
    "engine/vermoegensbericht.py:build_vermoegensbericht": "the lines of the frozen asset report",
    "engine/weg.py:compute_weg_jahresabrechnung": "the lines of the frozen annual statement, which hands out spare cents",
    "engine/weg.py:_block_results": "the unit results of the frozen annual statement",
    "engine/weg.py:_require_levy_owners": "picks one unit for a refusal message",
    "engine/wirtschaftsplan.py:compute_wirtschaftsplan": "the lines of the frozen economic plan, which hands out spare cents",
    "services/dunning_service.py:DunningService._owner_persons": "the issued letter of a unit freezes its owners in this order",
    "services/dunning_service.py:DunningService._require_one_group": "items by due day; the key uses a function of another file",
    "services/dunning_service.py:DunningService._require_database_owners": "items by due day, as above",
    "services/organization_import_service.py:refuse_held_addresses": "picks one sign-in address for a refusal message",
    "services/organization_deletion_service.py:payload_scrubber": "alternatives of one search pattern",
    "services/payment_service.py:PaymentService._ownership_refusal": "picks one unit for a refusal message",
    "engine/payment_record.py:_of_type": "payments by day; the key is a function of another file",
    "engine/payment_record.py:_block_entries": "the rounding entry last",
    "engine/dunning.py:_allocate_type": "claims by due day, looked up in what the caller passes",
    "engine/mietkonto.py:_set_off_surplus": "claims by due day, looked up in what the caller passes",
    "services/economic_plan_service.py:EconomicPlanService._previous_proposal": "cost categories by their own position and code",
    "declarations/pipeline.py:_merge_inventory": "documents by key; what follows only makes the order total",
    "diagnostics.py:collect_database": "table names in a support report",
}

# Orders that start with an id or a key of `READ_KEYS`: stable, but in no order that a reader can follow.
ID_ORDERS = {
    "looked up by key, used as a set or summed up": """
        repositories/accounting_scope_repo.py:AccountingScopeRepository.units
        repositories/commercial_preallocation_repo.py:CommercialPreallocationRepository.for_costs
        repositories/cost_entry_repo.py:CostEntryRepository.cost_entries_with_categories
        repositories/declaration_import_repo.py:DeclarationImportRepository.document_titles
        repositories/declaration_review_repo.py:DeclarationReviewRepository.graph_candidates
        repositories/economic_plan_repo.py:EconomicPlanRepository.prior_year_sources
        repositories/reserve_ledger_repo.py:ReserveLedgerRepository.plans
        repositories/unit_household_repo.py:UnitHouseholdRepository.for_units
        services/context_candidate_service.py:ContextCandidateService.discover
        services/weg_statement_resolution.py:resolution_recipients
    """,
    "rows of a digest": """
        repositories/coverage_declaration_repo.py:CoverageDeclarationRepository.source_revision
        services/dunning_batch_service.py:DunningBatchService.preview
        services/exception_service.py:ExceptionService.completion
    """,
    "words of a search text": """
        repositories/property_knowledge_repo.py:PropertyKnowledgeRepository._refresh_rule_search_text
    """,
    "order of the row locks, the writes and the spare cents": """
        repositories/declaration_review_repo.py:DeclarationReviewRepository.lock_candidates
        repositories/declaration_review_repo.py:DeclarationReviewRepository.lock_all_candidates
        repositories/declaration_review_repo.py:DeclarationReviewRepository.lock_evidence_for
        repositories/property_knowledge_repo.py:PropertyKnowledgeRepository.apply_existing
        repositories/property_repo.py:PropertyRepository.list_effective_rules
        repositories/property_repo.py:PropertyRepository.list_assignments
        repositories/property_repo.py:PropertyRepository.list_document_relations
        repositories/unit_repo.py:UnitRepository.list_by_property_for_update
        services/special_levy_service.py:SpecialLevyService.create
        services/special_levy_service.py:SpecialLevyService._due_date_owners
        services/special_levy_service.py:SpecialLevyService._move
    """,
    "one organization after the other": """
        operator_notice.py:run
        organization_deletion.py:run
        workers/declaration_import.py:DeclarationImportWorker._organization_ids
        workers/invoice_extraction.py:organization_ids
        workers/workflow_runner.py:main.organization_ids
    """,
    "the caller puts the rows in name order: BankImportService its targets, LetterService the letters it wrote": """
        repositories/owner_profile_repo.py:OwnerProfileRepository.matching_targets
        services/bank_import_service.py:BankImportService._suggestions
        services/letter_service.py:LetterService.issue
    """,
    "passages of a document without a name; stable, a page order is not decided": """
        repositories/declaration_review_repo.py:DeclarationReviewRepository.evidence_for
    """,
    "a paged list whose cursor is the id": """
        api/financial_input_coverage.py:source_options
    """,
    "no page shows them": """
        repositories/property_knowledge_query_repo.py:PropertyKnowledgeQueryRepository.list_rule_relations
    """,
    "no route lists it": """
        repositories/declaration_candidate_repo.py:DeclarationCandidateRepository.list_by_import
    """,
}

# Routes that call a repository function listed above: the exemption of the function holds only for what they do with its rows.
ROUTES = {
    "read by the id of a cost entry": """
        api/cost_entries.py:_to_out_with_coverage CostEntryRepository.bank_open_amounts
        api/cost_entries.py:_to_out_with_coverage CostEntryRepository.counted_entry_ids
        api/cost_entries.py:get_cost_entry CostEntryRepository.bank_open_amounts
        api/cost_entries.py:get_cost_entry CostEntryRepository.counted_entry_ids
        api/cost_entries.py:list_cost_entries CostEntryRepository.bank_open_amounts
        api/cost_entries.py:list_cost_entries CostEntryRepository.counted_entry_ids
    """,
    "read by the id of a resolution": "api/meetings.py:_entries_out RegisterEntryRepository.resolution_results",
    "ordered by name before the answer": "api/weg_settlements.py:input_owners CoverageDeclarationRepository.owner_ids",
    "a field of that name, no call": "api/financial_input_coverage.py:attest CoverageDeclarationRepository.source_revision",
    "sums the shares of the units": """
        api/properties.py:confirm_mea_scale UnitRepository.list_by_property_for_update
        api/units.py:update_unit UnitRepository.list_by_property_for_update
    """,
    "units of a scope, read as a set": "api/accounting_scopes.py:scope_detail AccountingScopeRepository.units",
    "reads a file": "api/organizations.py:_export_response.chunks DeclarationEvaluationRepository.read",
}


ONE_ROW = {"first", "one", "one_or_none", "fetchone", "scalar", "scalar_one", "scalar_one_or_none", "rowcount"}
SAME_ROWS = {"mappings", "scalars", "unique", "tuples", "columns", "yield_per"}
# `unit_number_order` compares digit runs by value and letters by the database's default order.
GERMAN_KEYS = {"german_order", "unit_number_order", "tenant_name_order", "person_name_order"}
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
STRINGS = (ast.Constant, ast.JoinedStr, ast.BinOp)
FETCHES = ("execute", "scalars", "stream", "stream_scalars")
AGGREGATES = ("array_agg", "string_agg", "json_agg", "jsonb_agg")
FOLDS = {"casefold", "lower", "upper"}  # only text is folded, so a sort key that folds is a text in code-point order
GETTERS = {"getattr", "attrgetter", "itemgetter", "methodcaller"}  # what they read stands in a constant, or is not visible
TRUTHS = {"is_", "is_not", "in_", "not_in", "exists"}  # SQL methods that answer yes or no
DIRECTIONS = {"asc", "desc", "nulls_first", "nulls_last", "label", "cast"}  # SQL methods that keep what they are called on
NUMBERS = {"count", "sum", "avg", "similarity", "ts_rank_cd"}  # SQL functions that answer a number, whatever they read
SQL_WORDS = {"ASC", "DESC", "NULLS", "FIRST", "LAST", "IS", "NOT", "NULL", "AND", "OR", "CASE", "WHEN", "THEN", "ELSE", "END"}
VALUE_TYPES = (str, dict, list, tuple, set, int, datetime, Decimal)


class Passed(NamedTuple):
    """A parameter that its function orders by, so every call of the function states a sort key."""
    owner: str  # the class of the function, "" outside a class
    function: str
    parameter: str
    position: int | None  # among the positional arguments of a call; None: by keyword only
    many: bool  # `*parameter`
    optional: bool


def _called(call):
    return call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")


def _clean(sql):
    """SQL without its comments and without what stands in its literals."""
    return re.sub(r"'(?:[^']|'')*'|--[^\n]*|/\*.*?\*/", lambda found: "''" if found[0][0] == "'" else " ", sql, flags=re.S)


def _outer(sql):
    """SQL without what stands in parentheses."""
    while sql != (outer := re.sub(r"\([^()]*\)", " ", sql)):
        sql = outer
    return sql


def _terms(sql):
    """The terms of an ORDER BY whose SQL starts with `sql`."""
    depth, terms = 0, [""]
    for token in re.findall(r"\b(?:LIMIT|OFFSET|FOR|UNION|ROWS|RANGE)\b|.", sql, re.S):
        depth += (token == "(") - (token == ")")
        if depth < 0 or depth == 0 and len(token) > 1:
            break
        if token == "," and depth == 0:
            terms.append("")
        else:
            terms[-1] += token
    return terms


def _walk(node):
    """`ast.walk` without annotations, decorators and refusals, which compute nothing for a sort key."""
    if isinstance(node, ast.AST) and not isinstance(node, ast.Raise):
        yield node
        for field, value in ast.iter_fields(node):
            if field not in ("annotation", "returns", "decorator_list"):
                for part in value if isinstance(value, list) else [value]:
                    yield from _walk(part)


def _is_name(word):
    """Whether a variable, field or column is called like a name; `_unit_numbers` holds some, too."""
    return bool({word, word.strip("_"), word.strip("_").removesuffix("s")} & NAMES)


def _reads_name(part):
    """Whether `part` is a name: a column or variable called like one, or a text that it folds."""
    return (isinstance(part, ast.Attribute) and (part.attr in FOLDS or _is_name(part.attr))
            or isinstance(part, ast.Constant) and isinstance(part.value, str) and part.value.split(".")[-1] in NAMES
            or isinstance(part, ast.Name) and _is_name(part.id))


def _names_in(node):
    """Whether the expression `node` reads a name; a text that stands in the source is none."""
    return not isinstance(node, ast.Constant) and any(map(_reads_name, ast.walk(node)))


def _picked(element, position):
    """The part of the tuple `element` that the index or slice `position` reads; all of it where that is not visible."""
    if not isinstance(element, ast.Tuple):
        return element
    try:
        if isinstance(position, ast.Slice):
            bounds = (position.lower, position.upper, position.step)
            return ast.Tuple(element.elts[slice(*(bound and ast.literal_eval(bound) for bound in bounds))])
        return element.elts[ast.literal_eval(position)]
    except (IndexError, TypeError, ValueError):
        return element


class Module:
    """One source file and what the guard asks about it. What the scan cannot follow counts as unordered."""

    def __init__(self, file, source):
        self.file, self.tree = file, ast.parse(source)
        self.nodes = list(ast.walk(self.tree))
        self.parent = {child: node for node in self.nodes for child in ast.iter_child_nodes(node)}
        self.defined, self.imported = defaultdict(list), {}
        for node in self.nodes:
            if isinstance(node, (*FUNCTIONS, ast.ClassDef)):
                self.defined[node.name].append(node)
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                source = "." * node.level + (node.module or "") + "." if isinstance(node, ast.ImportFrom) else ""
                self.imported |= {alias.asname or alias.name.split(".")[0]: source + alias.name for alias in node.names}

    def calls(self, *names):
        return [node for node in self.nodes if isinstance(node, ast.Call) and (not names or _called(node) in names)]

    def ancestors(self, node):
        while node := self.parent.get(node):
            yield node

    def scope(self, node):
        return next((item for item in self.ancestors(node) if isinstance(item, FUNCTIONS)), self.tree)

    def place(self, node):
        names = [item.name for item in self.ancestors(node) if isinstance(item, (ast.ClassDef, *FUNCTIONS))]
        return f"{self.file}:{'.'.join(reversed(names))}"

    def values(self, name):
        """What the variable read at `name` was assigned before it in its function, else in the module; last first."""
        for scope in (self.scope(name), self.tree):
            found = [node for node in ast.walk(scope) if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value
                     and self.scope(node) is scope and any(isinstance(target, ast.Name) and target.id == name.id
                                                           for target in getattr(node, "targets", None) or [node.target])
                     and (scope is not self.scope(name) or node.end_lineno < name.lineno)]
            if found:
                return [node.value for node in sorted(found, key=lambda node: node.lineno, reverse=True)]
        return []

    def passed(self, function, parameter):
        """(the parameter as its callers fill it, its default)."""
        spec, holder = function.args, self.parent[function]
        listed = [arg.arg for arg in (*spec.posonlyargs, *spec.args)]
        defaults = dict(zip(listed[len(listed) - len(spec.defaults):], spec.defaults))
        defaults |= {arg.arg: default for arg, default in zip(spec.kwonlyargs, spec.kw_defaults) if default}
        many = getattr(spec.vararg, "arg", None) == parameter
        position = len(listed) if many else listed.index(parameter) if parameter in listed else None
        method = isinstance(holder, ast.ClassDef)
        if position is not None and method and "staticmethod" not in map(ast.unparse, function.decorator_list):
            position -= 1  # `self` is not among the arguments of a call
        optional = many or parameter in defaults or getattr(spec.kwarg, "arg", None) == parameter
        return Passed(holder.name if method else "", function.name, parameter, position, many, optional), defaults.get(parameter)

    def bound(self, name):
        """What the variable read at `name` can hold, from the nearest function or the module that binds it: the values assigned
        or added to it, `Passed` for a parameter, None for what is not visible, such as a loop or a part of a tuple."""
        for scope in (*(item for item in self.ancestors(name) if isinstance(item, (*FUNCTIONS, ast.Lambda))), self.tree):
            found = []
            if scope is not self.tree and name.id in {arg.arg for arg in ast.walk(scope.args) if isinstance(arg, ast.arg)}:
                found = [None] if isinstance(scope, ast.Lambda) else [part for part in self.passed(scope, name.id) if part]
            for item in ast.walk(scope):
                if isinstance(item, ast.Name) and item.id == name.id and self.scope(item) is scope:
                    user = self.parent[item]
                    if isinstance(item.ctx, ast.Store):
                        found.append(user.value if isinstance(user, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) else None)
                    elif isinstance(user, ast.Attribute) and user.attr in ("append", "extend", "insert"):
                        found.append(self.parent[user].args[-1] if isinstance(self.parent[user], ast.Call) else None)
            if found:
                return found
        return [None]

    def made(self, node):
        """The class of the object `node`, where this file shows that it is made of one: `Repo(db)` or a variable of it."""
        values = self.bound(node) if isinstance(node, ast.Name) else [node]
        classes = {_called(value) if isinstance(value, ast.Call) and _called(value) in CLASSES else None for value in values}
        return classes.pop() if len(classes) == 1 else None

    def may_call(self, attribute, owner):
        """Whether `attribute` can be the function of that name of the class `owner`, or one that inherits it."""
        made = self.made(attribute.value)
        return made is None or owner in _homes(made, attribute.attr)

    def reads_rows(self, node):
        """Whether the query result `node` is read as more than one row."""
        user = self.parent[node]
        if isinstance(user, ast.Await):
            return self.reads_rows(user)
        if isinstance(user, ast.Expr):
            return False
        if isinstance(user, ast.Attribute):
            return user.attr not in ONE_ROW and (user.attr not in SAME_ROWS or self.reads_rows(self.parent[user]))
        if isinstance(user, ast.Assign) and isinstance(user.targets[0], ast.Name):
            return any(self.reads_rows(name) for name in ast.walk(self.scope(node)) if isinstance(name, ast.Name)
                       and isinstance(name.ctx, ast.Load) and name.id == user.targets[0].id
                       and node in self.values(name)[:1])
        return True

    def ordered(self, node):
        """Whether the statement `node` ends in an ORDER BY of its own, on every way through its function."""
        if isinstance(node, ast.Name):
            scope = self.scope(node)
            state, assigned = self._ordered_at(scope.body, node, None)
            if assigned or scope is self.tree:
                return bool(state)
            return bool(self._ordered_at(self.tree.body, node, None)[0])
        if isinstance(node, ast.IfExp):
            return self.ordered(node.body) and self.ordered(node.orelse)
        if isinstance(node, ast.Call):
            name = _called(node)
            if name == "order_by":
                return any(map(self._states_key, node.args))
            if name == "text":
                return self.ordered(node.args[0])
            if isinstance(node.func, ast.Name) or getattr(node.func.value, "id", "") == "self":
                returns = self._returns(name)
                return bool(returns) and all(self.ordered(value) for value in returns)
            return name not in ("union", "union_all", "subquery", "cte") and self.ordered(node.func.value)
        if not isinstance(node, STRINGS):
            return False
        return bool(re.search(r"\bORDER\s+BY\b", _outer(_clean(self.sql(node))), re.I))

    def _returns(self, name):
        """What the functions called `name` in this file return."""
        return [item.value or ast.Constant(None) for function in self.defined[name] if isinstance(function, FUNCTIONS)
                for item in ast.walk(function) if isinstance(item, ast.Return)]

    def _states_key(self, key):
        """Whether an argument of `order_by` is a sort key: `None` is none, `*keys` only where this file shows some."""
        if not isinstance(key, ast.Starred):
            return not isinstance(key, ast.Constant) or bool(key.value)
        found = (self.values(key.value) if isinstance(key.value, ast.Name)
                 else self._returns(_called(key.value)) if isinstance(key.value, ast.Call) else [key.value])
        return bool(found) and all(isinstance(keys, (ast.Tuple, ast.List)) and bool(keys.elts) for keys in found)

    def _ordered_at(self, statements, name, state):
        """(state, assigned): whether the variable read at `name` is ordered there, None before it has a value."""
        around = set(self.ancestors(name))
        for statement in statements:
            here = statement in around
            if here and not around & {item for block in ("body", "handlers", "orelse", "finalbody")
                                      for item in getattr(statement, block, [])}:
                break  # read by the statement itself, or by the test or the source of a block
            if isinstance(statement, ast.If):
                branches = [statement.body, statement.orelse]
                if here:
                    branches = [branch for branch in branches if around.intersection(branch)]
                states = [self._ordered_at(branch, name, state)[0] for branch in branches
                          if here or not (branch and isinstance(branch[-1], (ast.Return, ast.Raise, ast.Continue)))]
                state = state if not states else None if all(item is None for item in states) else all(states)
            elif hasattr(statement, "body") and not isinstance(statement, (*FUNCTIONS, ast.ClassDef)):
                for block in ("body", "handlers", "orelse", "finalbody"):
                    inner = [item for part in getattr(statement, block, [])
                             for item in (part.body if isinstance(part, ast.ExceptHandler) else [part])]
                    state = self._ordered_at(inner, name, state)[0]
                    if around.intersection(inner):
                        break
            elif isinstance(statement, (ast.Assign, ast.AnnAssign, ast.AugAssign)) and statement.value:
                targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
                if any(isinstance(target, ast.Name) and target.id == name.id for target in targets):
                    adds = isinstance(statement, ast.AugAssign)
                    state = bool(adds and state) or self.ordered(statement.value)
            if here:
                break
        return state, state is not None

    def sql(self, node):
        """The text of a string expression; a part that is no string of this file reads as `{expression}`."""
        if isinstance(node, ast.Constant):
            return node.value if isinstance(node.value, str) else ""
        if isinstance(node, ast.JoinedStr):
            return "".join(self.sql(part) for part in node.values)
        if isinstance(node, ast.FormattedValue):
            return self.sql(node.value)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return self.sql(node.left) + self.sql(node.right)
        if isinstance(node, ast.Name) and len(values := self.values(node)) == 1 and isinstance(values[0], STRINGS):
            return self.sql(values[0])
        return f"{{{ast.unparse(node)}}}"

    def unordered(self):
        """Places that read rows of a statement without an order; `:2` follows a place with two such statements."""
        fetches = [(call, statement) for call in self.calls(*FETCHES) if self.reads_rows(call)
                   for statement in [*call.args, *(keyword.value for keyword in call.keywords
                                                   if keyword.arg in ("statement", "query"))][:1]]
        for call in self.calls("fetchall", "fetchmany"):  # a driver cursor: the statement is its last execute
            cursor = ast.unparse(call.func.value)
            ran = [item for item in self.calls("execute") if self.scope(item) is self.scope(call)
                   and ast.unparse(item.func.value) == cursor and item.lineno <= call.lineno]
            fetches += [(call, item.args[0]) for item in sorted(ran, key=lambda item: item.lineno)[-1:]]
        found = [call for call, statement in fetches if not self.ordered(statement)]
        places = Counter(map(self.place, [*found, *self._renamed(*FETCHES), *self._unordered_aggregates()]))
        return {place if count == 1 else f"{place}:{count}" for place, count in places.items()}

    def _renamed(self, *methods):
        """A function that is not called where it is named: what it is passed later is not visible."""
        for node in self.nodes:
            user, name = self.parent.get(node), getattr(node, "attr", getattr(node, "id", None))
            if (isinstance(node, (ast.Attribute, ast.Name)) and name in methods and getattr(user, "func", None) is not node
                    and (isinstance(node, ast.Attribute) or name in self.defined or name in self.imported)
                    and not (name in FETCHES and ast.unparse(node).startswith("self."))  # an attribute of the class, no session
                    or isinstance(node, ast.Constant) and node.value in methods
                    and isinstance(user, ast.Call) and _called(user) == "getattr"):
                yield node

    def _unordered_aggregates(self):
        """Lists that a statement builds inside one value without an order of their own."""
        for call in self.calls(*AGGREGATES):
            if not any(isinstance(part, ast.Call) and _called(part) == "aggregate_order_by" for part in call.args):
                yield call
        opened = rf"\b(?:{'|'.join(AGGREGATES)})\s*\(|\bARRAY\s*\(\s*(?=SELECT\b)"
        for node, sql in self.texts():
            for start in re.finditer(opened, sql, re.I):
                depth, end = 1, start.end()
                while depth and end < len(sql):
                    depth += (sql[end] == "(") - (sql[end] == ")")
                    end += 1
                if not re.search(r"\bORDER\s+BY\b", _outer(sql[start.end():end - 1]), re.I):
                    yield node

    def texts(self):
        """(node, SQL) of every string expression of the file but its docstrings."""
        for node in self.nodes:
            if isinstance(node, STRINGS) and not isinstance(self.parent[node], (ast.Expr, *STRINGS)):
                yield node, _clean(self.sql(node))

    def sql_orders(self):
        """(node, terms) of every ORDER BY in the SQL of the file."""
        for node, sql in self.texts():
            for clause in re.split(r"\bORDER\s+BY\b", sql, flags=re.I)[1:]:
                yield node, _terms(clause)

    def keys(self, node, seen=()):
        """(kind, text) of everything that the SQL sort key `node` orders by, through the variables, labels and functions of the file.

        `name`: a text column in the database's default order; `german`: a text in German order; `id`: also a key of
        `READ_KEYS`; `value`: any other
        column; `parameter`: whatever the caller passes (`Passed`); `unread`: this file does not show it."""
        text, unread = ast.unparse(node), [("unread", ast.unparse(node))]
        if node in seen:
            return []

        def of(*nodes):
            return [key for part in nodes for key in self.keys(part, (*seen, node))]

        def computed(*nodes):  # a constant is a value here, no column; without a column there is no order
            return of(*(part for part in nodes if not isinstance(part, ast.Constant))) or unread

        match node:
            case ast.Starred(value=part) | ast.UnaryOp(operand=part):
                return of(part)
            case ast.Tuple(elts=parts) | ast.List(elts=parts) | ast.BoolOp(values=parts):
                return of(*parts)
            case ast.IfExp(body=left, orelse=right):
                return of(left, right)
            case ast.BinOp(left=left, right=right):
                return computed(left, right)
            case ast.Compare():
                return [("value", text)]
            case ast.Constant(value=str(sql)):
                return [key for term in _terms(sql) for key in self._term(term, (*seen, node))]
            case ast.Name():
                return [key for value in self.bound(node) for key in (
                    [("parameter", value)] if isinstance(value, Passed) else of(value) if value else unread)]
            case ast.Attribute(attr=name):
                root = node
                while isinstance(root, ast.Attribute):
                    root = root.value
                source = self.imported.get(root.id, "") if isinstance(root, ast.Name) and root.id not in ("self", "cls") else "."
                if name != "id" and source.startswith(("app.", ".")) and not source.startswith("app.models."):
                    return unread
                return self._column(name, text, (*seen, node))
            case ast.Call(func=function):
                name, owner = _called(node), getattr(function, "value", None)
                arguments = [*node.args, *(keyword.value for keyword in node.keywords)]
                source = self.imported.get(getattr(owner or function, "id", ""), "")
                if name in GERMAN_KEYS or name == "collate" and "GERMAN_COLLATION" in text:
                    return [("german", text)]
                if source == "sqlalchemy.func":
                    return [("value", text)] if name in NUMBERS else computed(*arguments)
                if source.startswith("sqlalchemy.") and owner is None:
                    if name in ("cast", "case"):
                        parts = node.args[:1] if name == "cast" else arguments
                        return computed(*(part.elts[1] if isinstance(part, ast.Tuple) else part for part in parts))
                    if name in ("literal", "null"):
                        return [("value", text)]
                    return of(*arguments) if name in (*DIRECTIONS, "collate", "text", "literal_column") else unread
                if owner is not None and name in TRUTHS:
                    return [("value", text)]
                if owner is not None and name in DIRECTIONS:
                    return of(owner)
                if name == "scalar_subquery":
                    while isinstance(getattr(owner, "func", None), ast.Attribute):
                        owner = owner.func.value
                    return of(*owner.args) if isinstance(owner, ast.Call) and _called(owner) == "select" else unread
                if not source and self._returns(name) and (owner is None or getattr(owner, "id", "") in ("self", "cls", *self.defined)):
                    return [key for key in of(*self._returns(name), *arguments)
                            if key[0] != "parameter" or key[1].function != name]
        return [("value", text)] if isinstance(node, ast.Constant) and node.value is not None else unread

    def _column(self, name, text, seen=()):
        """`keys` of the column or label `name`."""
        keys = [key for call in self.calls("label") if call.args and getattr(call.args[0], "value", None) == name
                for key in self.keys(call.func.value, seen)]
        if name == "id" or name.endswith("_id") or name in READ_KEYS:
            return [*keys, ("id", text)]
        return [*keys, *([("name" if name in NAMES else "value", text)] if name in COLUMNS else [])] or [("unread", text)]

    def _term(self, term, seen=()):
        """`keys` of one term of an ORDER BY in SQL."""
        if 'COLLATE "de-DE-x-icu"' in term:
            return [("german", term)]
        columns = re.sub(r'COLLATE\s+"[^"]*"', "", term)
        words = [(word[0], word[1]) for word in re.finditer(r"(?<![:\w])(?:\w+\.)?([a-z_]\w*)\b(?!\s*\()", columns, re.I)
                 if word[0].upper() not in SQL_WORDS]
        if not words or "{" in term or "->" in term:  # a position, a part of the string that is not visible, a field of a JSON value
            return [("unread", term.strip())]
        return [key for text, name in words for key in self._column(name, text, seen)]

    def _first(self, nodes):
        """`keys` of what can come first among the sort keys `nodes`."""
        for node in nodes:
            keys = self.keys(node)
            if isinstance(node, ast.Starred):
                holds = (self.bound(node.value) if isinstance(node.value, ast.Name)
                         else self._returns(_called(node.value)) if isinstance(node.value, ast.Call) else [node.value])
                lists = [part.elts for part in holds if isinstance(part, (ast.Tuple, ast.List))]
                keys = [key for elements in lists for key in self._first(elements)] or keys
            if keys:
                return keys
        return []

    def orders(self, passed=()):
        """(node, `keys` of what comes first, `keys` of the whole order) of every order that the file states: `order_by`, the order of
        an aggregate or a window, SQL text, and a call of a function that orders by what it is passed (`passed`)."""
        for call in self.calls():
            name = _called(call)
            stated = call.args[name == "aggregate_order_by":] if name in ("order_by", "aggregate_order_by", "within_group") else []
            stated = [*stated, *(keyword.value for keyword in call.keywords if keyword.arg == "order_by" or name == "order_by")]
            missing = []
            for to in sorted((item for item in passed if item.function == name), key=lambda item: item.position or 0):
                if isinstance(call.func, ast.Name) or self.may_call(call.func, to.owner):
                    given = self._given(call, to)
                    stated += given
                    missing += [] if given or to.optional else [("unread", f"{name}() without {to.parameter}")]
            if stated or missing:
                yield call, self._first(stated), [*missing, *(key for node in stated for key in self.keys(node))]
        for node, terms in self.sql_orders():
            yield node, self._term(terms[0]), [key for term in terms for key in self._term(term)]

    @staticmethod
    def _given(call, to):
        """The arguments that `call` passes to the parameter `to`."""
        given = [keyword.value for keyword in call.keywords if keyword.arg in (to.parameter, None)]
        if to.position is not None:
            given += [arg for arg in call.args[:to.position] if isinstance(arg, ast.Starred)]
            given += call.args[to.position:] if to.many else call.args[to.position:to.position + 1]
        return given

    def ordered_by_id(self, passed=()):
        """Places whose order can start with an id or a key of `READ_KEYS`: the same rows on every read, but in no order that a
        reader can follow."""
        return {self.place(node) for node, first, _ in self.orders(passed) if any(kind == "id" for kind, _ in first)}

    def byte_ordered(self, passed=()):
        """`place key` of the names that a query orders by the database's default, and of the keys that are not visible."""
        found = {f"{self.place(node)} {text}" for node, _, keys in self.orders(passed)
                 for kind, text in keys if kind in ("name", "unread")}
        return found | {f"{self.place(node)} {ast.unparse(self.parent[node])}"
                        for node in self._renamed("order_by", *(item.function for item in passed))}

    def calls_of(self, functions):
        """`place Class.function` of each use of `functions`; an object whose class this file does not show counts."""
        return {f"{self.place(node)} {name}" for name in functions for owner, function in [name.split(".")]
                for node in self.nodes if isinstance(node, ast.Attribute) and node.attr == function
                and self.may_call(node, owner)}

    def _additions(self, name, *methods):
        """The calls of `methods` on the variable read at `name`, in its function."""
        return [call for call in self.calls(*methods) if self.scope(call) is self.scope(name)
                and isinstance(call.func, ast.Attribute) and getattr(call.func.value, "id", "") == name.id]

    def entries(self, node):
        """(key, value) of the dictionary `node`, as far as this file shows them."""
        if isinstance(node, ast.DictComp):
            return [(node.key, node.value)]
        if isinstance(node, ast.Dict):
            return list(zip(node.keys, node.values))
        if not isinstance(node, ast.Name):
            return []
        stored = [(target.slice, item.value) for item in ast.walk(self.scope(node)) if isinstance(item, ast.Assign)
                  for target in item.targets if isinstance(target, ast.Subscript) and getattr(target.value, "id", "") == node.id]
        return [*(entry for value in self.values(node) for entry in self.entries(value)), *stored,
                *(call.args for call in self._additions(node, "setdefault") if len(call.args) == 2)]

    def elements(self, node):
        """The expressions of the elements of `node`, as far as this file shows how they are built."""
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
            return [node.elt]
        if isinstance(node, (ast.List, ast.Set, ast.Tuple)):
            return [found for part in node.elts for found in (self.elements(part.value) if isinstance(part, ast.Starred) else [part])]
        if isinstance(node, (ast.BinOp, ast.IfExp, ast.BoolOp)):
            return [found for part in ast.iter_child_nodes(node) if isinstance(part, ast.expr) for found in self.elements(part)]
        if isinstance(node, ast.Call):
            entries = self.entries(node.func.value) if _called(node) in ("items", "values", "keys") else []
            if entries:
                return [{"items": ast.Tuple([key, value]), "values": value, "keys": key}[_called(node)] for key, value in entries]
            return [found for part in node.args for found in self.elements(part)] if _called(node) in (
                "list", "set", "tuple", "dict", "frozenset", "reversed", "sorted") else []
        found = [key for key, _ in self.entries(node)]
        if isinstance(node, ast.Name):
            found += [part for value in self.values(node) if node.id not in ast.unparse(value) for part in self.elements(value)]
            found += [call.args[-1] for call in self._additions(node, "append", "add", "insert")]
            found += [part for call in self._additions(node, "extend", "update") for part in self.elements(call.args[0])]
        return found

    def _computes(self, node, key, seen, outside=True):
        """Every part of what `node` computes for the sort key `key`, with the functions of this file that it uses; None for one
        that this file does not show. `outside`: whether `node` belongs to the key, not to a dictionary that the key reads."""
        if node in seen:
            return
        seen.add(node)
        parts = [part for item in (node.body if isinstance(node, (*FUNCTIONS, ast.ClassDef)) else [node]) for part in _walk(item)]
        own = {part.arg for part in [*parts, *_walk(getattr(node, "args", None))] if isinstance(part, ast.arg)} | {"self", "cls"}
        own |= {part.id for part in parts if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Store)}
        for part in parts:
            if getattr(part, "id", "") in own:
                continue
            yield part
            used = part is key or getattr(self.parent[part], "func", None) is part
            follow = []
            if isinstance(part, ast.Name):
                follow = self.defined.get(part.id, [])
                if self.imported.get(part.id, "").startswith(("app.", ".")):
                    yield None
                if not follow and part.id not in self.imported and not hasattr(builtins, part.id):
                    values = self.bound(part)
                    follow = [value for value in values if isinstance(value, ast.Lambda)]
                    if outside and (used and not follow or not all(isinstance(value, ast.AST) for value in values)):
                        yield None
                    held = [value for value in values if isinstance(value, (ast.Call, ast.Await))]
                    for value in [*(value for _, value in self.entries(part)), *held]:
                        yield from self._computes(value, key, seen, outside=False)
            elif isinstance(part, ast.Attribute) and used:
                follow = self.defined.get(part.attr, [])
                if not follow and not any(hasattr(kind, part.attr) for kind in VALUE_TYPES) and self.imported.get(
                        getattr(part.value, "id", ""), "app.").startswith(("app.", ".")):
                    yield None
            elif isinstance(part, ast.Attribute) and part.attr in SHOWN:
                yield None
            elif isinstance(part, ast.Call) and (not isinstance(part.func, (ast.Name, ast.Attribute)) or _called(part) in GETTERS
                                                 and not any(isinstance(item, ast.Constant) for item in part.args)):
                yield None
            for item in follow:
                yield from self._computes(item, key, seen)

    def _takes_whole(self, key):
        """Whether the sort key `key` reads an element as it is, not one of its fields or positions."""
        if isinstance(key, ast.Call) and _called(key) in ("itemgetter", "attrgetter") or getattr(key, "id", "") == "len":
            return False
        functions = [key] if isinstance(key, ast.Lambda) else [item for item in (
            *self.defined.get(getattr(key, "id", getattr(key, "attr", "")), []), *(self.bound(key) if isinstance(key, ast.Name) else []))
            if isinstance(item, (*FUNCTIONS, ast.Lambda))]
        return not functions or any(
            isinstance(part, ast.Name) and part.id in [arg.arg for arg in function.args.args if arg.arg not in ("self", "cls")][:1]
            and isinstance(part.ctx, ast.Load) and getattr(self.parent[part], "value", None) is not part
            for function in functions for part in ast.walk(function))

    def _sorts_names(self, call):
        key = next((keyword.value for keyword in call.keywords if keyword.arg in ("key", None)), None)
        elements = self.elements(call.args[0] if call.args else call.func.value)
        if (key is None or self._takes_whole(key)) and any(map(_names_in, elements)):
            return True
        if key is None:
            return False
        parts = list(self._computes(key, key, set()))
        if None in parts or any(map(_reads_name, parts)):
            return True
        positions = [part.slice for part in parts if isinstance(part, ast.Subscript)
                     and (isinstance(part.slice, ast.Slice) or isinstance(getattr(part.slice, "value", None), int))]
        positions += key.args if isinstance(key, ast.Call) and _called(key) == "itemgetter" else []
        return any(_names_in(_picked(element, position)) for element in elements for position in positions)

    def sorted_by_name(self):
        """Places of the Python sorts whose order reaches a name, or a key that this file does not show."""
        renamed = [node for node in self.nodes if isinstance(node, ast.Name) and node.id == "sorted"
                   and getattr(self.parent[node], "func", None) is not node]
        return {self.place(node) for node in (*renamed, *self._renamed("sort"), *(
            call for call in self.calls("sorted", "sort") if self._sorts_names(call)))}


MODULES = [Module(path.relative_to(APP).as_posix(), path.read_text()) for path in sorted(APP.rglob("*.py"))]


def _passed_on(modules, known=frozenset()):
    """The parameters that a function orders by, also through another such function."""
    found = {*known}
    while more := {text for module in modules for _, _, keys in module.orders(found)
                   for kind, text in keys if kind == "parameter"} - found:
        found |= more
    return found


CLASSES = {name: item for module in MODULES for name, items in module.defined.items()
           for item in items if isinstance(item, ast.ClassDef)}


def _homes(name, function):
    """The classes of `app/` that define `function` for an object of the class `name`."""
    if name not in CLASSES:
        return set()
    if any(isinstance(item, FUNCTIONS) and item.name == function for item in CLASSES[name].body):
        return {name}
    return {home for base in CLASSES[name].bases for home in _homes(ast.unparse(base).split("[")[0].split(".")[-1], function)}


PASSED = _passed_on(MODULES)
# Properties of `app/` that compute a name; an attribute called like one reads it, whatever object it stands on.
SHOWN = {name for module in MODULES for name, items in module.defined.items() for item in items
         if any(ast.unparse(part).endswith("property") for part in item.decorator_list) and any(map(_reads_name, _walk(item)))}


def _sites(reasons):
    return {line.strip() for sites in reasons.values() for line in sites.splitlines() if line.strip()}


def test_every_row_fetch_is_ordered_or_says_why_not():
    unordered = {place for module in MODULES for place in module.unordered()}
    listed = _sites(UNORDERED)
    assert sorted(unordered - listed) == [], "order these rows, or list the function above with the reason"
    assert sorted(listed - unordered) == [], "ordered or gone: remove it from the list above"


def test_sql_orders_names_by_the_german_key():
    assert sorted({place for module in MODULES for place in module.byte_ordered(PASSED)}) == sorted(BYTE_ORDER)


def test_python_sorts_do_not_order_names_by_code_point():
    assert sorted({place for module in MODULES for place in module.sorted_by_name()}) == sorted(FROZEN_SORTS)


def test_an_order_that_starts_with_an_id_says_why():
    assert sorted({place for module in MODULES for place in module.ordered_by_id(PASSED)}) == sorted(_sites(ID_ORDERS))


def test_the_functions_that_order_by_what_they_are_passed_are_followed():
    """Their calls state the order, so `test_sql_orders_…` and `test_an_order_…` read the calls."""
    assert {(item.owner, item.function, item.parameter) for item in PASSED} >= {
        ("TenantRepository", "list_all", "order"), ("TenantRepository", "list_all", "then_by"),
        ("LeaseAgreementRepository", "matching_targets", "order")}


def test_a_route_that_calls_an_exempted_repository_function_says_why():
    exempted = {site.split(":")[1] for site in _sites(UNORDERED) | _sites(ID_ORDERS) if site.startswith("repositories/")} - {""}
    found = {place for module in MODULES if module.file.startswith("api/") for place in module.calls_of(exempted)}
    assert sorted(found) == sorted(_sites(ROUTES))


def _trimmed(column):
    return f"btrim(coalesce(person.{column}, ''), '{BLANKS}')"


# The company, the last name and the first name, joined by the merge separator; a blank one is left out with its separator.
NAME_SQL = " || ".join([*(f"CASE WHEN ({_trimmed(part)} = '') THEN '' ELSE {_trimmed(part)} || '{MERGE_SEPARATOR}' END"
                          for part in ("company_name", "last_name")), _trimmed("first_name")])
TENANT_SQL = ("AS anon_1 FROM person WHERE person.id = (SELECT tenant_profile.person_id "
              "FROM tenant_profile, lease_agreement WHERE tenant_profile.id = lease_agreement.tenant_profile_id)")


@pytest.mark.parametrize("key, text", [
    (german_order(Person.city), "person.city"),
    (person_name_order(), NAME_SQL),
    (person_name_order(Vendor.person_id), f"(SELECT {NAME_SQL} AS anon_1 FROM person, vendor WHERE person.id = vendor.person_id)"),
    (tenant_name_order(), f"(SELECT {NAME_SQL} {TENANT_SQL})"),
])
def test_the_name_keys_are_one_german_expression(key, text):
    """The other checks trust these helpers by name (`GERMAN_KEYS`), so their SQL is pinned here."""
    sql = str(key.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
    assert " ".join(sql.split()) == " ".join(f"coalesce({text}, '') COLLATE \"de-DE-x-icu\"".split())


def _function(*lines):
    return Module("x.py", "async def rows(db, flag):\n" + "\n".join(f"    {line}" for line in lines))


@pytest.mark.parametrize("lines", [
    # The list routes of logical documents and extraction revisions without their ORDER BY.
    ["found = (await db.execute(text(f'SELECT {FIELDS} FROM t LIMIT 200'))).mappings()", "return [dict(r) for r in found]"],
    ["return [row for row in await db.execute(select(T))]"],
    ["return (await db.scalars(select(T))).all()"],
    ["result = await db.execute(select(T))", "return result.scalars().all()"],
    # An order that belongs to something else than the statement.
    ["'Rows in ORDER BY name.'", "return (await db.scalars(select(T))).all()"],
    ["one = await db.scalar(select(U).order_by(U.day))", "return (await db.scalars(select(T))).all()"],
    ["return (await db.scalars(select(T).where(T.id.in_(select(U.id).order_by(U.day))))).all()"],
    ["return (await db.execute(text('SELECT array_agg(a ORDER BY b) FROM t'))).all()"],
    # An order that only one way through the function has.
    ["q = select(T)", "if flag:", "    q = q.order_by(T.day)", "return (await db.scalars(q)).all()"],
    ["q = select(T).order_by(T.day)", "q = select(U)", "return (await db.scalars(q)).all()"],
    ["q = select(T)", "for row in await db.scalars(q):", "    q = q.order_by(T.day)"],
    ["return (await db.scalars(select(T).order_by(None))).all()"],
    ["db.execute('SELECT a FROM t')", "return db.fetchall()"],
    # A statement passed by keyword, and a session method called through another name.
    ["return (await db.scalars(statement=select(T))).all()"],
    ["run = db.scalars", "return (await run(select(T))).all()"],
    ["return (await getattr(db, 'execute')(select(T))).all()"],
    # One value that holds a list.
    ["return await db.scalar(select(func.array_agg(T.name)))"],
    ["return await db.scalar(text('SELECT jsonb_agg(x ORDER BY y), array_agg(lower(x)) FROM t'))"],
    ["return await db.scalar(text('SELECT ARRAY(SELECT x FROM t)'))"],
    # An order that may be empty, and one that only a comment states.
    ["return (await db.scalars(select(T).order_by(*order))).all()"],
    ["return (await db.scalars(select(T).order_by(*()))).all()"],
    ["return (await db.execute(text('SELECT a FROM t -- ORDER BY a'))).all()"],
    ["return (await db.execute(text('SELECT a FROM t /* don\\'t ORDER BY a */'))).all()"],
])
def test_the_guard_sees_a_fetch_without_an_order(lines):
    assert _function(*lines).unordered() == {"x.py:rows"}


@pytest.mark.parametrize("lines", [
    ["return (await db.execute(text('SELECT a FROM t WHERE b IN (SELECT 1) ORDER BY a'))).mappings()"],
    ["q = select(T)", "if flag:", "    q = q.order_by(T.day)", "else:", "    q = q.order_by(T.id)",
     "result = await db.scalars(q)", "return result.all()"],
    ["q = select(T).order_by(T.day)", "if flag:", "    q = q.where(T.a == 1)", "return (await db.scalars(q)).all()"],
    ["return (await db.execute(select(T))).scalar_one_or_none()"],
    ["row = (await db.execute(select(T))).mappings().first()", "return row"],
    ["await db.execute(text('SELECT set_config(1)'))"],
    ["return await db.scalar(text('SELECT array_agg(lower(x) ORDER BY y) FROM t'))"],
    ["return await db.scalar(select(func.array_agg(aggregate_order_by(T.day, T.day))))"],
    ["order = (T.day, T.id)", "return (await db.scalars(select(T).order_by(*order))).all()"],
])
def test_the_guard_accepts_an_ordered_or_single_row_fetch(lines):
    assert _function(*lines).unordered() == set()


def test_two_unordered_fetches_do_not_share_one_exemption():
    fetch = "(await db.scalars(select(T))).all()"
    assert _function(f"return {fetch}, {fetch}").unordered() == {"x.py:rows:2"}


def _source(before, *lines):
    """A file with `before` at its top and `lines` in the function `rows`; its own functions that pass an order on are known."""
    module = Module("x.py", "\n".join([*before, "async def rows(db, flag):", *(f"    {line}" for line in lines)]))
    return module, _passed_on([module], PASSED)


@pytest.mark.parametrize("line, name", [
    ("repo.list_all(Person.last_name)", "Person.last_name"),
    ("repo.list_all(Unit.created_at, Unit.number.desc())", "Unit.number"),
    ("repo.list_all(order=Person.last_name)", "Person.last_name"),
    ("leases.matching_targets(home, start, end, Person.last_name)", "Person.last_name"),
    ("select(T).order_by(func.lower(BankAccount.label), BankAccount.id)", "BankAccount.label"),
    ("select(T).order_by(desc(T.name))", "T.name"),
    ("select(T).order_by(case((T.day > day, T.name), else_=''))", "T.name"),
    ("select(T).order_by(T.created_at if flag else T.name)", "T.name"),
    ("select(T).order_by(select(Person.last_name).where(Person.id == T.person_id).scalar_subquery())", "Person.last_name"),
    ("select(T.name.label('shown')).order_by('shown')", "T.name"),
    ("select(T).order_by('name')", "name"),
    ("select(T).order_by(text('created_at, p.last_name DESC'))", "p.last_name"),
    ("text('SELECT a FROM t ORDER BY lower(p.last_name), p.id')", "p.last_name"),
    ("text(f'SELECT {A} FROM t ORDER BY created_at, name LIMIT 5')", "name"),
    ("text('SELECT a FROM t ORDER BY name COLLATE \"C\"')", "name"),
    ("text('SELECT a FROM t ORDER BY name -- COLLATE \"de-DE-x-icu\"')", "name"),
    ("func.array_agg(aggregate_order_by(T.id, T.name))", "T.name"),
    ("func.row_number().over(order_by=T.name)", "T.name"),
    # A text column of the models is a name unless `CODES` says otherwise.
    ("select(T).order_by(BankTransaction.counterparty_name)", "BankTransaction.counterparty_name"),
])
def test_the_guard_sees_a_name_in_byte_order(line, name):
    module, passed = _source(["from sqlalchemy import case, desc, func, select, text"], line)
    assert module.byte_ordered(passed) == {f"x.py:rows {name}"}


# The same wrong key, reached through what stands around it.
@pytest.mark.parametrize("before, lines, found", [
    (["def _by_name():", "    return Person.last_name"], ["select(Person).order_by(_by_name(), Person.id)"], "Person.last_name"),
    (["def _by_name():", "    return Person.last_name, Person.id"], ["select(Person).order_by(*_by_name())"], "Person.last_name"),
    (["def _by(column):", "    return column.desc()"], ["select(Person).order_by(_by(Person.last_name))"], "Person.last_name"),
    (["BY_NAME = (Person.last_name, Person.id)"], ["select(Person).order_by(*BY_NAME)"], "Person.last_name"),
    ([], ["key = Person.last_name", "select(Person).order_by(key)"], "Person.last_name"),
    ([], ["keys = [Person.city_id]", "keys.append(Person.last_name)", "select(Person).order_by(*keys)"], "Person.last_name"),
    ([], ["keys = [Person.city_id]", "keys += [Person.last_name]", "select(Person).order_by(*keys)"], "Person.last_name"),
    # A function that orders by what it is passed: the call states the key.
    (["def y(db, order):", "    return select(T).order_by(order, T.id)"], ["y(db, Person.last_name)"], "Person.last_name"),
    (["def y(db, order):", "    return select(T).order_by(order, T.id)"], ["y(db, order=Person.last_name)"], "Person.last_name"),
    (["def y(db, *order):", "    return select(T).order_by(*order, T.id)"], ["y(db, T.created_at, T.name)"], "T.name"),
    (["def y(order):", "    return select(T).order_by(order)", "def z(key):", "    return y(key)"], ["z(T.name)"], "T.name"),
    (["def y(order):", "    return select(T).order_by(order)"], ["fetch = y", "fetch(T.name)"], "fetch = y"),
    (["class R:", "    def y(self, order):", "        return select(Person).order_by(order)"], ["R().y(Person.last_name)"], "Person.last_name"),
])
def test_the_guard_follows_a_sort_key_through_the_file(before, lines, found):
    module, passed = _source(before, *lines)
    assert module.byte_ordered(passed) == {f"x.py:rows {found}"}


@pytest.mark.parametrize("before, lines, found", [
    (["from app.api.names import by_name"], ["select(Person).order_by(by_name())"], "by_name()"),
    (["from app.api.names import BY_NAME"], ["select(Person).order_by(BY_NAME)"], "BY_NAME"),
    (["from app.api import names_mod"], ["select(Person).order_by(names_mod.by_name())"], "names_mod.by_name()"),
    (["from app.api import names_mod"], ["select(Person).order_by(names_mod.status)"], "names_mod.status"),
    (["from app.repositories.person_repo import PersonRepository"], ["select(T).order_by(PersonRepository.status)"], "PersonRepository.status"),
    ([], ["select(Person).order_by(getattr(Person, column))"], "getattr(Person, column)"),
    ([], ["select(Person).order_by(self.order)"], "self.order"),
    ([], ["select(Person).order_by(Person.shown)"], "Person.shown"),
    ([], ["select(Person).order_by(keys[0])"], "keys[0]"),
    ([], ["for key in keys:", "    select(Person).order_by(key)"], "key"),
    ([], ["key = Person.id", "for key in keys:", "    select(Person).order_by(key)"], "key"),
    ([], ["first, key = Person.id, Person.last_name", "select(Person).order_by(key)"], "key"),
    ([], ["by = lambda q, key: q.order_by(key)"], "key"),
    ([], ["sort = select(Person).order_by", "sort(Person.last_name)"], "sort = select(Person).order_by"),
    ([], ["fetch = repo.list_all", "fetch(Person.last_name)"], "fetch = repo.list_all"),
    ([], ["repo.list_all(**order)"], "order"),
    ([], ["repo.list_all(None)"], "None"),
    (["from sqlalchemy import func"], ["select(Person).order_by(func.random())"], "func.random()"),
    ([], ["leases.matching_targets(home, start, end)"], "matching_targets() without order"),
    ([], ["text(f'SELECT a FROM t ORDER BY {order}')"], "{order}"),
    ([], ["text('SELECT a FROM t ORDER BY 2')"], "2"),
    ([], ["text(\"SELECT a FROM t ORDER BY data->>'last_name'\")"], "data->>''"),
    ([], ["text('SELECT last_name AS shown FROM t ORDER BY shown')"], "shown"),
])
def test_a_sort_key_that_the_guard_cannot_follow_fails(before, lines, found):
    module, passed = _source(before, *lines)
    assert module.byte_ordered(passed) == {f"x.py:rows {found}"}


@pytest.mark.parametrize("line", [
    "repo.list_all(person_name_order(), T.created_at)",
    "select(T).order_by(german_order(T.name).desc(), T.id)",
    "select(T).order_by((T.name == name).desc(), T.name.is_(None), func.count(T.name))",
    "text('SELECT name FROM t ORDER BY name COLLATE \"de-DE-x-icu\", id')",
    "text('SELECT x(a ORDER BY id), name FROM t ORDER BY id LIMIT 5')",
    "OwnerProfileRepository(db, org).matching_targets(home, start, end)",  # a function of its own, which takes no order
    "OrganizationRepository(db).list_all()",
])
def test_the_guard_accepts_a_name_in_german_order(line):
    module, passed = _source(["from sqlalchemy import func, select, text"], line)
    assert module.byte_ordered(passed) == set()


@pytest.mark.parametrize("lines", [
    ["return sorted(people, key=lambda person: person.last_name)"],
    # Through a position of a tuple, of a slice of it and of a dictionary's items.
    ["return sorted([(p.last_name, p.id) for p in people], key=lambda found: (found[0], found[1]))"],
    ["found = []", "for p in people:", "    found.append((p.id, p.last_name or '', p))", "return sorted(found, key=lambda item: item[:2])"],
    ["names = {p.id: p.last_name for p in people}", "return sorted(names.items(), key=lambda item: (item[1], item[0]))"],
    # Through a named function, a dictionary, an attribute getter and the whole element.
    ["def key(person):", "    return person.last_name, person.id", "return sorted(people, key=key)"],
    ["def shown(person):", "    return person.last_name", "return sorted(people, key=lambda person: (person.day, shown(person)))"],
    ["class ByName:", "    def __lt__(self, other):", "        return self.last_name < other.last_name", "people.sort(key=ByName)"],
    ["key = lambda person: person.last_name", "people.sort(key=key)"],
    ["shown = {p.id: p.last_name for p in people}", "return sorted(rows, key=lambda row: shown[row.person_id])"],
    ["return sorted(people, key=attrgetter('person.last_name'))"],
    ["return sorted([(p.id, p.last_name) for p in people], key=itemgetter(1))"],
    ["return sorted({p.last_name for p in people}, key=str)"],
    ["return sorted({p.last_name for p in people}, key=lambda name: name or '')"],
    ["return sorted(units, key=lambda unit: self._unit_numbers.get(unit, ''))"],
    # Through the text on the page.
    ["return sorted(rows, key=lambda row: names[row.person_id])"],
    ["return sorted(rows, key=lambda row: shown(row).casefold())"],
    # Without a key.
    ["return sorted({p.last_name for p in people})"],
    ["return sorted((p.last_name, p.id) for p in people)"],
    ["found: list[str] = [p.last_name for p in people]", "return sorted([*found, 'Hausmeister'])"],
    ["return sorted([p.last_name for p in people] or [] if flag else [])"],
])
def test_the_guard_sees_a_python_sort_by_name(lines):
    assert _function(*lines).sorted_by_name() == {"x.py:rows"}


# A key of another file, one that the caller passes and one that only the run decides.
@pytest.mark.parametrize("line", [
    "return sorted(people, key=person_key)",
    "return sorted(people, key=names_mod.person_key)",
    "return sorted(people, key=lambda p: person_key(p))",
    "return sorted(people, key=lambda p: (p.day, names_mod.person_key(p)))",
    "return sorted(people, key=partial(person_key, 1))",
    "return sorted(people, key=self.person_key)",
    "return sorted(people, key=lambda p: p.shown())",
    "return sorted(people, key=lambda p: flag(p))",
    "return sorted(people, key=lambda p: flag[p.id])",
    "return sorted(people, key=lambda p: getattr(p, flag))",
    "return sorted(people, key=attrgetter(flag))",
    "shown = {p.id: person_key(p) for p in people}\n    return sorted(rows, key=lambda row: shown[row.person_id])",
    "shown = await names_mod.by_id(db)\n    return sorted(rows, key=lambda row: shown[row.person_id])",
    "return sorted(costs, key=lambda cost: cost.category.display_label)",
    "return list(map(sorted, groups))",
    "return sorted(people, key=KEYS['person'])",
    "return sorted(people, key=flag)",
    "return sorted(people, **options)",
])
def test_a_python_sort_key_that_the_guard_cannot_follow_fails(line):
    module, _ = _source(["from functools import partial", "from app.api import names_mod", "from app.api.names import KEYS, person_key"], line)
    assert module.sorted_by_name() == {"x.py:rows"}


@pytest.mark.parametrize("lines", [
    ["rank = {p.id: index for index, p in enumerate(people)}", "return sorted(people, key=lambda person: rank[person.id])"],
    ["from datetime import date", "return sorted(people, key=lambda person: (person.day or date.min, str(person.id)))"],
    ["return sorted([(p.day, p.last_name) for p in people], key=lambda found: found[0])"],
    ["def key(person):", "    return person.day", "return sorted(people, key=key)"],
    ["return sorted({p.id: p.last_name for p in people})"],
    ["return sorted({p.id for p in people}, key=str)"],
])
def test_the_guard_accepts_a_python_sort_by_something_else(lines):
    assert _function(*lines).sorted_by_name() == set()


@pytest.mark.parametrize("line", [
    "return await UnitRepository(db, org).list_by_ids(ids)",
    "repo = UnitRepository(db, org); return await repo.list_by_ids(ids)",
    "return await units.list_by_ids(ids)",
    "return await repo_for(db).list_by_ids(ids)",
    "fetch = UnitRepository(db, org).list_by_ids; return await fetch(ids)",
])
def test_the_guard_sees_a_route_that_calls_an_exempted_repository_function(line):
    assert _function(line).calls_of({"UnitRepository.list_by_ids"}) == {"x.py:rows UnitRepository.list_by_ids"}


def test_the_guard_accepts_the_function_of_the_same_name_of_another_repository():
    line = "return await UnitRepository(db, org).list_by_property(ids)"
    assert _function(line).calls_of({"BankAccountRepository.list_by_property"}) == set()


@pytest.mark.parametrize("line", [
    "select(Person).order_by(Person.id)",
    "select(Person).order_by('id')",
    "select(Person).order_by(text('id'))",
    "select(Person).order_by(Person.id).with_for_update()",
    "select(Unit).order_by(Unit.property_id, Unit.id.desc())",
    "select(Unit).order_by(Unit.property_id, Unit.created_at)",
    "select(T).order_by(func.coalesce(T.reverses_id, T.id))",
    "select(T).order_by(*_by_id())",
    "select(T).order_by(T.unit_id if flag else T.created_at)",
    "repo.list_all(LeaseAgreement.id)",
    "repo.list_all(LeaseAgreement.unit_id)",
    "repo.list_all(LeaseAgreement.unit_id, LeaseAgreement.valid_from)",
    "leases.matching_targets(home, start, end, order=LeaseAgreement.id)",
    "text('SELECT a FROM t ORDER BY t.id LIMIT 5')",
    "text('SELECT a FROM t ORDER BY unit_id, day')",
    "select(DeclarationCandidate).order_by(DeclarationCandidate.stable_key, DeclarationCandidate.id)",
    "select(T).order_by(T.subject_key, T.id)",
    "text('SELECT a FROM t ORDER BY stable_key, id')",
])
def test_the_guard_sees_an_order_that_starts_with_an_id(line):
    module, passed = _source(["from sqlalchemy import func, select, text", "def _by_id():", "    return T.unit_id, T.id"], line)
    assert module.ordered_by_id(passed) == {"x.py:rows"}


@pytest.mark.parametrize("line", [
    "select(Person).order_by(Person.created_at, Person.id)",
    "select(T).order_by(T.reverses_id.is_not(None), T.id)",
    "repo.list_all(LeaseAgreement.valid_from)",
    "text('SELECT a FROM t ORDER BY day, id')",
    "select(T).order_by(T.created_at, T.stable_key)",
])
def test_the_guard_accepts_an_order_that_starts_with_something_else(line):
    module, passed = _source(["from sqlalchemy import select, text"], line)
    assert module.ordered_by_id(passed) == set()
