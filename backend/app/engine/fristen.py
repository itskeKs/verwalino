"""M9 Fristen engine -- PURE functions for deadline/obligation monitoring.

HARD RULE (same as the rest of app/engine, SDD section 16):
  This module contains ONLY pure computation. It MUST NOT import from
  app.models, app.repositories, app.services, app.api, sqlalchemy, fastapi,
  or perform any DB / HTTP / file I/O. Everything in and out is date, int and
  frozen dataclasses. This is what makes the deadline arithmetic testable in
  isolation and keeps the legal date rules in one reviewable place.

Scope (SDD section 12, roadmap M9):
  1. BK-Abrechnung (section 556 III BGB): deadline = period_end + 12 months
     (HARD, statutory). An obligation exists for a MIET/MISCH property + fiscal
     year that has confirmed costs and at least one tenant lease but NO
     finalized BK_MIETER settlement covering it.
  2. WEG-Jahresabrechnung + Vermoegensbericht: deadline per WEG year
     PROVISIONAL [section 18/fachlich] -- WEMoG/section 28 does not fix a hard
     calendar date the way 556 III does; "promptly after year end" is the norm.
     We use a provisional offset (default: end of the following year).
  3. Wirtschaftsplan for the COMING year: due per WEG; PROVISIONAL due date.
  4. Overdue open items (aggregate count, from M6).
  5. Beleg-Aufbewahrung (retention_until) -- nachrichtlich (informational).

Output: a flat list of DeadlineItem (kind, reference, due_date, status). The
service layer assembles the inputs from ORM rows and maps the result to the
read-only API. Read-only, RBAC, tenant-scoped -- enforced by the service/API,
NOT here (the engine has no notion of tenant or role).

NO money in this module; everything is dates/counts. Date discipline: dates
only (datetime.date), calendar arithmetic, no timezone.
"""

from __future__ import annotations

import uuid
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

# ---------------------------------------------------------------------------
# Deadline kinds (controlled vocabulary, stable string keys for the API/UI).
# ---------------------------------------------------------------------------
KIND_BK_ABRECHNUNG = "BK_ABRECHNUNG"          # section 556 III BGB (HARD)
KIND_WEG_JAHRESABRECHNUNG = "WEG_JAHRESABRECHNUNG"  # [section 18/fachlich]
KIND_WEG_VERMOEGENSBERICHT = "WEG_VERMOEGENSBERICHT"  # [section 18/fachlich]
KIND_WIRTSCHAFTSPLAN = "WIRTSCHAFTSPLAN"      # coming year, [section 18/fachlich]
KIND_OFFENE_POSTEN = "OFFENE_POSTEN"          # overdue-item aggregate
KIND_BELEG_AUFBEWAHRUNG = "BELEG_AUFBEWAHRUNG"  # retention (nachrichtlich)

# ---------------------------------------------------------------------------
# Status vocabulary.
# ---------------------------------------------------------------------------
STATUS_OK = "OK"            # done / no action (e.g. a finalized settlement exists)
STATUS_UPCOMING = "UPCOMING"  # due in the future, within the look-ahead window
STATUS_DUE = "DUE"          # due now / very soon (within DUE_SOON_DAYS of deadline)
STATUS_OVERDUE = "OVERDUE"  # deadline passed without fulfilment, or a positive overdue-item count
STATUS_INFO = "INFO"        # purely informational (retention)

# ---------------------------------------------------------------------------
# [section 18/fachlich] Provisional rule parameters -- must be validated by a
# legal expert before productive use. Centralised here, overridable per call.
# ---------------------------------------------------------------------------

# How many days before the deadline an item flips from UPCOMING to DUE.
DUE_SOON_DAYS: int = 90

# How far into the future we surface UPCOMING items (a Fristenmonitor should not
# list a deadline that is years away). Items further out are omitted.
LOOK_AHEAD_DAYS: int = 365

# [section 18/fachlich] PROVISIONAL: months after the WEG fiscal-year end by
# which the Jahresabrechnung / Vermoegensbericht is expected. The WEMoG sets no
# hard date; a common practice is "within the following year". 12 months is a
# provisional, clearly-marked default and is NOT a statutory deadline.
WEG_ABRECHNUNG_MONTHS_AFTER_YEAR_END: int = 12

# [section 18/fachlich] PROVISIONAL: the Wirtschaftsplan for the coming year is
# typically resolved before / at the start of that year. We mark a plan for
# (reference_year + 1) as due; the provisional deadline is the start of that
# coming year.
# (No extra parameter needed; see upcoming_wirtschaftsplaene.)


