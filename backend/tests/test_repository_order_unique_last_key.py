"""Every list query of a repository ends its sort on a key that is unique among the rows it returns (#425).

Rows whose sort keys tie come back in whatever order the plan produces, so a list, an export or a spare cent
handed out in list order changes between two reads of unchanged data. A unique last key (in practice the primary
key of the listed entity) makes the order a function of the data. This test reads every ordering in
``app/repositories/`` and fails, naming file:line, for one whose last key can tie. It reads

* ``.order_by(...)`` calls, ``order_by=`` keywords (``func.row_number().over(order_by=...)``),
  ``aggregate_order_by(...)`` and ``.within_group(...)`` (a window written with positional arguments is not read);
* every raw ``ORDER BY``. The SQL is the string expression it stands in: adjacent literals, f-strings (a formatted
  part reads as ``{}``) and pieces joined by ``+`` are read whole; an upper-case ``ORDER`` that no ``BY`` follows in
  its string expression (pieces joined by ``join`` or ``format``) is reported as unreadable.

The statement of an ordering is the method chain it ends (``select(...).join(...).where(...).order_by(...)``,
including what is chained after it), followed through a variable (the assignments to it earlier in the function,
back to the latest one that starts the statement anew), through ``self.<method>()`` and ``super().<method>()``
(the returns of that method, base classes included) and through ``Repository[Model](...)``, which stands for
``select(Model)``. A statement that starts anywhere else (a parameter, a call the scan does not know) or is a
compound select (``union`` and the like) is not visible, and the place is reported.

The last sort key is unique when both hold:

1. In its table it is the sole primary key column or a single-column unique key, or a column of a composite unique
   key whose other columns are earlier sort keys of the same table or are pinned. A pin is an equality
   ``Model.column == value`` that is a conjunct (a ``where``/``filter`` argument, ``and_``, ``&``) of the same
   statement, so not inside ``or_``/``not_``/``~``/``|``/``case``/a subquery, not in a join condition or a sort
   expression, and not only in a branch (if, loop, try) that the ordering is outside of. Its other side holds no
   column (no mapped column, no column of an ``aliased()`` entity or a subquery, no SQL function).
   ``filter_by(column=value)`` pins likewise when the statement has no join. In raw SQL a pin is
   ``alias.column = :param`` (or a literal, or ``CAST(:param AS type)``) among the ``AND`` conjuncts of the
   statement's WHERE, which has no top-level ``OR``. The organization column counts as pinned: every repository
   query runs for one organization (explicit filter plus row-level security).
2. The rows the query returns do not repeat it: every table of which the statement selects an entity or a column
   is fixed by one row of the key's table. A table is fixed when all columns of one of its unique keys are pinned
   or equated, in a join condition or a filter of the statement, with columns of tables that are fixed already. So
   the key of the listed entity counts through many-to-one joins (each joined table is fixed by the listed row),
   the key of a table that a many-to-one join adds does not (the listed rows repeat it), and a join of a table the
   statement does not select only repeats identical rows. The key of the optional side of an outer join does not
   count (rows without a match tie on NULL). Where an alias, a subquery, a ``*`` list or a full outer join hides
   what is selected, the place is reported.

Unique by their shape are also: the sort of a grouped query that covers every group column (or the whole primary
key of the group column's table); ``<name>.id`` of a parameter that the statement selects (the paged entity of
``pagination.page_rows``: every ``id`` column is its table's sole primary key, which a test checks); and in raw SQL
the ``ordinality`` columns of all ``WITH ORDINALITY`` sources of the statement together.

In raw SQL a sort key is ``alias.column``, a bare column of a statement with one table, or a select alias
(``expr AS name``) that resolves to one of these; anything else is an expression. A table that is not in the model
(an f-string placeholder) has ``id`` as its only key, and ``x.id`` of an alias the FROM clause does not name is
accepted in a statement with one table only. The FROM clause is read when it is ``table alias`` items with
``JOIN ... ON`` (or commas); a function, a subselect or a compound statement there is not read, and the place is
reported.

Keys are read from the model metadata only, so a unique index that exists only in a migration or is partial
(``postgresql_where``) is not seen. A key with a nullable column is not unique (NULLs tie). Where the scan cannot
decide, the place is listed in ``EXEMPT`` with its reason; an exemption without a reason, or one that no longer
applies, fails. The id of a place is ``<file>::<function>#<n>`` (the n-th ordering in that function), which
survives edits above it.
"""

from __future__ import annotations

import ast
import importlib
import io
import re
import tokenize
from dataclasses import dataclass, field
from inspect import getsource
from pathlib import Path

import pytest
from sqlalchemy import Table, UniqueConstraint, inspect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.orm.util import AliasedClass
from sqlalchemy.sql import ClauseElement

import app.models  # noqa: F401  (registers every table in Base.metadata)
from app.models import AgendaItem, LeaseAgreement, OwnersMeeting, Unit
from app.models.base import Base

pytestmark = pytest.mark.no_db

APP_ROOT = Path(__file__).resolve().parents[1] / "app"
REPOSITORIES = APP_ROOT / "repositories"

# Places whose last sort key the scan cannot prove unique, each with the reason it is left as it is.
EXEMPT: dict[str, str] = {
    "property_knowledge_query_repo.py::PropertyKnowledgeQueryRepository.search_candidates#1":
        "the sort covers every column of the union row (score, kind, title, item_id, subject_id, subject_kind, "
        "field_key, value_fingerprint, status), so rows that tie are identical and have no order to fix",
    "bank_account_repo.py::BankAccountRepository.list_with_property_names#1":
        "the outer join to accounting_scope_binding matches at most one row per bank account (partial unique index "
        "uq_binding_bank_account of migration 0032, which the model metadata does not carry), so the rows are one "
        "per bank account",
    "reserve_ledger_repo.py::ReserveLedgerRepository.finalized#1":
        "the outer join to accounting_scope_binding matches at most one row per settlement run (partial unique index "
        "uq_binding_settlement_run of migration 0032, which the model metadata does not carry), so the rows are one "
        "per settlement run",
    "base.py::TenantRepository.list_all#1":
        "the last key is self.model.id, the primary key of the one entity _base_query selects; the scan cannot "
        "follow the class attribute",
    "dsgvo_repo.py::DsgvoRepository.retention_bindings#1":
        "person_retention_view returns SELECT DISTINCT (kind, entity_type, entity, until_date) and the sort covers "
        "all four columns, so no two rows tie",
}

DIRECTION = {"desc", "asc", "nulls_first", "nulls_last"}
ALWAYS_FIXED = {"organization_id"}
FILTERS = {"where", "filter"}
JOINS = {"join", "outerjoin", "join_from"}
COMPOUND = {"union", "union_all", "intersect", "intersect_all", "except_", "except_all"}
# Statements are built in branches; a filter in a branch that the ordering is not in does not hold for it.
BRANCHES = tuple(getattr(ast, name) for name in ("If", "For", "AsyncFor", "While", "Try", "TryStar", "Match", "IfExp")
                 if hasattr(ast, name))
