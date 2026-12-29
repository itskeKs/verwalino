"""Nothing derives which payments a WEG statement counted beside the payment record (#1062, ADR 0018).

The paid figures (`derive_paid_advances`, the route `/paid-advances-derived`), the levy figures (`_levy_inputs`), the
roster of a statement (`CoverageDeclarationRepository.owner_ids` with its payers) and the coverage check that compares
the roster with the figures read the sums and the payers of the one record function. Each had a derivation of its own
that a later change could bring back; this test fails when one does.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_db

APP = Path(__file__).resolve().parents[1] / 'app'

# The derivations the four readers used before the record. A reader that calls one of them derives payments on its own.
OLD_DERIVATIONS = {
    'derive_hausgeld_total_for_period', 'derive_special_levy_total_for_period', 'derive_reserve_credited_in_full',
    'payers_to_settle', 'has_payments_to_settle', 'net_received_in_period', 'transition_net_received', 'own_cash_credited',
    'credited_before', 'credited_by_assigned_month', 'held_at', 'list_for_owner', '_hausgeld_and_reserve_in_period',
    '_require_previous_year_reproduced',
}
# Gone for good: their only readers moved to the record, so none of them may exist again anywhere in the application.
RETIRED = {'derive_hausgeld_total_for_period', 'derive_special_levy_total_for_period', 'payers_to_settle',
           'has_payments_to_settle', '_require_previous_year_reproduced'}
READERS = {
    'services/weg_settlement_service.py': ('derive_paid_advances', '_levy_inputs', '_load_weg_input'),
    'repositories/coverage_declaration_repo.py': ('owner_ids',),
}
ENTRY = 'payment_record'   # `WegPaymentYearRepository.payment_record`: the repository's entry that feeds the engine's builder (`plan_year_record` beside it, same file)


def _function(path: str, name: str) -> ast.AST:
    tree = ast.parse((APP / path).read_text(encoding='utf-8'))
    found = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name]
    assert len(found) == 1, (path, name)
    return found[0]


def _names(node: ast.AST) -> set[str]:
    """Every function or attribute name the code of `node` calls or reads."""
    names = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Name):
            names.add(child.id)
        elif isinstance(child, ast.Attribute):
            names.add(child.attr)
    return names


@pytest.mark.parametrize('path,name', [(path, name) for path, names in READERS.items() for name in names])
def test_a_reader_of_the_counted_payments_derives_none_on_its_own(path, name):
    function = _function(path, name)
    assert _names(function) & OLD_DERIVATIONS == set(), (path, name)
    reads_payments = [node.value for node in ast.walk(function) if isinstance(node, ast.Constant) and isinstance(node.value, str)
                      and re.search(r'\b(FROM|JOIN)\s+payment\b', node.value, re.IGNORECASE)]
    assert reads_payments == [], (path, name)


@pytest.mark.parametrize('path,name', [
    ('services/weg_settlement_service.py', 'derive_paid_advances'),
    ('services/weg_settlement_service.py', '_load_weg_input'),
    ('repositories/coverage_declaration_repo.py', 'owner_ids'),
])
def test_the_paid_figures_the_roster_and_the_frozen_record_read_the_record_function(path, name):
    assert ENTRY in _names(_function(path, name)), (path, name)


def test_the_levy_figures_read_the_record_they_are_given():
    assert 'levy_by_owner' in _names(_function('services/weg_settlement_service.py', '_levy_inputs'))


def test_the_derivations_the_readers_gave_up_exist_nowhere_in_the_application():
    found = {}
    for path in APP.rglob('*.py'):
        source = path.read_text(encoding='utf-8')
        for name in RETIRED:
            if re.search(rf'\b{name}\b', source):
                found.setdefault(name, []).append(str(path.relative_to(APP)))
    assert found == {}


def test_only_the_repository_feeds_the_builder_of_the_record():
    callers = []
    for path in APP.rglob('*.py'):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        if path.name != 'payment_record.py' and any(
                isinstance(node, ast.Call) and _called(node) == 'build_payment_record' for node in ast.walk(tree)):
            callers.append(str(path.relative_to(APP)))
    assert callers == ['repositories/weg_payment_year_repo.py']


def _called(call: ast.Call) -> str | None:
    function = call.func
    return function.id if isinstance(function, ast.Name) else function.attr if isinstance(function, ast.Attribute) else None


def test_the_guard_sees_a_reader_that_derives_payments_on_its_own_again():
    derives = ast.parse("async def owner_ids(self):\n    return await pay_svc.derive_hausgeld_total_for_period(owner)")
    reads = ast.parse("async def owner_ids(self):\n    return await years.payment_record(property)")
    assert _names(derives) & OLD_DERIVATIONS == {'derive_hausgeld_total_for_period'}
    assert _names(reads) & OLD_DERIVATIONS == set() and ENTRY in _names(reads)
