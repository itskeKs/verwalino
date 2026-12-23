"""Keep every legacy statement read behind the block version gate.

Covers Python sources under `backend/app/` only; not migrations, not the frontend, not names built at run time.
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
# The same names in any form: the AST check above sees only constant keys and attributes, not getattr,
# pop, raw SQL or a docstring. Per file: source-text occurrences of the address column, and string
# constants (f-string pieces and SQL included) that name `owner_results` or the snapshot key `owners`.
MENTIONS = {
    ('api/weg_settlements.py', 'addressee_owner_profile_id'): 3,  # response field, _line_out
    ('engine/types.py', 'addressee_owner_profile_id'): 1,  # docstring
    ('models/settlement_line.py', 'addressee_owner_profile_id'): 1,  # column
    ('services/weg_jahresabrechnung_pdf.py', 'addressee_owner_profile_id'): 2,  # F
    ('services/weg_settlement_service.py', 'addressee_owner_profile_id'): 2,  # docstring, line writer
    ('api/weg_settlements.py', 'owners'): 2,  # _run_out version gate
    ('engine/snapshot.py', 'owners'): 2,  # statement and plan snapshot writers
    ('services/weg_owner_balance.py', 'owners'): 1,  # _frozen_results, see LEGACY
    ('services/wirtschaftsplan_pdf.py', 'owners'): 1,  # plan result, see PLANS
    ('services/reserve_ledger_service.py', 'owners'): 1,  # plan result, see PLANS
    ('repositories/reserve_ledger_repo.py', 'owners'): 4,  # plan result and a bind parameter, see PLANS
    ('services/meeting_service.py', 'owners'): 1,  # error payload, no snapshot
    ('services/dunning_scope_service.py', 'owners'): 1,  # bind parameter
    ('repositories/payment_repo.py', 'owners'): 1,  # bind parameter
}
SQL_OWNERS = re.compile(r"->>?\s*'owners'")  # also matches 'result'->'owners'
WORDS = ('addressee_owner_profile_id', 'owner_results', 'owners')


def reads(node, function=''):
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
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


def mentions(source):
    counts = Counter({'addressee_owner_profile_id': source.count('addressee_owner_profile_id')})
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if 'owner_results' in node.value:
                counts['owner_results'] += 1
            if node.value == 'owners' or SQL_OWNERS.search(node.value):
                counts['owners'] += 1
    return +counts


def test_statement_reader_allowlist():
    sites = Counter()
    for path in APP.rglob('*.py'):
        source = path.read_text()
        if 'owners' in source or 'addressee_owner_profile_id' in source:
            sites.update((str(path.relative_to(APP)), fn, key) for fn, key in reads(ast.parse(source)))
    assert sites == Counter(LEGACY | PLANS)


def test_statement_owner_address_mentions_are_pinned():
    found = Counter()
    for path in APP.rglob('*.py'):
        source = path.read_text()
        if any(word in source for word in WORDS):
            found.update({(str(path.relative_to(APP)), key): n for key, n in mentions(source).items()})
    changed = [f'{file}: {key} appears {found[file, key]} times, pinned {MENTIONS.get((file, key), 0)}'
               for file, key in sorted(found.keys() | MENTIONS.keys()) if found[file, key] != MENTIONS.get((file, key), 0)]
    assert not changed, ('A new or changed mention of the statement owner address; the reader must dispatch on '
                         'the engine version (legacy owner address vs. block address) before the pin is raised: '
                         + '; '.join(changed))


@pytest.mark.parametrize('probe, expected', [
    ('from sqlalchemy import text\n'
     'q = text("SELECT l.addressee_owner_profile_id, r.snapshot_payload->\'result\'->\'owners\' FROM settlement_line l")\n',
     {'addressee_owner_profile_id': 1, 'owners': 1}),
    ("def read(line):\n    return getattr(line, 'addressee_owner_profile_id')\n", {'addressee_owner_profile_id': 1}),
    ("def read(payload):\n    return payload['result'].pop('owners')\n", {'owners': 1}),
    ("q = f\"SELECT r.snapshot_payload->>'owners', {x} FROM run r\"\nr = ['owner_results']\n", {'owners': 1, 'owner_results': 1}),
])
def test_mentions_see_every_form(probe, expected):
    assert mentions(probe) == Counter(expected)
