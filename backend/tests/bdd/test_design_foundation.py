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
    # Free text keeps a word of up to 30 characters whole, in a cell, a list row, a value: no exemption for a class or a column.
    ("words", '<main style="width:90px"><table style="width:100%;overflow-wrap:anywhere"><tr><td>Mietkautionskonto</td></tr></table></main>'),
    ("words", '<main style="width:90px"><ul><li style="overflow-wrap:anywhere">Instandhaltungsrücklage</li></ul></main>'),
    ("words", '<main style="width:90px"><dl><dd style="overflow-wrap:anywhere">Wohngebäudeversicherungsprämie</dd></dl></main>'),
    # A number column of a data table: right-aligned under a right-aligned header, and one line.
    ("amounts", '<main><table><thead><tr><th>Betrag</th></tr></thead><tbody><tr><td>850,00 €</td></tr></tbody></table></main>'),
    ("amounts", '<main><table><thead><tr><th>Betrag</th></tr></thead><tbody><tr><td style="text-align:right">850,00 €</td></tr></tbody></table></main>'),
    ("amounts", '<main style="width:90px"><table style="width:100%;overflow-wrap:anywhere"><thead><tr><th style="text-align:right">Betrag</th></tr></thead><tbody><tr><td style="text-align:right">-1.234.567,89 €</td></tr></tbody></table></main>'),
    # The old form, the direction as a word in brackets after the amount, fails in a data table and in a key/value table alike.
    ("amounts", '<main><table><thead><tr><th style="text-align:right">Saldo</th></tr></thead><tbody><tr><td style="text-align:right">-600,00 € (Guthaben)</td></tr></tbody></table></main>'),
    ("amounts", '<main><table><tbody><tr><th scope="row">Saldo</th><td>600,00 € (Rückstand)</td></tr></tbody></table></main>'),
    ("amounts", '<main><p><span class="amount">1.900,00 € (Offen)</span></p></main>'),
    # The click on a row's action lands on the action, not on a panel lying over it.
    ("reach", '<main><table><tbody><tr><td><button>Details</button></td></tr></tbody></table><section style="position:absolute;top:0;left:0;width:100%;height:100%;background:white">Umsatzakte</section></main>'),
    # An amount with a direction is the word and the unsigned amount, in a number column.
    ("direction", '<main><table><tbody><tr><td>-600,00 € (Guthaben)</td></tr></tbody></table></main>'),
    ("direction", '<main><table><tbody><tr><td>Guthaben -144,60 €</td></tr></tbody></table></main>'),
    ("direction", '<main><p>Zeitraumsaldo: Offen -1.900,00 €</p></main>'),
    ("direction", '<main><p><span class="amount">Rückstand</span> <span class="amount">-100,00 €</span></p></main>'),
    ("amounts", '<main><table><thead><tr><th style="text-align:right">Saldo</th></tr></thead><tbody><tr><td>Guthaben 144,60 €</td></tr></tbody></table></main>'),
    # The line under a heading's title is a line of its own, at a step of the scale from the title.
    ("headings", '<main><h2 style="font-size:20px">Erika Mustermann<span style="font-size:14px">Seestraße 88 / Einheit 1</span></h2></main>'),
    ("headings", '<main><h2 style="font-size:20px;display:grid;gap:3px">Erika Mustermann<span style="font-size:14px">Seestraße 88 / Einheit 1</span></h2></main>'),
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
    ("codes", '<p>[§/fachlich] Laufende Umlagen</p>'),
    ("codes", '<h2><span>Contact 606992d8-0b1f-4c1e-9d3a-5f1f0a7b2c3d</span></h2>'),
    # A real id where a name belongs: nothing but the id in a row link, or the software's word for the record and its id.
    ("codes", '<main><ul><li><a href="/"><span class="breakable-token">606992d8-0b1f-4c1e-9d3a-5f1f0a7b2c3d</span></a> · Vorbereitet</li></ul></main>'),
    ("codes", '<div class="ui-notice"><p>Der Beleg 606992d8-0b1f-4c1e-9d3a-5f1f0a7b2c3d wurde gespeichert.</p></div>'),
    ("decimals", '<p>5.00 €</p>'),
    ("rhythm", '<form style="display:grid"><input><input></form>'),
    ("rhythm", '<div class="actions" style="display:flex;gap:12px"><button>A</button><button>B</button></div>'),
    ("rhythm", '<form style="display:grid;gap:8px"><input><input><input style="margin-top:8px"></form>'),
    # A child margin that adds to the container's gap lands on the scale (16 + 8 = 24) and agrees, so only the margin gives it away.
    ("rhythm", '<main style="display:grid;gap:16px"><p style="margin-top:8px">A</p><p style="margin-top:8px">B</p><p style="margin-top:8px">C</p></main>'),
    ("rhythm", '<main style="display:flex;gap:8px"><button>A</button><button style="margin-left:8px">B</button></main>'),
    # Page roots, sections and header rows are layout containers too, not only forms, cards and action groups.
    ("rhythm", '<main><div style="display:grid;gap:24px"><p>Text</p><div class="actions" style="display:flex;gap:8px;margin-top:16px"><button>A</button></div></div></main>'),
    ("rhythm", '<main><section style="display:grid;gap:16px"><h2 style="margin:0 0 12px">Titel</h2><p>Text</p></section></main>'),
    ("rhythm", '<main><div style="display:grid;gap:24px"><h1 style="margin:0 0 20px">Titel</h1><p>Text</p></div></main>'),
    ("rhythm", '<main><div style="display:flex;gap:40px"><h2>Titel</h2><button>Aktion</button></div></main>'),
    ("rhythm", '<main><section><h2 style="margin:0 0 20px">Titel</h2><div style="height:20px">Text</div></section></main>'),
    ("rhythm", '<main><section><div style="height:20px">A</div><div style="height:20px">B</div></section></main>'),
    ("rhythm", '<div role="dialog" style="display:grid;gap:12px"><p>A</p><p>B</p></div>'),
    # A `display: contents` wrapper hands its children to the nearest box, where their distances and margins count.
    ("rhythm", '<main><div style="display:contents"><div style="height:20px">A</div><div style="height:20px">B</div></div></main>'),
    ("rhythm", '<main style="display:grid;gap:16px"><p>A</p><div style="display:contents"><p>B</p><p style="margin-top:8px">C</p></div></main>'),
    # An auto margin exempts the gap it sits on, not the other gaps of its row.
    ("rhythm", '<main><div style="display:flex"><button>A</button><button style="margin-left:auto">B</button><button style="margin-left:12px">C</button></div></main>'),
    # Only bullet lists in block flow are text lines; a list without bullets is a stack of rows.
    ("rhythm", '<main><ul style="list-style:none;margin:0;padding:0"><li>A</li><li>B</li></ul></main>'),
    ("rhythm", '<main><ol style="list-style:none;margin:0;padding:0"><li>A</li><li>B</li></ol></main>'),
    ("footer", '<dialog open><footer><button>Cancel</button></footer></dialog>'),
    ("footer", '<dialog open><div class="actions"><button>Cancel</button></div></dialog>'),
    # A card's content box is narrower than the card by its padding and its borders: a button that fills it beside one that does not.
    ("cardbuttons", '<main><div class="card" style="box-sizing:border-box;width:300px;padding:16px;border:1px solid"><button style="width:100%">Alle</button><button>Kurz</button></div></main>'),
    ("cardbuttons", '<main><div class="card" style="box-sizing:border-box;width:300px;padding:16px"><button style="width:100%;display:block">Alle</button><button style="width:120px">Kurz</button></div></main>'),
    # The buttons of a padded child of the card fill that child's content box, not the card's; a `button` of another class and an element with
    # `role=button` count as buttons.
    ("cardbuttons", '<main><div class="card" style="box-sizing:border-box;width:300px;padding:16px;border:1px solid"><div style="padding:20px"><button style="width:100%">Alle</button><button>Kurz</button></div></div></main>'),
    ("cardbuttons", '<main><div class="card" style="box-sizing:border-box;width:300px;padding:16px;border:1px solid"><button class="link-button" style="width:100%">Alle</button><button>Kurz</button></div></main>'),
    ("cardbuttons", '<main><div class="card" style="box-sizing:border-box;width:300px;padding:16px;border:1px solid"><div role="button" style="display:block">Alle</div><button>Kurz</button></div></main>'),
    ("amounts", '<main><table style="width:60px;table-layout:fixed"><tr><td style="overflow-wrap:anywhere">1.234,56 €</td></tr></table></main>'),
    ("amounts", '<main><table style="width:400px"><thead><tr><th>Name</th><th>Anteil</th></tr></thead><tbody><tr><td>Müller</td><td>1.234,56 €</td></tr></tbody></table></main>'),
    ("amounts", '<main><table style="width:400px"><thead><tr><th>Name</th><th style="text-align:left">Anteil</th></tr></thead><tbody><tr><td>Müller</td><td style="text-align:right">1.234,56 €</td></tr></tbody></table></main>'),
    # An amount with a direction is the word and the unsigned amount; a minus beside the word, or a direction cell at the start, fails.
    ("amounts", '<main><dl><div><dt>Zahlbetrag des Eigentümers (Guthaben)</dt><dd>-200,00 €</dd></div></dl></main>'),
    ("amounts", '<main><table style="width:400px"><thead><tr><th>Name</th><th>Σ Abrechnungsspitze</th></tr></thead><tbody><tr><td>Müller</td><td>Guthaben 144,60 €</td></tr></tbody></table></main>'),
    # A signed amount beside the words of a payment fails in a list item, a paragraph and a pair of term and value, not only in a cell.
    ("amounts", '<main><ul><li>Hausgeld, Rückzahlung vom 01.01.2026: -100,00 €</li></ul></main>'),
    ("amounts", '<main><p>Zahlung vom 01.01.2026: -100,00 €</p></main>'),
    ("amounts", '<main><dl><div><dt>Zahlung</dt><dd>-200,00 €</dd></div></dl></main>'),
    # A stacked cell of a choice shows no caption: the checkbox names itself.
    ("captions", '<style>td::before {content:"Auswahl"}</style><main><table><tbody><tr><td><label class="choice-cell" style="display:flex;min-height:44px"><input type="checkbox" aria-label="Januar auswählen"></label></td></tr></tbody></table></main>'),
    # A stacked cell with nothing in it shows no caption over nothing.
    ("captions", '<style>td::before {content:"Betrag (EUR) und Wertstellung"}</style><main><table><tbody><tr><td></td></tr></tbody></table></main>'),
    # A table that starts as a key/value table keeps to it: a row without a row header is a defect, not another kind of table.
    ("keyvalue", '<main><table><tbody><tr style="height:44px"><th scope="row">A</th><td>1</td></tr><tr style="height:44px"><td>B</td><td>2</td></tr></tbody></table></main>'),
    # The label columns of two key/value tables of a page start and end alike.
    ("keyvalue", '<main><table style="width:400px"><tbody><tr style="height:44px"><th scope="row" style="width:180px">A</th><td>1</td></tr></tbody></table>'
                 '<table style="width:400px"><tbody><tr style="height:44px"><th scope="row" style="width:120px">B</th><td>2</td></tr></tbody></table></main>'),
    ("keyvalue", '<main><table><tbody><tr style="height:44px"><th scope="row">A</th><td style="text-align:right">1</td></tr></tbody></table></main>'),
    ("lastrule", '<main><ul><li style="border-bottom:1px solid #999">A</li><li style="border-bottom:1px solid #999">B</li></ul></main>'),
    ("lastrule", '<main><ul><li style="border-top:1px solid #999;border-bottom:1px solid #999">A</li><li style="border-top:1px solid #999;border-bottom:1px solid #999">B</li></ul></main>'),
    ("cardinset", '<main><div class="card" style="padding:20px"><h2>A</h2></div><div class="card" style="padding:24px"><h2>B</h2></div></main>'),
    # A title that sits in a header row (beside its action) starts a section like a title that stands alone.
    ("cardinset", '<main><div class="card" style="padding:20px"><h2>A</h2></div><div class="card" style="padding:24px"><div class="header-row"><h2>B</h2><button>Aktion</button></div></div></main>'),
    ("linkline", '<main><p>Objekt <a href="/objekte" style="display:inline-flex;align-items:center;min-height:44px">öffnen</a> · Kreis</p></main>'),
    ("linkline", '<main><p>Siehe <a href="/objekte" style="display:inline-flex;align-items:center;min-height:44px">Objekte</a>, '
                 '<a href="/personen" style="display:inline-flex;align-items:center;min-height:44px">Personen</a></p></main>'),
    # Every row of a list is a grid of its own that sizes its columns from its own longest word: the second column starts at
    # a different x in each row, and under the header label of the first.
    ("columns", '<main><style>.r {display:grid;grid-template-columns:max-content max-content;gap:8px}</style>'
                '<div class="r"><span>Frist</span><span>Vorgang</span></div><div class="r"><span>Schwarzenberger</span><span>Zählerstand</span></div>'
                '<div class="r"><span>Kurz</span><span>Prüfen</span></div></main>'),
    # A date or a group of an IBAN that a narrow column takes apart.
    ("dates", '<main><table style="width:60px;table-layout:fixed"><tr><td style="overflow-wrap:anywhere">01.01.2024</td></tr></table></main>'),
    ("dates", '<main><table style="width:30px;table-layout:fixed"><tr><td style="padding:0;overflow-wrap:anywhere">DE89 3704 0044 0532 0130 00</td></tr></table></main>'),
    # The hidden heading row of a stacked table far down the page is positioned against the body: the document grows past the app shell.
    ("pagebox", '<div class="app-layout" style="height:100vh;overflow:hidden"><main class="app-main" style="height:100%;overflow:auto"><p style="height:3000px">A</p>'
                '<table><thead style="position:absolute;width:1px;height:1px;overflow:hidden"><tr><th>Name</th></tr></thead></table></main></div>'),
    # A text that runs out of its paragraph: the paragraph keeps its place, the page scrolls sideways.
    ("pagebox", '<div class="app-layout"><main class="app-main" style="width:200px;overflow:auto"><p>' + "W" * 95 + '</p></main></div>'),
    # A block that touches the next one in a card, a page root or a section, not only beside a form field or an action group.
    ("touching", '<main><div class="card"><p style="margin:0">Hinweis</p><div style="height:20px">Karte</div></div></main>'),
    ("touching", '<main><div><h2 style="margin:0">Titel</h2><p style="margin:4px 0 0">Text</p></div></main>'),
    ("touching", '<main><section><div style="height:20px">A</div><div style="height:20px">B</div></section></main>'),
    # A badge that touches the text or the badge beside it; the space that separates it from a word at body size is too narrow.
    ("touching", '<main><p><strong>Konto</strong><span class="badge">Beendet</span></p></main>'),
    ("touching", '<main><h1><span class="badge">Gebucht</span><span class="badge">Storniert</span></h1></main>'),
    ("touching", '<main><p><span class="badge">Beendet</span><strong>Konto</strong></p></main>'),
    ("touching", '<main><p style="font:10px monospace">Konto<span class="badge" style="margin-left:3px">Beendet</span></p></main>'),
    # A notice inside a notice is a box in a box.
    ("touching", '<main><div class="ui-notice">Warnung<div class="ui-notice">Export erstellt</div></div></main>'),
    # Every visible choice label, also outside forms and dialogs: 8 px between box and text, one x for every line, 44 px high.
    ("captions", '<main><label style="display:flex;align-items:center;gap:4px;min-height:44px"><input type="checkbox">Text</label></main>'),
    ("captions", '<main><label style="display:block;width:110px;min-height:44px;line-height:20px"><input type="checkbox" style="margin:0 8px 0 0;vertical-align:middle">Sehr langer Text der umbricht</label></main>'),
    ("captions", '<main><label style="display:flex;align-items:center;gap:8px"><input type="radio" style="margin:0">Kurz</label></main>'),
    ("captions", '<main><label class="choice-cell" style="display:flex"><input type="checkbox" aria-label="Januar auswählen"></label></main>'),
    # A search and choice group has one visible caption, not one for the search and another for the choice.
    ("captions", '<main><fieldset class="search-choice"><legend><label for="s">Mandat suchen</label></legend><input id="s" type="search">'
                 '<label for="c">Mandat</label><select id="c"></select></fieldset></main>'),
    ("captions", '<main><fieldset class="property-selector" style="border:0;margin:0;padding:0"><legend style="padding:0;margin:0 0 6px">Objekt</legend>'
                 '<label style="display:grid;gap:6px">Objekte durchsuchen<input type="search"></label></fieldset></main>'),
    ("captions", '<main><fieldset class="search-choice"><input type="search" aria-label="Mandat suchen"></fieldset></main>'),
    # A minus beside a direction word in a definition list without row wrappers.
    ("direction", '<main><dl><dt>Guthaben</dt><dd>-144,60 €</dd></dl></main>'),
    ("direction", '<main><dl><dt>Rückstand</dt><dd>Offene Forderung</dd><dd>-100,00 €</dd></dl></main>'),
    # A page inside the app shell has one `main`: the shell's.
    ("frame", '<style>body {margin:0}</style><div class="app-layout"><header class="app-topbar">Bar</header><nav class="app-desktop-nav">Links</nav>'
              '<main class="app-main"><main>Seite</main></main></div>'),
    # A row header that wraps beside a value column that is wide, and a value column that is too narrow to read.
    ("keyvalue", '<main><table style="width:900px;table-layout:fixed"><tbody><tr style="height:44px">'
                 '<th scope="row" style="width:140px">Nicht zugeordnete Originale mit unbekannter Herkunft</th><td>3</td></tr></tbody></table></main>'),
    ("keyvalue", '<main><table style="width:300px;table-layout:fixed;border-collapse:collapse"><tbody><tr style="height:44px">'
                 '<th scope="row" style="width:220px">Anzahl</th><td>3</td></tr></tbody></table></main>'),
    # A dot decimal of three places is no German grouping: a leading zero or four digits before the dot give it away.
    ("decimals", '<p>0.125 USD</p>'),
    ("decimals", '<p>1234.567 USD</p>'),
])
def test_design_foundation_probe(browser_world, name, markup):
    browser_world.run(probe(browser_world.page, name, markup))


