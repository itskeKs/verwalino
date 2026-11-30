"""Nothing under app/ imports a package that only the dev extra installs (issue #459).

The image installs `uv sync --no-dev --extra ops`. CI's module-import check sees only imports at module
level; a dev-only package imported inside a function body fails at runtime in the image, where its
stderr is discarded. This test reads every import in app/, function bodies included.
"""

from __future__ import annotations

import ast
from importlib import metadata
from pathlib import Path
import re
import tomllib

import pytest

pytestmark = pytest.mark.no_db

BACKEND_ROOT = Path(__file__).resolve().parents[1]
APP_ROOT = BACKEND_ROOT / "app"


def _distribution(requirement: str) -> str:
    name = re.split(r"[\s\[<>=!~;]", requirement, maxsplit=1)[0]
    return re.sub(r"[-_.]+", "-", name).lower()


def _dev_only_modules() -> dict[str, str]:
    """Top-level module name -> distribution, for distributions that only the dev extra requires."""
    project = tomllib.loads((BACKEND_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    extras = project["optional-dependencies"]
    runtime = {_distribution(r) for r in project["dependencies"]}
    runtime.update(_distribution(r) for name, requirements in extras.items() if name != "dev" for r in requirements)
    dev_only = {_distribution(r) for r in extras["dev"]} - runtime
    modules = {}
    for module, distributions in metadata.packages_distributions().items():
        owners = {_distribution(d) for d in distributions}
        if owners <= dev_only:
            modules[module] = sorted(owners)[0]
    return modules


def _imports(tree: ast.AST) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend((node.lineno, alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.append((node.lineno, node.module))
    return found


def test_app_imports_nothing_that_only_the_dev_extra_installs() -> None:
    dev_only = _dev_only_modules()
    assert "pytest" in dev_only  # the distribution lookup works
    offenders: list[str] = []
    for path in sorted(APP_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        relative = path.relative_to(BACKEND_ROOT)
        for line, module in _imports(tree):
            top = module.split(".")[0]
            if top in dev_only:
                offenders.append(f"{relative}:{line} imports {module} (dev extra only: {dev_only[top]})")
    assert offenders == []
