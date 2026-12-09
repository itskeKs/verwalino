"""Smoke tests for the PDF rendering infrastructure.

These tests verify:
  1. The WeasyPrint renderer produces valid PDF bytes from sample HTML.
  2. The Protocol / swappable abstraction works.
  3. The output starts with the PDF magic bytes (%PDF).

No database or backend server needed -- pure unit tests.
"""

from pathlib import Path
from datetime import date
from decimal import Decimal
from io import BytesIO
from uuid import UUID

import pdfplumber
import pytest

from app.core.pdf import (
    PdfRenderer,
    WeasyPrintRenderer,
    render_pdf,
    get_renderer,
    set_renderer,
)


TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "app" / "templates"

AUTHOR_MARKERS = ("ADR-", "SDD", "[§", "[section", "Ausbaustufe", " section ",
                  "abzustimmen", "vorlaeufig", "provisorisch", "MVP")


def recipient_documents():
    """Synthetic 2026 examples with stored amounts, never a production database."""
    from app.models.dunning_notice import DunningNotice
    from app.models.economic_plan import EconomicPlan
    from app.models.economic_plan_line import EconomicPlanLine
    from app.models.owners_meeting import OwnersMeeting
    from app.models.resolution_register_entry import ResolutionRegisterEntry
    from app.models.settlement_line import SettlementLine
    from app.models.settlement_run import SettlementRun
    from app.services.dunning_pdf import build_dunning_html, DunningDisplayNames
    from app.services.meeting_pdf import (
        build_invitation_html, build_niederschrift_html, build_register_html, MeetingDisplayNames,
    )
    from app.services.vermoegensbericht_pdf import build_vermoegensbericht_html, VermoegensberichtDisplayNames
    from app.services.weg_jahresabrechnung_pdf import build_weg_jahresabrechnung_html, WegDisplayNames
    from app.services.wirtschaftsplan_pdf import build_wirtschaftsplan_html, WirtschaftsplanDisplayNames

    start, end = date(2026, 1, 1), date(2026, 12, 31)
    owner = UUID(int=1)
    run = SettlementRun(period_start=start, period_end=end, snapshot_payload={},
                        snapshot_sha256="a" * 64, engine_version="m4.1.0")
    asset_lines = [SettlementLine(line_type=kind, label=label, amount=Decimal(amount),
                                  sort_order=i, note=note) for i, (kind, label, amount, note) in enumerate([
        ("RESERVE_OPENING", "Anfangsbestand", "20000.00", "Anfangsbestand laut Rücklagenbuch"),
        ("RESERVE_CONTRIBUTION", "Zuführung", "6000.00", None),
        ("RESERVE_WITHDRAWAL", "Entnahmen", "8000.00", "Entnahmen laut Rücklagenbuch"),
        ("RESERVE_CLOSING", "Endbestand", "18000.00", None),
        ("BANK_BALANCE", "Girokonto", "15000.00", "Stichtagssaldo (Verwalter-Angabe, kein Buchungssaldo)"),
        ("RECEIVABLE", "Hausgeldrückstand", "500.00", None),
        ("PAYABLE", "Offene Handwerkerrechnung", "1200.00", None),
    ])]
    legacy_lines = [SettlementLine(line_type=kind, label=label, amount=Decimal(amount),
                                   sort_order=i, note=note) for i, (kind, label, amount, note) in enumerate([
        ("RESERVE_OPENING", "Anfangsbestand", "20000.00", "Anfangsbestand (in dieser Ausbaustufe manuell erfasst)"),
        ("RESERVE_WITHDRAWAL", "Entnahmen", "8000.00", "Entnahmen im Zeitraum (in dieser Ausbaustufe manuell erfasst)"),
    ])]
    plan = EconomicPlan(plan_year=2026, period_start=start, period_end=end,
                        snapshot_sha256="b" * 64, engine_version="m4.1.0")
    plan_lines = [EconomicPlanLine(line_type="PLANNED_COST", label="Gartenpflege", sort_order=0,
                                   planned_amount=Decimal("4000.00")),
                  EconomicPlanLine(line_type="RESERVE_CONTRIBUTION", label="Erhaltungsrücklage", sort_order=1,
                                   planned_amount=Decimal("2000.00"), note="Vermögensbildung (keine Kostenumlage)"),
                  EconomicPlanLine(line_type="OWNER_ADVANCE", owner_profile_id=owner, sort_order=2,
                                   planned_amount=Decimal("6000.00"), monthly_amount=Decimal("500.00"))]
    annual_lines = [SettlementLine(line_type="OWNER_COST_TOTAL", label="Ist-Kosten", sort_order=0,
                                   amount=Decimal("4000.00"), addressee_owner_profile_id=owner)]
    notice = DunningNotice(level=2, issue_date=date(2026, 11, 1), due_date=date(2026, 11, 15),
                           principal_amount=Decimal("100.00"), fee_amount=Decimal("2.50"),
                           total_amount=Decimal("102.50"), interest_snapshot=None, included_items=[{
                               "payment_type": "KALTMIETE", "period_year": 2026, "period_month": 4,
                               "soll": "800.00", "ist": "700.00", "open_amount": "100.00",
                           }])
    interest_notice = DunningNotice(level=2, issue_date=notice.issue_date, due_date=notice.due_date,
        principal_amount=notice.principal_amount, fee_amount=notice.fee_amount,
        total_amount=Decimal("102.68"), interest_amount=Decimal("0.18"),
        included_items=notice.included_items, interest_snapshot={
            "base_interest_rate": "1.52", "annual_rate": "6.52", "reference_date": "2026-10-31", "items": [{
                "payment_type": "KALTMIETE", "period_year": 2026, "period_month": 10,
                "due_date": "2026-10-21", "days": 10, "principal": "100.00", "interest": "0.18",
            }],
        })
    meeting = OwnersMeeting(meeting_date=date(2026, 11, 30), location="Gemeinschaftsraum",
                            meeting_type="ORDENTLICH", status="HELD", protocol_text="Die Sitzung ist eröffnet.",
                            invitation_text="Wir laden Sie zur Versammlung ein.")
    entries = [ResolutionRegisterEntry(sequence_number=1, resolution_date=date(2026, 6, 15), entry_date=date(2026, 11, 1),
                location=meeting.location, wording="Der Wirtschaftsplan wird beschlossen.", challenge_annotation=None)]
    property_name = "Gartenstraße 5"
    meeting_names = MeetingDisplayNames(property_name=property_name)
    return {
        "asset_report": build_vermoegensbericht_html(run, asset_lines, VermoegensberichtDisplayNames(property_name=property_name)),
        "legacy_asset_report": build_vermoegensbericht_html(run, legacy_lines, VermoegensberichtDisplayNames(property_name=property_name)),
        "economic_plan": build_wirtschaftsplan_html(plan, plan_lines, WirtschaftsplanDisplayNames(property_name=property_name)),
        "annual_settlement": build_weg_jahresabrechnung_html(run, annual_lines, WegDisplayNames(property_name=property_name)),
        "dunning": build_dunning_html(notice, DunningDisplayNames(person_name="Anna Müller")),
        "dunning_interest": build_dunning_html(interest_notice, DunningDisplayNames(person_name="Anna Müller")),
        "minutes": build_niederschrift_html(meeting, [], [], meeting_names),
        "register": build_register_html(entries, meeting_names),
        "invitation": build_invitation_html(meeting, [], [("Anna Müller", property_name, "12345 Musterstadt")], meeting_names, False),
    }