async def probe(page, name, markup):
    if name in ("bounds", "cardbuttons"):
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
@pytest.mark.parametrize(("name", "markup"), [
    ("reach", '<main><table><tbody><tr><td><button>Details</button></td></tr></tbody></table><section>Umsatzakte</section></main>'),
    # Data tables read their amounts in a number column; a key/value table has no header row and no column.
    ("amounts", '<main><table style="width:100%"><thead><tr><th style="text-align:right">Betrag</th></tr></thead><tbody><tr><td style="text-align:right;white-space:nowrap">-1.234.567,89 €</td></tr></tbody></table></main>'),
    ("amounts", '<main><table><tbody><tr><th scope="row">Betrag</th><td>850,00 €</td></tr></tbody></table></main>'),
    ("headings", '<main><h2 style="font-size:20px;display:grid;gap:8px;margin:0">Erika Mustermann<span style="font-size:14px">Seestraße 88 / Einheit 1</span></h2></main>'),
    ("headings", '<main><h1 style="font-size:24px">Zahlung <span class="badge" style="font-size:14px">Entwurf</span></h1></main>'),
    # A direction is the word and the unsigned amount; a neutral amount keeps its sign.
    ("direction", '<main><table><tbody><tr><td>Guthaben 144,60 €</td><td>Rückstand 100,00 €</td><td>Offen 1.900,00 €</td><td>-50,00 €</td></tr></tbody></table><p>Zeitraumsaldo: Offen 1.900,00 €</p></main>'),
    ("amounts", '<main><table style="width:100%"><thead><tr><th style="text-align:right">Saldo</th></tr></thead><tbody><tr><td style="text-align:right;white-space:nowrap">Guthaben 144,60 €</td></tr></tbody></table></main>'),
    # A button that adds a row belongs to the fields of the dialog, not to its footer.
    ("footer", '<div role="dialog"><div class="actions"><button>Schlüssel hinzufügen</button></div><div class="dialog-footer actions"><button class="btn--primary">PDF erstellen</button></div></div>'),
    # An open dialog lies over the table behind it on purpose.
    ("reach", '<main><table><tbody><tr><td><button>Details</button></td></tr></tbody></table><div role="dialog" style="position:fixed;inset:0;background:white">Passwort ändern</div></main>'),
    # A name that wraps over several lines keeps the same gap under its last line.
    ("headings", '<main style="width:200px"><h2 style="font-size:20px;line-height:28px;display:grid;gap:8px;margin:0;overflow-wrap:anywhere">ErikaMustermannErikaMustermannErikaMustermann<span style="font-size:14px">Seestraße 88 / Einheit 1</span></h2></main>'),
    # A string of more than 30 characters may break inside, also between the parts of a hyphenated name (`BreakableText` marks it as `.breakable-token`); a word of
    # 30 characters and a line of ordinary words wrap between the words.
    ("words", '<main style="width:400px"><table style="width:60px;table-layout:fixed"><tr><td><span class="breakable-token" style="overflow-wrap:anywhere">Hohenlohe-Schillingsfürst-Wartenberg</span></td></tr></table></main>'),
    ("words", '<main style="width:90px"><ul><li style="overflow-wrap:anywhere">' + "W" * 40 + '</li></ul></main>'),
    ("words", '<main style="width:400px"><table style="width:100%"><tr><td>Wohngebäudeversicherungsprämie Mietkautionskonto Schwarzenberger</td></tr></table></main>'),
    # One `main` in the app shell, one line of label beside a wide value, and a direction named with the unsigned amount.
    ("frame", '<div class="app-layout"><header class="app-topbar">Bar</header><nav class="app-desktop-nav">Links</nav><main class="app-main">Seite</main></div>'),
    ("keyvalue", '<main><table style="width:900px"><tbody><tr style="height:44px"><th scope="row" style="width:420px;text-align:left">'
                 'Nicht zugeordnete Originale mit unbekannter Herkunft</th><td>3</td></tr></tbody></table></main>'),
    ("direction", '<main><dl><dt>Nachzahlung</dt><dd>2.730,00 €</dd><dt>Rücklagenkonto</dt><dd>-250,00 €</dd></dl></main>'),
    # A user's own text may hold an id: it is no id where a name belongs, in a link, a heading or a message.
    ("codes", '<main><ul><li><a href="/">Roof repair <span class="breakable-token">06f7ad64-2e4b-4a7e-9f3c-1d2b3a4c5e6f</span></a> · Vorbereitet</li></ul>'
              '<h2>Second WEG <span class="breakable-token">06f7ad64-2e4b-4a7e-9f3c-1d2b3a4c5e6f</span></h2>'
              '<div class="ui-notice">Datenbereich vorbereitet: <a href="/">Sonnenweg 06f7ad64-2e4b-4a7e-9f3c-1d2b3a4c5e6f – Teamfreigaben vorbereiten</a></div></main>'),
])
def test_data_checks_accept_the_layout(browser_world, name, markup):
    async def accepts():
        await browser_world.page.set_content("<!doctype html><style>body {margin:0; font:16px 'Source Sans 3'} h1, h2 {margin:0}</style>" + markup)
        assert (await browser_world.page.evaluate(AUDIT, [name]))["failures"] == []
    browser_world.run(accepts())


