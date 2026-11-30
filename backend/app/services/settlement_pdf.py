"""BK-Abrechnung PDF rendering (M3, section 8.2).

STRICTLY separated from the engine (SDD section 16): this layer READS the
finalized settlement_run + settlement_line and renders them; it computes
NOTHING (a test asserts PDF values == settlement_line values).  Renders only a
finalized run (the versendete Dokument must equal the frozen snapshot).

All BGH-Pflichtangaben (section 8.1) are present:
  Objekt + Abrechnungszeitraum; Adressat/Einheit; Gesamtkosten je Kostenart;
  angewandter Umlageschluessel je Position; Berechnung des Anteils (Basis +
  Zeitanteil); Abzug der Vorauszahlungen; Nachzahlung/Guthaben; Hinweis auf
  externe Werte.

The Hinweis on the Einwendungsfrist (§ 556 Abs. 3 BGB) is the owner-decided
wording OBJECTION_NOTICE. § 556 BGB applies to residential leases, so the
Hinweis is printed only when the frozen addressee unit is a WOHNUNG.
[OFFEN/§18] O3-4: the rest of the layout is a functional, BGH-complete standard.
"""

from __future__ import annotations

import html
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from app.core.pdf import render_pdf
from app.models.settlement_line import SettlementLine
from app.models.settlement_run import SettlementRun


@dataclass
class SettlementDisplayNames:
    """Human-readable names resolved at render time from Stammdaten.

    These are NOT stored in the snapshot; they are resolved on-the-fly from the
    IDs on the settlement_run.  If a name cannot be resolved (e.g. deleted
    person), the fallback is a dash.
    """

    property_name: str = "—"
    property_address: str = ""
    unit_label: str = "—"
    tenant_name: str = "—"
    lease_info: str = "—"

_CSS = (Path(__file__).resolve().parent.parent / "templates" / "bk_abrechnung.css").read_text(
    encoding="utf-8"
)

# Hinweis on the objection period of a residential tenant (owner decision on #625).
OBJECTION_NOTICE = (
    "Hinweis: Einwendungen gegen diese Abrechnung sind dem Vermieter spätestens bis zum "
    "Ablauf des zwölften Monats nach Zugang dieser Abrechnung mitzuteilen. Nach Ablauf "
    "dieser Frist können Einwendungen nicht mehr geltend gemacht werden, es sei denn, "
    "die verspätete Geltendmachung ist nicht zu vertreten (§ 556 Abs. 3 Satz 5 und 6 BGB)."
)

# Distribution-key display labels (German, prueffest).
_KEY_LABELS = {
    "MEA": "Miteigentumsanteil (MEA)",
    "WOHNFLAECHE": "Wohnflaeche",
    "BEHEIZTE_FLAECHE": "beheizte Flaeche",
    "EINHEIT": "je Einheit",
    "PERSONENZAHL": "Personenzahl",
    "VERBRAUCH": "Verbrauch",
    "EXTERNE_ABRECHNUNG": "externe Abrechnung",
    "MANUELLER_BETRAG": "manueller Betrag",
}


def _eur(value: Decimal | None) -> str:
    """Format a Decimal as German money: 1.234,56 EUR. None -> '-'."""
    if value is None:
        return "-"
    q = value.quantize(Decimal("0.01"))
    neg = q < 0
    s = f"{abs(q):,.2f}"  # 1,234.56
    s = s.replace(",", "_").replace(".", ",").replace("_", ".")  # -> 1.234,56
    return ("-" if neg else "") + s + " EUR"


def _quota(value: Decimal | None) -> str:
    if value is None:
        return ""
    # Trim trailing zeros for display, German decimal comma.
    s = format(value.normalize(), "f")
    return s.replace(".", ",")


def _esc(text: str | None) -> str:
    return html.escape(text or "")


