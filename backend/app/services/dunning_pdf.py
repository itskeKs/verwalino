"""Dunning notice PDF rendering (M7).

STRICTLY separated from the engine (SDD section 16): this layer READS the
issued dunning_notice and renders it; it computes NOTHING. Renders only an
issued notice (the versendete Dokument must equal the frozen snapshot).

All addressees and positions use NAMES (no UUIDs in the rendered document),
consistent with settlement_pdf.py.

[section 18/fachlich] The exact layout, legal wording, and Zustellungsnachweis
requirements are product/legal decisions. Older notices keep their original
structure and explanatory text; the spelling of that boilerplate follows today's
text when a notice is rendered again (owner decisions on #50 of 2026-11-11 and
#619 of 2026-11-13). The frozen snapshot and every PDF already mailed are stored
and stay as they were.
"""

from __future__ import annotations

import html
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from app.core.pdf import render_pdf
from app.engine.dunning import (
    COMMERCIAL_PREMIUM,
    NOTICE_FORMAT_KEY,
    PREMIUM_RULE_UNIT_USAGE,
    SEGMENTED_NOTICE_FORMAT,
    STANDARD_PREMIUM,
    is_dated_yearless,
)
from app.models.dunning_notice import DunningNotice, fee_resolved_on


@dataclass
class DunningDisplayNames:
    """Human-readable names resolved at render time from Stammdaten.

    These are NOT stored in the snapshot; resolved on-the-fly from the IDs.
    If a name cannot be resolved, the fallback is a dash (never raw UUIDs).

    Issued notices carry the additional frozen values (ADR-0012 block): the
    property/unit identity and the payment destination chosen at issue time
    (#331). Older notices without these values keep their established
    rendering (no identity rows, generic payment wording).

    An issued owner notice of a WEG or mixed property also carries its
    creditor (#799): the property of the community of owners that is owed the
    Hausgeld (`weg_property`: name and address) and the organization that
    writes for it (`organization_name`). Tenant notices, owner notices of a
    rental or single-owner property and owner notices issued before carry
    neither and render without a creditor row.

    A unit notice whose owners live at different postal addresses carries `address_copies` (#1134), frozen at issue: for
    each distinct address one dict with `owner_profile_ids`, `person_name` (the owners who live there) and `person_address`.
    The PDF then holds one copy of the letter per entry, each on a page of its own and with the same level, dates, items and
    amounts; `person_name` of the names stays the salutation of every copy and names all owners. Without copies (every other
    notice, and a unit notice whose owners share an address) the PDF is the one letter of `person_name` and `person_address`.
    """
    person_name: str = "---"
    person_address: str = ""
    organization_name: str = ""
    weg_property: str = ""
    property_name: str = ""
    unit_label: str = ""
    bank_iban: str | None = None
    bank_bic: str = ""
    bank_name: str = ""
    address_copies: list[dict] | None = None


_CSS = (Path(__file__).resolve().parent.parent / "templates" / "mahnung.css").read_text(
    encoding="utf-8"
)

_LEVEL_LABELS = {
    1: "Zahlungserinnerung",
    2: "1. Mahnung",
    3: "Letzte Mahnung",
}

# Payment type display labels (German).
_TYPE_LABELS = {
    "KALTMIETE": "Kaltmiete",
    "NK_VORAUSZAHLUNG": "Betriebskosten-Vorauszahlung",
    "HK_VORAUSZAHLUNG": "Heizkosten-Vorauszahlung",
    "HAUSGELD_VORSCHUSS": "Hausgeldvorschuss",
    "RUECKLAGENANTEIL": "Rücklagenanteil",
    "SONDERZAHLUNG": "Sonderzahlung",
    "NACHZAHLUNG": "Nachzahlung",
    "KAUTION": "Kaution",
}

_MONTH_NAMES = {
    1: "Januar", 2: "Februar", 3: "März", 4: "April",
    5: "Mai", 6: "Juni", 7: "Juli", 8: "August",
    9: "September", 10: "Oktober", 11: "November", 12: "Dezember",
}


def _payment_label(item):
    kind = item.get("payment_type", "")
    if kind == "NK_VORAUSZAHLUNG" and item.get("combined_advance"):
        return "Betriebskosten-Vorauszahlung inkl. Heizkosten"
    return _TYPE_LABELS.get(kind, kind)


def _eur(value: Decimal | str | None) -> str:
    """Format a Decimal as German money: 1.234,56 EUR."""
    if value is None:
        return "-"
    if isinstance(value, str):
        value = Decimal(value)
    q = value.quantize(Decimal("0.01"))
    neg = q < 0
    s = f"{abs(q):,.2f}"
    s = s.replace(",", "_").replace(".", ",").replace("_", ".")
    return ("-" if neg else "") + s + " EUR"