@pytest.mark.browser
@pytest.mark.parametrize("markup", [
    '<main><label style="display:grid;gap:6px">Name<input></label></main>',
    '<main style="display:grid;gap:8px"><p>A</p><p>B</p></main>',
    '<main style="display:grid;gap:24px"><p>A</p><section style="display:grid;gap:16px"><h2>Titel</h2><p>B</p></section></main>',
    '<main><div class="actions" style="display:flex;gap:8px"><button>A</button><button>B</button></div></main>',
    # Free space handed out by justify-content or an auto margin is not a gap.
    '<main><div style="display:flex;justify-content:space-between;gap:8px"><h2>Titel</h2><button>Aktion</button></div></main>',
    '<main><div style="display:flex;gap:8px"><h2>Titel</h2><button style="margin-left:auto">Aktion</button></div></main>',
    '<main><form style="display:grid;grid-template-columns:1fr 1fr;gap:16px"><label style="display:grid;gap:6px">A<input></label><label style="display:grid;gap:6px">B<input></label><label style="display:grid;gap:6px">C<input></label></form></main>',
    '<main><div style="display:flex;flex-wrap:wrap;gap:8px;width:200px"><button>One</button><button>Two</button><button>Three</button></div></main>',
    # The rendered legend of a fieldset sits outside its grid: its margin is the caption-to-field gap.
    '<main><fieldset style="display:grid;gap:16px;border:0;padding:0;margin:0"><legend style="margin-bottom:6px">Wahl</legend><input><input></fieldset></main>',
    # A grid item that spans rows is a neighbour of none of them.
    '<main><div style="display:grid;grid-template-columns:1fr 1fr;gap:16px"><p>A</p><p style="grid-column:2;grid-row:1 / span 2;height:140px">Tall</p><p>B</p></div></main>',
    '<main><div style="display:grid;grid-template-columns:1fr 1fr;gap:16px"><p>A</p><p style="grid-column:2;grid-row:1 / span 2;align-self:start">Short</p><p style="height:60px">B</p></div></main>',
    # A field that is narrower than its track (max-width, justify-self) leaves alignment slack, not a gap.
    '<main><form style="display:grid;grid-template-columns:1fr 1fr;gap:16px"><label style="display:grid;gap:6px;max-width:200px">A<input></label><label style="display:grid;gap:6px">B<input></label></form></main>',
    '<main><form style="display:grid;grid-template-columns:1fr 1fr;gap:16px"><label style="display:grid;gap:6px;justify-self:start">A<input style="width:120px"></label><label style="display:grid;gap:6px">B<input></label></form></main>',
    # An auto margin that pushes an item to the end of a column hands out free space.
    '<main><div style="display:flex;flex-direction:column;gap:8px;height:300px"><p>A</p><button style="margin-top:auto">B</button></div></main>',
    # A sticky bar keeps its place in the flow however far the page is scrolled.
    '<main><div style="display:grid;gap:16px"><p style="height:2000px">A</p><div style="position:sticky;bottom:0;height:44px">Bar</div></div></main><script>scrollTo(0, 600)</script>',
    # A placeholder with `visibility: hidden` still takes its place; `display: contents` wrappers pass their children on.
    '<main><div style="display:grid;gap:16px"><p>A</p><p style="visibility:hidden">Platzhalter</p><p>B</p></div></main>',
    '<main style="display:grid;gap:16px"><p>A</p><div style="display:contents"><p>B</p><p>C</p></div></main>',
    # Named exceptions: table internals, bullet lists in block flow and inline text flow.
    '<main><table><tr><td>A</td></tr><tr><td>B</td></tr></table><ul><li>A</li><li>B</li></ul><p><strong>A</strong> <em>B</em></p></main>',
])
def test_rhythm_accepts_the_scale(browser_world, markup):
    browser_world.run(accepts_rhythm(browser_world.page, markup))


