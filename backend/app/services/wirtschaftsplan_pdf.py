"""Wirtschaftsplan PDF rendering (M4, m4 section 8.2).

STRICTLY separated from the engine: READS the finalized economic_plan +
economic_plan_line, computes NO plan figure (a test asserts PDF values == line values);
the number of monthly rates named in the hint is read from the frozen snapshot.
The monthly Hausgeld column shows the installments of the stored annual advance, split by the
engine's own helpers exactly as the owner account charges them (#461), because the stored
monthly_amount is only the first installment. The sentence under the table names the same
installments when they are not all equal (#978), for plans finalized under plan engine m4.3.0 or
later; an earlier plan keeps its sentence (GoBD). Renders only a finalized plan.

Shows: Planbetrag je Kategorie (+ Subtotals), je-Eigentuemer-Jahresvorschuss +
monthly Hausgeld installments, Ruecklagenzufuehrung separat; the note "Vorschlag/
Unterlage fuer die Beschlussfassung, kein Beschluss" (SDD section 10). Names,
not UUIDs.
"""

from __future__ import annotations

import html
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from app.core.pdf import render_pdf
from app.engine.payment_placement import engine_version as parse_engine_version
from app.engine.periods import is_twelve_month_period, plan_instalment_count
from app.engine.rounding import distribute_amount
from app.services.document_addressee_pdf import addressed_copies
from app.models.economic_plan import EconomicPlan
from app.models.economic_plan_line import EconomicPlanLine

_CSS = (Path(__file__).resolve().parent.parent / "templates" / "weg_abrechnung.css").read_text(
    encoding="utf-8"
)


@dataclass
class WirtschaftsplanDisplayNames:
    property_name: str = "—"
    property_address: str = ""
    owner_names: dict[str, str] = field(default_factory=dict)


def _frozen_rate_count(plan: EconomicPlan) -> int:
    """Monthly rates per owner as frozen in the plan snapshot; twelve without them (legacy)."""
    owners = ((plan.snapshot_payload or {}).get("result") or {}).get("owners") or []
    counts = [len(o["monthly_rates"]) for o in owners if o.get("monthly_rates")]
    return counts[0] if counts else 12


def _eur(value: Decimal | None) -> str:
    if value is None:
        return "-"
    q = value.quantize(Decimal("0.01"))
    neg = q < 0
    s = f"{abs(q):,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return ("-" if neg else "") + s + " EUR"


def _esc(text: str | None) -> str:
    return html.escape(text or "")


def _amount_labels(plan: EconomicPlan) -> tuple[str, str]:
    """Header of the plan amount and the name of the owner advance: „Jahr“ only for a twelve-month plan.

    The wording of a twelve-month plan is the original one; only its spelling follows today's text
    when the plan is rendered again (#637; the stored lines and the frozen snapshot do not change); any
    shorter plan names its amounts after its period (#751). Page and PDF decide alike (frontend
    `planAdvanceLabel`).
    """
    if is_twelve_month_period(plan.period_start, plan.period_end):
        return "Planbetrag (Jahr)", "Jahresvorschuss"
    return "Planbetrag (Zeitraum)", "Vorschuss im Zeitraum"


_MONTH_NAMES = ("Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez")

# The plan engine version from which the sentence under the owner table names an uneven installment
# split instead of calling the installments equal (#978). A plan keeps the sentence it was finalized
# with: the version is the one the snapshot froze, so an earlier plan renders as before (GoBD).
_UNEVEN_SPLIT_SENTENCE_FROM = parse_engine_version("m4.3.0")


def _installment_runs(plan: EconomicPlan, line: EconomicPlanLine) -> list[list]:
    """The installments of an owner advance as runs of equal amounts, `[amount, first, last]` by index.

    The split is the owner account's: the annual advance over one installment per plan month, the
    spare cents to the first ones. The stored monthly_amount is only the first installment.
    """
    count = plan_instalment_count(plan.period_start, plan.period_end)
    runs: list[list] = []
    for index, rate in enumerate(distribute_amount(line.planned_amount, [Decimal(1)] * count)):
        if runs and runs[-1][0] == rate:
            runs[-1][2] = index
        else:
            runs.append([rate, index, index])
    return runs


