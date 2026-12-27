"""Orchestrates one objektweite WEG-Jahresabrechnung -> WegResult (pure).

m4-weg-abrechnung.md section 2/3/4, ADR-0007.

This is the MIRRORED addressee focus of M3 (m4 section 4.4), NOT a new
distribution algorithm:
  - M3 (Mieter-BK): distribute each position over all (unit, tenant/vacancy)
    cells, pick the TARGET LEASE's cells -> the tenant's COST line.
  - M4 (WEG):       distribute each position over all (unit, OWNER) cells by
    `owner_distribution_key`, SUM per owner_profile -> each owner's cost lines.

Flow (m4 section 10.1):
  1. validate inputs fail-loud (ownership gap, missing MEA, missing plan-soll,
     inconsistent reserve) -- escalate, never emit a plausible-but-wrong bill.
  2. build each unit's gap-free OWNER cover (build_owner_cover).
  3. for every cost position:
       - the amount to distribute is what was PAID inside the settlement period
         for a payment-year position (#903, engine m4.15.0: every cost except
         heating and hot water, whose consumption period decides), after reserve
         financing; any other position is its effective total WINDOWED to the
         settlement period for weighted keys (inclusive day share, ADR-0004,
         mirroring M3 #122): a cross-year service period contributes only its
         days of the settlement year.
       - if reserve_relevant: it is a RESERVE CONTRIBUTION (Vermoegensbildung),
         distributed to owners by key but summed into the reserve subtotal, NOT
         into OWNER_COST_TOTAL (m4 section 3).
       - else: a normal cost; distribute over the UNITS via the SINGLE central
         Largest-Remainder pass (distribute_amount, ADR-0005). Costs are not split by
         ownership days (#899): a unit's amount goes to the owners of the unit on the
         key date, the last day of the settlement period, co-owners by their shares.
  4. per UNIT: ABRECHNUNGSSPITZE = unit costs + planned reserve Soll - the unit's
     Hausgeld Soll - the unit's special levy Soll (WEMoG, ADR-0007, amendments #405,
     #899); one amount per unit, given to the owners of the unit on the key date
     (UnitResult). Per owner: the sum of the shares received, the owner's cost shares
     and the owner's OWN Hausgeld Soll, payments and levy block.
  5. build the reserve development (opening + Σ contributions - withdrawals ==
     closing, checked fail-loud).

The Decimal arithmetic for the per-cell weight and the single rounding pass is
the SAME as M3's distribution.py -- only the cell universe (units) and the
addressee aggregation (per owner on the key date) differ.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction

from app.engine.distribution import _german_amount, require_direct_sum_within_cost
from app.engine.periods import (
    OwnerCoverPeriod,
    build_owner_cover,
    day_count,
    overlap_days,
)
from app.engine.rounding import (
    DistributionError,
    day_share_for_period,
    distribute_amount,
    round_money as _money,
)
from app.engine.unit_account import block_of
from app.engine.types import (
    BlockResult,
    ALL_KEYS,
    CHARGE_PAYMENT_YEAR,
    CHARGE_SERVICE_PERIOD,
    COST_GROUP_NICHT_UMLAGEFAEHIG,
    COST_GROUP_UMLAGEFAEHIG,
    DIRECT_KEYS,
    OwnerCostStep,
    OwnerPeriodInput,
    OwnerResult,
    PeriodOverlapError,
    ReserveDevelopment,
    ResultLine,
    UnitInput,
    UnitRecipient,
    UnitResult,
    WegCostPositionInput,
    WegResult,
    WegSettlementInput,
    WEIGHTED_KEYS,
)


class WegValidationError(ValueError):
    """A fail-loud validation error before/while computing a WEG run (m4 §10.1).

    Carries position/unit/owner context so the service surfaces exactly what is
    wrong (clean 4xx) instead of persisting a partial/wrong WEG snapshot.
    """


def _refused_amount(amount: Decimal) -> str:
    """The amount in a refusal's sentence. Rounding to cents fails beyond the decimal precision, and writing out a huge
    exponent fills the memory, so such an amount is shown as it was given: it is still a refusal, not a server error."""
    if not amount.is_finite() or abs(amount.adjusted()) > 24:
        return str(amount).replace(".", ",")
    return _german_amount(amount)


class WegShareSumError(WegValidationError):
    """The active co-owner shares of a unit sum to neither 1 nor 100 (#404).

    Structured so the service answers with a code and the unit, never by parsing
    the message: the unit, the span of the settlement period in which the shares
    do not add up, and the sum found there.
    """

    def __init__(
        self, unit_id: uuid.UUID, unit_number: str, span_start: date, span_end: date,
        share_sum: Decimal,
    ) -> None:
        self.unit_id = unit_id
        self.unit_number = unit_number
        self.span_start = span_start
        self.span_end = span_end
        self.share_sum = share_sum
        super().__init__(
            f"Die Miteigentumsanteile von Einheit {unit_number} ergeben vom {span_start:%d.%m.%Y} bis "
            f"{span_end:%d.%m.%Y} zusammen {format(share_sum.normalize(), 'f').replace('.', ',')} statt 1 oder 100."
        )


class WegSoleOwnerShareError(WegValidationError):
    """The only owner of a unit on the key date has a MEA-Anteil that is neither empty, 1 nor 100 (#747).

    A sole owner bears the whole unit (weight 1, whatever the share says) in every span but the one that
    holds the key date, where the unit's amount is decided: a stored 50 there is a co-owner list with a gap
    or a buy-out that left a stale share, and charging the whole unit to the one owner left may be wrong.
    Structured so the service answers with a code and the names, never by parsing the message: the unit,
    the owner, the span of the settlement period in which the owner is alone and the stored share.
    """

    def __init__(
        self, unit_id: uuid.UUID, unit_number: str, owner_profile_id: uuid.UUID, span_start: date,
        span_end: date, mea_share: Decimal,
    ) -> None:
        self.unit_id = unit_id
        self.unit_number = unit_number
        self.owner_profile_id = owner_profile_id
        self.span_start = span_start
        self.span_end = span_end
        self.mea_share = mea_share
        super().__init__(
            f"Ein Eigentümer ist vom {span_start:%d.%m.%Y} bis {span_end:%d.%m.%Y} der einzige Eigentümer von "
            f"Einheit {unit_number}, sein MEA-Anteil ist aber mit {format(mea_share.normalize(), 'f').replace('.', ',')} "
            f"eingetragen statt leer, 1 oder 100."
        )


class WegOwnerOverlapError(WegValidationError):
    """One owner holds the same unit in two ownership rows on the same days (#747).

    The database refuses it (excl_ownership_no_overlap), so only input that bypassed it gets here. It is
    no co-ownership, and the co-ownership errors would describe it wrongly. Structured for the service:
    the unit, the owner and the days on which the owner's rows overlap.
    """

    def __init__(
        self, unit_id: uuid.UUID, unit_number: str, owner_profile_id: uuid.UUID, period_start: date,
        period_end: date,
    ) -> None:
        self.unit_id = unit_id
        self.unit_number = unit_number
        self.owner_profile_id = owner_profile_id
        self.period_start = period_start
        self.period_end = period_end
        super().__init__(
            f"Ein Eigentümer ist bei Einheit {unit_number} vom {period_start:%d.%m.%Y} bis {period_end:%d.%m.%Y} "
            f"mehrfach eingetragen. Bitte korrigieren Sie die Eigentümer-Historie der Einheit."
        )


class WegCostCapError(WegValidationError):
    """A cost charged in the period exceeds what finalized statements left of it (#903).

    The amount charged now plus what finalized statements already charged for the cost would exceed
    its gross amount: the same money counted twice. Structured so the service answers with a code and
    the cost, never by parsing the message.
    """

    def __init__(self, pos: WegCostPositionInput, charged: Decimal, charged_before: Decimal) -> None:
        self.cost_entry_id = pos.cost_entry_id
        self.category_code = pos.category_code
        self.label = pos.label
        self.gross_amount = pos.gross_amount
        self.charged = charged
        self.charged_before = charged_before
        super().__init__(
            f"Bei der Kostenposition „{pos.label}“ gehen {_refused_amount(charged)} € in diesem Zeitraum und "
            f"{_refused_amount(charged_before)} € aus finalisierten Abrechnungen zusammen über den Rechnungsbetrag "
            f"von {_refused_amount(pos.gross_amount)} € hinaus."
        )


class WegLevyOwnerError(WegValidationError):
    """A levy allocation names other owners of a unit than the ownership rows do on its due date (#405).

    The allocation follows the ownership on the due date whenever the ownership history of the unit
    is written (#681), so this only happens for an allocation that was written before that rule or
    by a write that bypassed the service. Charging those owners would put the levy Soll on the wrong
    Spitze, so the calculation stops and names the levy, the unit and the due date.
    """

    def __init__(
        self, levy_id: uuid.UUID, levy_amount: Decimal, unit_id: uuid.UUID, unit_number: str,
        due_date: date,
    ) -> None:
        self.levy_id = levy_id
        self.levy_amount = levy_amount
        self.unit_id = unit_id
        self.unit_number = unit_number
        self.due_date = due_date
        super().__init__(
            f"Die Zuordnung der Sonderumlage mit Fälligkeit am {due_date:%d.%m.%Y} nennt für Einheit "
            f"{unit_number} nicht die Eigentümer am Fälligkeitstag."
        )


# ---------------------------------------------------------------------------
# Per-unit weight for a weighted owner distribution key (mirrors M3
# distribution._unit_weight; kept here so the WEG engine has the owner-side
# semantics in one place and never silently 0-distributes).
# ---------------------------------------------------------------------------
def _unit_weight(unit: UnitInput, key: str) -> Decimal:
    if key == "MEA":
        val = unit.mea
    elif key == "WOHNFLAECHE":
        val = unit.area
    elif key == "BEHEIZTE_FLAECHE":
        val = unit.heated_area
    elif key == "EINHEIT":
        return Decimal(1)
    elif key == "PERSONENZAHL":
        val = None if unit.person_count is None else Decimal(unit.person_count)
    elif key == "VERBRAUCH":
        val = unit.consumption
    else:
        raise DistributionError("Der Verteilerschlüssel dieser Kostenposition wird nicht unterstützt.")
    if val is None:
        raise DistributionError(
            f"Für die Einheit {unit.number} fehlt der Wert für den Verteilerschlüssel der Kostenposition. "
            f"Bitte ergänzen Sie ihn."
        )
    if val < 0:
        raise DistributionError(
            f"Die Einheit {unit.number} hat für den Verteilerschlüssel einen negativen Wert. Bitte korrigieren Sie die Angabe."
        )
    return val


def _participates(unit: UnitInput, key: str) -> bool:
    """Whether a unit participates in a weighted key (mirror of M3)."""
    if key == "EINHEIT":
        return True
    if key == "MEA":
        return unit.mea is not None and unit.mea > 0
    if key == "WOHNFLAECHE":
        return unit.area is not None and unit.area > 0
    if key == "BEHEIZTE_FLAECHE":
        return unit.heated_area is not None and unit.heated_area > 0
    if key == "PERSONENZAHL":
        return unit.person_count is not None and unit.person_count > 0
    if key == "VERBRAUCH":
        return unit.consumption is not None and unit.consumption > 0
    return False


def _effective_total(pos: WegCostPositionInput) -> Decimal:
    """The owner-relevant total to distribute (m4 section 4.5, [F4-3]).

    Evidenced reserve financing is deducted before distribution. For direct
    keys the original per-unit amounts provide the distribution weights.
    """
    key = pos.owner_distribution_key
    if key == "EXTERNE_ABRECHNUNG":
        return sum((e.tenant_amount for e in pos.external_amounts), Decimal(0)) - pos.reserve_funded_amount
    if key == "MANUELLER_BETRAG":
        return sum((m.amount for m in pos.manual_amounts), Decimal(0)) - pos.reserve_funded_amount
    return pos.gross_amount - pos.reserve_funded_amount


def payment_year_charge(pos: WegCostPositionInput) -> tuple[Decimal, Decimal, Decimal]:
    """(gross charged, reserve financing deducted, net for the owners) of a PAYMENT_YEAR position (#903).

    The gross charged is what was paid inside the settlement period plus what an earlier, already
    finalized year left uncharged (`caught_up`). Reserve financing (ADR-0013) is deducted from it, at
    most that amount; what the financing exceeds the payments of this period stays to be deducted in
    the next period that charges the cost, so what earlier statements deducted
    (`reserve_deducted_before`) is not deducted twice.
    """
    charged = pos.paid_in_period + pos.caught_up
    open_financing = max(Decimal("0.00"), pos.reserve_funded_amount - pos.reserve_deducted_before)
    deducted = min(max(charged, Decimal("0.00")), open_financing)
    return charged, deducted, charged - deducted


def _windowed_effective_total(
    pos: WegCostPositionInput, period_start: date, period_end: date
) -> Decimal:
    """The effective total attributable to the settlement period (ADR-0004, #903).

    A PAYMENT_YEAR position is what was paid inside the period, after reserve financing. Any other
    service period crossing the settlement boundary (heating and hot water, and a chain that a
    finalized statement of an earlier engine charged that way) contributes only its inclusive day
    share (cumulative cents via day_share_for_period, the same windowing the M3 tenant side has used
    since #122); adjacent years telescope exactly back to the effective total. The window applies to
    the effective total, i.e. after reserve financing (ADR-0013). Direct keys
    (EXTERNE_ABRECHNUNG / MANUELLER_BETRAG) keep their explicit per-unit
    amounts (m4 section 4.5) and are not windowed.
    """
    if pos.charge_basis == CHARGE_PAYMENT_YEAR:
        return payment_year_charge(pos)[2]
    total = _effective_total(pos)
    if pos.owner_distribution_key in WEIGHTED_KEYS:
        return day_share_for_period(
            total, pos.service_period_from, pos.service_period_to, period_start, period_end
        )
    return total


# ownership_history.mea_share is NUMERIC(12,6): a stored share is rounded to six decimals, so it
# is off by at most half of the last digit. n shares that were exact before they were stored add
# up to 1 (or 100) only within n times that rounding, e.g. three thirds 0.333333 add up to
# 0.999999. Anything further off is an incomplete co-owner list, not rounding.
SHARE_ROUNDING_NOISE = Decimal("0.0000005")
SHARE_SUM_SCALES = (Decimal(1), Decimal(100))


@dataclass(frozen=True)
class _OwnerSpan:
    """A stretch of one unit's ownership timeline without an ownership change (#404).

    `fractions` maps the index of an owner slice in the unit's cover to the fraction of the
    unit's share that owner bears on these days; the fractions add up to exactly 1.
    `share_sum` is the sum of the active mea_share values, None for a sole owner.
    """

    start: date
    end: date
    fractions: dict[int, Fraction]
    share_sum: Decimal | None


def _require_one_row_per_owner(unit: UnitInput, slices: list[OwnerCoverPeriod], active: list[int]) -> None:
    """Refuse an owner who holds the unit in two of the rows active on the same days (#747).

    The days named are those on which all of the owner's rows active in the span overlap.
    """
    rows: dict[uuid.UUID, list[OwnerCoverPeriod]] = {}
    for i in active:
        rows.setdefault(slices[i].owner_profile_id, []).append(slices[i])
    for owner, held in rows.items():
        if len(held) > 1:
            raise WegOwnerOverlapError(
                unit.id, unit.number, owner, max(r.start for r in held), min(r.end for r in held)
            )


def _unit_owner_spans(unit: UnitInput, slices: list[OwnerCoverPeriod]) -> list[_OwnerSpan]:
    """Split a unit's owner cover at every ownership boundary (m4 §4.3 stage 2, #404).

    On each span a SOLE owner bears the whole unit share (weight 1, whatever mea_share says; the
    share of the owner of the key date is checked by _require_key_date_sole_owner_share).
    CO-OWNERS bear mea_share / (sum of the mea_share of the owners active on the same days),
    so the share is a ratio of any scale. A missing or non-positive mea_share of a co-owner is
    escalated ([F4-7], m4 section 4.3). Whether the shares add up to 1 or 100 is a separate
    check (_require_share_sums). One owner in two rows on the same days is no co-ownership and is
    refused first (WegOwnerOverlapError, #747).
    """
    bounds = sorted({s.start for s in slices} | {s.end + timedelta(days=1) for s in slices})
    spans: list[_OwnerSpan] = []
    for lo, after in zip(bounds, bounds[1:]):
        hi = after - timedelta(days=1)
        active = [i for i, s in enumerate(slices) if s.start <= lo and hi <= s.end]
        _require_one_row_per_owner(unit, slices, active)
        if len(active) == 1:
            spans.append(_OwnerSpan(lo, hi, {active[0]: Fraction(1)}, None))
            continue
        for i in active:
            sl = slices[i]
            if sl.mea_share is None:
                raise WegValidationError(
                    f"Bei Einheit {unit.number} fehlt für einen Miteigentümer der MEA-Anteil "
                    f"{'am' if sl.start == sl.end else f'im Zeitraum {sl.start:%d.%m.%Y} bis'} {sl.end:%d.%m.%Y}. "
                    f"Bitte ergänzen Sie ihn in der Eigentümer-Historie der Einheit."
                )
            if sl.mea_share <= 0:
                raise WegValidationError(
                    f"Bei Einheit {unit.number} hat ein Miteigentümer keinen MEA-Anteil größer als 0. "
                    f"Bitte korrigieren Sie die Anteile in der Eigentümer-Historie der Einheit."
                )
        total = sum((slices[i].mea_share for i in active), Decimal(0))
        spans.append(
            _OwnerSpan(
                lo, hi,
                {i: Fraction(slices[i].mea_share) / Fraction(total) for i in active},
                total,
            )
        )
    return spans


def share_sum_is_accepted(share_sum: Decimal, owner_count: int) -> bool:
    """Whether `owner_count` co-owner shares adding up to `share_sum` are a complete list (#404).

    The one rule for the annual settlement and the Wirtschaftsplan (#678): the sum is one of
    SHARE_SUM_SCALES within SHARE_ROUNDING_NOISE per share.
    """
    tolerance = SHARE_ROUNDING_NOISE * owner_count
    return any(abs(share_sum - scale) <= tolerance for scale in SHARE_SUM_SCALES)


def _require_share_sums(unit: UnitInput, spans: list[_OwnerSpan]) -> None:
    """Refuse a unit whose active co-owner shares add up to neither 1 nor 100 (#404).

    Normalising a wrong sum would hide an incomplete co-owner list, so the calculation
    stops and names the unit and the first span in which the shares do not add up
    (share_sum_is_accepted).
    """
    for span in spans:
        if span.share_sum is None:
            continue
        if not share_sum_is_accepted(span.share_sum, len(span.fractions)):
            raise WegShareSumError(unit.id, unit.number, span.start, span.end, span.share_sum)


def _require_key_date_sole_owner_share(
    unit: UnitInput, slices: list[OwnerCoverPeriod], spans: list[_OwnerSpan], key_date: date
) -> None:
    """Refuse a unit whose ONE owner on the key date has a MEA-Anteil neither empty, 1 nor 100 (#747).

    A sole owner weighs 1 whatever the stored share says, and in every span but the one that holds the
    key date nothing is charged to anybody (#899), so a gap in a co-owner list inside the year moves no
    amount. On the key date the unit's amount is decided: a lone owner with a stored 50 is a co-owner
    list with a gap or a buy-out with a stale share, and the engine cannot tell which, so it stops and
    names the unit, the owner and the days (owner decision on #747, option B). The day of a resolution
    is checked the same way when the resolution is linked (spitze_recipients_on, #1219).
    """
    span = next((sp for sp in spans if sp.start <= key_date <= sp.end), None)
    if span is None or span.share_sum is not None:  # no span: the recipients refuse; co-owners: summed
        return
    (index,) = span.fractions
    owner = slices[index]
    if owner.mea_share is not None and owner.mea_share not in SHARE_SUM_SCALES:
        raise WegSoleOwnerShareError(
            unit.id, unit.number, owner.owner_profile_id, span.start, span.end, owner.mea_share
        )


def _require_levy_owners(
    inp: WegSettlementInput, units: list[UnitInput], owner_periods: list[OwnerPeriodInput]
) -> None:
    """Refuse a levy whose allocation does not name, per unit, the owners of its due date (#405).

    The ownership rows are read as they are now. For every unit the levy has at least one
    allocation row for, the allocated owners must be exactly the owners active on the due date:
    co-owners all named, and nobody named who does not own the unit on that day. The service
    moves a counting allocation to those owners whenever the unit's history is written (#681), so
    this guard only triggers for an allocation that predates that rule or a write that bypassed
    the service. A unit without any row of the levy (added after the levy was created) is not
    checked and bears no levy. The first offending levy (by due date, then id) and unit (by
    number) is reported.
    """
    allocated: dict[uuid.UUID, dict[uuid.UUID, set[uuid.UUID]]] = {}
    amounts: dict[uuid.UUID, Decimal] = {}
    due_dates: dict[uuid.UUID, date] = {}
    for levy in inp.special_levies:
        allocated.setdefault(levy.special_levy_id, {}).setdefault(levy.unit_id, set()).add(levy.owner_profile_id)
        amounts[levy.special_levy_id] = amounts.get(levy.special_levy_id, Decimal("0.00")) + levy.amount
        due_dates[levy.special_levy_id] = levy.due_date
    numbers = {unit.id: unit.number for unit in units}
    for levy_id in sorted(allocated, key=lambda i: (due_dates[i], str(i))):
        due = due_dates[levy_id]
        by_unit = allocated[levy_id]
        for unit_id in sorted(by_unit, key=lambda i: (numbers.get(i, ""), str(i))):
            owners = {
                period.owner_profile_id for period in owner_periods
                if period.unit_id == unit_id and period.valid_from <= due
                and (period.valid_to is None or due <= period.valid_to)
            }
            if owners != by_unit[unit_id]:
                raise WegLevyOwnerError(levy_id, amounts[levy_id], unit_id, numbers.get(unit_id, str(unit_id)), due)


def _validate(inp: WegSettlementInput) -> None:
    """Pre-computation validation (m4 section 10.1). Escalate, never guess."""
    if inp.period_end < inp.period_start:
        raise WegValidationError(
            f"Das Ende des Abrechnungszeitraums darf nicht vor dem Beginn liegen (Beginn {inp.period_start:%d.%m.%Y}, Ende {inp.period_end:%d.%m.%Y})."
        )
    if not inp.units:
        raise WegValidationError("Das Objekt hat keine Einheiten. Bitte legen Sie zuerst Einheiten an.")

    for pos in inp.cost_positions:
        if pos.charge_basis not in (CHARGE_SERVICE_PERIOD, CHARGE_PAYMENT_YEAR):
            raise WegValidationError(
                f"Die Kostenposition „{pos.label}“ kann keinem Abrechnungsverfahren zugeordnet werden."
            )
        if pos.charge_basis == CHARGE_PAYMENT_YEAR:
            # What was paid in the period, not the service period, decides (#903): no overlap check, but
            # the payments of the period and of the statements before must not exceed the gross amount.
            if pos.reserve_funded_amount < 0 or pos.reserve_funded_amount > pos.gross_amount > 0:
                raise WegValidationError(
                    f"Die Finanzierung der Kostenposition „{pos.label}“ aus der Rücklage ist ungültig. "
                    f"Bitte prüfen Sie das Rücklagenbuch."
                )
            charged = pos.paid_in_period + pos.caught_up
            total = charged + pos.charged_before
            if (pos.gross_amount >= 0 and total > pos.gross_amount) or (pos.gross_amount < 0 and total < pos.gross_amount):
                raise WegCostCapError(pos, charged, pos.charged_before)
        elif pos.reserve_funded_amount < 0 or (pos.reserve_funded_amount and _effective_total(pos) < 0):
            raise WegValidationError(
                f"Die Finanzierung der Kostenposition „{pos.label}“ aus der Rücklage ist ungültig. "
                f"Bitte prüfen Sie das Rücklagenbuch und den Verteilerschlüssel für die Eigentümer."
            )
        if pos.charge_basis == CHARGE_SERVICE_PERIOD and (
            day_count(
                max(pos.service_period_from, inp.period_start),
                min(pos.service_period_to, inp.period_end),
            )
            == 0
        ):
            raise WegValidationError(
                f"Der Leistungszeitraum der Kostenposition „{pos.label}“ ({pos.service_period_from:%d.%m.%Y} bis {pos.service_period_to:%d.%m.%Y}) liegt außerhalb des Abrechnungszeitraums ({inp.period_start:%d.%m.%Y} bis {inp.period_end:%d.%m.%Y})."
            )
        key = pos.owner_distribution_key
        if key is None or key not in ALL_KEYS:
            raise WegValidationError(
                f"Für die Kostenposition „{pos.label}“ fehlt ein gültiger Verteilerschlüssel für die Eigentümer. "
                f"Bitte ergänzen Sie ihn an der Kostenposition."
            )
        if pos.cost_group not in (
            COST_GROUP_UMLAGEFAEHIG,
            COST_GROUP_NICHT_UMLAGEFAEHIG,
            "GEMISCHT_PRUEFEN",
        ):
            raise WegValidationError(
                f"Die Kategorie der Kostenposition „{pos.label}“ hat keine gültige Einordnung zur Umlagefähigkeit. "
                f"Bitte prüfen Sie die Kategorie."
            )

    # A special levy counts when its due date lies within the settlement period (#405): the caller
    # loads exactly those, a levy outside is a wrong input, never silently dropped or counted.
    for levy in inp.special_levies:
        if not inp.period_start <= levy.due_date <= inp.period_end:
            raise WegValidationError(
                f"Eine Sonderumlage mit Fälligkeit am {levy.due_date:%d.%m.%Y} liegt außerhalb des "
                f"Abrechnungszeitraums ({inp.period_start:%d.%m.%Y} bis {inp.period_end:%d.%m.%Y})."
            )
        if levy.amount < 0:
            raise WegValidationError(
                "Eine Sonderumlage enthält für einen Eigentümer einen negativen Anteil."
            )

    # Plan advances: at most one entry per owner; non-negative is not required
    # (a plan could in theory be 0). Duplicate owner entries are a data error.
    seen: set[uuid.UUID] = set()
    for adv in inp.plan_advances:
        if adv.owner_profile_id in seen:
            raise WegValidationError(
                "Für einen Eigentümer ist das Hausgeld-Soll doppelt enthalten."
            )
        seen.add(adv.owner_profile_id)

    # The Soll per unit (#899): one entry per unit of the property, and the owners' Hausgeld Soll
    # adds up to the units' Soll, so Σ owner payments and Σ unit Spitzen describe the same money.
    unit_ids = {unit.id for unit in inp.units}
    seen_units: set[uuid.UUID] = set()
    for plan_unit in inp.plan_units:
        if plan_unit.unit_id not in unit_ids:
            raise WegValidationError("Der Wirtschaftsplan enthält ein Hausgeld-Soll für eine Einheit, die nicht zum Objekt gehört.")
        if plan_unit.unit_id in seen_units:
            raise WegValidationError("Für eine Einheit ist das Hausgeld-Soll doppelt enthalten.")
        seen_units.add(plan_unit.unit_id)
    owners_soll = sum((_money(adv.plan_advance_total) for adv in inp.plan_advances), Decimal("0.00"))
    units_soll = sum((_money(unit.plan_advance_total) for unit in inp.plan_units), Decimal("0.00"))
    if owners_soll != units_soll:
        raise WegValidationError(
            f"Das Hausgeld-Soll der Eigentümer ({_refused_amount(owners_soll)} €) weicht vom Hausgeld-Soll der "
            f"Einheiten ({_refused_amount(units_soll)} €) ab. Bitte prüfen Sie den Wirtschaftsplan."
        )
    for levy in inp.special_levies:
        if levy.unit_id not in unit_ids:
            raise WegValidationError(
                "Eine Sonderumlage nennt eine Einheit, die nicht zum Objekt gehört."
            )


def _distribute_one_position(
    pos: WegCostPositionInput,
    units: list[UnitInput],
    period_start: date,
    period_end: date,
) -> list[tuple[uuid.UUID, Decimal, Decimal | None, Decimal | None, int | None, int | None]]:
    """Build the rounded per-UNIT cells for ONE position (#899).

    Returns tuples
      (unit_id, amount, key_base_share, key_base_total, billed_days, sp_total_days)
    one per unit the position reaches. The single Largest-Remainder pass
    (distribute_amount, ADR-0005) runs over ALL units of the position so Σ rounded == total
    exactly, where total is the effective total windowed to the settlement period for weighted
    keys (ADR-0004). The cost is not split by ownership days: a unit's amount belongs to the
    owners of the unit on the key date (compute_weg_jahresabrechnung).

    Cell exact weight (mirrors M3 distribution.py): the unit's key share, or for the direct keys
    (EXTERNE_ABRECHNUNG / MANUELLER_BETRAG, m4 section 4.5) the unit's own amount. `billed_days`
    are the days of the service period inside the settlement period, `sp_total_days` all of them.
    """
    key = pos.owner_distribution_key
    total = _windowed_effective_total(pos, period_start, period_end)
    sp_from = pos.service_period_from
    sp_to = pos.service_period_to
    # A PAYMENT_YEAR position has no days: what was paid in the period is charged, whatever the service period.
    by_payment = pos.charge_basis == CHARGE_PAYMENT_YEAR
    sp_total = None if by_payment else day_count(sp_from, sp_to)
    billed = None if by_payment else overlap_days(sp_from, sp_to, period_start, period_end)

    # spec: (unit_id, exact_weight, base_share, base_total)
    cell_specs: list[tuple[uuid.UUID, Fraction, Decimal | None, Decimal | None]] = []

    if key in DIRECT_KEYS:
        # Direct per-unit amounts (EXTERNE_ABRECHNUNG / MANUELLER_BETRAG).
        if key == "EXTERNE_ABRECHNUNG":
            items = [(e.unit_id, e.tenant_amount) for e in pos.external_amounts]
        else:
            items = [(m.unit_id, m.amount) for m in pos.manual_amounts]
        if not items:
            raise DistributionError(
                f"Die Kostenposition „{pos.label}“ kann nicht verteilt werden, weil für ihren Verteilerschlüssel "
                f"keine Beträge je Einheit vorliegen. Bitte wählen Sie für die Eigentümer einen anderen "
                f"Verteilerschlüssel."
            )
        per_unit: dict[uuid.UUID, Decimal] = {}
        for uid, amt in items:
            per_unit[uid] = per_unit.get(uid, Decimal(0)) + amt
        s = sum(per_unit.values(), Decimal(0))
        if s != total + pos.reserve_funded_amount:
            raise DistributionError(
                f"Bei der Kostenposition „{pos.label}“ ergeben die Beträge je Einheit zusammen {_refused_amount(s)} € "
                f"statt {_refused_amount(total + pos.reserve_funded_amount)} €. Bitte korrigieren Sie die Beträge."
            )
        # The check above holds for any sum of a service-period position (its effective total is that sum less the
        # reserve financing); the gross amount is what the amounts may not pass (#1344).
        require_direct_sum_within_cost(pos, s, pos.gross_amount)
        for unit in units:
            amt = per_unit.get(unit.id)
            if amt is None:
                continue
            cell_specs.append((unit.id, Fraction(amt), amt, None))
    elif key in WEIGHTED_KEYS:
        participating = [u for u in units if _participates(u, key)]
        weights = {u.id: _unit_weight(u, key) for u in participating}
        weight_sum = sum(weights.values(), Decimal(0))
        if weight_sum == 0:
            raise DistributionError(
                f"Für die Kostenposition „{pos.label}“ liegt der Berechnung bei keiner Einheit ein Wert größer als 0 "
                f"für den Verteilerschlüssel vor. Bitte prüfen Sie die Angaben der Einheiten oder den "
                f"Verteilerschlüssel für die Eigentümer."
            )
        # EXACT rational cell weights (distribute_amount's rational mode):
        # the windowed total makes shares straddle cents, and Decimal's
        # 28-digit context can round total*weight across a cent boundary,
        # which would break the largest-remainder guarantee. Fractions keep
        # the exact shares exact, so Σ rounded == windowed total always.
        for unit in participating:
            w = weights[unit.id]
            cell_specs.append((unit.id, Fraction(w) / Fraction(weight_sum), w, weight_sum))
    else:
        raise DistributionError("Der Verteilerschlüssel dieser Kostenposition wird nicht unterstützt.")

    if not cell_specs:
        return []

    rounded = distribute_amount(total, [spec[1] for spec in cell_specs])
    return [
        (unit_id, amount, base_share, base_total, billed, sp_total)
        for (unit_id, _w, base_share, base_total), amount in zip(cell_specs, rounded)
    ]


def _key_date_recipients(
    unit: UnitInput, slices: list[OwnerCoverPeriod], spans: list[_OwnerSpan], key_date: date
) -> list[tuple[uuid.UUID, Fraction]]:
    """The owners of a unit on the key date with their fractions of the unit (#899).

    A sole owner bears the whole unit, co-owners their mea_share over the sum of the shares active
    on that day (the span of `_unit_owner_spans` holding the key date). The order is the cover's
    (start, owner id), so a cent that cannot be split goes to the same co-owner on every run. The
    fractions add up to exactly 1. The cover is gap-free (build_owner_cover), so a span holds the day.
    The unit's amount is divided once among these owners, never row by row (#747): the cents of an
    owner with several rows of the unit are those of one split.
    """
    span = next((sp for sp in spans if sp.start <= key_date <= sp.end), None)
    if span is None:
        raise WegValidationError(f"Einheit {unit.number} hat am Stichtag {key_date:%d.%m.%Y} keinen Eigentümer. "
                                 f"Bitte ergänzen Sie die Eigentümer-Historie der Einheit.")
    shares: dict[uuid.UUID, Fraction] = {}
    for index, fraction in span.fractions.items():
        owner = slices[index].owner_profile_id
        shares[owner] = shares.get(owner, Fraction(0)) + fraction
    return list(shares.items())


def _split(amount: Decimal, recipients: list[tuple[uuid.UUID, Fraction]]) -> list[Decimal]:
    """Divide a cent-exact amount among the key date's owners; Σ shares == amount (ADR-0005)."""
    return distribute_amount(amount, [fraction for _, fraction in recipients])


def spitze_recipients_on(
    unit: UnitInput, owner_periods: list[OwnerPeriodInput], spitze: Decimal, day: date
) -> list[UnitRecipient]:
    """The owners of a unit on `day` with their cent-exact shares of its Abrechnungsspitze (#901).

    The rule of the key date (_key_date_recipients), applied to the day of the resolution instead: a
    sole owner bears the whole Spitze, co-owners their mea_share over the sum of the shares active on
    that day, the cents by largest remainder (ADR-0005) in the cover's order, and shares that add up to
    neither 1 nor 100 are refused (#404), as is a sole owner of that day whose MEA-Anteil is neither empty,
    1 nor 100 (#747, #1219). `owner_periods` is the unit's whole ownership history, also
    of days outside the settlement period; a day without an owner is refused (a unit is never owner-less).
    """
    try:
        cover = build_owner_cover(unit.id, day, day, owner_periods)
    except (PeriodOverlapError, DistributionError) as exc:
        raise WegValidationError(f"Bei Einheit {unit.number}: {exc}") from exc
    spans = _unit_owner_spans(unit, cover)
    _require_share_sums(unit, spans)
    _require_key_date_sole_owner_share(unit, cover, spans, day)
    recipients = _key_date_recipients(unit, cover, spans, day)
    return [UnitRecipient(owner_profile_id=owner_id, amount=share)
            for (owner_id, _fraction), share in zip(recipients, _split(spitze, recipients))]


def compute_weg_jahresabrechnung(inp: WegSettlementInput) -> WegResult:
    """Compute the objektweite WEG-Jahresabrechnung (m4 section 2, ADR-0007)."""
    _validate(inp)

    units = list(inp.units)
    owner_periods = list(inp.owner_periods)
    key_date = inp.period_end

    # 2. Build each unit's gap-free owner cover (escalates on an ownership gap).
    #    build_owner_cover raises PeriodOverlapError (a ValueError subclass) on a
    #    genuine ownership gap; surface it as a WegValidationError so the service
    #    maps it to a clean 4xx (m4 section 4.4), not an opaque 500.
    owner_covers: dict[uuid.UUID, list[OwnerCoverPeriod]] = {}
    try:
        for unit in units:
            owner_covers[unit.id] = build_owner_cover(
                unit.id, inp.period_start, inp.period_end, owner_periods
            )
    except (PeriodOverlapError, DistributionError) as exc:
        raise WegValidationError(f"Bei Einheit {unit.number}: {exc}") from exc

    # Split every unit's owner timeline at the ownership boundaries and refuse a unit whose
    # co-owner shares do not add up (#404) or whose only owner on the key date has a share that
    # says otherwise (#747). Independent of the cost positions: the shares of the settlement
    # period are wrong whichever days the costs fall on.
    owner_spans: dict[uuid.UUID, list[_OwnerSpan]] = {}
    for unit in units:
        owner_spans[unit.id] = _unit_owner_spans(unit, owner_covers[unit.id])
        _require_share_sums(unit, owner_spans[unit.id])
        _require_key_date_sole_owner_share(unit, owner_covers[unit.id], owner_spans[unit.id], key_date)
    _require_levy_owners(inp, units, owner_periods)

    # The owners of every unit on the key date (#899): they receive the unit's costs and its Spitze.
    history = {u.id: [] for u in units}
    if inp.blocks is not None:
        for period in owner_periods:
            if period.unit_id in history:
                history[period.unit_id].append(period)
    keys = {u.id: block_of(history[u.id], u.id, key_date) for u in units} if inp.blocks is not None else {}
    recipients = {} if inp.blocks is not None else {
        unit.id: _key_date_recipients(unit, owner_covers[unit.id], owner_spans[unit.id], key_date)
        for unit in units
    }

    # Deterministic position order (by category_code then id) -> reproducible
    # sort_order + snapshot.
    positions = sorted(
        inp.cost_positions, key=lambda p: (p.category_code, str(p.cost_entry_id))
    )

    # On the block path the cost addressee is the unit itself. Only its key-date block receives lines.
    owner_cost_lines: dict[uuid.UUID, list[ResultLine]] = {}
    owner_umlagefaehig: dict[uuid.UUID, Decimal] = {}
    owner_nicht: dict[uuid.UUID, Decimal] = {}
    owner_reserve: dict[uuid.UUID, Decimal] = {}
    computation: list[OwnerCostStep] = []
    unit_cost: dict[uuid.UUID, Decimal] = {}
    units_with_cells: set[uuid.UUID] = set()

    cost_total = Decimal("0.00")
    reserve_contrib_total = Decimal("0.00")

    sort_order = 0
    for pos in positions:
        cells = _distribute_one_position(pos, units, inp.period_start, inp.period_end)
        if not cells:
            continue

        # The unit's amount goes to the owners of the unit on the key date, co-owners by their
        # shares (cent-exact). Aggregate per owner for THIS position (an owner of several units
        # yields several cells; sum them -- already cent-exact per cell, add without re-rounding).
        per_owner: dict[
            uuid.UUID,
            tuple[Decimal, Decimal | None, Decimal | None, int | None, int | None],
        ] = {}
        # value: (amount, base_share, base_total, billed_days, sp_total)
        for unit_id, unit_amount, base_share, base_total, billed, sp_total in cells:
            units_with_cells.add(unit_id)
            if not pos.reserve_relevant:
                unit_cost[unit_id] = unit_cost.get(unit_id, Decimal("0.00")) + unit_amount
            if inp.blocks is not None:
                per_owner[unit_id] = (unit_amount, base_share, base_total, billed, sp_total)
                continue
            for (owner_id, _fraction), amount in zip(
                recipients[unit_id], _split(unit_amount, recipients[unit_id])
            ):
                prev = per_owner.get(owner_id)
                if prev is None:
                    per_owner[owner_id] = (amount, base_share, base_total, billed, sp_total)
                else:
                    p_amt, p_bs, p_bt, p_billed, p_sp = prev
                    per_owner[owner_id] = (
                        p_amt + amount,
                        p_bs,
                        p_bt,
                        None if billed is None else max(p_billed or 0, billed),
                        p_sp,
                    )

        eff_total = _money(_windowed_effective_total(pos, inp.period_start, inp.period_end))
        is_reserve = pos.reserve_relevant
        if is_reserve:
            reserve_contrib_total += eff_total
        else:
            cost_total += eff_total

        for owner_id, (amount, base_share, base_total, billed, sp_total) in sorted(
            per_owner.items(), key=lambda kv: str(kv[0])
        ):
            amount = _money(amount)
            line_type = "RESERVE_CONTRIBUTION" if is_reserve else "COST"
            line = ResultLine(
                line_type=line_type,
                label=pos.label,
                amount=amount,
                sort_order=sort_order,
                cost_entry_id=pos.cost_entry_id,
                category_id=pos.category_id,
                category_code=pos.category_code,
                distribution_key=pos.owner_distribution_key,
                total_amount=eff_total,
                distribution_base_total=base_total,
                distribution_base_share=base_share,
                time_share_days=billed,
                time_share_total_days=sp_total,
                note=_position_note(pos),
            )
            owner_cost_lines.setdefault(owner_id, []).append(line)

            if is_reserve:
                owner_reserve[owner_id] = owner_reserve.get(
                    owner_id, Decimal("0.00")
                ) + amount
            elif pos.cost_group == COST_GROUP_NICHT_UMLAGEFAEHIG:
                owner_nicht[owner_id] = owner_nicht.get(
                    owner_id, Decimal("0.00")
                ) + amount
            else:
                # UMLAGEFAEHIG + GEMISCHT_PRUEFEN -> umlagefaehig subtotal (the
                # owner bears the gross; the umlagefaehig/nicht split for the
                # TENANT is M3, m4 section 4.5).
                owner_umlagefaehig[owner_id] = owner_umlagefaehig.get(
                    owner_id, Decimal("0.00")
                ) + amount

            computation.append(
                OwnerCostStep(
                    cost_entry_id=pos.cost_entry_id,
                    owner_profile_id=None if inp.blocks is not None else owner_id,
                    unit_id=owner_id if inp.blocks is not None else None,
                    since=keys[owner_id].since if inp.blocks is not None else None,
                    category_code=pos.category_code,
                    distribution_key=pos.owner_distribution_key or "",
                    cost_group=pos.cost_group,
                    is_reserve=is_reserve,
                    total_amount=eff_total,
                    key_base_total=base_total,
                    key_base_share=base_share,
                    time_share_days=billed,
                    time_share_total_days=sp_total,
                    exact_share=amount,
                    rounded_amount=amount,
                    note=_position_note(pos),
                )
            )
        sort_order += 1

    # Reserve development (m4 section 3.3) -- fail-loud invariant.
    opening = _money(inp.reserve.opening_balance)
    withdrawals = _money(inp.reserve.withdrawals_total)
    contributions = _money(inp.reserve.contributions_total if inp.reserve.contributions_total is not None else reserve_contrib_total)
    closing = _money(opening + contributions - withdrawals + inp.reserve.overrides_total + inp.reserve.late_cash_total)
    reserve_dev = ReserveDevelopment(
        opening_balance=opening,
        contributions_total=contributions,
        withdrawals_total=withdrawals,
        closing_balance=closing,
        overrides_total=inp.reserve.overrides_total,
        late_cash_total=inp.reserve.late_cash_total,
    )

    if inp.blocks is not None:
        return _block_results(inp, keys, history, owner_cost_lines, owner_umlagefaehig, owner_nicht,
                              computation, reserve_dev, cost_total)

    # Soll per owner (the owner's own Hausgeld block, ADR-0007) and per unit (the Spitze subtrahend, #899).
    plan_by_owner = {a.owner_profile_id: _money(a.plan_advance_total) for a in inp.plan_advances}
    plan_by_unit = {u.unit_id: u for u in inp.plan_units}
    paid_by_owner = {a.owner_profile_id: _money(a.plan_advance_total) for a in inp.paid_advances}
    # Special levies are an additional Soll of the owner the allocation names (#405); their
    # payments are the net booked SONDERZAHLUNG. The shares are cent-exact allocations of the
    # levy, so nothing is rounded here. The owner's own block keeps the owner's shares, the unit's
    # Spitze subtracts the levies of the unit.
    levy_soll_by_owner: dict[uuid.UUID, Decimal] = {}
    levy_soll_by_unit: dict[uuid.UUID, Decimal] = {}
    for levy in inp.special_levies:
        levy_soll_by_owner[levy.owner_profile_id] = (
            levy_soll_by_owner.get(levy.owner_profile_id, Decimal("0.00")) + levy.amount)
        levy_soll_by_unit[levy.unit_id] = levy_soll_by_unit.get(levy.unit_id, Decimal("0.00")) + levy.amount
    levy_paid_by_owner = {a.owner_profile_id: _money(a.plan_advance_total) for a in inp.levy_paid}

    # The Abrechnungsspitze per unit (#899): costs + planned reserve Soll - Hausgeld Soll - levy Soll,
    # one amount, cent-exact, divided among the owners of the unit on the key date.
    unit_results: list[UnitResult] = []
    spitze_by_owner: dict[uuid.UUID, Decimal] = {}
    reserve_soll_by_owner: dict[uuid.UUID, Decimal] = {}
    unit_owner_ids: set[uuid.UUID] = set()
    abr_total = Decimal("0.00")
    for unit in sorted(units, key=lambda u: (u.number, str(u.id))):
        planned = plan_by_unit.get(unit.id)
        plan_advance = _money(planned.plan_advance_total) if planned else Decimal("0.00")
        plan_reserve = _money(planned.plan_reserve_total) if planned else Decimal("0.00")
        levy_soll = _money(levy_soll_by_unit.get(unit.id, Decimal("0.00")))
        if not (unit.id in units_with_cells or plan_advance or plan_reserve or levy_soll):
            continue
        unit_costs = _money(unit_cost.get(unit.id, Decimal("0.00")))
        spitze = _money(unit_costs + plan_reserve - plan_advance - levy_soll)
        shares = _split(spitze, recipients[unit.id])
        for (owner_id, _fraction), share, reserve_share in zip(
            recipients[unit.id], shares, _split(plan_reserve, recipients[unit.id])
        ):
            spitze_by_owner[owner_id] = spitze_by_owner.get(owner_id, Decimal("0.00")) + share
            reserve_soll_by_owner[owner_id] = reserve_soll_by_owner.get(owner_id, Decimal("0.00")) + reserve_share
            unit_owner_ids.add(owner_id)
        abr_total += spitze
        unit_results.append(
            UnitResult(
                unit_id=unit.id,
                unit_number=unit.number,
                key_date=key_date,
                cost_total=unit_costs,
                plan_reserve_soll=plan_reserve,
                plan_advance=plan_advance,
                levy_soll=levy_soll,
                abrechnungsspitze=spitze,
                recipients=tuple(
                    UnitRecipient(owner_profile_id=owner_id, amount=share)
                    for (owner_id, _fraction), share in zip(recipients[unit.id], shares)
                ),
            )
        )

    # Payment-only owners still need their own account balance and credit;
    # this does not add any costs or plan Soll to their resolved Spitze.
    if inp.reserve_paid_contributions is not None:
        owner_reserve = {item.owner_profile_id: item.plan_advance_total for item in inp.reserve_paid_contributions}
    billed_owner_ids = set(owner_cost_lines) | set(plan_by_owner) | unit_owner_ids | set(levy_soll_by_owner)
    all_owner_ids = billed_owner_ids | set(owner_reserve) | set(paid_by_owner) | set(levy_paid_by_owner)

    owners: list[OwnerResult] = []
    plan_advances_total = Decimal("0.00")
    for owner_id in sorted(all_owner_ids, key=str):
        uml = owner_umlagefaehig.get(owner_id, Decimal("0.00"))
        nicht = owner_nicht.get(owner_id, Decimal("0.00"))
        res = owner_reserve.get(owner_id, Decimal("0.00"))
        owner_cost_total = _money(uml + nicht)
        plan_advance = plan_by_owner.get(owner_id, Decimal("0.00"))
        plan_reserve_soll = reserve_soll_by_owner.get(owner_id, Decimal("0.00"))
        levy_soll = _money(levy_soll_by_owner.get(owner_id, Decimal("0.00")))
        levy_paid = levy_paid_by_owner.get(owner_id, Decimal("0.00"))
        levy_balance = _money(levy_soll - levy_paid)
        spitze = _money(spitze_by_owner.get(owner_id, Decimal("0.00")))
        paid = paid_by_owner.get(owner_id)
        account_balance = _money(plan_advance - paid) if paid is not None else None
        plan_advances_total += plan_advance
        owners.append(
            OwnerResult(
                owner_profile_id=owner_id,
                cost_lines=tuple(owner_cost_lines.get(owner_id, [])),
                subtotal_umlagefaehig=_money(uml),
                subtotal_nicht_umlagefaehig=_money(nicht),
                subtotal_reserve=_money(res),
                owner_cost_total=owner_cost_total,
                plan_advance=plan_advance,
                plan_reserve_soll=plan_reserve_soll,
                levy_soll=levy_soll,
                levy_paid=levy_paid,
                levy_balance=levy_balance,
                abrechnungsspitze=spitze,
                paid_advances=paid_by_owner.get(owner_id),
                account_balance=account_balance,
                payment_amount=_money(spitze + account_balance + levy_balance) if account_balance is not None else None,
                # A payer whose reserve contribution nets to 0,00 (a former owner credited in full, #917) has none to check.
                reserve_notice='Rücklagenzahlung ohne Kosten- oder Planposition. Bitte prüfen Sie die Eigentümerzuordnung.'
                    if owner_id not in billed_owner_ids and res != 0 else None,
            )
        )

    return WegResult(
        owners=tuple(owners),
        computation=tuple(computation),
        reserve=reserve_dev,
        cost_total=_money(cost_total),
        reserve_contributions_total=contributions,
        plan_advances_total=_money(plan_advances_total),
        abrechnungsspitze_total=_money(abr_total),
        units=tuple(unit_results),
    )


def _block_results(inp, keys, history, lines, umlage, other, computation, reserve, cost_total) -> WegResult:
    """Subtract the whole unit's obligations once, settle each group's own account separately."""
    from collections import defaultdict

    data = inp.blocks
    zero = Decimal("0.00")
    numbers = {u.id: u.number for u in inp.units}
    planned = {u.unit_id: u.plan_reserve_total for u in inp.plan_units}
    advances, levies, due = defaultdict(Decimal), defaultdict(Decimal), defaultdict(Decimal)
    for block, amount in data.hausgeld_soll.items():
        advances[block.unit_id] += amount
    for levy in inp.special_levies:
        block = block_of(history[levy.unit_id], levy.unit_id, levy.due_date)
        due[block] += levy.amount
        levies[levy.unit_id] += levy.amount

    included = set(data.record_blocks) | set(data.hausgeld_soll) | set(due)
    included.update(b for b, value in data.reserve_paid.items() if value)
    units = []
    spitzen = {}
    for u in sorted(numbers, key=lambda u: (numbers[u], u)):
        advance, contribution, levy = advances[u], planned.get(u, zero), levies[u]
        if not (u in lines or advance or contribution or levy):
            continue
        key = keys[u]
        included.add(key)
        costs = umlage.get(u, zero) + other.get(u, zero)
        spitzen[key] = costs + contribution - advance - levy
        units.append(UnitResult(unit_id=u, unit_number=numbers[u], key_date=inp.period_end, since=key.since,
                                cost_total=costs, plan_reserve_soll=contribution, plan_advance=advance,
                                levy_soll=levy, abrechnungsspitze=spitzen[key], recipients=()))

    results = []
    for b in sorted(included, key=lambda b: (numbers[b.unit_id], b.unit_id, b.since)):
        u = b.unit_id
        key_date = keys[u] == b
        uml = umlage.get(u, zero) if key_date else zero
        nicht = other.get(u, zero) if key_date else zero
        paid_reserve = data.reserve_paid.get(b, zero)
        advance, paid = data.hausgeld_soll.get(b, zero), data.paid.get(b, zero)
        levy, levy_paid = due.get(b, zero), data.levy_paid.get(b, zero)
        balance, levy_balance = advance - paid, levy - levy_paid
        spitze = spitzen.get(b, zero)
        results.append(BlockResult(
            unit_id=u, unit_number=numbers[u], since=b.since, owner_profile_ids=tuple(sorted(data.owners[b])),
            cost_lines=tuple(lines.get(u, ())) if key_date else (), subtotal_umlagefaehig=uml,
            subtotal_nicht_umlagefaehig=nicht, owner_cost_total=uml + nicht, subtotal_reserve=paid_reserve,
            plan_advance=advance, paid_advances=paid, plan_reserve_soll=planned.get(u, zero) if key_date else zero,
            levy_soll=levy, levy_paid=levy_paid, levy_balance=levy_balance, account_balance=balance,
            abrechnungsspitze=spitze, payment_amount=spitze + balance + levy_balance,
            reserve_notice='Rücklagenzahlung ohne Kosten- oder Planposition. Bitte prüfen Sie die Eigentümerzuordnung.'
                if paid_reserve and not (key_date or advance or levy) else None))
    return WegResult(owners=(), blocks=tuple(results), units=tuple(units), computation=tuple(computation),
                     reserve=reserve, reserve_contributions_total=reserve.contributions_total, cost_total=_money(cost_total),
                     plan_advances_total=sum(advances.values(), zero), abrechnungsspitze_total=sum(spitzen.values(), zero))


def _german_date(day: date) -> str:
    return day.strftime("%d.%m.%Y")


def _german_money(amount: Decimal) -> str:
    return f"{amount:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


def _payment_note(pos: WegCostPositionInput) -> str:
    """When a PAYMENT_YEAR position was paid: the value dates of its bank lines and a declared date (#903)."""
    parts = []
    if pos.evidence_dates:
        parts.append("gezahlt am " + ", ".join(_german_date(day) for day in pos.evidence_dates))
    if pos.declared_date is not None:
        parts.append("laut Erklärung gezahlt am " + _german_date(pos.declared_date))
    note = "; ".join(parts)
    charged = pos.paid_in_period + pos.caught_up
    if charged != pos.gross_amount:
        note += f" (Zahlung {_german_money(charged)} € von {_german_money(pos.gross_amount)} €)"
    return note


def _position_note(pos: WegCostPositionInput) -> str:
    """A short, prueffest note for a WEG position line (m4 section 3/4)."""
    if pos.reserve_relevant:
        return "Zufuehrung Erhaltungsruecklage (keine Kostenumlage)"
    base = ""
    if pos.cost_group == COST_GROUP_NICHT_UMLAGEFAEHIG:
        base = "nicht umlagefaehig (Eigentuemerkosten)"
    elif pos.owner_distribution_key == "EXTERNE_ABRECHNUNG":
        base = "extern abgerechnet"
    if pos.charge_basis == CHARGE_PAYMENT_YEAR:
        return " · ".join(part for part in (base, _payment_note(pos)) if part)
    return base