async def accepts_rhythm(page, markup):
    await page.set_content("<!doctype html><style>body {margin:0} button, input {height:44px} p, h1, h2 {margin:0}</style>" + markup)
    assert (await page.evaluate(AUDIT, ["rhythm"]))["failures"] == []


@pytest.mark.browser
@pytest.mark.parametrize("markup", [
    # The header and the rows are subgrids of one grid: its columns are the same in all of them.
    '<main><style>.l {display:grid;grid-template-columns:max-content max-content;gap:8px} .l > div {display:grid;grid-column:1 / -1;grid-template-columns:subgrid}</style>'
    '<div class="l"><div><span>Frist</span><span>Vorgang</span></div><div><span>Schwarzenberger</span><span>Zählerstand</span></div><div><span>Kurz</span><span>Prüfen</span></div></div></main>',
    # Rows of different widths are no list; a cell that is pushed to the end of its track or centred has no start to compare.
    '<main><style>.r {display:grid;grid-template-columns:max-content max-content;gap:8px}</style>'
    '<div class="r"><span>Frist</span><span>Vorgang</span></div><div class="r" style="width:300px"><span>Schwarzenberger</span><span>Zählerstand</span></div>'
    '<div class="r" style="justify-items:end"><span>Kurz</span><span>Prüfen</span></div></main>',
    # One row has nothing to line up with.
    '<main><div style="display:grid;grid-template-columns:max-content max-content;gap:8px"><span>Schwarzenberger</span><span>Zählerstand</span></div></main>',
])
def test_columns_accept_the_tracks_of_one_list(browser_world, markup):
    browser_world.run(accepts_columns(browser_world.page, markup))


