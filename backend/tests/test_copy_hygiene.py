"""German text that the backend writes is spelled with umlauts and ß (#50, #637), and refusals are German (#643).

A transliterated spelling ("Faelligkeit", "Zufuehrung", "Eigentuemer") in a PDF, a statement line, a deadline
or a mail reads as a defect to a user. The frontend has its own guard (`frontend/src/lib/copyHygiene.test.ts`);
this test reads the same word list, `frontend/src/lib/transliteratedSpellings.json`, and scans the texts the
backend writes: the PDF renderers (`services/*_pdf.py`), the engine labels (`engine/*.py`), the services that
write statement lines and refusals, and the German mail templates.

A source file is read as a syntax tree. Its text is every string constant that is not a docstring and that reads
as text: it holds a space or markup, or it is a capitalised word (also hyphenated or with a trailing mark). Enum values (`UMLAGEFAEHIG`), snapshot keys
(`subtotal_umlagefaehig`) and URL paths keep their ASCII form and are not text in this sense. A file of other
open work is in ``EXEMPT`` with its reason; an entry whose file no longer has a hit fails, so it is removed with
the fix.
"""
import ast
import json
import re
from io import BytesIO
from pathlib import Path

import pdfplumber
import pytest

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "backend" / "app"
WORDS = json.loads((ROOT / "frontend" / "src" / "lib" / "transliteratedSpellings.json").read_text(encoding="utf-8"))
TRANSLITERATED = re.compile("|".join(WORDS))

SERVICES_WITH_TEXT = ("weg_settlement_service.py", "settlement_service.py", "economic_plan_service.py")
SCANNED = sorted([*APP.glob("services/*_pdf.py"), *APP.glob("engine/*.py"), *(APP / "services" / name for name in SERVICES_WITH_TEXT)])
TEMPLATES = sorted((APP / "mail" / "templates" / "de").iterdir())

# Files whose text another open change owns; they are scanned again as soon as that change has landed.
EXEMPT = {
    "services/weg_jahresabrechnung_pdf.py": "the WEG annual statement PDF is rewritten by the open change of #916 (PR #1059)",
    "engine/weg.py": "the WEG engine is rewritten by the open change of #916 (PR #1059)",
}


def _is_text(value: str) -> bool:
    """A constant that a person reads, not a code, a key or a path."""
    if re.fullmatch(r"[A-Z0-9_]+", value) or re.fullmatch(r"[a-z0-9_./:?=#&-]+", value):
        return False
    # One capitalised word reads as text, also with a trailing mark ("Rueckstand:") or joined to more words by a
    # hyphen ("Eigentuemer-Historie"); a lowercase word stays a code or a key.
    return bool(re.search(r"[\s<]", value)) or bool(re.fullmatch(r"[A-ZÄÖÜ][a-zäöüß]+(?:-[A-Za-zÄÖÜäöüß]+)*[:;,.!?)]*", value))


def _docstrings(tree: ast.AST) -> set[int]:
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                found.add(id(first.value))
    return found


def transliterated_text(source: str) -> list[tuple[int, str]]:
    """Line and text of every transliterated string constant of a Python source."""
    tree = ast.parse(source)
    skip = _docstrings(tree)
    return sorted((node.lineno, node.value.strip()[:100]) for node in ast.walk(tree)
                  if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip
                  and _is_text(node.value) and TRANSLITERATED.search(node.value))


def transliterated_template_lines(text: str) -> list[int]:
    """Lines of a template that carry a transliterated spelling outside its placeholders and links."""
    text = re.sub(r"\{\{.*?\}\}|\{%.*?%\}|\{#.*?#\}|https?://\S+|(?:href|src)=\"[^\"]*\"", lambda m: re.sub(r"[^\n]", " ", m.group()), text, flags=re.S)
    return [number for number, line in enumerate(text.splitlines(), 1) if TRANSLITERATED.search(line)]


@pytest.mark.no_db
@pytest.mark.parametrize("path", [path for path in SCANNED if str(path.relative_to(APP)) not in EXEMPT], ids=lambda path: str(path.relative_to(APP)))
def test_the_text_a_source_file_writes_is_spelled_with_umlauts(path):
    found = transliterated_text(path.read_text(encoding="utf-8"))
    assert not found, [f"{path.relative_to(ROOT)}:{line} {text!r}" for line, text in found]


@pytest.mark.no_db
@pytest.mark.parametrize("path", TEMPLATES, ids=lambda path: path.name)
def test_a_german_mail_template_is_spelled_with_umlauts(path):
    lines = transliterated_template_lines(path.read_text(encoding="utf-8"))
    assert not lines, [f"{path.relative_to(ROOT)}:{line}" for line in lines]


@pytest.mark.no_db
@pytest.mark.parametrize("name,reason", sorted(EXEMPT.items()))
def test_an_exempt_file_still_has_the_spelling_its_open_change_will_fix(name, reason):
    assert reason and transliterated_text((APP / name).read_text(encoding="utf-8")), f"{name} is clean: remove its entry"


@pytest.mark.no_db
@pytest.mark.parametrize("source,count", [
    ('label = "Zufuehrung Erhaltungsruecklage"', 1),
    ('f"<td>Hauptforderung (Summe Rueckstaende)</td>{x}"', 1),
    ('note = "nicht umlagefaehig"', 1),
    ('title = "Maerz"', 1),
    ('label = "Rueckstand:"', 1),
    ('label = "Eigentuemer-Historie"', 1),
    ('label = "Snapshot-Pruefsumme"', 1),
    ('"""Zufuehrung in a docstring is not read."""\nx = 1', 0),
    ('x = "UMLAGEFAEHIG"\ny = "subtotal_umlagefaehig"\nz = "/passwort-zuruecksetzen"', 0),
    ('label = "Zuführung Erhaltungsrücklage"', 0),
])
def test_the_scan_reads_text_and_leaves_codes_keys_and_paths(source, count):
    assert len(transliterated_text(source)) == count