# What makes a local name an SQL object (an alias, a subquery, a column expression) instead of a Python value.
SELECTABLE_CALLS = {"aliased", "alias", "subquery", "cte", "lateral", "scalar_subquery", "with_polymorphic"}
SQL_NAMES = {"func", "case", "select", "text", "literal_column", "column", "cast", "type_coerce", "and_", "or_",
             "not_", "exists", "any_", "all_"}


@dataclass(frozen=True)
class Column:
    table: Table
    name: str


@dataclass(frozen=True)
class Opaque:
    """A selected source the scan cannot trace to a table: an `aliased()` entity, a subquery, a `*` list."""

    what: str


@dataclass(frozen=True)
class _IdOfVariable:
    """`<name>.id`: the primary key of the entity that the parameter `<name>` stands for, when the statement selects
    that parameter (`pagination.page_rows`), by the same convention as the raw SQL check (every `id` column is its
    table's sole primary key)."""

    name: str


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


def _table_keys(source) -> list[frozenset[str]]:
    return _unique_keys(source) if isinstance(source, Table) else []


def _column(owner, attribute: str) -> Column | None:
    """`Model.attribute` as the table column it maps to; None for a name that is not a mapped column."""
    try:
        mapper = inspect(owner)
        column = mapper.get_property(attribute).columns[0]
    except Exception:
        return None
    return Column(mapper.local_table, column.name)


def _callee(call: ast.Call) -> str:
    func = call.func
    return func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""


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


def _conjuncts(expr: ast.expr) -> list[ast.expr]:
    """The parts of a filter that all must hold: the members of an `and_(...)`, `a & b` or `a and b`."""
    if isinstance(expr, ast.Call) and _callee(expr) == "and_":
        return [part for arg in expr.args for part in _conjuncts(arg)]
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.BitAnd):
        return _conjuncts(expr.left) + _conjuncts(expr.right)
    if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.And):
        return [part for value in expr.values for part in _conjuncts(value)]
    return [expr]


def _equality(node: ast.expr) -> tuple[ast.expr, ast.expr] | None:
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], ast.Eq):
        return node.left, node.comparators[0]
    return None


# --- the statement of an ordering -------------------------------------------------------------------------------


@dataclass
class Join:
    target: ast.expr | None
    condition: ast.expr | None  # None: none given
    outer: bool  # `outerjoin` or `isouter=True`: the target is the optional side


@dataclass
class Statement:
    """What the scan knows of the statement an ordering belongs to, over every path that builds it."""

    selected: list[ast.expr] = field(default_factory=list)  # the select lists
    joins: list[Join] = field(default_factory=list)
    sources: list[ast.expr] = field(default_factory=list)  # `select_from(...)`
    filters: list[ast.expr] = field(default_factory=list)  # the arguments of `where`/`filter` that always apply
    filter_by: list[ast.keyword] = field(default_factory=list)
    group_by: list[ast.expr] = field(default_factory=list)
    opaque: str | None = None  # why the statement cannot be read
    seen: set[int] = field(default_factory=set)  # the assignments and returns read already


def _join_of(name: str, call: ast.Call) -> Join:
    first = 1 if name == "join_from" else 0
    given = call.args[first + 1] if len(call.args) > first + 1 else None
    condition = given or next((k.value for k in call.keywords if k.arg in {"onclause", "on"}), None)
    flagged = [k for k in call.keywords if k.arg in {"isouter", "full"} and not (
        isinstance(k.value, ast.Constant) and k.value.value is False)]
    return Join(call.args[first] if len(call.args) > first else None, condition, name == "outerjoin" or bool(flagged))