async def accepts_columns(page, markup):
    await page.set_content("<!doctype html><style>body {margin:0}</style>" + markup)
    assert (await page.evaluate(AUDIT, ["columns"]))["failures"] == []


@pytest.mark.browser
@pytest.mark.parametrize("width", ["5rem", "60px"])
def test_words_flag_a_width_cap_that_breaks_an_ordinary_word(browser_world, width):
    """No class exempts a name from the rule: `.cell-name`, the former cap of the shared table, is a defect like any other."""
    markup = (f'<!doctype html><main><style>.cell-name {{display:inline-block; max-width:{width}; overflow-wrap:anywhere}}</style>'
              '<table><tr><td><span class="cell-name">Schwarzenberger</span></td></tr></table></main>')

    async def run():
        page = browser_world.page
        await page.set_content(markup)
        assert (await page.evaluate(AUDIT, ["words"]))["failures"]
    browser_world.run(run())


@pytest.mark.browser
@pytest.mark.parametrize(("name", "markup"), [
    # Every button of a card fills its row, or none does.
    ("cardbuttons", '<main><div class="card" style="box-sizing:border-box;width:300px;padding:16px;border:1px solid"><button style="width:100%">Alle</button><button style="width:100%">Beide</button></div></main>'),
    ("cardbuttons", '<main><div class="card" style="box-sizing:border-box;width:300px;padding:16px;border:1px solid"><button>Eins</button><button>Zwei</button></div></main>'),
    # A column of amounts: one line each, right-aligned with its heading; a table of facts keeps its values at the start.
    ("amounts", '<main><table style="width:400px"><thead><tr><th>Name</th><th style="text-align:right">Anteil</th></tr></thead><tbody><tr><td>Müller</td><td style="text-align:right;white-space:nowrap">1.234,56 €</td></tr></tbody></table></main>'),
    ("amounts", '<main><table style="width:400px"><tbody><tr><th scope="row">Betrag</th><td>1.234,56 €</td></tr></tbody></table></main>'),
    ("amounts", '<main><dl><div><dt>Zahlbetrag des Eigentümers</dt><dd>Guthaben 200,00 €</dd></div></dl></main>'),
    ("amounts", '<main><table style="width:400px"><thead><tr><th>Name</th><th style="text-align:right">Σ Abrechnungsspitze</th></tr></thead><tbody><tr><td>Müller</td><td style="text-align:right;white-space:nowrap">Nachzahlung 2.730,00 €</td></tr></tbody></table></main>'),
    ("amounts", '<main><dl><div><dt>Rücklagenkonto</dt><dd>-250,00 €</dd></div></dl></main>'),
    ("amounts", '<main><table style="width:400px"><thead><tr><th>Beschluss</th></tr></thead><tbody><tr><td>Dachreparatur bis 5.000,00 € beschlossen</td></tr></tbody></table></main>'),
    ("captions", '<main><table><tbody><tr><td><label class="choice-cell" style="display:flex;min-height:44px"><input type="checkbox" aria-label="Januar auswählen"></label></td></tr></tbody></table></main>'),
    # Two dates wrap between them, an IBAN between its groups; a hidden heading row inside a positioned box leaves the document as tall as the shell.
    ("dates", '<main><table style="width:100px;table-layout:fixed"><tr><td style="padding:0">01.01.2024 bis 31.12.2026</td></tr></table></main>'),
    ("dates", '<main><table style="width:100px;table-layout:fixed"><tr><td style="padding:0">DE89 3704 0044 0532 0130 00</td></tr></table></main>'),
    ("pagebox", '<div class="app-layout" style="height:100vh;overflow:hidden"><main class="app-main" style="height:100%;overflow:auto"><p style="height:3000px">A</p>'
                '<div style="position:relative"><table><thead style="position:absolute;width:1px;height:1px;overflow:hidden"><tr><th>Name</th></tr></thead></table></div></main></div>'),
    # The buttons of a padded child all fill it; a part of a field is no button of the card.
    ("cardbuttons", '<main><div class="card" style="box-sizing:border-box;width:300px;padding:16px;border:1px solid"><div style="padding:20px"><button style="width:100%">Alle</button><button style="width:100%">Beide</button></div></div></main>'),
    ("cardbuttons", '<main><div class="card" style="box-sizing:border-box;width:300px;padding:16px;border:1px solid"><div class="actions"><button style="width:100%">Alle</button></div><button class="ui-date-nav">Zurück</button></div></main>'),
    # The words of a payment beside an unsigned amount, a sum that runs in both directions with its sign, a word that is no direction
    # („Zahlungen“) and a sentence that wraps its amount.
    ("amounts", '<main><ul><li>Hausgeld, Rückzahlung vom 01.01.2026: 100,00 €</li></ul></main>'),
    ("amounts", '<main><dl><div><dt>Σ Abrechnungsspitze</dt><dd>-300,00 €</dd></div></dl></main>'),
    ("amounts", '<main><p>Zahlungen des Jahres: -100,00 €</p></main>'),
    ("amounts", '<main><p style="width:60px">Dachreparatur bis 5.000,00 € beschlossen</p></main>'),
    # A stacked cell with content keeps its caption; one that holds nothing and is not shown has none to show.
    ("captions", '<style>td::before {content:"Betrag"}</style><main><table><tbody><tr><td>Entwurf</td></tr></tbody></table></main>'),
    ("captions", '<style>td::before {content:"Betrag"} td:empty {display:none}</style><main><table><tbody><tr><td></td><td>Entwurf</td></tr></tbody></table></main>'),
    # Blocks of a card or a section a step of the scale apart, and a sticky notice or bar measured where the flow puts it.
    ("touching", '<main><div class="card" style="display:grid;gap:6px"><p style="margin:0">A</p><p style="margin:0">B</p></div>'
                 '<section style="display:grid;gap:16px;margin-top:24px"><p style="margin:0">C</p><p style="margin:0">D</p></section></main>'),
    ("touching", '<main><div class="card"><form><p style="height:100px;margin:0">A</p><div data-sticky style="position:sticky;top:0;height:40px;margin-top:16px">Gespeichert</div>'
                 '<p style="margin:16px 0 0;height:2000px">B</p></form></div></main><script>scrollTo(0, 150)</script>'),
    ("touching", '<main><form><p style="height:2000px;margin:0">A</p><div data-sticky style="position:sticky;bottom:0;height:44px;margin-top:16px">Bar</div></form></main>'),
    # A badge a step away from the text or the badge beside it, and one on its own line.
    ("touching", '<main><p style="font-size:24px">Zahlung <span class="badge">Gebucht</span> <span class="badge">Storniert</span></p></main>'),
    ("touching", '<main><div style="display:flex;gap:8px"><strong>Konto</strong><span class="badge">Beendet</span></div></main>'),
    ("touching", '<main><p><strong>Konto</strong><br><span class="badge">Beendet</span></p></main>'),
    ("touching", '<main><div style="display:grid;gap:16px"><div class="ui-notice">A</div><div class="ui-notice">B</div></div></main>'),
    # A choice label of any place, a long caption beside its box, and a search group with its one caption.
    ("captions", '<main><label style="display:flex;align-items:center;gap:8px;min-height:44px;width:150px"><input type="checkbox" style="margin:0;flex:none">'
                 '<span>Sehr langer Text der umbricht</span></label></main>'),
    ("captions", '<main><fieldset class="search-choice" style="border:0;margin:0;padding:0"><legend style="padding:0;margin:0 0 6px">Mandat</legend>'
                 '<input type="search" aria-label="Mandat suchen" style="display:block"><select aria-label="Mandat"></select></fieldset></main>'),
    ("captions", '<main><fieldset class="property-selector" style="border:0;margin:0;padding:0"><legend style="padding:0;margin:0 0 6px">Objekt</legend>'
                 '<input type="search" aria-label="Objekte durchsuchen" style="display:block"></fieldset>'
                 '<label style="display:flex;align-items:center;gap:8px;min-height:44px"><input type="checkbox" style="margin:0">Archivierte anzeigen</label></main>'),
    # A paragraph of links and separators is no sentence: its links keep their 44 px boxes.
    ("linkline", '<main><p><a href="/objekte" style="display:inline-flex;align-items:center;min-height:44px">Objekte</a>, '
                 '<a href="/personen" style="display:inline-flex;align-items:center;min-height:44px">Personen</a> · '
                 '<a href="/mandate" style="display:inline-flex;align-items:center;min-height:44px">Mandate</a></p></main>'),
    ("decimals", '<p>1.234 USD, 1.234.567 USD und 0,125 USD</p>'),
])
def test_design_checks_accept_the_rule(browser_world, name, markup):
    browser_world.run(accepts(browser_world.page, name, markup))


