"""Keep every legacy statement read behind the block version gate.

A statement of an engine with blocks has `result.blocks` and no `result.owners`: a reader of the owner key returns
nothing for it, without an error. A new reader must dispatch on the engine version before a pin is raised.

Covered, in the Python sources under `backend/app/` only:
- reads of the key or the column by constant subscript, `.get` or attribute (`LEGACY`, `PLANS`);
- every occurrence of the column name `addressee_owner_profile_id` in the source text;
- every whole word `owners` and `owner_results` in a string constant, f-string pieces included, in whatever form
  the string reads the snapshot (`->`, `#>`, `jsonb_extract_path`, jsonpath, SQL subscript, dict key, `getattr`,
  `pop`, a bind parameter, message text); a string constant after a docstring is counted;
- every attribute `.owners` and `.owner_results` (any context), keyword argument and class-level annotated field
  (a Pydantic model, a dataclass) of these names, per file and function or class (`USES`);
- the callers of `owner_balance_results` and `_frozen_results`, which return an empty list for a block payload,
  by name, attribute or import alias, and any other reference to them (`CALLERS`).

Not covered: docstrings (for the two words), bytes constants, migrations, the frontend, mail templates,
`SELECT *`-style reads of all columns at once, a function reached by its name as a string, and names built at
run time. Counts are per file (or per function), so removing one mention and adding another in the same place
passes.
"""
import ast
import re
from collections import Counter
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_db
APP = Path(__file__).resolve().parents[1] / 'app'
# Count sites too: another read in the same function needs review.
LEGACY = {
    ('services/weg_owner_balance.py', '_frozen_results', 'owners'): 1,  # _run_out below BLOCKS_FROM, or F
    ('api/weg_settlements.py', '_line_out', 'addressee_owner_profile_id'): 1,  # _run_out below BLOCKS_FROM
    ('services/weg_jahresabrechnung_pdf.py', 'build_weg_jahresabrechnung_html', 'addressee_owner_profile_id'): 2,  # F
}
# Economic plans have their own unrelated result.owners.
PLANS = {
    ('services/wirtschaftsplan_pdf.py', '_frozen_rate_count', 'owners'): 1,
    ('services/reserve_ledger_service.py', '_draft_lam', 'owners'): 1,
    ('repositories/reserve_ledger_repo.py', 'hausgeld_share', 'owners'): 1,
    ('repositories/reserve_ledger_repo.py', 'hausgeld_shares', 'owners'): 1,
}
# These functions return an empty list for a block payload, silently: a new caller dispatches on the engine
# version first. Per reference: the function, the module and the function that calls it.
CALLERS = {
    ('owner_balance_results', 'api/weg_settlements.py', '_run_out'): 1,  # answered only below BLOCKS_FROM
    ('owner_balance_results', 'services/weg_jahresabrechnung_pdf.py', 'build_weg_jahresabrechnung_html'): 1,  # F
    ('_frozen_results', 'services/weg_owner_balance.py', 'owner_balance_results'): 1,
}
# The same names in any form: the AST check above sees only constant keys and attributes, not getattr,
# pop, raw SQL or a message. Per file: source-text occurrences of the address column, and whole words `owners`
# and `owner_results` in string constants that are not docstrings. A word that has nothing to do with a statement
# stays pinned, with what it is.
MENTIONS = {
    ('api/weg_settlements.py', 'addressee_owner_profile_id'): 3,  # response field, _line_out
    ('engine/types.py', 'addressee_owner_profile_id'): 1,  # docstring
    ('models/settlement_line.py', 'addressee_owner_profile_id'): 1,  # column
    ('services/weg_jahresabrechnung_pdf.py', 'addressee_owner_profile_id'): 2,  # F
    ('services/weg_settlement_service.py', 'addressee_owner_profile_id'): 2,  # docstring, line writer
    ('api/weg_settlements.py', 'owners'): 3,  # _run_out version gate (2), route path input-owners
    ('engine/snapshot.py', 'owners'): 2,  # statement and plan snapshot writers
    ('services/weg_owner_balance.py', 'owners'): 1,  # _frozen_results, see LEGACY
    ('services/wirtschaftsplan_pdf.py', 'owners'): 1,  # plan result, see PLANS
    ('services/reserve_ledger_service.py', 'owners'): 1,  # plan result, see PLANS
    ('repositories/reserve_ledger_repo.py', 'owners'): 6,  # plan result and bind parameters, see PLANS
    ('services/meeting_service.py', 'owners'): 1,  # error payload, no snapshot
    ('services/dunning_scope_service.py', 'owners'): 2,  # bind parameter
    ('repositories/payment_repo.py', 'owners'): 2,  # bind parameter
    ('engine/weg.py', 'owners'): 3,  # error message text, no snapshot
    ('declarations/prompts.py', 'owners'): 1,  # prompt text for the model
    ('schemas/accounting_scope.py', 'owners'): 1,  # error message text
    ('services/organization_archive.py', 'owners'): 1,  # error message text, owners of a block unit
    ('services/special_levy_service.py', 'owners'): 1,  # error message text
}
# Attributes, keyword arguments and annotated class fields named like the result of a statement: the engine result
# and its inputs, the snapshot writers, the response models. Per file, kind, function (class for a field) and name.
USES = {
    ('api/payments.py', 'field', 'UnitMietkontoOut', 'owners'): 1,  # rental account, no statement
    ('api/payments.py', 'keyword', 'unit_statement', 'owners'): 1,  # rental account, no statement
    ('api/payments.py', 'attribute', 'unit_statement', 'owners'): 1,  # rental account, no statement
    ('api/weg_settlements.py', 'field', 'WegRunOut', 'owner_results'): 1,  # response model, see CALLERS
    ('api/weg_settlements.py', 'keyword', '_run_out', 'owner_results'): 1,  # response model, see CALLERS
    ('engine/snapshot.py', 'attribute', 'build_weg_snapshot_payload', 'owners'): 1,  # engine result into the snapshot
    ('engine/snapshot.py', 'attribute', 'build_plan_snapshot_payload', 'owners'): 1,  # plan result into the snapshot
    ('engine/types.py', 'field', 'WegBlockInput', 'owners'): 1,  # engine input
    ('engine/types.py', 'field', 'WegResult', 'owners'): 1,  # engine result, legacy statements
    ('engine/types.py', 'field', 'PlanResult', 'owners'): 1,  # economic plan result
    ('engine/unit_account.py', 'field', 'UnitAccount', 'owners'): 1,  # rental account, no statement
    ('engine/weg.py', 'keyword', 'compute_weg_jahresabrechnung', 'owners'): 1,  # engine result, legacy statements
    ('engine/weg.py', 'attribute', '_block_results', 'owners'): 1,  # engine input
    ('engine/weg.py', 'keyword', '_block_results', 'owners'): 1,  # engine result, legacy field left empty
    ('engine/wirtschaftsplan.py', 'keyword', 'compute_wirtschaftsplan', 'owners'): 1,  # economic plan result
    ('repositories/weg_payment_year_repo.py', 'keyword', 'frozen_block_owners', 'owners'): 1,  # flag of a row query
    ('services/dunning_service.py', 'attribute', '_owners_changed', 'owners'): 1,  # rental account, no statement
    ('services/dunning_service.py', 'attribute', '_require_database_owners', 'owners'): 1,  # rental account
    ('services/economic_plan_service.py', 'attribute', '_write_lines', 'owners'): 1,  # economic plan result
    ('services/payment_service.py', 'attribute', 'unit_account', 'owners'): 1,  # rental account, no statement
    ('services/payment_service.py', 'attribute', 'unit_accounts', 'owners'): 1,  # rental account, no statement
    ('services/weg_settlement_service.py', 'keyword', '_load_weg_input', 'owners'): 1,  # engine input
    ('services/weg_settlement_service.py', 'attribute', '_write_weg_lines', 'owners'): 1,  # engine result, not frozen
}
WORD = re.compile(r'(?<![A-Za-z0-9_])owners(?![A-Za-z0-9_])|(?<![A-Za-z0-9_])owner_results(?![A-Za-z0-9_])')
RESULT_NAMES = ('owners', 'owner_results')
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
CALLED = ('owner_balance_results', '_frozen_results')
COVERAGE = ('Covered: Python sources under backend/app/: subscripts, .get, attributes, keyword and field names, '
            'string constants outside docstrings, callers including import aliases. Not covered: docstrings, bytes '
            'constants, migrations, the frontend, mail templates, reads of all columns at once, names built at run '
            'time; counts are per file or function, so removing one mention and adding another in the same place '
            'passes.')


