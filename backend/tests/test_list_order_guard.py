"""Unpaged lists come back in a stated order, and names sort in German order (#1538).

Static checks over `app/`: a new place fails here until it orders its rows or says why it need not.
"""
import ast
import inspect
import re
from collections import Counter
from pathlib import Path

import pytest

from app.repositories.base import TenantRepository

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
        repositories/reserve_ledger_repo.py:ReserveLedgerRepository.hausgeld_shares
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

# Python sorts by a name: the order inside frozen statements, plans and reports.
FROZEN_SORTS = {
    "engine/snapshot.py:build_asset_report_payload",
    "engine/snapshot.py:build_plan_snapshot_payload",
    "engine/snapshot.py:build_weg_snapshot_payload",
    "engine/vermoegensbericht.py:build_vermoegensbericht",
    "engine/weg.py:compute_weg_jahresabrechnung",
    "engine/wirtschaftsplan.py:compute_wirtschaftsplan",
}


ONE_ROW = {"first", "one", "one_or_none", "fetchone", "scalar", "scalar_one", "scalar_one_or_none", "rowcount"}
SAME_ROWS = {"mappings", "scalars", "unique", "tuples", "columns", "yield_per"}
GERMAN_KEYS = {"german_order", "unit_number_order", "tenant_name_order", "person_name_order"}
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
STRINGS = (ast.Constant, ast.JoinedStr, ast.BinOp)


def _called(call):
    return call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")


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
                return any(not isinstance(key, ast.Constant) or bool(key.value) for key in node.args)
            if name == "text":
                return self.ordered(node.args[0])
            if isinstance(node.func, ast.Name) or getattr(node.func.value, "id", "") == "self":
                returns = [item.value for function in ast.walk(self.tree)
                           if isinstance(function, FUNCTIONS) and function.name == name
                           for item in ast.walk(function) if isinstance(item, ast.Return)]
                return bool(returns) and all(self.ordered(value) for value in returns)
            return name not in ("union", "union_all", "subquery", "cte") and self.ordered(node.func.value)
        if not isinstance(node, STRINGS):
            return False
        sql = re.sub("'[^']*'", "''", self.sql(node))
        while sql != (outer := re.sub(r"\([^()]*\)", " ", sql)):
            sql = outer
        return bool(re.search(r"\bORDER\s+BY\b", sql, re.I))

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
        fetches = [(call, call.args[0]) for call in self.calls("execute", "scalars", "stream", "stream_scalars")
                   if call.args and self.reads_rows(call)]
        for call in self.calls("fetchall", "fetchmany"):  # a driver cursor: the statement is its last execute
            cursor = ast.unparse(call.func.value)
            ran = [item for item in self.calls("execute") if self.scope(item) is self.scope(call)
                   and ast.unparse(item.func.value) == cursor and item.lineno <= call.lineno]
            fetches += [(call, item.args[0]) for item in sorted(ran, key=lambda item: item.lineno)[-1:]]
        places = Counter(self.place(call) for call, statement in fetches if not self.ordered(statement))
        return {place if count == 1 else f"{place}:{count}" for place, count in places.items()}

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
                 for key in call.args for name in self._bare_names(key)}
        for node in ast.walk(self.tree):
            if not isinstance(node, STRINGS) or isinstance(self.parent[node], (ast.Expr, *STRINGS)):
                continue
            for clause in re.split(r"\bORDER\s+BY\b", self.sql(node), flags=re.I)[1:]:
                depth, term, terms = 0, "", []
                for token in re.findall(r"\b(?:LIMIT|OFFSET|FOR|UNION|ROWS|RANGE)\b|.", clause, re.S):
                    depth += (token == "(") - (token == ")")
                    if depth < 0 or depth == 0 and len(token) > 1:
                        break
                    if token == "," and depth == 0:
                        terms, term = [*terms, term], ""
                    else:
                        term += token
                found |= {match[0] for term in (*terms, term) if 'COLLATE "de-DE-x-icu"' not in term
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


def test_every_row_fetch_is_ordered_or_says_why_not():
    unordered = {place for module in MODULES for place in module.unordered()}
    listed = {site for sites in UNORDERED.values() for site in sites.split()}
    assert sorted(unordered - listed) == [], "order these rows, or list the function above with the reason"
    assert sorted(listed - unordered) == [], "ordered or gone: remove it from the list above"


def test_sql_orders_names_by_the_german_key():
    assert sorted(place for module in MODULES for place in module.byte_ordered()) == sorted(BYTE_ORDER)


def test_python_sorts_do_not_order_names_by_code_point():
    found = {module.place(call) for module in MODULES for call in module.calls("sorted", "sort")
             if any(isinstance(node, ast.Attribute) and node.attr in NAMES
                    or isinstance(node, ast.Constant) and node.value in NAMES
                    for keyword in call.keywords if keyword.arg == "key" for node in ast.walk(keyword.value))}
    assert sorted(found) == sorted(FROZEN_SORTS)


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
])
def test_the_guard_sees_a_name_in_byte_order(line, name):
    assert _function(line).byte_ordered() == {f"x.py:{name}"}


@pytest.mark.parametrize("line", [
    "repo.list_all(*person_name_order(), T.day)",
    "select(T).order_by(german_order(T.name).desc(), T.id)",
    "text('SELECT name FROM t ORDER BY name COLLATE \"de-DE-x-icu\", id')",
    "text('SELECT x(a ORDER BY id), name FROM t ORDER BY id LIMIT 5')",
])
def test_the_guard_accepts_a_name_in_german_order(line):
    assert _function(line).byte_ordered() == set()


def test_the_guard_sees_a_list_all_that_states_only_the_id():
    calls = _function("repo.list_all(Person.id)", "repo.list_all(Person.created_at)").calls("list_all")
    assert [_states_no_key(call) for call in calls] == [True, False]
