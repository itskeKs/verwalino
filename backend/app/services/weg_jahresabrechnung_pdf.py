"""WEG-Hausgeld-/Jahresabrechnung PDF rendering (M4, m4 section 8.1).

STRICTLY separated from the engine (SDD section 16): READS the finalized
settlement_run + settlement_line and renders them; computes NOTHING (a test
asserts PDF values == settlement_line values). Renders only a finalized run.

Formal WEG requirements (m4 section 8.1, SDD section 11): object + period;
owner + units; Gesamtkosten je Kostenart; angewandter Schluessel; MEA-Anteil;
getrennte Subtotals umlagefaehig/nicht/Ruecklage; Soll-Vorschuesse;
ABRECHNUNGSSPITZE (Nachschuss/Guthaben, beschlussrelevant, hervorgehoben);
Rücklagen-Entwicklung; Snapshot-Pruefsumme/Engine-Version. Names, not UUIDs.

[§18/fachlich F4-11] The exact layout + a possible § 35a EStG-Ausweis are a
product/fachliche decision; a functional, WEG-complete standard layout is used
with a clearly-marked provisional note. Beschlussgegenstand = the Spitze (WEMoG).
"""

from __future__ import annotations

import html
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

from app.core.pdf import render_pdf
from app.engine.reserve_ledger import reserve_credited_in_full
from app.models.settlement_line import SettlementLine
from app.models.settlement_run import SettlementRun
from app.services.weg_owner_balance import owner_balance_results, recipients_of_the_day_apply

_CSS = (Path(__file__).resolve().parent.parent / "templates" / "weg_abrechnung.css").read_text(
    encoding="utf-8"
)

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

# Object-wide reserve development line types (not per-owner).
_RESERVE_DEV_TYPES = ("RESERVE_OPENING", "RESERVE_WITHDRAWAL", "RESERVE_CLOSING", "SUBTOTAL",
                      "RESERVE_LATE_CASH", "RESERVE_ADJUSTMENT")


def _engine_version_at_least(version: str | None, floor: str) -> bool:
    """Component-wise >= for 'm<major>.<minor>.<patch>' engine versions.

    Missing or unparseable versions are treated as older than any floor, so a
    future ENGINE_VERSION bump cannot silently drop a version-gated sentence.
    """
    if not version:
        return False
    try:
        parts = tuple(int(p) for p in version.removeprefix("m").split("."))
        floor_parts = tuple(int(p) for p in floor.removeprefix("m").split("."))
    except ValueError:
        return False
    width = max(len(parts), len(floor_parts))
    return (parts + (0,) * (width - len(parts))) >= (floor_parts + (0,) * (width - len(floor_parts)))


@dataclass
class WegDisplayNames:
    """Human-readable names resolved at render time (never stored in snapshot)."""

    property_name: str = "—"
    property_address: str = ""
    owner_names: dict[str, str] = field(default_factory=dict)


def _eur(value: Decimal | None) -> str:
    if value is None:
        return "-"
    q = value.quantize(Decimal("0.01"))
    neg = q < 0
    s = f"{abs(q):,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return ("-" if neg else "") + s + " EUR"


def _quota(value: Decimal | None) -> str:
    if value is None:
        return ""
    return format(value.normalize(), "f").replace(".", ",")


def _esc(text: str | None) -> str:
    return html.escape(text or "")


def _date(value: str) -> str:
    return '.'.join(reversed(value.split('-')))


_PAYMENT_TYPES = {'HAUSGELD_VORSCHUSS': 'Hausgeld', 'RUECKLAGENANTEIL': 'Rücklagenanteil', 'SONDERZAHLUNG': 'Sonderumlage'}


def _listed(items: list[str]) -> str:
    """„A“, „A und B“, „A, B und C“."""
    return items[0] if len(items) < 2 else ', '.join(items[:-1]) + ' und ' + items[-1]