@pytest.mark.no_db
def test_the_scan_reads_a_template_but_not_its_placeholders_or_links():
    assert transliterated_template_lines("Hallo,\nbitte bestaetigen Sie die Adresse.\n") == [2]
    assert transliterated_template_lines('<a href="https://x.example/email/bestaetigen?token={{ token }}">Link</a>') == []


# --- cost category labels: the seed of migration 0005 stores nine of them with ASCII spellings --------------------

SEEDED = {  # code -> the label a user reads (hand-written, not read from the implementation)
    "GRUNDSTEUER": "Grundsteuer / öffentliche Lasten", "ENTWAESSERUNG": "Entwässerung / Abwasser",
    "MUELLBESEITIGUNG": "Müllbeseitigung", "STRASSENREINIGUNG": "Straßenreinigung", "GEBAEUDEREINIGUNG": "Gebäudereinigung",
    "GEBAEUDEVERSICHERUNG": "Gebäudeversicherung", "EIGENTUEMERVERSAMMLUNG": "Eigentümerversammlung",
    "BANKGEBUEHREN": "Bankgebühren WEG-Konto", "ERHALTUNGSRUECKLAGE": "Erhaltungsrücklage / Instandhaltungsrücklage",
}


@pytest.mark.no_db
def test_a_label_that_is_not_one_of_the_nine_shows_as_stored():
    from app.models.cost_category import category_display_label

    assert category_display_label("Kaltwasser") == "Kaltwasser"
    assert category_display_label("Bankgebühren eines anderen Kontos") == "Bankgebühren eines anderen Kontos"
    assert [category_display_label(stored) for stored in ("Muellbeseitigung", "Strassenreinigung")] == ["Müllbeseitigung", "Straßenreinigung"]


@pytest.mark.no_db
def test_a_plan_line_keeps_its_cost_group_whichever_spelling_its_note_was_frozen_with():
    """A calculated plan line keeps its group only in its note: the engine's "nicht umlagefähig" and the ASCII note of a plan frozen before #637."""
    from decimal import Decimal
    from types import SimpleNamespace

    from app.services.economic_plan_service import EconomicPlanService

    def line(note):
        return SimpleNamespace(line_type="PLANNED_COST", cost_category_id=None, cost_category_code="SONSTIGE", label="Position",
                               planned_amount=Decimal("100.00"), distribution_key="MEA", cost_group=None, note=note)

    original = SimpleNamespace(snapshot_payload=None, reserve_contribution_total=Decimal("0.00"))
    draft = EconomicPlanService._correction_inputs(original, [line("nicht umlagefähig"), line("nicht umlagefaehig"), line("")])
    assert [row["cost_group"] for row in draft["draft_inputs"]["planned_costs"]] == [
        "NICHT_UMLAGEFAEHIG", "NICHT_UMLAGEFAEHIG", "UMLAGEFAEHIG"]


async def test_the_cost_form_offers_the_categories_with_umlauts(client_a_admin):
    labels = {row["code"]: row["label"] for row in (await client_a_admin.get("/api/cost-categories")).json()}
    assert {code: labels[code] for code in SEEDED} == SEEDED
    assert [label for label in labels.values() if TRANSLITERATED.search(label)] == []


async def test_the_statement_lines_and_pdf_show_the_category_with_umlauts(client_a_admin):
    """Gebäudeversicherung 600,00 EUR of a tenant statement reads with ä on the statement page and in its PDF."""
    from tests.financial_coverage_helpers import attest_fixture
    from tests.settlement_period_support import create, period_property, statement

    api = client_a_admin
    data = await period_property(api, month=4)
    category = next(row for row in (await api.get("/api/cost-categories")).json() if row["code"] == "GEBAEUDEVERSICHERUNG")
    cost = await create(api, "/api/cost-entries", {
        "property_id": data["property"]["id"], "cost_category_id": category["id"], "invoice_date": "2026-04-01",
        "service_period_from": "2026-01-01", "service_period_to": "2026-12-31", "gross_amount": "600.00",
        "tenant_distribution_key": "WOHNFLAECHE", "tenant_apportionable": "UMLAGEFAEHIG"})
    assert (await api.post(f"/api/cost-entries/{cost['id']}/confirm")).status_code == 200
    run = await create(api, "/api/settlements", {**statement(data, "2026-01-01", "2026-12-31"),
        "advance_payments_total": "0.00", "heating_advance_payments_total": "0.00"})
    await attest_fixture(api, "settlement", run["id"], {
        "advance_payments_total": "0.00", "advance_payments_source": "MANUAL",
        "heating_advance_payments_total": "0.00", "heating_advance_payments_source": "MANUAL"})
    computed = (await api.post(f"/api/settlements/{run['id']}/compute", json={})).json()
    cost_lines = [line for line in computed["lines"] if line["cost_category_code"] == "GEBAEUDEVERSICHERUNG"]
    assert cost_lines and {line["label"] for line in cost_lines} == {"Gebäudeversicherung"}
    assert (await api.post(f"/api/settlements/{run['id']}/finalize", json={})).status_code == 200
    pdf = await api.get(f"/api/settlements/{run['id']}/pdf")
    assert pdf.status_code == 200, pdf.text
    with pdfplumber.open(BytesIO(pdf.content)) as document:
        text = " ".join(" ".join((page.extract_text() or "").split()) for page in document.pages)
    assert "Gebäudeversicherung" in text and "Umlageschlüssel" in text and "Summe umlagefähige Kosten" in text
    assert re.findall("|".join(WORDS), text) == []


# --- a refusal is written in German, where it is raised (#643) ------------------------------------------------------
#
# A refusal is the `detail` of an HTTPException (and of its subclasses), the `message` of a problem, or the text of an
# exception that a route forwards. The scan reads them from the syntax tree. A text is German when it has no English
# function word and either an umlaut, ß, „ or a German function word; a bare code is not German. Where a refusal takes
# its text from elsewhere (a helper, `str(exc)`), ``FORWARDS`` names that source; a source that is not listed fails.
# ``BASELINE`` counts the English refusals that are left, per file: a new one fails, and a translated one fails until
# its file's count is lowered.

