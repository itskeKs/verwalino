"""Every list query of a repository ends its sort on a unique key (#425).

Rows whose sort keys tie come back in whatever order the plan produces, so a list, an export or a spare cent
handed out in list order changes between two reads of unchanged data. A unique last key (in practice the primary
key) makes the order a function of the data. This test reads every ``order_by(...)`` call and every raw
``ORDER BY`` in ``app/repositories/`` and fails, naming file:line, for a query whose last sort key can tie.

The last key is unique when it is

* the sole primary key column or a single-column unique key of its table, or
* a column of a composite unique key whose other columns are all earlier sort keys of the same table or are
  fixed in the same query by an equality filter (``Model.column == value``, outside ``or_``/``not_``). The
  organization column counts as fixed: every repository query runs for one organization (explicit filter plus
  row-level security);
* in raw SQL, a column named ``id`` (every table's ``id`` is its sole primary key; the test checks that).

Keys are read from the model metadata only, so a unique index that exists only in a migration or is partial
(``postgresql_where``) is not seen. A key with a nullable column is not unique (NULLs tie). Where the scan cannot
decide, the place is listed in ``EXEMPT`` with its reason; an exemption without a reason, or one that no longer
applies, fails. The id of a place is ``<file>::<function>#<n>`` (the n-th ordering in that function), which
survives edits above it.
"""

from __future__ import annotations

import ast
import importlib
import re
from dataclasses import dataclass
from pathlib import Path

import pytest
from sqlalchemy import Table, UniqueConstraint, inspect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

import app.models  # noqa: F401  (registers every table in Base.metadata)
from app.models.base import Base

pytestmark = pytest.mark.no_db

APP_ROOT = Path(__file__).resolve().parents[1] / "app"
REPOSITORIES = APP_ROOT / "repositories"

# Places whose last sort key the scan cannot prove unique, each with the reason it is left as it is.
EXEMPT: dict[str, str] = {
    "property_knowledge_query_repo.py::PropertyKnowledgeQueryRepository.search_candidates#1":
        "the sort covers every column of the union row (score, kind, title, item_id, subject_id, subject_kind, "
        "field_key, value_fingerprint, status), so rows that tie are identical and have no order to fix",
}

DIRECTION = {"desc", "asc", "nulls_first", "nulls_last"}
ALWAYS_FIXED = {"organization_id"}


@dataclass(frozen=True)
class Column:
    table: Table
    name: str


class _IdOfVariable:
    """`<name>.id` where the name is a parameter or local: the primary key of the paged entity, by the same
    convention as the raw SQL check (every `id` column is its table's sole primary key)."""


@dataclass(frozen=True)
class Ordering:
    place: str
    path: str
    line: int
    keys: tuple[str, ...]
    verdict: str | None  # None: the last key is unique; otherwise why it is not
    raw_sql: bool = False

    def describe(self) -> str:
        return f"{self.path}:{self.line} [{self.place}] last key `{self.keys[-1] if self.keys else '?'}`: {self.verdict}"


def _unique_keys(table: Table) -> list[frozenset[str]]:
    """The unique keys of a table that hold for every row: the primary key, unique constraints and unique
    indexes without a ``WHERE`` and without a nullable column."""
    keys = [frozenset(c.name for c in table.primary_key.columns)]
    for constraint in table.constraints:
        if isinstance(constraint, UniqueConstraint):
            keys.append(frozenset(c.name for c in constraint.columns))
    for index in table.indexes:
        if index.unique and index.dialect_options["postgresql"]["where"] is None:
            keys.append(frozenset(c.name for c in index.columns))
    return [key for key in keys if key and all(not table.c[name].nullable for name in key)]


def _column(owner, attribute: str) -> Column | None:
    """`Model.attribute` as the table column it maps to; None for a name that is not a mapped column."""
    try:
        mapper = inspect(owner)
        column = mapper.get_property(attribute).columns[0]
    except Exception:
        return None
    return Column(mapper.local_table, column.name)