def _takeback_html(takebacks: list[dict] | None) -> str:
    """The credits of earlier statements that a Storno of this period took back, each named with the statements that credited it
    (#1121); nothing for an owner who has none."""
    if not takebacks:
        return ''
    items = []
    for t in takebacks:
        periods = [f"{_date(c['start'])} bis {_date(c['end'])}" for c in t['credited']]
        credited = (f": gutgeschrieben in {'der Abrechnung' if len(periods) == 1 else 'den Abrechnungen'} {_listed(periods)}"
                    if periods else '')
        items.append(f"<li>{_PAYMENT_TYPES.get(t['payment_type'], '')}, Zahlung vom {_date(t['value_date'])}{credited}, "
                     f"storniert am {_date(t['reversed_on'])}, zurückgenommen {_eur(Decimal(t['amount']))}</li>")
    return ('<p>Zurückgenommene Gutschriften: Eine Zahlung, die eine abgeschlossene Abrechnung gutgeschrieben hat und die '
            'danach storniert wurde, mindert die Abrechnung des Zeitraums, in dem das Storno gebucht wurde '
            '(Buchungsdatum). Die abgeschlossene Abrechnung bleibt unverändert.</p>'
            f"<ul>{''.join(items)}</ul>")


def _minus(amount: Decimal) -> str:
    """The amount with the minus sign of the decided text (U+2212), not the hyphen of `_eur`: „−100,00 EUR“."""
    return ('\u2212' + _eur(-amount)) if amount < 0 else _eur(amount)


def _refund_takeback_html(refunds: list[dict] | None) -> str:
    """The refunds of earlier statements that a Storno of this period gave back (#1260), one line each; nothing for an owner who has none.
    The paragraph mirrors the one of the credits taken back."""
    if not refunds:
        return ''
    items = [f"<li>{_PAYMENT_TYPES.get(r['payment_type'], '')}, Rückzahlung vom {_date(r['value_date'])}, "
             f"storniert am {_date(r['reversed_on'])}, wieder gutgeschrieben {_eur(Decimal(r['amount']))}</li>" for r in refunds]
    return ('<p>Zurückgenommene Rückzahlungen: Eine Rückzahlung, die eine abgeschlossene Abrechnung belastet hat und die danach '
            'storniert wurde, erhöht die Abrechnung des Zeitraums, in dem das Storno gebucht wurde (Buchungsdatum). '
            'Die abgeschlossene Abrechnung bleibt unverändert.</p>'
            f"<ul>{''.join(items)}</ul>")


def _late_booking_html(late_bookings: list[dict] | None) -> str:
    """The payments this statement counts for a year that was already closed, each named with the statement that closed it (#1122);
    nothing for an owner who has none. A refund (a negative amount, #1260) is a „Rückzahlung“ with the minus sign."""
    if not late_bookings:
        return ''
    items = []
    for b in late_bookings:
        closed = f" (Abrechnung {_date(b['closed']['start'])} bis {_date(b['closed']['end'])} bereits abgeschlossen)" if b['closed'] else ''
        amount = Decimal(b['amount'])
        items.append(f"<li>{_PAYMENT_TYPES.get(b['payment_type'], '')}, {'Rückzahlung' if amount < 0 else 'Zahlung'} "
                     f"vom {_date(b['value_date'])}{closed}: {_minus(amount)}</li>")
    # One sentence that states only what the frozen key means and so holds for every line: what the closed statement does not contain
    # counts once in this one. It says nothing of when the payment was booked (an older statement can leave a payment that was booked
    # before its finalization to a later year) nor of how much of it the closed statement holds (an assigned-month statement counts the
    # months of a payment that lie in its period, and the line shows the rest). The page says the same (`LateBookings`).
    return ('<p>Nachträglich gebuchte Zahlungen: Soweit eine Zahlung in der abgeschlossenen Abrechnung ihres Jahres nicht enthalten ist, '
            'zählt sie einmal in dieser Abrechnung; die abgeschlossene Abrechnung bleibt unverändert.</p>'
            f"<ul>{''.join(items)}</ul>")


def _spitze_status(resolution_date: date | None) -> str:
    """„beschlossen am <Tag des Beschlusses>“ only with a linked resolution (#900), otherwise provisional."""
    return f"beschlossen am {resolution_date.strftime('%d.%m.%Y')}" if resolution_date else 'vorläufig'


