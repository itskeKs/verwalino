"""Fixtures of statements frozen by older engines, produced by the code that froze them (#1118, ADR 0018).

    python3 backend/tests/weg_older/generate.py <commit> <row>

The guard rows of `tests/weg_record_rows.py` that name a statement of an older engine ("by A", "AM", "A0") load what such an
engine froze. That is never head code with a patched version string and never a model: this script checks out `<commit>` as a
detached worktree beside the repository (`../verwalino-fixture-<sha>`, removed afterwards, also on an error), puts its
`backend/` first on the import path and replays the row's events over fake payments, calling that tree's own functions where
its engine froze a figure:

- `9f55d872` (v0.4.0, engine m4.4.0), `f5bfba6d` (v0.5.0, m4.10.0): `PaymentService.derive_hausgeld_total_for_period` and, from
  m4.10.0, `derive_special_levy_total_for_period`, over a fake repository that serves the payments of the owner;
- `c9400a36` (v0.5.1, m4.17.0): the same two with the statement of the year before as `previous` (a year counted by the
  assigned month, #907), selected as that tree selected it: the member no correction pointer names;
- `efa14c70` (m4.18.0 before PR #1068, the same selection) and `9bc98cd3` (m4.18.0 after it, the standing member):
  `app.engine.payment_record.build_payment_record` of that tree, whose record the statement froze.

Every older statement also captures what the reserve ledger of its own tree books (`payload.ledger` and `payload.ledger_balances`):
the tree's own `ReserveLedgerService.read` runs over a fake repository that serves the row's payments and plan and the history that
tree would read, so that the rows of the ledger (v0.4.0 books no split correction; v0.5.0 on book it and the late rows of an earlier
period, v0.5.1 the rows of #917) are what that code wrote and not what the head's ledger would write (#1119, #1120):

- the history is the earlier statements of the row as finalized runs (period, `finalized_at`, the frozen `reserve_ledger` with its
  rows and balances, `inputs.plan_advances`), one per period and none in a sphere, newest period first. The member of a period that
  `finalized` serves is the one that tree selected: before PR #1068 (`9f55d872`, `f5bfba6d`, `c9400a36`, `efa14c70`) the newest
  member whose correction draft had not been created yet at the moment of the read (`superseded_by_id IS NULL`; a member whose draft
  exists is left out, which is what the JSON keeps as `correction_draft_before`), from PR #1068 (`9bc98cd3`) the standing one, the
  newest finalized member;
- what that tree's `read` calls and the application serves from the database is faked: the repository (`FakeLedgerRepo`: payments
  by value-date window, plans, no entries of the user, no reserve part in the plan, so a Hausgeld payment has a reserve share of
  0,00), `_dated_plan_soll` (the Soll of the row, that of its correction where the row corrects the plan; none for an owner without a
  unit), and for a payer without a unit (#917, from `c9400a36`) the ownership read and the `PaymentService` that `read` constructs
  (the tree's own `derive_reserve_credited_in_full` over the payments of the row, with the previous statement as `derive` hands it);
- a statement of an engine before m4.4.0 (`m4.3.0`, typed in) has the ledger of v0.4.0, the oldest tree there is.

`payload.ledger_balances` holds the opening, closing, contributions, withdrawals and late-cash totals of the same `read` result.

A figure before m4.4.0 is typed in by hand: it is data, not code, and the row says so (`typed()`): the figure of v0.4.0's rule
plus 1,00 €. The reviewer re-runs the script for the same commits and diffs the JSON it writes to `tests/weg_older/<row>.json`
(statements keyed by year and member; `payload` holds what the engine froze; owners are `o` and `b`). A statement of another
engine of the same row is read from that file as the predecessor of the next and as history of its ledger, so a row is generated
engine by engine, oldest first. A withdrawal (`W`) is booked as the application books one: no owner, direction OUT, no cost entry
(the ledger row says "Kostenbeleg und Beschluss noch nicht verknüpft"). A row whose plan was corrected (`soll_cor`) gives its
corrections (the chain index above 0) the corrected Soll.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import subprocess
import sys
import uuid
from contextlib import ExitStack
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
ENGINES = {"9f55d872": "m4.4.0", "f5bfba6d": "m4.10.0", "c9400a36": "m4.17.0", "efa14c70": "m4.18.0", "9bc98cd3": "m4.18.0"}
STANDING = {"9bc98cd3"}                      # PR #1068 on: the previous statement is the standing member
OWNERS = {"o": uuid.UUID(int=0xABC0), "b": uuid.UUID(int=0xABC1)}
HAUSGELD, RESERVE, LEVY, WITHDRAWAL = "HAUSGELD_VORSCHUSS", "RUECKLAGENANTEIL", "SONDERZAHLUNG", "RUECKLAGENENTNAHME"
KINDS = {"H": HAUSGELD, "R": RESERVE, "S": LEVY, "W": WITHDRAWAL}
LEDGER_TYPES = (HAUSGELD, RESERVE, WITHDRAWAL)     # what `ReserveLedgerRepository.payments` selects


def load_rows():
    spec = importlib.util.spec_from_file_location("weg_record_rows", REPO / "backend/tests/weg_record_rows.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["weg_record_rows"] = module
    spec.loader.exec_module(module)
    return module


def moment(text: str) -> datetime:
    return datetime.fromisoformat(text if "T" in text else text + "T12:00").replace(tzinfo=timezone.utc)


def chronological(events):
    keyed, last = [], moment("2000-01-01")
    for event in events:
        when = {"pay": 5, "storno": 2, "fin": 2, "cor": 2}.get(event[0])
        if when is not None:
            last = moment(event[when])
        keyed.append((last, event))
    return [event for _, event in sorted(keyed, key=lambda item: item[0])]


class Fake:
    """The payments of an owner as the repository of that tree serves them: every payment row, as it stood at `at`."""

    def __init__(self, rows, owner):
        self.rows, self.owner = rows, owner

    async def list_for_owner(self, owner_profile_id, *, property_id=None):
        return [r for r in self.rows if r.owner_profile_id == owner_profile_id]


def rows_as_of(rows, at):
    copies = [SimpleNamespace(**vars(r)) for r in rows if r.booked_at <= at]
    storno_ids = {r.id for r in copies if r.reverses_id is not None}
    for r in copies:
        if r.reversed_by_id is not None and r.reversed_by_id not in storno_ids:
            r.reversed_by_id = None
    return copies


def superseded(member, at) -> bool:
    """A member whose correction draft exists at `at`: `superseded_by_id` names the draft, so a tree before PR #1068 leaves it out."""
    return member["correction_draft_before"] is not None and moment(member["correction_draft_before"]) < at


