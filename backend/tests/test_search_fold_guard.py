"""A search a user types into compares through `search_fold.matches()` and nowhere else (#1401, #1538).

In the source of `backend/app/` it fails on
- a call of `like()`, `ilike()` and their variants, `regexp_match()` or `strpos()`;
- `op()` or `bool_op()` with an operator that contains LIKE, SIMILAR TO or `~`;
- `contains()`, `startswith()` or `endswith()` on an expression that holds a text column of a model, `func.lower()` or
  `func.upper()`;
- SQL inside `text()`, `literal_column()` or `exec_driver_sql()` with LIKE in any spelling;
- any string with ILIKE, LIKE in capitals, LIKE beside LOWER() or UPPER() or before a `:parameter`, `~*`, STRPOS or
  POSITION( .. IN .. ).
In the migrations it fails on a new file with ILIKE, LIKE beside LOWER() or UPPER(), LIKE before CONCAT( or `'%' ||`, or
LOWER() or UPPER() inside POSITION() or STRPOS(): `matches()` cannot reach a SQL function.

It cannot see a comparison made in Python after the query; `contains()`, `startswith()` and `endswith()` on a column
that is reached through a variable or an alias without `func.lower()`; SQL put together at run time, so that no single
string holds the comparison; a lower-case `like` before a bare name or a literal in SQL that is held in a variable before
it reaches `text()`; or, in a migration, a literal LIKE that is none of the above or a match with `~` or `~*`.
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
OPERATORS = re.compile(r"(?i)like|similar\s+to|~")  # of op() and bool_op()
SQL_CALLS = {"text", "literal_column", "exec_driver_sql"}  # what stands inside is SQL, so „like“ is no English word

_INSIDE = r"(?:[^()]|\((?:[^()]|\([^()]*\))*\))"  # one step through parentheses, which may hold two more levels
# A search written as SQL. Migrations are held against this alone, in any spelling of the keywords.
_SQL_SEARCH = (
    r"\bilike\b"
    rf"|\b(?:lower|upper)\s*\({_INSIDE}*\)(?:\s*::\s*\w+)?\s+(?:not\s+)?like\b"
    r"|\blike\s+(?:lower\s*\(|upper\s*\(|concat\s*\(|'%'\s*\|\|)"
    rf"|\b(?:position|strpos)\s*\({_INSIDE}*?\b(?:lower|upper)\s*\("
)
MIGRATION_SEARCH = re.compile(_SQL_SEARCH, re.IGNORECASE)
# Any string of the application, also held against what German and English prose do not write.
SQL = re.compile(rf"(?i:{_SQL_SEARCH}|\bstrpos\s*\(|\blike\s+:\w)|\bLIKE\b|~\*"
                 rf"|\b(?:position|POSITION)\s*\({_INSIDE}*?\s(?i:in)\s")

# The SQL in migrations that looks like a search and is older than the fold. A new one belongs here only with the reason
# why it stays literal.
SQL_SEARCHES = {
    "0056_property_source_classification.py": "finds a document id, which has no umlauts",
    "0063_original_source_access.py": "finds a document title literally until a new revision replaces the function",
    "0112_context_mappings.py": "reads the key word of a context line, nothing a user searches for",
}


def _text_columns():
    for module in pkgutil.iter_modules(app.models.__path__):
        importlib.import_module(f"app.models.{module.name}")
    return {(mapper.class_.__name__, key) for mapper in Base.registry.mappers
            for key, column in mapper.columns.items() if isinstance(column.type, sa.String)}


def _called(node):
    """The name of the function or method that `node` calls, or None."""
    if not isinstance(node, ast.Call):
        return None
    return node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None)


def _column_or_lowered(node, text_columns):
    """A text column of a model, or func.lower() or func.upper() around whatever."""
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        return (node.value.id, node.attr) in text_columns
    return _called(node) in {"lower", "upper"} and ast.unparse(node.func).split(".")[-2:-1] == ["func"]


def _violations(source, text_columns):
    tree = ast.parse(source)
    inside_sql_calls = {id(part) for node in ast.walk(tree) if _called(node) in SQL_CALLS
                        for argument in node.args for part in ast.walk(argument)}
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            name, target = node.func.attr, node.func.value
            operator = (name in {"op", "bool_op"} and node.args and isinstance(node.args[0], ast.Constant)
                        and OPERATORS.search(node.args[0].value))
            contains = name in ON_COLUMNS and any(_column_or_lowered(part, text_columns) for part in ast.walk(target))
            if name in METHODS or operator or contains:
                lines.append(node.lineno)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if SQL.search(node.value) or id(node) in inside_sql_calls and re.search(r"(?i)\blike\b", node.value):
                lines.append(node.lineno)
    return sorted(set(lines))


def test_no_search_compares_text_beside_the_shared_fold():
    columns = _text_columns()
    found = [f"{path.relative_to(APP)}:{line}" for path in sorted(APP.rglob("*.py")) if path != FOLD
             for line in _violations(path.read_text(encoding="utf-8"), columns)]
    assert not found, "Search typed text with app.repositories.search_fold.matches() at:\n" + "\n".join(found)


def test_no_new_sql_function_searches_beside_the_shared_fold():
    found = {path.name for path in (BACKEND / "migrations/versions").glob("*.py")
             if MIGRATION_SEARCH.search(path.read_text(encoding="utf-8"))}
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
    "func.lower(Person.last_name).contains(q.lower(), autoescape=True)",
    "func.lower(func.coalesce(column, '')).startswith(q)",
    "func.coalesce(Person.company_name, '').contains(q)",
    "Person.last_name.op('like')(q)",
    "column.bool_op('not like')(q)",
    "text('select id from person where lower(last_name) like :q')",
    "text('select id from person where last_name like q')",
    "text(f'select id from person where last_name like {pattern}')",
    "text('select id from person where position(:q in lower(last_name)) > 0')",
    "QUERY = 'select id from person where lower(coalesce(notes, :empty)) like :q'",
])
def test_guard_sees_a_search_beside_the_fold(source):
    assert _violations(source, _text_columns()) == [1]


@pytest.mark.parametrize("source", [
    "statement.where(matches([Person.last_name], q))",
    "value.startswith('unit:')",
    "SettlementRun.snapshot_payload['inputs'].contains(key)",
    "func.similarity(func.lower(PropertyRule.search_text), q)",
    "'a row looks like one of another organization'",
    "fname.lower().endswith('.xml')",
    "parser.add_argument('--email', help='Login email (normalized like the app)')",
    "func.lower(User.email) == email.lower()",
    "text('SELECT id FROM person WHERE organization_id = :org')",
    "'Position (Betrag in EUR)'",
])
def test_guard_leaves_other_comparisons_alone(source):
    assert _violations(source, _text_columns()) == []


@pytest.mark.parametrize("sql", [
    "CREATE FUNCTION find(q text) ... WHERE lower(title) LIKE lower(q)",
    "WHERE lower(coalesce(d.title, '')) LIKE '%' || q || '%'",
    "WHERE d.title like lower(q)",
    "WHERE d.title LIKE concat('%', q, '%')",
    "WHERE d.title ILIKE q",
    "AND position(lower(query) IN lower(d.title)) > 0",
    "AND position(q in lower(d.title)) > 0",
    "AND strpos(lower(d.title), q) > 0",
])
def test_guard_sees_a_search_in_a_new_sql_function(sql):
    assert MIGRATION_SEARCH.search(f"op.execute(\"\"\"\n{sql}\n\"\"\")")


@pytest.mark.parametrize("sql", [
    "IF password_hash IS NULL OR password_hash NOT LIKE '$argon2id$%' THEN",
    "AND conname LIKE '%one_counterparty'",
    "IF position('session_user' IN definition)=0 THEN",
    "WHERE lower(btrim(u.email))=lower(btrim($1))",
    "# the claim is refused like a lost fence",
])
def test_guard_leaves_other_sql_in_migrations_alone(sql):
    assert not MIGRATION_SEARCH.search(sql)