async def accepts(page, name, markup):
    await page.set_viewport_size({"width": 360, "height": 800})
    await page.set_content("<!doctype html><style>body {margin:0}</style>" + markup)
    assert (await page.evaluate(AUDIT, [name]))["failures"] == []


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


@pytest.mark.browser
def test_a_disclosure_that_opening_renders_is_opened_too(browser_world):
    browser_world.run(check_lazy_disclosure(browser_world.page))


async def check_lazy_disclosure(page):
    # The inner disclosure does not exist before its parent is opened, so one look at the page does not find it.
    await page.set_content("""<main><details><summary onclick="this.parentElement.querySelector('div').innerHTML =
          '&lt;details&gt;&lt;summary&gt;Unbekannt&lt;/summary&gt;&lt;/details&gt;'">Mahneinstellungen</summary><div></div></details></main>""")
    errors = await opened_checks(page, "/objekte/:propertyId", "radius")
    assert "unclassified control 'Unbekannt'" in errors, errors
    assert await page.locator("details[open]").count() == 0


# A `display: contents` element has no box of its own: the long token of `BreakableText`, a wrapper that hands its children to a grid. What
# it holds is drawn in the box around it, so the audit reads its text, measures its lines and sees its children where the layout puts them.
BREAKABLE_TEXT = Path(__file__).resolve().parents[3] / "frontend/src/components/ui/BreakableText.css"
TOKEN = '<span class="breakable-token">kollegin-' + "x" * 40 + "@example.invalid</span>"
WRAPPER = '<div style="display:contents">'
ROW = '<div class="row">' + WRAPPER