def _esc(text: str | None) -> str:
    return html.escape(text or "")


def _period_label(year: int | str | None, month: int | str | None) -> str:
    """Format a period as a human-readable string."""
    if year is None:
        return "---"
    y = int(year)
    if month is not None:
        m = int(month)
        mname = _MONTH_NAMES.get(m, str(m))
        return f"{mname} {y}"
    return str(y)


def build_dunning_html(
    notice: DunningNotice,
    names: DunningDisplayNames | None = None,
) -> str:
    """Build the dunning notice HTML from an issued notice + display names."""
    dn = names or DunningDisplayNames()
    level_label = _LEVEL_LABELS.get(notice.level, f"Mahnstufe {notice.level}")

    # Build arrears rows from the included_items snapshot (JSONB).
    items = notice.included_items or []
    arrears_rows = []
    for it in items:
        type_label = _payment_label(it)
        year, month = it.get("period_year"), it.get("period_month")
        period = _period_label(year, month)
        monthly_due = ''
        if is_dated_yearless(year, it.get('due_date')):
            # A booking without a year (a refund or payout) has no period: it is due on its value date, which is what tells
            # two of them apart (#1187). A notice issued before stored the year 0 and the first of January of the clock year;
            # it reads as it was issued ("0"), the date is no day anybody booked.
            period = f"Fällig am {date.fromisoformat(it['due_date']).strftime('%d.%m.%Y')}"
        elif (it.get('payment_type') == 'HAUSGELD_VORSCHUSS'
                and int(year or 0) > 0 and month is not None and it.get('due_date')):
            due = date.fromisoformat(it['due_date']).strftime('%d.%m.%Y')
            monthly_due = f'<br/><span class="note">Fällig am {due}</span>'
        arrears_rows.append(
            f"<tr>"
            f"<td>{_esc(period)}{monthly_due}</td>"
            f"<td>{_esc(type_label)}</td>"
            f"<td class='num'>{_eur(it.get('soll'))}</td>"
            f"<td class='num'>{_eur(it.get('ist'))}</td>"
            f"<td class='num'>{_eur(it.get('open_amount'))}</td>"
            f"</tr>"
        )

    # Summary rows
    summary_rows = [
        f"<tr class='summary'>"
        f"<td colspan='4'>Hauptforderung (Summe Rückstände)</td>"
        f"<td class='num'>{_eur(notice.principal_amount)}</td>"
        f"</tr>"
    ]
    snapshot = notice.interest_snapshot
    segmented_interest = snapshot is not None and "premium" in snapshot
    new_format = segmented_interest or bool(
        notice.included_items and notice.included_items[0].get(NOTICE_FORMAT_KEY) == SEGMENTED_NOTICE_FORMAT
    )
    if new_format or (notice.fee_amount and notice.fee_amount > 0):
        fee_label = "Mahngebühr"
        resolved = fee_resolved_on(notice)
        fee_title = (f"{fee_label} (Beschluss vom {resolved.strftime('%d.%m.%Y')})" if resolved is not None
                     else f"{fee_label} (Stufe {notice.level})")
        summary_rows.append(
            f"<tr class='summary'>"
            f"<td colspan='4'>{fee_title}</td>"
            f"<td class='num'>{_eur(notice.fee_amount)}</td>"
            f"</tr>"
        )
    interest_section = ""
    if snapshot is not None:
        summary_rows.append(
            f"<tr class='summary'><td colspan='4'>Verzugszinsen</td>"
            f"<td class='num'>{_eur(notice.interest_amount)}</td></tr>"
        )
        if not segmented_interest:
            interest_rows = []
            for item in snapshot["items"]:
                label = _payment_label(item)
                due = date.fromisoformat(item["due_date"]).strftime("%d.%m.%Y")
                interest_start = ""
                if item.get("interest_start") and item["payment_type"] in ("KALTMIETE", "NK_VORAUSZAHLUNG"):
                    start = date.fromisoformat(item["interest_start"]).strftime("%d.%m.%Y")
                    interest_start = f"<br/>Zinsbeginn: {start}"
                interest_rows.append(
                    f"<tr><td>{_esc(_period_label(item['period_year'], item['period_month']))}<br/>{_esc(label)}</td>"
                    f"<td>{due}{interest_start}</td><td class='num'>{item['days']}</td>"
                    f"<td class='num'>{_eur(item['principal'])}</td>"
                    f"<td class='num'>{_eur(item['interest'])}</td></tr>"
                )
            base = _esc(snapshot["base_interest_rate"].replace(".", ","))
            annual = _esc(snapshot["annual_rate"].replace(".", ","))
            reference = date.fromisoformat(snapshot["reference_date"]).strftime("%d.%m.%Y")
            interest_section = (
                f"<h2>Verzugszinsen</h2><p>Basiszinssatz: {base} %; "
                f"effektiver Jahreszinssatz: {annual} % (Basis + 5 Prozentpunkte). "
                f"Stichtag: {reference}. Berechnung: Hauptforderung × Jahreszinssatz / 100 × Tage / 365. "
                "Keine Verzinsung von Gebühren oder Zinsen.</p>"
                "<table class='lines'><thead><tr><th>Position</th><th>Fälligkeit</th>"
                "<th>Tage</th><th>Hauptforderung</th><th>Zinsen</th></tr></thead>"
                f"<tbody>{''.join(interest_rows)}</tbody></table>"
            )
        else:
            interest_section = _segmented_interest(snapshot)
    summary_rows.append(
        f"<tr class='total'>"
        f"<td colspan='4'>Gesamtbetrag</td>"
        f"<td class='num'>{_eur(notice.total_amount)}</td>"
        f"</tr>"
    )

    # Addressee block: the one of the notice, or one for each copy of the letter (#1134).
    def addressee_of(name: str, address: str) -> str:
        block = _esc(name)
        if address:
            block += f"<br/><span class='meta-sub'>{_esc(address)}</span>"
        return block

    copies = [(copy["person_name"], copy["person_address"]) for copy in dn.address_copies or ()]
    addressees = [addressee_of(*copy) for copy in copies] or [addressee_of(dn.person_name, dn.person_address)]

    # Tenancy/property identity, frozen at issue time (#331). Absent on
    # previously issued notices, which keep their established rendering.
    identity_rows = ""
    if dn.property_name:
        identity_rows += (
            f"<tr><td class='label'>Objekt</td><td>{_esc(dn.property_name)}</td></tr>"
        )
    if dn.unit_label:
        identity_rows += (
            f"<tr><td class='label'>Einheit</td><td>{_esc(dn.unit_label)}</td></tr>"
        )

    # Creditor of an owner notice, frozen at issue time (#799): the community of
    # owners that is owed the Hausgeld and the organization that writes for it.
    # Tenant notices and notices issued before carry neither (no row).
    creditor_row = ""
    if dn.weg_property:
        creditor = f"Gemeinschaft der Wohnungseigentümer {_esc(dn.weg_property)}"
        if dn.organization_name:
            creditor += f"<br/>vertreten durch {_esc(dn.organization_name)}"
        creditor_row = f"<tr><td class='label'>Gläubigerin</td><td>{creditor}</td></tr>"

    # Payment destination, frozen at issue time (#331). Without it the
    # established generic wording stays (previously issued notices).
    if dn.bank_iban and dn.bank_iban.strip():
        payment_sentence = """auf das folgende Konto
    zu überweisen:"""
        destination_block = f"""<table class="meta">
    <tr><td class="label">IBAN</td><td><strong>{_esc(dn.bank_iban)}</strong></td></tr>{f"<tr><td class='label'>BIC</td><td>{_esc(dn.bank_bic)}</td></tr>" if dn.bank_bic else ""}{f"<tr><td class='label'>Bank</td><td>{_esc(dn.bank_name)}</td></tr>" if dn.bank_name else ""}
  </table>"""
    else:
        payment_sentence = """auf unser Konto
    zu überweisen."""
        destination_block = ""
    # After the body text: nothing for legacy notices (their structure is
    # unchanged; the spelling is today's), the destination table for new ones.
    after_body = f"  {destination_block}\n" if destination_block else ""

    interest_hint = (
        "Verzugszinsen werden anhand des angegebenen Basiszinssatzes ausgewiesen."
        if snapshot is not None else "Verzugszinsen sind nicht enthalten."
    )
    if not new_format:
        footer = f"""<div class="hint">
    <em>{interest_hint} Mahngebühren müssen angemessen/vertraglich vereinbart sein.</em>
  </div>"""
    elif snapshot is None:
        footer = f'<p class="hint">{interest_hint}</p>'
    else:
        footer = ""
    def letter(addressee: str) -> str:
        return f"""  <h1>{_esc(level_label)}</h1>
  <div class="subtitle">Ausstellungsdatum: {notice.issue_date.strftime('%d.%m.%Y')}</div>

  <table class="meta">
    <tr><td class="label">An</td><td>{addressee}</td></tr>{identity_rows}{creditor_row}
    <tr><td class="label">Datum</td><td>{notice.issue_date.strftime('%d.%m.%Y')}</td></tr>
    <tr><td class="label">Zahlungsfrist</td><td>{notice.due_date.strftime('%d.%m.%Y')}</td></tr>
    <tr><td class="label">Mahnstufe</td><td>{notice.level} ({_esc(level_label)})</td></tr>
  </table>

  <div class="body-text">
    Sehr geehrte/r {_esc(dn.person_name)},<br/><br/>
    trotz Fälligkeit konnten wir für die nachfolgend aufgeführten
    Positionen leider keinen vollständigen Zahlungseingang feststellen.
    Wir bitten Sie, den ausstehenden Betrag bis zum
    <strong>{notice.due_date.strftime('%d.%m.%Y')}</strong> {payment_sentence}
  </div>

{after_body}  <table class="lines">
    <thead>
      <tr>
        <th>Zeitraum</th>
        <th>Art</th>
        <th class="num">Soll</th>
        <th class="num">Gezahlt</th>
        <th class="num">Rückstand</th>
      </tr>
    </thead>
    <tbody>
      {''.join(arrears_rows)}
      {''.join(summary_rows)}
    </tbody>
  </table>

  {interest_section}

  {footer}"""

    # One letter as it always was; with several copies each is a block that starts a page of its own.
    if len(addressees) == 1:
        body = letter(addressees[0])
    else:
        new_page = ' style="break-before: page"'
        body = "\n".join(f'<div class="letter"{new_page if index else ""}>\n{letter(addressee)}\n</div>'
                         for index, addressee in enumerate(addressees))
    return f"""<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="utf-8"/>
<style>{_CSS}</style>
</head>
<body>
{body}
</body>
</html>"""