def _unit_block_html(unit: dict, resolution_date: date | None = None) -> str:
    """The Abrechnungsspitze of one unit, apart from the owner's Hausgeld block (#899, engine m4.14.0).

    The unit's costs plus its planned reserve Soll minus its Hausgeld Soll and levy Soll are one amount,
    given to the owners of the unit on the key date; a co-owner's share is shown beneath it. Provisional
    until a resolution is linked to the statement, then resolved on the day of that resolution (#900).
    """
    status = _spitze_status(resolution_date)
    def row(label: str, key: str, css: str = '') -> str:
        return f"<tr class='{css}'><td>{label}</td><td class='num'>{_eur(Decimal(unit[key]))}</td></tr>"

    rows = [row('Kosten der Einheit (Ist)', 'cost_total')]
    if Decimal(unit['plan_reserve_soll']):
        rows.append(row('zuzüglich Rücklagenzuführung laut Wirtschaftsplan (Soll)', 'plan_reserve_soll'))
    rows.append(row('abzüglich Hausgeld-Soll der Einheit laut Wirtschaftsplan', 'plan_advance'))
    if Decimal(unit['levy_soll']):
        rows.append(row('abzüglich Sonderumlage-Soll der Einheit', 'levy_soll'))
    rows.append(row(f'Abrechnungsspitze der Einheit ({status})', 'abrechnungsspitze', 'spitze'))
    if Decimal(unit['amount']) != Decimal(unit['abrechnungsspitze']):
        rows.append(row(f'Ihr Anteil an der Abrechnungsspitze ({status})', 'amount', 'spitze'))
    return (
        f"<p><strong>Einheit {_esc(unit['unit_number'])}: Eigentümer am {_date(unit['key_date'])}</strong></p>"
        f"<table class='lines'>{''.join(rows)}</table>"
    )