@pytest.mark.browser
@pytest.mark.parametrize(("name", "width", "markup", "fails"), [
    # A choice whose text runs on behind a long token starts every line at one x; a field keeps 6 px under the last line of its caption.
    ("captions", 1280, '<label style="display:flex;align-items:center;gap:8px;width:240px;min-height:44px"><input type="checkbox" style="margin:0;flex:none">'
                       "<span>Deaktivierung von " + TOKEN + " verliert sofort den Zugang zu allen Objekten</span></label>", False),
    ("captions", 1280, '<label style="display:grid;gap:6px;width:240px">Abrechnung ' + TOKEN + "<input></label>", False),
    ("captions", 1280, '<label style="display:grid;gap:4px;width:240px">' + TOKEN + "<input></label>", True),
    ("keyvalue", 1280, '<table style="width:900px;table-layout:fixed"><tr style="height:44px"><th scope="row" style="width:140px">' + TOKEN + "</th><td>3</td></tr></table>", True),
    ("keyvalue", 1280, '<table style="width:900px;table-layout:fixed"><tr style="height:44px"><th scope="row" style="width:420px">' + TOKEN + "</th><td>3</td></tr></table>", False),
    ("linkline", 1280, "<p>" + TOKEN + ' <a href="/objekte" style="display:inline-flex;align-items:center;min-height:44px">öffnen</a></p>', True),
    ("touching", 1280, "<p>" + TOKEN + '<span class="badge">Beendet</span></p>', True),
    ("codes", 1280, '<p><span class="breakable-token">SEHR_LANGER_UNUEBERSETZTER_ZUSTANDSCODE</span></p>', True),
    ("textsize", 1280, '<p>Text <span style="display:contents;font-size:12px">Hinweis</span></p>', True),
    ("ownControls", 1280, '<div style="display:grid"><span class="breakable-token">Vertrag</span><span class="ui-file-field">Datei</span></div>', True),
    # The children of a wrapper are the neighbours, cells, rows and blocks of the box around it.
    ("touching", 1280, '<div class="card">' + WRAPPER + '<div style="height:20px">A</div><div style="height:20px">B</div></div></div>', True),
    ("columns", 1280, "<style>.row {display:grid;grid-template-columns:max-content max-content;gap:8px}</style>"
                      + ROW + "<span>Frist</span><span>Vorgang</span></div></div>" + ROW + "<span>Schwarzenberger</span><span>Prüfen</span></div></div>", True),
    ("headings", 1280, '<h2 style="font-size:20px">Erika' + WRAPPER + '<span style="font-size:14px">Seestraße 1</span></div></h2>', True),
    ("lastrule", 1280, "<ul>" + WRAPPER + '<li style="border-bottom:1px solid">A</li></div></ul>', True),
    ("overflow", 1280, '<div class="card grid" style="display:grid;width:100px">' + WRAPPER + '<div style="width:300px">A</div></div></div>', True),
    ("cardinset", 1280, '<div class="card" style="padding:20px"><h2>A</h2></div><div class="card" style="padding:24px">' + WRAPPER + "<h2>B</h2></div></div>", True),
    ("stretch", 360, '<div class="header-row">' + WRAPPER + "<button>A</button></div></div>", True),
    ("words", 1280, '<div style="width:200px">' + WRAPPER + '<button class="btn btn--data" style="width:40px;overflow-wrap:anywhere">Ergebnis</button></div></div>', True),
    # A wrapper is no parent of the layout: it holds no button group, has no width to overflow, and clips and scrolls nothing.
    ("groups", 1280, '<div class="actions">' + WRAPPER + "<button>A</button><button>B</button></div></div>", False),
    ("stretch", 360, '<div class="actions" style="display:flex">' + WRAPPER + '<button style="flex:1">A</button></div></div>', False),
    ("tablefit", 1280, '<div style="display:contents;overflow:auto"><table><tr><td>A</td></tr></table></div>', False),
    ("bounds", 360, '<div style="display:contents;overflow:hidden"><button>Edit</button></div>', False),
    ("touching", 1280, '<div style="display:contents;overflow:auto"><a href="/">Link</a></div><button>Next</button>', True),
])
def test_boxless_content_is_read_where_it_is_drawn(browser_world, name, width, markup, fails):
    browser_world.run(check_sample(browser_world.page, name, width, markup, fails))