def _add_months(d: date, months: int) -> date:
    """Add `months` calendar months to a date, clamping the day if needed.

    Pure calendar arithmetic (no dateutil). E.g. period_end 2024-12-31 + 12
    months -> 2025-12-31; 2024-01-31 + 1 month -> 2024-02-29 (clamped).
    """
    total = (d.year * 12 + (d.month - 1)) + months
    year, month = divmod(total, 12)
    month += 1
    # clamp day to the last valid day of the target month
    if month == 12:
        next_month_first = date(year + 1, 1, 1)
    else:
        next_month_first = date(year, month + 1, 1)
    last_day = date.fromordinal(next_month_first.toordinal() - 1).day
    return date(year, month, min(d.day, last_day))


def _status_for(deadline: date, reference_date: date) -> str:
    """Classify a deadline relative to the reference date (PROVISIONAL thresholds).

    OVERDUE  : deadline < reference_date (passed).
    DUE      : 0 <= (deadline - reference_date) <= DUE_SOON_DAYS.
    UPCOMING : DUE_SOON_DAYS < (deadline - reference_date) <= LOOK_AHEAD_DAYS.
    (further out -> caller omits the item.)
    """
    delta_days = (deadline - reference_date).days
    if delta_days < 0:
        return STATUS_OVERDUE
    if delta_days <= DUE_SOON_DAYS:
        return STATUS_DUE
    return STATUS_UPCOMING


# ===========================================================================
# Inputs (frozen copies; the service maps ORM rows to these at the read-edge).
# ===========================================================================
@dataclass(frozen=True)
class FiscalYearObligationInput:
    """One (property, fiscal year) for which an abrechnungs obligation MAY exist.

    The service derives the candidate fiscal years from the service periods of
    the confirmed cost entries of a property (grouped by the property's
    fiscal_year_start_month) and supplies the period bounds it computed. The
    engine does NOT re-derive periods from costs -- it takes the bounds and the
    booleans and classifies. period_start/period_end are tag-inclusive
    (last day of the fiscal year).

    [section 18/fachlich] The exact period boundaries of a settlement year
    (calendar vs. fiscal, how a stray cost outside the year is handled) follow
    the property convention; the precise legal mapping is a M3/M4 + fachlich
    question. The engine only needs the bounds the service computed.
    """

    property_id: uuid.UUID
    property_name: str
    management_type: str  # MIET | WEG | SEV | MISCH
    fiscal_year_label: str  # e.g. "2024" or "2024/2025" (display)
    period_start: date
    period_end: date  # tag-inclusive last day of the fiscal year
    has_confirmed_costs: bool
    has_tenant_lease: bool  # at least one lease overlapping the period (BK relevance)
    has_finalized_bk: bool  # a finalized BK_MIETER run covers this period
    has_finalized_weg_abrechnung: bool  # finalized WEG_JAHRESABRECHNUNG
    has_finalized_vermoegensbericht: bool  # finalized VERMOEGENSBERICHT


@dataclass(frozen=True)
class WirtschaftsplanObligationInput:
    """A WEG property + the plan_year it should have a Wirtschaftsplan for.

    The service supplies (property, coming_year, has_finalized_plan). The coming
    year is reference_date.year + 1 (the plan is forward-looking).
    """

    property_id: uuid.UUID
    property_name: str
    plan_year: int
    has_finalized_plan: bool


@dataclass(frozen=True)
class OverdueItemsInput:
    """The count of overdue open items (from the M6 derivation).

    The service runs the M6 account_statement + find_overdue_items per
    lease/owner and supplies the aggregate count. The engine surfaces it as an
    OVERDUE/OK item (it does not recompute Mahnwesen).
    """

    overdue_item_count: int


@dataclass(frozen=True)
class RetentionAnchorInput:
    """Nachrichtlich: the earliest upcoming retention expiry of a document group.

    Aggregated by the service (e.g. the minimum retention_until over all
    invoice_documents / settlement_runs of the org that is still in the future,
    plus the count). Surfaced as INFO. NEVER an action item -- retention
    expiry only ENABLES a later DSGVO purge (ADR-0012), it does not demand one.
    """

    label: str
    earliest_retention_until: date | None
    document_count: int
    coverage_complete: bool = True