def version_of(member) -> tuple:
    return tuple(int(x) for x in member["engine_version"].removeprefix("m").split("."))


def previous_member(statements, year, at, standing: bool):
    """The statement of the year before that this tree's `previous_statement` selects: the member no correction pointer names
    (before PR #1068), the standing one (after it)."""
    members = [s for s in statements if s["year"] == year - 1 and moment(s["finalized_at"]) < at]
    if not members:
        return None
    last = max(members, key=lambda s: s["index"])
    return None if not standing and superseded(last, at) else last


def previous_for(statements, year, at, standing: bool, tree):
    """The statement of the year before that this tree's `previous_statement` hands to the figures (an assigned-month year)."""
    last = previous_member(statements, year, at, standing)
    if last is None or not (4, 4, 0) <= version_of(last) < (4, 12, 0):
        return None
    return previous_statement(last, tree)


def previous_statement(last, tree):
    owners = {OWNERS[o]: Decimal(v) for o, v in last["payload"]["paid"].items()}
    plan = {OWNERS[o]: Decimal(v) for o, v in last["payload"]["plan_soll"].items()}
    levy = {OWNERS[o]: Decimal(v) for o, v in last["payload"].get("levy_paid", {}).items()}
    return tree.PreviousStatement(
        date_of(last["period"][0]), date_of(last["period"][1]), moment(last["finalized_at"]), last["engine_version"],
        paid=owners, plan_soll=plan, levy_paid=levy)