def _run_text(plan: EconomicPlan, run: list) -> str:
    """`83,34 EUR (Jan–Apr)`: a run's amount and its calendar months, counted from the plan's first month."""
    rate, first, last = run

    def month(index: int) -> str:
        return _MONTH_NAMES[(plan.period_start.month - 1 + index) % 12]

    return f"{_eur(rate)} ({month(first) if first == last else f'{month(first)}–{month(last)}'})"


def _monthly_installments(plan: EconomicPlan, runs: list[list]) -> str:
    """The monthly Hausgeld cell: one amount when all installments are equal, otherwise one line per
    run of equal installments with its calendar months, counted from the plan's first month (#461).
    """
    if len(runs) == 1:
        return _eur(runs[0][0])
    return "<br/>".join(_run_text(plan, run) for run in runs)


def _uneven_split_hint(plan: EconomicPlan, advance_name: str, owners: list[tuple[str, list[list]]]) -> str:
    """The sentence under the owner table when an advance does not divide into equal installments (#978).

    `owners` are the owners whose installments differ, each with the runs the table cell prints. The
    spare cents go to the first months, except for a credit: its installments are negative and the
    larger amount comes last, so the months are named by the larger amount instead.
    """
    count = plan_instalment_count(plan.period_start, plan.period_end)
    first_months_larger = all(abs(runs[0][0]) > abs(runs[-1][0]) for _, runs in owners)
    carrier = ("die ersten Monate" if first_months_larger
               else "die Monate des betragsmäßig höheren Betrags")
    figures = "; ".join(
        f"{_esc(name)}: " + " / ".join(_run_text(plan, run) for run in runs) for name, runs in owners)
    return (
        f"{count} Monatsraten umgelegt (kaufmännisch cent-genau; die Summe der {count}\n"
        f"    Raten ergibt exakt den {advance_name}). Wo der {advance_name} nicht ohne Cent-Rest durch\n"
        f"    {count} teilbar ist, unterscheiden sich die Raten um einen Cent und {carrier} tragen\n"
        f"    den überschüssigen Cent: {figures}."
    )