GERMAN_WORDS = frozenset("""
alle allen aller alles als am auch auf aus bei beim bereits bis bitte damit das dass dem den der des die diese diesem
diesen dieser dieses durch ein eine einem einen einer eines es für gegen gibt haben hat im ins ist jede jeder jedes
kann kein keine keinem keinen keiner können mit muss müssen nach nicht noch nur oder ohne schon sich sie sind soll
sollen um und von vor vom war wenn werden wird worden wurde wurden zu zum zur zwischen über unter
fehlt falsche leere leeres unbekannte
""".split())
ENGLISH_WORDS = frozenset("""
a after already and another any are as be been before being by can cannot could do does did each for found from has
have had here if into invalid is it its linked missing must no not of on only or required requires should that the
their there these this those to unavailable when which while who whose with without would
""".split())
HTTP_ERRORS = ("HTTPException", "StarletteHTTPException")
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)

_MIMIC = "the framework's own answer for a page that does not exist here"
_CAUGHT = "caught at once and answered in German"
KEPT_ENGLISH = {  # (file, text) -> why it stays English
    ("main.py", "Not Found"): _MIMIC,
    ("api/setup.py", "Not Found"): _MIMIC,
    ("api/setup.py", "Method Not Allowed"): _MIMIC,
    ("api/signup.py", "Not Found"): _MIMIC,
    ("api/signup.py", "Method Not Allowed"): _MIMIC,
    ("engine/bank_import.py", "unexpected date format"): _CAUGHT,
    ("engine/bank_import.py", "exactly one date required"): _CAUGHT,
    ("engine/bank_import.py", "invalid date format"): _CAUGHT,
    ("services/sepa_export.py", "Identifiers must use 1–35 SEPA characters, without leading/trailing or repeated slashes"):
        "only request validators call it; the client shows its own sentence for a 422",
}

_PASSED_ON: tuple[str, ...] = ()  # the detail of another refusal, scanned where that one is written
_TENANT_ENGINE = ("engine/settlement.py", "engine/distribution.py", "engine/periods.py", "engine/rounding.py",
                  "engine/person_days.py", "engine/heating_settlement.py", "engine/heizkosten.py")
_WEG_ENGINE = ("engine/weg.py", "engine/distribution.py", "engine/periods.py", "engine/rounding.py",
               "engine/vermoegensbericht.py")