def date_of(text):
    return datetime.fromisoformat(text).date()


def soll_of(row, index) -> int:
    """The Soll a statement of chain member `index` froze: a correction of a row whose plan was corrected afterwards has the new one."""
    return row.soll_cor if index and row.soll_cor else row.soll


async def derive(tree, rows, at, year, row, previous, commit, names, index):
    """What this tree's engine froze for the owners of the row at `at`: paid, levy, the record (m4.18.0)."""
    start, end = date_of(f"{year}-01-01"), date_of(f"{year}-12-31")
    seen = [r for r in rows_as_of(rows, at) if r.owner_profile_id is not None]      # a withdrawal names no owner
    plan = {OWNERS[o]: Decimal(soll_of(row, index)) for o in OWNERS}
    paid, levy, record = {}, {}, None
    if ENGINES[commit] == "m4.18.0":
        from app.engine.payment_record import build_payment_record

        built = build_payment_record(seen, start, end, previous=previous, plan_soll=plan, unit_owners={OWNERS[o]: True for o in OWNERS})
        paid = {o: built.paid(OWNERS[o]) for o in OWNERS}
        levy = {o: built.levy(OWNERS[o]) for o in OWNERS if built.levy(OWNERS[o])}
        by_id = {pid: name for name, pid in names.items()}
        record = [{"owner": next(o for o in OWNERS if OWNERS[o] == e.owner_profile_id), "payment": e.movement_id and by_id[e.movement_id],
                   "type": e.type, "role": e.role, "cash": str(e.cash), "paid": str(e.paid), "levy": str(e.levy)} for e in built.entries]
        return paid, levy, record
    from app.services.payment_service import PaymentService

    service = PaymentService.__new__(PaymentService)
    for o in OWNERS:
        service._repo = Fake(seen, OWNERS[o])
        extra = {"previous": previous} if ENGINES[commit] == "m4.17.0" else {}
        paid[o] = await service.derive_hausgeld_total_for_period(OWNERS[o], start, end, plan_soll=plan[OWNERS[o]], **extra)
        if ENGINES[commit] != "m4.4.0":
            total = await service.derive_special_levy_total_for_period(OWNERS[o], start, end, **extra)
            if total:
                levy[o] = total
    return paid, levy, record


BANK = uuid.uuid5(uuid.NAMESPACE_URL, "bank")
PROPERTY = uuid.uuid5(uuid.NAMESPACE_URL, "property")


def plan_of(year):
    """The finalized plan of a year as `read` sees it: no reserve part, so a Hausgeld payment has a reserve share of 0,00."""
    return SimpleNamespace(id=uuid.uuid5(uuid.NAMESPACE_URL, f"plan/{year}"), reserve_contribution_total=Decimal("0.00"),
                           snapshot_sha256="0" * 64, period_start=date_of(f"{year}-01-01"), period_end=date_of(f"{year}-12-31"))


class FakeLedgerRepo:
    """The repository of the reserve ledger as that tree's `read` calls it, over the payments and the plans of a row and the history that
    tree reads: no scope, no reserve part in the plan (a Hausgeld payment has a reserve share of 0,00), no entries of the user."""

    def __init__(self, rows, plans, history):
        self.rows, self.every_plan, self.history = rows, plans, history

    async def finalized(self, run):
        return [(statement, None) for statement in self.history]

    async def current_scope(self, run):
        return None

    async def plans(self, run):
        return [plan for plan in self.every_plan if plan.id == run.economic_plan_id]

    async def plan_rows(self, plan):
        return []

    async def entries(self, run):
        return []

    async def payments(self, run, start):
        return [p for p in self.rows if p.payment_type in LEDGER_TYPES and start <= p.value_date <= run.period_end]

    async def owner_units(self, payments):
        return {}

    async def cash_plans(self, run, start):
        return [plan for plan in self.every_plan if plan.period_start <= run.period_end and plan.period_end >= start]

    async def cash_plan(self, run, value_date):
        return next(plan for plan in self.every_plan if plan.period_start <= value_date <= plan.period_end)

    async def hausgeld_share(self, amount, units, plan):
        return Decimal("0.00")


