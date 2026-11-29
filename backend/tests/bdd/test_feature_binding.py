"""A feature file or scenario that no test module binds specifies nothing (#735).

pytest-bdd creates a test only for what a ``scenarios()`` or ``@scenario()`` call names, so a new
``.feature`` file, or a new scenario in a file bound with ``@scenario``, passes every gate while
nothing runs it. This module compares the files below ``features/`` with the scenarios the
``tests/bdd/test_*.py`` modules actually bound, read from the ``__scenario__`` that pytest-bdd puts on
every test it creates. It reads no call and no path spelling, and it does not depend on ``-k``, a
single-file run or a CI shard.
"""
import importlib
import types
from pathlib import Path

import pytest
from pytest_bdd.parser import FeatureParser

pytestmark = pytest.mark.no_db

BDD_DIR = Path(__file__).resolve().parent
FEATURES = BDD_DIR.parents[2] / "features"


def bdd_modules():
    """Import every test module below ``tests/bdd``. A full run has imported them already; no fixture runs."""
    return [importlib.import_module("tests.bdd." + ".".join(path.relative_to(BDD_DIR).with_suffix("").parts))
            for path in sorted(BDD_DIR.rglob("test_*.py"))]


def bound_scenarios(modules):
    """``(feature file, scenario name)`` of every test the ``scenarios()`` and ``@scenario()`` calls of the modules made."""
    return {(Path(attr.__scenario__.feature.filename).resolve(), attr.__scenario__.name)
            for module in modules
            for attr in vars(module).values()
            if hasattr(attr, "__scenario__")}


def unbound_scenarios(root, bound):
    """``<file>: <scenario>`` for every scenario in a ``.feature`` file below ``root`` that is not in ``bound``."""
    declared = {(path.resolve(), name)
                for path in root.rglob("*.feature")
                for name in FeatureParser(str(path.parent), path.name).parse().scenarios}
    return sorted(f"{path.relative_to(root.resolve().parent).as_posix()}: {name}" for path, name in declared - bound)


def test_every_feature_scenario_is_bound_by_a_test():
    unbound = unbound_scenarios(FEATURES, bound_scenarios(bdd_modules()))
    assert not unbound, (
        "Declared in features/ but bound by no test, so nothing runs it. Bind the file with scenarios() in a "
        "backend/tests/bdd/test_<name>.py module, or the scenario with @scenario():\n" + "\n".join(unbound))


def test_the_comparison_names_exactly_the_unbound_files_and_scenarios(tmp_path):
    features = tmp_path / "features"
    (features / "nested").mkdir(parents=True)
    for name, scenarios in {
        "bound.feature": ["Bound by scenarios()"],
        "partly.feature": ["Bound by @scenario()", "Left out of the @scenario() file"],
        "orphan.feature": ["Orphan"],
        "nested/orphan.feature": ["Nested orphan"],
    }.items():
        (features / name).write_text("Feature: Synthetic\n" + "".join(
            f"  Scenario: {scenario}\n    Given a step\n" for scenario in scenarios))
    binding = types.ModuleType("synthetic_binding")
    path = tmp_path / "test_synthetic_binding.py"
    exec(compile(
        "from pytest_bdd import scenario, scenarios\n"
        "scenarios('features/bound.feature')\n"
        "@scenario('features/partly.feature', 'Bound by @scenario()')\n"
        "def test_partly():\n"
        "    pass\n", str(path), "exec"), binding.__dict__)

    assert unbound_scenarios(features, bound_scenarios([binding])) == [
        "features/nested/orphan.feature: Nested orphan",
        "features/orphan.feature: Orphan",
        "features/partly.feature: Left out of the @scenario() file",
    ]
