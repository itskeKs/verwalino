"""The guard table of the frozen payment record: every event order of #916 / #1002 with the figures worked out by hand (#1118).

One owner `o` pays a Hausgeld of 600,00 € a month (a Soll of 7.200,00 €; rows with a share a Soll of 12.000,00 €), `p` is the
December payment of the year the row names and `q` its Storno, `R` the other receipts of a year. "by A" is a statement of
`main` m4.16 to m4.18 (`m4.17.0`/`m4.18.0` here), "AM" one that counted by the assigned month (`m4.10.0`), "A0" one of
v0.4.0 (`m4.4.0`) and "P" one before m4.4.0 whose paid figure is typed in (`m4.3.0`); a plain finalization runs the new
engine. Every expected figure below is derived by hand from the domain (what the bank received and returned, who credited
it, the year of its value date or of its Berlin booking day) and never read off the implementation.

A row is `Row(id, title, events, shows, ...)`. Events replay in the order of the clock they carry (`weg_record_world`):

- `pay(name, kind, amount, value_date, booked)`, `storno(name, booked, as_name)`;
- `fin(year, when, engine)`, `cor(year, when)` (a correction draft of the standing statement), `discard(year)`.

`shows` lists what a statement of a year shows: the standing one, `idx` n the n-th member of its chain (1 = "2025'"), or `live`
the draft as a calculation computes it now. `lands` maps a payment name to (role, cash) of its entry, `absent` names no entry,
`paid` and `levy` are the Hausgeld and levy paid of the owner. `parts` maps a payment name to the (`paid`, `levy`, `out`) of its
entry (#1119): the entries of Hausgeld and levy that are not named have the parts of their cash (a Hausgeld entry `paid = cash`,
a Sonderzahlung `levy = cash`, no `out`), a reserve share must be named. `ledger` (#1120) maps each row of the reserve ledger of
a statement of the new engine that concerns the owner, or a withdrawal, to its effect on the reserve: a payment's name for its cash
row, `split` for the owner's split row, `pinned:<name>` for what leaves the reserve for a pinned entry, `counter:<name>` for a
counter-entry of an older late split row of the unit of that payment and `kept:<name>` for such a row a correction keeps; rows of
0,00 are left out, and every other row of the owner fails the check. `opening`, `closing` and `corrections`
(`opening_corrections`) are its balances. `lines` (#1121) maps the name of a Storno that the statement takes back to the statements
that credited it, each as (year, n-th member of its chain, 0 = the root), in period order, and the amount of its line on page, API and
PDF; `{}` says the statement shows no line. `late` (#1122) maps the name of a payment the statement carries after its year was closed
to the statement that closed that year, as (year, n-th member of its chain, 0 = the root: the root, never a correction of it), and the
amount of its line on page, API and PDF (the cash the statement counts of the payment: all of it, or for a payment that the closed
statement holds in part, the part that statement lacks; negative for a late refund, #1260); `{}` says the statement shows no such line.
`refunded` (#1260) maps the name of a Storno of a refund that the statement gives back to the statements that charged the refund, as
`lines` names those that credited, and the amount of its line on page, API and PDF (what the Storno gives back, a magnitude); `{}` says
the statement shows no such line. `once` (#1164) names the movements that the standing statements of the world hold exactly once between
them after the events (`exactly_once` over those movements, a reversed pair netting to nothing): the check that finds a payment no
statement credits, which a statement's own figures never show. `periods` (#1122) names the
statements whose period is not the calendar year of their number, a short fiscal year: the number is a label and the world keeps the
period (in memory only; the API rows keep calendar years). `later` keeps the text of the table; a row with `c=False` has no column of
#1118.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

H, R, S = "H", "R", "S"
R1_CODE, R6_CODE, R7_CODE = ("weg_older_statement_correction_required", "weg_previous_year_payments_mismatch",
                             "weg_previous_year_payments_unknown")


@dataclass(frozen=True)
class Show:
    year: int
    idx: int | None = None          # the member of the chain; None = the standing statement
    live: bool = False              # the draft computed now (a statement not finalized yet)
    owner: str = "o"
    lands: dict = field(default_factory=dict)    # name -> (role, cash)
    absent: tuple = ()
    paid: str | None = None         # None = not asserted
    levy: str | None = None
    parts: dict = field(default_factory=dict)    # name -> (paid, levy, out); see the module text
    ledger: dict | None = None      # the rows of its reserve ledger (#1120); see the module text; None = not asserted
    opening: str | None = None      # its opening balance, closing balance and `opening_corrections` (#1120)
    closing: str | None = None
    corrections: str | None = None
    lines: dict | None = None       # the lines that name the credits taken back (#1121); see the module text; None = not asserted
    late: dict | None = None        # the lines that name the payments carried for a closed year (#1122); None = not asserted
    refunded: dict | None = None    # the lines that name the refunds a Storno gives back (#1260); None = not asserted


@dataclass(frozen=True)
class Row:
    id: str
    title: str
    events: tuple
    shows: tuple
    soll: int = 7200
    c: bool = True                  # False: no column of #1118 (the row belongs to #1119, #1120, or to the merged guards)
    refuses: tuple = ()             # (year, code, named year) a finalization of `year` is refused with, after the events
    way_out: tuple = ()             # events that follow a refusal, then `shows_after` hold
    shows_after: tuple = ()
    later: str = ""                 # the columns of #1119 and #1120, as the table gives them
    older: bool = False             # a statement of an older engine: the database case loads a generated fixture
    pr1: bool = True                # main after PR #1068 (the transition year reads the standing member)
    new_engine: bool = False        # the statements of the new engine are labeled m4.19.0 in the database case, which the
                                    # application writes only from #1120 on (the rule keeps their credits in their chains)
    buyer: int | None = None        # Bernd (`b`) holds a unit from this year on: an assigned-month statement of an earlier
                                    # year does not list him (in memory only: the API rows have one owner)
    plan: tuple | None = None       # the plan reserve part of the Hausgeld as (numerator, denominator): the reserve share of a
                                    # Hausgeld payment, and the planned reserve contribution of an owner that part of his Soll
    former: tuple = ()              # owners that hold no unit and have no Soll, whose reserve shares are credited in full (#917)
    soll_cor: int | None = None     # the Soll of a correction of the year the row names (the plan was corrected afterwards;
                                    # in memory only: the API rows keep the plan)
    periods: tuple = ()             # (year, start, end) of the statements whose period is not the calendar year of that number
                                    # (#1122; in memory only: the API rows keep calendar years)
    once: tuple = ()                # names of movements the standing statements hold exactly once together after the events (#1164)


# ---------------------------------------------------------------------------------------------------------------- events
def pay(name, kind, amount, value_date, booked=None, **kw):
    return ("pay", name, kind, amount, value_date, booked or value_date, kw)


def storno(name, booked, as_name="q"):
    return ("storno", name, booked, as_name)


def fin(year, when, engine="m4.19.0"):
    return ("fin", year, when, engine)


def cor(year, when):
    return ("cor", year, when)


def discard(year):
    return ("discard", year)


def typed():
    return ("typed",)


def year_of(year, dec=None, months=range(1, 13), kind=H, amount=600, owner="o", prefix=None, **kw):
    """The monthly payments of a year, booked on the day they are valued; the December one is called `dec`."""
    tag = prefix if prefix is not None else f"{year % 100}-"
    return [pay(dec if (month == 12 and dec) else f"{tag}{month}", kind, amount, f"{year}-{month:02d}-10", owner=owner, **kw)
            for month in months]


def shown(year, **kw):
    return Show(year, **kw)


R1200 = [pay("jan", H, 600, "2026-01-10"), pay("feb", H, 600, "2026-02-10")]      # R = 1.200,00 € in January and February
TAKEN = ("taken_back", "-600.00")
TAKEN_1000 = ("taken_back", "-1000.00")
Z = "0.00"
Y25, Y26 = ((2025, 0),), ((2026, 0),)       # the statements that credited a payment (#1121): the root of 2025, of 2026
R25 = (2025, 0)                             # the statement that closed 2025 without a late payment (#1122): its root


def _row1_events(extra=()):
    return (*year_of(2025, dec="p"), R1200[0], fin(2025, "2026-01-20"), R1200[1], storno("p", "2026-02-10T13:00"), *extra)


ROWS: list[Row] = []
_SOLL12 = dict(soll=12000)


def add(*args, **kw):
    ROWS.append(Row(*args, **kw))


# ------------------------------------------------------------------------------------------------------ rows 1 to 15
add("1", "#916 user check: a returned payment of a finalized year is taken back in the year of its booking",
    _row1_events(),
    (Show(2025, paid="7200.00", lines={}),
     Show(2026, live=True, lands={"q": TAKEN, "jan": ("received", "600.00"), "feb": ("received", "600.00")}, paid="600.00",
          lines={"q": (Y25, "600.00")})),
    later="2025 7.200; 2026 600; Σ 7.800 = 8.400 received - 600 returned; the line of 2026 names 2025 and 600,00")

add("2", "a Storno is taken back in the year of its own booking, year after year",
    (*year_of(2024, dec="p1"), pay("j25", H, 600, "2025-01-10"), fin(2024, "2025-01-20"),
     pay("f25", H, 600, "2025-02-10"), storno("p1", "2025-02-10T13:00", "q1"),
     *year_of(2025, dec="p2", months=range(3, 13)), fin(2025, "2026-01-20"),
     pay("j26", H, 600, "2026-01-10"), pay("f26", H, 600, "2026-02-10"), storno("p2", "2026-02-10T13:00", "q2"),
     *year_of(2026, months=range(3, 13)), fin(2026, "2026-12-20")),
    (Show(2024, paid="7200.00"), Show(2025, lands={"q1": TAKEN}, paid="6600.00"),
     Show(2026, lands={"q2": TAKEN}, paid="6600.00")),
    later="7.200 / 6.600 / 6.600")

add("3", "a correction of the year keeps the payment, the take-back stays in the later year",
    _row1_events((fin(2026, "2026-02-20"), cor(2025, "2026-03-01"), fin(2025, "2026-03-02"))),
    (Show(2025, idx=1, lands={"p": ("kept", "600.00")}, paid="7200.00", lines={}),
     Show(2026, lands={"q": TAKEN}, paid="600.00", lines={"q": (Y25, "600.00")})),      # 2026 froze the root it read, not 2025'
    later="2025' 7.200; 2026 600; the line of 2026 names the root of 2025 that stood when it was finalized")

add("4", "a buyer's payment returned in the next year: the correction of the year before keeps it",
    (pay("p", H, 600, "2025-12-20", owner="b"), fin(2025, "2026-01-20"), storno("p", "2026-02-10T13:00"),
     fin(2026, "2026-02-20"), cor(2025, "2026-03-01"), fin(2025, "2026-03-02")),
    (Show(2025, idx=1, owner="b", lands={"p": ("kept", "600.00")}, paid="600.00"),
     Show(2026, owner="b", lands={"q": TAKEN}, paid="-600.00")),
    later="Bernd 2025' 600, 2026 -600; Σ 0")

# Rows 4u: an assigned-month statement credits only an owner whose roster it froze. Bernd bought the unit on 01.01.2026, so the
# year 2025 (m4.10.0) names Anna only (`paid_advances` 7.200,00): it closes his payment of December without crediting it. Neither
# 2025 nor its correction holds the payment (#1164): the first statement after 2025 that is not finalized does, and the Storno of
# such a payment is no take-back but lands where the payment does.
_BUYER = dict(buyer=2026, older=True)
_P_B = pay("p", H, 600, "2025-12-20", owner="b")
_NETTED_B = Show(2026, owner="b", lands={"p": ("netted", "600.00"), "q": ("netted", "-600.00")}, paid="0.00")
_NO_PAIR_25 = Show(2025, idx=1, owner="b", absent=("p", "q"), paid="0.00")
add("4u", "a buyer's payment returned in the next year that the year before did not credit (not on its roster): the pair nets where 2026 left it",
    (*year_of(2025), _P_B, fin(2025, "2026-01-20", "m4.10.0"), storno("p", "2026-02-10T13:00"),
     fin(2026, "2026-02-20", "m4.17.0"), cor(2025, "2026-03-01"), fin(2025, "2026-03-02")),
    (_NO_PAIR_25, Show(2026, owner="b", absent=("p", "q"), paid="0.00"), Show(2025, idx=1, paid="7200.00"),
     Show(2027, live=True, owner="b", lands={"p": ("netted", "600.00"), "q": ("netted", "-600.00")}, paid="0.00", late={})),
    later="Bernd 2025 not listed, 2025' 0, 2026 0 (its engine left both to the year before), 2027 0 (p +600, q -600 netted); "
          "Σ 0 = bank (600 in, 600 out); Anna 2025' 7.200", **_BUYER)

add("4u-new", "row 4u with a 2026 of this engine, finalized after the Storno: the pair nets in 2026, the correction of 2025 holds nothing of it",
    (*year_of(2025), _P_B, fin(2025, "2026-01-20", "m4.10.0"), storno("p", "2026-02-10T13:00"),
     fin(2026, "2026-02-20"), cor(2025, "2026-03-01"), fin(2025, "2026-03-02")),
    (_NO_PAIR_25, _NETTED_B),
    later="Bernd 2025 and 2025' 0, 2026 0 (p +600, q -600 netted), 2027 0; Σ 0 = bank", **_BUYER, once=("p", "q"))

add("4u-live", "row 4u-new, the year after: 2027 takes nothing back of a pair that 2026 netted",
    (*year_of(2025), _P_B, fin(2025, "2026-01-20", "m4.10.0"), storno("p", "2026-02-10T13:00"),
     fin(2026, "2026-02-20"), cor(2025, "2026-03-01"), fin(2025, "2026-03-02")),
    (Show(2027, live=True, owner="b", absent=("p", "q"), paid="0.00"),),
    later="2027 Bernd 0; Σ 0 = bank", **_BUYER)

add("4u-part", "row 4u with a second payment that stays: only the returned one nets, the other is credited once, by 2027",
    (*year_of(2025), pay("p2", H, 400, "2025-12-15", owner="b"), _P_B, fin(2025, "2026-01-20", "m4.10.0"),
     storno("p", "2026-02-10T13:00"), fin(2026, "2026-02-20", "m4.17.0"), cor(2025, "2026-03-01"), fin(2025, "2026-03-02")),
    (Show(2025, idx=1, owner="b", absent=("p", "p2", "q"), paid="0.00"), Show(2026, owner="b", absent=("p", "p2", "q"), paid="0.00"),
     Show(2027, live=True, owner="b", lands={"p": ("netted", "600.00"), "q": ("netted", "-600.00"), "p2": ("carried", "400.00")},
          paid="400.00", late={"p2": (R25, "400.00")})),
    later="Bernd 2025' 0, 2026 0, 2027 400 (p2, the line names 2025 and 400,00); Σ 400 = bank (1.000 in, 600 out)", **_BUYER)

add("4u-late", "row 4u, a payment of January assigned to December 2025: the transition year credited it, so 2025' does not",
    (*year_of(2025), pay("r", H, 600, "2026-01-05", "2026-01-10", owner="b", assigned=(2025, 12)),
     fin(2025, "2026-01-20", "m4.10.0"), fin(2026, "2026-12-20", "m4.17.0"), cor(2025, "2027-01-05"), fin(2025, "2027-01-06")),
    (Show(2025, idx=1, owner="b", absent=("r",), paid="0.00"), Show(2026, owner="b", paid="600.00"),
     Show(2027, live=True, owner="b", absent=("r",), paid="0.00")),
    later="Bernd 2025' 0, 2026 600 (2025 did not credit it, so nothing was left out), 2027 0; Σ 600 = bank", **_BUYER)

add("4l", "a seller/buyer change inside 2025: Bernd is on the roster of the year, so it credited his payment and 2026 takes it back",
    (*year_of(2025), _P_B, fin(2025, "2026-01-20", "m4.10.0"), storno("p", "2026-02-10T13:00"),
     fin(2026, "2026-02-20", "m4.17.0"), cor(2025, "2026-03-01"), fin(2025, "2026-03-02")),
    (Show(2025, idx=1, owner="b", lands={"p": ("kept", "600.00")}, paid="600.00"), Show(2026, owner="b", paid="-600.00")),
    older=True, buyer=2025, later="Bernd 2025 600, 2025' 600 (p kept), 2026 -600; Σ 0 = bank")

# Rows 4v (#1164): the same payer, but the payment is not returned. The year 2025 (m4.10.0) closed it without crediting it, so no
# statement of 2025 holds it: the first statement after 2025 that is not finalized carries it once, like a payment booked after its
# year was finalized (#1002), and names 2025 as the year that was closed. Hausgeld 600,00 € a month for Anna (Soll 7.200,00 €).
_NOV25 = dict(**_BUYER, once=("p",))
add("4v", "#1164 user check: a buyer's payment of December that 2025 did not credit (not on its roster) is credited once, by 2026",
    (*year_of(2025), _P_B, fin(2025, "2026-01-20", "m4.10.0"), fin(2026, "2026-02-20")),
    (Show(2025, owner="b", absent=("p",), paid="0.00", late={}),
     Show(2026, owner="b", lands={"p": ("carried", "600.00")}, paid="600.00", late={"p": (R25, "600.00")}),
     Show(2027, live=True, owner="b", absent=("p",), paid="0.00", late={})),
    later="Bernd 2025 not listed (0), 2026 600 (the line names 2025 and 600,00), 2027 0; Σ 600 = bank", **_NOV25)

add("4v-live", "row 4v while 2026 is a draft: the draft counts the payment, a correction of 2025 does not",
    (*year_of(2025), _P_B, fin(2025, "2026-01-20", "m4.10.0"), cor(2025, "2026-02-01"), fin(2025, "2026-02-02")),
    (Show(2025, idx=1, owner="b", absent=("p",), paid="0.00"),
     Show(2026, live=True, owner="b", lands={"p": ("carried", "600.00")}, paid="600.00", late={"p": (R25, "600.00")})),
    later="Bernd 2025 and 2025' 0, the draft 2026 600 and names 2025", **_BUYER)

add("4v-chain", "row 4v with 2025 corrected after 2026 and 2026 corrected after that: 2026 and its correction hold the payment, 2025' none",
    (*year_of(2025), _P_B, fin(2025, "2026-01-20", "m4.10.0"), fin(2026, "2026-02-20"), cor(2025, "2026-03-01"),
     fin(2025, "2026-03-02"), cor(2026, "2026-04-01"), fin(2026, "2026-04-02")),
    (Show(2025, idx=1, owner="b", absent=("p",), paid="0.00"),
     Show(2026, idx=0, owner="b", lands={"p": ("carried", "600.00")}, paid="600.00", late={"p": (R25, "600.00")}),
     Show(2026, idx=1, owner="b", lands={"p": ("carried", "600.00")}, paid="600.00", late={"p": (R25, "600.00")})),
    later="Bernd 2025' 0, 2026 and 2026' 600 and both name the root of 2025; Σ 600 = bank", **_NOV25)

add("4v-refund", "row 4v with a refund of Bernd that 2025 did not charge him: it counts negative in 2026 and is named",
    (*year_of(2025), pay("ref", H, 100, "2025-12-05", owner="b", direction="OUT"), fin(2025, "2026-01-20", "m4.10.0"),
     fin(2026, "2026-02-20")),
    (Show(2025, owner="b", absent=("ref",), paid="0.00"),
     Show(2026, owner="b", lands={"ref": ("carried", "-100.00")}, paid="-100.00", late={"ref": (R25, "-100.00")})),
    later="Bernd 2025 0, 2026 -100 and the line −100,00 naming 2025; Σ -100 = bank (100 out)", **_BUYER, once=("ref",))

add("4v-nets", "row 4v with the payment returned before 2026 is finalized: the pair nets in 2026 and has no line",
    (*year_of(2025), _P_B, fin(2025, "2026-01-20", "m4.10.0"), storno("p", "2026-02-10T13:00"), fin(2026, "2026-02-20")),
    (Show(2026, owner="b", lands={"p": ("netted", "600.00"), "q": ("netted", "-600.00")}, paid="0.00", late={}, lines={}),),
    later="Bernd 2026 0 (p +600, q -600 netted); Σ 0 = bank (600 in, 600 out)", **_BUYER, once=("p", "q"))

add("4v-taken", "row 4v with the payment returned after 2026 was finalized: 2027 takes back what 2026 credited, naming 2026",
    (*year_of(2025), _P_B, fin(2025, "2026-01-20", "m4.10.0"), fin(2026, "2026-02-20"), storno("p", "2027-02-10T13:00"),
     fin(2027, "2027-03-20")),
    (Show(2026, owner="b", lands={"p": ("carried", "600.00")}, paid="600.00", late={"p": (R25, "600.00")}),
     Show(2027, owner="b", lands={"q": TAKEN}, paid="-600.00", late={}, lines={"q": (Y26, "600.00")})),
    later="Bernd 2026 600, 2027 -600; Σ 0 = bank; the line of 2027 names 2026 (2025 credited nothing of it) and 600,00",
    **_BUYER, once=("p", "q"))

add("4v-kinds", "row 4v with a Rücklagenanteil and a Sonderzahlung of the same payer: each is carried once, the share covers what the Soll leaves",
    (*year_of(2025), _P_B, pay("sh", R, 400, "2025-11-25", owner="b"), pay("lv", S, 1000, "2025-12-10", owner="b"),
     fin(2025, "2026-01-20", "m4.10.0"), fin(2026, "2026-02-20")),
    (Show(2025, owner="b", absent=("p", "sh", "lv"), paid="0.00", levy="0.00"),
     Show(2026, owner="b", lands={"p": ("carried", "600.00"), "sh": ("carried", "400.00"), "lv": ("carried", "1000.00")},
          paid="1000.00", levy="1000.00", parts={"sh": ("400.00", Z, "400.00")},
          late={"p": (R25, "600.00"), "sh": (R25, "400.00"), "lv": (R25, "1000.00")})),
    later="Bernd 2026 Hausgeld 600 + share covered 400 = 1.000, levy 1.000; Σ 2.000 = bank", **_SOLL12, **_BUYER, once=("p", "sh", "lv"))

add("4v-nolevy", "row 4v for a Sonderzahlung when 2025 is of m4.4.0 (no levy block): it closes every Sonderzahlung of its period, so 2026 carries none",
    (*year_of(2025), pay("lv", S, 1000, "2025-11-20", owner="b"), fin(2025, "2026-01-20", "m4.4.0"), fin(2026, "2026-02-20")),
    (Show(2025, owner="b", absent=("lv",), levy="0.00"), Show(2026, owner="b", absent=("lv",), levy="0.00", late={}),
     Show(2027, live=True, owner="b", absent=("lv",), levy="0.00", late={})),
    later="Bernd 2025, 2026 and 2027 levy 0: a year of v0.4.0 closed the Sonderzahlung and credited none, as in row C5 (unchanged)", **_BUYER)

add("4v-early", "row 4v for a prepayment of December assigned to January 2026, which 2026 (m4.10.0, Anna only) counted before 2025 was "
                "finalized: 2026 credited it to nobody, so 2025 counts it by its value date",
    (*year_of(2025), pay("pre", H, 600, "2025-12-20", owner="b", assigned=(2026, 1)), *year_of(2026, months=range(1, 3)),
     fin(2026, "2026-02-20", "m4.10.0"), fin(2025, "2026-03-01")),
    (Show(2025, owner="b", lands={"pre": ("received", "600.00")}, paid="600.00", late={}),
     Show(2026, owner="b", absent=("pre",), paid="0.00")),
    later="Bernd 2025 600 (the payment is dated in 2025), 2026 not listed; Σ 600 = bank", **{**_NOV25, "once": ("pre",), "buyer": 2027})

add("4v-seller", "row 4v for a payer who holds no unit in either year (he sold before 2025): 2026 credits his payment once too",
    (*year_of(2025), _P_B, fin(2025, "2026-01-20", "m4.10.0"), fin(2026, "2026-02-20")),
    (Show(2025, owner="b", absent=("p",), paid="0.00"),
     Show(2026, owner="b", lands={"p": ("carried", "600.00")}, paid="600.00", late={"p": (R25, "600.00")})),
    later="the former owner 2025 0, 2026 600 and the line names 2025; Σ 600 = bank", **{**_NOV25, "buyer": 2030})

add("4v-listed", "row 4v where Bernd is on the roster of 2025 (a seller/buyer change inside the year): 2025 credited it, 2026 carries nothing",
    (*year_of(2025), _P_B, fin(2025, "2026-01-20", "m4.10.0"), fin(2026, "2026-02-20")),
    (Show(2025, owner="b", paid="600.00"), Show(2026, owner="b", absent=("p",), paid="0.00", late={})),
    later="Bernd 2025 600, 2026 0; Σ 600 = bank", older=True, buyer=2025, once=("p",))

for tag, booked in (("", "2025-12-28T10:00"), ("-2330", "2025-12-31T22:30"), ("-2350", "2025-12-31T22:50")):
    add("5" + tag, f"a Storno booked in the year its payment was finalized in lands after the finalized root ({booked} UTC)",
        (*year_of(2025, dec="p", months=range(1, 13)), fin(2025, "2025-12-20"), storno("p", booked),
         *R1200, fin(2026, "2026-02-20"), cor(2025, "2026-03-01"), fin(2025, "2026-03-02")),
        (Show(2025, idx=1, lands={"p": ("kept", "600.00")}, paid="7200.00"),
         Show(2026, lands={"q": TAKEN}, paid="600.00")),
        later="2025' 7.200; 2026 R - 600")

add("5b", "a Storno booked at 00:10 Berlin time on 01.01.2026 counts in 2026 by its Berlin booking day",
    (*year_of(2025, dec="p"), fin(2025, "2025-12-20"), storno("p", "2025-12-31T23:10"), *R1200,
     fin(2026, "2026-02-20"), cor(2025, "2026-03-01"), fin(2025, "2026-03-02")),
    (Show(2025, idx=1, lands={"p": ("kept", "600.00")}, paid="7200.00"), Show(2026, lands={"q": TAKEN}, paid="600.00")),
    later="2025' 7.200; 2026 R - 600")

_AM_2025 = (*year_of(2025), fin(2025, "2026-01-20", "m4.10.0"))
_ROW6 = (*_AM_2025, *year_of(2026, dec="p"), pay("r27", H, 600, "2027-01-10"), fin(2026, "2027-02-01"),
         storno("p", "2027-02-10T13:00"))
add("6", "2025 by the assigned month: a Storno of 2026 is taken back in 2027, the correction of 2026 keeps the payment",
    (*_ROW6, cor(2026, "2027-02-11"), fin(2026, "2027-02-12"), fin(2027, "2027-03-01")),
    (Show(2026, idx=1, lands={"p": ("received", "600.00")}, paid="7200.00"),
     Show(2027, lands={"q": TAKEN, "r27": ("received", "600.00")}, paid="0.00")),
    older=True, later="2026' 7.200; 2027 0")

add("7a", "the root stands while its correction is a draft: the next year is computed on it",
    (*year_of(2025, months=range(1, 12)), pay("dec", H, 600, "2025-12-10"),
     pay("pre", H, 600, "2025-12-20", assigned=(2026, 1)), fin(2025, "2026-01-20", "m4.10.0"), cor(2025, "2026-02-01"),
     *year_of(2026, months=range(2, 13))),
    (Show(2026, live=True, lands={"pre": ("carried", "600.00")}, paid="7200.00"),),
    older=True, later="finalizing 2026 waits for the draft (Q3n); 2026' 7.200; 2027 0")

add("7b", "a finalized correction of 2025 changes nothing for the Storno of 2026",
    (*_AM_2025, cor(2025, "2026-02-01"), fin(2025, "2026-02-02"), *year_of(2026, dec="p"), pay("r27", H, 600, "2027-01-10"),
     fin(2026, "2027-02-01"), storno("p", "2027-02-10T13:00"), cor(2026, "2027-02-11"), fin(2026, "2027-02-12"),
     fin(2027, "2027-03-01")),
    (Show(2026, idx=1, lands={"p": ("received", "600.00")}, paid="7200.00"),
     Show(2027, lands={"q": TAKEN}, paid="0.00")),
    older=True, later="2026' 7.200; 2027 0")

_ROW8 = (*_AM_2025, *year_of(2026, dec="p"), pay("r27", H, 600, "2027-01-10"), fin(2026, "2027-02-01"),
         storno("p", "2027-02-10T13:00"), fin(2027, "2027-03-01"))
add("8", "2027 finalized first, then 2026 corrected: the Storno stays in 2027",
    (*_ROW8, cor(2026, "2027-03-02"), fin(2026, "2027-03-03")),
    (Show(2026, idx=1, lands={"p": ("kept", "600.00")}, paid="7200.00"), Show(2027, lands={"q": TAKEN}, paid="0.00")),
    older=True, later="2026' 7.200; 2027 0")

add("9", "2026 corrected twice with 2025 corrected in between",
    (*_ROW8, cor(2026, "2027-03-02"), fin(2026, "2027-03-03"), cor(2025, "2027-03-04"), fin(2025, "2027-03-05"),
     cor(2026, "2027-03-06"), fin(2026, "2027-03-07")),
    (Show(2026, idx=2, lands={"p": ("kept", "600.00")}, paid="7200.00"), Show(2027, lands={"q": TAKEN}, paid="0.00")),
    older=True, later="2026'' 7.200; 2027 0")

add("10", "a December prepayment for January is carried into 2026 by a year counted by the assigned month",
    (*year_of(2025, months=range(1, 12)), pay("dec", H, 600, "2025-12-10"),
     pay("pre", H, 600, "2025-12-20", assigned=(2026, 1)), fin(2025, "2026-01-20", "m4.10.0"),
     *year_of(2026, months=range(2, 13)), fin(2026, "2026-12-20")),
    (Show(2025, paid="7200.00", late={}),
     Show(2026, lands={"pre": ("carried", "600.00")}, paid="7200.00", late={"pre": (R25, "600.00")})),
    older=True, later="2025 7.200; 2026 7.200; the line of 2026 names the prepayment of 20.12.2025 and 2025 (L12)")

for tag, booked in (("a", "2025-12-10T13:00"), ("b", "2026-02-10T13:00")):
    add("11" + tag, f"a pair reversed while the year is a draft nets inside it ({booked})",
        (*year_of(2025, dec="p"), storno("p", booked), fin(2025, "2026-03-01")),
        (Show(2025, lands={"p": ("netted", "600.00"), "q": ("netted", "-600.00")}, paid="6600.00"),),
        later="2025 6.600")

add("12", "the first year of the application: a pair of the year before counts nowhere",
    (pay("p", H, 600, "2025-12-05"), pay("jan", H, 600, "2026-01-10"), pay("feb", H, 600, "2026-02-10"),
     storno("p", "2026-02-10T13:00"), fin(2026, "2026-03-01")),
    (Show(2026, absent=("p", "q"), lands={"jan": ("received", "600.00"), "feb": ("received", "600.00")}, paid="1200.00"),),
    later="2026 R; pair 0")

add("13", "a replacement booked and reversed in the new year nets there",
    (*year_of(2025, dec="p"), R1200[0], fin(2025, "2026-01-20"), R1200[1], storno("p", "2026-02-10T13:00"),
     pay("p2", H, 600, "2026-02-15"), storno("p2", "2026-03-10", "q2"), fin(2026, "2026-03-20")),
    (Show(2025, paid="7200.00"),
     Show(2026, lands={"q": TAKEN, "p2": ("netted", "600.00"), "q2": ("netted", "-600.00")}, paid="600.00",
          lines={"q": (Y25, "600.00")})),      # the netted pair has no line
    later="2025 7.200; 2026 600")

add("14", "a refund booked as an outgoing payment counts negative, with no take-back line",
    (*R1200, pay("ref", H, 200, "2026-02-10", direction="OUT"), fin(2026, "2026-03-01")),
    (Show(2026, lands={"ref": ("received", "-200.00")}, paid="1000.00"),),
    later="2026 1.000; L16 11.800; no take-back line")

add("14r", "a refund of a reserve share counts negative and is covered by nothing: the share is paid what is left after it",
    (pay("hg", H, 11000, "2026-03-01"), pay("sh", R, 1000, "2026-04-01"), pay("ref", R, 200, "2026-05-01", direction="OUT"),
     fin(2026, "2026-12-20")),
    (Show(2026, lands={"hg": ("received", "11000.00"), "sh": ("received", "1000.00"), "ref": ("received", "-200.00")}, paid="11800.00",
          parts={"sh": ("800.00", Z, "800.00"), "ref": (Z, Z, Z)}),),
    later="2026 11.800 = 11.000 + 1.000 - 200 received; the net share of 800 is covered by the 1.000 the Hausgeld leaves", **_SOLL12)

add("14s", "a refund of a finalized year reversed in the next year is given back there, a debit taken back: no credit line, a refund line (#1121, #1260)",
    (*year_of(2025), pay("ref", H, 200, "2025-12-05", direction="OUT"), R1200[0], fin(2025, "2026-01-20"),
     storno("ref", "2026-02-11T13:00"), fin(2026, "2026-03-01")),
    (Show(2025, paid="7000.00", lands={"ref": ("received", "-200.00")}, lines={}, refunded={}),
     Show(2026, lands={"q": ("taken_back", "200.00"), "jan": ("received", "600.00")}, paid="800.00", lines={},
          refunded={"q": (Y25, "200.00")})),
    later="2025 7.000 (7.200 - 200); 2026 800 = 600 + 200; Σ 7.800 = 7.200 + 600 - 200 refunded + 200 returned; "
          "2025 charged the owner 200,00 and 2026 credits it back: no credit is taken back (no line of the credits), and the line of "
          "the refunds says Rückzahlung vom 05.12.2025, storniert am 11.02.2026, wieder gutgeschrieben 200,00")

add("14c", "the correction of the year that gives a refund back keeps naming the statement that charged it (#1260)",
    (*year_of(2025), pay("ref", H, 200, "2025-12-05", direction="OUT"), R1200[0], fin(2025, "2026-01-20"),
     storno("ref", "2026-02-11T13:00"), fin(2026, "2026-03-01"), cor(2026, "2026-03-10"), fin(2026, "2026-03-11")),
    (Show(2026, idx=0, lands={"q": ("taken_back", "200.00"), "jan": ("received", "600.00")}, paid="800.00", lines={},
          refunded={"q": (Y25, "200.00")}),
     Show(2026, idx=1, lands={"q": ("taken_back", "200.00"), "jan": ("received", "600.00")}, paid="800.00", lines={},
          refunded={"q": (Y25, "200.00")})),
    later="2026 and 2026' 800; both name the root of 2025 as the statement that charged the refund and give back 200,00")

add("15", "a Sonderumlage payment credited by 2025 and reversed in 2026 is taken back from the levy paid",
    (pay("lv", S, 1000, "2025-11-15"), *year_of(2025), fin(2025, "2026-01-20"), storno("lv", "2026-02-10T13:00"),
     fin(2026, "2026-03-01")),
    (Show(2025, paid="7200.00", levy="1000.00"),
     Show(2026, lands={"q": ("taken_back", "-1000.00")}, levy="-1000.00", lines={"q": (Y25, "1000.00")})),
    later="levy 2025 1.000, 2026 -1.000; the line is the levy, 1.000,00")

add("15b", "a Sonderumlage payment booked late, carried, then reversed in the new year nets there (C5b)",
    (*year_of(2025), fin(2025, "2026-01-20"), pay("lv", S, 1000, "2025-11-15", "2026-02-01"),
     storno("lv", "2026-03-10"), fin(2026, "2026-03-20")),
    (Show(2026, lands={"lv": ("netted", "1000.00"), "q": ("netted", "-1000.00")}, levy="0.00"),),
    later="levy 2026 0")

add("15c", "a Sonderumlage payment booked after a year with levy block was finalized is carried by 2026 and taken back in 2027",
    (*year_of(2025), fin(2025, "2026-01-20", "m4.10.0"), pay("lv", S, 1000, "2025-11-15", "2026-02-01"), *year_of(2026),
     fin(2026, "2026-12-20"), storno("lv", "2027-02-10T13:00")),
    (Show(2025, paid="7200.00", levy="0.00", late={}),
     Show(2026, lands={"lv": ("carried", "1000.00")}, paid="7200.00", levy="1000.00", late={"lv": (R25, "1000.00")}),
     Show(2027, live=True, lands={"q": ("taken_back", "-1000.00")}, levy="-1000.00", late={})),
    older=True, later="levy 2025 0, 2026 1.000 (carried), 2027 -1.000 (taken back); Σ 0 = bank (1.000 in, 1.000 out); the line of 2026 "
                      "names 2025 and the levy, 1.000,00, 2027 has none")

# --------------------------------------------------------------------------------------------------- rows with a share
add("16", "a reserve share credited by 2025 and reversed in 2026 is taken back in 2026",
    (pay("hg", H, 11000, "2025-06-01"), pay("sh", R, 1000, "2025-11-20"), fin(2025, "2026-01-20"),
     storno("sh", "2026-02-10T13:00"), pay("hg26", H, 12000, "2026-03-01"), fin(2026, "2026-03-20")),
    (Show(2025, lands={"sh": ("received", "1000.00")}, paid="12000.00", parts={"sh": ("1000.00", Z, "1000.00")},
          ledger={"sh": "1000.00", "split": "-1000.00"}, opening=Z, closing=Z),
     Show(2026, lands={"q": ("taken_back", "-1000.00"), "hg26": ("received", "12000.00")}, paid="11000.00",
          parts={"q": ("-1000.00", Z, "-1000.00")}, ledger={"q": "-1000.00", "pinned:q": "1000.00"}, opening=Z, closing=Z,
          corrections=Z, lines={"q": (Y25, "1000.00")})),
    later="paid 12.000 / 11.000; ledger 2025 +1.000, split -1.000; 2026 -1.000, pinned +1.000; Σ 23.000", **_SOLL12)

add("17", "another property or another scope with its own account is never read", (), (), c=False,
    later="that reserve only; others unchanged (a database case: `test_a_statement_of_another_property_is_never_read`)")

add("18", "a correction of the year before the take-back changes nothing of it",
    (*year_of(2024), fin(2024, "2025-01-20"), *_row1_events((fin(2026, "2026-02-20"), cor(2025, "2026-03-01"),
                                                              fin(2025, "2026-03-02"), cor(2024, "2026-03-03"),
                                                              fin(2024, "2026-03-04")))),
    (Show(2024, idx=1, paid="7200.00"), Show(2025, idx=1, lands={"p": ("kept", "600.00")}, paid="7200.00"),
     Show(2026, lands={"q": TAKEN}, paid="600.00")),
    later="2025' 7.200; 2026 600")

add("19", "the corrections of the corrected year and of the take-back year keep their entries (sticky)",
    _row1_events((fin(2026, "2026-02-20"), cor(2025, "2026-03-01"), fin(2025, "2026-03-02"), cor(2025, "2026-03-03"),
                  fin(2025, "2026-03-04"), cor(2026, "2026-03-05"), fin(2026, "2026-03-06"))),
    (Show(2025, idx=2, lands={"p": ("kept", "600.00")}, paid="7200.00"),
     Show(2026, idx=1, lands={"q": TAKEN}, paid="600.00")),
    later="2025'' 7.200; 2026' 600")

add("20", "a Storno booked at 23:30 UTC on 31.12.2025 is a booking of 01.01.2026 in Berlin",
    (*year_of(2024, dec="p"), fin(2024, "2025-01-20"), *year_of(2025, months=range(1, 12)),
     storno("p", "2025-12-31T23:30"), fin(2025, "2026-01-10")),
    (Show(2025, absent=("q",), paid="6600.00"), Show(2026, live=True, lands={"q": TAKEN}, paid="-600.00")),
    later="2026 -600 (with a share: paid 11.000, ledger -1.000, pinned +1.000)")

add("21", "#1002 user check: a payment booked after its year was finalized is credited once, in 2026",
    (*year_of(2025, months=[m for m in range(1, 13) if m != 11]), *R1200, fin(2025, "2026-02-15"),
     pay("nov", H, 600, "2025-11-20", "2026-03-01"), cor(2025, "2026-03-10"), fin(2025, "2026-03-11")),
    (Show(2025, paid="6600.00", late={}), Show(2025, idx=1, absent=("nov",), paid="6600.00", late={}),
     Show(2026, live=True, lands={"nov": ("carried", "600.00")}, paid="1800.00", late={"nov": (R25, "600.00")})),
    later="2025 and 2025' 6.600; 2026 R + 600; the line of 2026 names the root of 2025, not 2025', and 600,00")

add("22", "a late payment reversed during the draft of 2026 nets in 2026",
    (*year_of(2025, months=[m for m in range(1, 13) if m != 11]), *R1200, fin(2025, "2026-02-15"),
     pay("nov", H, 600, "2025-11-20", "2026-03-01"), storno("nov", "2026-03-10")),
    (Show(2026, live=True, lands={"nov": ("netted", "600.00"), "q": ("netted", "-600.00")}, paid="1200.00", late={}),),
    later="2025 6.600; 2026 R; the pair nets and has no line")

_NO_NOV = [m for m in range(1, 13) if m != 11]      # 2025 without the November payment, which is booked only after 2025 was finalized

add("21c", "a late payment carried by 2026 keeps naming the root of 2025 in the correction of 2026",
    (*year_of(2025, months=_NO_NOV), *R1200, fin(2025, "2026-02-15"), pay("nov", H, 600, "2025-11-20", "2026-03-01"),
     fin(2026, "2026-03-20"), cor(2026, "2026-04-01"), fin(2026, "2026-04-02")),
    (Show(2026, idx=0, lands={"nov": ("carried", "600.00")}, paid="1800.00", late={"nov": (R25, "600.00")}),
     Show(2026, idx=1, lands={"nov": ("carried", "600.00")}, paid="1800.00", late={"nov": (R25, "600.00")})),
    later="2026 and 2026' 1.800; both name the root of 2025 and 600,00")

add("21t", "a late payment carried by 2026 and reversed after 2026: 2026 names 2025, 2027 takes it back naming 2026",
    (*year_of(2025, months=_NO_NOV), *R1200, fin(2025, "2026-02-15"), pay("nov", H, 600, "2025-11-20", "2026-03-01"),
     fin(2026, "2026-03-20"), storno("nov", "2027-02-10T13:00")),
    (Show(2025, paid="6600.00", late={}),
     Show(2026, lands={"nov": ("carried", "600.00")}, paid="1800.00", late={"nov": (R25, "600.00")}),
     Show(2027, live=True, lands={"q": TAKEN}, paid="-600.00", late={}, lines={"q": (Y26, "600.00")})),
    later="2025 6.600; 2026 1.800; 2027 -600; Σ 7.800 = 8.400 received - 600 returned; the line of 2026 names 2025, the line of 2027 "
          "names 2026 as the year that credited it and has no line of a closed year")

add("21k", "a late payment carried by 2026 and reversed after 2026 is kept by the correction of 2026, which keeps naming the root of 2025",
    (*year_of(2025, months=_NO_NOV), *R1200, fin(2025, "2026-02-15"), pay("nov", H, 600, "2025-11-20", "2026-03-01"),
     fin(2026, "2026-03-20"), storno("nov", "2027-02-10T13:00"), fin(2027, "2027-03-20"), cor(2026, "2027-04-01"),
     fin(2026, "2027-04-02")),
    (Show(2025, paid="6600.00", late={}),
     Show(2026, idx=0, lands={"nov": ("carried", "600.00")}, paid="1800.00", late={"nov": (R25, "600.00")}),
     Show(2026, idx=1, lands={"nov": ("kept", "600.00")}, paid="1800.00", late={"nov": (R25, "600.00")}),
     Show(2027, lands={"q": TAKEN}, paid="-600.00", late={}, lines={"q": (Y26, "600.00")})),
    later="2025 6.600; 2026 and 2026' 1.800; 2027 -600; Σ 7.800 = 8.400 received - 600 returned; 2026 and 2026' name the root of 2025 and "
          "600,00 (the payment is `kept` in 2026', its Storno is taken back by 2027)")

add("22b", "a late payment reversed during the draft of 2026 and booked again: the pair nets, the new payment is carried and named",
    (*year_of(2025, months=_NO_NOV), *R1200, fin(2025, "2026-02-15"),
     pay("nov", H, 600, "2025-11-20", "2026-03-01"), storno("nov", "2026-03-10"), pay("nov2", H, 600, "2025-11-20", "2026-03-12")),
    (Show(2026, live=True, lands={"nov": ("netted", "600.00"), "q": ("netted", "-600.00"), "nov2": ("carried", "600.00")},
          paid="1800.00", late={"nov2": (R25, "600.00")}),),
    later="2025 6.600; 2026 R + 600 = 1.800; the first payment and its Storno net, the second is the one line, 600,00")

add("21r", "a refund booked after its year was finalized counts negative in 2026 and is a line of -200,00 naming 2025 (#1260)",
    (*year_of(2025), *R1200[:1], fin(2025, "2026-01-20"), pay("ref", H, 200, "2025-12-05", "2026-02-12", direction="OUT")),
    (Show(2025, paid="7200.00", late={}),
     Show(2026, live=True, lands={"ref": ("carried", "-200.00"), "jan": ("received", "600.00")}, paid="400.00",
          late={"ref": (R25, "-200.00")})),
    later="2025 7.200; 2026 400 = 600 - 200; the line says Rückzahlung vom 05.12.2025 (Abrechnung 01.01.2025 bis 31.12.2025 bereits "
          "abgeschlossen): −200,00")

add("21p", "a partial refund booked after its year was finalized is a line of its own negative amount (#1260)",
    (*year_of(2025), *R1200[:1], fin(2025, "2026-01-20"), pay("ref", H, 50, "2025-12-20", "2026-02-12", direction="OUT")),
    (Show(2025, paid="7200.00", late={}),
     Show(2026, live=True, lands={"ref": ("carried", "-50.00"), "jan": ("received", "600.00")}, paid="550.00",
          late={"ref": (R25, "-50.00")})),
    later="2025 7.200; 2026 550 = 600 - 50; the line is −50,00, not the 600,00 of the payment it refunds")

add("21q", "a late refund and a late credit of one owner are both lines of one statement (#1260)",
    (*year_of(2025, months=_NO_NOV), *R1200[:1], fin(2025, "2026-02-15"),
     pay("ref", H, 200, "2025-12-05", "2026-03-01", direction="OUT"), pay("nov", H, 600, "2025-11-20", "2026-03-01")),
    (Show(2025, paid="6600.00", late={}),
     Show(2026, live=True, lands={"nov": ("carried", "600.00"), "ref": ("carried", "-200.00"), "jan": ("received", "600.00")},
          paid="1000.00", late={"nov": (R25, "600.00"), "ref": (R25, "-200.00")})),
    later="2025 6.600; 2026 1.000 = 600 + 600 - 200; Σ 7.600 = 7.200 received - 200 refunded + 600 January; two lines, +600,00 and −200,00")

add("21n", "a late refund reversed before 2026 is finalized nets there and has no line (#1260)",
    (*year_of(2025), *R1200[:1], fin(2025, "2026-01-20"), pay("ref", H, 200, "2025-12-05", "2026-02-12", direction="OUT"),
     storno("ref", "2026-03-10")),
    (Show(2025, paid="7200.00", late={}),
     Show(2026, live=True, lands={"ref": ("netted", "-200.00"), "q": ("netted", "200.00"), "jan": ("received", "600.00")},
          paid="600.00", late={}, refunded={})),
    later="2025 7.200; 2026 600; the pair nets, no line of a refund and no line of its Storno")

add("21o", "a late refund of one owner and a late credit of another: each line belongs to its owner (#1260)",
    (*year_of(2025), *year_of(2025, months=_NO_NOV, owner="b", prefix="b25-"), fin(2025, "2026-02-15"),
     pay("ref", H, 200, "2025-12-05", "2026-03-01", direction="OUT"), pay("nov", H, 600, "2025-11-20", "2026-03-01", owner="b")),
    (Show(2026, live=True, owner="o", lands={"ref": ("carried", "-200.00")}, absent=("nov",), paid="-200.00",
          late={"ref": (R25, "-200.00")}),
     Show(2026, live=True, owner="b", lands={"nov": ("carried", "600.00")}, absent=("ref",), paid="600.00",
          late={"nov": (R25, "600.00")})),
    later="Anna 2026 -200 with the line −200,00; Bernd 2026 600 with the line 600,00")

add("21kr", "a late refund carried by 2026 and reversed after 2026: 2026' keeps naming the root of 2025, 2027 gives it back naming 2026 (#1260)",
    (*year_of(2025), *R1200[:1], fin(2025, "2026-01-20"), pay("ref", H, 200, "2025-12-05", "2026-02-12", direction="OUT"),
     fin(2026, "2026-03-20"), storno("ref", "2027-02-10T13:00"), fin(2027, "2027-03-20"), cor(2026, "2027-04-01"),
     fin(2026, "2027-04-02")),
    (Show(2025, paid="7200.00", late={}),
     Show(2026, idx=0, lands={"ref": ("carried", "-200.00")}, paid="400.00", late={"ref": (R25, "-200.00")}, refunded={}),
     Show(2026, idx=1, lands={"ref": ("kept", "-200.00")}, paid="400.00", late={"ref": (R25, "-200.00")}, refunded={}),
     Show(2027, lands={"q": ("taken_back", "200.00")}, paid="200.00", late={}, lines={}, refunded={"q": (Y26, "200.00")})),
    later="2025 7.200; 2026 and 2026' 400; 2027 200; Σ 7.800 = 7.200 + 600 January - 200 refunded + 200 returned; 2026 and 2026' name "
          "the root of 2025 with −200,00, 2027 names 2026 as the year that charged the refund")

add("21s", "a Sonderumlage payment booked after 2025 was finalized is carried by 2026 and the line is its levy",
    (*year_of(2025), fin(2025, "2026-01-20"), pay("lv", S, 1000, "2025-11-15", "2026-02-01")),
    (Show(2025, paid="7200.00", levy="0.00", late={}),
     Show(2026, live=True, lands={"lv": ("carried", "1000.00")}, paid="0.00", levy="1000.00", late={"lv": (R25, "1000.00")})),
    later="levy 2025 0, 2026 1.000; the line names 2025 and 1.000,00")

add("23", "a Storno booked after 2026 was finalized is taken back in 2027, the correction of 2025 keeps the payment",
    (*year_of(2025, dec="p"), fin(2025, "2026-01-20"), *year_of(2026), fin(2026, "2026-12-15"),
     storno("p", "2026-12-20T10:00"), cor(2025, "2026-12-21"), fin(2025, "2026-12-22")),
    (Show(2025, idx=1, lands={"p": ("received", "600.00")}, paid="7200.00"),
     Show(2027, live=True, lands={"q": TAKEN}, paid="-600.00", lines={"q": (((2025, 1),), "600.00")})),
    later="2025' 7.200; 2027 -600; the line of 2027 names the correction 2025', the member that stands")

add("24", "L04: a year of `main` finalized without the take-back: 2027 takes it back (decided repair (a))",
    (*year_of(2025, dec="p"), fin(2025, "2026-01-20"), *R1200[:1], R1200[1], storno("p", "2026-02-10T13:00"),
     *year_of(2026, months=range(3, 13)), fin(2026, "2026-12-20", "m4.17.0"), *year_of(2027), ),
    (Show(2025, paid="7200.00"), Show(2026, paid="7200.00", lines={}),
     Show(2027, live=True, lands={"q": TAKEN}, paid="6600.00", lines={"q": (Y25, "600.00")})),
    older=True, later="2025 7.200; 2026 7.200; 2027 6.600; the line of 2027 names 2025 (2026 of `main` took nothing back)")

add("25", "row 23 with a share: the Storno of the share is taken back in 2027",
    (pay("p", R, 1000, "2025-12-10"), pay("hg", H, 11000, "2025-06-01"), fin(2025, "2026-01-20"),
     pay("hg26", H, 12000, "2026-02-01"), fin(2026, "2026-12-15"), storno("p", "2026-12-20T10:00"),
     cor(2025, "2026-12-21"), fin(2025, "2026-12-22")),
    (Show(2025, idx=1, lands={"p": ("received", "1000.00")}, paid="12000.00", parts={"p": ("1000.00", Z, "1000.00")},
          ledger={"p": "1000.00", "split": "-1000.00"}, closing=Z),
     Show(2027, live=True, lands={"q": ("taken_back", "-1000.00")}, paid="-1000.00", parts={"q": ("-1000.00", Z, "-1000.00")},
          ledger={"q": "-1000.00", "pinned:q": "1000.00"}, opening=Z, closing=Z)),
    later="paid 12.000 / 12.000; q taken_back paid -1.000; reserve 0; Σ 35.000", **_SOLL12)

add("26", "row 20 with a share: a Storno at 23:30 UTC on 31.12.2025 is taken back in 2026",
    (pay("p", R, 1000, "2024-12-10"), pay("hg", H, 11000, "2024-06-01"), fin(2024, "2025-01-20"),
     pay("hg25", H, 11000, "2025-06-01"), storno("p", "2025-12-31T23:30"), fin(2025, "2026-01-10")),
    (Show(2025, absent=("q",), paid="11000.00"),
     Show(2026, live=True, lands={"q": ("taken_back", "-1000.00")}, paid="-1000.00", parts={"q": ("-1000.00", Z, "-1000.00")},
          ledger={"q": "-1000.00", "pinned:q": "1000.00"}, closing=Z)),
    later="paid 12.000 / 12.000; q taken_back paid -1.000", **_SOLL12)

add("27", "row 5 with a share: the Storno booked after the finalization in the same year is taken back in 2026",
    (pay("p", R, 1000, "2025-12-05"), pay("hg", H, 11000, "2025-06-01"), fin(2025, "2025-12-20"),
     storno("p", "2025-12-28T10:00"), pay("hg26", H, 12000, "2026-02-01"), fin(2026, "2026-02-20")),
    (Show(2026, lands={"q": ("taken_back", "-1000.00")}, paid="11000.00", parts={"q": ("-1000.00", Z, "-1000.00")},
          ledger={"q": "-1000.00", "pinned:q": "1000.00"}, closing=Z),),
    later="paid 12.000 / 11.000; 2026 reserve 0; Σ 23.000", **_SOLL12)

add("28", "a share reversed after the year: the whole cash of the share is taken back",
    (pay("hg", H, 11500, "2025-06-01"), pay("s1", R, 600, "2025-09-10"), pay("s2", R, 400, "2025-10-10"),
     fin(2025, "2026-01-20"), storno("s1", "2026-02-10T13:00"), pay("hg26", H, 12000, "2026-03-01"),
     fin(2026, "2026-03-20")),
    (Show(2025, lands={"s1": ("received", "600.00"), "s2": ("received", "400.00")}, paid="12000.00",
          parts={"s1": ("500.00", Z, "500.00"), "s2": (Z, Z, Z)},
          ledger={"s1": "600.00", "s2": "400.00", "split": "-500.00"}, closing="500.00"),
     Show(2026, lands={"q": ("taken_back", "-600.00")}, paid="11500.00", parts={"q": ("-500.00", Z, "-500.00")},
          ledger={"q": "-600.00", "pinned:q": "500.00"}, closing="400.00", lines={"q": (Y25, "500.00")})),
    later="2026 taken_back cash -600, paid and out -500; ledger 2026 -600, pinned +500; reserve 400; Σ 23.900; the line is 500,00, "
          "what 2025 credited of the share, not its cash", **_SOLL12)

add("29", "#917: the share of a payer credited in full is taken back in the year of the Storno",
    (pay("sh", R, 400, "2026-01-15"), fin(2026, "2026-12-20"), storno("sh", "2027-02-10T13:00")),
    (Show(2026, lands={"sh": ("received", "400.00")}, paid="400.00", parts={"sh": ("400.00", Z, "400.00")},
          ledger={"sh": "400.00", "split": "-400.00"}, closing=Z),
     Show(2027, live=True, lands={"q": ("taken_back", "-400.00")}, paid="-400.00", parts={"q": ("-400.00", Z, "-400.00")},
          ledger={"q": "-400.00", "pinned:q": "400.00"}, closing=Z, lines={"q": (Y26, "400.00")})),
    later="ledger 2026 +400, split -400; 2027 -400, pinned +400; Σ 0; the line of 2027 names 2026 and 400,00",
    **_SOLL12)

add("30", "a late share is carried by 2026 with its whole cash; the correction of 2025 does not count it",
    (pay("hg", H, 11000, "2025-06-01"), fin(2025, "2026-01-20"), pay("sh", R, 1000, "2025-11-20", "2026-03-01"),
     pay("hg26", H, 12000, "2026-03-05"), cor(2025, "2026-03-10"), fin(2025, "2026-03-11")),
    (Show(2025, idx=1, absent=("sh",), paid="11000.00"),
     Show(2026, live=True, lands={"sh": ("carried", "1000.00")}, paid="12000.00", parts={"sh": (Z, Z, Z)},
          ledger={"sh": "1000.00"}, closing="1000.00", late={"sh": (R25, "1000.00")})),
    later="2026 carried, cover 0; paid 11.000 / 12.000; ledger 2026 +1.000; reserve 1.000; the line of 2026 is the cash, 1.000,00, "
          "and names the root of 2025", **_SOLL12)

add("30p", "a late share the Hausgeld leaves partly uncovered is carried with its whole cash; the line is the cash, not the cover",
    (pay("hg", H, 11500, "2025-06-01"), fin(2025, "2026-01-20"), pay("sh", R, 1000, "2025-11-20", "2026-03-01"),
     pay("hg26", H, 11500, "2026-03-05")),
    (Show(2025, paid="11500.00", late={}),
     Show(2026, live=True, lands={"sh": ("carried", "1000.00")}, paid="12000.00", parts={"sh": ("500.00", Z, "500.00")},
          late={"sh": (R25, "1000.00")})),
    later="2026 carried, cash 1.000, cover 500: paid 11.500 + 500 = 12.000; the line is 1.000,00, what the statement counts of the share",
    **_SOLL12)

add("31", "the Soll of 2025 corrected from 12.000 to 11.500 changes parts and closings, not the placement",
    (pay("hg", H, 11000, "2025-06-01"), pay("sh", R, 1000, "2025-11-20"), fin(2025, "2026-01-20"),
     pay("hg26", H, 12000, "2026-03-01"), fin(2026, "2026-03-20"), cor(2025, "2026-04-01"), fin(2025, "2026-04-02")),
    (Show(2025, idx=0, paid="12000.00", parts={"sh": ("1000.00", Z, "1000.00")}),
     Show(2025, idx=1, lands={"sh": ("received", "1000.00")}, paid="11500.00", parts={"sh": ("500.00", Z, "500.00")},
          ledger={"sh": "1000.00", "split": "-500.00"}, opening=Z, closing="500.00"),
     Show(2026, paid="12000.00", closing=Z),
     Show(2027, live=True, ledger={}, opening="500.00", closing="500.00", corrections="500.00")),
    later="2025' paid 11.500, split -500, closes 500; 2027 opens 500 (`opening_corrections` 500)", soll_cor=11500, **_SOLL12)

add("32", "plan reserve part 1/10: the share is taken back at its cash",
    (pay("hg", H, 10800, "2025-06-01"), pay("sh", R, 1200, "2025-11-20"), fin(2025, "2026-01-20"),
     storno("sh", "2026-02-10T13:00"), pay("hg26", H, 10800, "2026-03-01"), pay("sh26", R, 1200, "2026-03-02"),
     fin(2026, "2026-03-20")),
    (Show(2025, paid="12000.00", parts={"sh": ("1200.00", Z, "1080.00")},
          ledger={"hg": "1080.00", "sh": "1200.00", "split": "-1080.00"}, closing="1200.00"),
     Show(2026, lands={"q": ("taken_back", "-1200.00")}, paid="10800.00",
          parts={"q": ("-1200.00", Z, "-1080.00"), "sh26": ("1200.00", Z, "1080.00")},
          ledger={"q": "-1200.00", "pinned:q": "1080.00", "hg26": "1080.00", "sh26": "1200.00", "split": "-1080.00"},
          closing="2280.00")),
    later="2026 taken_back paid -1.200, out -1.080; reserve 2.280; Σ paid 22.800 = bank", plan=(1, 10), **_SOLL12)

add("33", "two owners: the late share of Bernd is carried by 2026",
    (pay("hg", H, 11000, "2025-06-01"), pay("sh", R, 1000, "2025-11-20"), fin(2025, "2026-01-20"),
     pay("bs", R, 400, "2025-11-25", "2026-02-01", owner="b"), storno("sh", "2026-02-10T13:00"),
     pay("hg26", H, 12000, "2026-03-01"), fin(2026, "2026-03-20")),
    (Show(2026, owner="b", lands={"bs": ("carried", "400.00")}, paid="400.00", parts={"bs": ("400.00", Z, "400.00")},
          ledger={"bs": "400.00", "split": "-400.00"}, late={"bs": (R25, "400.00")}),
     Show(2026, lands={"q": ("taken_back", "-1000.00")}, paid="11000.00", parts={"q": ("-1000.00", Z, "-1000.00")},
          ledger={"q": "-1000.00", "pinned:q": "1000.00"}, closing=Z, late={})),
    later="Bernd 11.600 / 11.400; ledger 2026 +400, split -400; Bernd's line names 2025 and 400,00, Anna's statement has none", **_SOLL12)

W = "W"
add("42", "CE-W: a withdrawal booked late is listed by the reserve ledger, not placed in the record",
    (pay("hg", H, 12000, "2025-06-01"), pay("sh", R, 1000, "2025-11-20"), fin(2025, "2026-01-20"),
     pay("w", W, 300, "2025-12-15", "2026-02-10"), pay("hg26", H, 12000, "2026-03-01"), pay("sh26", R, 1000, "2026-03-02"),
     fin(2026, "2026-12-20"), cor(2025, "2027-01-05"), fin(2025, "2027-01-06")),
    (Show(2025, idx=0, parts={"sh": (Z, Z, Z)}, ledger={"sh": "1000.00"}, closing="1000.00"),
     Show(2026, parts={"sh26": (Z, Z, Z)}, ledger={"w": "-300.00", "sh26": "1000.00"}, opening="1000.00", closing="1700.00"),
     Show(2025, idx=1, parts={"sh": (Z, Z, Z)}, ledger={"sh": "1000.00"}, closing="1000.00"),
     Show(2027, live=True, ledger={}, opening="1700.00", closing="1700.00", corrections=Z)),
    later="2025' closes 1.000; 2026 1.700; 2027 opens 1.700", **_SOLL12)
add("44", "a withdrawal Storno across a correction: the corrected year lists the withdrawal and its Storno, a later year neither",
    (pay("w", W, 300, "2026-05-01"), fin(2026, "2026-12-20"), storno("w", "2027-01-10T10:00", as_name="w'"),
     cor(2026, "2027-01-15"), fin(2026, "2027-01-16")),
    (Show(2026, idx=0, ledger={"w": "-300.00"}, closing="-300.00"),
     Show(2026, idx=1, ledger={"w": "-300.00", "w'": "300.00"}, closing=Z),
     Show(2027, live=True, ledger={}, opening=Z, closing=Z, corrections=Z)),
    later="2026' 0")
add("44b", "a withdrawal Storno listed late by 2027 before 2026 is corrected: the correction lists the withdrawal only",
    (pay("w", W, 300, "2026-05-01"), fin(2026, "2026-12-20"), storno("w", "2027-01-10T10:00", as_name="w'"),
     fin(2027, "2027-12-20"), cor(2026, "2028-01-05"), fin(2026, "2028-01-06")),
    (Show(2027, ledger={"w'": "300.00"}, opening="-300.00", closing=Z),
     Show(2026, idx=1, ledger={"w": "-300.00"}, closing="-300.00"),
     Show(2028, live=True, ledger={}, opening=Z, closing=Z, corrections=Z)),
    later="2026' -300; 2027 +300 (listed late); 2028 opens 0")
add("45", "#917 seller with an assignment of 60", (), (), c=False, later="no `UNASSIGNED` refusal")

# ----------------------------------------------------------------------------------------------- the rows of `main`
add("L01", "L01: a share credited by 2025 (AM), reversed in 2026 (A transition): 2027 holds nothing of the pair in cash",
    (pay("hg", H, 11000, "2025-06-01"), pay("sh", R, 1000, "2025-11-20"), fin(2025, "2026-01-20", "m4.10.0"),
     storno("sh", "2026-02-10T13:00"), pay("hg26", H, 12000, "2026-03-01"), fin(2026, "2026-12-20", "m4.17.0"),
     pay("hg27", H, 12000, "2027-03-01")),
    (Show(2026, paid="12000.00", lines={}),
     Show(2027, live=True, lands={"hg27": ("received", "12000.00"), "q": ("taken_back", "0.00")}, paid="11000.00",
          parts={"q": ("-1000.00", Z, Z)}, ledger={}, closing=Z, lines={"q": (Y25, "1000.00")})),
    older=True, later="2027 taken_back cash 0, paid -1.000, out 0; paid 12.000 / 12.000 / 11.000; reserve 0; Σ 35.000; the line of 2027 "
                      "names 2025 and 1.000,00 and 2026 stays without one", **_SOLL12)

add("L02", "L02: the transition year corrected by the new engine takes the Storno back itself",
    (pay("hg", H, 11000, "2025-06-01"), pay("sh", R, 1000, "2025-11-20"), fin(2025, "2026-01-20", "m4.10.0"),
     storno("sh", "2026-02-10T13:00"), pay("hg26", H, 12000, "2026-03-01"), fin(2026, "2026-12-20", "m4.17.0"),
     cor(2026, "2026-12-21"), fin(2026, "2026-12-22")),
    (Show(2026, idx=1, lands={"q": ("taken_back", "-1000.00")}, paid="11000.00", parts={"q": ("-1000.00", Z, "-1000.00")},
          ledger={"q": "-1000.00", "pinned:q": "1000.00"}, closing=Z),),
    older=True, later="2026' 11.000 (ledger -1.000, pinned +1.000); 2027 12.000", **_SOLL12)

add("L03", "L03: row 16 with 2025 by `main`",
    (pay("hg", H, 11000, "2025-06-01"), pay("sh", R, 1000, "2025-11-20"), fin(2025, "2026-01-20", "m4.17.0"),
     storno("sh", "2026-02-10T13:00"), pay("hg26", H, 12000, "2026-03-01"), fin(2026, "2026-03-20")),
    (Show(2026, lands={"q": ("taken_back", "-1000.00")}, paid="11000.00", parts={"q": ("-1000.00", Z, "-1000.00")},
          ledger={"q": "-1000.00", "pinned:q": "1000.00"}, closing=Z),),
    older=True, later="2026 taken_back, out back from 2025's own split; as row 16", **_SOLL12)

add("L05", "L05: #1002 user check after a 2025 by `main`: the late payment is carried by 2026",
    (*year_of(2025, months=[m for m in range(1, 13) if m != 11]), *R1200, fin(2025, "2026-02-15", "m4.17.0"),
     pay("nov", H, 600, "2025-11-20", "2026-03-01")),
    (Show(2025, paid="6600.00", late={}),
     Show(2026, live=True, lands={"nov": ("carried", "600.00")}, paid="1800.00", late={"nov": (R25, "600.00")})),
    older=True, later="2025 6.600; 2026 1.800; the line of 2026 names 2025 (finalized by `main`, no line of its own) and 600,00")

add("L06", "L06: a Hausgeld Storno `main` re-covered in 2026 (late row): 2027 takes it back and counters the row",
    (pay("hg", H, 11000, "2025-06-01"), pay("sh", R, 1000, "2025-11-20"), pay("p", H, 600, "2025-12-10"),
     fin(2025, "2026-01-20", "m4.17.0"), storno("p", "2026-02-10T13:00"), pay("hg26", H, 12000, "2026-03-01"),
     fin(2026, "2026-12-20", "m4.17.0"), pay("hg27", H, 12000, "2027-03-01")),
    (Show(2025, paid="12000.00", closing="600.00"), Show(2026, paid="12000.00", closing=Z),
     Show(2027, live=True, lands={"q": TAKEN, "hg27": ("received", "12000.00")}, paid="11400.00",
          ledger={"counter:p": "600.00"}, opening=Z, closing="600.00")),
    older=True, later="2027 taken_back -600, counter-entry +600; 2025 12.000 (closes 600); 2026 12.000 (0); 2027 11.400 (600); Σ 36.000",
    soll=12000)

add("L07", "L07: a late Hausgeld payment `main` re-covered in 2026: 2027 carries it and counters the row",
    (pay("hg", H, 11000, "2025-06-01"), pay("sh", R, 1000, "2025-11-20"), fin(2025, "2026-01-20", "m4.17.0"),
     pay("late", H, 600, "2025-12-15", "2026-02-10"), pay("hg26", H, 12000, "2026-03-01"), fin(2026, "2026-12-20", "m4.17.0"),
     pay("hg27", H, 12000, "2027-03-01")),
    (Show(2025, paid="12000.00", closing=Z), Show(2026, paid="12000.00", closing="600.00"),
     Show(2027, live=True, lands={"late": ("carried", "600.00"), "hg27": ("received", "12000.00")}, paid="12600.00",
          ledger={"counter:late": "-600.00"}, opening="600.00", closing=Z, late={"late": (R25, "600.00")})),
    older=True, later="2027 carried, counter-entry -600; 2026 12.000 (600); 2027 12.600 (0); Σ 36.600; the line of 2027 names 2025 "
                      "(the year the payment is dated in, not 2026 that re-covered it) and 600,00", soll=12000)

add("L08", "L08: a late share `main` listed in 2026 and re-covered 2025 with: 2027 carries it and counters the row",
    (pay("hg", H, 11000, "2025-06-01"), fin(2025, "2026-01-20", "m4.17.0"), pay("sh", R, 1000, "2025-11-20", "2026-02-10"),
     pay("hg26", H, 12000, "2026-03-01"), fin(2026, "2026-12-20", "m4.17.0"), pay("hg27", H, 12000, "2027-03-01")),
    (Show(2025, paid="11000.00", closing=Z), Show(2026, paid="12000.00", closing=Z),
     Show(2027, live=True, lands={"sh": ("carried", "1000.00")}, paid="12000.00", parts={"sh": (Z, Z, Z)},
          ledger={"counter:sh": "1000.00"}, opening=Z, closing="1000.00", late={"sh": (R25, "1000.00")})),
    older=True, later="2027 carried at cover 0, counter-entry +1.000; 2027 12.000, closes 1.000; Σ 36.000; the line of 2027 shows the "
                      "cash of the share, 1.000,00, and names 2025", soll=12000)

add("C2", "C2: a share credited by 2025, reversed in 2026, not taken back by `main`: 2027 takes it back",
    (pay("hg", H, 11500, "2025-06-01"), pay("sh", R, 1000, "2025-11-20"), fin(2025, "2026-01-20", "m4.17.0"),
     storno("sh", "2026-02-10T13:00"), pay("hg26", H, 12000, "2026-03-01"), fin(2026, "2026-12-20", "m4.17.0"),
     pay("hg27", H, 12000, "2027-03-01")),
    (Show(2025, paid="12000.00", closing="500.00"), Show(2026, paid="12000.00", closing=Z),
     Show(2027, live=True, lands={"q": ("taken_back", "-1000.00")}, paid="11500.00", parts={"q": ("-500.00", Z, "-500.00")},
          ledger={"pinned:q": "500.00", "counter:sh": "-500.00"}, opening=Z, closing=Z, lines={"q": (Y25, "500.00")}),),
    older=True, later="2027 taken_back paid -500, pinned +500, counter-entry -500; 2026' keeps +500; 2027 11.500; the line names 2025 "
                      "and 500,00", soll=12000)

add("C2c", "C2 and the corrections of 2026 and 2027: the take-back keeps its parts in every member of its chain",
    (pay("hg", H, 11500, "2025-06-01"), pay("sh", R, 1000, "2025-11-20"), fin(2025, "2026-01-20", "m4.17.0"),
     storno("sh", "2026-02-10T13:00"), pay("hg26", H, 12000, "2026-03-01"), fin(2026, "2026-12-20", "m4.17.0"),
     pay("hg27", H, 12000, "2027-03-01"), fin(2027, "2027-12-20"), cor(2026, "2028-01-10"), fin(2026, "2028-01-11"),
     cor(2027, "2028-01-12"), fin(2027, "2028-01-13")),
    (Show(2027, idx=0, lands={"q": ("taken_back", "-1000.00")}, paid="11500.00", parts={"q": ("-500.00", Z, "-500.00")},
          ledger={"pinned:q": "500.00", "counter:sh": "-500.00"}, closing=Z),
     Show(2027, idx=1, lands={"q": ("taken_back", "-1000.00")}, paid="11500.00", parts={"q": ("-500.00", Z, "-500.00")},
          ledger={"pinned:q": "500.00", "counter:sh": "-500.00"}, opening=Z, closing=Z, corrections=Z),
     Show(2026, idx=1, absent=("sh", "q"), paid="12000.00", ledger={"q": "-1000.00", "kept:sh": "500.00"}, opening="500.00",
          closing=Z)),
    older=True, later="2027 and 2027' taken_back paid -500, out -500; 2026' 12.000, unchanged by both corrections", soll=12000)

add("C2'", "C2': two late payments behind one late row of `main`: 2027 refuses until 2026 is corrected, then carries both",
    (pay("hg", H, 11000, "2025-06-01"), pay("sh", R, 1000, "2025-11-20"), fin(2025, "2026-01-20", "m4.17.0"),
     pay("l1", H, 600, "2025-12-15", "2026-02-10"), pay("l2", H, 300, "2025-12-16", "2026-02-11"),
     pay("hg26", H, 12000, "2026-03-01"), fin(2026, "2026-12-20", "m4.17.0"), pay("hg27", H, 12000, "2027-03-01")),
    (Show(2026, idx=0, paid="12000.00", closing="900.00"),), older=True, refuses=((2027, R1_CODE, 2026, "row"),),
    way_out=(cor(2026, "2027-03-10"), fin(2026, "2027-03-11")),
    shows_after=(Show(2026, idx=1, absent=("l1", "l2"), paid="12000.00", ledger={}, opening=Z, closing=Z),
                 Show(2027, live=True, lands={"l1": ("carried", "600.00"), "l2": ("carried", "300.00")}, paid="12900.00",
                      ledger={}, opening=Z, closing=Z)),
    later="R1 names 2026 -> 2026' drops the row; 2027 12.900; reserve 0", soll=12000)

add("C3", "C3: the correction of 2025 by `main` counts a late payment that the chain of 2027 relied on",
    (*year_of(2025, months=range(1, 12)), fin(2025, "2026-01-20", "m4.17.0"), pay("p", H, 600, "2025-12-10", "2026-02-01"),
     *year_of(2026), fin(2026, "2026-12-20", "m4.17.0"), cor(2025, "2027-01-05"), fin(2025, "2027-01-06", "m4.17.0"),
     pay("j27", H, 600, "2027-01-10"), pay("f27", H, 600, "2027-02-10"), storno("p", "2027-02-10T13:00"),
     *year_of(2027, months=range(3, 13)), fin(2027, "2028-01-20"), cor(2027, "2028-01-21"), fin(2027, "2028-01-22"),
     cor(2025, "2028-01-23"), fin(2025, "2028-01-24"), *year_of(2028), fin(2028, "2028-12-20")),
    (Show(2025, idx=2, lands={"p": ("kept", "600.00")}, paid="7200.00"),
     Show(2027, idx=1, lands={"q": TAKEN}, paid="6600.00"), Show(2028, paid="7200.00")),
    older=True, new_engine=True,
    later="p stays with 2025'' (relied by the 2027 chain); 2025'' 7.200; 2027' 6.600; 2028 7.200")

add("L09", "L09: the correction of 2025 by `main` lists again a withdrawal 2026 listed late: R3 names 2026, whose correction opens "
           "at the corrected closing and lists nothing again",
    (pay("hg", H, 12000, "2025-06-01"), pay("sh", R, 1000, "2025-11-20"), fin(2025, "2026-01-20", "m4.17.0"),
     pay("w", "W", 300, "2025-12-15", "2026-02-10"), pay("hg26", H, 12000, "2026-03-01"), pay("sh26", R, 1000, "2026-03-02"),
     fin(2026, "2026-12-20", "m4.17.0"), cor(2025, "2027-01-05"), fin(2025, "2027-01-06", "m4.17.0"),
     pay("hg27", H, 12000, "2027-03-01")),
    (Show(2025, idx=0, closing="1000.00"), Show(2025, idx=1, closing="700.00"), Show(2026, idx=0, opening="1000.00", closing="1700.00")),
    older=True, refuses=((2027, R1_CODE, 2026, "opening"),), way_out=(cor(2026, "2027-03-10"), fin(2026, "2027-03-11")),
    shows_after=(Show(2026, idx=1, parts={"sh26": (Z, Z, Z)}, ledger={"sh26": "1000.00"}, opening="700.00", closing="1700.00",
                      corrections=Z),
                 Show(2027, live=True, ledger={}, opening="1700.00", closing="1700.00", corrections=Z)),
    later="R3 names 2026 -> 2026' opens 700; 2025' 700; 2026' 1.700; 2027 1.700", **_SOLL12)
add("L10", "L10: row 31 by `main`: R3 names 2026, whose correction opens at the corrected closing",
    (pay("hg", H, 11000, "2025-06-01"), pay("sh", R, 1000, "2025-11-20"), fin(2025, "2026-01-20", "m4.17.0"),
     pay("hg26", H, 12000, "2026-03-01"), fin(2026, "2026-03-20", "m4.17.0"), cor(2025, "2026-04-01"),
     fin(2025, "2026-04-02", "m4.17.0"), pay("hg27", H, 12000, "2027-03-01")),
    (Show(2025, idx=1, paid="11500.00", closing="500.00"), Show(2026, idx=0, opening=Z, closing=Z)),
    older=True, refuses=((2027, R1_CODE, 2026, "opening"),), way_out=(cor(2026, "2027-03-10"), fin(2026, "2027-03-11")),
    shows_after=(Show(2026, idx=1, paid="12000.00", ledger={}, opening="500.00", closing="500.00", corrections=Z),
                 Show(2027, live=True, paid="12000.00", ledger={}, opening="500.00", closing="500.00", corrections=Z)),
    later="R3 names 2026 -> 2026' opens 500; 2025' 11.500 (500); 2026' 500; 2027 500", soll_cor=11500, **_SOLL12)
add("L11", "L11: v0.4.0 froze the cover of a share without its out: the take-back of the share refuses, the corrected year books the out",
    (pay("hg", H, 11000, "2025-06-01"), pay("sh", R, 1000, "2025-11-20"), fin(2025, "2026-01-20", "m4.4.0"),
     storno("sh", "2026-02-10T13:00"), pay("hg26", H, 12000, "2026-03-01")),
    (), older=True, refuses=((2026, R1_CODE, 2025, "parts"),),
    way_out=(cor(2025, "2026-03-10"), fin(2025, "2026-03-11")),
    shows_after=(Show(2025, idx=1, lands={"sh": ("received", "1000.00")}, paid="12000.00", parts={"sh": ("1000.00", Z, "1000.00")},
                      ledger={"sh": "1000.00", "split": "-1000.00"}, closing=Z),
                 Show(2026, live=True, lands={"q": ("taken_back", "-1000.00")}, paid="11000.00",
                      parts={"q": ("-1000.00", Z, "-1000.00")}, ledger={"q": "-1000.00", "pinned:q": "1000.00"}, closing=Z)),
    later="R1 names 2025 -> 2025' books out 1.000; 2025' 12.000 (0); 2026 11.000, ledger -1.000, pinned +1.000", **_SOLL12)

add("L11'", "L11': the same where the year of v0.4.0 has no share left to read: a Hausgeld Storno is taken back with no refusal",
    (pay("hg", H, 11000, "2025-06-01"), pay("sh", R, 1000, "2025-11-20"), pay("p", H, 600, "2025-12-10"),
     fin(2025, "2026-01-20", "m4.4.0"), storno("p", "2026-02-10T13:00"), pay("hg26", H, 12000, "2026-03-01")),
    (Show(2026, live=True, lands={"q": ("taken_back", "-600.00")}, paid="11400.00"),),
    older=True, later="a readable owner or a unit without a share of that statement holds its parts at 0: nothing refuses", **_SOLL12)
add("L13", "L13: an assigned-month year whose record and ledger differ by 300", (), (), c=False,
    later="not read; 2027 opens and closes 600")

add("L14", "L14: row 16 with 2025 corrected twice and 2026 once keeps `kept` and `taken_back`",
    (pay("hg", H, 11000, "2025-06-01"), pay("sh", R, 1000, "2025-11-20"), fin(2025, "2026-01-20"),
     storno("sh", "2026-02-10T13:00"), pay("hg26", H, 12000, "2026-03-01"), fin(2026, "2026-03-20"),
     cor(2025, "2026-03-21"), fin(2025, "2026-03-22"), cor(2025, "2026-03-23"), fin(2025, "2026-03-24"),
     cor(2026, "2026-03-25"), fin(2026, "2026-03-26")),
    (Show(2025, idx=2, lands={"sh": ("kept", "1000.00")}, paid="12000.00", parts={"sh": ("1000.00", Z, "1000.00")}),
     Show(2026, idx=1, lands={"q": ("taken_back", "-1000.00")}, paid="11000.00", parts={"q": ("-1000.00", Z, "-1000.00")})),
    later="2025'' 12.000; 2026' 11.000", **_SOLL12)

add("L15", "L15: cents: a share of 1.200,00 reversed in 2026 is taken back with its cash of 1.200,00",
    (pay("hg", H, "10800.01", "2025-06-01"), pay("sh", R, 1200, "2025-11-20"), fin(2025, "2026-01-20"),
     storno("sh", "2026-02-10T13:00"), pay("hg26", H, "10800.01", "2026-03-01"), pay("sh26", R, 1200, "2026-03-02"),
     fin(2026, "2026-03-20")),
    (Show(2025, paid="12000.00", parts={"sh": ("1199.99", Z, "1098.79")},
          ledger={"hg": "910.85", "sh": "1200.00", "split": "-1098.79"}, closing="1012.06"),
     Show(2026, lands={"q": ("taken_back", "-1200.00")}, paid="10800.02",
          parts={"q": ("-1199.99", Z, "-1098.79"), "sh26": ("1200.00", Z, "1098.80")},
          ledger={"q": "-1200.00", "pinned:q": "1098.79", "hg26": "910.85", "sh26": "1200.00", "split": "-1098.80"},
          closing="1922.90")),
    later="2026 taken_back paid -1.199,99, out -1.098,79 (the table: -1.098,78 for an exact plan part 7/83: the plan holds the cents "
          "1.012,05, so the reserve part of 10.800,01 is 10.800,01 x 1.012,05 / 12.000 = 910,85 and not 910,84); 2025 paid 12.000,00; "
          "2026 paid 10.800,02", plan=(7, 83), **_SOLL12)

add("L16", "L16: a pair of shares reversed inside 2025 nets in 2025",
    (pay("hg", H, 11000, "2025-06-01"), pay("sh", R, 1000, "2025-11-20"), storno("sh", "2025-11-25T10:00"),
     fin(2025, "2026-01-20")),
    (Show(2025, lands={"sh": ("netted", "1000.00"), "q": ("netted", "-1000.00")}, paid="11000.00",
          parts={"sh": (Z, Z, Z), "q": (Z, Z, Z)}, ledger={"sh": "1000.00", "q": "-1000.00"}, closing=Z),),
    later="2025 11.000, ledger +1.000, -1.000", **_SOLL12)

# ------------------------------------------------------------------------------------------ the figure typed in (P)
add("U1", "U1: a late payment after a year whose figure is typed in: nothing is read, nothing is refused",
    (*year_of(2025), typed(), fin(2025, "2026-01-20", "m4.3.0"), pay("late", H, 600, "2025-12-15", "2026-02-10"),
     *R1200),
    (Show(2026, live=True, lands={"late": ("carried", "600.00")}, paid="1800.00", late={"late": (R25, "600.00")}),),
    older=True, later="2026 R + 600; the line of 2026 names the year whose figure was typed in")

add("U2", "U2: a Storno of a payment a typed-in year credited refuses, naming that year; its correction is the way out",
    (*year_of(2025, dec="p"), typed(), fin(2025, "2026-01-20", "m4.3.0"), *R1200, storno("p", "2026-02-10T13:00")),
    (), older=True, refuses=((2026, "weg_previous_year_payments_unknown", 2025),),
    way_out=(cor(2025, "2026-03-01"), fin(2025, "2026-03-02")),
    shows_after=(Show(2025, idx=1, lands={"p": ("received", "600.00")}, paid="7200.00"),
                 Show(2026, live=True, lands={"q": TAKEN}, paid="600.00")),
    later="2025' 7.200, 2026 600")

add("U2'", "U2': the same after a root of m4.17.0 whose figure its rule does not reproduce (R6)",
    (*year_of(2025, dec="p"), typed(), fin(2025, "2026-01-20", "m4.17.0"), *R1200, storno("p", "2026-02-10T13:00")),
    (), older=True, refuses=((2026, "weg_previous_year_payments_mismatch", 2025),),
    way_out=(cor(2025, "2026-03-01"), fin(2025, "2026-03-02")),
    shows_after=(Show(2025, idx=1, lands={"p": ("received", "600.00")}, paid="7200.00"),
                 Show(2026, live=True, lands={"q": TAKEN}, paid="600.00")),
    later="2025' 7.200, 2026 600")

# ------------------------------------------------------------------------------------------- years without levy block
add("C5", "C5: a Sonderzahlung paid on time stays closed in a year of v0.4.0 and is shown by no later year",
    (pay("lv", S, 1000, "2025-11-15"), *year_of(2025), fin(2025, "2026-01-20", "m4.4.0")),
    (Show(2026, live=True, absent=("lv",), levy="0.00"),),
    older=True, later="2026 levy 0")

add("C5'", "C5': a Sonderzahlung booked after its year of v0.4.0 was finalized refuses, naming that year",
    (pay("lv", S, 1000, "2025-11-15"), *year_of(2025), fin(2025, "2026-01-20", "m4.4.0"),
     pay("lv2", S, 500, "2025-12-10", "2026-02-01")),
    (), older=True, refuses=((2026, "weg_older_statement_correction_required", 2025),),
    way_out=(cor(2025, "2026-03-01"), fin(2025, "2026-03-02")),
    shows_after=(Show(2025, idx=1, lands={"lv": ("received", "1000.00"), "lv2": ("received", "500.00")}, levy="1500.00"),
                 Show(2026, live=True, absent=("lv", "lv2"), levy="0.00")),
    later="2025' levy 1.500, 2026 0")

add("C5'-draft", "C5' with a correction draft of 2025: the refusal names it and says that it can be finalized or deleted",
    (pay("lv", S, 1000, "2025-11-15"), *year_of(2025), fin(2025, "2026-01-20", "m4.4.0"),
     pay("lv2", S, 500, "2025-12-10", "2026-02-01"), cor(2025, "2026-02-15")),
    (), older=True, refuses=((2026, "weg_older_statement_correction_required", 2025),),
    way_out=(fin(2025, "2026-03-02"),),
    shows_after=(Show(2025, idx=1, lands={"lv": ("received", "1000.00"), "lv2": ("received", "500.00")}, levy="1500.00"),
                 Show(2026, live=True, absent=("lv", "lv2"), levy="0.00")),
    later="2025' levy 1.500, 2026 0")

add("S1", "S1: a second statement of one period is refused (R5, merged with PR #1068)", (), (), c=False,
    later="way out: Korrekturentwurf anlegen on the existing 2025")
add("C2'-pin", "C2' (R1 row): a Storno of one of two late payments behind one late row refuses, naming the year that booked the row",
    (pay("hg", H, 11000, "2025-06-01"), pay("sh", R, 1000, "2025-11-20"), fin(2025, "2026-01-20", "m4.17.0"),
     pay("l1", H, 600, "2025-12-15", "2026-02-10"), pay("l2", H, 300, "2025-12-16", "2026-02-11"),
     pay("hg26", H, 12000, "2026-03-05"), fin(2026, "2026-12-20", "m4.17.0"), storno("l1", "2027-02-10T13:00"),
     pay("hg27", H, 12000, "2027-03-01")),
    (), older=True, refuses=((2027, R1_CODE, 2026, "row"),),
    way_out=(cor(2026, "2027-03-10"), fin(2026, "2027-03-11")),
    shows_after=(Show(2026, idx=1, absent=("l1", "l2"), paid="12000.00"),
                 Show(2027, live=True, lands={"l1": ("netted", "600.00"), "q": ("netted", "-600.00"), "l2": ("carried", "300.00"),
                                              "hg27": ("received", "12000.00")}, paid="12300.00")),
    later="R1 names 2026 (one late row +900 for l1 and l2) -> 2026' computes without it; 2027 12.300", **_SOLL12)

_D1 = (pay("hg", H, 11000, "2025-06-01"), pay("sh", R, 1000, "2025-11-20"), fin(2025, "2026-01-20", "m4.4.0"),
       storno("sh", "2026-02-10T13:00"), pay("hg26", H, 10000, "2026-03-01"), pay("sh26", R, 400, "2026-03-02"),
       fin(2026, "2026-12-20", "m4.17.0"), pay("hg27", H, 12000, "2027-03-01"))
_D1_AFTER = (Show(2025, idx=1, lands={"sh": ("kept", "1000.00")}, paid="12000.00", parts={"sh": ("1000.00", Z, "1000.00")}),
             Show(2026, idx=1, lands={"q": TAKEN_1000, "sh26": ("received", "400.00")}, paid="9400.00",
                  parts={"q": ("-1000.00", Z, "-1000.00"), "sh26": ("400.00", Z, "400.00")}),
             Show(2027, live=True, lands={"hg27": ("received", "12000.00")}, paid="12000.00"))
add("D1", "D1: two older years that cannot be read for one owner, each holding one half of a pair: the correction of the first "
          "counts its half by its own rule, the other years wait, the correction of the second pins against it",
    _D1, (), older=True, refuses=((2027, R1_CODE, 2025, "parts"), (2027, R1_CODE, 2026, "pending")),
    way_out=(cor(2025, "2027-03-10"), fin(2025, "2027-03-11"), ("then",), cor(2026, "2027-03-12"), fin(2026, "2027-03-13")),
    shows_after=_D1_AFTER,
    later="R1 names 2025 -> 2025' counts sh by its own rule (deferred) -> R4 names 2026 -> 2026' pins q against it; 2025' 12.000, "
          "2026' 9.400, 2027 12.000; Σ 33.400 = bank", **_SOLL12)

add("D1r", "D1r (review round 3 of PR #1161): D1 with the Storno's year corrected first: its take-back cannot be read against 2025 "
           "and never defers, so the correction of 2026 waits for 2025's; then as D1",
    (*_D1, cor(2026, "2027-03-05")), (), older=True,
    refuses=((2026, R1_CODE, 2025, "parts"), (2027, R1_CODE, 2026, "pending")),
    way_out=(cor(2025, "2027-03-10"), fin(2025, "2027-03-11"), ("then",), fin(2026, "2027-03-13")),
    shows_after=_D1_AFTER,
    later="2026' refused R1 parts naming 2025 (a take-back never defers) -> 2025' counts sh by its own rule (deferred) -> R4 "
          "names 2026 -> 2026' pins q; 2025' 12.000, 2026' 9.400 (not 11.000 / 10.000: Σ 21.400 = the bank's 11.000 + 1.000 - "
          "1.000 + 10.000 + 400), 2027 12.000", **_SOLL12)

add("D2", "D2: a typed-in year credits p, the year after it takes q back and carries a late share behind one late row of both: "
          "the correction of the first year counts its half by its own rule, the other years wait for the second",
    (pay("hg", H, 11400, "2025-06-01"), pay("p", H, 600, "2025-12-10"), typed(), fin(2025, "2026-01-20", "m4.10.0"),
     storno("p", "2026-02-10T13:00"), pay("l", R, 1000, "2025-11-20", "2026-03-01"), pay("hg26", H, 12000, "2026-03-05"),
     fin(2026, "2026-12-20", "m4.17.0"), pay("hg27", H, 12000, "2027-03-01")),
    (), older=True, refuses=((2027, R6_CODE, 2025), (2027, R1_CODE, 2026, "pending")),
    way_out=(cor(2025, "2027-03-10"), fin(2025, "2027-03-11"), ("then",), cor(2026, "2027-03-12"), fin(2026, "2027-03-13")),
    shows_after=(Show(2025, idx=1, lands={"p": ("kept", "600.00")}, paid="12000.00"),
                 Show(2026, idx=1, lands={"q": TAKEN, "l": ("carried", "1000.00")}, paid="12000.00",
                      parts={"l": ("600.00", Z, "600.00")}, ledger={"l": "1000.00", "split": "-600.00"}, closing="400.00"),
                 Show(2027, live=True, lands={"hg27": ("received", "12000.00")}, paid="12000.00")),
    later="2027: R6 names 2025 -> R4 names 2026; 2025' 12.000; 2026' 12.000, split -600, closes 400; 2027 12.000", **_SOLL12)

add("D3", "D3: a correction of an older chain nets a pair that a later year's late split row names together with another payment: "
          "its pin is unknown, so it counts the pair by its own rule (deferred); a new year waits for the year of the row, a correction "
          "of a year an older engine finalized does not",
    (fin(2024, "2025-02-01", "m4.10.0"), pay("sh", R, 1000, "2024-12-10", "2025-06-01", assigned=(2025, 1)),
     storno("sh", "2025-06-01T12:00"), fin(2025, "2025-06-02", "m4.10.0"), cor(2025, "2025-06-03"),
     pay("l", R, 400, "2024-07-10", "2026-01-10", assigned=(2024, 7)), fin(2026, "2026-02-01", "m4.10.0"),
     fin(2025, "2026-03-01"), cor(2024, "2026-04-01")),
    (Show(2025, idx=1, lands={"sh": ("netted", "1000.00"), "q": ("netted", "-1000.00")}, paid="0.00",
          parts={"sh": (Z, Z, Z), "q": (Z, Z, Z)}),
     Show(2024, live=True, absent=("sh", "q", "l"), paid="0.00")),
    older=True, pr1=False, refuses=((2027, R1_CODE, 2026, "pending"),),
    way_out=(fin(2024, "2026-05-01"), cor(2026, "2026-05-02"), fin(2026, "2026-05-03")),
    shows_after=(Show(2024, idx=1, absent=("sh", "q", "l"), paid="0.00"), Show(2026, idx=1, absent=("sh", "q", "l"), paid="0.00"),
                 Show(2027, live=True, lands={"l": ("carried", "400.00")}, paid="400.00", parts={"l": ("400.00", Z, "400.00")})),
    later="2025' holds the pair netted (0 / 0 / 0, deferred) while the 2026 root books one late row of 400 for 2024 that names the pair "
          "and `l`; R4 names 2026 for 2027; the correction of 2024 replaces a statement of an older engine and computes and is finalized "
          "while the pair is open; 2026' drops the row; 2027 carries `l` 400 (paid 400, out 400); Σ credited 400 = the bank's 400",
    **_SOLL12)

# ---------------------------------------------------------------------------------- the rows of the sixth check (F1, F2)
add("T1", "T1 (F1): a transition year that read nothing counts by value date only; the payment is carried by 2027",
    (*year_of(2025, months=range(1, 12)), pay("p", H, 600, "2025-12-20", assigned=(2026, 1)),
     fin(2025, "2026-01-20", "m4.10.0"), cor(2025, "2026-01-25"), *year_of(2026, months=range(1, 12)),
     fin(2026, "2027-01-20", "m4.17.0"), *year_of(2027)),
    (Show(2025, paid="6600.00", late={}), Show(2026, paid="6600.00", late={}),
     Show(2027, live=True, lands={"p": ("carried", "600.00")}, paid="7800.00", late={"p": (R25, "600.00")})),
    older=True, pr1=False, later="2025 6.600; 2026 6.600; 2027 7.800; Σ 21.000 = paid (without the rule: 20.400 and no refusal); the "
                                 "line of 2027 names 2025 for the prepayment of 20.12.2025 that no year counted, not 2026")

add("T1'", "T1': the same with a 2026 of `main` before PR #1068 that froze a record (efa14c70)",
    (*year_of(2025, months=range(1, 12)), pay("p", H, 600, "2025-12-20", assigned=(2026, 1)),
     fin(2025, "2026-01-20", "m4.10.0"), cor(2025, "2026-01-25"), *year_of(2026, months=range(1, 12)),
     fin(2026, "2027-01-20", "m4.18.0@efa14c70"), *year_of(2027)),
    (Show(2025, paid="6600.00", late={}), Show(2026, paid="6600.00", late={}),
     Show(2027, live=True, lands={"p": ("carried", "600.00")}, paid="7800.00", late={"p": (R25, "600.00")})),
    older=True, pr1=False, later="2025 6.600; 2026 6.600; 2027 7.800; the line of 2027 names 2025, 2026 froze a record without the key")

add("Q3m", "Q3m (F2): after PR #1068 a year of `main` finalized on the standing root while its correction was a draft: the pair nets there",
    (pay("hg", H, 11000, "2025-06-01"), pay("sh", R, 1000, "2025-11-20"), fin(2025, "2026-01-20", "m4.18.0@9bc98cd3"),
     cor(2025, "2026-01-25"), storno("sh", "2026-02-10T13:00"), pay("hg26", H, 12000, "2026-03-01"),
     fin(2026, "2026-03-20", "m4.18.0@9bc98cd3"), fin(2025, "2026-04-01", "m4.18.0@9bc98cd3"),
     pay("hg27", H, 12000, "2027-03-01")),
    (Show(2025, idx=1, lands={"sh": ("netted", "1000.00"), "q": ("netted", "-1000.00")}, parts={"sh": (Z, Z, Z), "q": (Z, Z, Z)},
          closing=Z),
     Show(2026, idx=0, absent=("q",), closing=Z)),
    refuses=((2027, R1_CODE, 2025, "listed"),), way_out=(cor(2025, "2027-03-10"), fin(2025, "2027-03-11")),
    shows_after=(Show(2025, idx=2, lands={"sh": ("received", "1000.00")}, absent=("q",), paid="12000.00",
                      parts={"sh": ("1000.00", Z, "1000.00")}, ledger={"sh": "1000.00", "split": "-1000.00"}, opening=Z, closing=Z),
                 Show(2027, live=True, lands={"q": ("taken_back", "-1000.00"), "hg27": ("received", "12000.00")}, paid="11000.00",
                      parts={"q": ("-1000.00", Z, "-1000.00")}, ledger={"pinned:q": "1000.00", "counter:sh": "-1000.00"},
                      opening=Z, closing=Z, corrections=Z)),
    older=True, later="R2 names 2025 (q listed twice) -> 2025'' counts p (12.000, out 1.000) -> 2027 taken_back paid -1.000, "
                      "pinned +1.000, counter-entry -1.000; 2025'' 12.000; 2026 12.000; 2027 11.000; Σ 35.000; reserve 0", **_SOLL12)
add("Q3a", "Q3a: decision 2026-12-03 on existing data: 2026 of `main` opened at the root that stood while its correction was a "
           "draft; 2027 opens with the difference and refuses nothing",
    (pay("hg", H, 11000, "2025-06-01"), pay("sh", R, 1000, "2025-11-20"), fin(2025, "2026-01-20", "m4.17.0"),
     cor(2025, "2026-02-01"), pay("hg26", H, 12000, "2026-03-01"), fin(2026, "2026-12-20", "m4.17.0"),
     fin(2025, "2027-01-05", "m4.17.0"), pay("hg27", H, 12000, "2027-03-01")),
    (Show(2025, idx=1, paid="11500.00", closing="500.00"), Show(2026, paid="12000.00", opening=Z, closing=Z),
     Show(2027, live=True, paid="12000.00", ledger={}, opening="500.00", closing="500.00", corrections="500.00")),
    older=True, later="no refusal; 2027 `opening_corrections` +500", soll_cor=11500, **_SOLL12)
add("Q3b", "Q3b: as Q3a, but the correction of 2025 was created after 2026 was finalized: R3 names 2026",
    (pay("hg", H, 11000, "2025-06-01"), pay("sh", R, 1000, "2025-11-20"), fin(2025, "2026-01-20", "m4.17.0"),
     pay("hg26", H, 12000, "2026-03-01"), fin(2026, "2026-12-20", "m4.17.0"), cor(2025, "2027-01-04"),
     fin(2025, "2027-01-05", "m4.17.0"), pay("hg27", H, 12000, "2027-03-01")),
    (Show(2025, idx=1, paid="11500.00", closing="500.00"),), older=True, refuses=((2027, R1_CODE, 2026, "opening"),),
    way_out=(cor(2026, "2027-03-10"), fin(2026, "2027-03-11")),
    shows_after=(Show(2026, idx=1, paid="12000.00", ledger={}, opening="500.00", closing="500.00"),
                 Show(2027, live=True, paid="12000.00", ledger={}, opening="500.00", closing="500.00", corrections=Z)),
    later="R3 names 2026 -> 2026' opens 500", soll_cor=11500, **_SOLL12)
add("Q3n", "Q3n: finalizing 2026 is refused while the correction draft of 2025 stands (merged, #1117)", (), (), c=False,
    later="(a) 2025' finalized, then 2026; (b) the draft deleted, then 2026")
add("K1", "K1: #917 catch-up row: a payer credited in full whose share the year before did not credit; 2026 is readable through its "
          "catch-up row and 2027 takes the share back",
    (pay("sh", R, 400, "2025-12-15", assigned=(2026, 1)), fin(2025, "2026-01-20", "m4.4.0"),
     fin(2026, "2026-12-20", "m4.17.0"), storno("sh", "2027-02-10T13:00")),
    (Show(2026, paid="400.00"),
     Show(2027, live=True, lands={"q": ("taken_back", "-400.00")}, paid="-400.00", parts={"q": ("-400.00", Z, "-400.00")},
          ledger={"q": "-400.00", "pinned:q": "400.00"}, closing=Z)),
    older=True, former=("o",), later="2027 taken_back -400; Anna paid 2026 400, 2027 -400; ledger 2027 Storno -400, pinned +400; Σ 0 = bank")


# ------------------------------------------------------------------------ a payment the closed statement holds in part (#1122)
# A short fiscal year: 2025 is 01.01. to 30.06.2025, 2026 the twelve months after it (01.07.2025 to 30.06.2026), 2027 the next twelve.
# A statement of an assigned-month engine (`m4.10.0`) counts of a payment that is assigned to the whole year 2025 the months that lie in
# its period: 6/12 of it. It leaves the rest to the next period without closing the payment, so the next statement carries what is left
# and names the root as the statement that closed the year, though the root holds half of the payment. Hausgeld Soll 7.200,00 €.
SHORT = ((2025, date(2025, 1, 1), date(2025, 6, 30)), (2026, date(2025, 7, 1), date(2026, 6, 30)),
         (2027, date(2026, 7, 1), date(2027, 6, 30)))
add("H1", "#1122 review round 2: a payment of 1.200,00 € assigned to the whole short year 2025 is counted in part by its statement; "
          "the next statement carries the other 600,00 € once and names the root; a correction of 2025 counts what the root counted",
    (pay("hg", H, 1200, "2025-06-15", assigned=(2025, None)), fin(2025, "2025-07-20", "m4.10.0"), fin(2026, "2026-07-20"),
     cor(2025, "2026-08-01"), fin(2025, "2026-08-02")),
    (Show(2025, idx=0, paid="600.00", late={}), Show(2025, idx=1, lands={"hg": ("received", "600.00")}, paid="600.00", late={}),
     Show(2026, lands={"hg": ("carried", "600.00")}, paid="600.00", late={"hg": (R25, "600.00")})),
    periods=SHORT, later="2025 600, 2025' 600; 2026 600; Σ 1.200 = the payment once; the line of 2026 is 600,00 for the payment of "
                         "15.06.2025 and names 2025")

add("H1k", "H1k: the payments of H1 on the first and the last day of 2025, reversed after 2026: the correction of 2025 keeps its half "
           "and names no year (the value date lies in its period), the correction of 2026 keeps the other half and names the root",
    (pay("first", H, 1200, "2025-01-01", assigned=(2025, None)), pay("last", H, 1200, "2025-06-30", assigned=(2025, None)),
     fin(2025, "2025-07-20", "m4.10.0"), fin(2026, "2026-07-20"), storno("first", "2026-09-01T13:00", "qf"),
     storno("last", "2026-09-01T13:01", "ql"), fin(2027, "2026-12-01"), cor(2025, "2026-12-02"), fin(2025, "2026-12-03"),
     cor(2026, "2026-12-04"), fin(2026, "2026-12-05")),
    (Show(2025, idx=0, paid="1200.00", late={}),
     Show(2025, idx=1, lands={"first": ("kept", "600.00"), "last": ("kept", "600.00")}, paid="1200.00", late={}),
     Show(2026, idx=0, lands={"first": ("carried", "600.00"), "last": ("carried", "600.00")}, paid="1200.00",
          late={"first": (R25, "600.00"), "last": (R25, "600.00")}),
     Show(2026, idx=1, lands={"first": ("kept", "600.00"), "last": ("kept", "600.00")}, paid="1200.00",
          late={"first": (R25, "600.00"), "last": (R25, "600.00")}),
     Show(2027, lands={"qf": ("taken_back", "-1200.00"), "ql": ("taken_back", "-1200.00")}, paid="-2400.00", late={})),
    periods=SHORT, later="2025 1.200 (root and correction); 2026 1.200 (root and correction); 2027 -2.400; Σ 0 = the bank")

add("H1b", "H1b: payments booked after the short year 2025 was finalized: those dated on its first and last day are named, the one "
           "dated on the day after its end is 2026's own",
    (pay("jan", H, 600, "2025-01-10"), fin(2025, "2025-07-20", "m4.10.0"), pay("start", H, 600, "2025-01-01", "2025-08-01"),
     pay("end", H, 600, "2025-06-30", "2025-08-02"), pay("next", H, 600, "2025-07-01", "2025-08-03"), fin(2026, "2026-07-20")),
    (Show(2025, paid="600.00", late={}),
     Show(2026, lands={"start": ("carried", "600.00"), "end": ("carried", "600.00"), "next": ("received", "600.00")}, paid="1800.00",
          late={"start": (R25, "600.00"), "end": (R25, "600.00")})),
    periods=SHORT, later="2025 600; 2026 1.800; Σ 2.400 = four payments of 600 once")
