"""Unpaged lists come back in a stated order, and names sort in German order (#1538).

Static checks over `app/`: a new place fails here until it orders its rows or says why it need not.

What they cannot see: the elements of a sorted list that another function or file builds; a name in a variable or column
that is not called like one (`NAMES`); a service between a route and an exempted repository function; whether a stated
order is the right one for the reader. `docs/operations/selector-pages.md` names the same limits.
"""
import ast
import builtins
import inspect
import re
from collections import Counter
from pathlib import Path

import pytest
from sqlalchemy.dialects import postgresql

from app.models.person import Person
from app.models.vendor import Vendor
from app.repositories.base import TenantRepository
from app.repositories.lease_agreement_repo import tenant_name_order
from app.repositories.pagination import german_order
from app.repositories.person_repo import person_name_order

pytestmark = pytest.mark.no_db
APP = Path(__file__).resolve().parents[1] / "app"
NAMES = {"name", "label", "title", "topic", "number", "last_name", "first_name", "company_name",
         "display_name", "meter_number", "recipient_name", "unit_number", "property_name"}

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
        repositories/reserve_ledger_repo.py:ReserveLedgerRepository.takeable_entries
        repositories/register_entry_repo.py:RegisterEntryRepository.resolution_results
        repositories/settlement_repo.py:SettlementRunRepository.owner_profiles_for_property
        repositories/unit_repo.py:UnitRepository.list_by_ids
        repositories/unit_repo.py:UnitRepository.list_numbers_by_property
        repositories/weg_cost_payment_repo.py:WegCostPaymentRepository.community_accounts
        repositories/weg_cost_payment_repo.py:WegCostPaymentRepository.current_cost_of
        services/intake_service.py:IntakeService.require_parents
        services/organization_export_service.py:visible_snapshot
        services/organization_import_service.py:foreign_keys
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
        repositories/settlement_repo.py:SettlementRunRepository.frozen_advance_windows
        repositories/weg_payment_year_repo.py:WegPaymentYearRepository.payment_record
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

# SQL that orders a name by the database's default order.
BYTE_ORDER = {
    "repositories/settlement_repo.py:Unit.number": "input order of the computations: it hands out spare cents (ADR-0005)",
    "repositories/reserve_ledger_repo.py:u.number": "picks one unit for a refusal message",
}

# Python sorts by a name, or by a key that the guard cannot read, with the reason the code-point order stays.
FROZEN_SORTS = {
    "engine/snapshot.py:build_asset_report_payload": "the frozen asset report and its checksum",
    "engine/snapshot.py:build_plan_snapshot_payload": "the frozen economic plan and its checksum",
    "engine/snapshot.py:build_weg_snapshot_payload": "the frozen annual statement and its checksum",
    "engine/vermoegensbericht.py:build_vermoegensbericht": "the lines of the frozen asset report",
    "engine/weg.py:compute_weg_jahresabrechnung": "the lines of the frozen annual statement, which hands out spare cents",
    "engine/weg.py:_block_results": "the unit results of the frozen annual statement",
    "engine/weg.py:_require_levy_owners": "picks one unit for a refusal message",
    "engine/wirtschaftsplan.py:compute_wirtschaftsplan": "the lines of the frozen economic plan, which hands out spare cents",
    "services/dunning_service.py:DunningService._owner_persons": "the issued letter of a unit freezes its owners in this order",
    "services/organization_import_service.py:refuse_held_addresses": "picks one sign-in address for a refusal message",
    "services/organization_deletion_service.py:payload_scrubber": "alternatives of one search pattern",
    "engine/payment_record.py:_of_type": "payments by day; the key is a function of another file",
    "diagnostics.py:collect_database": "table names in a support report",
}