RECIPIENT_DOCUMENTS = (
    "asset_report", "legacy_asset_report", "economic_plan", "annual_settlement",
    "dunning", "dunning_interest", "minutes", "register", "invitation",
)


@pytest.mark.parametrize("document", RECIPIENT_DOCUMENTS[:-1])
def test_recipient_html_has_no_author_notes(document):
    html = recipient_documents()[document]
    for marker in AUTHOR_MARKERS:
        assert marker not in html, (document, marker)


@pytest.mark.parametrize("document", RECIPIENT_DOCUMENTS)
def test_rendered_recipient_pdf_keeps_explanations_without_author_notes(document):
    with pdfplumber.open(BytesIO(render_pdf(recipient_documents()[document]))) as pdf:
        text = " ".join(" ".join(page.extract_text().split()) for page in pdf.pages)
    for marker in AUTHOR_MARKERS:
        assert marker not in text, (document, marker)
    expected = {
        "asset_report": ("Vermögensbericht (§ 28 Abs. 4 WEG)", "Stand der Erhaltungsrücklage", "manuelle Angaben der Verwaltung",
                         "kein automatischer Buchungssaldo", "18.000,00 EUR"),
        "legacy_asset_report": ("Anfangsbestand (Verwalter-Angabe)", "Entnahmen im Zeitraum (Verwalter-Angabe)"),
        "economic_plan": ("Vorschlag für die Beschlussfassung", "kein Beschluss", "500,00 EUR", "Hausgeldvorschüsse je Eigentümer",
                          "Die Zuführung zur Erhaltungsrücklage ist Vermögensbildung und keine Kostenumlage"),
        "annual_settlement": ("§ 28 Abs. 2 WEG", "4.000,00 EUR"),
        "dunning": ("102,50 EUR", "Verzugszinsen sind nicht enthalten."),
        "dunning_interest": ("102,68 EUR", "Verzugszinsen werden anhand des angegebenen Basiszinssatzes ausgewiesen."),
        "minutes": ("automatisch erzeugter Protokollentwurf",),
        "register": ("gemäß § 24 Abs. 7 WEG", "jedem Eigentümer auf Verlangen Einsicht zu gewähren"),
        "invitation": ("Anna Müller", "Einladung zur Eigentümerversammlung"),
    }
    for phrase in expected[document]:
        assert phrase in text, (document, phrase)


def test_legacy_asset_notes_are_presented_without_mutating_stored_lines():
    from app.models.settlement_line import SettlementLine
    from app.services.vermoegensbericht_pdf import _row

    original = "Anfangsbestand (in dieser Ausbaustufe manuell erfasst)"
    line = SettlementLine(line_type="RESERVE_OPENING", label="Anfangsbestand", amount=Decimal("20000.00"), note=original)
    assert "Anfangsbestand (Verwalter-Angabe)" in _row(line)
    assert line.note == original
    line.note = "Beleg <A> mit Vermerk zur Ausbaustufe"
    assert "Beleg &lt;A&gt; mit Vermerk zur Ausbaustufe" in _row(line)


class TestWeasyPrintRenderer:
    """Test the default WeasyPrint-based renderer."""

    def test_render_minimal_html(self):
        """Minimal HTML produces non-empty PDF with correct header."""
        html = "<html><body><h1>Test</h1></body></html>"
        renderer = WeasyPrintRenderer()
        pdf_bytes = renderer.render(html)

        assert isinstance(pdf_bytes, bytes)
        assert len(pdf_bytes) > 100, "PDF should be more than a few bytes"
        assert pdf_bytes[:5] == b"%PDF-", "Output must start with PDF magic bytes"

    def test_render_smoke_template(self):
        """The smoke-test template renders to a valid PDF."""
        template_path = TEMPLATES_DIR / "smoke_test.html"
        assert template_path.exists(), f"Template not found: {template_path}"

        html = template_path.read_text(encoding="utf-8")
        pdf_bytes = render_pdf(html)

        assert pdf_bytes[:5] == b"%PDF-"
        assert len(pdf_bytes) > 500, "Smoke-test PDF should be substantial"
        # Verify the PDF ends with %%EOF (standard PDF trailer).
        assert b"%%EOF" in pdf_bytes, "PDF should contain the %%EOF trailer"

    def test_render_german_characters(self):
        """German umlauts and special characters render without error."""
        html = """
        <html><body>
          <p>Betriebskostenabrechnung fuer Eigentuemer</p>
          <p>Gebuehren: 1.234,56 EUR</p>
        </body></html>
        """
        pdf_bytes = render_pdf(html)
        assert pdf_bytes[:5] == b"%PDF-"


class TestRenderIsReproducible:
    """A finalized document is re-rendered on every download; the bytes must not change."""

    def test_same_html_renders_to_identical_bytes_when_the_clock_moves(self, monkeypatch):
        """Without libharfbuzz-subset (CI, production image) WeasyPrint subsets fonts
        with fontTools, which stamps the current time into every embedded font."""
        from types import SimpleNamespace

        from fontTools.misc import timeTools

        ticks = iter(range(1_700_000_000, 1_700_001_000))
        monkeypatch.setattr(timeTools, "time", SimpleNamespace(time=lambda: float(next(ticks))))
        monkeypatch.setattr("weasyprint.pdf.fonts.harfbuzz_subset", None)
        html = "<html><body><h1>Wirtschaftsplan</h1><p>Betriebskosten 1.234,56 EUR</p></body></html>"

        assert render_pdf(html) == render_pdf(html)


class TestPdfRendererProtocol:
    """Test the swappable abstraction."""

    def test_weasyprint_satisfies_protocol(self):
        """WeasyPrintRenderer is a valid PdfRenderer."""
        renderer = WeasyPrintRenderer()
        assert isinstance(renderer, PdfRenderer)

    def test_custom_renderer_can_replace_default(self):
        """A custom renderer can be swapped in via set_renderer."""

        class StubRenderer:
            def render(self, html: str, *, base_url: str | None = None) -> bytes:
                return b"%PDF-stub"

        original = get_renderer()
        try:
            set_renderer(StubRenderer())
            result = render_pdf("<html></html>")
            assert result == b"%PDF-stub"
        finally:
            # Restore the original renderer.
            set_renderer(original)

    def test_get_renderer_returns_default(self):
        """By default, the module uses WeasyPrintRenderer."""
        renderer = get_renderer()
        assert isinstance(renderer, WeasyPrintRenderer)