_PLAN_ENGINE = ("engine/wirtschaftsplan.py", "engine/distribution.py", "engine/periods.py", "engine/rounding.py")
_SEPA = ("services/sepa_service.py", "services/sepa_export.py", "core/iban.py")
_PERIOD = ("engine/periods.py::validate_settlement_period",)
_RESERVE = "services/reserve_ledger_service.py::"
_WEG = "services/weg_settlement_service.py::"
# (file::function, computed expression) -> where its text is written. A source is `file.py` (what it raises),
# `file.py::name` (a constant, or what a function returns and raises) or `file.py::owner.part` (the argument `part`
# of every call of a function or class, or the local `part` of a function).
FORWARDS: dict[tuple[str, str], tuple[str, ...]] = {
    ("api/bank_accounts.py::clean_iban", "refusal.message"): ("engine/bank_account_iban.py::IbanRefusal.message",),
    ("api/bank_accounts.py::import_bank_statement", "str(exc)"): (
        "engine/bank_import.py", "services/bank_import_service.py::import_statement"),
    ("api/economic_plans.py::_committed_refusal", "refused.detail"): _PASSED_ON,
    ("api/leases.py::create_lease", "str(exc)"): ("engine/deposit.py",),
    ("api/leases.py::update_lease", "str(exc)"): ("engine/deposit.py",),
    ("api/meetings.py::meeting_invitation_pdf", "str(exc)"): ("services/meeting_pdf.py",),
    ("api/ownership.py::_correction_refusal", "message"): ("api/ownership.py::_correction_refusal.message",),
    ("api/password_reset.py::handle", "error.detail"): _PASSED_ON,
    ("api/payments.py::reverse_payment", "payout_reversal_refusal()"): (_RESERVE + "payout_reversal_refusal",),
    ("api/property_knowledge.py::query_property_knowledge_endpoint", "exc.code"): (
        "services/property_knowledge_service.py::query_property_knowledge",),
    ("api/property_knowledge.py::query_property_knowledge_endpoint", "str(exc)"): (
        "services/property_knowledge_service.py::query_property_knowledge",),
    ("api/settlements.py::to_member", "str(exc.detail)"): _PASSED_ON,
    ("api/user_invitations.py::handle", "error.detail"): _PASSED_ON,
    ("api/users.py::refusal", "detail"): ("api/users.py::refusal.detail",),
    ("api/users.py::admit_address_attempt", "wait_detail"): ("api/users.py::admit_address_attempt.wait_detail",),
    ("api/users.py::wait_response", "wait_detail"): ("api/users.py::wait_response.wait_detail",),
    ("api/weg_settlements.py::_reduce_reserve_contribution", "contribution_reduction_limit()"): (
        _RESERVE + "contribution_reduction_limit",),
    ("api/weg_settlements.py::_reduce_reserve_contribution", "take_back_refusal()"): (_RESERVE + "take_back_refusal",),
    ("core/database_refusal.py::database_refusal", "refusal.message"): ("core/database_refusal.py::Refusal.message",),
    ("core/uploads.py::require_upload_size", "decision.message"): ("core/quotas.py::check_quota.messages",),
    ("engine/distribution.py::refusal", "str(self)"): ("engine/distribution.py",),
    ("repositories/weg_payment_year_repo.py::payment_record", "refusal_detail()"): (
        "engine/payment_refusals.py::refusal_detail",),
    ("services/ai_settings_service.py::write_settings", "confirmation_required_message()"): (
        "services/ai_settings_service.py::confirmation_required_message",),
    ("services/declaration_import_service.py::require_declaration_import_enabled", "declaration_import_blocker()"): (
        "services/ai_settings_service.py::declaration_import_blocker",),
    ("services/document_mail_service.py::render", "str(exc)"): ("services/meeting_pdf.py",),
    ("services/document_mail_service.py::send", "str(exc)"): (
        "services/mail_service.py::validate_configuration", "services/mail_service.py::validate_address"),
    ("services/dunning_service.py::_engine_result", "str(exc)"): ("engine/dunning.py",),
    ("services/economic_plan_service.py::_compute_engine", "_share_sum_refusal()"): (
        "services/economic_plan_service.py::_share_sum_refusal",),
    ("services/economic_plan_service.py::_compute_engine", "exc"): _PLAN_ENGINE,
    ("services/economic_plan_service.py::_discard_result", "detail"): (
        "services/economic_plan_service.py::_discard_result.detail",),
    ("services/economic_plan_service.py::create_draft", "str(exc)"): _PERIOD,
    ("services/hausgeld_booking_service.py::_error", "message"): ("services/hausgeld_booking_service.py::_error.message",),
    ("services/lease_rent_change_service.py::calculate_index", "str(exc)"): ("engine/index_rent.py",),
    ("services/master_import_service.py::apply", "projected['errors']"): ("services/master_import_service.py::error.message",),
    ("services/master_import_service.py::error", "message"): ("services/master_import_service.py::error.message",),
    ("services/master_import_service.py::parse_csv", "str(exc)"): ("services/master_import_service.py",),
    ("services/organization_import_service.py::refuse", "message"): ("services/organization_import_service.py::refuse.message",),
    ("services/organization_import_service.py::refuse_database_error", "message"): (
        "services/organization_import_service.py::refuse_database_error.message",),
    ("services/payment_service.py::_owner_charges", "_ownership_refusal()"): ("services/payment_service.py::_ownership_refusal",),
    ("services/payment_service.py::payment_unit_error", "message"): ("services/payment_service.py::payment_unit_error.message",),
    ("services/payment_service.py::record_blocks", "error.detail"): _PASSED_ON,
    ("services/quota_service.py::require_quota", "decision.message"): ("core/quotas.py::check_quota.messages",),
    ("services/reserve_ledger_service.py::_reduce", "contribution_reduction_limit()"): (
        _RESERVE + "contribution_reduction_limit",),
    ("services/reserve_ledger_service.py::read_with_record", "refusal_detail()"): ("engine/payment_refusals.py::refusal_detail",),
    ("services/reserve_ledger_service.py::require_evidence", "_adjustment_exceeds_withdrawals()"): (
        _RESERVE + "_adjustment_exceeds_withdrawals",),
    ("services/reserve_ledger_service.py::require_payout_reversal", "payout_reversal_refusal()"): (
        _RESERVE + "payout_reversal_refusal",),
    ("services/reserve_ledger_service.py::take_back", "take_back_refusal()"): (_RESERVE + "take_back_refusal",),
    ("services/sepa_export.py::render_sepa", "error"): _SEPA,
    ("services/sepa_service.py::create_mandate", "str(error)"): _SEPA,
    ("services/sepa_service.py::prepare", "str(error)"): _SEPA,
    ("services/sepa_service.py::save_creditor", "str(error)"): _SEPA,
    ("services/settlement_service.py::_engine_refusals", "exc"): _TENANT_ENGINE,
    ("services/settlement_service.py::_engine_refusals", "refusal()"): ("engine/distribution.py",),
    ("services/settlement_service.py::_engine_refusals", "str(exc)"): ("engine/person_days.py",),
    ("services/settlement_service.py::_group_member_refusals", "exc.detail"): _PASSED_ON,
    ("services/settlement_service.py::_group_member_refusals", "str(exc.detail)"): _PASSED_ON,
    ("services/settlement_service.py::_validate_period", "str(exc)"): _PERIOD,
    ("services/settlement_service.py::create_batch", "errors[0][1]"): _PASSED_ON,
    ("services/settlement_service.py::discard_draft", "discard_restriction()"): _PASSED_ON,
    ("services/visual_extract_service.py::create", "error.detail"): _PASSED_ON,
    ("services/weg_dunning_fee_service.py::_refused", "message"): ("services/weg_dunning_fee_service.py::_refused.message",),
    (_WEG + "_compute_report_engine", "exc"): _WEG_ENGINE,
    (_WEG + "_compute_weg_engine", "exc"): _WEG_ENGINE,
    (_WEG + "_compute_weg_engine", "_cost_cap_refusal()"): (_WEG + "_cost_cap_refusal",),
    (_WEG + "_compute_weg_engine", "_levy_owner_refusal()"): (_WEG + "_levy_owner_refusal",),
    (_WEG + "_compute_weg_engine", "_owner_overlap_refusal()"): (_WEG + "_owner_overlap_refusal",),
    (_WEG + "_compute_weg_engine", "_share_sum_refusal()"): (_WEG + "_share_sum_refusal",),
    (_WEG + "_compute_weg_engine", "_sole_owner_share_refusal()"): (_WEG + "_sole_owner_share_refusal",),
    (_WEG + "create_weg_draft", "str(exc)"): _PERIOD,
    (_WEG + "delete_draft", "delete_restriction()"): _PASSED_ON,
    (_WEG + "delete_restriction", "correction_draft_ledger_message()"): (_WEG + "correction_draft_ledger_message",),
    ("services/weg_statement_resolution.py::_recipients_on", "_sole_owner_share_refusal()"): (
        "services/weg_statement_resolution.py::_sole_owner_share_refusal",),
    ("services/weg_statement_resolution.py::_recipients_on", "exc"): _WEG_ENGINE,
}