def _heating_html(run: SettlementRun) -> str:
    """Render only retained calculations and reading provenance, never live data."""
    blocks = []
    for pool in (run.snapshot_payload or {}).get('heating_costs',[]):
        own = [r for r in pool['rows'] if r['lease_agreement_id']==str(run.lease_agreement_id)
               and ('statement_amount' not in r or r.get('statement_from') is not None)]
        if not own:
            continue
        kind = 'Heizung' if pool['kind']=='HEATING' else 'Warmwasser'
        fraction = Decimal(pool['consumption_fraction']) * 100
        method = ('Nicht verbrauchsabhängig; 15-%-Kürzung (§12 HeizkostenV)'
                  if pool['method']=='NON_CONSUMPTION' else
                  f'{_quota(100-fraction)} % Grundanteil / {_quota(fraction)} % Verbrauchsanteil')
        rows = []
        for r in own:
            consumption_basis = (f"{r['consumption']} / {pool['consumption_total_quantity']}"
                                 if r['consumption'] is not None else 'ohne Verbrauchserfassung')
            source = r.get('meter_source',{})
            provenance = ('Handeingabe' if source.get('source')=='MANUAL' else
                          'Keine Verbrauchserfassung' if source.get('source')=='NON_CONSUMPTION' else
                          'Zähler: ' + ' → '.join(f"{source[k]['reading_date']}: {source[k]['value']}"
                                                 for k in ('start_reading','end_reading') if source.get(k)))
            if source.get('reason'):
                provenance += '; ' + source['reason']
            if source.get('split'):
                from app.engine.meter_consumption import split_weight_note
                provenance += ' ' + split_weight_note(source['split']) + '.'
            statement_period = (f"<br/>Davon {_esc(r['statement_from'])} – {_esc(r['statement_to'])}: "
                                if r.get('statement_from') else '')
            rows.append(f"""<tr><td>{_esc(r['period_from'])} – {_esc(r['period_to'])}</td>
                <td>{_esc(r['weighted_base_quantity'])} / {_esc(pool['base_total_quantity'])}<br/>
                Grundanteil: {_eur(Decimal(r['base_amount']))}</td>
                <td>{_esc(consumption_basis)}<br/>Verbrauchsanteil: {_eur(Decimal(r['consumption_amount']))}<br/>{_esc(provenance)}</td>
                <td>Vor Kürzung: {_eur(Decimal(r['gross_amount']))}<br/>
                Kürzung: {_eur(Decimal(r['reduction_amount']))}<br/>
                {statement_period}Ihr Betrag: {_eur(Decimal(r.get('statement_amount', r['amount_due'])))}</td></tr>""")
        blocks.append(f"""<section><h2>{kind} – HeizkostenV intern</h2>
            <p>{_esc(method)}. Grundbasis: {_esc(pool['base_key'])} × Tage (§9b, zeitanteilig).
            Gesamtkosten: {_eur(Decimal(pool['total_amount']))};
            Grundkostentopf: {_eur(Decimal(pool['base_cost_total']))};
            Verbrauchskostentopf: {_eur(Decimal(pool['consumption_cost_total']))}.</p>
            <table class="lines"><thead><tr><th>Nutzungszeitraum</th><th>Grundanteil / Basis × Tage</th>
            <th>Verbrauchsanteil / Messmenge</th><th>Ihr Ergebnis</th></tr></thead><tbody>{''.join(rows)}</tbody></table></section>""")
    return ''.join(blocks)


def _is_residential(payload: dict) -> bool:
    """True only if the frozen addressee unit is a WOHNUNG; an unknown unit is not."""
    unit_id = (payload.get("addressee") or {}).get("unit_id")
    return unit_id is not None and any(
        unit.get("id") == unit_id and unit.get("usage_type") == "WOHNUNG"
        for unit in (payload.get("inputs") or {}).get("units") or []
    )


def _commercial_cost_ids(payload):
    inputs = payload.get('inputs', {})
    ids = {p['cost_entry_id'] for p in inputs.get('cost_positions', [])
        if p.get('commercial_share_percent') is not None or p.get('commercial_amount') is not None}
    for period in inputs.get('property_periods', []):
        ids.update(_commercial_cost_ids(period))
    return ids