class _Reader:
    """Reads the statement an ordering belongs to and what it says about the rows."""

    def __init__(self, tree: ast.AST, parents: dict, scope: _Scope):
        self.tree = tree
        self.parents = parents
        self.scope = scope
        self._definitions: dict[tuple[int, str | None], dict[str, list[ast.expr]]] = {}

    # the chain
    def chain_top(self, node: ast.AST) -> ast.AST:
        """The outermost call of the method chain that `node` is a link of."""
        while True:
            parent = self.parents.get(node)
            grandparent = self.parents.get(parent)
            if (isinstance(parent, ast.Attribute) and parent.value is node and isinstance(grandparent, ast.Call)
                    and grandparent.func is parent):
                node = grandparent
            else:
                return node

    def enclosing_select(self, node: ast.AST) -> ast.AST | None:
        current = self.parents.get(node)
        while current is not None:
            if isinstance(current, ast.Call) and isinstance(current.func, ast.Name) and current.func.id == "select":
                return self.chain_top(current)
            current = self.parents.get(current)
        return None

    def statement(self, top: ast.AST | None, order_node: ast.AST, function: ast.AST, cls: str | None) -> Statement:
        statement = Statement()
        if top is None:
            statement.opaque = "no select statement surrounds it"
            return statement
        ancestors = set()
        node: ast.AST | None = order_node
        while node is not None:
            ancestors.add(node)
            node = self.parents.get(node)
        self._chain(top, function, cls, statement, ancestors, top.lineno, None, 0)
        return statement

    def _conditional(self, node: ast.AST, ancestors: set, function: ast.AST) -> bool:
        """Whether `node` sits in a branch that the ordering is not in (so its filters may not apply)."""
        current = self.parents.get(node)
        while current is not None and current is not function:
            if isinstance(current, BRANCHES) and current not in ancestors:
                return True
            current = self.parents.get(current)
        return False

    def _chain(self, expr, function, cls, statement, ancestors, before, override, depth) -> None:
        conditional = self._conditional(expr, ancestors, function)
        while True:
            if isinstance(expr, ast.Call):
                func = expr.func
                if isinstance(func, ast.Name) and func.id == "select":
                    statement.selected.extend(expr.args if override is None else override)
                    return
                if isinstance(func, ast.Subscript) and self.scope.mapped_class(func.slice, cls) is not None:
                    statement.selected.append(func.slice)  # `Repository[Model](...)` lists the rows of Model
                    return
                if isinstance(func, ast.Attribute):
                    receiver = func.value
                    inherited = isinstance(receiver, ast.Call) and _callee(receiver) == "super"
                    if inherited or isinstance(receiver, ast.Name) and receiver.id == "self":
                        self._method(func.attr, function, cls, statement, ancestors, override, depth, inherited)
                        return
                    override = self._apply(func.attr, expr, statement, conditional, override)
                    expr = func.value
                    continue
            elif isinstance(expr, ast.Name):
                self._variable(expr, function, cls, statement, ancestors, before, override, depth)
                return
            statement.opaque = f"it is built from `{ast.unparse(expr)[:40]}`"
            return

    @staticmethod
    def _apply(name: str, call: ast.Call, statement: Statement, conditional: bool, override):
        if name in FILTERS and not conditional:
            statement.filters.extend(call.args)
        elif name == "filter_by" and not conditional:
            statement.filter_by.extend(call.keywords)
        elif name in JOINS:
            statement.joins.append(_join_of(name, call))
            if any(keyword.arg == "full" for keyword in call.keywords):
                statement.opaque = "a full outer join is not read"
        elif name == "select_from":
            statement.sources.extend(call.args)
        elif name == "group_by" and not conditional:
            statement.group_by.extend(call.args)
        elif name == "add_columns":
            statement.selected.extend(call.args)
        elif name in COMPOUND:
            statement.opaque = "a compound select is not read"
        elif name == "with_only_columns" and override is None:
            return list(call.args)
        return override

    def _variable(self, name, function, cls, statement, ancestors, before, override, depth) -> None:
        if depth > 16:
            statement.opaque = "it is built through too many steps"
            return
        assigned = [
            node for node in ast.walk(function)
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None and node.lineno < before
            and any(isinstance(target, ast.Name) and target.id == name.id
                    for target in (node.targets if isinstance(node, ast.Assign) else [node.target]))
        ]
        assigned.sort(key=lambda node: node.lineno)
        for index in range(len(assigned) - 1, -1, -1):  # an assignment that starts the statement anew drops the older ones
            starts_anew = not any(isinstance(n, ast.Name) and n.id == name.id for n in ast.walk(assigned[index].value))
            if starts_anew and not self._conditional(assigned[index], ancestors, function):
                assigned = assigned[index:]
                break
        if not assigned:
            statement.opaque = (f"`{name.id}` is a parameter" if name.id in self.parameters(function)
                                else f"`{name.id}` is not assigned before")
            return
        for node in assigned:
            if id(node) not in statement.seen:
                statement.seen.add(id(node))
                self._chain(node.value, function, cls, statement, ancestors, node.lineno, override, depth + 1)

    def _method(self, name, function, cls, statement, ancestors, override, depth, inherited) -> None:
        method = self._find_method(cls, name, inherited)
        returns = [n.value for n in ast.walk(method) if isinstance(n, ast.Return) and n.value is not None] if method else []
        if depth > 16 or not returns:
            statement.opaque = f"`self.{name}()` is not a method that returns a statement"
            return
        for value in returns:
            if id(value) not in statement.seen:
                statement.seen.add(id(value))
                self._chain(value, method, cls, statement, ancestors, value.lineno, override, depth + 1)

    def _find_method(self, cls: str | None, name: str, inherited: bool):
        classes = [node for node in ast.walk(self.tree)
                   if isinstance(node, ast.ClassDef) and node.name == cls and not inherited]
        owner = self.scope.namespace.get(cls)
        for base in owner.__mro__[1:] if isinstance(owner, type) else []:
            try:
                classes.append(ast.parse(getsource(base)).body[0])
            except (OSError, TypeError, SyntaxError):
                continue
        for node in classes:
            for member in getattr(node, "body", []):
                if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)) and member.name == name:
                    return member
        return None

    # what the statement says
    def _definitions_of(self, function: ast.AST, cls: str | None) -> dict[str, list[ast.expr]]:
        """Local names that hold an SQL object (a column, an `aliased()` entity, a subquery, a column expression),
        with the values assigned to them. An assignment that awaits holds a Python value, whatever it reads."""
        key = (id(function), cls)
        if key not in self._definitions:
            defs: dict[str, list[ast.expr]] = {}
            for node in ast.walk(function):
                if not isinstance(node, ast.Assign) or any(isinstance(n, ast.Await) for n in ast.walk(node.value)):
                    continue
                if any(isinstance(n, ast.Name) and n.id in SQL_NAMES | SELECTABLE_CALLS
                       or isinstance(n, ast.Attribute) and (n.attr in SELECTABLE_CALLS or self.scope.column(n, cls))
                       for n in ast.walk(node.value)):
                    for target in node.targets:
                        if isinstance(target, ast.Name):
                            defs.setdefault(target.id, []).append(node.value)
            self._definitions[key] = defs
        return self._definitions[key]

    @staticmethod
    def parameters(function: ast.AST) -> set[str]:
        args = getattr(function, "args", None)
        return {a.arg for a in [*args.posonlyargs, *args.args, *args.kwonlyargs]} if args else set()

    def _is_value(self, node: ast.expr, function: ast.AST, cls: str | None) -> bool:
        """Whether `node` is a Python value: it holds no column and no SQL object."""
        selectables = self._definitions_of(function, cls)
        for n in ast.walk(node):
            if isinstance(n, ast.Name):
                module_level = self.scope.namespace.get(n.id)
                if (n.id in SQL_NAMES or n.id in selectables or isinstance(module_level, (ClauseElement, AliasedClass))
                        or self.scope.mapped_class(n, cls) is not None):
                    return False
            elif isinstance(n, ast.Attribute) and (n.attr == "c" or self.scope.mapped_class(n, cls) is not None):
                return False
        return True

    def _entity_table(self, node: ast.expr, cls: str | None) -> Table | None:
        model = self.scope.mapped_class(node, cls)
        if model is None and isinstance(node, ast.Attribute):
            model = self.scope.mapped_class(node.value, cls)
        return inspect(model).local_table if model is not None else None

    def pins(self, statement: Statement, function: ast.AST, cls: str | None) -> set[Column]:
        """The columns that a filter of the statement holds to one value for every row."""
        fixed: set[Column] = set()
        for expr in statement.filters:
            for conjunct in _conjuncts(expr):
                sides = _equality(conjunct)
                for column_side, value_side in ((sides, sides[::-1]) if sides else ()):
                    column = self.scope.column(column_side, cls)
                    if column is not None and self._is_value(value_side, function, cls):
                        fixed.add(column)
        table = self._entity_table(statement.selected[0], cls) if statement.selected else None
        if table is not None and not statement.joins and not statement.sources:
            for keyword in statement.filter_by:
                if keyword.arg in table.c and self._is_value(keyword.value, function, cls):
                    fixed.add(Column(table, keyword.arg))
        return fixed

    def equalities(self, statement: Statement, cls: str | None) -> list[tuple[tuple[Table, str], tuple[Table, str]]]:
        """Columns that a join condition or filter of the statement equates with each other."""
        found = []
        for expr in [*(join.condition for join in statement.joins if join.condition is not None), *statement.filters]:
            for conjunct in _conjuncts(expr):
                sides = _equality(conjunct)
                columns = [self.scope.column(side, cls) for side in sides] if sides else []
                if len(columns) == 2 and all(columns):
                    found.append(((columns[0].table, columns[0].name), (columns[1].table, columns[1].name)))
        return found

    def sources_of(self, statement: Statement, function: ast.AST, cls: str | None) -> set[Table | Opaque]:
        """The tables of which the statement selects an entity or a column. A local name stands for what was
        assigned to it, except an `aliased()` entity or a subquery, which hide their table."""
        defs = self._definitions_of(function, cls)
        found: set[Table | Opaque] = set()
        expanded: set[str] = set()

        def read(expr: ast.AST) -> None:
            if isinstance(expr, ast.Starred):
                found.add(Opaque("a select list built with `*`"))
            for n in ast.walk(expr):
                model = self.scope.mapped_class(n, cls)
                if model is not None:
                    found.add(inspect(model).local_table)
                elif isinstance(n, ast.Name) and n.id not in expanded:
                    if isinstance(self.scope.namespace.get(n.id), (ClauseElement, AliasedClass)):
                        found.add(Opaque(f"`{n.id}`"))
                    for value in defs.get(n.id, []):
                        expanded.add(n.id)
                        if isinstance(value, ast.Call) and _callee(value) in SELECTABLE_CALLS:
                            found.add(Opaque(f"`{n.id}`"))
                        else:
                            read(value)

        for arg in statement.selected:
            read(arg)
        return found

    def group_columns(self, statement: Statement, cls: str | None) -> list[Column | None]:
        return [self.scope.column(_strip_direction(arg), cls) for arg in statement.group_by]


