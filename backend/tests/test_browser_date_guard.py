"""Keep browser date entry and assertions on the visible German format."""
import ast
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_db
TESTS = Path(__file__).resolve().parent
NATIVE_SELECTOR = re.compile(r"""\[\s*type\s*=\s*['"]?date(?:time-local)?['"]?\s*\]""", re.IGNORECASE)

def count(source: str) -> int:
    places = 0
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            places += len(NATIVE_SELECTOR.findall(node.value))
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in {"fill", "to_have_value"}):
            for arg in [*node.args, *(kw.value for kw in node.keywords)]:
                if isinstance(arg, ast.Constant) and re.fullmatch(r"\d{4}-\d\d-\d\d(T.*)?", str(arg.value)):
                    places += 1
    return places


def test_detects_native_date_locators():
    assert count(r'''page.locator("input[type=date]")
page.locator('input[type="datetime-local"]')
page.locator("input[type=\"datetime-local\"]")''') == 3


def test_detects_iso_date_literals():
    assert count('''field.fill("2026-07-01")
expect(field).to_have_value("2026-07-01T14:05")
field.fill(value="2026-07-01")
fill_date(field, "2026-07-01")
expect_date(field, "2026-07-01")''') == 3


def test_browser_date_literals():
    found = {}
    for path in TESTS.rglob("*.py"):
        if path == Path(__file__).resolve():
            continue
        places = count(path.read_text(encoding="utf-8"))
        if places:
            found[str(path.relative_to(TESTS))] = places
    assert not found, "Use fill_date and expect_date for date inputs: " + str(found)
