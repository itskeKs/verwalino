"""No due date of a dunning item is read from the clock (#1187).

The class: an item without a year (a refund or payout booked without a period) was due on 1 January of the year the
notice was made in, because the services handed the engine the year of today (`current_year=booking_year(datetime.now(...))`)
and the due-day readers of the service did the same. The same data then demanded another amount, and another interest,
the day the year turned. Since the owner decision of 2026-12-19 such an item is due on its value date, and the one rule that
dates an item is `app.engine.dunning.due_day` / `dated_positions`; the reference date is the only date a notice is judged on.

This test reads the modules that decide what an item demands and fails, naming file:line, when

* the engine module of the dunning reads a clock or a year of one (it is pure: no `datetime`, no `booking_date`, no
  `booking_year`, no `today()`/`now()`);
* `booking_year`, `date.today()`, `datetime.today()` or `utcnow()` appear in the services that date a dunning item
  (`dunning_service`, `fristen_service`): the reference date defaults to `booking_date(datetime.now(...))` and that is the
  one clock read they have, outside this test's list of readers of a due date;
* `find_overdue_items` or `assemble_dunning` is called with any keyword that names a year (`current_year`) or a day other than
  the reference date, or `find_overdue_items` takes a parameter that names a year;
* a module other than the two services calls `find_overdue_items`: a new caller decides which items a notice or the
  deadline monitor counts and must be added to `CALLERS` with the reason it dates its items the same way.

A behavioural twin runs the same notice with the clock in December 2026 and in January 2027
(`test_dunning_yearless_due_date.py`).
"""
from __future__ import annotations

import ast
import inspect
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

import pytest

from app.engine.dunning import assemble_dunning, dunning_account, find_overdue_items

pytestmark = pytest.mark.no_db

APP = Path(__file__).resolve().parents[1] / "app"
ENGINE = "engine/dunning.py"
SERVICES = ("services/dunning_service.py", "services/fristen_service.py")
# The places that call `find_overdue_items`: module -> why it is allowed to. Both read the statement of an account with
# the dates of its bookings without a year (`account_statement` keeps them) and pass the reference date alone.
CALLERS = {
    "services/dunning_service.py": "the notice of a tenant and of a unit: the reference date of the notice is the day it is judged on",
    "services/fristen_service.py": "the deadline monitor counts what a notice would demand, as of its reference date",
}
CLOCK_NAMES = {"booking_year", "today", "utcnow", "utc_now"}
ENGINE_CLOCK_NAMES = CLOCK_NAMES | {"datetime", "booking_date", "now", "time", "monotonic"}