BASELINE: dict[str, int] = {  # English refusals left, per file under backend/app
    "api/accounting_scopes.py": 1,
    "api/auth.py": 3,
    "api/bank_accounts.py": 6,
    "api/cost_entries.py": 4,
    "api/dunning.py": 4,
    "api/economic_plans.py": 3,
    "api/extraction_revisions.py": 3,
    "api/financial_input_coverage.py": 5,
    "api/fristen.py": 1,
    "api/intake_batches.py": 2,
    "api/invoice_documents.py": 8,
    "api/leases.py": 10,
    "api/logical_documents.py": 4,
    "api/mandates.py": 10,
    "api/meetings.py": 3,
    "api/meters.py": 9,
    "api/organizations.py": 1,
    "api/owner_profiles.py": 1,
    "api/ownership.py": 5,
    "api/payments.py": 6,
    "api/persons.py": 3,
    "api/preconditions.py": 2,
    "api/properties.py": 8,
    "api/property_documents.py": 1,
    "api/property_knowledge.py": 3,
    "api/reports.py": 4,
    "api/sepa.py": 2,
    "api/settlements.py": 5,
    "api/tasks.py": 1,
    "api/units.py": 3,
    "api/users.py": 6,
    "api/vendors.py": 3,
    "api/weg_settlements.py": 9,
    "core/iban.py": 4,
    "core/live_principal.py": 4,
    "core/rbac.py": 1,
    "core/request_id.py": 1,
    "core/runtime_budget.py": 2,
    "core/tenant.py": 3,
    "core/uploads.py": 1,
    "engine/distribution.py": 10,
    "engine/dunning.py": 5,
    "engine/heating_settlement.py": 3,
    "engine/heizkosten.py": 18,
    "engine/index_rent.py": 9,
    "engine/periods.py": 9,
    "engine/rounding.py": 5,
    "engine/settlement.py": 5,
    "engine/vermoegensbericht.py": 1,
    "engine/weg.py": 30,
    "engine/wirtschaftsplan.py": 10,
    "repositories/document_ref_repo.py": 2,
    "repositories/dsgvo_repo.py": 2,
    "repositories/fristen_repo.py": 1,
    "repositories/pagination.py": 1,
    "repositories/property_knowledge_query_repo.py": 2,
    "services/access_coverage_service.py": 7,
    "services/accounting_scope_service.py": 13,
    "services/ai_settings_service.py": 2,
    "services/allocation_adoption_service.py": 4,
    "services/allocation_treatment_service.py": 3,
    "services/assignment_service.py": 2,
    "services/attachment_service.py": 16,
    "services/authorization_service.py": 9,
    "services/bank_import_service.py": 22,
    "services/context_decision_service.py": 3,
    "services/cost_entry_service.py": 33,
    "services/dashboard_kpi_service.py": 6,
    "services/datev_export.py": 5,
    "services/declaration_approval_service.py": 8,
    "services/declaration_import_service.py": 29,
    "services/declaration_review_service.py": 20,
    "services/document_allocation_service.py": 3,
    "services/dsgvo_service.py": 6,
    "services/dunning_batch_service.py": 6,
    "services/dunning_quarantine_service.py": 5,
    "services/dunning_scope_service.py": 5,
    "services/dunning_service.py": 23,
    "services/duplicate_comparison_service.py": 4,
    "services/economic_plan_service.py": 28,
    "services/exception_service.py": 5,
    "services/financial_computation_service.py": 2,
    "services/financial_input_policy.py": 5,
    "services/financial_scope_service.py": 20,
    "services/fristen_service.py": 5,
    "services/heating_input_service.py": 1,
    "services/history_source_access.py": 1,
    "services/idempotency_service.py": 2,
    "services/intake_service.py": 7,
    "services/invoice_document_service.py": 9,
    "services/invoice_processing_service.py": 2,
    "services/invoice_review_service.py": 2,
    "services/lease_rent_change_service.py": 14,
    "services/mandate_document_service.py": 14,
    "services/mandate_quarantine_service.py": 5,
    "services/master_creation_service.py": 13,
    "services/master_delete_service.py": 17,
    "services/master_import_service.py": 29,
    "services/meeting_service.py": 20,
    "services/payment_service.py": 50,
    "services/person_data_domain_service.py": 9,
    "services/person_source_access.py": 2,
    "services/property_data_domain_service.py": 13,
    "services/property_document_service.py": 11,
    "services/property_knowledge_service.py": 17,
    "services/property_master_service.py": 1,
    "services/property_source_admission_review_service.py": 13,
    "services/property_source_classification_service.py": 12,
    "services/report_service.py": 10,
    "services/scope_control_service.py": 2,
    "services/scope_payment_reconciliation_service.py": 3,
    "services/sepa_export.py": 10,
    "services/sepa_service.py": 28,
    "services/settlement_service.py": 26,
    "services/special_levy_service.py": 11,
    "services/task_service.py": 6,
    "services/user_preferences_service.py": 1,
    "services/visual_disclosure_service.py": 1,
    "services/visual_extract_service.py": 5,
    "services/weg_dunning_fee_service.py": 1,
    "services/weg_settlement_service.py": 27,
}


def is_german(text: str) -> bool:
    if re.fullmatch(r"[A-Z0-9_]+|[A-Za-z0-9]+(?:_[A-Za-z0-9]+)+", text):
        return False
    words = {word.lower() for word in re.findall(r"[^\W\d_]+", text)}
    return not words & ENGLISH_WORDS and bool(re.search("[äöüÄÖÜß„]", text) or words & GERMAN_WORDS)


def _name(node):
    return node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", None)


def _parameters(function):
    return [argument.arg for argument in (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs)]


class _Module:
    def __init__(self, rel, source):
        self.rel, self.tree = rel, ast.parse(source)
        self.nodes, self.parent = [self.tree], {}  # every node once, in the order of ast.walk
        for node in self.nodes:
            for child in ast.iter_child_nodes(node):
                self.parent[child] = node
                self.nodes.append(child)
        self.constants = {}
        for node in self.tree.body:
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value:
                for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    if isinstance(target, ast.Name):
                        self.constants[target.id] = node.value
        self.imports = {alias.asname or alias.name: (node.module[4:].replace(".", "/") + ".py", alias.name)
                        for node in self.nodes if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("app.")
                        for alias in node.names}

    def above(self, node):
        while node := self.parent.get(node):
            yield node

    def functions_around(self, node):
        return (above for above in self.above(node) if isinstance(above, _FUNCTIONS))

    def definition(self, name, kinds=_FUNCTIONS):
        found = next((node for node in self.nodes if isinstance(node, kinds) and node.name == name), None)
        assert found, f"{self.rel} has no {name}"
        return found