def history_of(statements, year, at, standing: bool, row, names):
    """The finalized statements that this tree's `finalized` serves to the read of `year` at `at`, newest period first: of each period
    the member it selects (`superseded` members are left out before PR #1068; the standing one is the newest member), as runs."""
    chosen = []
    for period in sorted({s["year"] for s in statements if s["year"] <= year}, reverse=True):
        members = sorted((s for s in statements if s["year"] == period and moment(s["finalized_at"]) < at), key=lambda s: -s["index"])
        member = next((m for m in members if standing or not superseded(m, at)), None)
        if member is not None:
            chosen.append(member)
    return [frozen_run(member, row, names) for member in chosen]


def frozen_run(member, row, names):
    """A statement of the row as `read` finds it in the database: the ledger it froze, with the real payment ids, and its Soll."""
    payload, year = member["payload"], member["year"]
    if "ledger" not in payload:
        raise SystemExit(f"{row.id}: the statement {year}/{member['index']} of {member['generated_by']} holds no ledger; "
                         "generate the row engine by engine, oldest first (regenerate.sh)")
    entries = []
    for entry in payload["ledger"]:
        kept = {k: v for k, v in entry.items() if k not in ("payment", "owner")}
        if entry.get("payment"):
            kept["payment_id"] = str(names[entry["payment"]])
        entries.append(kept)
    balances = payload["ledger_balances"]
    ledger = {"opening_balance": balances["opening"], "contributions_total": balances["contributions_total"],
              "withdrawals_total": balances["withdrawals_total"], "overrides_total": "0.00", "late_cash_total": balances["late_cash_total"],
              "closing_balance": balances["closing"], "economic_plan_id": str(plan_of(year).id), "entries": entries}
    advances = [{"owner_profile_id": str(OWNERS[o]), "plan_advance_total": soll} for o, soll in payload["plan_soll"].items()
                if o not in row.former]
    return SimpleNamespace(
        id=uuid.uuid5(uuid.NAMESPACE_URL, f"{row.id}/statement/{year}/{member['index']}"), status="finalized", run_type="WEG_JAHRESABRECHNUNG",
        period_start=date_of(member["period"][0]), period_end=date_of(member["period"][1]), finalized_at=moment(member["finalized_at"]),
        property_id=PROPERTY, management_mandate_id=None, economic_plan_id=plan_of(year).id,
        snapshot_payload={"reserve_ledger": ledger, "inputs": {"plan_advances": advances}})


