"""What the parts of a payment record read of the frozen reserve ledger of a statement (#1119, `ledger_facts`).

The rows are those the reserve ledger writes (`ReserveLedgerService.read`), worked out by hand: a cash row per payment
(`CONTRIBUTION` in the period, `LATE_CASH` with the component `CONTRIBUTION` for a payment of an earlier period), the split
correction of the own period (`correction` `SPLIT_RESERVE`, dated its last day, the #917 catch-up row of a payer credited in
full as well), a late split row dated the last day of an earlier period, the planned contribution of an owner (`PLANNED`); a
withdrawal, an override and a payment without a figure are none of the facts.
"""
from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest

from app.repositories.weg_payment_year_repo import ledger_facts

pytestmark = pytest.mark.no_db

D = Decimal
ANNA, BERND = uuid.UUID(int=1), uuid.UUID(int=2)
SHARE, HAUSGELD, LATE, WITHDRAWAL = (uuid.UUID(int=n) for n in (10, 11, 12, 13))
START, END = date(2026, 1, 1), date(2026, 12, 31)


def row(kind, amount, **extra):
    return {"kind": kind, "amount": amount, **extra}


def test_the_cash_rows_the_planned_contribution_and_the_split_rows_of_a_ledger_are_its_facts():
    rows = [
        row("PLANNED", "100.00", owner_profile_id=str(ANNA), date="2026-01-31"),
        row("PLANNED", "100.00", owner_profile_id=str(ANNA), date="2026-02-28"),
        row("CONTRIBUTION", "50.00", payment_id=str(HAUSGELD), owner_profile_id=str(ANNA), date="2026-03-01"),
        row("CONTRIBUTION", "400.00", payment_id=str(SHARE), owner_profile_id=str(ANNA), date="2026-04-01"),
        # the split of the own period: 300 left the reserve for Anna
        row("CONTRIBUTION", "-300.00", owner_profile_id=str(ANNA), date="2026-12-31", correction="SPLIT_RESERVE"),
        # a late booking of 2025 that the ledger lists, and the late split row that puts 120 of 2025 back into the reserve
        row("LATE_CASH", "600.00", component="CONTRIBUTION", payment_id=str(LATE), owner_profile_id=str(ANNA), date="2025-12-15"),
        row("LATE_CASH", "120.00", component="CONTRIBUTION", owner_profile_id=str(ANNA), date="2025-12-31", correction="SPLIT_RESERVE"),
        # a withdrawal (late or not) is no cash of a payment of the owners
        row("WITHDRAWAL", "30.00", payment_id=str(WITHDRAWAL), date="2026-05-01"),
        row("LATE_CASH", "-20.00", component="WITHDRAWAL", payment_id=str(uuid.UUID(int=14)), date="2025-12-20"),
        # no figure for the payment: UNASSIGNED rows are no cash rows
        row("UNASSIGNED", "70.00", payment_id=str(uuid.UUID(int=15)), owner_profile_id=str(ANNA), date="2026-06-01"),
    ]
    facts = ledger_facts(rows, START, END)
    assert facts.lam == {HAUSGELD: D("50.00"), SHARE: D("400.00"), LATE: D("600.00")}
    assert facts.planned == {ANNA: D("200.00")}
    assert facts.split == {ANNA: D("300.00")}                              # what its own period took out
    assert facts.late == ((ANNA, date(2025, 12, 31), D("-120.00")),)       # a row that puts 120 back has taken out -120
    assert facts.late_listed == frozenset({LATE})


def test_the_catch_up_row_of_a_payer_credited_in_full_is_part_of_the_split_of_its_own_period():
    # K1: Anna, a payer without a unit, is credited a share of 400 in 2026 that the assigned-month year before could not count.
    # Her statement books no split row of its own cash (the share is of 2025) but the catch-up row of 400 (a `LATE_CASH` row of
    # the component `CONTRIBUTION`, dated the last day of its own period, `correction` `SPLIT_RESERVE`): it is the split of 2026.
    rows = [row("LATE_CASH", "-400.00", component="CONTRIBUTION", owner_profile_id=str(ANNA), date="2026-12-31",
                correction="SPLIT_RESERVE")]
    facts = ledger_facts(rows, START, END)
    assert (facts.split, facts.late, facts.late_listed) == ({ANNA: D("400.00")}, (), frozenset())


def test_a_ledger_without_rows_or_without_the_split_books_nothing():
    assert ledger_facts(None, START, END).split == {}
    assert ledger_facts([], START, END).late == ()
    # v0.4.0 booked cash rows only: no split of its own period, so the rule over its holdings never matches a non-zero split
    rows = [row("CONTRIBUTION", "1000.00", payment_id=str(SHARE), owner_profile_id=str(BERND), date="2025-11-20")]
    facts = ledger_facts(rows, date(2025, 1, 1), date(2025, 12, 31))
    assert (facts.lam, facts.split) == ({SHARE: D("1000.00")}, {})