class _Scope:
    """What the scan resolves names against: the namespace of the repository module and, for ``self.model``,
    the model of the enclosing repository class."""

    def __init__(self, namespace: dict, class_models: dict[str, type]):
        self.namespace = namespace
        self.class_models = class_models

    def mapped_class(self, node: ast.expr, enclosing_class: str | None):
        if isinstance(node, ast.Name):
            candidate = self.namespace.get(node.id)
            return candidate if isinstance(candidate, type) and hasattr(candidate, "__table__") else None
        if (isinstance(node, ast.Attribute) and node.attr == "model" and isinstance(node.value, ast.Name)
                and node.value.id == "self" and enclosing_class):
            return self.class_models.get(enclosing_class)
        return None

    def column(self, node: ast.expr, enclosing_class: str | None) -> Column | None:
        if isinstance(node, ast.Attribute):
            owner = self.mapped_class(node.value, enclosing_class)
            if owner is not None:
                return _column(owner, node.attr)
        return None


def _strip_direction(node: ast.expr) -> ast.expr:
    while (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in DIRECTION
           and not node.args):
        node = node.func.value
    return node


def _parents(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    return {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}


def _fixed_columns(function: ast.AST, parents: dict, scope: _Scope, enclosing_class: str | None) -> set[Column]:
    """Columns that an equality filter in the function pins to one value (not inside or_/not_/|)."""
    fixed: set[Column] = set()
    for node in ast.walk(function):
        if not (isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], ast.Eq)):
            continue
        sides = [node.left, node.comparators[0]]
        columns = [scope.column(side, enclosing_class) for side in sides]
        if sum(column is not None for column in columns) != 1:
            continue  # a join condition (column == column), or no column at all
        negated = False
        parent = parents.get(node)
        while parent is not None and parent is not function:
            if (isinstance(parent, ast.Call) and getattr(parent.func, "id", getattr(parent.func, "attr", "")) in {"or_", "not_"}
                    or isinstance(parent, ast.BoolOp) and isinstance(parent.op, ast.Or)
                    or isinstance(parent, ast.BinOp) and isinstance(parent.op, ast.BitOr)
                    or isinstance(parent, ast.UnaryOp) and isinstance(parent.op, ast.Not)):
                negated = True
                break
            parent = parents.get(parent)
        if not negated:
            fixed.add(next(column for column in columns if column is not None))
    return fixed


def _judge_columns(items: list[Column | _IdOfVariable | str], fixed: set[Column]) -> str | None:
    """None when the last item is a unique key of its table, else the reason it is not."""
    last = items[-1]
    if isinstance(last, _IdOfVariable):
        return None
    if not isinstance(last, Column):
        return last
    earlier = {item.name for item in items[:-1] if isinstance(item, Column) and item.table is last.table}
    pinned = {column.name for column in fixed if column.table is last.table} | ALWAYS_FIXED
    for key in _unique_keys(last.table):
        if last.name in key and key - {last.name} <= earlier | pinned:
            return None
    return f"`{last.table.name}.{last.name}` is not a unique key of its table"


def _group_by_columns(call: ast.Call, scope: _Scope, enclosing_class: str | None) -> list[Column | None]:
    """The columns of every `.group_by(...)` earlier in the method chain that ends in this `.order_by(...)`."""
    columns: list[Column | None] = []
    node = call.func.value  # type: ignore[attr-defined]
    while isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        if node.func.attr == "group_by":
            columns.extend(scope.column(_strip_direction(arg), enclosing_class) for arg in node.args)
        node = node.func.value
    return columns


def _grouped_rows_are_unique(groups: list[Column | None], items: list) -> bool:
    """A grouped query returns one row per group: it is unique when every group column is a sort key or belongs
    to a table whose whole primary key is sorted (the group column is then a function of the sorted key)."""
    sorted_columns = {(item.table, item.name) for item in items if isinstance(item, Column)}
    for group in groups:
        if group is None:
            return False
        key = {column.name for column in group.table.primary_key.columns}
        if (group.table, group.name) not in sorted_columns and not all((group.table, name) in sorted_columns for name in key):
            return False
    return bool(groups)