@pytest.mark.parametrize('kind,expected', [
    ('wirtschaftsplan', '2dc7fc5bf9920e2efc93f4e32759911e88654b96e9f288904f0e9165beca13c5'),
    ('vermoegensbericht', '77e4a695bca34e54e35f364c058a0133796dcba90983a2119896772eee3d5eff'),
])
def test_legacy_finalized_document_html_keeps_its_original_content(kind, expected):
    from datetime import date
    from hashlib import sha256
    from types import SimpleNamespace
    from app.services.wirtschaftsplan_pdf import build_wirtschaftsplan_html, WirtschaftsplanDisplayNames
    from app.services.vermoegensbericht_pdf import build_vermoegensbericht_html, VermoegensberichtDisplayNames
    # Digests of the original renderers' output, before dated addressees; since #637 with the umlaut spellings, the
    # only difference to the digests captured earlier (checked by applying the spelling changes to the old html).
    doc = SimpleNamespace(period_start=date(2025, 1, 1), period_end=date(2025, 12, 31), plan_year=2025,
        snapshot_payload={'display_names': {'schema_version': 1, 'values': {}}},
        snapshot_sha256='legacy-digest', engine_version='legacy')
    render, names = ((build_wirtschaftsplan_html, WirtschaftsplanDisplayNames()) if kind == 'wirtschaftsplan'
        else (build_vermoegensbericht_html, VermoegensberichtDisplayNames()))
    assert sha256(render(doc, [], names).encode()).hexdigest() == expected


@pytest.mark.no_db
@pytest.mark.parametrize('rates,start,end,hint', [
    (12, date(2025, 1, 1), date(2025, 12, 31),
     '12 gleiche Monatsraten umgelegt (kaufmännisch cent-genau; die Summe der 12\n    Raten ergibt exakt den Jahresvorschuss).'),
    (12, date(2025, 7, 1), date(2025, 9, 30),
     '12 gleiche Monatsraten umgelegt (kaufmännisch cent-genau; die Summe der 12\n    Raten ergibt exakt den Vorschuss im Zeitraum).'),
    (3, date(2025, 7, 1), date(2025, 9, 30),
     '3 gleiche Monatsraten umgelegt (kaufmännisch cent-genau; die Summe der 3\n    Raten ergibt exakt den Vorschuss im Zeitraum).'),
    (1, date(2025, 7, 1), date(2025, 7, 31), '1 Monatsrate umgelegt (die Rate ergibt exakt\n    den Vorschuss im Zeitraum).'),
])
def test_the_plan_pdf_names_the_number_of_monthly_rates_frozen_with_the_plan(rates, start, end, hint):
    from types import SimpleNamespace
    from app.services.wirtschaftsplan_pdf import build_wirtschaftsplan_html, WirtschaftsplanDisplayNames

    doc = SimpleNamespace(period_start=start, period_end=end, plan_year=start.year,
        snapshot_payload={'display_names': {'schema_version': 1, 'values': {}},
            'result': {'owners': [{'monthly_rates': ['1.00'] * rates}]}},
        snapshot_sha256='digest', engine_version='m4.1.0')
    assert hint in build_wirtschaftsplan_html(doc, [], WirtschaftsplanDisplayNames())


def _advance_cells(annual, start, end):
    """The two money cells (Jahresvorschuss, Monatlich) of the one owner advance row of a plan."""
    import re
    from app.engine.periods import plan_instalment_count
    from app.engine.rounding import distribute_amount
    from app.models.economic_plan import EconomicPlan
    from app.models.economic_plan_line import EconomicPlanLine
    from app.services.wirtschaftsplan_pdf import build_wirtschaftsplan_html, WirtschaftsplanDisplayNames

    plan = EconomicPlan(plan_year=start.year, period_start=start, period_end=end,
                        snapshot_sha256="b" * 64, engine_version="m4.1.0")
    # The engine stores the first installment as monthly_amount, the number the old output printed alone.
    first = distribute_amount(Decimal(annual), [Decimal(1)] * plan_instalment_count(start, end))[0]
    line = EconomicPlanLine(line_type="OWNER_ADVANCE", owner_profile_id=UUID(int=1), sort_order=0,
                            planned_amount=Decimal(annual), monthly_amount=first)
    html = build_wirtschaftsplan_html(plan, [line], WirtschaftsplanDisplayNames())
    row = re.search(r"<tr><td>Eigentümer</td><td class='num'>(.*?)</td><td class='num'>(.*?)</td></tr>", html)
    assert row, html
    return row.groups()


@pytest.mark.parametrize("annual,start,end,monthly", [
    # 1.000,00 is 4 x 83,34 + 8 x 83,33; the Mietkonto charges the same installments (#437).
    ("1000.00", date(2026, 1, 1), date(2026, 12, 31), "83,34 EUR (Jan–Apr)<br/>83,33 EUR (Mai–Dez)"),
    ("1200.00", date(2026, 1, 1), date(2026, 12, 31), "100,00 EUR"),
    ("1000.00", date(2026, 7, 1), date(2027, 6, 30), "83,34 EUR (Jul–Okt)<br/>83,33 EUR (Nov–Jun)"),
    ("1000.00", date(2026, 7, 15), date(2027, 7, 14), "83,34 EUR (Jul–Okt)<br/>83,33 EUR (Nov–Jun)"),
    # Short plans, M4 section 5.3a: one installment per calendar month, the spare cents to the first ones.
    ("1000.00", date(2025, 7, 1), date(2025, 9, 30), "333,34 EUR (Jul)<br/>333,33 EUR (Aug–Sep)"),
    ("3000.00", date(2025, 7, 1), date(2025, 9, 30), "1.000,00 EUR"),
    ("1000.01", date(2025, 1, 1), date(2025, 5, 31), "200,01 EUR (Jan)<br/>200,00 EUR (Feb–Mai)"),
    ("2500.00", date(2025, 11, 1), date(2026, 1, 31), "833,34 EUR (Nov)<br/>833,33 EUR (Dez–Jan)"),
])
def test_the_plan_pdf_names_the_installments_of_an_uneven_annual_advance(annual, start, end, monthly):
    shown_annual, shown_monthly = _advance_cells(annual, start, end)
    assert shown_monthly == monthly
    assert shown_annual == f"{Decimal(annual):,.2f}".replace(",", "_").replace(".", ",").replace("_", ".") + " EUR"


