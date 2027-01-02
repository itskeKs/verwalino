"""Keep browser selection on the shared, visible-control path."""
import ast
import re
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


def test_acceptance_scripts_use_visible_choice():
    acceptance = TESTS.parents[1] / "scripts/acceptance"
    helper = acceptance / "choose.cjs"
    violations = []
    for path in sorted(acceptance.rglob("*")):
        if path == helper or path.suffix not in {".js", ".cjs", ".mjs", ".ts"}:
            continue
        source = path.read_text(encoding="utf-8")
        for match in re.finditer(r"\bselectOption\s*\(", source):
            line = source.count("\n", 0, match.start()) + 1
            violations.append(f"{path.relative_to(acceptance)}:{line}")
    assert not violations, "Use choose.cjs at:\n" + "\n".join(violations)
    assert helper.is_file()
