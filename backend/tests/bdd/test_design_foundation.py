"""Rendered foundation scenarios and isolated probes of the audit itself."""
from pathlib import Path

import pytest
from pytest_bdd import scenarios

from tests.bdd.steps.browser_design_audit import AUDIT, opened_checks

scenarios(str(Path(__file__).resolve().parents[3] / "features/design/foundation.feature"))


@pytest.mark.browser
@pytest.mark.parametrize(("name", "markup"), [
    ("frame", '<header class="app-topbar">Bar</header>'),
    ("font", '<style>body {font-family: serif}</style>Text'),
    ("colour", '<style>p {color:#2156ca}</style><p>Text</p>'),
    ("radius", '<style>p {border-radius:8px}</style><p>Text</p>'),
    ("loaded", '<main class="app-main">Nicht gefunden</main>'),
    ("loaded", '<main class="app-main"><a href="/">Zurück</a></main>'),
    ("groups", '<main><button>One</button><button>Two</button></main>'),
    ("stretch", '<main><style>button {width:980px}</style><button>Ändern</button></main>'),
    ("stretch", '<main><style>button {height:90px}</style><button>Ändern</button></main>'),
    ("fits", '<main><button style="width:25px;white-space:nowrap">Long label</button></main>'),
    ("equal", '<main style="display:flex;align-items:start"><button>One</button><button style="height:60px">Two</button></main>'),
    ("height", '<main><style>button {height:32px}</style><button>OK</button></main>'),
    ("dialog", '<div role="dialog">Title</div>'),
    ("apierror", '<p>ApiError: failure</p>'),
    ("native", '<textarea></textarea>'),
    ("overflow", '<main class="app-main" style="width:20px"><div style="width:200px">Text</div></main>'),
    ("tablefit", '<div style="width:20px"><table><tr><td>VeryLongWord</td></tr></table></div>'),
    ("words", '<main style="overflow-wrap:anywhere"><button style="width:28px;overflow-wrap:inherit">Details</button></main>'),
    ("words", '<span class="badge" style="display:block;width:24px;overflow-wrap:anywhere">Entwurf</span>'),
    ("words", '<table style="width:24px;table-layout:fixed"><th style="overflow-wrap:anywhere">Ergebnis</th></table>'),
    ("captions", '<label style="display:grid;gap:4px">Comment<textarea></textarea></label>'),
    ("captions", '<fieldset><label style="display:grid"><input type="checkbox">Interest</label></fieldset>'),
    ("bounds", '<main style="width:100px;overflow:auto"><div style="padding-left:120px"><button>Edit</button></div></main>'),
    ("bounds", '<main><button style="width:757px">Staffelmiete anlegen</button></main>'),
    ("touching", '<main><div><input></div><div><a class="btn">Apply</a></div></main>'),
    ("touching", '<main><button>One</button><button>Two</button></main>'),
    ("touching", '<form><p style="margin:0">Note</p><label style="display:grid">Name<input></label></form>'),
    ("touching", '<fieldset><label style="display:grid">Name<input></label><div class="actions">Next</div></fieldset>'),
    ("touching", '<main><a href="/">Link</a><button>Next</button></main>'),
    ("textsize", '<p style="font-size:12px">Hint</p>'),
    ("textsize", '<style>p {font-size:12px}</style><p>Text</p>'),
    ("codes", '<span class="badge">MIET</span>'),
    ("decimals", '<p>5.00 €</p>'),
    ("rhythm", '<form style="display:grid"><input><input></form>'),
    ("rhythm", '<div class="actions" style="display:flex;gap:12px"><button>A</button><button>B</button></div>'),
    ("rhythm", '<form style="display:grid;gap:8px"><input><input><input style="margin-top:8px"></form>'),
    ("footer", '<dialog open><footer><button>Cancel</button></footer></dialog>'),
])
def test_design_foundation_probe(browser_world, name, markup):
    browser_world.run(probe(browser_world.page, name, markup))


async def probe(page, name, markup):
    if name == "bounds":
        await page.set_viewport_size({"width": 360, "height": 800})
    await page.set_content("<!doctype html>" + markup)
    result = await page.evaluate(AUDIT, [name])
    assert result["failures"] and all(item.startswith(name + " ") for item in result["failures"])
    await page.set_content("""<!doctype html><style>
        body {margin:0; font:16px 'Source Sans 3'}
        dialog {position:fixed; top:8px; margin:0; border-top:3px solid #234535; border-radius:0}
        button {height:44px; width:44px; border-radius:0; font:inherit}
        .theme-mini {color:#2156ca; border-radius:6px; font-size:8px}
        </style><div class="theme-option"><div class="theme-mini" aria-hidden="true">Preview</div></div>
        <header class="app-topbar">Bar</header><nav class="app-desktop-nav">Links</nav>
        <main class="app-main"><div class="actions" style="display:flex;gap:8px">
          <button style="width:fit-content">First</button><button style="width:fit-content">Second</button>
        </div></main>
        <dialog open><footer><button class="btn--primary dialog-close">OK</button></footer></dialog>""")
    assert await page.evaluate(AUDIT, [name]) == {"failures": [], "debt": []}


@pytest.mark.browser
def test_unclassified_form_opener_fails_closed(browser_world):
    browser_world.run(check_openers(browser_world.page))


async def check_openers(page):
    await page.set_content("""
        <form><button>Speichern</button></form>
        <details><summary>Mahneinstellungen</summary><p style="font-size:12px">Small disclosure</p></details>
        <details><summary>Neue Einstellungen</summary></details>
        <a class="btn" href="/">Neuer Link</a>
        <div role="button">Neue Aktion</div>
        <button onclick="this.remove()">Neues Formular</button>
        <button aria-label="Zähler anlegen" onclick="document.querySelector('form').innerHTML =
          '&lt;p style=font-size:12px&gt;Small hint&lt;/p&gt;'">Open</button>
    """)
    errors = await opened_checks(page, "/objekte/:propertyId", "textsize")
    for name in ("Neues Formular", "Neue Einstellungen", "Neuer Link", "Neue Aktion"):
        assert f"unclassified control {name!r}" in errors
    assert await page.locator("details[open]").count() == 0
    assert any("Mahneinstellungen" in error and "textsize" in error for error in errors)
    assert any("Zähler anlegen" in error and "textsize" in error for error in errors)
    assert await page.get_by_text("Neues Formular").count() == 1


@pytest.mark.no_db
def test_parameterized_route_coverage():
    from tests.bdd.steps.browser_design_audit import EXEMPT, FAMILIES, foundation_routes

    covered = [path for paths in FAMILIES.values() for path in paths] + list(EXEMPT)
    assert len(covered) == len(set(covered))
    assert set(covered) == {path for path in foundation_routes() if ":" in path}