# Orders that name ids alone: stable, but in no order that a reader can follow.
ID_ORDERS = {
    "looked up by key, used as a set or summed up": """
        repositories/accounting_scope_repo.py:AccountingScopeRepository.units
        repositories/commercial_preallocation_repo.py:CommercialPreallocationRepository.for_costs
        repositories/cost_entry_repo.py:CostEntryRepository.cost_entries_with_categories
        repositories/economic_plan_repo.py:EconomicPlanRepository.prior_year_sources
        repositories/reserve_ledger_repo.py:ReserveLedgerRepository.plans
        services/context_candidate_service.py:ContextCandidateService.discover
        services/weg_statement_resolution.py:resolution_recipients
    """,
    "rows of a digest": """
        repositories/coverage_declaration_repo.py:CoverageDeclarationRepository.source_revision
        services/dunning_batch_service.py:DunningBatchService.preview
        services/exception_service.py:ExceptionService.completion
    """,
    "order of the row locks, the writes and the spare cents": """
        repositories/declaration_review_repo.py:DeclarationReviewRepository.lock_candidates
        services/special_levy_service.py:SpecialLevyService._due_date_owners
        services/special_levy_service.py:SpecialLevyService._move
    """,
    "one organization after the other": """
        organization_deletion.py:run
        workers/declaration_import.py:DeclarationImportWorker._organization_ids
        workers/invoice_extraction.py:organization_ids
        workers/workflow_runner.py:main.organization_ids
    """,
    "BankImportService orders the targets by name": """
        repositories/owner_profile_repo.py:OwnerProfileRepository.matching_targets
    """,
    "the landlords are written into the stored letter in this order": """
        services/letter_service.py:LetterService.variables
    """,
    "passages of a document without a name; stable, a page order is not decided": """
        repositories/declaration_review_repo.py:DeclarationReviewRepository.evidence_for
    """,
    "a paged list whose cursor is the id": """
        api/financial_input_coverage.py:source_options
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


def _is_id(key):
    """Whether a sort key is the id of a row or a reference to one."""
    if isinstance(key, ast.Call) and _called(key) in ("asc", "desc") and isinstance(key.func, ast.Attribute):
        key = key.func.value
    return isinstance(key, ast.Attribute) and (key.attr == "id" or key.attr.endswith("_id"))


def _names_in(node):
    """Whether the expression `node` reads a name: a known column, a variable called like one, or any text it folds."""
    return any(isinstance(part, ast.Attribute) and part.attr in NAMES | FOLDS
               or isinstance(part, ast.Constant) and isinstance(part.value, str) and part.value.split(".")[-1] in NAMES
               or isinstance(part, ast.Name) and (part.id in NAMES or part.id.removesuffix("s") in NAMES)
               for part in ast.walk(node))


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
        self.parent = {child: node for node in ast.walk(self.tree) for child in ast.iter_child_nodes(node)}

    def calls(self, *names):
        return [node for node in ast.walk(self.tree) if isinstance(node, ast.Call) and _called(node) in names]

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
            found = [node for node in ast.walk(scope) if isinstance(node, ast.Assign) and self.scope(node) is scope
                     and any(isinstance(target, ast.Name) and target.id == name.id for target in node.targets)
                     and (scope is not self.scope(name) or node.end_lineno < name.lineno)]
            if found:
                return [node.value for node in sorted(found, key=lambda node: node.lineno, reverse=True)]
        return []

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
        return [item.value for function in ast.walk(self.tree) if isinstance(function, FUNCTIONS) and function.name == name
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
        places = Counter(map(self.place, [*found, *self._renamed_fetches(), *self._unordered_aggregates()]))
        return {place if count == 1 else f"{place}:{count}" for place, count in places.items()}

    def _renamed_fetches(self):
        """The method of a session that is not called where it is named: what it fetches later is not visible."""
        for node in ast.walk(self.tree):
            user = self.parent.get(node)
            if (isinstance(node, ast.Attribute) and node.attr in FETCHES and getattr(user, "func", None) is not node
                    and getattr(node.value, "id", "") != "self"  # an attribute of the class, no method of a session
                    or isinstance(node, ast.Constant) and node.value in FETCHES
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
        for node in ast.walk(self.tree):
            if isinstance(node, STRINGS) and not isinstance(self.parent[node], (ast.Expr, *STRINGS)):
                yield node, _clean(self.sql(node))

    def sql_orders(self):
        """(node, terms) of every ORDER BY in the SQL of the file."""
        for node, sql in self.texts():
            for clause in re.split(r"\bORDER\s+BY\b", sql, flags=re.I)[1:]:
                depth, term, terms = 0, "", []
                for token in re.findall(r"\b(?:LIMIT|OFFSET|FOR|UNION|ROWS|RANGE)\b|.", clause, re.S):
                    depth += (token == "(") - (token == ")")
                    if depth < 0 or depth == 0 and len(token) > 1:
                        break
                    if token == "," and depth == 0:
                        terms, term = [*terms, term], ""
                    else:
                        term += token
                yield node, [*terms, term]

    def ordered_by_id(self):
        """Places whose ORDER BY names ids alone: the same rows on every read, but in no order that a reader can follow."""
        found = {self.place(call) for call in self.calls("order_by") if call.args and all(map(_is_id, call.args))
                 and not any(isinstance(item, ast.Attribute) and item.attr == "with_for_update"
                             for item in self.ancestors(call))}
        return found | {self.place(node) for node, terms in self.sql_orders()
                        if all(re.fullmatch(r"\s*(\w+\.)?(\w+_)?id(\s+(ASC|DESC))?\s*", term, re.I) for term in terms)}

    def calls_of(self, functions):
        """`place Class.function` of each call of `functions`; an object whose class this file does not show counts."""
        found = set()
        for name in functions:
            owner, function = name.split(".")
            for call in self.calls(function):
                if isinstance(call.func, ast.Attribute):
                    made = call.func.value
                    if isinstance(made, ast.Name):
                        made = next(iter(self.values(made)), made)
                    if not isinstance(made, ast.Call) or _called(made) == owner:
                        found.add(f"{self.place(call)} {name}")
        return found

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
            return node.elts
        if isinstance(node, ast.BinOp):
            return [*self.elements(node.left), *self.elements(node.right)]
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

    def _key_bodies(self, key):
        """What the sort key `key` computes, with the functions of this file that it calls; None for a function of another file."""
        if isinstance(key, ast.Name):
            found = [item for item in ast.walk(self.tree) if isinstance(item, FUNCTIONS) and item.name == key.id]
            found += [value for value in self.values(key) if isinstance(value, ast.Lambda)]
            if not found:
                return [] if hasattr(builtins, key.id) else None
        else:
            found = [key]
        called = {part.attr for body in found for part in ast.walk(body) if isinstance(part, ast.Attribute)}
        called |= {part.id for body in found for part in ast.walk(body) if isinstance(part, ast.Name)}
        return found + [item for item in ast.walk(self.tree) if isinstance(item, FUNCTIONS) and item.name in called - {getattr(key, "id", "")}]

    def _sorts_names(self, call):
        key = next((keyword.value for keyword in call.keywords if keyword.arg == "key"), None)
        rows = call.args[0] if isinstance(call.func, ast.Name) and call.args else getattr(call.func, "value", None)
        if key is None:
            return any(map(_names_in, self.elements(rows)))
        bodies = self._key_bodies(key)
        if bodies is None or any(map(_names_in, bodies)):
            return True
        positions = [part.slice for body in bodies for part in ast.walk(body) if isinstance(part, ast.Subscript)
                     and (isinstance(part.slice, ast.Slice) or isinstance(getattr(part.slice, "value", None), int))]
        positions += [part for body in bodies if isinstance(body, ast.Call) and _called(body) == "itemgetter" for part in body.args]
        return any(_names_in(_picked(element, position)) for element in self.elements(rows) for position in positions)

    def sorted_by_name(self):
        """Places of the Python sorts whose order reaches a name, by its column, its position or the text on the page."""
        return {self.place(call) for call in self.calls("sorted", "sort") if self._sorts_names(call)}

    def _bare_names(self, key):
        """Name columns inside the sort key `key` that no German or natural key wraps."""
        if isinstance(key, ast.Call):
            if _called(key) in GERMAN_KEYS or _called(key) == "collate" and "GERMAN_COLLATION" in ast.unparse(key):
                return
            receiver = [key.func.value] if isinstance(key.func, ast.Attribute) else []
            for part in (*receiver, *key.args, *(keyword.value for keyword in key.keywords)):
                yield from self._bare_names(part)
        elif isinstance(key, ast.Attribute):
            if key.attr in NAMES:
                yield ast.unparse(key)
        elif isinstance(key, ast.Constant) and key.value in NAMES:
            yield key.value
        elif isinstance(key, ast.Name):
            for value in self.values(key):
                yield from self._bare_names(value)
        else:
            for part in ast.iter_child_nodes(key):
                yield from self._bare_names(part)

    def byte_ordered(self):
        """`file:column` of the names that a query orders by the database's default."""
        found = {name for call in self.calls("order_by", "list_all", "matching_targets")
                 for key in (*call.args, *(keyword.value for keyword in call.keywords)) for name in self._bare_names(key)}
        found |= {name for call in self.calls("aggregate_order_by") for key in call.args[1:] for name in self._bare_names(key)}
        found |= {match[0] for _, terms in self.sql_orders() for term in terms if 'COLLATE "de-DE-x-icu"' not in term
                  for match in re.finditer(r"(?:\b\w+\.)?\b(\w+)\b", term) if match[1] in NAMES}
        return {f"{self.file}:{name}" for name in found}


MODULES = [Module(path.relative_to(APP).as_posix(), path.read_text()) for path in sorted(APP.rglob("*.py"))]


def _states_no_key(call):
    """The id ends every `list_all` anyway, so an id as the first key says nothing about the order."""
    return not call.args or isinstance(call.args[0], ast.Attribute) and call.args[0].attr == "id"


def test_list_all_cannot_be_called_without_an_order():
    with pytest.raises(TypeError):
        inspect.signature(TenantRepository.list_all).bind(None)
    assert [f"{module.file}:{call.lineno}" for module in MODULES for call in module.calls("list_all")
            if _states_no_key(call)] == []


def _sites(reasons):
    return {line.strip() for sites in reasons.values() for line in sites.splitlines() if line.strip()}


def test_every_row_fetch_is_ordered_or_says_why_not():
    unordered = {place for module in MODULES for place in module.unordered()}
    listed = _sites(UNORDERED)
    assert sorted(unordered - listed) == [], "order these rows, or list the function above with the reason"
    assert sorted(listed - unordered) == [], "ordered or gone: remove it from the list above"


def test_sql_orders_names_by_the_german_key():
    assert sorted(place for module in MODULES for place in module.byte_ordered()) == sorted(BYTE_ORDER)


def test_python_sorts_do_not_order_names_by_code_point():
    assert sorted({place for module in MODULES for place in module.sorted_by_name()}) == sorted(FROZEN_SORTS)


def test_an_order_by_ids_alone_says_why():
    assert sorted({place for module in MODULES for place in module.ordered_by_id()}) == sorted(_sites(ID_ORDERS))


def test_a_route_that_calls_an_exempted_repository_function_says_why():
    exempted = {site.split(":")[1] for site in _sites(UNORDERED) | _sites(ID_ORDERS) if site.startswith("repositories/")} - {""}
    found = {place for module in MODULES if module.file.startswith("api/") for place in module.calls_of(exempted)}
    assert sorted(found) == sorted(_sites(ROUTES))


NAME_SQL = "coalesce(person.last_name, '') || '\ufffe' || coalesce(person.first_name, '')"


@pytest.mark.parametrize("key, text", [
    (german_order(Person.city), "person.city"),
    (person_name_order(), NAME_SQL),
    (person_name_order(Vendor.person_id), f"(SELECT {NAME_SQL} AS anon_1 FROM person, vendor WHERE person.id = vendor.person_id)"),
    (tenant_name_order(), f"(SELECT {NAME_SQL} AS anon_1 FROM person WHERE person.id = (SELECT tenant_profile.person_id "
     "FROM tenant_profile, lease_agreement WHERE tenant_profile.id = lease_agreement.tenant_profile_id))"),
])
def test_the_name_keys_are_one_german_expression(key, text):
    """The other checks trust these helpers by name (`GERMAN_KEYS`), so their SQL is pinned here."""
    sql = str(key.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
    assert " ".join(sql.split()) == f"coalesce({text}, '') COLLATE \"de-DE-x-icu\""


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


@pytest.mark.parametrize("line, name", [
    ("repo.list_all(Person.last_name)", "Person.last_name"),
    ("repo.list_all(Unit.created_at, Unit.number.desc())", "Unit.number"),
    ("leases.matching_targets(home, start, end, Person.last_name)", "Person.last_name"),
    ("select(T).order_by(func.lower(BankAccount.label), BankAccount.id)", "BankAccount.label"),
    ("select(T).order_by(desc(T.name))", "T.name"),
    ("select(T).order_by('name')", "name"),
    ("text('SELECT a FROM t ORDER BY lower(p.last_name), p.id')", "p.last_name"),
    ("text(f'SELECT {A} FROM t ORDER BY day, name LIMIT 5')", "name"),
    ("text('SELECT a FROM t ORDER BY name COLLATE \"C\"')", "name"),
    ("text('SELECT a FROM t ORDER BY name -- COLLATE \"de-DE-x-icu\"')", "name"),
    ("repo.list_all(order=Person.last_name)", "Person.last_name"),
    ("func.array_agg(aggregate_order_by(T.id, T.name))", "T.name"),
])
def test_the_guard_sees_a_name_in_byte_order(line, name):
    assert _function(line).byte_ordered() == {f"x.py:{name}"}


@pytest.mark.parametrize("line", [
    "repo.list_all(person_name_order(), T.day)",
    "select(T).order_by(german_order(T.name).desc(), T.id)",
    "text('SELECT name FROM t ORDER BY name COLLATE \"de-DE-x-icu\", id')",
    "text('SELECT x(a ORDER BY id), name FROM t ORDER BY id LIMIT 5')",
])
def test_the_guard_accepts_a_name_in_german_order(line):
    assert _function(line).byte_ordered() == set()


def test_the_guard_sees_a_list_all_that_states_only_the_id():
    calls = _function("repo.list_all(Person.id)", "repo.list_all(Person.created_at)").calls("list_all")
    assert [_states_no_key(call) for call in calls] == [True, False]


@pytest.mark.parametrize("lines", [
    ["return sorted(people, key=lambda person: person.last_name)"],
    # Through a position of a tuple, of a slice of it and of a dictionary's items.
    ["return sorted([(p.last_name, p.id) for p in people], key=lambda found: (found[0], found[1]))"],
    ["found = []", "for p in people:", "    found.append((p.id, p.last_name or '', p))", "return sorted(found, key=lambda item: item[:2])"],
    ["names = {p.id: p.last_name for p in people}", "return sorted(names.items(), key=lambda item: (item[1], item[0]))"],
    # Through a named function, a function of another file and an attribute getter.
    ["def key(person):", "    return person.last_name, person.id", "return sorted(people, key=key)"],
    ["key = lambda person: person.last_name", "people.sort(key=key)"],
    ["return sorted(people, key=person_key)"],
    ["return sorted(people, key=attrgetter('person.last_name'))"],
    ["return sorted([(p.id, p.last_name) for p in people], key=itemgetter(1))"],
    # Through the text on the page.
    ["return sorted(rows, key=lambda row: names[row.person_id])"],
    ["return sorted(rows, key=lambda row: shown(row).casefold())"],
    # Without a key.
    ["return sorted({p.last_name for p in people})"],
    ["return sorted((p.last_name, p.id) for p in people)"],
])
def test_the_guard_sees_a_python_sort_by_name(lines):
    assert _function(*lines).sorted_by_name() == {"x.py:rows"}


@pytest.mark.parametrize("lines", [
    ["return sorted(people, key=lambda person: rank[person.id])"],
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
])
def test_the_guard_sees_a_route_that_calls_an_exempted_repository_function(line):
    assert _function(line).calls_of({"UnitRepository.list_by_ids"}) == {"x.py:rows UnitRepository.list_by_ids"}


def test_the_guard_accepts_the_function_of_the_same_name_of_another_repository():
    line = "return await UnitRepository(db, org).list_by_property(ids)"
    assert _function(line).calls_of({"BankAccountRepository.list_by_property"}) == set()


@pytest.mark.parametrize("line", [
    "return (await db.scalars(select(Person).order_by(Person.id))).all()",
    "return (await db.scalars(select(Unit).order_by(Unit.property_id, Unit.id.desc()))).all()",
    "return (await db.execute(text('SELECT a FROM t ORDER BY t.id LIMIT 5'))).all()",
])
def test_the_guard_sees_an_order_by_ids_alone(line):
    assert _function(line).ordered_by_id() == {"x.py:rows"}


@pytest.mark.parametrize("line", [
    "return (await db.scalars(select(Person).order_by(Person.created_at, Person.id))).all()",
    "return (await db.scalars(select(Unit).order_by(Unit.id).with_for_update())).all()",
    "return (await db.execute(text('SELECT a FROM t ORDER BY day, id'))).all()",
])
def test_the_guard_accepts_an_order_that_starts_with_something_else_or_locks(line):
    assert _function(line).ordered_by_id() == set()