def build_settlement_html(
    run: SettlementRun,
    lines: list[SettlementLine],
    names: SettlementDisplayNames | None = None,
) -> str:
    """Build the BK-Abrechnung HTML from the finalized run + lines (no compute).

    ``names`` provides human-readable display names resolved from Stammdaten at
    render time.  If omitted, falls back to a dash placeholder (never raw UUIDs
    in the rendered document).
    """
    dn = names or SettlementDisplayNames()
    ordered = sorted(lines, key=lambda l: l.sort_order)
    payload = run.snapshot_payload or {}
    commercial_ids = _commercial_cost_ids(payload)
    frozen_sources = {line.get('sort_order'): line.get('cost_entry_id') for line in payload.get('result', {}).get('lines', [])}

    cost_rows = []
    for ln in ordered:
        if ln.line_type != "COST":
            continue
        key_label = _KEY_LABELS.get(ln.distribution_key or "", ln.distribution_key or "")
        if ln.note and ln.note.startswith("HeizkostenV intern:"):
            key_label = "HeizkostenV intern"
        # Anteil-Basis (Rechenweg): key base share/total + time share.
        basis = ""
        if ln.distribution_base_share is not None and ln.distribution_base_total is not None:
            basis = f"{_quota(ln.distribution_base_share)} / {_quota(ln.distribution_base_total)}"
        zeit = ""
        if ln.time_share_days is not None and ln.time_share_total_days is not None:
            zeit = f"{ln.time_share_days} / {ln.time_share_total_days} Tage"
        note = f'<div class="note">{_esc(ln.note)}</div>' if ln.note else ""
        commercial_line = str(getattr(ln, 'cost_entry_id', None) or frozen_sources.get(ln.sort_order)) in commercial_ids
        cost_rows.append(
            f"<tr>"
            f"<td>{_esc(ln.label)}{'' if commercial_line else note}</td>"
            f"<td>{_esc(key_label)}</td>"
            f"<td class='num'>{_eur(ln.total_amount)}</td>"
            f"<td>{_esc(basis)}</td>"
            f"<td>{_esc(zeit)}</td>"
            f"<td class='num'>{_eur(ln.amount)}</td>"
            f"</tr>"
        )
        if commercial_line and note:
            # New frozen rules get a full-width explanation. Legacy rows keep
            # their exact HTML/CSS and PDF bytes, including the original note.
            cost_rows.append(f'<tr><td colspan="6"><div class="note" style="overflow-wrap:anywhere">{_esc(ln.note)}</div></td></tr>')


    summary_rows = []
    summary_rows.append(
        f"<tr class='summary'>"
        f"<td colspan='5'>Summe umlagefaehige Kosten (Ihr Anteil)</td>"
        f"<td class='num'>{_eur(run.total_cost)}</td></tr>"
    )
    for line in ordered:
        if line.line_type not in {'ADVANCE_PAYMENT', 'SUBTOTAL', 'BALANCE'}:
            continue
        if line.line_type == 'SUBTOTAL' and line.note is None:
            summary_rows.append(f"<tr><td colspan='6'>{_esc(line.label)}</td></tr>")
        else:
            prefix = 'abzüglich ' if line.line_type == 'ADVANCE_PAYMENT' else ''
            style = 'balance' if line.line_type == 'BALANCE' else 'summary'
            summary_rows.append(f"<tr class='{style}'><td colspan='5'>{prefix}{_esc(line.label)}</td>"
                f"<td class='num'>{_eur(line.amount)}</td></tr>")

    integrity = ""
    if run.snapshot_sha256:
        integrity = (
            f"<div class='integrity'>Snapshot-Pruefsumme (SHA-256): "
            f"{_esc(run.snapshot_sha256)}<br>Engine-Version: {_esc(run.engine_version)}</div>"
        )

    # Build the property display: "Name, Strasse, PLZ Ort"
    property_display = _esc(dn.property_name)
    if dn.property_address:
        property_display += f"<br/><span class='meta-sub'>{_esc(dn.property_address)}</span>"

    objection_notice = (f"<p class='objection-notice'><em>{_esc(OBJECTION_NOTICE)}</em></p>"
                        if _is_residential(payload) else "")

    return f"""<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="utf-8"/>
<style>{_CSS}</style>
</head>
<body>
  <h1>Betriebskostenabrechnung</h1>
  <div class="subtitle">Abrechnungszeitraum {run.period_start.strftime('%d.%m.%Y')}
     bis {run.period_end.strftime('%d.%m.%Y')}</div>

  <table class="meta">
    <tr><td class="label">Objekt</td><td>{property_display}</td></tr>
    <tr><td class="label">Einheit</td><td>{_esc(dn.unit_label)}</td></tr>
    <tr><td class="label">Mieter</td><td>{_esc(dn.tenant_name)}</td></tr>
    <tr><td class="label">Mietvertrag</td><td>{_esc(dn.lease_info)}</td></tr>
  </table>

  <table class="lines">
    <thead>
      <tr>
        <th>Kostenart</th>
        <th>Umlageschluessel</th>
        <th class="num">Gesamtkosten</th>
        <th>Ihr Anteil (Basis)</th>
        <th>Zeitanteil</th>
        <th class="num">Ihr Betrag</th>
      </tr>
    </thead>
    <tbody>
      {''.join(cost_rows)}
      {''.join(summary_rows)}
    </tbody>
  </table>

  {_heating_html(run)}
  <div class="hint">
    Die Gesamtkosten je Kostenart, der jeweils angewandte Umlageschluessel, die
    Berechnung Ihres Anteils (Anteilsbasis und Zeitanteil), der Abzug der
    geleisteten Vorauszahlungen sowie die sich ergebende Nachzahlung bzw. das
    Guthaben sind vorstehend ausgewiesen. Bei extern abgerechneten Positionen
    (z. B. Heizung/Warmwasser) wurde der Mieteranteil aus der Abrechnung des
    Messdienstes uebernommen.
    {objection_notice}
  </div>
  {integrity}
</body>
</html>"""


def render_settlement_pdf(
    run: SettlementRun,
    lines: list[SettlementLine],
    names: SettlementDisplayNames | None = None,
) -> bytes:
    """Render the finalized run + lines to PDF bytes (WeasyPrint, no compute)."""
    html_str = build_settlement_html(run, lines, names)
    return render_pdf(html_str)