def _matched(node, name, known, equalities, pinned) -> bool:
    if name in ALWAYS_FIXED or (node, name) in pinned:
        return True
    return any((a == (node, name) and b[0] in known) or (b == (node, name) and a[0] in known) for a, b in equalities)


def _undetermined(start, selected, keys_of, equalities, pinned) -> list:
    """The selected sources that one row of `start` does not fix: a source is fixed when every column of one of
    its unique keys is pinned or equated with a column of a source that is fixed already."""
    known = {start}
    candidates = set(selected) | {node for pair in equalities for node, _ in pair}
    progress = True
    while progress:
        progress = False
        for node in candidates - known:
            if any(all(_matched(node, name, known, equalities, pinned) for name in key) for key in keys_of(node)):
                known.add(node)
                progress = True
    return [node for node in selected if node not in known]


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


def _name_of(source) -> str:
    return source.name if isinstance(source, Table) else source.what


def _judge_statement(items: list, statement: Statement, reader: _Reader, function: ast.AST, cls: str | None) -> str | None:
    """None when the last sort key is unique among the rows the statement returns, else why it is not."""
    last = items[-1]
    if isinstance(last, _IdOfVariable):
        if last.name in reader.parameters(function) and any(
                isinstance(arg, ast.Name) and arg.id == last.name for arg in statement.selected):
            return None
        return f"`{last.name}.id` is not the id of a parameter that the statement selects"
    if not isinstance(last, Column):
        return last
    if _grouped_rows_are_unique(reader.group_columns(statement, cls), items):
        return None
    pins = reader.pins(statement, function, cls)
    reason = _judge_columns(items, pins)
    if reason:
        return reason
    key = f"`{last.table.name}.{last.name}`"
    optional = {inspect(model).local_table for join in statement.joins if join.outer
                for model in [reader.scope.mapped_class(join.target, cls)] if model is not None}
    if last.table in optional:
        return f"{key} is on the optional side of an outer join: the rows without a match tie on NULL"
    if statement.opaque:
        return f"{key} is unique in its table, but the statement is not visible ({statement.opaque}): a join may repeat it"
    stray = _undetermined(last.table, reader.sources_of(statement, function, cls), _table_keys,
                          reader.equalities(statement, cls), {(column.table, column.name) for column in pins})
    if stray:
        return (f"a join can repeat {key}: one row of `{last.table.name}` does not fix the rows of "
                f"{', '.join(sorted(map(_name_of, stray)))}")
    return None


# --- raw SQL ----------------------------------------------------------------------------------------------------

_ORDER_BY = re.compile(r"\bORDER\s+BY\b", re.IGNORECASE)
_LONE_ORDER = re.compile(r"\bORDER\b(?!\s+(?i:BY)\b)")
_SQL_END = re.compile(r"\b(LIMIT|OFFSET|FOR\s+UPDATE|FOR\s+SHARE|FETCH)\b", re.IGNORECASE)
_CLAUSE_END = r"\b(?:GROUP\s+BY|HAVING|WINDOW|ORDER\s+BY|LIMIT|OFFSET|FETCH|FOR\s+(?:UPDATE|SHARE)|UNION|INTERSECT|EXCEPT)\b"
_FROM_ITEM = re.compile(
    r"\s*(?:LATERAL\s+)?(?P<table>\{\}|[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)?)(?:\s+AS)?(?:\s+(?P<alias>[A-Za-z_]\w*))?\s*",
    re.IGNORECASE)
_COLUMN_EQUALS_COLUMN = re.compile(r"\(?\s*(\w+)\.(\w+)\s*=\s*(\w+)\.(\w+)\s*\)?", re.IGNORECASE)
_COLUMN_EQUALS_VALUE = re.compile(
    r"\(?\s*(?:(\w+)\.)?(\w+)\s*=\s*(?::\w+|'[^']*'|-?\d+(?:\.\d+)?|CAST\(\s*:\w+\s+AS\s+[\w\[\]]+\s*\))\s*\)?",
    re.IGNORECASE)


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


def _mask(text: str) -> str:
    """`text` with everything inside parentheses and quotes blanked: what is left is the top level of a statement."""
    out, depth, quoted = [], 0, False
    for char in text:
        if quoted:
            quoted = char != "'"
            out.append(" ")
        elif char == "'":
            quoted = True
            out.append(" ")
        elif char == "(":
            out.append("(" if depth == 0 else " ")
            depth += 1
        elif char == ")":
            depth -= 1
            out.append(")" if depth == 0 else " ")
        else:
            out.append(char if depth == 0 else " ")
    return "".join(out)


def _closing_parenthesis(text: str, start: int) -> int:
    depth, quoted = 0, False
    for index in range(start + 1, len(text)):
        char = text[index]
        if quoted:
            quoted = char != "'"
        elif char == "'":
            quoted = True
        elif char == "(":
            depth += 1
        elif char == ")":
            if depth == 0:
                return index
            depth -= 1
    return len(text)


def _select_bounds(text: str, position: int) -> tuple[int, int] | None:
    """The SELECT that holds `position`: the innermost parentheses around it whose content starts with SELECT, else
    the whole text when it does."""
    opened, quoted = [], False
    for index in range(position):
        char = text[index]
        if quoted:
            quoted = char != "'"
        elif char == "'":
            quoted = True
        elif char == "(":
            opened.append(index)
        elif char == ")" and opened:
            opened.pop()
    for start in [*reversed(opened), -1]:
        if re.match(r"\s*SELECT\b", text[start + 1:], re.IGNORECASE):
            return start + 1, len(text) if start < 0 else _closing_parenthesis(text, start)
    return None


def _and_parts(text: str, flat: str) -> list[str]:
    """The conjuncts of a condition; none when the condition has a top-level OR (its AND may bind weaker)."""
    if re.search(r"\bOR\b", flat, re.IGNORECASE):
        return []
    parts, last = [], 0
    for match in re.finditer(r"\bAND\b", flat, re.IGNORECASE):
        parts.append(text[last:match.start()])
        last = match.end()
    parts.append(text[last:])
    return [part.strip() for part in parts]


@dataclass
class _Raw:
    """A raw SELECT as far as the scan reads it."""

    tables: dict[str, Table | None] = field(default_factory=dict)  # alias -> table (None: not a table of the model)
    selected: set[str] = field(default_factory=set)  # aliases of which the select list names a column
    select_aliases: dict[str, str] = field(default_factory=dict)  # `expr AS name`
    equalities: list = field(default_factory=list)
    pinned: set = field(default_factory=set)
    optional: set[str] = field(default_factory=set)  # aliases on the optional side of an outer join
    opaque: str | None = None