class RefusalScan:
    """The refusal texts of ``sources`` (path under `app/` -> Python source)."""

    def __init__(self, sources, forwards):
        self.modules = {rel: _Module(rel, source) for rel, source in sources.items()}
        self.texts = {}     # (file, line, column) -> the text; None for a code without a sentence
        self.computed = {}  # (file::function, expression) -> first line
        self.seen = set()   # expressions already read: locals refer to each other in many ways
        self.bound = {}     # function -> its bindings
        self.subclasses = self._http_subclasses()
        for module in self.modules.values():
            self._refusals(module)
        keys_done, sources_done = set(), set()
        while todo := [key for key in self.computed if key not in keys_done]:
            for key in todo:
                keys_done.add(key)
                for spec in forwards.get(key, ()):
                    if spec not in sources_done:
                        sources_done.add(spec)
                        self._source(spec)

    def english(self, kept):
        """file -> (line, text) of every refusal that is not German and not in ``kept``."""
        found = {}
        for (rel, line, _), text in sorted(self.texts.items()):
            if (text is None or not is_german(text)) and (rel, text) not in kept:
                found.setdefault(rel, []).append((line, text or "a code without a message"))
        return found

    # --- where refusals are written

    def _http_subclasses(self):
        names = set(HTTP_ERRORS)
        classes = [node for module in self.modules.values() for node in module.nodes if isinstance(node, ast.ClassDef)]
        while found := {node.name for node in classes
                        if node.name not in names and any(_name(base) in names for base in node.bases)}:
            names |= found
        return names - set(HTTP_ERRORS)

    def _refusals(self, module):
        for node in module.nodes:
            if isinstance(node, ast.Dict):  # a `message` is read wherever a dict is written
                for key, value in zip(node.keys, node.values):
                    if isinstance(key, ast.Constant) and key.value == "message":
                        self._read(module, value)
            elif isinstance(node, ast.ClassDef) and node.name in self.subclasses:
                for function in node.body:
                    if isinstance(function, ast.FunctionDef) and function.name == "__init__":
                        for default in function.args.defaults:
                            self._read(module, default)
            elif isinstance(node, ast.Call):
                name, keywords = _name(node.func), {keyword.arg: keyword.value for keyword in node.keywords}
                if name == "dict" and "message" in keywords:
                    self._read(module, keywords["message"])
                elif name == "JSONResponse" and isinstance(keywords.get("content"), ast.Dict):
                    for key, value in zip(keywords["content"].keys, keywords["content"].values):
                        if isinstance(key, ast.Constant) and key.value == "detail":
                            self._read(module, value)
                elif name in HTTP_ERRORS or name == "__init__" and self._initializes_http_error(module, node):
                    detail = keywords.get("detail") or (node.args[1] if len(node.args) > 1 else None)
                    if detail:
                        self._read(module, detail)
                elif name in self.subclasses:
                    for value in [*node.args, *(value for key, value in keywords.items() if key not in ("status_code", "headers"))]:
                        if not (isinstance(value, ast.Constant) and isinstance(value.value, int)):
                            self._read(module, value)

    def _initializes_http_error(self, module, call):
        return (isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Call)
                and _name(call.func.value.func) == "super"
                and any(isinstance(node, ast.ClassDef) and node.name in self.subclasses for node in module.above(call)))

    # --- what an expression can put into a refusal

    def _add(self, module, node, text):
        if text is None or re.search(r"[^\W\d_]", text.replace("{}", "")):
            self.texts[(module.rel, node.lineno, node.col_offset)] = text

    def _note(self, module, node, expression):
        function = next(module.functions_around(node), None)
        self.computed.setdefault((f"{module.rel}::{function.name}" if function else module.rel, expression), node.lineno)

    def _read(self, module, node, strict=True):
        """Record every text ``node`` writes. With ``strict``, a part that is written elsewhere is noted as computed."""
        if (node, strict) in self.seen:
            return
        self.seen.add((node, strict))

        def read(part, strict=strict):
            self._read(module, part, strict)

        match node:
            case ast.Constant(value=str()):
                self._add(module, node, node.value)
            case ast.Constant():
                pass
            case ast.IfExp():
                read(node.body), read(node.orelse)
            case ast.BoolOp() | ast.List() | ast.Tuple():
                for part in node.values if isinstance(node, ast.BoolOp) else node.elts:
                    read(part)
            case ast.Await():
                read(node.value)
            case ast.Lambda():
                read(node.body)
            case ast.GeneratorExp() | ast.ListComp():
                read(node.elt)
            case ast.JoinedStr() | ast.BinOp(op=ast.Add()):
                text, parts = self._template(module, node)
                self._add(module, node, text)
                for part in parts:
                    read(part)
            case ast.Dict():
                keys = [key.value if isinstance(key, ast.Constant) else key for key in node.keys]
                if "message" in keys:
                    read(node.values[keys.index("message")])
                elif not strict:
                    for value in node.values:
                        read(value)
                elif keys == ["code"]:
                    self._add(module, node, None)
                else:
                    for key, value in zip(node.keys, node.values):
                        if key is None:  # `{**detail}`
                            read(value)
            case ast.Name():
                self._read_name(module, node, strict)
            case ast.Subscript(value=ast.Name(id=name)) if isinstance(module.constants.get(name), ast.Dict):
                for value in module.constants[name].values:
                    read(value)
            case ast.Call(func=ast.Attribute(attr="join"), args=[items]):
                read(items)
            case ast.Call(func=ast.Attribute(value=receiver, attr="format" | "replace" | "strip" | "removesuffix")):
                read(receiver)
            case ast.Call(func=ast.Name(id="jsonable_encoder"), args=[value]):
                read(value)
            case _:
                if strict:  # a call is named by what it calls, anything else as written
                    call = isinstance(node, ast.Call) and _name(node.func) != "str"
                    self._note(module, node, f"{_name(node.func)}()" if call else ast.unparse(node))

    def _template(self, module, node, filled=frozenset()):
        """A composed string as a user reads it (with what local variables hold), and the parts that are a refusal of their own."""
        match node:
            case ast.Constant():
                return str(node.value), []
            case ast.JoinedStr():
                text, parts = "", []
                for value in node.values:
                    if isinstance(value, ast.Constant):
                        text += value.value
                        continue
                    caught = self._caught(module, value.value)
                    held = "" if caught else self._template(module, value.value, filled)[0]
                    text += held or "{}"
                    parts += caught
                return text, parts
            case ast.BinOp(op=ast.Add()):
                left, right = self._template(module, node.left, filled), self._template(module, node.right, filled)
                return left[0] + right[0], left[1] + right[1]
            case ast.IfExp():
                left, right = self._template(module, node.body, filled), self._template(module, node.orelse, filled)
                return f"{left[0]} {right[0]}", left[1] + right[1]
            case ast.Name(id=name) if name not in filled:
                function = next(module.functions_around(node), None)
                values = (function and self._assigned(module, function, name)) or []
                held = " ".join(self._template(module, value, filled | {name})[0] for value in values)
                return held.replace("{}", "").strip(), []
            case _:
                return "{}", [node]

    def _caught(self, module, value):
        """The parts of an f-string placeholder that carry the text of a caught exception (`{exc}`, `{str(exc)}`)."""
        caught = {node.name for node in module.above(value) if isinstance(node, ast.ExceptHandler) and node.name}
        match value:
            case ast.Name(id=name) if name in caught:
                return [value]
            case ast.Call(func=ast.Name(id="str"), args=[ast.Name(id=name)]) if name in caught:
                return [value]
            case ast.IfExp():
                branches = [(self._caught(module, node), node) for node in (value.body, value.orelse)]
                if not any(found for found, _ in branches):
                    return []
                return [part for found, node in branches for part in found or [node]]
            case _:
                return []

    def _read_name(self, module, node, strict):
        name = node.id
        for function in module.functions_around(node):
            if name in _parameters(function):
                # The parameter of an HTTP error's constructor is read at the calls of that class.
                own = function.name == "__init__" and getattr(module.parent[function], "name", None) in self.subclasses
                if strict and not own:
                    self._note(module, node, name)
                return
            if (values := self._assigned(module, function, name)) is not None:
                for value in values:
                    self._read(module, value, strict)
                return
        imported = module.imports.get(name)
        if name in module.constants:
            self._read(module, module.constants[name], strict)
        elif imported and imported[0] in self.modules:
            other = self.modules[imported[0]]
            self._read(other, other.constants[imported[1]], strict)
        elif strict:
            self._note(module, node, name)

    def _bindings(self, module, function):
        """name -> (expression, position in an unpacked row or None, whether it is iterated) of its bindings in ``function``."""
        if function in self.bound:
            return self.bound[function]
        found = self.bound[function] = {}
        for node in ast.walk(function):
            match node:
                case ast.Assign(targets=targets, value=value):
                    pairs, iterated = [(target, value) for target in targets], False
                case ast.AugAssign(target=target, value=value) | ast.NamedExpr(target=target, value=value):
                    pairs, iterated = [(target, value)], False
                case ast.AnnAssign(target=target, value=value) if value:
                    pairs, iterated = [(target, value)], False
                case (ast.For(target=target, iter=value) | ast.AsyncFor(target=target, iter=value)
                      | ast.comprehension(target=target, iter=value)):
                    pairs, iterated = [(target, value)], True
                case ast.Call(func=ast.Attribute(value=ast.Name(id=held), attr="append" | "extend"), args=[value]):
                    pairs, iterated = [(ast.Name(id=held), value)], False
                case _:
                    continue
            for target, value in pairs:
                if isinstance(target, ast.Name):
                    found.setdefault(target.id, []).append((value, None, iterated))
                elif isinstance(target, (ast.Tuple, ast.List)):
                    for position, element in enumerate(target.elts):
                        if isinstance(element, ast.Name):
                            found.setdefault(element.id, []).append((value, position, iterated))
        return found

    def _items(self, module, function, value, followed):
        """The members of a literal container, also of one that a local or a constant holds."""
        match value:
            case ast.Tuple() | ast.List():
                return value.elts
            case ast.Dict():
                return value.values
            case ast.Subscript(value=ast.Name(id=name)) | ast.Name(id=name) if name not in followed:
                followed.add(name)
                held = self._assigned(module, function, name, followed)
                held = held or ([module.constants[name]] if name in module.constants else [])
                return [item for container in held for item in self._items(module, function, container, followed)]
            case _:
                return []

    def _assigned(self, module, function, name, followed=None):
        """Every expression that binds ``name`` inside ``function``, or None when it is not bound there."""
        bindings = self._bindings(module, function).get(name)
        if bindings is None:
            return None
        followed = {name} if followed is None else followed
        values = []
        for value, position, iterated in bindings:
            if position is None:
                values += (self._items(module, function, value, followed) if iterated else []) or [value]
            elif isinstance(value, ast.Tuple) and not iterated:
                values.append(value.elts[position])
            else:
                rows = self._items(module, function, value, followed)
                values += [row.elts[position] for row in rows if isinstance(row, ast.Tuple)] or [value]
        return [value for value in values if not (isinstance(value, ast.Constant) and value.value is None)]

    # --- the sources ``FORWARDS`` names

    def _source(self, spec):
        path, _, name = spec.partition("::")
        module = self.modules[path]
        if not name:
            self._raised(module, module.tree)
        elif name in module.constants:
            self._read(module, module.constants[name], False)
        elif "." not in name:
            function = module.definition(name)
            self._raised(module, function)
            for node in ast.walk(function):
                if isinstance(node, ast.Return) and node.value:
                    self._read(module, node.value, False)
        else:
            self._source_part(module, spec, *name.split("."))

    def _source_part(self, module, spec, owner, part):
        definition = module.definition(owner, (*_FUNCTIONS, ast.ClassDef))
        if isinstance(definition, ast.ClassDef):
            parameters = [node.target.id for node in definition.body if isinstance(node, ast.AnnAssign)]
        else:
            parameters = [parameter for parameter in _parameters(definition) if parameter not in ("self", "cls")]
        if part not in parameters:  # a local of the function
            values = self._assigned(module, definition, part)
            assert values, f"{spec}: no such parameter or local"
            for value in values:
                self._read(module, value, False)
            return
        if not isinstance(definition, ast.ClassDef):
            for parameter, default in zip(reversed(definition.args.args), reversed(definition.args.defaults)):
                if parameter.arg == part:
                    self._read(module, default)
        calls = [(other, call) for other in self.modules.values()
                 if other is module or other.imports.get(owner) == (module.rel, owner)
                 for call in other.nodes if isinstance(call, ast.Call) and _name(call.func) == owner]
        assert calls, f"{spec}: nothing calls it"
        for other, call in calls:
            keywords = {keyword.arg: keyword.value for keyword in call.keywords}
            index = parameters.index(part)
            value = keywords.get(part) or (call.args[index] if len(call.args) > index else None)
            if value:
                self._read(other, value)

    def _raised(self, module, root):
        """The texts of the exceptions raised in ``root``; a request validator's answer is the client's own sentence (422)."""
        for node in ast.walk(root):
            if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
                call = node.exc
                if _name(call.func) in HTTP_ERRORS or _name(call.func) in self.subclasses:
                    continue  # read where refusals are written
            elif isinstance(node, ast.Call) and _name(node.func) == "__init__" and not self._initializes_http_error(module, node):
                call = node  # the text an exception class gives its base
            else:
                continue
            if any("validator" in ast.unparse(decorator) for above in module.functions_around(node)
                   for decorator in above.decorator_list):
                continue
            for value in [*call.args, *(keyword.value for keyword in call.keywords)]:
                if isinstance(value, (ast.Constant, ast.JoinedStr, ast.BinOp, ast.IfExp, ast.Name)):
                    self._read(module, value, False)


