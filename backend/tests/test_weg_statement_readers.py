"""Keep every legacy statement read behind the block version gate.

A statement of an engine with blocks has `result.blocks` and no `result.owners`: a reader of the owner key returns
nothing for it, without an error. A new reader must dispatch on the engine version before a pin is raised.

Covered, in the Python sources under `backend/app/` only:
- reads of the key or the column by constant subscript, `.get` or attribute (`LEGACY`, `PLANS`);
- every occurrence of the column name `addressee_owner_profile_id` in the source text;
- every whole word `owners` and `owner_results` in a string constant, f-string pieces included, in whatever form
  the string reads the snapshot (`->`, `#>`, `jsonb_extract_path`, jsonpath, SQL subscript, dict key, `getattr`,
  `pop`, a bind parameter, message text); a docstring, the first statement of a module, class or function, is not
  counted for these two words, a string constant after it is;
- the callers of `owner_balance_results` and `_frozen_results`, which return an empty list for a block payload.

Not covered: migrations, the frontend, `SELECT *`-style reads that fetch all columns, and names built at run time.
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
# version first. Per call site: the function called, the module and the function that calls it.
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
WORD = re.compile(r'(?<![A-Za-z0-9_])owners(?![A-Za-z0-9_])|(?<![A-Za-z0-9_])owner_results(?![A-Za-z0-9_])')
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
CALLED = ('owner_balance_results', '_frozen_results')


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


def calls(node, function=''):
    if isinstance(node, FUNCTIONS):
        function = node.name
    if isinstance(node, ast.Call):
        name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, 'attr', None)
        if name in CALLED:
            yield name, function
    for child in ast.iter_child_nodes(node):
        yield from calls(child, function)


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
        'dispatch on the engine version (legacy owner address vs. block address) before the pin is raised. Covered: '
        'Python sources under backend/app/, the column name in the source text and the whole words owners and '
        'owner_results in any string constant that is not a docstring; not covered: migrations, the frontend, '
        '`SELECT *`-style reads of all columns, names built at run time. ' + '; '.join(diff))


def test_callers_of_the_empty_on_blocks_readers_are_pinned():
    found = Counter()
    for path in APP.rglob('*.py'):
        found.update((name, str(path.relative_to(APP)), fn) for name, fn in calls(ast.parse(path.read_text())))
    assert not (diff := changed(found, CALLERS)), (
        'A new or changed caller of a function that returns an empty list for a block payload (function / module / '
        'caller): it must dispatch on the engine version before the pin is raised: ' + '; '.join(diff))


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
