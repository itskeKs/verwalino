"""Keep browser date entry and assertions on the visible German format."""
import ast
import re
from collections import Counter
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_db
TESTS = Path(__file__).resolve().parent

# Remaining browser conversions in the second half of #1476.
REMAINING = {
    "bdd/steps/browser_dunning.py": 9,
    "bdd/steps/browser_rent.py": 1,
    "bdd/steps/browser_scope_forms.py": 3,
    "bdd/steps/browser_statements.py": 4,
    "bdd/steps/persons_key.py": 2,
    "bdd/steps/settlement_period.py": 7,
    "bdd/steps/special_levy.py": 3,
    "bdd/test_dunning_notice_journey.py": 9,
    "bdd/test_economic_plan_reserve.py": 1,
    "bdd/test_money_inputs.py": 1,
    "bdd/test_ownership_share_notation.py": 2,
    "bdd/test_weg_settlement.py": 4
}


def test_browser_date_literals():
    found = Counter()
    for path in TESTS.rglob("*.py"):
        if path == TESTS / "bdd/steps/browser_common.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr in {"fill", "to_have_value"}):
                for arg in [*node.args, *(kw.value for kw in node.keywords)]:
                    if isinstance(arg, ast.Constant) and re.fullmatch(r"\d{4}-\d\d-\d\d(T.*)?", str(arg.value)):
                        found[str(path.relative_to(TESTS))] += 1
    assert dict(found) == REMAINING