# ===========================================================================
# Output.
# ===========================================================================
@dataclass(frozen=True)
class DeadlineItem:
    """One row of the Fristenmonitor (read-only).

    `kind`       -- one of the KIND_* constants.
    `reference`  -- human-readable subject (property name + period / year).
    `due_date`   -- the (possibly provisional) deadline; None for undated entries.
    `status`     -- one of the STATUS_* constants.
    `is_statutory` -- True only for the HARD section 556 III BK deadline.
    `is_provisional` -- True where the deadline rule is [section 18/fachlich].
    `detail`     -- optional extra context (counts, notes).
    """

    kind: str
    reference: str
    due_date: date | None
    status: str
    is_statutory: bool = False
    is_provisional: bool = False
    property_id: uuid.UUID | None = None
    detail: str = ""


# ===========================================================================
# BK-Abrechnung (section 556 III BGB) -- HARD deadline = period_end + 12 months.
# ===========================================================================
def bk_deadline(period_end: date) -> date:
    """The statutory BK abrechnungs deadline: end of period + 12 months.

    section 556 Abs. 3 BGB: the landlord must deliver the operating-cost
    statement within 12 months of the end of the settlement period. This is the
    ONE hard, non-provisional date rule in this module.
    """
    return _add_months(period_end, 12)


def evaluate_bk_obligations(
    obligations: list[FiscalYearObligationInput],
    reference_date: date,
) -> list[DeadlineItem]:
    """BK obligations for MIET/MISCH properties (section 556 III, HARD).

    An obligation is RELEVANT iff the (property, fiscal year) has confirmed
    costs AND at least one tenant lease overlapping the period (a pure-WEG year
    with no tenant has no BK statement). If a finalized BK_MIETER run already
    covers it -> STATUS_OK (done). Otherwise the deadline = period_end + 12
    months and the status follows _status_for. UPCOMING items beyond the
    look-ahead window are omitted.
    """
    items: list[DeadlineItem] = []
    for ob in obligations:
        if ob.management_type not in ("MIET", "MISCH"):
            continue
        if not ob.has_confirmed_costs or not ob.has_tenant_lease:
            continue
        deadline = bk_deadline(ob.period_end)
        if ob.has_finalized_bk:
            items.append(
                DeadlineItem(
                    kind=KIND_BK_ABRECHNUNG,
                    reference=f"{ob.property_name} – BK {ob.fiscal_year_label}",
                    due_date=deadline,
                    status=STATUS_OK,
                    is_statutory=True,
                    property_id=ob.property_id,
                    detail="Finalisierte BK-Abrechnung vorhanden.",
                )
            )
            continue
        status = _status_for(deadline, reference_date)
        if status == STATUS_UPCOMING and (deadline - reference_date).days > LOOK_AHEAD_DAYS:
            continue
        items.append(
            DeadlineItem(
                kind=KIND_BK_ABRECHNUNG,
                reference=f"{ob.property_name} – BK {ob.fiscal_year_label}",
                due_date=deadline,
                status=status,
                is_statutory=True,
                property_id=ob.property_id,
                detail="Frist = Abrechnungszeitraum-Ende + 12 Monate (§ 556 Abs. 3 BGB).",
            )
        )
    return items


# ===========================================================================
# WEG-Jahresabrechnung + Vermoegensbericht -- PROVISIONAL [section 18/fachlich].
# ===========================================================================
def weg_abrechnung_deadline(period_end: date) -> date:
    """[section 18/fachlich] PROVISIONAL WEG abrechnungs deadline.

    period_end + WEG_ABRECHNUNG_MONTHS_AFTER_YEAR_END months. NOT statutory:
    the WEMoG sets no hard calendar date for the Jahresabrechnung. Provisional,
    clearly marked, must be confirmed by a legal expert.
    """
    return _add_months(period_end, WEG_ABRECHNUNG_MONTHS_AFTER_YEAR_END)


