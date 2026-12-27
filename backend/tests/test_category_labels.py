"""Every cost category label a person reads is spelled with umlauts (``CostCategory.display_label``).

The seeded rows keep their old spelling („Gebaeudeversicherung“), so a service that hands ``category.label`` on prints it. This reads
the sources of ``app/`` for a cost category's ``label``; a file that reads the stored one on purpose is named with its reason.
"""

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_db

APP = Path(__file__).resolve().parents[1] / "app"

STORED_LABEL_READERS = {
    "repositories/cost_entry_repo.py": "selects the column; report_service spells it with category_display_label",
    "repositories/datev_export_repo.py": "selects the column; datev_export spells it with category_display_label",
    "declarations/openai_provider.py": "lists the categories for the model, not for a person",
    "workers/intake_extraction.py": "hands the categories to the model, not to a person",
    "workers/invoice_extraction.py": "hands the categories to the model, not to a person",
}


def _names_categories(node: ast.AST) -> bool:
    return any("categor" in part.lower() for part in (
        child.id if isinstance(child, ast.Name) else child.attr
        for child in ast.walk(node) if isinstance(child, (ast.Name, ast.Attribute))))


def stored_label_reads(source: str) -> list[int]:
    """Lines that read ``.label`` of a cost category: of a name that says so, or of an item of a list of categories.

    The argument of ``category_display_label`` is the one reading that spells it.
    """
    tree = ast.parse(source)
    spelled = {id(argument) for node in ast.walk(tree) if isinstance(node, ast.Call)
               and getattr(node.func, "id", getattr(node.func, "attr", "")) == "category_display_label" for argument in node.args}

    def labels(scope: ast.AST, of):
        return {node.lineno for node in ast.walk(scope) if isinstance(node, ast.Attribute) and node.attr == "label"
                and id(node) not in spelled
                and of(node.value.id if isinstance(node.value, ast.Name) else getattr(node.value, "attr", ""))}

    lines = labels(tree, lambda name: "categor" in name.lower() or name == "cat")
    for node in ast.walk(tree):
        loops = node.generators if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)) else (
            [node] if isinstance(node, (ast.For, ast.AsyncFor)) else [])
        for loop in loops:
            if isinstance(loop.target, ast.Name) and _names_categories(loop.iter):
                lines |= labels(node, lambda name: name == loop.target.id)
    return sorted(lines)


def _sources():
    return {path.relative_to(APP).as_posix(): path.read_text(encoding="utf-8")
            for path in sorted(APP.rglob("*.py")) if "models" not in path.parts}


def test_no_service_hands_on_a_stored_category_label():
    assert [f"{name}:{line}" for name, source in _sources().items() if name not in STORED_LABEL_READERS
            for line in stored_label_reads(source)] == []


def test_every_named_reader_still_reads_the_stored_label():
    sources = _sources()
    assert [name for name in STORED_LABEL_READERS if not stored_label_reads(sources.get(name, ""))] == []


@pytest.mark.parametrize("source", [
    "position(label=category.label)",
    "rows = {'label': entry.category.label}",
    "f'„{cat.label}“'",
    "select(CostCategory.label)",
    "names = [item.label for item in await repo.list_categories()]",
    "for row in categories:\n    refuse(row.label)",
])
def test_a_stored_label_is_found(source):
    assert len(stored_label_reads(source)) == 1


@pytest.mark.parametrize("source", [
    "position(label=category.display_label)",
    "position(label=line.label)",
    "rows = [category_display_label(r.label) for r in categories]",
    "names = [account.label for account in accounts]",
])
def test_other_labels_pass(source):
    assert stored_label_reads(source) == []
