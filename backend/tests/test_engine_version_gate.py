"""Engine versions must be compared numerically across all readers."""
import ast
import re
from pathlib import Path

import pytest

from app.engine import payment_placement as placement
from app.services.weg_jahresabrechnung_pdf import _engine_version_at_least

pytestmark = pytest.mark.no_db
ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "backend/app"


def version_text(node):
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str) and re.match(r"^m\d+\.\d+", node.value)
    if isinstance(node, (ast.Name, ast.Attribute)):
        return "engine_version" in (node.id if isinstance(node, ast.Name) else node.attr).lower()
    if isinstance(node, ast.Subscript):
        return getattr(node.slice, "value", None) == "engine_version"
    return (isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "get"
            and node.args and getattr(node.args[0], "value", None) == "engine_version")


def ordered_lines(source):
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Compare):
            left = node.left
            for op, right in zip(node.ops, node.comparators):
                if isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)) and (version_text(left) or version_text(right)):
                    yield node.lineno
                left = right


def test_planted_comparison_and_numeric_gate():
    for source in ['"m4.9.0" > "m4.20.0"', 'x <= run.engine_version', 'ENGINE_VERSION >= x',
                   'x < data["engine_version"]', 'data.get("engine_version") > x']:
        assert list(ordered_lines(source)) == [1]
    assert not list(ordered_lines('engine_version(x) >= floor'))
    for version, expected in [('m4.9.0', False), ('m4.20.0', True), (None, False), ('bad', False)]:
        assert placement.at_least(version, placement.BLOCKS_FROM) is expected
        assert _engine_version_at_least(version, "m4.20.0") is expected
    assert _engine_version_at_least("m4.20", "m4.20.0.0")
    assert not _engine_version_at_least("m4.20", "bad")


def typescript_ordered_lines(source):
    operand = r"""(?:\b(?:engine_version|engineVersion)\b|['"]m4\.[^'"]*['"])"""
    comparison = re.compile(rf"{operand}\s*[<>]=?|[<>]=?\s*(?:\w+\.)*{operand}")
    source = re.sub(r"(?ms)^function engineVersionAtLeast\(.*?^}", "", source)
    return (source.count("\n", 0, m.start()) + 1 for m in comparison.finditer(source))


def test_no_text_ordering():
    findings = [(path, line) for path in APP.rglob("*.py") for line in ordered_lines(path.read_text())]
    for path in (ROOT / "backend/migrations/versions").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and re.search(
                    r"""\bengine_version['"]?\s*(?:<(?!>)|>)""", node.value, re.I):
                findings.append((path, node.lineno))
    for path in (ROOT / "frontend/src").rglob("*.ts*"):
        if path.suffix in {".ts", ".tsx"}:
            findings.extend((path, line) for line in typescript_ordered_lines(path.read_text()))
    assert not findings


def test_record_callers_supply_blocks():
    assert not [(path, n.lineno) for path in APP.rglob("*.py") if path.name != "coverage_declaration_repo.py"
                for n in ast.walk(ast.parse(path.read_text())) if isinstance(n, ast.Call)
                and getattr(n.func, "attr", None) == "payment_record" and not any(k.arg == "blocks" for k in n.keywords)]



def test_typescript_version_comparison_self_check():
    for source in ('engineVersion > other', 'other <= run.engineVersion', 'run.engine_version >= other'):
        assert list(typescript_ordered_lines(source)) == [1]