async def check_sample(page, name, width, markup, fails):
    await page.set_viewport_size({"width": width, "height": 800})
    await page.set_content(f"<!doctype html><style>body {{margin:0; font:16px/20px monospace}} {BREAKABLE_TEXT.read_text()}</style><main>{markup}</main>")
    failures = (await page.evaluate(AUDIT, [name]))["failures"]
    assert bool(failures) is fails and all(item.startswith(name + " ") for item in failures), failures


# Two settled layouts that the measurements would take for defects: a long value of a select is read in full and its field grows with
# every line, and a dialog keeps 8 px under its title and 16 px above its footer (DESIGN.md).
SELECT = ('<button class="ui-select-trigger" style="display:flex;align-items:center;width:160px;min-height:44px;box-sizing:border-box;'
          'padding:0 12px;border:1px solid;font:inherit"><span class="ui-select-value" style="min-width:0;margin-block:6px;line-height:1.35;'
          'text-align:left;overflow-wrap:anywhere">')
DIALOG = ('<div class="dialog-content" role="dialog" style="display:flex;flex-direction:column"><div>Titel</div><div style="margin-top:8px">Text</div>'
          '<div class="dialog-footer actions" style="margin-top:{}px"><button>OK</button></div></div>')


@pytest.mark.browser
@pytest.mark.parametrize(("name", "width", "markup", "fails"), [
    ("height", 360, SELECT + "Gebuehren Nebenkosten</span></button>", False),
    ("height", 360, SELECT + "Gebuehren Nebenkosten Verwaltung</span></button>", False),
    ("height", 360, SELECT.replace("min-height:44px", "height:57px") + "Kurz</span></button>", True),
    ("height", 1280, SELECT + "Gebuehren Nebenkosten</span></button>", False),
    ("words", 360, SELECT + "modell-" + "x" * 40 + "</span></button>", False),
    ("words", 360, SELECT.replace("overflow-wrap:anywhere", "word-break:break-all") + "Gebuehren Nebenkosten</span></button>", True),
    ("rhythm", 360, DIALOG.format(16), False),
    ("rhythm", 360, DIALOG.format(8), True),
])
def test_settled_layouts_are_measured_by_their_own_rule(browser_world, name, width, markup, fails):
    browser_world.run(check_sample(browser_world.page, name, width, markup, fails))