def _parse_raw(text: str, position: int) -> _Raw:
    raw = _Raw()
    bounds = _select_bounds(text, position)
    if bounds is None:
        raw.opaque = "the ORDER BY does not belong to a SELECT"
        return raw
    body = text[bounds[0]:bounds[1]]
    flat = _mask(body)
    select_at = re.match(r"\s*SELECT\b(?:\s+DISTINCT\b)?", flat, re.IGNORECASE)
    from_at = re.search(r"\bFROM\b", flat, re.IGNORECASE)
    if re.search(r"\b(?:UNION|INTERSECT|EXCEPT)\b", flat, re.IGNORECASE):
        raw.opaque = "a compound statement is not read"
        return raw
    if not select_at or not from_at:
        raw.opaque = "a SELECT without FROM is not read"
        return raw
    stop = re.compile(r"\bWHERE\b|" + _CLAUSE_END, re.IGNORECASE).search(flat, from_at.end())
    from_end = stop.start() if stop else len(body)
    where_text = where_flat = ""
    if stop and stop.group().upper() == "WHERE":
        where_end = re.compile(_CLAUSE_END, re.IGNORECASE).search(flat, stop.end())
        where_text = body[stop.end():where_end.start() if where_end else len(body)]
        where_flat = flat[stop.end():where_end.start() if where_end else len(body)]
    from_text, from_flat = body[from_at.end():from_end], flat[from_at.end():from_end]
    equalities: list[tuple[str, str, str, str]] = []
    cuts, last = [], 0
    for match in re.finditer(r"\bJOIN\b|,", from_flat, re.IGNORECASE):
        cuts.append((last, match.start()))
        last = match.end()
    cuts.append((last, len(from_flat)))
    joins_after = []
    for begin, end in cuts:
        item, item_flat = from_text[begin:end], from_flat[begin:end]
        modifier = re.search(r"(?:\b(?:NATURAL|INNER|LEFT|RIGHT|FULL|OUTER|CROSS)\b\s*)+$", item_flat, re.IGNORECASE)
        joins_after.append(modifier.group().lower() if modifier else "")
        if modifier:
            item, item_flat = item[:modifier.start()], item_flat[:modifier.start()]
        on = re.search(r"\bON\b", item_flat, re.IGNORECASE)
        head = item[:on.start()] if on else item
        parsed = _FROM_ITEM.fullmatch(head)
        if not parsed:
            raw.opaque = f"a FROM item that is not `table alias` is not read (`{' '.join(head.split())[:40]}`)"
            return raw
        name = parsed["table"].split(".")[-1].lower()
        alias = (parsed["alias"] or name).lower()
        raw.tables[alias] = Base.metadata.tables.get(name)
        if on:
            equalities.extend(_COLUMN_EQUALS_COLUMN.fullmatch(part).groups() for part in
                              _and_parts(item[on.end():], item_flat[on.end():])
                              if _COLUMN_EQUALS_COLUMN.fullmatch(part))
    aliases = list(raw.tables)
    for index, words in enumerate(joins_after[:-1]):
        if "left" in words:
            raw.optional.add(aliases[index + 1])
        if "right" in words or "full" in words:
            raw.optional.update(aliases)
    single = next(iter(raw.tables)) if len(raw.tables) == 1 else None
    for part in _and_parts(where_text, where_flat):
        if _COLUMN_EQUALS_COLUMN.fullmatch(part):
            equalities.append(_COLUMN_EQUALS_COLUMN.fullmatch(part).groups())
        elif found := _COLUMN_EQUALS_VALUE.fullmatch(part):
            alias = (found.group(1) or single or "").lower()
            if alias in raw.tables:
                raw.pinned.add((alias, found.group(2).lower()))
    raw.equalities = [((a.lower(), b.lower()), (c.lower(), d.lower())) for a, b, c, d in equalities
                      if a.lower() in raw.tables and c.lower() in raw.tables]
    select_text, select_flat = body[select_at.end():from_at.start()], flat[select_at.end():from_at.start()]
    mentioned = {(a or b).lower() for a, b in re.findall(r"\b(\w+)\.(?:\w+|\*)|\b(\w+)::", select_text)}
    raw.selected = mentioned & set(raw.tables) or set(raw.tables)
    last = 0
    for comma in [*(m.start() for m in re.finditer(",", select_flat)), len(select_text)]:
        named = re.fullmatch(r"(?s)(.*\S)\s+AS\s+(\w+)\s*", select_text[last:comma], re.IGNORECASE)
        if named:
            raw.select_aliases[named.group(2).lower()] = named.group(1).strip()
        last = comma + 1
    return raw


def _raw_key(key: str, raw: _Raw) -> tuple[str, str] | str:
    """`alias.column` of a sort key, or why it is not one."""
    if column := re.fullmatch(r"(\w+)\.(\w+)", key):
        return column.group(1).lower(), column.group(2).lower()
    if re.fullmatch(r"[A-Za-z_]\w*", key):
        name = key.lower()
        if name in raw.select_aliases:
            source = re.fullmatch(r"(\w+)\.(\w+)", raw.select_aliases[name])
            if source:
                return source.group(1).lower(), source.group(2).lower()
            return f"raw SQL key `{key}` is the alias of an expression, not of a column"
        if len(raw.tables) == 1:
            return next(iter(raw.tables)), name
        return f"raw SQL key `{key}` does not say which table it belongs to"
    return f"raw SQL key `{key}` is an expression, not a column"


def _judge_sql(keys: list[str], text: str, position: int) -> str | None:
    # `FROM f(...) WITH ORDINALITY AS a(.., n)` numbers the rows of each source in the order it returns them, so
    # the numbers of every such source together name one row.
    ordinals = {
        f"{alias}.{columns.split(',')[-1].strip() if columns else 'ordinality'}".lower()
        for alias, columns in re.findall(r"WITH\s+ORDINALITY\s+AS\s+(\w+)\s*(?:\(([^)]*)\))?", text, flags=re.IGNORECASE)
    }
    if ordinals and keys[-1].lower() in ordinals and ordinals <= {key.lower() for key in keys}:
        return None
    raw = _parse_raw(text, position)
    if raw.opaque:
        return f"raw SQL: {raw.opaque}"
    resolved = [_raw_key(key, raw) for key in keys]
    last = resolved[-1]
    if isinstance(last, str):
        return last
    alias, name = last
    if alias not in raw.tables:
        return None if name == "id" and len(raw.tables) == 1 else f"raw SQL key `{keys[-1]}` names a table that the FROM clause does not"

    def keys_of(node: str) -> list[frozenset[str]]:
        table = raw.tables[node]
        return _unique_keys(table) if table is not None else [frozenset({"id"})]

    if alias in raw.optional:
        return f"raw SQL key `{keys[-1]}` is on the optional side of an outer join: the rows without a match tie on NULL"
    earlier = {column for other, column in (item for item in resolved[:-1] if isinstance(item, tuple)) if other == alias}
    pinned = {column for other, column in raw.pinned if other == alias} | ALWAYS_FIXED
    if not any(name in key and key - {name} <= earlier | pinned for key in keys_of(alias)):
        return f"raw SQL key `{keys[-1]}` (`{alias}.{name}`) is not a unique key of its table"
    stray = _undetermined(alias, raw.selected, keys_of, raw.equalities, raw.pinned)
    if stray:
        return f"a join can repeat raw SQL key `{keys[-1]}`: one row of `{alias}` does not fix the rows of {', '.join(sorted(stray))}"
    return None