def build_wirtschaftsplan_html(
    plan: EconomicPlan,
    lines: list[EconomicPlanLine],
    names: WirtschaftsplanDisplayNames | None = None,
) -> str:
    addressed = addressed_copies(plan, lines, names, build_wirtschaftsplan_html, plan=True)
    if addressed is not None:
        return addressed
    dn = names or WirtschaftsplanDisplayNames()
    ordered = sorted(lines, key=lambda l: l.sort_order)

    cost_rows = []
    reserve_line: EconomicPlanLine | None = None
    advance_lines: list[EconomicPlanLine] = []
    for ln in ordered:
        if ln.line_type == "PLANNED_COST":
            note = f"<div class='note'>{_esc(ln.note)}</div>" if ln.note else ""
            cost_rows.append(
                f"<tr><td>{_esc(ln.label)}{note}</td>"
                f"<td class='num'>{_eur(ln.planned_amount)}</td></tr>"
            )
        elif ln.line_type == "RESERVE_CONTRIBUTION":
            reserve_line = ln
        elif ln.line_type == "OWNER_ADVANCE":
            advance_lines.append(ln)

    if reserve_line is not None:
        cost_rows.append(
            f"<tr class='reserve'><td>{_esc(reserve_line.label)}"
            f"<div class='note'>{_esc(reserve_line.note)}</div></td>"
            f"<td class='num'>{_eur(reserve_line.planned_amount)}</td></tr>"
        )

    advance_rows = []
    uneven_owners = []
    for ln in advance_lines:
        owner_name = dn.owner_names.get(str(ln.owner_profile_id), "Eigentümer")
        runs = _installment_runs(plan, ln)
        advance_rows.append(
            f"<tr><td>{_esc(owner_name)}</td>"
            f"<td class='num'>{_eur(ln.planned_amount)}</td>"
            f"<td class='num'>{_monthly_installments(plan, runs)}</td></tr>"
        )
        if len(runs) > 1:
            uneven_owners.append((owner_name, runs))

    property_display = _esc(dn.property_name)
    if dn.property_address:
        property_display += f"<br/><span class='meta-sub'>{_esc(dn.property_address)}</span>"

    integrity = ""
    if plan.snapshot_sha256:
        integrity = (
            f"<div class='integrity'>Snapshot-Prüfsumme (SHA-256): "
            f"{_esc(plan.snapshot_sha256)}<br>Engine-Version: {_esc(plan.engine_version)}</div>"
        )

    count = _frozen_rate_count(plan)
    cost_header, advance_name = _amount_labels(plan)
    # For twelve rates of a twelve-month plan this is the original wording, spelled with umlauts since #637 (the
    # owner decided that boilerplate needs no versioning): a finalized document keeps its content (GoBD); a
    # shorter plan names its own number of rates (#602) and its amounts after its period (#751).
    rates_hint = (
        f"{count} gleiche Monatsraten umgelegt (kaufmännisch cent-genau; die Summe der {count}\n"
        f"    Raten ergibt exakt den {advance_name})."
        if count > 1 else
        f"1 Monatsrate umgelegt (die Rate ergibt exakt\n    den {advance_name})."
    )
    # Installments that are not all equal are named, never called equal; the plans finalized under an
    # older engine keep the sentence above, whatever their installments (#978).
    frozen_version = parse_engine_version((plan.snapshot_payload or {}).get("engine_version"))
    if uneven_owners and frozen_version is not None and frozen_version >= _UNEVEN_SPLIT_SENTENCE_FROM:
        rates_hint = _uneven_split_hint(plan, advance_name, uneven_owners)

    return f"""<!DOCTYPE html>
<html lang="de">
<head><meta charset="utf-8"/><style>{_CSS}</style></head>
<body>
  <h1>Wirtschaftsplan {plan.plan_year}</h1>
  <div class="subtitle">Planzeitraum {plan.period_start.strftime('%d.%m.%Y')}
     bis {plan.period_end.strftime('%d.%m.%Y')}</div>

  <table class="meta">
    <tr><td class="label">Objekt</td><td>{property_display}</td></tr>
  </table>

  <h2>Geplante Kosten je Kostenart</h2>
  <table class="lines">
    <thead><tr><th>Kostenart</th><th class="num">{cost_header}</th></tr></thead>
    <tbody>{''.join(cost_rows)}</tbody>
  </table>

  <h2>Hausgeldvorschüsse je Eigentümer</h2>
  <table class="lines">
    <thead><tr><th>Eigentümer</th><th class="num">{advance_name}</th>
      <th class="num">Monatlich (Hausgeld)</th></tr></thead>
    <tbody>{''.join(advance_rows)}</tbody>
  </table>

  <div class="hint">
    Die Hausgeldvorschüsse sind nach Miteigentumsanteilen (MEA) verteilt und in
    {rates_hint} Die Zuführung zur
    Erhaltungsrücklage ist Vermögensbildung und keine Kostenumlage.
  </div>
  <div class="disclaimer">
    Hinweis: Der Wirtschaftsplan ist eine <strong>Unterlage/ein
    Vorschlag für die Beschlussfassung</strong> der Eigentümerversammlung und
    selbst <strong>kein Beschluss</strong>.
  </div>
  {integrity}
</body>
</html>"""


def render_wirtschaftsplan_pdf(
    plan: EconomicPlan,
    lines: list[EconomicPlanLine],
    names: WirtschaftsplanDisplayNames | None = None,
) -> bytes:
    return render_pdf(build_wirtschaftsplan_html(plan, lines, names))
