"""Rendered foundation scenarios and isolated probes of the audit itself."""
from pathlib import Path

import pytest
from pytest_bdd import scenarios

from tests.bdd.steps.browser_design_audit import AUDIT, check_page, foundation_screen, foundation_viewport  # noqa: F401

scenarios(str(Path(__file__).resolve().parents[3] / "features/design/foundation.feature"))


@pytest.mark.browser
@pytest.mark.no_db
@pytest.mark.parametrize(("name", "markup"), [
    ("frame", '<header class="app-topbar">Bar</header>'),
    ("font", '<style>body {font-family: serif}</style>Text'),
    ("colour", '<style>p {color:#2156ca}</style><p>Text</p>'),
    ("radius", '<style>p {border-radius:8px}</style><p>Text</p>'),
    ("height", '<style>button {height:32px}</style><button>OK</button>'),
    ("dialog", '<div role="dialog">Title</div>'),
    ("apierror", '<p>ApiError: failure</p>'),
    ("native", '<textarea></textarea>'),
    ("overflow", '<main class="app-main" style="width:20px"><div style="width:200px">Text</div></main>'),
    ("tablefit", '<div style="width:20px"><table><tr><td>VeryLongWord</td></tr></table></div>'),
    ("touching", '<button>One</button><button>Two</button>'),
    ("textsize", '<style>p {font-size:12px}</style><p>Text</p>'),
    ("codes", '<span class="badge">MIET</span>'),
    ("decimals", '<p>5.00 €</p>'),
    ("footer", '<dialog open><footer><button>Cancel</button></footer></dialog>'),
])
def test_design_foundation_probe(page, name, markup):
    page.set_content("<!doctype html>" + markup)
    result = page.evaluate(AUDIT, [name])
    assert result["failures"] and all(item.startswith(name + " ") for item in result["failures"])
    page.set_content("""<!doctype html><style>
        body {margin:0; font:16px 'Source Sans 3'}
        dialog {position:fixed; top:8px; margin:0; border-top:3px solid #234535; border-radius:0}
        button {height:44px; width:44px; border-radius:0; font:inherit}
        </style><header class="app-topbar">Bar</header><nav class="app-desktop-nav">Links</nav>
        <dialog open><footer><button class="btn--primary dialog-close">OK</button></footer></dialog>""")
    assert page.evaluate(AUDIT, [name]) == {"failures": [], "debt": []}