async def captured_ledger(tree, rows, year, names, row, index, statements, at, standing):
    """(entries, balances) of the ledger that the tree's own `ReserveLedgerService.read` books for the draft of `year` over `rows`, with
    the history that tree reads. What `read` asks the database for beyond the repository is faked here: the dated Soll of the plan and,
    for a payer without a unit (#917), the unit ownership and the `PaymentService` of the previous statement (`derive`'s)."""
    from app.services.reserve_ledger_service import ReserveLedgerService

    history = history_of(statements, year, at, standing, row, names)
    plans = [plan_of(y) for y in range(min([s.period_start.year for s in history], default=year), year + 1)]
    plan = plan_of(year)
    run = SimpleNamespace(id=uuid.uuid5(uuid.NAMESPACE_URL, f"{row.id}/run/{year}/{index}"), status="draft", period_start=plan.period_start,
                          period_end=plan.period_end, economic_plan_id=plan.id, run_type="WEG_JAHRESABRECHNUNG", property_id=PROPERTY,
                          management_mandate_id=None, snapshot_payload=None)
    payments = [SimpleNamespace(**{**vars(r), "bank_account_id": BANK, "created_at": r.booked_at,
                                   "reserve_cost_entry_id": None, "reserve_register_entry_id": None, "note": None}) for r in rows]
    service = ReserveLedgerService.__new__(ReserveLedgerService)
    service.repo = FakeLedgerRepo(payments, plans, history)
    service.session, service.org_id, service.user_id = None, uuid.uuid5(uuid.NAMESPACE_URL, "org"), uuid.uuid5(uuid.NAMESPACE_URL, "user")
    soll = {str(OWNERS[o]): Decimal(soll_of(row, index)) for o in OWNERS if o not in row.former}

    async def dated_plan_soll(plan, period_start, period_end):
        return dict(soll)

    service._dated_plan_soll = dated_plan_soll
    with ExitStack() as patches:
        if hasattr(ReserveLedgerService, "_reserve_credited_in_full"):       # from c9400a36 (#917)
            patches.enter_context(mock.patch.multiple("app.repositories.coverage_declaration_repo",
                                                      CoverageDeclarationRepository=fake_coverage(row)))
            patches.enter_context(mock.patch.multiple("app.services.payment_service",
                                                      PaymentService=fake_payment_service(tree, rows, statements, at, standing)))
        ledger = await service.read(run)
    by_id = {pid: name for name, pid in names.items()}
    entries = [{**{k: v for k, v in entry.items() if k != "payment_id"},
                **({"payment": by_id[uuid.UUID(entry["payment_id"])]} if entry.get("payment_id") else {}),
                **({"owner": next(o for o in OWNERS if str(OWNERS[o]) == entry["owner_profile_id"])} if entry.get("owner_profile_id") else {})}
               for entry in ledger["entries"] if entry["kind"] != "PLANNED"]
    balances = {"opening": ledger["opening_balance"], "closing": ledger["closing_balance"], "contributions_total": ledger["contributions_total"],
                "withdrawals_total": ledger["withdrawals_total"], "late_cash_total": ledger["late_cash_total"]}
    return entries, balances


def fake_coverage(row):
    """`CoverageDeclarationRepository.unit_owners`: every owner of the property by whether he holds a unit in the period."""
    class Coverage:
        def __init__(self, session, org_id):
            pass

        async def unit_owners(self, subject):
            return {str(OWNERS[o]): o not in row.former for o in OWNERS}

    return Coverage


def fake_payment_service(tree, rows, statements, at, standing):
    """The `PaymentService` that `_reserve_credited_in_full` constructs: the tree's own, over the payments of the row, whose previous
    assigned-month statement is the one `derive` reads (an engine before m4.4.0 gives no figure and refuses, as the real one does)."""
    from fastapi import HTTPException
    from app.services.payment_service import PaymentService

    class Payments(PaymentService):
        def __init__(self, session, org_id, user_id):
            self._repo = Fake(rows, None)

        async def previous_assigned_month_statement(self, property_id, scope_id, start):
            last = previous_member(statements, start.year, at, standing)
            if last is None or version_of(last) >= (4, 12, 0):
                return None
            if version_of(last) < (4, 4, 0):
                raise HTTPException(422, {"code": "weg_previous_year_payments_unknown"})
            return previous_statement(last, tree)

    return Payments