# --- raw SQL ----------------------------------------------------------------------------------------------------

_ORDER_BY = re.compile(r"\bORDER\s+BY\b", re.IGNORECASE)
_SQL_END = re.compile(r"\b(LIMIT|OFFSET|FOR\s+UPDATE|FOR\s+SHARE|FETCH)\b", re.IGNORECASE)


def _sql_keys(text: str) -> list[str]:
    """The sort keys of the ORDER BY clause that starts at the beginning of `text`."""
    match = _SQL_END.search(text)
    clause = text[: match.start()] if match else text
    keys, depth, current = [], 0, ""
    for char in clause:
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth < 0:
                break
        if char == "," and depth == 0:
            keys.append(current)
            current = ""
        else:
            current += char
    keys.append(current)
    return [re.sub(r"\s+(ASC|DESC)(\s+NULLS\s+(FIRST|LAST))?\s*$", "", key.strip(), flags=re.IGNORECASE) for key in keys if key.strip()]


def _judge_sql(keys: list[str], sql: str) -> str | None:
    if re.fullmatch(r"(\w+\.)?id", keys[-1], flags=re.IGNORECASE):
        return None
    # `FROM f(...) WITH ORDINALITY AS a(.., n)` numbers the rows of each source in the order it returns them, so
    # the numbers of every such source together name one row.
    ordinals = {
        f"{alias}.{columns.split(',')[-1].strip() if columns else 'ordinality'}".lower()
        for alias, columns in re.findall(r"WITH\s+ORDINALITY\s+AS\s+(\w+)\s*(?:\(([^)]*)\))?", sql, flags=re.IGNORECASE)
    }
    if ordinals and keys[-1].lower() in ordinals and ordinals <= {key.lower() for key in keys}:
        return None
    return f"raw SQL key `{keys[-1]}` is not an id"


# --- the scan ---------------------------------------------------------------------------------------------------


