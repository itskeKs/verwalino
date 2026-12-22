"""Keep browser selection on the shared, visible-control path."""
import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_db
TESTS = Path(__file__).resolve().parent
HELPER = TESTS / "bdd/steps/browser_common.py"


def test_select_option_only_in_browser_helper():
    violations = []
    for path in sorted(TESTS.rglob("*.py")):
        if path == HELPER:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and (
                isinstance(node.func, ast.Attribute) and node.func.attr == "select_option"
                or isinstance(node.func, ast.Name) and node.func.id == "select_option"
            ):
                violations.append(f"{path.relative_to(TESTS)}:{node.lineno}")
    assert not violations, "Use browser_common.choose at:\n" + "\n".join(violations)
