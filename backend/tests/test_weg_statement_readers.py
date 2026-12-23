"""Keep every legacy statement read behind the block version gate."""
import ast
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


def test_statement_reader_allowlist():
    sites = Counter()
    for path in APP.rglob('*.py'):
        source = path.read_text()
        if 'owners' in source or 'addressee_owner_profile_id' in source:
            sites.update((str(path.relative_to(APP)), fn, key) for fn, key in reads(ast.parse(source)))
    assert sites == Counter(LEGACY | PLANS)