# --- the scan ---------------------------------------------------------------------------------------------------


def _string_expr(node: ast.AST) -> bool:
    """A string constant, an f-string, or a `+` that has one of them as an operand."""
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _string_expr(node.left) or _string_expr(node.right)
    return isinstance(node, ast.JoinedStr)


def _text_of(node: ast.expr) -> str:
    """The text of a string expression: constants, f-strings and pieces joined by `+`; what is not text reads `{}`."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(part.value if isinstance(part, ast.Constant) else "{}" for part in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _text_of(node.left) + _text_of(node.right)
    return "{}"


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


def _sites(tree: ast.AST, parents: dict, docstrings: set) -> list[tuple[ast.AST, str]]:
    """Every place that orders rows: the call or keyword, or the string expression that holds ORDER."""
    sites: list[tuple[ast.AST, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = _callee(node)
            if isinstance(node.func, ast.Attribute) and name == "order_by":
                sites.append((node, "call"))
            elif isinstance(node.func, ast.Attribute) and name == "within_group":
                sites.append((node, "within"))
            elif name == "aggregate_order_by":
                sites.append((node, "aggregate"))
            sites.extend((keyword, "keyword") for keyword in node.keywords if keyword.arg == "order_by")
        elif _string_expr(node) and node not in docstrings:
            parent = parents.get(node)
            if isinstance(parent, ast.JoinedStr) or isinstance(parent, ast.BinOp) and _string_expr(parent):
                continue  # a part of a larger string expression
            text = _text_of(node)
            if _ORDER_BY.search(text) or _LONE_ORDER.search(text):
                sites.append((node, "string"))
    return sites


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
    reader = _Reader(tree, parents, scope)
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
            return _IdOfVariable(inner.value.id) if inner.attr == "id" else f"`{ast.unparse(inner)}` is taken from a variable"
        return f"`{ast.unparse(inner)}` is an expression, not a column"

    found: list[Ordering] = []
    counters: dict[str, int] = {}
    for node, kind in sorted(_sites(tree, parents, docstrings), key=lambda site: (site[0].lineno, site[0].col_offset)):
        qualname, function, enclosing_class = place_of(node)
        base = f"{Path(filename).name}::{qualname}"
        if kind != "string":
            counters[base] = counters.get(base, 0) + 1
            if kind == "keyword":
                value = node.value  # type: ignore[attr-defined]
                key_nodes = list(value.elts) if isinstance(value, (ast.Tuple, ast.List)) else [value]
                line = value.lineno
            else:
                args = node.args  # type: ignore[attr-defined]
                key_nodes = list(args[1:] if kind == "aggregate" else args)
                line = node.func.end_lineno if kind == "call" else node.lineno  # type: ignore[attr-defined]
            keys: list[ast.expr] = []
            for key in key_nodes:
                resolved = _helper_keys(key, tree) if isinstance(key, ast.Starred) else None
                keys.extend(resolved[0] if resolved else [key])
                enclosing_class = resolved[1] if resolved else enclosing_class
            items = [
                "the keys come from a helper call (`*...`)" if isinstance(key, ast.Starred) else item_of(key, enclosing_class)
                for key in keys
            ]
            if not items:
                verdict = "order_by() without a key"
            else:
                top = reader.chain_top(node) if kind == "call" else reader.enclosing_select(node)
                statement = reader.statement(top, node, function, enclosing_class)
                verdict = _judge_statement(items, statement, reader, function, enclosing_class)
            found.append(Ordering(f"{base}#{counters[base]}", filename, line, tuple(map(ast.unparse, keys)), verdict))
            continue
        text = _text_of(node)
        lines_with_order_by = [
            number for number in range(node.lineno, node.end_lineno + 1) if _ORDER_BY.search(source_lines[number - 1])
        ]
        readable = 0
        for match in sorted([*_ORDER_BY.finditer(text), *_LONE_ORDER.finditer(text)], key=lambda m: m.start()):
            counters[base] = counters.get(base, 0) + 1
            place = f"{base}#{counters[base]}"
            if not _ORDER_BY.match(text, match.start()):
                found.append(Ordering(place, filename, node.lineno, (),
                                      "an ORDER keyword that no BY follows in its string expression: the SQL cannot be "
                                      "read whole", raw_sql=True))
                continue
            sql_keys = _sql_keys(text[match.end():])
            line = lines_with_order_by[readable] if readable < len(lines_with_order_by) else node.lineno
            readable += 1
            found.append(Ordering(place, filename, line, tuple(sql_keys),
                                  _judge_sql(sql_keys, text, match.start()) if sql_keys else "empty ORDER BY", raw_sql=True))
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


# What the text of a module names, counted without the scan: calls and keywords by their spelling, raw SQL by the
# word ORDER in its string literals.
_NAMED_ORDERINGS = re.compile(r"\.order_by\(|\border_by\s*=(?!=)|\baggregate_order_by\(|\.within_group\(")


def _order_words_in_strings(source: str) -> int:
    """How many orderings the string literals of a module name: each `ORDER BY` and each `ORDER` without a `BY`
    (a docstring is not SQL)."""
    tree = ast.parse(source)
    docstring_lines = {
        node.body[0].lineno
        for node in ast.walk(tree)
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)
    }
    literals = [
        token.string for token in tokenize.generate_tokens(io.StringIO(source).readline)
        if token.type == tokenize.STRING and token.start[0] not in docstring_lines
        or token.type == getattr(tokenize, "FSTRING_MIDDLE", None)
    ]
    return sum(len(_ORDER_BY.findall(text)) + len(_LONE_ORDER.findall(text)) for text in literals)


def test_the_scan_sees_every_ordering_the_text_names() -> None:
    """A form the scan cannot read would pass unnoticed: the orderings it found equal the ones the text names."""
    found: dict[tuple[str, bool], int] = {}
    for ordering in scan_repositories():
        key = (Path(ordering.path).name, ordering.raw_sql)
        found[key] = found.get(key, 0) + 1
    mismatches = {}
    for path in sorted(REPOSITORIES.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        for raw, named in ((False, len(_NAMED_ORDERINGS.findall(source))), (True, _order_words_in_strings(source))):
            if found.get((path.name, raw), 0) != named:
                mismatches[f"{path.name} {'raw SQL' if raw else 'calls and keywords'}"] = (found.get((path.name, raw), 0), named)
    assert mismatches == {}, "(found, named in the text)"


def test_the_count_sees_the_forms_the_review_found_missing() -> None:
    """The text counts that back the test above do count a window keyword and an ORDER split over a `+`."""
    window = "select(func.row_number().over(order_by=(Unit.number, Unit.id)))"
    assert len(_NAMED_ORDERINGS.findall(window)) == 1
    assert _order_words_in_strings("text('SELECT 1 ORDER ' + 'BY x')\n") == 1
    assert _order_words_in_strings('"""A docstring that says ORDER BY."""\ntext("SELECT 1 ORDER BY x")\n') == 1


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


# The statement an ordering belongs to: the rows the query returns, the filters that pin a column, every spelling of
# an ordering. Real models, so the keys are the ones of the schema.

_REAL = {"AgendaItem": AgendaItem, "LeaseAgreement": LeaseAgreement, "OwnersMeeting": OwnersMeeting, "Unit": Unit}


def _scan(source: str) -> list[Ordering]:
    return scan_source(source, "probe.py", dict(_REAL))


def _raw(sql: str) -> str:
    return f"def f(session):\n    return session.execute(text({sql!r}))\n"


FLAGGED = {
    # 1. a join can repeat the last key: the key is unique in its table, not among the rows the query returns
    "join repeats the unit of a lease":
        "def f():\n    return select(LeaseAgreement).join(Unit, Unit.id == LeaseAgreement.unit_id)"
        ".order_by(Unit.number, Unit.id)\n",
    "raw join repeats the unit of a lease": _raw(
        "SELECT l.id FROM lease_agreement l JOIN unit u ON u.id = l.unit_id WHERE l.organization_id = :org "
        "ORDER BY u.number, u.id"),
    "raw select alias named id": _raw(
        "SELECT l.unit_id AS id FROM lease_agreement l WHERE l.organization_id = :org ORDER BY l.valid_from, id"),
    # 2. a pin is an equality of the same statement, against a value, that every row passes
    "pin in another statement of the function":
        "def f(meeting):\n    wanted = select(AgendaItem).where(AgendaItem.meeting_id == meeting)\n"
        "    return select(AgendaItem).order_by(AgendaItem.item_number)\n",
    "negated pin with ~":
        "def f(meeting):\n    return select(AgendaItem).where(~(AgendaItem.meeting_id == meeting))"
        ".order_by(AgendaItem.item_number)\n",
    "negated pin with not_":
        "def f(meeting):\n    return select(AgendaItem).where(not_(AgendaItem.meeting_id == meeting))"
        ".order_by(AgendaItem.item_number)\n",
    "unequal is no pin":
        "def f(meeting):\n    return select(AgendaItem).where(AgendaItem.meeting_id != meeting)"
        ".order_by(AgendaItem.item_number)\n",
    "pin inside case in the sort":
        "def f(meeting):\n    return select(AgendaItem).order_by(case((AgendaItem.meeting_id == meeting, 0), else_=1), "
        "AgendaItem.item_number)\n",
    "pin inside or_":
        "def f(meeting):\n    return select(AgendaItem).where(or_(AgendaItem.meeting_id == meeting, "
        "AgendaItem.item_number > 3)).order_by(AgendaItem.item_number)\n",
    "join against an aliased parent":
        "def f():\n    parent = aliased(OwnersMeeting)\n"
        "    return select(AgendaItem).join(parent, parent.id == AgendaItem.meeting_id)"
        ".order_by(AgendaItem.item_number)\n",
    "filter against a column of an aliased parent":
        "def f():\n    parent = aliased(OwnersMeeting)\n"
        "    return select(AgendaItem).join(parent, AgendaItem.meeting_id == AgendaItem.meeting_id)"
        ".where(AgendaItem.meeting_id == parent.id).order_by(AgendaItem.item_number)\n",
    "id of an aliased entity":
        "def f():\n    parent = aliased(OwnersMeeting)\n    return select(AgendaItem).join(parent, "
        "parent.id == AgendaItem.meeting_id).order_by(parent.number, parent.id)\n",
    "id of a parameter that the statement does not select":
        "def f(parent):\n    return select(AgendaItem).join(parent, parent.id == AgendaItem.meeting_id)"
        ".order_by(parent.number, parent.id)\n",
    "compound select":
        "def f():\n    return select(Unit).union(select(Unit)).order_by(Unit.number, Unit.id)\n",
    "pin of an earlier statement under the same name":
        "def f(meeting):\n    stmt = select(AgendaItem).where(AgendaItem.meeting_id == meeting)\n    first = stmt\n"
        "    stmt = select(AgendaItem)\n    return stmt.order_by(AgendaItem.item_number)\n",
    "full outer join":
        "def f():\n    return select(LeaseAgreement, Unit.number).join(Unit, and_(Unit.organization_id == "
        "LeaseAgreement.organization_id, Unit.id == LeaseAgreement.unit_id), full=True)"
        ".order_by(LeaseAgreement.id)\n",
    "pin only on one branch":
        "def f(meeting, narrow):\n    stmt = select(AgendaItem)\n    if narrow:\n"
        "        stmt = stmt.where(AgendaItem.meeting_id == meeting)\n    return stmt.order_by(AgendaItem.item_number)\n",
    "raw pin with <>": _raw(
        "SELECT a.id FROM agenda_item a WHERE a.organization_id = :org AND a.meeting_id <> :meeting "
        "ORDER BY a.item_number"),
    "raw pin next to OR": _raw(
        "SELECT a.id FROM agenda_item a WHERE a.organization_id = :org AND (a.meeting_id = :meeting OR a.id = :x) "
        "ORDER BY a.item_number"),
    "raw pin against a column": _raw(
        "SELECT a.id FROM agenda_item a JOIN owners_meeting m ON m.id = a.meeting_id "
        "WHERE a.organization_id = :org AND a.meeting_id = m.id ORDER BY a.item_number"),
    # 3. orderings that are not written as `.order_by(`
    "ordering in a window keyword":
        "def f():\n    return select(Unit.id, func.row_number().over(order_by=Unit.number)).select_from(Unit)\n",
    "ordering in a window keyword tuple":
        "def f():\n    return select(Unit.id, func.row_number().over(partition_by=Unit.property_id, "
        "order_by=(Unit.number, Unit.number))).select_from(Unit)\n",
    "ordering in an aggregate":
        "def f():\n    return select(func.array_agg(aggregate_order_by(Unit.number, Unit.number)))\n",
    "outer join, key of the optional side":
        "def f():\n    return select(Unit).outerjoin(LeaseAgreement, LeaseAgreement.unit_id == Unit.id)"
        ".order_by(LeaseAgreement.id)\n",
    "one-to-many join that selects the joined columns":
        "def f():\n    return select(Unit, LeaseAgreement.valid_from).join(LeaseAgreement, "
        "LeaseAgreement.unit_id == Unit.id).order_by(Unit.number, Unit.id)\n",
    "join without a condition":
        "def f():\n    return select(LeaseAgreement).join(Unit).order_by(Unit.number, Unit.id)\n",
    "raw comma join with the condition in WHERE": _raw(
        "SELECT l.id FROM lease_agreement l, unit u WHERE l.organization_id = :org AND u.id = l.unit_id "
        "ORDER BY u.number, u.id"),
    "raw outer join, key of the optional side": _raw(
        "SELECT u.id FROM unit u LEFT JOIN lease_agreement l ON l.unit_id = u.id WHERE u.organization_id = :org "
        "ORDER BY l.id"),
    "pin against a column of another table":
        "def f():\n    return select(AgendaItem).where(AgendaItem.meeting_id == OwnersMeeting.id)"
        ".order_by(AgendaItem.item_number)\n",
    "pin inside case in the filter":
        "def f(meeting):\n    return select(AgendaItem).where(case((AgendaItem.meeting_id == meeting, True), "
        "else_=False)).order_by(AgendaItem.item_number)\n",
    "pin next to |":
        "def f(meeting):\n    return select(AgendaItem).where((AgendaItem.meeting_id == meeting) | "
        "(AgendaItem.item_number > 3)).order_by(AgendaItem.item_number)\n",
    "pin in a subquery of the statement":
        "def f(meeting):\n    return select(AgendaItem).where(AgendaItem.id.in_(select(AgendaItem.id).where("
        "AgendaItem.meeting_id == meeting))).order_by(AgendaItem.item_number)\n",
    "filter_by in a statement with a join":
        "def f(meeting):\n    return select(AgendaItem).join(OwnersMeeting, OwnersMeeting.id == AgendaItem.meeting_id)"
        ".filter_by(meeting_id=meeting).order_by(AgendaItem.item_number)\n",
    "raw ORDER BY split over a +":
        "def f(session):\n    return session.execute(text('SELECT l.id FROM lease_agreement l ORDER ' + "
        "'BY l.valid_from LIMIT 1'))\n",
    "raw ORDER BY with a variable key":
        "def f(session, columns):\n    return session.execute(text('SELECT l.id FROM lease_agreement l ORDER BY ' + "
        "columns))\n",
    "raw ORDER BY split over adjacent literals":
        "def f(session):\n    return session.execute(text('SELECT l.id FROM lease_agreement l ORDER ' "
        "'BY l.valid_from'))\n",
    "raw ORDER BY split over a join()":
        "def f(session):\n    return session.execute(text(' '.join(['SELECT l.id FROM lease_agreement l ORDER', "
        "'BY l.valid_from'])))\n",
}

ACCEPTED = {
    "many-to-one join, key of the listed entity":
        "def f():\n    return select(LeaseAgreement).join(Unit, Unit.id == LeaseAgreement.unit_id)"
        ".order_by(Unit.number, LeaseAgreement.id)\n",
    "key of a joined table that the join cannot repeat":
        "def f():\n    return select(Unit).join(LeaseAgreement, LeaseAgreement.unit_id == Unit.id)"
        ".order_by(LeaseAgreement.id)\n",
    "selected columns of the joined table follow the listed row":
        "def f():\n    return select(LeaseAgreement, Unit.number).join(Unit, and_(Unit.organization_id == "
        "LeaseAgreement.organization_id, Unit.id == LeaseAgreement.unit_id)).order_by(Unit.number, LeaseAgreement.id)\n",
    "outer join, key of the listed entity":
        "def f():\n    return select(LeaseAgreement, Unit.number).outerjoin(Unit, and_(Unit.organization_id == "
        "LeaseAgreement.organization_id, Unit.id == LeaseAgreement.unit_id)).order_by(LeaseAgreement.id)\n",
    "pin in the filter of the same chain":
        "def f(meeting):\n    return select(AgendaItem).where(AgendaItem.organization_id == 1, "
        "AgendaItem.meeting_id == meeting).order_by(AgendaItem.item_number)\n",
    "pin in an and_ of the same chain":
        "def f(meeting):\n    return select(AgendaItem).where(and_(AgendaItem.meeting_id == meeting, "
        "AgendaItem.item_number > 0)).order_by(AgendaItem.item_number)\n",
    "pin in a filter_by of the same chain":
        "def f(meeting):\n    return select(AgendaItem).filter_by(meeting_id=meeting).order_by(AgendaItem.item_number)\n",
    "pin on a statement built in steps":
        "def f(meeting):\n    stmt = select(AgendaItem)\n    stmt = stmt.where(AgendaItem.meeting_id == meeting)\n"
        "    return stmt.order_by(AgendaItem.item_number)\n",
    "id of the paged entity parameter":
        "def f(model):\n    return select(model, func.lower(model.name)).order_by(func.lower(model.name), model.id)\n",
    "pin of the latest statement under a name that was used before":
        "def f(meeting):\n    stmt = select(AgendaItem)\n    first = stmt\n"
        "    stmt = select(AgendaItem).where(AgendaItem.meeting_id == meeting)\n"
        "    return stmt.order_by(AgendaItem.item_number)\n",
    "pin in a method that the chain starts from":
        "class R:\n    def _base(self):\n        return select(AgendaItem).where(AgendaItem.organization_id == 1)\n"
        "    def f(self, meeting):\n        return self._base().where(AgendaItem.meeting_id == meeting)"
        ".order_by(AgendaItem.item_number)\n",
    "window keyword that ends on the id":
        "def f():\n    return select(Unit.id, func.row_number().over(order_by=(Unit.number, Unit.id))).select_from(Unit)\n",
    "raw ORDER BY joined over a +":
        "def f(session):\n    return session.execute(text('SELECT l.id FROM lease_agreement l ORDER ' + "
        "'BY l.valid_from, l.id LIMIT 1'))\n",
    "raw join, key of the listed table": _raw(
        "SELECT l.id FROM lease_agreement l JOIN unit u ON u.id = l.unit_id WHERE l.organization_id = :org "
        "ORDER BY u.number, l.id"),
    "raw join that returns only columns of the sorted table": _raw(
        "SELECT u.number FROM lease_agreement l JOIN unit u ON u.id = l.unit_id WHERE l.organization_id = :org "
        "ORDER BY u.number, u.id LIMIT 1"),
    "raw pin": _raw(
        "SELECT a.id FROM agenda_item a WHERE a.organization_id = :org AND a.meeting_id = :meeting "
        "ORDER BY a.item_number"),
    "raw select alias of the id": _raw(
        "SELECT l.id AS key FROM lease_agreement l WHERE l.organization_id = :org ORDER BY l.valid_from, key"),
}


@pytest.mark.parametrize("source", FLAGGED.values(), ids=FLAGGED.keys())
def test_the_scan_flags_an_ordering_that_can_tie(source: str) -> None:
    found = _scan(source)
    assert len(found) == 1, found
    assert found[0].verdict, f"accepted: {found[0]}"


@pytest.mark.parametrize("source", ACCEPTED.values(), ids=ACCEPTED.keys())
def test_the_scan_accepts_an_ordering_that_cannot_tie(source: str) -> None:
    found = _scan(source)
    assert len(found) == 1, found
    assert found[0].verdict is None, found[0].verdict