def _text_of(node: ast.expr) -> str | None:
    """The text of a string constant or f-string (formatted parts become `{}`)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(part.value if isinstance(part, ast.Constant) else "{}" for part in node.values)
    return None


def _helper_keys(starred: ast.Starred, tree: ast.AST) -> tuple[list[ast.expr], str] | None:
    """`order_by(*self._keys())`: the tuple or list that the one method of that name returns, with its class."""
    call = starred.value
    if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and not call.args):
        return None
    matches = [
        (cls, function)
        for cls in ast.walk(tree) if isinstance(cls, ast.ClassDef)
        for function in cls.body
        if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)) and function.name == call.func.attr
    ]
    if len(matches) != 1:
        return None
    cls, function = matches[0]
    returns = [node for node in ast.walk(function) if isinstance(node, ast.Return)]
    if len(returns) == 1 and isinstance(returns[0].value, (ast.Tuple, ast.List)):
        return list(returns[0].value.elts), cls.name
    return None


def scan_source(source: str, filename: str, namespace: dict) -> list[Ordering]:
    """Every ordering in one module's source, with the verdict on its last sort key."""
    tree = ast.parse(source, filename=filename)
    source_lines = source.splitlines()
    parents = _parents(tree)
    class_models = {
        node.name: model
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef)
        for statement in node.body
        if isinstance(statement, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "model" for t in statement.targets)
        and isinstance(statement.value, ast.Name)
        for model in [namespace.get(statement.value.id)]
        if model is not None
    }
    scope = _Scope(namespace, class_models)
    docstrings = {
        node.body[0].value
        for node in ast.walk(tree)
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and node.body and isinstance(node.body[0], ast.Expr)
    }

    def place_of(node: ast.AST) -> tuple[str, ast.AST, str | None]:
        names, function, enclosing_class, current = [], None, None, parents.get(node)
        while current is not None:
            if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef)):
                names.append(current.name)
                function = function or current
            elif isinstance(current, ast.ClassDef):
                names.append(current.name)
                enclosing_class = enclosing_class or current.name
            current = parents.get(current)
        return ".".join(reversed(names)) or "<module>", function or tree, enclosing_class

    def item_of(key: ast.expr, enclosing_class: str | None) -> Column | _IdOfVariable | str:
        inner = _strip_direction(key)
        column = scope.column(inner, enclosing_class)
        if column is not None:
            return column
        if isinstance(inner, ast.Attribute) and isinstance(inner.value, ast.Name) and inner.value.id not in namespace:
            return _IdOfVariable() if inner.attr == "id" else f"`{ast.unparse(inner)}` is taken from a variable"
        return f"`{ast.unparse(inner)}` is an expression, not a column"

    candidates = [
        node for node in ast.walk(tree)
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "order_by")
        or (isinstance(node, (ast.Constant, ast.JoinedStr)) and node not in docstrings
            and not isinstance(parents.get(node), ast.JoinedStr) and _ORDER_BY.search(_text_of(node) or ""))
    ]
    found: list[Ordering] = []
    counters: dict[str, int] = {}
    for node in sorted(candidates, key=lambda n: (n.lineno, n.col_offset)):
        qualname, function, enclosing_class = place_of(node)
        base = f"{Path(filename).name}::{qualname}"
        if isinstance(node, ast.Call):
            counters[base] = counters.get(base, 0) + 1
            keys: list[ast.expr] = []
            for key in node.args:
                resolved = _helper_keys(key, tree) if isinstance(key, ast.Starred) else None
                keys.extend(resolved[0] if resolved else [key])
                enclosing_class = resolved[1] if resolved else enclosing_class
            items = [
                "the keys come from a helper call (`*...`)" if isinstance(key, ast.Starred) else item_of(key, enclosing_class)
                for key in keys
            ]
            if not items:
                verdict = "order_by() without a key"
            elif _grouped_rows_are_unique(_group_by_columns(node, scope, enclosing_class), items):
                verdict = None
            else:
                verdict = _judge_columns(items, _fixed_columns(function, parents, scope, enclosing_class))
            found.append(Ordering(f"{base}#{counters[base]}", filename, node.func.end_lineno, tuple(map(ast.unparse, keys)), verdict))
            continue
        text = _text_of(node)
        lines_with_order_by = [
            number for number in range(node.lineno, node.end_lineno + 1) if _ORDER_BY.search(source_lines[number - 1])
        ]
        for index, match in enumerate(_ORDER_BY.finditer(text)):
            counters[base] = counters.get(base, 0) + 1
            sql_keys = _sql_keys(text[match.end():])
            line = lines_with_order_by[index] if index < len(lines_with_order_by) else node.lineno
            found.append(Ordering(f"{base}#{counters[base]}", filename, line, tuple(sql_keys),
                                  _judge_sql(sql_keys, text) if sql_keys else "empty ORDER BY", raw_sql=True))
    return found


def scan_repositories() -> list[Ordering]:
    found: list[Ordering] = []
    for path in sorted(REPOSITORIES.glob("*.py")):
        module = importlib.import_module(f"app.repositories.{path.stem}")
        found.extend(scan_source(path.read_text(encoding="utf-8"), f"repositories/{path.name}", vars(module)))
    return found


# --- tests ------------------------------------------------------------------------------------------------------


def test_every_repository_list_ends_on_a_unique_sort_key() -> None:
    offenders = [o.describe() for o in scan_repositories() if o.verdict and o.place not in EXEMPT]
    assert offenders == [], (
        "Append the primary key of the listed entity as the last sort key; where the scan cannot decide, "
        "add the place to EXEMPT with the reason:\n" + "\n".join(offenders))


def test_every_exemption_names_a_place_that_still_needs_it_and_gives_a_reason() -> None:
    needing = {o.place for o in scan_repositories() if o.verdict}
    assert [place for place, reason in EXEMPT.items() if not reason.strip()] == []
    assert sorted(set(EXEMPT) - needing) == []