def evaluate_weg_obligations(
    obligations: list[FiscalYearObligationInput],
    reference_date: date,
) -> list[DeadlineItem]:
    """WEG Jahresabrechnung + Vermoegensbericht per WEG fiscal year (PROVISIONAL).

    For WEG/MISCH properties with confirmed costs: a Jahresabrechnung and a
    Vermoegensbericht (section 28 IV WEG) are each expected per year. Both are
    marked is_provisional=True. A finalized run of the respective type ->
    STATUS_OK; otherwise the provisional deadline + _status_for. Two separate
    DeadlineItems (Abrechnung, Vermoegensbericht) so each can be tracked.
    """
    items: list[DeadlineItem] = []
    for ob in obligations:
        if ob.management_type not in ("WEG", "MISCH"):
            continue
        if not ob.has_confirmed_costs:
            continue
        deadline = weg_abrechnung_deadline(ob.period_end)

        # Jahresabrechnung
        items.extend(
            _weg_item(
                ob,
                deadline,
                reference_date,
                kind=KIND_WEG_JAHRESABRECHNUNG,
                done=ob.has_finalized_weg_abrechnung,
                subject="Jahresabrechnung",
                done_detail="Finalisierte WEG-Jahresabrechnung vorhanden.",
                open_detail=(
                    "Vorläufige Frist (WEMoG setzt keine "
                    "harte Kalenderfrist); fachlich zu bestätigen."
                ),
            )
        )
        # Vermoegensbericht (section 28 IV WEG)
        items.extend(
            _weg_item(
                ob,
                deadline,
                reference_date,
                kind=KIND_WEG_VERMOEGENSBERICHT,
                done=ob.has_finalized_vermoegensbericht,
                subject="Vermögensbericht (§ 28 Abs. 4 WEG)",
                done_detail="Finalisierter Vermögensbericht vorhanden.",
                open_detail=(
                    "Vorläufige Frist; fachlich zu bestätigen."
                ),
            )
        )
    return items


def _weg_item(
    ob: FiscalYearObligationInput,
    deadline: date,
    reference_date: date,
    *,
    kind: str,
    done: bool,
    subject: str,
    done_detail: str,
    open_detail: str,
) -> list[DeadlineItem]:
    if done:
        return [
            DeadlineItem(
                kind=kind,
                reference=f"{ob.property_name} – {subject} {ob.fiscal_year_label}",
                due_date=deadline,
                status=STATUS_OK,
                is_provisional=True,
                property_id=ob.property_id,
                detail=done_detail,
            )
        ]
    status = _status_for(deadline, reference_date)
    if status == STATUS_UPCOMING and (deadline - reference_date).days > LOOK_AHEAD_DAYS:
        return []
    return [
        DeadlineItem(
            kind=kind,
            reference=f"{ob.property_name} – {subject} {ob.fiscal_year_label}",
            due_date=deadline,
            status=status,
            is_provisional=True,
            property_id=ob.property_id,
            detail=open_detail,
        )
    ]


# ===========================================================================
# Wirtschaftsplan for the coming year -- PROVISIONAL [section 18/fachlich].
# ===========================================================================
def evaluate_wirtschaftsplan_obligations(
    obligations: list[WirtschaftsplanObligationInput],
    reference_date: date,
) -> list[DeadlineItem]:
    """A Wirtschaftsplan is due for the COMING year for each WEG (PROVISIONAL).

    Provisional deadline = the start of the plan year (Jan 1 of plan_year): the
    plan should ideally be resolved before the year it covers begins. If a
    finalized plan for that year exists -> STATUS_OK; otherwise _status_for.
    is_provisional=True (no statutory calendar date).
    """
    items: list[DeadlineItem] = []
    for ob in obligations:
        deadline = date(ob.plan_year, 1, 1)
        if ob.has_finalized_plan:
            status = STATUS_OK
            detail = "Finalisierter Wirtschaftsplan vorhanden."
        else:
            status = _status_for(deadline, reference_date)
            if status == STATUS_UPCOMING and (deadline - reference_date).days > LOOK_AHEAD_DAYS:
                continue
            detail = (
                "Vorläufige Frist (Plan für das kommende "
                "Jahr); fachlich zu bestätigen."
            )
        items.append(
            DeadlineItem(
                kind=KIND_WIRTSCHAFTSPLAN,
                reference=f"{ob.property_name} – Wirtschaftsplan {ob.plan_year}",
                due_date=deadline,
                status=status,
                is_provisional=True,
                property_id=ob.property_id,
                detail=detail,
            )
        )
    return items