@pytest.mark.parametrize("annual,start,end", [
    ("1000.00", date(2026, 1, 1), date(2026, 12, 31)),
    ("1000.00", date(2026, 7, 15), date(2027, 7, 14)),
    ("1000.00", date(2025, 7, 1), date(2025, 9, 30)),
    ("1000.01", date(2025, 1, 1), date(2025, 5, 31)),
    ("12345.67", date(2026, 1, 1), date(2026, 12, 31)),
    ("3086.41", date(2026, 1, 1), date(2026, 12, 31)),
])
def test_the_plan_pdf_names_exactly_the_amounts_the_owner_ledger_charges(annual, start, end):
    import re
    from app.engine.mietkonto import OwnerAdvanceChargeInput, owner_expected_charges

    owner = UUID(int=1)
    charges = owner_expected_charges([OwnerAdvanceChargeInput(owner, None, Decimal(annual))], owner, start, end,
                                     plan_start=start, plan_end=end)
    charged = []
    for charge in charges:
        if charge.amount not in charged:
            charged.append(charge.amount)
    _, monthly = _advance_cells(annual, start, end)
    shown = re.findall(r"[\d.]+,\d\d EUR", monthly)
    expected = [f"{amount:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".") + " EUR" for amount in charged]
    assert shown == expected


# --- The sentence under the owner table names an uneven installment split (#978) ------------------------

_MONTHS = ("Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez")
_OLD_RULE = "gleiche Monatsraten"


def _split_plan(version, advances, start=date(2026, 1, 1), end=date(2026, 12, 31), addressees=None):
    """A finalized plan whose snapshot froze `version` (none: a snapshot without one) and one owner advance
    line per (name, yearly amount); the engine_version column is the one of the draft, older than the snapshot's."""
    from app.models.economic_plan import EconomicPlan
    from app.models.economic_plan_line import EconomicPlanLine
    from app.services.wirtschaftsplan_pdf import WirtschaftsplanDisplayNames

    payload = {"display_names": {"schema_version": 1, "values": {}}}
    if version:
        payload["engine_version"] = version
    if addressees:
        payload["addressees"] = addressees
    plan = EconomicPlan(plan_year=start.year, period_start=start, period_end=end, snapshot_payload=payload,
                        snapshot_sha256="d" * 64, engine_version="m4.2.0")
    lines = [EconomicPlanLine(line_type="PLANNED_COST", label="Hausmeister", sort_order=0,
                              planned_amount=Decimal("1000.00"))]
    names = {}
    for number, (name, amount) in enumerate(advances, start=1):
        names[str(UUID(int=number))] = name
        lines.append(EconomicPlanLine(line_type="OWNER_ADVANCE", owner_profile_id=UUID(int=number),
                                      unit_id=UUID(int=100 + number), sort_order=number,
                                      planned_amount=Decimal(amount)))
    return plan, lines, WirtschaftsplanDisplayNames(owner_names=names)


def _plan_html(version, advances, **kwargs):
    from app.services.wirtschaftsplan_pdf import build_wirtschaftsplan_html

    plan, lines, names = _split_plan(version, advances, **kwargs)
    return build_wirtschaftsplan_html(plan, lines, names)


def _hints(html):
    """The sentence block under the owner table of every copy in the document, whitespace collapsed."""
    import re

    return [" ".join(block.split()) for block in re.findall(r'<div class="hint">(.*?)</div>', html, re.S)]


def _euros(text):
    return Decimal(text.replace(".", "").replace(",", "."))


def _printed_installments(figures, start):
    """(amount, number of months) of every `83,34 EUR (Jan–Apr)` entry of `figures`, counted from the plan start."""
    import re

    months = "|".join(_MONTHS)
    position = lambda name: (_MONTHS.index(name) - start.month + 1) % 12
    return [(_euros(amount), position(last or first) - position(first) + 1)
            for amount, first, last in re.findall(rf"(-?[\d.]+,\d\d) EUR \(({months})(?:–({months}))?\)", figures)]


_UNEVEN_ANNUAL = "Wo der Jahresvorschuss nicht ohne Cent-Rest durch 12 teilbar ist, unterscheiden sich die Raten um einen Cent und"
_OLD_ANNUAL_HINT = ("Die Hausgeldvorschüsse sind nach Miteigentumsanteilen (MEA) verteilt und in 12 gleiche Monatsraten "
                    "umgelegt (kaufmännisch cent-genau; die Summe der 12 Raten ergibt exakt den Jahresvorschuss). "
                    "Die Zuführung zur Erhaltungsrücklage ist Vermögensbildung und keine Kostenumlage.")


@pytest.mark.no_db
def test_an_uneven_split_of_a_plan_finalized_now_is_named_under_the_table_and_not_called_equal():
    # 1.000,00 EUR over twelve months: 100000 cents = 12 x 8333 + 4, the four spare cents to the first four months.
    hint, = _hints(_plan_html("m4.3.0", [("Anna Alt", "1000.00")]))
    assert hint == (
        "Die Hausgeldvorschüsse sind nach Miteigentumsanteilen (MEA) verteilt und in 12 Monatsraten umgelegt "
        "(kaufmännisch cent-genau; die Summe der 12 Raten ergibt exakt den Jahresvorschuss). "
        f"{_UNEVEN_ANNUAL} die ersten Monate tragen den überschüssigen Cent: "
        "Anna Alt: 83,34 EUR (Jan–Apr) / 83,33 EUR (Mai–Dez). "
        "Die Zuführung zur Erhaltungsrücklage ist Vermögensbildung und keine Kostenumlage.")
    assert "gleiche" not in _plan_html("m4.3.0", [("Anna Alt", "1000.00")])


@pytest.mark.no_db
@pytest.mark.parametrize("version", ["m4.3.0", "m4.2.0", "m4.1.0", None, "legacy"])
def test_equal_installments_keep_the_sentence_that_calls_them_equal_under_every_engine_version(version):
    # 1.200,00 EUR is 12 x 100,00 EUR; a plan with nothing to pay (0,00 EUR) is equal as well.
    for amount in ("1200.00", "0.00"):
        hint, = _hints(_plan_html(version, [("Anna Alt", amount)]))
        assert hint == _OLD_ANNUAL_HINT


@pytest.mark.no_db
@pytest.mark.parametrize("version", ["m4.2.0", "m4.1.0", None, "legacy", ""])
def test_a_plan_finalized_before_the_change_renders_its_old_text_and_layout(version):
    from hashlib import sha256

    # The renderer's output before #978 for the plan below: the installments in the column were already shown
    # (#461), the sentence still called them equal. The digest was captured then (3ffc7d09d5b2...) and re-captured
    # for the umlaut spellings of #637: the two html strings differ only in „Hausgeldvorschüsse“, „Eigentümer“,
    # „kaufmännisch“, „Zuführung“, „Erhaltungsrücklage“, „Vermögensbildung“ and „Snapshot-Prüfsumme“.
    html = _plan_html(version, [("Anna Alt", "1000.00"), ("Bernd Bauer", "1200.00")])
    assert _OLD_RULE in _hints(html)[0] and "kaufmännisch" in _hints(html)[0]
    assert sha256(html.encode()).hexdigest() == "0c343fcc530eea6e4f22c1916fc8e90778cfdfa671c7c2775b4de9aca1161c73"


_CARRY_FIRST = "die ersten Monate tragen den überschüssigen Cent"
_CARRY_LARGER = "die Monate des betragsmäßig höheren Betrags tragen den überschüssigen Cent"


def _uneven_hint(count, advance, carry, figures):
    """The whole sentence block of a plan that names its uneven split, for `figures` as the hint lists them."""
    return (
        f"Die Hausgeldvorschüsse sind nach Miteigentumsanteilen (MEA) verteilt und in {count} Monatsraten umgelegt "
        f"(kaufmännisch cent-genau; die Summe der {count} Raten ergibt exakt den {advance}). "
        f"Wo der {advance} nicht ohne Cent-Rest durch {count} teilbar ist, unterscheiden sich die Raten um einen "
        f"Cent und {carry}: {figures}. "
        "Die Zuführung zur Erhaltungsrücklage ist Vermögensbildung und keine Kostenumlage.")


def _advance_rows(html):
    """name -> (printed yearly amount, printed monthly cell) of the owner advance table."""
    import re

    table = html.split("<h2>Hausgeldvorschüsse je Eigentümer</h2>")[1].split("</table>")[0]
    return {name: (annual, monthly) for name, annual, monthly in
            re.findall(r"<tr><td>(.*?)</td><td class='num'>(.*?)</td><td class='num'>(.*?)</td></tr>", table)}


@pytest.mark.no_db
@pytest.mark.parametrize("annual,start,end,advance,count,carry,figures", [
    # 100000 cents = 12 x 8333 + 4: four months of 83,34 and eight of 83,33 (ADR-0005, spare cents to the first).
    ("1000.00", date(2026, 1, 1), date(2026, 12, 31), "Jahresvorschuss", 12, _CARRY_FIRST,
     "83,34 EUR (Jan–Apr) / 83,33 EUR (Mai–Dez)"),
    # A plan that starts in July counts its months from July.
    ("1000.00", date(2026, 7, 1), date(2027, 6, 30), "Jahresvorschuss", 12, _CARRY_FIRST,
     "83,34 EUR (Jul–Okt) / 83,33 EUR (Nov–Jun)"),
    # 100001 cents = 12 x 8333 + 5.
    ("1000.01", date(2026, 1, 1), date(2026, 12, 31), "Jahresvorschuss", 12, _CARRY_FIRST,
     "83,34 EUR (Jan–Mai) / 83,33 EUR (Jun–Dez)"),
    # A three-month plan: 100000 cents = 3 x 33333 + 1, and it is not a year.
    ("1000.00", date(2025, 7, 1), date(2025, 9, 30), "Vorschuss im Zeitraum", 3, _CARRY_FIRST,
     "333,34 EUR (Jul) / 333,33 EUR (Aug–Sep)"),
    # Twelve calendar months touched but not a year (15.03.2026 to 28.02.2027): twelve installments from March.
    ("1000.00", date(2026, 3, 15), date(2027, 2, 28), "Vorschuss im Zeitraum", 12, _CARRY_FIRST,
     "83,34 EUR (Mär–Jun) / 83,33 EUR (Jul–Feb)"),
    # A credit: -100000 cents = 12 x -8333 - 4, the four spare cents come last.
    ("-1000.00", date(2026, 1, 1), date(2026, 12, 31), "Jahresvorschuss", 12, _CARRY_LARGER,
     "-83,33 EUR (Jan–Aug) / -83,34 EUR (Sep–Dez)"),
])
def test_the_plan_pdf_names_the_split_it_charges_and_its_installments_add_up_to_the_yearly_amount(
        annual, start, end, advance, count, carry, figures):
    html = _plan_html("m4.3.0", [("Anna Alt", annual)], start=start, end=end)
    hint, = _hints(html)
    assert hint == _uneven_hint(count, advance, carry, f"Anna Alt: {figures}")
    assert _OLD_RULE not in hint
    printed_annual, printed_monthly = _advance_rows(html)["Anna Alt"]
    # The sentence prints the figures of the table cell, and they add up to the printed yearly amount to the cent.
    assert printed_monthly.replace("<br/>", " / ") == figures
    installments = _printed_installments(printed_monthly, start)
    assert sum(months for _, months in installments) == count
    assert sum(amount * months for amount, months in installments) == Decimal(annual) == _euros(printed_annual.removesuffix(" EUR"))


@pytest.mark.no_db
def test_a_plan_of_several_units_lists_only_the_uneven_ones_in_table_order():
    # Bernd's 1.200,00 EUR is 12 x 100,00 EUR and needs no figure; Anna's and Carla's do not divide by twelve.
    html = _plan_html("m4.3.0", [("Anna Alt", "1000.00"), ("Bernd Bauer", "1200.00"), ("Carla Conrad", "1000.01")])
    hint, = _hints(html)
    assert hint == _uneven_hint(12, "Jahresvorschuss", _CARRY_FIRST,
        "Anna Alt: 83,34 EUR (Jan–Apr) / 83,33 EUR (Mai–Dez); Carla Conrad: 83,34 EUR (Jan–Mai) / 83,33 EUR (Jun–Dez)")
    assert "Bernd" not in hint
    assert _advance_rows(html)["Bernd Bauer"][1] == "100,00 EUR"


@pytest.mark.no_db
def test_credits_and_charges_in_one_plan_name_the_months_of_the_higher_amount_not_the_first_ones():
    # A credit carries its spare cents last, a charge first: no position holds for both.
    hint, = _hints(_plan_html("m4.3.0", [("Anna Alt", "1000.00"), ("Bernd Bauer", "-1000.00")]))
    assert hint == _uneven_hint(12, "Jahresvorschuss", _CARRY_LARGER,
        "Anna Alt: 83,34 EUR (Jan–Apr) / 83,33 EUR (Mai–Dez); Bernd Bauer: -83,33 EUR (Jan–Aug) / -83,34 EUR (Sep–Dez)")


@pytest.mark.no_db
def test_a_correction_plan_finalized_now_names_its_split_while_the_plan_it_supersedes_keeps_its_sentence():
    original, original_lines, names = _split_plan("m4.2.0", [("Anna Alt", "1000.00")])
    original.superseded_by_id = UUID(int=9)
    correction, correction_lines, _ = _split_plan("m4.3.0", [("Anna Alt", "1100.00")])
    from app.services.wirtschaftsplan_pdf import build_wirtschaftsplan_html

    old_hint, = _hints(build_wirtschaftsplan_html(original, original_lines, names))
    new_hint, = _hints(build_wirtschaftsplan_html(correction, correction_lines, names))
    assert old_hint == _OLD_ANNUAL_HINT
    # 110000 cents = 12 x 9166 + 8: eight months of 91,67 and four of 91,66.
    assert new_hint == _uneven_hint(12, "Jahresvorschuss", _CARRY_FIRST,
                                    "Anna Alt: 91,67 EUR (Jan–Aug) / 91,66 EUR (Sep–Dez)")


@pytest.mark.no_db
def test_a_plan_of_many_owners_names_every_uneven_split_once_and_each_adds_up_to_its_yearly_amount():
    # 40 owners; a yearly amount divides evenly exactly when its cents are a multiple of twelve.
    advances = [(f"Eigentuemer {n:02d}", f"{1000 + 13 * n}.{(7 * n) % 100:02d}") for n in range(1, 41)]
    uneven = [(name, amount) for name, amount in advances if int(amount.replace(".", "")) % 12]
    assert 0 < len(uneven) < len(advances)
    html = _plan_html("m4.3.0", advances)
    hint, = _hints(html)
    rows = _advance_rows(html)
    listed = hint.split(f"{_CARRY_FIRST}: ")[1].split(". Die Zuführung")[0].split("; ")
    assert [entry.split(": ")[0] for entry in listed] == [name for name, _ in uneven]
    for entry, (name, amount) in zip(listed, uneven):
        figures = entry.split(": ")[1]
        assert rows[name][1].replace("<br/>", " / ") == figures
        installments = _printed_installments(figures, date(2026, 1, 1))
        assert sum(months for _, months in installments) == 12
        assert sum(value * months for value, months in installments) == Decimal(amount)
    for name, amount in advances:
        if (name, amount) not in uneven:
            assert name not in hint and "<br/>" not in rows[name][1]


@pytest.mark.no_db
def test_every_addressed_copy_names_only_its_own_owners_split():
    recipients = [{"unit_id": str(UUID(int=100 + n)), "owner_profile_id": str(UUID(int=n)), "owner_name": name,
                   "unit_number": str(n), "key_date": "2026-01-01"}
                  for n, name in ((1, "Anna Alt"), (2, "Bernd Bauer"), (3, "Carla Conrad"))]
    html = _plan_html("m4.3.0", [("Anna Alt", "1000.00"), ("Bernd Bauer", "1200.00"), ("Carla Conrad", "1000.01")],
                      addressees=recipients)
    anna, bernd, carla = _hints(html)
    assert anna == _uneven_hint(12, "Jahresvorschuss", _CARRY_FIRST, "Anna Alt: 83,34 EUR (Jan–Apr) / 83,33 EUR (Mai–Dez)")
    assert bernd == _OLD_ANNUAL_HINT
    assert carla == _uneven_hint(12, "Jahresvorschuss", _CARRY_FIRST, "Carla Conrad: 83,34 EUR (Jan–Mai) / 83,33 EUR (Jun–Dez)")


@pytest.mark.no_db
def test_a_plan_finalized_by_the_current_engine_names_an_uneven_split():
    from app.services.economic_plan_service import ENGINE_VERSION

    hint, = _hints(_plan_html(ENGINE_VERSION, [("Anna Alt", "1000.00")]))
    assert _OLD_RULE not in hint and "83,34 EUR (Jan–Apr) / 83,33 EUR (Mai–Dez)" in hint


@pytest.mark.no_db
def test_the_pdf_of_an_uneven_split_shows_both_amounts_and_no_equal_installments():
    import re
    from app.services.wirtschaftsplan_pdf import build_wirtschaftsplan_html

    plan, lines, names = _split_plan("m4.3.0", [("Anna Alt", "1000.00")])
    with pdfplumber.open(BytesIO(render_pdf(build_wirtschaftsplan_html(plan, lines, names)))) as pdf:
        text = " ".join(" ".join(page.extract_text() or "" for page in pdf.pages).split())
    text = re.sub(r"(?<=[–-]) ", "", text)  # a line break after a hyphen or dash (`cent-` `genau`)
    assert "12 Monatsraten umgelegt (kaufmännisch cent-genau; die Summe der 12 Raten ergibt exakt den Jahresvorschuss)" in text
    assert ("die ersten Monate tragen den überschüssigen Cent: Anna Alt: 83,34 EUR (Jan–Apr) / 83,33 EUR (Mai–Dez)") in text
    assert "gleiche" not in text


@pytest.mark.parametrize('kind,expected', [
    ('dunning', '37731919d0fb48918b419f9b71df29510b7b02afac4da49769fba792c2b0c791'),
    ('dunning_interest', 'f93534b1c0d9c052e20097e840cadf44d5507029f62d7b754930d81e4b7f9140'),
])
def test_legacy_dunning_html_is_identical_without_a_frozen_interest_start(kind, expected):
    from hashlib import sha256
    assert sha256(recipient_documents()[kind].encode()).hexdigest() == expected


def _segmented_notice(premium, **snapshot_extra):
    """An issued tenant notice (April rent, 100.00 open, second reminder as of 31 October 2026)."""
    from app.engine.dunning import OverdueItem, assemble_dunning
    from app.models.dunning_notice import DunningNotice

    item = OverdueItem(2026, 4, "KALTMIETE", Decimal("700.00"), Decimal("600.00"), Decimal("100.00"),
                       date(2026, 4, 7))
    result = assemble_dunning([item], 1, date(2026, 10, 31), premium=premium, rate_periods=(
        (date(2026, 1, 1), Decimal("1.27")), (date(2026, 7, 1), Decimal("1.52"))))
    return DunningNotice(level=2, issue_date=result.issue_date, due_date=result.due_date,
        principal_amount=result.principal_amount, fee_amount=result.fee_amount,
        total_amount=result.total_amount, interest_amount=result.interest_amount,
        included_items=result.items_snapshot(), interest_snapshot={**result.interest_snapshot, **snapshot_extra})


@pytest.mark.parametrize('premium,interest,digest', [
    (9, '5.91', '8fab644d076a9cb56139ec03dc3dafe2d53548931efeb9b85fa07adbe06d25c6'),
    (5, '3.64', 'e8aea7455bdb617ea94afbd8e09c5433ef4a795e48e59704fb05cc1bcdbb6af9'),
])
def test_segmented_dunning_html_is_identical_without_a_stored_premium_rule(premium, interest, digest):
    """A notice issued before the premium rule was stored (and every owner notice) renders as it always did."""
    from hashlib import sha256
    from app.services.dunning_pdf import build_dunning_html, DunningDisplayNames

    notice = _segmented_notice(premium)
    assert 'premium_rule' not in notice.interest_snapshot and str(notice.interest_amount) == interest
    html = build_dunning_html(notice, DunningDisplayNames(person_name='Anna Müller'))
    assert 'Nutzung der Einheit' not in html
    assert sha256(html.encode()).hexdigest() == digest


@pytest.mark.parametrize('premium,paragraph,sentence', [
    (9, 2, 'Der Aufschlag richtet sich nach der Nutzung der Einheit: Die Einheit wird gewerblich genutzt, '
           'deshalb wurden 9 Prozentpunkte angewendet (Annahme: kein Verbraucher). '
           'Für jede andere Einheit gelten 5 Prozentpunkte.'),
    (5, 1, 'Der Aufschlag richtet sich nach der Nutzung der Einheit: Die Einheit wird nicht gewerblich genutzt, '
           'deshalb wurden 5 Prozentpunkte angewendet. '
           'Für eine gewerblich genutzte Einheit gelten 9 Prozentpunkte (Annahme: kein Verbraucher).'),
])
def test_dunning_pdf_names_the_premium_and_the_unit_usage_it_follows_from(premium, paragraph, sentence):
    from app.services.dunning_pdf import build_dunning_html, DunningDisplayNames

    html = build_dunning_html(_segmented_notice(premium, premium_rule='unit_usage'),
                              DunningDisplayNames(person_name='Anna Müller'))
    assert f'Basiszinssatz + {premium} Prozentpunkte (§ 288 Abs. {paragraph} BGB). {sentence} Stichtag: 31.10.2026.' in html


def _plain_notice():
    from types import SimpleNamespace

    return SimpleNamespace(level=1, issue_date=date(2026, 4, 8), due_date=date(2026, 4, 22),
        principal_amount=Decimal('100.00'), fee_amount=Decimal('0'), total_amount=Decimal('100.00'),
        interest_amount=Decimal('0'), included_items=[], interest_snapshot=None)


def test_dunning_html_with_destination_names_account_and_identity():
    from app.services.dunning_pdf import build_dunning_html, DunningDisplayNames

    names = DunningDisplayNames(person_name='Anna Beispiel', property_name='Musterstraße 1',
        unit_label='unit1', bank_iban='DE75512108001245126199',
        bank_bic='HELADEFF', bank_name='Musterbank')
    html = build_dunning_html(_plain_notice(), names)
    assert 'Objekt' in html and 'Musterstraße 1' in html
    assert 'Einheit' in html and 'unit1' in html
    assert 'DE75512108001245126199' in html
    assert 'HELADEFF' in html and 'Musterbank' in html
    assert 'auf das folgende Konto' in html
    assert 'auf unser Konto' not in html


def test_dunning_html_without_destination_keeps_legacy_wording():
    from app.services.dunning_pdf import build_dunning_html, DunningDisplayNames

    html = build_dunning_html(_plain_notice(), DunningDisplayNames(person_name='Anna Beispiel'))
    assert 'auf unser Konto' in html
    assert 'IBAN' not in html
    assert 'Objekt' not in html


def _dunning_pdf_text(names, notice=None):
    from app.services.dunning_pdf import build_dunning_html

    with pdfplumber.open(BytesIO(render_pdf(build_dunning_html(notice or _plain_notice(), names)))) as pdf:
        return " ".join(" ".join((page.extract_text() or "").split()) for page in pdf.pages)


def _march_notice(payment_type="KALTMIETE"):
    """A first notice issued on 10 April 2026 for 700,00 EUR of March 2026 rent, due 14 days later (24 April 2026)."""
    from app.engine.dunning import OverdueItem, assemble_dunning
    from app.models.dunning_notice import DunningNotice

    item = OverdueItem(2026, 3, payment_type, Decimal("700.00"), Decimal("0.00"), Decimal("700.00"), date(2026, 3, 7))
    result = assemble_dunning([item], 0, date(2026, 4, 10), due_days=14, override_fee=Decimal("0.00"))
    return DunningNotice(level=result.level, issue_date=result.issue_date, due_date=result.due_date,
        principal_amount=result.principal_amount, fee_amount=result.fee_amount, total_amount=result.total_amount,
        interest_amount=result.interest_amount, included_items=result.items_snapshot(), interest_snapshot=None)


TRANSLITERATED_DUNNING_WORDS = ("Faelligkeit", "fuer", "aufgefuehrten", "vollstaendigen", "ueberweisen", "Rueckstand",
                                "Rueckstaende", "Maerz", "Mahngebuehr", "Ruecklagenanteil")


@pytest.mark.no_db
@pytest.mark.parametrize("bank_iban,payment_sentence", [
    (None, "auf unser Konto zu überweisen."), ("DE75512108001245126199", "auf das folgende Konto zu überweisen:")])
def test_the_march_dunning_pdf_is_spelled_with_umlauts_and_keeps_its_amounts_and_dates(bank_iban, payment_sentence):
    """The boilerplate of a notice reads „Fälligkeit“, „für“, „zu überweisen“, „Rückstand“, „März“ (#619)."""
    from app.services.dunning_pdf import DunningDisplayNames

    notice = _march_notice()
    assert (notice.issue_date, notice.due_date, notice.principal_amount) == (date(2026, 4, 10), date(2026, 4, 24), Decimal("700.00"))
    text = _dunning_pdf_text(DunningDisplayNames(person_name="Anna Müller", bank_iban=bank_iban), notice)
    assert ("trotz Fälligkeit konnten wir für die nachfolgend aufgeführten Positionen leider keinen vollständigen "
            "Zahlungseingang feststellen") in text
    assert f"bis zum 24.04.2026 {payment_sentence}" in text
    assert "Rückstand" in text and "Hauptforderung (Summe Rückstände) 700,00 EUR" in text
    assert "März 2026 Kaltmiete 700,00 EUR 0,00 EUR 700,00 EUR" in text
    assert "Ausstellungsdatum: 10.04.2026" in text and "Zahlungsfrist 24.04.2026" in text
    for word in TRANSLITERATED_DUNNING_WORDS:
        assert word not in text, word


@pytest.mark.no_db
def test_a_dunning_notice_for_a_reserve_share_names_it_with_an_umlaut():
    from app.services.dunning_pdf import DunningDisplayNames

    text = _dunning_pdf_text(DunningDisplayNames(person_name="Erika Meier"), _march_notice("RUECKLAGENANTEIL"))
    assert "März 2026 Rücklagenanteil 700,00 EUR" in text and "Ruecklagenanteil" not in text


@pytest.mark.no_db
@pytest.mark.parametrize("document", [name for name in RECIPIENT_DOCUMENTS if name != "annual_settlement"])
def test_the_recipient_documents_carry_no_transliterated_spelling(document):
    """The rendered text of every recipient document; the WEG annual statement waits for the change that owns it (#637)."""
    import json
    import re

    words = json.loads((Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "transliteratedSpellings.json").read_text(encoding="utf-8"))
    with pdfplumber.open(BytesIO(render_pdf(recipient_documents()[document]))) as pdf:
        text = " ".join(" ".join((page.extract_text() or "").split()) for page in pdf.pages)
    assert re.findall("|".join(words), text) == []


def _dunning_pages(names):
    """The text of every page of the rendered dunning PDF of the plain notice, whitespace collapsed."""
    from app.services.dunning_pdf import build_dunning_html

    with pdfplumber.open(BytesIO(render_pdf(build_dunning_html(_plain_notice(), names)))) as pdf:
        return [" ".join((page.extract_text() or "").split()) for page in pdf.pages]


def _copy(name, address, *owners):
    return {"owner_profile_ids": list(owners), "person_name": name, "person_address": address}


@pytest.mark.no_db
def test_a_notice_with_address_copies_repeats_the_letter_once_per_address_on_a_page_of_its_own():
    from app.services.dunning_pdf import DunningDisplayNames

    bernd, carla = _copy('Bernd Brandt', 'Dachweg 1, 10115 Berlin', 'a'), _copy('Carla Brandt', 'Anderswo 2, 20095 Hamburg', 'b')
    first, second = _dunning_pages(DunningDisplayNames(
        person_name='Bernd Brandt und Carla Brandt', unit_label='2', address_copies=[bernd, carla]))
    assert 'An Bernd Brandt Dachweg 1, 10115 Berlin' in first and 'Anderswo' not in first
    assert 'An Carla Brandt Anderswo 2, 20095 Hamburg' in second and 'Dachweg' not in second
    for letter in (first, second):
        assert 'Sehr geehrte/r Bernd Brandt und Carla Brandt,' in letter
        assert 'Mahnstufe 1 (Zahlungserinnerung)' in letter and 'Gesamtbetrag 100,00 EUR' in letter and 'Einheit 2' in letter
    assert first.replace('An Bernd Brandt Dachweg 1, 10115 Berlin', 'An') == second.replace('An Carla Brandt Anderswo 2, 20095 Hamburg', 'An')


@pytest.mark.no_db
@pytest.mark.parametrize('copies', [None, [], [_copy('Bernd Brandt und Carla Brandt', 'Dachweg 1, 10115 Berlin', 'a', 'b')]],
                         ids=['none', 'empty', 'one'])
def test_a_notice_without_or_with_one_address_copy_renders_as_it_always_did(copies):
    from app.services.dunning_pdf import build_dunning_html, DunningDisplayNames

    legacy = build_dunning_html(_plain_notice(), DunningDisplayNames(
        person_name='Bernd Brandt und Carla Brandt', person_address='Dachweg 1, 10115 Berlin'))
    assert build_dunning_html(_plain_notice(), DunningDisplayNames(
        person_name='Bernd Brandt und Carla Brandt', person_address='Dachweg 1, 10115 Berlin', address_copies=copies)) == legacy
    assert legacy.count('<h1>') == 1 and 'break-before' not in legacy


@pytest.mark.no_db
def test_many_address_copies_each_keep_their_own_escaped_name_and_address_on_their_own_page():
    from app.services.dunning_pdf import build_dunning_html, DunningDisplayNames

    copies = [_copy(f'Eigentümer {number} & Söhne <GbR>', f'Weg {number} <{number}>, 1{number:04d} Stadt', str(number))
              for number in range(1, 26)]
    names = DunningDisplayNames(person_name='alle 25 Eigentümer', address_copies=copies)
    assert '<GbR>' not in build_dunning_html(_plain_notice(), names)
    pages = _dunning_pages(names)
    assert len(pages) == 25
    for number, page in enumerate(pages, 1):
        assert f'An Eigentümer {number} & Söhne <GbR> Weg {number} <{number}>' in page
        assert page.count('Sehr geehrte/r alle 25 Eigentümer,') == 1 and 'Gesamtbetrag 100,00 EUR' in page


@pytest.mark.no_db
def test_owner_dunning_pdf_names_the_community_and_its_representative():
    from app.services.dunning_pdf import DunningDisplayNames

    text = _dunning_pdf_text(DunningDisplayNames(person_name='Erika Meier', weg_property='Gartenstraße 5, 10115 Berlin',
                                                 organization_name='Hausverwaltung Nord GmbH'))
    assert 'Gemeinschaft der Wohnungseigentümer Gartenstraße 5, 10115 Berlin' in text
    assert 'vertreten durch Hausverwaltung Nord GmbH' in text
    assert text.index('Gemeinschaft der Wohnungseigentümer') < text.index('vertreten durch') < text.index('Sehr geehrte')


@pytest.mark.no_db
def test_owner_dunning_pdf_keeps_long_and_special_character_names_whole():
    from app.services.dunning_pdf import DunningDisplayNames

    representative = 'Müller & Söhne Hausverwaltung <Nord> ' + 'Immobilienmanagement ' * 12 + 'GmbH & Co. KG'
    property_designation = 'Wohnanlage Am Kaiserlichen Schlossgarten, ' * 3 + 'Gartenstraße 5, 10115 Berlin'
    text = _dunning_pdf_text(DunningDisplayNames(person_name='Erika Meier', weg_property=property_designation,
                                                 organization_name=representative))
    assert f'Gemeinschaft der Wohnungseigentümer {property_designation}' in text
    assert f'vertreten durch {representative}' in text


@pytest.mark.no_db
def test_dunning_pdf_without_the_frozen_creditor_names_neither_community_nor_representative():
    """A tenant notice, and any notice issued before the creditor was frozen, keeps its wording."""
    from app.services.dunning_pdf import DunningDisplayNames

    text = _dunning_pdf_text(DunningDisplayNames(person_name='Anna Beispiel', property_name='Musterstraße 1',
        unit_label='unit1', bank_iban='DE75512108001245126199', bank_bic='HELADEFF', bank_name='Musterbank'))
    assert 'Gemeinschaft der Wohnungseigentümer' not in text and 'vertreten durch' not in text
    assert 'Gläubiger' not in text


@pytest.mark.parametrize('payment_type', ['KALTMIETE', 'NK_VORAUSZAHLUNG'])
def test_dunning_pdf_names_only_the_stored_interest_start_in_mixed_snapshot_rows(payment_type):
    from types import SimpleNamespace
    from app.services.dunning_pdf import build_dunning_html
    legacy = {'payment_type': payment_type, 'period_year': 2026, 'period_month': 4,
        'due_date': '2026-04-07', 'days': 1, 'principal': '100.00', 'interest': '0.02'}
    notice = SimpleNamespace(level=1, issue_date=date(2026, 4, 8), due_date=date(2026, 4, 22),
        principal_amount=Decimal('200.00'), fee_amount=Decimal('0'), total_amount=Decimal('200.04'),
        interest_amount=Decimal('0.04'), included_items=[], interest_snapshot={
            'base_interest_rate': '2.50', 'annual_rate': '7.50', 'reference_date': '2026-04-08',
            'items': [legacy, {**legacy, 'interest_start': '2026-04-08'}]})
    html = build_dunning_html(notice)
    assert html.count('Zinsbeginn: 08.04.2026') == 1


def test_register_extract_labels_meeting_date_before_the_preserved_entry_date():
    html = recipient_documents()['register']
    assert html.index('Datum der Versammlung') < html.index('Eingetragen am')
    with pdfplumber.open(BytesIO(render_pdf(html))) as pdf:
        text = " ".join(page.extract_text() or '' for page in pdf.pages)
    assert '15.06.2026' in text
    assert '01.11.2026' in text
    assert text.index('15.06.2026') < text.index('01.11.2026')
    assert 'Gemeinschaftsraum' in text


def _plan_pdf_text(start, end):
    """The text of the rendered PDF of a one-owner plan, whitespace collapsed (#751)."""
    from app.models.economic_plan import EconomicPlan
    from app.models.economic_plan_line import EconomicPlanLine
    from app.services.wirtschaftsplan_pdf import build_wirtschaftsplan_html, WirtschaftsplanDisplayNames

    plan = EconomicPlan(plan_year=start.year, period_start=start, period_end=end,
                        snapshot_sha256="c" * 64, engine_version="m4.1.0")
    lines = [
        EconomicPlanLine(line_type="PLANNED_COST", label="Hausmeister", sort_order=0, planned_amount=Decimal("3000.00")),
        EconomicPlanLine(line_type="OWNER_ADVANCE", owner_profile_id=UUID(int=1), sort_order=1,
                         planned_amount=Decimal("3000.00"), monthly_amount=Decimal("1000.00")),
    ]
    html = build_wirtschaftsplan_html(plan, lines, WirtschaftsplanDisplayNames())
    with pdfplumber.open(BytesIO(render_pdf(html))) as pdf:
        return " ".join(" ".join(page.extract_text() or "" for page in pdf.pages).split())


@pytest.mark.no_db
@pytest.mark.parametrize("start,end", [
    (date(2025, 7, 1), date(2025, 9, 30)),
    (date(2025, 7, 1), date(2025, 7, 31)),
    (date(2025, 1, 1), date(2025, 11, 30)),
    (date(2025, 11, 1), date(2026, 1, 31)),
    # Twelve calendar months touched and twelve rates, but not a year: 11,5 months.
    (date(2026, 3, 15), date(2027, 2, 28)),
    # The day before the anniversary is the last day of a year, not the one before it.
    (date(2026, 1, 1), date(2026, 12, 30)),
])
def test_the_plan_pdf_of_a_plan_shorter_than_twelve_months_does_not_call_its_amounts_a_year(start, end):
    text = _plan_pdf_text(start, end)
    assert "Planbetrag (Zeitraum)" in text
    assert "Vorschuss im Zeitraum" in text
    assert "Jahr" not in text


@pytest.mark.no_db
@pytest.mark.parametrize("start,end", [
    (date(2026, 1, 1), date(2026, 12, 31)),
    (date(2026, 7, 1), date(2027, 6, 30)),
    (date(2026, 7, 15), date(2027, 7, 14)),
    (date(2024, 2, 29), date(2025, 2, 28)),
])
def test_the_plan_pdf_of_a_twelve_month_plan_still_calls_its_amounts_a_year(start, end):
    text = _plan_pdf_text(start, end)
    assert "Planbetrag (Jahr)" in text
    assert "Jahresvorschuss" in text
    assert "Zeitraum" not in text.replace("Planzeitraum", "")