def reads(node, function=''):
    if isinstance(node, FUNCTIONS):
        function = node.name
    key = None
    if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load):
        key = node.slice
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'get' and node.args:
        key = node.args[0]
    elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load) and node.attr == 'addressee_owner_profile_id':
        yield function, node.attr
    if isinstance(key, ast.Constant) and key.value in ('owners', 'addressee_owner_profile_id'):
        yield function, key.value
    for child in ast.iter_child_nodes(node):
        yield from reads(child, function)


def uses(node, scope=''):
    if isinstance(node, FUNCTIONS + (ast.ClassDef,)):
        scope = node.name
    if isinstance(node, ast.Attribute) and node.attr in RESULT_NAMES:
        yield 'attribute', scope, node.attr
    elif isinstance(node, ast.keyword) and node.arg in RESULT_NAMES:
        yield 'keyword', scope, node.arg
    elif isinstance(node, ast.ClassDef):
        yield from (('field', node.name, stmt.target.id) for stmt in node.body
                    if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.target.id in RESULT_NAMES)
    for child in ast.iter_child_nodes(node):
        yield from uses(child, scope)


def callers(tree):
    """Every reference to a called function: by name, by import alias or as an attribute of any object."""
    bound = {name: name for name in CALLED}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            bound.update({alias.asname: alias.name for alias in node.names if alias.name in CALLED and alias.asname})
    found = []

    def visit(node, function=''):
        if isinstance(node, FUNCTIONS):
            function = node.name
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in bound:
            found.append((bound[node.id], function))
        elif isinstance(node, ast.Attribute) and node.attr in CALLED:
            found.append((node.attr, function))
        for child in ast.iter_child_nodes(node):
            visit(child, function)

    visit(tree)
    return found