def _modules() -> Iterator[tuple[str, ast.AST]]:
    for path in sorted(APP.rglob("*.py")):
        yield path.relative_to(APP).as_posix(), ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _names(tree: ast.AST) -> Iterator[tuple[int, str]]:
    """Every name a module reads or imports: variables, attributes (`date.today`), imported names."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            yield node.lineno, node.id
        elif isinstance(node, ast.Attribute):
            yield node.lineno, node.attr
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                yield node.lineno, (alias.asname or alias.name).split(".")[0]


def _called(node: ast.Call, names: set[str] | dict) -> str | None:
    """The engine function a call runs: `find_overdue_items(...)`, or `self._engine_result(find_overdue_items, ...)`, which
    runs it and turns its refusals into HTTP errors."""
    func = node.func.id if isinstance(node.func, ast.Name) else node.func.attr if isinstance(node.func, ast.Attribute) else None
    if func in names:
        return func
    first = node.args[0] if node.args else None
    return first.id if isinstance(first, ast.Name) and first.id in names else None


def test_the_engine_of_the_dunning_reads_no_clock():
    tree = dict(_modules())[ENGINE]
    found = [f"{ENGINE}:{line}: {name}" for line, name in _names(tree) if name in ENGINE_CLOCK_NAMES]
    assert not found, "the dunning engine is pure: a due date comes from the item and the reference date, never a clock\n" + "\n".join(found)


@pytest.mark.parametrize("module", SERVICES)
def test_the_services_that_date_a_dunning_item_read_no_year_of_the_clock(module):
    tree = dict(_modules())[module]
    found = [f"{module}:{line}: {name}" for line, name in _names(tree) if name in CLOCK_NAMES]
    assert not found, ("the year or the day of today decides no due date: an item is dated by its own due date or its value "
                       "date (`app.engine.dunning.due_day`, `dated_positions`)\n" + "\n".join(found))


def test_no_call_of_the_engine_hands_it_a_year_or_a_day_next_to_the_reference_date():
    allowed = {"find_overdue_items": {"grace_days"}, "assemble_dunning": {
        "existing_notice_count", "issue_date", "due_days", "custom_fees", "override_level", "override_fee", "rate_periods",
        "premium", "premium_rule", "overdue_items"}}
    found = []
    for module, tree in _modules():
        for node in ast.walk(tree):
            target = _called(node, allowed) if isinstance(node, ast.Call) else None
            if target is not None:
                for keyword in node.keywords:
                    if keyword.arg is None:
                        found.append(f"{module}:{node.lineno}: {target}(**...) hides what it is given")
                    elif keyword.arg not in allowed[target]:
                        found.append(f"{module}:{node.lineno}: {target}({keyword.arg}=...)")
    assert not found, "\n".join(found)


def test_find_overdue_items_takes_no_parameter_that_names_a_year_or_a_day_of_the_clock():
    parameters = list(inspect.signature(find_overdue_items).parameters)
    assert parameters == ["open_items", "reference_date", "grace_days"], parameters
    assert "year" not in " ".join(inspect.signature(assemble_dunning).parameters), "assemble_dunning is dated by issue_date alone"


def test_every_caller_of_find_overdue_items_is_a_known_one():
    callers = {module: sorted({line for line, name in _names(tree) if name == "find_overdue_items"})
               for module, tree in _modules() if module != ENGINE}
    callers = {module: lines for module, lines in callers.items() if lines}
    assert set(callers) == set(CALLERS), (
        "a module that calls find_overdue_items decides what a notice or the deadline monitor counts: add it to CALLERS with "
        f"its reason, or remove the call: {callers}")


def test_every_reader_of_yearless_positions_has_cross_year_coverage():
    """Keep the reader inventory paired with the lease, unit and deadline repayment tests (#1439)."""
    expected = {
        "_unassigned_groups": {"engine/mietkonto.py:account_statement"},
        "_split_yearless": {"engine/dunning.py:_allocated"},
        "_allocate_type": {"engine/dunning.py:_allocated"},
        # The AST walk sees the nested state function and its enclosing history reader.
        "_allocated": {"engine/dunning.py:dunning_account", "engine/dunning.py:_cover_history", "engine/dunning.py:state"},
        "_cover_history": {"engine/dunning.py:dunning_account"},
        "_surplus_lots": {"engine/mietkonto.py:_set_off_surplus", "engine/dunning.py:_allocate_type"},
        "tenant_basis": {"services/dunning_service.py:create_dunning_for_tenant", "services/dunning_batch_service.py:preview"},
        "dated_positions": {"engine/dunning.py:_dunning_positions", "services/dunning_service.py:_require_unit_group_unchanged",
                            "services/dunning_service.py:_require_principal_unchanged"},
        "_dunning_positions": {"engine/dunning.py:find_overdue_items", "engine/dunning.py:open_principal_by_item",
                               "engine/dunning.py:dunning_account"},
        "dunning_account": {"services/payment_service.py:tenant_statement_in_current_scope", "engine/unit_account.py:unit_account"},
        "select_dunning_period": {"services/payment_service.py:tenant_statement_in_current_scope", "engine/unit_account.py:unit_account"},
        "find_overdue_items": {"services/dunning_service.py:tenant_basis", "services/dunning_service.py:create_dunning_for_unit",
                               "services/fristen_service.py:_overdue_in"},
        "open_principal_by_item": {"services/dunning_service.py:_open_principals_now",
                                   "services/dunning_service.py:_require_principal_unchanged"},
        "_overdue_in": {"services/fristen_service.py:_overdue_count", "services/fristen_service.py:_owner_overdue_count"},
    }
    readers = {name: set() for name in expected}
    for module, tree in _modules():
        for function in ast.walk(tree):
            if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for _, name in _names(function):
                    if name in readers:
                        readers[name].add(f"{module}:{function.name}")
    assert readers == expected, "Cover each new reader with a refund and repayment in different years"



def test_yearless_dunning_readers_select_the_dunning_account():
    """The period and cross-year receipt tests exercise every notice reader, including the batch via tenant_basis."""
    expected = Counter({
        ('services/dunning_service.py:tenant_basis', 'account_statement_for_lease', True): 1,
        ('services/dunning_service.py:_open_principals_now', 'account_statement_for_lease', True): 1,
        ('services/dunning_service.py:create_dunning_for_unit', 'unit_account', True): 1,
        ('services/dunning_service.py:_unit_account_now', 'unit_account', True): 1,
        ('services/fristen_service.py:_overdue_count', 'tenant_statement_in_current_scope', True): 1,
        ('services/fristen_service.py:_owner_overdue_count', 'unit_account', True): 2,
    })
    reader_functions = {function for function, _, _ in expected}
    target_names = {target for _, target, _ in expected}
    found = Counter()
    for module, tree in _modules():
        for function in ast.walk(tree):
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            name = f'{module}:{function.name}'
            for call in ast.walk(function):
                target = _called(call, target_names) if isinstance(call, ast.Call) else None
                if target is None:
                    continue
                enabled = any(keyword.arg == 'for_dunning' and isinstance(keyword.value, ast.Constant)
                              and keyword.value.value is True for keyword in call.keywords)
                if enabled or name in reader_functions:
                    found[(name, target, enabled)] += 1
    assert found == expected


def test_dunning_allocation_cannot_receive_a_notice_period():
    assert list(inspect.signature(dunning_account).parameters) == [
        'charges', 'payments', 'as_of', 'set_off_surplus', 'include_payment_dates']
