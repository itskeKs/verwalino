"""A search a user types into compares through `search_fold.matches()` and nowhere else (#1401, #1538).

Reads the source of `backend/app/` and fails on
- a call of `like()`, `ilike()` and their variants, `regexp_match()`, `strpos()`, or `op()` with one of these operators;
- `contains()`, `startswith()` or `endswith()` on a text column of a model;
- SQL text with LIKE, ILIKE, `~*`, STRPOS or POSITION(LOWER(.
It also reads the migrations for new SQL functions that search, which `matches()` cannot reach.

It cannot see a comparison made in Python after the query, or `contains()`, `startswith()` and `endswith()` on a column
that is reached through a variable or an alias.
"""
import ast
import importlib
import pkgutil
import re
from pathlib import Path

import pytest
import sqlalchemy as sa

import app.models
from app.models.base import Base

pytestmark = pytest.mark.no_db
BACKEND = Path(__file__).resolve().parents[1]
APP = BACKEND / "app"
FOLD = APP / "repositories/search_fold.py"

METHODS = {"like", "ilike", "not_like", "not_ilike", "notlike", "notilike", "icontains", "istartswith", "iendswith",
           "regexp_match", "strpos"}
ON_COLUMNS = {"contains", "startswith", "endswith"}
SQL = re.compile(r"(?i:\bilike\b|\bstrpos\s*\(|\bposition\s*\(\s*lower\b)|\bLIKE\b|~\*")

# The SQL searches that are older than the fold. A new one belongs here only with the reason why it stays literal.
SQL_SEARCHES = {
    "0056_property_source_classification.py": "finds a document id, which has no umlauts",
    "0063_original_source_access.py": "finds a document title literally until a new revision replaces the function",
}


def _text_columns():
    for module in pkgutil.iter_modules(app.models.__path__):
        importlib.import_module(f"app.models.{module.name}")
    return {(mapper.class_.__name__, key) for mapper in Base.registry.mappers
            for key, column in mapper.columns.items() if isinstance(column.type, sa.String)}


def _violations(source, text_columns):
    lines = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            name, target = node.func.attr, node.func.value
            operator = name == "op" and node.args and isinstance(node.args[0], ast.Constant) and SQL.search(node.args[0].value)
            column = (name in ON_COLUMNS and isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)
                      and (target.value.id, target.attr) in text_columns)
            if name in METHODS or operator or column:
                lines.append(node.lineno)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and SQL.search(node.value):
            lines.append(node.lineno)
    return sorted(set(lines))


def test_no_search_compares_text_beside_the_shared_fold():
    columns = _text_columns()
    found = [f"{path.relative_to(APP)}:{line}" for path in sorted(APP.rglob("*.py")) if path != FOLD
             for line in _violations(path.read_text(encoding="utf-8"), columns)]
    assert not found, "Search typed text with app.repositories.search_fold.matches() at:\n" + "\n".join(found)


def test_no_new_sql_function_searches_beside_the_shared_fold():
    pattern = re.compile(r"(?i)\bilike\b|\bposition\s*\(\s*lower\b")
    found = {path.name for path in (BACKEND / "migrations/versions").glob("*.py")
             if pattern.search(path.read_text(encoding="utf-8"))}
    assert found == SQL_SEARCHES.keys()


@pytest.mark.parametrize("source", [
    "statement.where(Person.last_name.ilike(f'%{q}%'))",
    "func.lower(Vendor.notes).like(pattern)",
    "Person.last_name.contains(q)",
    "Property.street.startswith(q, autoescape=True)",
    "column.op('~*')(q)",
    "column.regexp_match(q)",
    "func.strpos(func.lower(Unit.location), q)",
    "text('SELECT id FROM person WHERE last_name ILIKE :q')",
    "text('SELECT id FROM person WHERE last_name LIKE :q')",
])
def test_guard_sees_a_search_beside_the_fold(source):
    assert _violations(source, _text_columns()) == [1]


@pytest.mark.parametrize("source", [
    "statement.where(matches([Person.last_name], q))",
    "value.startswith('unit:')",
    "SettlementRun.snapshot_payload['inputs'].contains(key)",
    "func.similarity(func.lower(PropertyRule.search_text), q)",
    "'a row looks like one of another organization'",
])
def test_guard_leaves_other_comparisons_alone(source):
    assert _violations(source, _text_columns()) == []