def test_the_scan_sees_every_order_by_call_of_the_repositories() -> None:
    """A call form the scan cannot read would pass unnoticed: the calls it found equal the calls the text names."""
    found = {path: 0 for path in sorted(REPOSITORIES.glob("*.py"))}
    for ordering in scan_repositories():
        if not ordering.raw_sql:
            found[REPOSITORIES / Path(ordering.path).name] += 1
    named = {path: len(re.findall(r"\.order_by\(", path.read_text(encoding="utf-8"))) for path in found}
    assert {path.name: count for path, count in found.items() if count != named[path]} == {}


def test_every_id_column_is_the_sole_primary_key_of_its_table() -> None:
    """The raw SQL check trusts a key named `id`."""
    assert sorted(
        table.name for table in Base.metadata.tables.values()
        if "id" in table.c and {c.name for c in table.primary_key.columns} != {"id"}) == []


# The scan itself, on throwaway models: it must flag a tied last key and accept the unique ones.


class _Probe(DeclarativeBase):
    pass


class _Item(_Probe):
    __tablename__ = "item"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column()
    number: Mapped[str] = mapped_column()
    seen_on: Mapped[str] = mapped_column()
    code: Mapped[str] = mapped_column(unique=True)
    __table_args__ = (UniqueConstraint("organization_id", "parent", name="uq_item_parent"),)
    parent: Mapped[int] = mapped_column()


@pytest.mark.parametrize(("order_by", "unique"), [
    ("_Item.seen_on", False),
    ("_Item.seen_on.desc()", False),
    ("_Item.seen_on, _Item.number", False),
    ("_Item.seen_on, _Item.id", True),
    ("_Item.seen_on.desc(), _Item.id.desc().nulls_last()", True),
    ("_Item.code", True),
    ("*columns", False),
    ("func.lower(_Item.number)", False),
])
def test_the_scan_tells_a_tied_last_key_from_a_unique_one(order_by: str, unique: bool) -> None:
    source = f"def list_items(self):\n    return select(_Item).order_by({order_by})\n"
    (ordering,) = scan_source(source, "probe.py", {"_Item": _Item})
    assert (ordering.verdict is None) is unique, ordering.verdict
    assert ordering.place == "probe.py::list_items#1"


def test_a_composite_unique_key_counts_when_the_other_columns_are_sorted_before_or_fixed() -> None:
    namespace = {"_Item": _Item}
    for body, unique in [
        ("select(_Item).order_by(_Item.parent)", True),  # organization_id is fixed by the repository contract
        ("select(_Item).where(_Item.number == 'x').order_by(_Item.seen_on)", False),
        ("select(_Item).order_by(_Item.seen_on, _Item.parent)", True),
        ("select(_Item).where(or_(_Item.seen_on == 'a', _Item.seen_on == 'b')).order_by(_Item.number)", False),
    ]:
        (ordering,) = scan_source(f"def f():\n    return {body}\n", "probe.py", namespace)
        assert (ordering.verdict is None) is unique, body


@pytest.mark.parametrize(("sql", "unique"), [
    ("SELECT 1 FROM t ORDER BY t.value_date, t.booked_at", False),
    ("SELECT 1 FROM t ORDER BY t.value_date, t.id", True),
    ("SELECT 1 FROM t ORDER BY id", True),
    ("SELECT 1 FROM t ORDER BY r.period_start, r.finalized_at LIMIT 1", False),
    ("SELECT 1 FROM t ORDER BY l.ord, f.value_date, f.id DESC LIMIT 1", True),
    ("SELECT 1 FROM unnest(:a) WITH ORDINALITY AS l(x, ord) CROSS JOIN LATERAL g(l.x) WITH ORDINALITY AS f "
     "ORDER BY l.ord, f.value_date, f.ordinality", True),
    ("SELECT 1 FROM unnest(:a) WITH ORDINALITY AS l(x, ord) CROSS JOIN LATERAL g(l.x) WITH ORDINALITY AS f "
     "ORDER BY f.value_date, f.ordinality", False),
])
def test_the_scan_reads_raw_sql_orderings(sql: str, unique: bool) -> None:
    source = f"def f(session):\n    return session.execute(text({sql!r}))\n"
    (ordering,) = scan_source(source, "probe.py", {})
    assert (ordering.verdict is None) is unique, ordering.verdict