async def run(commit, row_id, tree):
    rows_module = load_rows()
    row = next(r for r in rows_module.ROWS if r.id == row_id)
    path = HERE / f"{row_id}.json"
    kept = json.loads(path.read_text()) if path.exists() else []
    label = ENGINES[commit]
    labels = {label, f"{label}@{commit}"} | ({"m4.3.0"} if commit == "9f55d872" else set())    # a figure typed in before m4.4.0 is data
    statements = [s for s in kept if s["generated_by"] != commit]
    all_rows, names, chain = [], {}, {}
    typed = False
    corrections = {}
    for event in row.events:
        if event[0] == "cor":
            corrections.setdefault(event[1], []).append(event[2])
    for event in chronological(row.events):
        kind = event[0]
        if kind == "pay":
            _, name, payment_type, amount, value_date, booked, extra = event
            assigned = extra.get("assigned", ...)
            vd = date_of(value_date)
            year, month = (vd.year, vd.month) if assigned is ... else assigned
            pid = uuid.uuid5(uuid.NAMESPACE_URL, f"{row_id}/{name}")
            withdrawal = payment_type == "W"      # paid out of the reserve: no owner, always out
            all_rows.append(SimpleNamespace(
                id=pid, payment_type=KINDS[payment_type], direction="OUT" if withdrawal else extra.get("direction", "IN"),
                amount=Decimal(str(amount)).quantize(Decimal('0.01')),
                period_year=year, period_month=month, lease_agreement_id=None, tenant_profile_id=None,
                owner_profile_id=None if withdrawal else OWNERS[extra.get("owner", "o")], status="booked", reversed_by_id=None,
                reverses_id=None, value_date=vd, booked_at=moment(booked)))
            names[name] = pid
        elif kind == "storno":
            original = next(r for r in all_rows if r.id == names[event[1]])
            sid = uuid.uuid5(uuid.NAMESPACE_URL, f"{row_id}/{event[3]}")
            all_rows.append(SimpleNamespace(**{**vars(original), "id": sid, "direction": "OUT" if original.direction == "IN" else "IN",
                                               "reversed_by_id": None, "reverses_id": original.id, "booked_at": moment(event[2])}))
            original.reversed_by_id = sid
            names[event[3]] = sid
        elif kind == "typed":
            typed = True
        elif kind == "fin":
            _, year, when, engine = event
            index = len([s for s in statements if s["year"] == year])
            if engine not in labels or any(s["year"] == year and s["index"] == index for s in statements):
                continue
            at = moment(when)
            standing = commit in STANDING
            previous = previous_for(statements, year, at, standing, tree) if ENGINES[commit] in ("m4.17.0", "m4.18.0") else None
            paid, levy, record = await derive(tree, all_rows, at, year, row, previous, commit, names, index)
            if engine == "m4.3.0":
                levy = {}
            if typed:
                paid["o"] = paid["o"] + Decimal("1.00")
                typed = False
            ledger, balances = await captured_ledger(tree, rows_as_of(all_rows, at), year, names, row, index, statements, at, standing)
            statements.append({
                "row": row_id, "year": year, "index": index, "engine_version": engine.split("@")[0], "generated_by": commit,
                "period": [f"{year}-01-01", f"{year}-12-31"], "finalized_at": at.isoformat(), "superseded_by_id": None,
                "correction_draft_before": next((c for c in corrections.get(year, []) if moment(c) > at), None),
                "payload": {"paid": {o: str(v) for o, v in paid.items()}, "plan_soll": {o: str(soll_of(row, index)) + ".00" for o in OWNERS},
                            **({"levy_paid": {o: str(v) for o, v in levy.items()}} if levy else {}),
                            **({"transition": [str(previous.period_start), str(previous.period_end)]} if previous is not None else {}),
                            **({"record": record} if record is not None else {}),
                            "ledger": ledger, "ledger_balances": balances}})
    statements.sort(key=lambda s: (s["finalized_at"], s["year"], s["index"]))
    path.write_text(json.dumps(statements, indent=1, sort_keys=True) + "\n")
    return len(statements)


def main(argv):
    commit, row_id = argv[0], argv[1]
    sha = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short=8", commit], check=True, capture_output=True, text=True).stdout.strip()
    if sha not in ENGINES:
        raise SystemExit(f"{commit}: known commits are {', '.join(ENGINES)}")
    tree = REPO.parent / f"verwalino-fixture-{sha}"
    subprocess.run(["git", "-C", str(REPO), "worktree", "add", "--detach", str(tree), commit], check=True, capture_output=True)
    try:
        sys.path.insert(0, str(tree / "backend"))
        os.chdir(tree / "backend")
        for name in list(sys.modules):
            if name == "app" or name.startswith("app."):
                del sys.modules[name]
        try:
            from app.repositories import weg_payment_year_repo as repo_module    # v0.4.0 and v0.5.0 have no predecessor to read
        except ImportError:
            repo_module = None

        written = asyncio.run(run(sha, row_id, repo_module))
        print(f"{row_id}: {written} statements written for {commit} ({ENGINES[commit]})")
    finally:
        subprocess.run(["git", "-C", str(REPO), "worktree", "remove", "--force", str(tree)], check=False, capture_output=True)


if __name__ == "__main__":
    main(sys.argv[1:])