# ===========================================================================
# Overdue open items + informational retention.
# ===========================================================================
def evaluate_overdue_items(overdue: OverdueItemsInput) -> list[DeadlineItem]:
    """Surface the overdue-open-item count as a single OVERDUE/OK item (M6/M7).

    > 0 overdue items -> STATUS_OVERDUE (action: consider Mahnwesen). 0 -> STATUS_OK.
    No deadline date (it is a running aggregate, not a single Frist).
    """
    if overdue.overdue_item_count <= 0:
        return [
            DeadlineItem(
                kind=KIND_OFFENE_POSTEN,
                reference="Überfällige offene Posten",
                due_date=None,
                status=STATUS_OK,
                detail="Keine überfälligen offenen Posten.",
            )
        ]
    items = "überfälliger" if overdue.overdue_item_count == 1 else "überfällige"
    return [
        DeadlineItem(
            kind=KIND_OFFENE_POSTEN,
            reference="Überfällige offene Posten",
            due_date=None,
            status=STATUS_OVERDUE,
            detail=f"{overdue.overdue_item_count} {items} Posten (Mahnwesen prüfen).",
        )
    ]


def evaluate_retention_anchors(
    anchors: list[RetentionAnchorInput],
    reference_date: date,
) -> list[DeadlineItem]:
    """Surface upcoming Beleg-Aufbewahrungs-Abläufe as INFO items (nachrichtlich).

    Retention expiry is INFORMATIONAL only: it ENABLES a later DSGVO purge
    (ADR-0012), never demands an action. Always STATUS_INFO. An anchor with no
    upcoming expiry (all retention in the past or no documents) is still listed
    as INFO with a neutral note.
    """
    items: list[DeadlineItem] = []
    for a in anchors:
        # Only a released receipt has a retention date, so only released ones are counted.
        documents = f"{a.document_count} {'freigegebener Beleg' if a.document_count == 1 else 'freigegebene Belege'}"
        if not a.coverage_complete:
            detail = "Aufbewahrungsübersicht nicht verfügbar; die Belegzuordnung ist noch unvollständig."
        elif a.earliest_retention_until is None or a.document_count == 0:
            detail = "Noch keine freigegebenen Belege; die Aufbewahrungsfrist beginnt mit der Freigabe."
        else:
            detail = f"{documents}; frühester Aufbewahrungsablauf {a.earliest_retention_until:%d.%m.%Y}."
        items.append(
            DeadlineItem(
                kind=KIND_BELEG_AUFBEWAHRUNG,
                reference=a.label,
                due_date=a.earliest_retention_until if a.coverage_complete else None,
                status=STATUS_INFO,
                detail=detail,
            )
        )
    return items


# ===========================================================================
# Top-level assembly + deterministic ordering.
# ===========================================================================
# Sort priority of a status in the monitor (most urgent first).
_STATUS_RANK = {
    STATUS_OVERDUE: 0,
    STATUS_DUE: 1,
    STATUS_UPCOMING: 2,
    STATUS_INFO: 3,
    STATUS_OK: 4,
}


def build_fristenmonitor(
    fiscal_obligations: list[FiscalYearObligationInput],
    wirtschaftsplan_obligations: list[WirtschaftsplanObligationInput],
    overdue: OverdueItemsInput | None,
    retention_anchors: list[RetentionAnchorInput],
    reference_date: date,
) -> list[DeadlineItem]:
    """Assemble the full Fristenmonitor from all input groups (deterministic).

    Order: by status urgency (OVERDUE -> DUE -> UPCOMING -> INFO -> OK), then by
    due_date (None last), then by kind; items that tie keep the order the caller
    passes them in -- so the same inputs in the same order always produce the same
    monitor (prueffest, testable).
    """
    items: list[DeadlineItem] = []
    items += evaluate_bk_obligations(fiscal_obligations, reference_date)
    items += evaluate_weg_obligations(fiscal_obligations, reference_date)
    items += evaluate_wirtschaftsplan_obligations(
        wirtschaftsplan_obligations, reference_date
    )
    if overdue is not None:
        items += evaluate_overdue_items(overdue)
    items += evaluate_retention_anchors(retention_anchors, reference_date)

    def _key(it: DeadlineItem):
        return (
            _STATUS_RANK.get(it.status, 99),
            it.due_date or date.max,
            it.kind,
        )

    # Stable: items that tie keep the order the caller passes them in (properties in German order).
    return sorted(items, key=_key)


# State codes follow ISO 3166-2:DE. Only statewide holidays are derivable here;
# Augsburg, Bavarian Assumption and local Corpus Christi need municipality data.
FederalState = Literal[
    'BW', 'BY', 'BE', 'BB', 'HB', 'HH', 'HE', 'MV',
    'NI', 'NW', 'RP', 'SL', 'SN', 'ST', 'SH', 'TH',
]