@pytest.fixture(scope="module")
def refusals():
    sources = {path.relative_to(APP).as_posix(): path.read_text(encoding="utf-8") for path in sorted(APP.rglob("*.py"))}
    return RefusalScan(sources, FORWARDS)


@pytest.mark.no_db
def test_the_english_refusals_left_in_a_file_match_the_baseline(refusals):
    found = refusals.english(KEPT_ENGLISH)
    wrong = [f"{file}: {len(found.get(file, ()))} English, BASELINE says {BASELINE.get(file, 0)}"
             + "".join(f"\n    {line}: {text!r}" for line, text in found.get(file, ()))
             for file in sorted({*found, *BASELINE}) if len(found.get(file, ())) != BASELINE.get(file, 0)]
    assert not wrong, ("A refusal is written in German where it is raised. More than the baseline: translate the new text. "
                       "Fewer: lower BASELINE.\n" + "\n".join(wrong))


@pytest.mark.no_db
def test_every_computed_refusal_names_where_its_text_is_written(refusals):
    missing = [f"{key} at line {line}" for key, line in refusals.computed.items() if key not in FORWARDS]
    assert not missing, "Add the source of the text to FORWARDS:\n" + "\n".join(missing)
    stale = sorted(set(FORWARDS) - set(refusals.computed))
    assert not stale, f"No refusal computes these any more, remove them from FORWARDS: {stale}"