def docstrings(tree):
    owners = (ast.Module, ast.ClassDef) + FUNCTIONS
    return {id(node.body[0].value) for node in ast.walk(tree)
            if isinstance(node, owners) and node.body and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant) and isinstance(node.body[0].value.value, str)}


def mentions(source):
    tree = ast.parse(source)
    skipped = docstrings(tree)
    counts = Counter({'addressee_owner_profile_id': source.count('addressee_owner_profile_id')})
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skipped:
            counts.update(WORD.findall(node.value))
    return +counts


def changed(found, pinned):
    return [f"{' / '.join(key)}: {found[key]} found, {pinned.get(key, 0)} pinned"
            for key in sorted(found.keys() | pinned.keys()) if found[key] != pinned.get(key, 0)]


def test_statement_reader_allowlist():
    sites = Counter()
    for path in APP.rglob('*.py'):
        source = path.read_text()
        if 'owners' in source or 'addressee_owner_profile_id' in source:
            sites.update((str(path.relative_to(APP)), fn, key) for fn, key in reads(ast.parse(source)))
    assert sites == Counter(LEGACY | PLANS)


def test_statement_owner_mentions_are_pinned():
    found = Counter()
    for path in APP.rglob('*.py'):
        found.update({(str(path.relative_to(APP)), key): n for key, n in mentions(path.read_text()).items()})
    assert not (diff := changed(found, MENTIONS)), (
        'A new or changed mention of the statement owner key or address (per file and word): the reader must '
        'dispatch on the engine version (legacy owner address vs. block address) before the pin is raised. '
        + COVERAGE + ' ' + '; '.join(diff))


def test_statement_owner_attributes_and_fields_are_pinned():
    found = Counter()
    for path in APP.rglob('*.py'):
        found.update((str(path.relative_to(APP)), *use) for use in uses(ast.parse(path.read_text())))
    assert not (diff := changed(found, USES)), (
        'A new or changed attribute, keyword argument or field named owners or owner_results (per file, kind, '
        'function or class, name): a block statement has no result.owners, so the reader must dispatch on the '
        'engine version before the pin is raised. ' + COVERAGE + ' ' + '; '.join(diff))