def public_holidays(year: int, federal_state: FederalState | None = None) -> frozenset[date]:
    """German nationwide/statewide holidays; modern rules with dated additions.

    Sources and historical boundaries are documented in bank-and-payments.md.
    An absent state deliberately includes only holidays shared nationwide.
    """
    # Gregorian Easter (Meeus/Jones/Butcher), using integer arithmetic only.
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    easter = date(year, month, day + 1)
    holidays = {date(year, month, day) for month, day in
                ((1, 1), (5, 1), (10, 3), (12, 25), (12, 26))}
    holidays.update(easter + timedelta(days=offset) for offset in (-2, 1, 39, 50))
    if federal_state in ('BW', 'BY', 'ST'):
        holidays.add(date(year, 1, 6))
    if federal_state in ('BW', 'BY', 'HE', 'NW', 'RP', 'SL'):
        holidays.add(easter + timedelta(days=60))
    if federal_state == 'BB':
        holidays.update((easter, easter + timedelta(days=49)))
    if federal_state == 'SL':
        holidays.add(date(year, 8, 15))
    if federal_state in ('BW', 'BY', 'NW', 'RP', 'SL'):
        holidays.add(date(year, 11, 1))
    if (year == 2017 or federal_state in ('BB', 'MV', 'SN', 'ST', 'TH')
            or year >= 2018 and federal_state in ('HB', 'HH', 'NI', 'SH')):
        holidays.add(date(year, 10, 31))
    if federal_state == 'BE' and year >= 2019 or federal_state == 'MV' and year >= 2023:
        holidays.add(date(year, 3, 8))
    if federal_state == 'TH' and year >= 2019:
        holidays.add(date(year, 9, 20))
    if federal_state == 'SN':
        last = date(year, 11, 22)
        holidays.add(last - timedelta(days=(last.weekday() - 2) % 7))
    if federal_state == 'BE':
        if year in (2020, 2025):
            holidays.add(date(year, 5, 8))
        if year == 2028:
            holidays.add(date(year, 6, 17))
    return frozenset(holidays)


def third_working_day(
    year: int, month: int, holidays: frozenset[date], *, start_date: date | None = None,
) -> date:
    """Rent deadline under § 556b(1) BGB, BGH VIII ZR 129/09: no Saturdays.

    Count inclusively from the actual rental interval's start (month start by
    default). The caller supplies holidays for every year the count can touch.
    """
    current = start_date if start_date is not None else date(year, month, 1)
    remaining = 3
    while True:
        if current.weekday() < 5 and current not in holidays:
            remaining -= 1
            if remaining == 0:
                return current
        current += timedelta(days=1)


def owner_due_date(
    year: int, month: int, monthly_due_day: int | None = None,
    *, federal_state: FederalState | None = None,
) -> date:
    """Select the resolved calendar day, then shift under § 193 BGB.

    Unlike tenant rent, this does not count three working days. Historical
    NULL means day one. Historical 29–31 clamp to month end before the shift;
    stored resolution values and frozen documents remain unchanged.
    """
    day = monthly_due_day if monthly_due_day is not None else 1
    if not 1 <= day <= 31:
        raise ValueError('Monthly due day must be between 1 and 31')
    return next_working_day(date(year, month, min(day, monthrange(year, month)[1])), federal_state)


def next_working_day(day: date, federal_state: FederalState | None = None) -> date:
    """`day` itself when it is a working day, otherwise the next one: not a Saturday, a Sunday or a holiday (§ 193 BGB)."""
    while day.weekday() >= 5 or day in public_holidays(day.year, federal_state):
        day += timedelta(days=1)
    return day


def owner_installment_due_date(
    year: int, month: int, monthly_due_day: int | None = None,
    *, plan_start: date | None = None, plan_end: date | None = None,
    federal_state: FederalState | None = None,
) -> date:
    """The day the Hausgeld installment of a calendar month falls due, inside its plan's period (#898).

    The regular due date (`owner_due_date`), moved to the next working day on or after the plan's first
    day when it lies before it (a plan that begins after the due day of its first month, § 193 BGB when
    that day is a weekend or a holiday), and to the plan's last day when it lies after it (the last
    installment of a plan that ends before its due day). Without a plan start or end that side stays as it
    is. The owner on this date owes the whole installment.
    """
    due = owner_due_date(year, month, monthly_due_day, federal_state=federal_state)
    if plan_start is not None and due < plan_start:
        due = next_working_day(plan_start, federal_state)
    if plan_end is not None and due > plan_end:
        due = plan_end
    return due