@pytest.mark.no_db
def test_every_text_kept_in_english_is_still_written(refusals):
    written = {(file, text) for (file, _, _), text in refusals.texts.items()}
    assert not sorted(set(KEPT_ENGLISH) - written), "remove the entries from KEPT_ENGLISH"


@pytest.mark.no_db
@pytest.mark.parametrize("text,german", [
    ("Einheit nicht gefunden.", True),
    ("Leere CAMT-Datei.", True),
    ("Der Wert „{}“ ist kein gültiger Betrag.", True),
    ("Unit not found", False),
    ("WEG-Jahresabrechnung requires a linked economic_plan (Soll-Quelle)", False),
    ("Eigentümer not found", False),
    ("already_applied", False),
    ("ALREADY_APPLIED", False),
])
def test_a_german_text_is_told_from_an_english_one_and_a_code(text, german):
    assert is_german(text) is german


@pytest.mark.no_db
@pytest.mark.parametrize("source,count", [
    ('raise HTTPException(404, "Unit not found")', 1),
    ('raise HTTPException(status_code=404, detail="Einheit nicht gefunden.")', 0),
    ('raise HTTPException(409, f"Run is \'{run.status}\'")', 1),
    ('raise HTTPException(409, {"code": "ALREADY_APPLIED"})', 1),
    ('raise HTTPException(409, {"code": "ALREADY_APPLIED", "message": "Bereits übernommen."})', 0),
    ('raise HTTPException(503, "QA_DISABLED")', 1),
    ('TEXT = "Run is locked"\nraise HTTPException(409, TEXT)', 1),
    ('class Refused(HTTPException):\n    pass\nraise Refused("Run is locked")', 1),
    ('JSONResponse(status_code=429, content={"detail": "Too many attempts"})', 1),
    ('blockers = [{"code": "X", "message": "Run is locked"}]', 1),
    ('log.warning("Run is locked")\nraise ValueError("Run is locked")', 0),
])
def test_the_scan_counts_the_english_refusals_of_a_source(source, count):
    assert sum(map(len, RefusalScan({"api/x.py": source}, {}).english({}).values())) == count


@pytest.mark.no_db
def test_the_scan_follows_a_computed_refusal_to_its_source():
    sources = {
        "engine/sum.py": 'def total(value):\n    raise ValueError("Total must be positive")',
        "api/sum.py": "def read():\n    try:\n        total(1)\n    except ValueError as exc:\n"
                      "        raise HTTPException(422, str(exc))",
    }
    key = ("api/sum.py::read", "str(exc)")
    assert set(RefusalScan(sources, {}).computed) == {key}
    assert RefusalScan(sources, {key: ("engine/sum.py",)}).english({}) == {"engine/sum.py": [(2, "Total must be positive")]}