def test_callers_of_the_empty_on_blocks_readers_are_pinned():
    found = Counter()
    for path in APP.rglob('*.py'):
        found.update((name, str(path.relative_to(APP)), fn) for name, fn in callers(ast.parse(path.read_text())))
    assert not (diff := changed(found, CALLERS)), (
        'A new or changed caller of a function that returns an empty list for a block payload (function / module / '
        'caller): it must dispatch on the engine version before the pin is raised. ' + COVERAGE + ' ' + '; '.join(diff))


@pytest.mark.parametrize('probe, expected', [
    # the arrow operators
    ('from sqlalchemy import text\n'
     'q = text("SELECT l.addressee_owner_profile_id, r.snapshot_payload->\'result\'->\'owners\' FROM settlement_line l")\n',
     {'addressee_owner_profile_id': 1, 'owners': 1}),
    ("q = f\"SELECT r.snapshot_payload->>'owners', {x} FROM run r\"\nr = ['owner_results']\n", {'owners': 1, 'owner_results': 1}),
    # the exact constant
    ("def read(payload):\n    return payload['result'].pop('owners')\n", {'owners': 1}),
    ("def read(line):\n    return getattr(line, 'addressee_owner_profile_id')\n", {'addressee_owner_profile_id': 1}),
    # the paths into the snapshot that earlier versions of this check did not see
    ("q = \"SELECT r.snapshot_payload #> '{result,owners}' FROM run r\"\n", {'owners': 1}),
    ("q = \"SELECT r.snapshot_payload #>> '{result,owners}' FROM run r\"\n", {'owners': 1}),
    ("q = \"SELECT jsonb_extract_path(r.snapshot_payload, 'result', 'owners') FROM run r\"\n", {'owners': 1}),
    ("q = \"SELECT jsonb_path_query(r.snapshot_payload, '$.result.owners[*]') FROM run r\"\n", {'owners': 1}),
    ("q = \"SELECT r.snapshot_payload['result']['owners'] FROM run r\"\n", {'owners': 1}),
    # the whole word only
    ("q = ['owners_meeting', 'result_owners', 'owner', 'ownership', 'owners2']\n", {}),
    # a docstring is not counted, a string constant after it is
    ('"""The owners of a module."""\n'
     'class Reader:\n    """The owners of a class: owner_results."""\n'
     'async def read(payload):\n    """The owners of a statement."""\n    "owners"\n    return payload["owners"]\n',
     {'owners': 2}),
])
def test_mentions_see_every_form(probe, expected):
    assert mentions(probe) == Counter(expected)


@pytest.mark.parametrize('probe, expected', [
    ('def read(result):\n    return [o.owner_profile_id for o in result.owners]\n', [('attribute', 'read', 'owners')]),
    ('def read(out):\n    return out.owner_results\n', [('attribute', 'read', 'owner_results')]),
    ('class Frozen(BaseModel):\n    owners: list[Owner]\n    other: int\n'
     'def read(payload):\n    return Frozen.model_validate(payload["result"]).owners\n',
     [('field', 'Frozen', 'owners'), ('attribute', 'read', 'owners')]),
    ('def build(rows):\n    return Out(owner_results=rows, id=1)\n', [('keyword', 'build', 'owner_results')]),
    ('def read(owners):\n    owners = []\n    return owners\n', []),
])
def test_uses_see_attributes_keywords_and_fields(probe, expected):
    assert Counter(uses(ast.parse(probe))) == Counter(expected)


@pytest.mark.parametrize('probe, expected', [
    ('from x import owner_balance_results\ndef read(run):\n    return owner_balance_results(run)\n',
     [('owner_balance_results', 'read')]),
    ('from x import owner_balance_results as balances\ndef read(run):\n    return balances(run.snapshot_payload)\n',
     [('owner_balance_results', 'read')]),
    ('import app.services.weg_owner_balance as m\ndef read(run):\n    return m.owner_balance_results(run)\n',
     [('owner_balance_results', 'read')]),
    ('from x import _frozen_results as frozen\ndef read(p):\n    return list(map(frozen, p))\n',
     [('_frozen_results', 'read')]),
    ('from x import block_balance_results as balances\ndef read(run):\n    return balances(run)\n', []),
])
def test_callers_see_aliases(probe, expected):
    assert Counter(callers(ast.parse(probe))) == Counter(expected)