def _premium_rule(premium: int) -> str:
    """The sentence that says which premium was applied and that it follows from the unit's usage."""
    head = "Der Aufschlag richtet sich nach der Nutzung der Einheit: "
    if premium == COMMERCIAL_PREMIUM:
        return (f"{head}Die Einheit wird gewerblich genutzt, deshalb wurden {COMMERCIAL_PREMIUM} Prozentpunkte "
                f"angewendet (Annahme: kein Verbraucher). Für jede andere Einheit gelten {STANDARD_PREMIUM} Prozentpunkte. ")
    return (f"{head}Die Einheit wird nicht gewerblich genutzt, deshalb wurden {STANDARD_PREMIUM} Prozentpunkte angewendet. "
            f"Für eine gewerblich genutzte Einheit gelten {COMMERCIAL_PREMIUM} Prozentpunkte (Annahme: kein Verbraucher). ")


def _segmented_interest(snapshot: dict) -> str:
    premium = snapshot["premium"]
    paragraph = 2 if premium == 9 else 1
    # Only a snapshot that stored the rule names it: older notices and owner notices render as before.
    rule = _premium_rule(premium) if snapshot.get("premium_rule") == PREMIUM_RULE_UNIT_USAGE else ""
    reference = date.fromisoformat(snapshot["reference_date"]).strftime("%d.%m.%Y")
    rows = []
    for item in snapshot["items"]:
        label = _payment_label(item)
        period = _period_label(item["period_year"], item["period_month"])
        due = date.fromisoformat(item["due_date"]).strftime("%d.%m.%Y")
        for index, segment in enumerate(item["segments"]):
            start = date.fromisoformat(segment["start"]).strftime("%d.%m.%Y")
            end = date.fromisoformat(segment["end"]).strftime("%d.%m.%Y")
            base = _esc(segment["base_interest_rate"].replace(".", ","))
            annual = _esc(segment["annual_rate"].replace(".", ","))
            start_label = "Zinsbeginn: " if index == 0 else ""
            rows.append(
                f"<tr><td>{_esc(period)}<br/>{_esc(label)}<br/>Fällig: {due}</td>"
                f"<td>{start_label}{start}<br/>bis {end}</td>"
                f"<td>{base} %<br/>{annual} %</td><td class='num'>{_esc(str(segment['days']))}</td>"
                f"<td class='num'>{_eur(segment['principal'])}</td>"
                f"<td class='num'>{_eur(segment['interest'])}</td></tr>"
            )
    return (
        f"<h2>Verzugszinsen</h2><p>Basiszinssatz + {_esc(str(premium))} Prozentpunkte (§ 288 Abs. {paragraph} BGB). "
        f"{rule}Stichtag: {reference}. Je Abschnitt: Hauptforderung × Jahreszinssatz / 100 × Tage / 365.</p>"
        "<table class='lines'><thead><tr><th>Position</th><th>Zinszeitraum</th>"
        "<th>Basis / jährlich</th><th>Tage</th><th>Hauptforderung</th><th>Zinsen</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
    )


def render_dunning_pdf(
    notice: DunningNotice,
    names: DunningDisplayNames | None = None,
) -> bytes:
    """Render an issued dunning notice to PDF bytes (WeasyPrint)."""
    html_str = build_dunning_html(notice, names)
    return render_pdf(html_str)