def build_weg_jahresabrechnung_html(
    run: SettlementRun,
    lines: list[SettlementLine],
    names: WegDisplayNames | None = None,
    resolution_date: date | None = None,
    recipients=None,
    takebacks=None,
    late_bookings=None,
    refund_takebacks=None,
) -> str:
    """`resolution_date` is the day of the linked resolution (#900). Whatever the engine, the Spitze is called
    „beschlossen“ only with it and „vorläufig“ without; amounts and lines come from the frozen statement.
    `recipients` are the owners of each unit on that day frozen with the link (#901, engine m4.14.0): the Spitze
    of a unit is theirs, and an owner of the statement who is none shows none. `takebacks` are the lines of the credits that a
    Storno took back, per owner (`app.services.weg_takebacks`, #1121), `late_bookings` those of the payments it credits for a year
    that was already closed (`app.services.weg_late_bookings`, #1122, a refund among them, #1260), `refund_takebacks` those of the refunds
    a Storno gave back (`app.services.weg_takebacks`, #1260); without any the statement is drawn as it always was."""
    dn = names or WegDisplayNames()
    status = _spitze_status(resolution_date)
    day = resolution_date.strftime('%d.%m.%Y') if resolution_date else None
    on_the_day = recipients_of_the_day_apply(run.snapshot_payload, recipients, resolution_date)
    ordered = sorted(lines, key=lambda l: l.sort_order)

    # Group per-owner lines; collect object-wide reserve development separately.
    per_owner: dict[str, list[SettlementLine]] = {}
    reserve_dev: list[SettlementLine] = []
    reserve_contrib_total: SettlementLine | None = None
    for ln in ordered:
        if ln.addressee_owner_profile_id is None:
            if ln.line_type in _RESERVE_DEV_TYPES:
                reserve_dev.append(ln)
            elif ln.line_type == "RESERVE_CONTRIBUTION":
                reserve_contrib_total = ln
            continue
        per_owner.setdefault(str(ln.addressee_owner_profile_id), []).append(ln)

    owner_blocks = []
    # Every owner of a unit of the property at any time, as the statement froze the ownership history (#917).
    owners_ever = {p['owner_profile_id'] for p in ((run.snapshot_payload or {}).get('inputs') or {}).get('owner_periods', [])}
    balances = {o['owner_profile_id']: o
                for o in owner_balance_results(run.snapshot_payload, recipients, resolution_date, takebacks, late_bookings,
                                                           refund_takebacks)}
    recipient_names = {str(r.owner_profile_id): r.owner_name for r in recipients or ()}
    if on_the_day:
        # A recipient who owned no unit in the statement period has no line in it, only the unit's Spitze. Their blocks
        # follow the others in the order of the owner results (by owner id), so that every render gives the same bytes.
        for owner_id in balances:
            per_owner.setdefault(owner_id, [])
    for owner_id, olines in per_owner.items():
        owner_name = dn.owner_names.get(owner_id, recipient_names.get(owner_id, "Eigentuemer"))
        balance = balances.get(owner_id)
        # A recipient of the day without a result in the statement has no Hausgeld figure of the period to show.
        own_figures = balance is not None and balance.get('plan_soll') is not None
        rows = []
        for ln in olines:
            if balance and ln.line_type in ('PLAN_ADVANCE', 'ABRECHNUNGSSPITZE', 'ADVANCE_PAYMENT'):
                continue
            if ln.line_type in ("COST", "RESERVE_CONTRIBUTION"):
                key_label = _KEY_LABELS.get(ln.distribution_key or "", ln.distribution_key or "")
                basis = ""
                if ln.distribution_base_share is not None and ln.distribution_base_total is not None:
                    basis = f"{_quota(ln.distribution_base_share)} / {_quota(ln.distribution_base_total)}"
                zeit = ""
                if ln.time_share_days is not None and ln.time_share_total_days is not None:
                    zeit = f"{ln.time_share_days} / {ln.time_share_total_days} Tage"
                note = f'<div class="note">{_esc(ln.note)}</div>' if ln.note else ""
                cls = "reserve" if ln.line_type == "RESERVE_CONTRIBUTION" else ""
                rows.append(
                    f"<tr class='{cls}'><td>{_esc(ln.label)}{note}</td>"
                    f"<td>{_esc(key_label)}</td>"
                    f"<td class='num'>{_eur(ln.total_amount)}</td>"
                    f"<td>{_esc(basis)}</td><td>{_esc(zeit)}</td>"
                    f"<td class='num'>{_eur(ln.amount)}</td></tr>"
                )
            elif ln.line_type == "SUBTOTAL":
                rows.append(
                    f"<tr class='subtotal'><td colspan='5'>{_esc(ln.label)}</td>"
                    f"<td class='num'>{_eur(ln.amount)}</td></tr>"
                )
            elif ln.line_type == "OWNER_COST_TOTAL":
                rows.append(
                    f"<tr class='cost-total'><td colspan='5'>{_esc(ln.label)}</td>"
                    f"<td class='num'>{_eur(ln.amount)}</td></tr>"
                )
            elif ln.line_type == "RESERVE_SOLL":
                if balance and 'units' in balance:
                    continue  # the unit block shows the unit's planned reserve (#899)
                rows.append(
                    f"<tr class='plan'><td colspan='5'>zuzueglich {_esc(ln.label)}</td>"
                    f"<td class='num'>{_eur(ln.amount)}</td></tr>"
                )
            elif ln.line_type == "PLAN_ADVANCE":
                rows.append(
                    f"<tr class='plan'><td colspan='5'>abzueglich {_esc(ln.label)}</td>"
                    f"<td class='num'>{_eur(ln.amount)}</td></tr>"
                )
            elif ln.line_type == "ABRECHNUNGSSPITZE":
                label = "Nachschuss" if ln.amount > 0 else ("Guthaben" if ln.amount < 0 else "ausgeglichen")
                rows.append(
                    f"<tr class='spitze'><td colspan='5'>Abrechnungsspitze "
                    f"({label}, beschlussrelevant)</td>"
                    f"<td class='num'>{_eur(ln.amount)}</td></tr>"
                )
            elif ln.line_type == "ADVANCE_PAYMENT":
                rows.append(
                    f"<tr class='plan'><td colspan='5'>{_esc(ln.label)}</td>"
                    f"<td class='num'>{_eur(ln.amount)}</td></tr>"
                )
        balance_section = ''
        if balance:
            engine_version = (run.snapshot_payload or {}).get('engine_version')
            reserve_payment_source = (
                'Gesondert gebuchte Rücklagenzahlungen zählen nur, soweit das Hausgeld-Soll nicht bereits '
                'durch Hausgeldzahlungen gedeckt ist; ein Überschuss bleibt in der Rücklage. '
                if _engine_version_at_least(engine_version, 'm4.4.0') else '')
            # A statement that follows a year counted by the assigned month says so (#907, m4.16.0).
            transition = ((run.snapshot_payload or {}).get('inputs') or {}).get('payment_transition')
            # From m4.17.0 an owner of the unit at another time, with no unit and no Soll in the period, has his reserve
            # payments credited in full (#917); the same decision as the paid Hausgeld, read from the frozen payload. After a
            # year counted by the assigned month that year's credit stays out, which the sentence says.
            if _engine_version_at_least(engine_version, 'm4.17.0') and reserve_credited_in_full(
                    holds_unit=bool(balance['ownership_periods']), ever_owned=owner_id in owners_ever,
                    plan_soll=Decimal(balance['plan_soll'] or '0.00')):
                reserve_payment_source = (
                    'Bei einem Eigentümer ohne Einheit im Abrechnungszeitraum zählen gesondert gebuchte '
                    'Rücklagenzahlungen voll'
                    + (', soweit die Abrechnung des vorherigen Zeitraums sie nicht bereits berücksichtigt hat' if transition else '')
                    + '; kein Hausgeld-Soll begrenzt sie. ')
            levy_block = 'levy_soll' in balance
            transition_note = (
                f"Die Abrechnung für den vorherigen Zeitraum {_date(transition['previous_period']['start'])} bis "
                f"{_date(transition['previous_period']['end'])} zählte Zahlungen nach dem zugeordneten Monat: Was sie "
                'bereits berücksichtigt hat, zählt hier nicht erneut; in ihrem Zeitraum eingegangene Zahlungen für spätere '
                'Monate werden hier einmalig nachgeholt, soweit sie nicht schon berücksichtigt wurden. ' if transition else '')
            # From m4.12.0 the statement counts a payment in the year it was received, not by its assigned month (#904).
            by_value_date = _engine_version_at_least((run.snapshot_payload or {}).get('engine_version'), 'm4.12.0')
            hausgeld_basis = 'nach Wertstellung' if by_value_date else 'Periodenzuordnung'
            levy_basis = 'mit Wertstellung ' if by_value_date else ''
            balance_rows = ''.join(
                f"<tr class='{('spitze' if key == 'abrechnungsspitze' else 'cost-total' if key == 'payment_amount' else '')}'>"
                f"<td>{label}</td><td class='num'>{_eur(Decimal(balance[key]))}</td></tr>"
                for key, label in (
                    # Per unit (#899) the Spitze of each unit is in its block above; the owner's own figures follow,
                    # and the Spitze received appears only for an owner who receives one.
                    *((('abrechnungsspitze', f'Abrechnungsspitze ({status}, § 28 Abs. 2 WEG)'),) if 'units' not in balance else
                      (('abrechnungsspitze', f'Abrechnungsspitze erhalten ({status})'),) if balance['units'] else ()),
                    *((('plan_soll', 'Hausgeld-Soll laut Wirtschaftsplan'),
                       ('paid', 'Hausgeld gezahlt'),
                       ('account_balance', 'Rückstand / Guthaben aus Hausgeld')) if own_figures else ()),
                    *((('levy_soll', 'Sonderumlage-Soll'),
                       ('levy_paid', 'Sonderumlage gezahlt'),
                       ('levy_balance', 'Rückstand / Guthaben aus Sonderumlage')) if levy_block else ()),
                    ('payment_amount', 'Zahlbetrag'))
            )
            levy_source = (
                '<p>Sonderumlage: Soll aus den beschlossenen Sonderumlagen, die im Abrechnungszeitraum fällig waren, '
                'verteilt auf die Eigentümer am Fälligkeitstag. Sie vermindert die Abrechnungsspitze als zusätzliches '
                'Soll; ein Überschuss oder Fehlbetrag erscheint als Guthaben oder Nachschuss. Gezahlt aus gebuchten, '
                f'nicht stornierten Sonderzahlungen dieses Eigentümers und Objekts {levy_basis}im Abrechnungszeitraum. '
                'Der Zahlbetrag verrechnet zusätzlich den Rückstand oder das Guthaben aus der Sonderumlage.</p>'
                if levy_block else '')
            unit_blocks = ''.join(_unit_block_html(unit, resolution_date) for unit in balance.get('units', []))
            ownership = '<br>'.join(
                f"Einheit {_esc(p['unit_number'])}: {_date(p['valid_from'])} bis {_date(p['valid_to'])}"
                for p in balance['ownership_periods']
            )
            assigned = 'am Tag des Beschlusses' if on_the_day else f"am Stichtag {_date(run.period_end.isoformat())}"
            direction = ('Guthaben zugunsten des Eigentümers' if Decimal(balance['payment_amount']) < 0 else
                         'Zahlung an die Gemeinschaft' if Decimal(balance['payment_amount']) > 0 else 'Ausgeglichen')
            if 'units' in balance:
                spitze_note = (
                    '<p>Die Abrechnungsspitze ist je Einheit ein Betrag: Kosten der Einheit zuzüglich Rücklagen-Soll, abzüglich '
                    f'Hausgeld-Soll und Sonderumlage-Soll der Einheit. Sie wird den Eigentümern der Einheit {assigned} '
                    'zugerechnet, Miteigentümern nach ihren Anteilen, und ist '
                    + (f'am {day} beschlossen (§ 28 Abs. 2 WEG). ' if day else
                       'vorläufig, solange kein Beschluss verknüpft ist. ') +
                    'Frühere Eigentümer der Einheit erhalten sie nicht. '
                    'Rückstände werden aus dem Wirtschaftsplan geschuldet. Der Zahlbetrag verrechnet die erhaltene Spitze mit '
                    'Rückstand oder Guthaben aus Hausgeld und begründet keinen neuen Anspruch.</p>')
                # A unit of the owner's period whose Spitze the owner does not receive goes to another owner on that day.
                received_units = {unit['unit_number'] for unit in balance['units']}
                earlier = ''.join(
                    f"<p>Einheit {_esc(p['unit_number'])}: Am {day if on_the_day else _date(run.period_end.isoformat())} "
                    'ist ein anderer Eigentümer der Einheit; er erhält deren Abrechnungsspitze.</p>'
                    for p in balance['ownership_periods']
                    if (p['unit_number'] not in received_units if on_the_day else p['valid_to'] < run.period_end.isoformat()))
            else:
                spitze_note = (
                    '<p>' + (f'Nur die Abrechnungsspitze ist am {day} beschlossen' if day else
                             'Die Abrechnungsspitze ist vorläufig, solange kein Beschluss verknüpft ist') +
                    '; Rückstände werden aus dem Wirtschaftsplan geschuldet. '
                    'Der Zahlbetrag verrechnet die Spitze mit Rückstand oder Guthaben aus Hausgeld und begründet keinen neuen Anspruch.</p>')
                earlier = ''
            balance_section = (
                f"{unit_blocks}"
                f"<table class='lines'>{balance_rows}</table><p>{direction}</p>"
                f'{spitze_note}{earlier}'
                + (
                    '<p>Quelle: Soll aus dem verknüpften Wirtschaftsplan; gezahlt aus gebuchten, nicht stornierten '
                    'Hausgeldzahlungen dieses Eigentümers und Objekts im Abrechnungszeitraum '
                    f'({hausgeld_basis}, einschließlich Erstattungen). '
                    f'{reserve_payment_source}'
                    f'{transition_note}'
                    'Offene oder ungebuchte Zahlungen zählen nicht. '
                    'Bei Eigentümerwechsel bleiben Zahlungen beim zugeordneten Eigentümer.</p>'
                    f"{_takeback_html(balance.get('takebacks'))}"
                    f"{_refund_takeback_html(balance.get('refund_takebacks'))}"
                    f"{_late_booking_html(balance.get('late_bookings'))}"
                    f'{levy_source}'
                    f'<p>Eigentümerzuordnung im Abrechnungszeitraum:<br>{ownership}</p>'
                    if own_figures else
                    '<p>Für Sie weist diese Abrechnung keine eigenen Hausgeld-Beträge des Abrechnungszeitraums aus, '
                    'nur die Abrechnungsspitze.</p>')
            )
        # An owner of the per-unit engine without a cost line (a former owner of the unit) bears no cost: no table of zeros (#899).
        no_costs = (balance is not None and 'units' in balance and not any(
            ln.line_type in ("COST", "RESERVE_CONTRIBUTION") for ln in olines))
        cost_table = '' if no_costs else (
            f"<table class='lines'><thead><tr>"
            f"<th>Kostenart</th><th>Schluessel</th><th class='num'>Gesamtkosten</th>"
            f"<th>Anteil (Basis)</th><th>Zeitanteil</th><th class='num'>Ihr Betrag</th>"
            f"</tr></thead><tbody>{''.join(rows)}</tbody></table>")
        # From m4.15.0 a cost belongs to the year it was paid (#903); statements of an earlier engine show no such sentence.
        cost_rule = (
            '<p>Kosten werden im Jahr der Zahlung berücksichtigt (Wertstellung des Bankumsatzes oder vom Verwalter '
            'erklärtes Zahlungsdatum, je Zeile angegeben); Heizung und Warmwasser (zentral) folgen ihrem '
            'Verbrauchszeitraum, ihr Zeitanteil steht in der Spalte „Zeitanteil“.</p>'
            if not no_costs and _engine_version_at_least((run.snapshot_payload or {}).get('engine_version'), 'm4.15.0') else '')
        owner_blocks.append(
            f"<div class='owner-block'>"
            f"<div class='owner-name'>{_esc(owner_name)}</div>"
            f"{cost_table}{cost_rule}{balance_section}</div>"
        )

    # Object-wide reserve development table.
    reserve_rows = []
    if reserve_contrib_total is not None:
        reserve_dev_all = sorted(
            reserve_dev + [reserve_contrib_total], key=lambda l: l.sort_order
        )
    else:
        reserve_dev_all = reserve_dev
    for ln in reserve_dev_all:
        cls = "closing" if ln.line_type == "RESERVE_CLOSING" else ""
        note = f"<div class='note'>{_esc(ln.note)}</div>" if ln.note else ""
        reserve_rows.append(
            f"<tr class='{cls}'><td>{_esc(ln.label)}{note}</td>"
            f"<td class='num'>{_eur(ln.amount)}</td></tr>"
        )
    reserve_section = ""
    if reserve_rows:
        overdrawn = any(ln.line_type == 'RESERVE_CLOSING' and ln.amount < 0 for ln in reserve_dev)
        reserve_section = (
            "<h2>Entwicklung der Erhaltungsruecklage</h2>"
            + ("<p class='hint'><strong>Die Rücklage ist überzogen.</strong> Bitte prüfen Sie die Finanzierung und die Belege.</p>" if overdrawn else "") +
            "<table class='lines'><tbody>" + "".join(reserve_rows) + "</tbody></table>"
        )

    integrity = ""
    if run.snapshot_sha256:
        integrity = (
            f"<div class='integrity'>Snapshot-Pruefsumme (SHA-256): "
            f"{_esc(run.snapshot_sha256)}<br>Engine-Version: {_esc(run.engine_version)}</div>"
        )

    property_display = _esc(dn.property_name)
    if dn.property_address:
        property_display += f"<br/><span class='meta-sub'>{_esc(dn.property_address)}</span>"

    return f"""<!DOCTYPE html>
<html lang="de">
<head><meta charset="utf-8"/><style>{_CSS}</style></head>
<body>
  <h1>WEG-Jahresabrechnung (Hausgeldabrechnung)</h1>
  <div class="subtitle">Abrechnungszeitraum {run.period_start.strftime('%d.%m.%Y')}
     bis {run.period_end.strftime('%d.%m.%Y')}</div>

  <table class="meta">
    <tr><td class="label">Objekt</td><td>{property_display}</td></tr>
  </table>

  {''.join(owner_blocks)}

  {reserve_section}

  <div class="hint">
    Ausgewiesen sind die Gesamtkosten je Kostenart, der jeweils angewandte
    Verteilerschluessel, der Anteil jedes Eigentuemers (Anteilsbasis und ggf.
    Zeitanteil bei unterjaehrigem Eigentuemerwechsel), die getrennten Summen
    umlagefaehiger und nicht umlagefaehiger Kosten sowie die Zufuehrung zur
    Erhaltungsruecklage (Vermoegensbildung, keine Kostenumlage). Die
    <strong>Abrechnungsspitze</strong> (anteilige Ist-Kosten abzueglich der im
    Wirtschaftsplan beschlossenen Soll-Vorschuesse) ist nach dem WEMoG
    (§ 28 Abs. 2 WEG) der beschlussrelevante Betrag (Nachschuss bzw.
    Anpassungsguthaben); ein etwaiger Zahlungsstand wird hiervon getrennt
    gefuehrt.
  </div>
  <div class="disclaimer">
    Diese Abrechnung ist vor Beschlussfassung durch eine fachkundige Stelle
    (Steuerberater/Fachanwalt für WEG-Recht) zu prüfen.
  </div>
  {integrity}
</body>
</html>"""


def render_weg_jahresabrechnung_pdf(
    run: SettlementRun,
    lines: list[SettlementLine],
    names: WegDisplayNames | None = None,
    resolution_date: date | None = None,
    recipients=None,
    takebacks=None,
    late_bookings=None,
    refund_takebacks=None,
) -> bytes:
    return render_pdf(build_weg_jahresabrechnung_html(run, lines, names, resolution_date, recipients, takebacks, late_bookings,
                                                      refund_takebacks))
