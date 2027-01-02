"""Independent day-by-day oracle for the interest of a dunning notice with refunds and take-backs (#1501).

Written from the rule, imports nothing of the engine. Money in integer cents.

Rule for #1501:
  A. The notice's allocation at the reference date D (#1439, ninth decision): per debtor account and payment type,
     claims = positions due by D whose Soll exceeds their assigned payments (tenant only: they take pool money of their
     own year) and refunds (a net outgoing day of money without a year) valued by D; money = every booked receipt,
     whatever its date: net incoming days without a year (year of the value date) and the excess of overpaid positions.
     A refund takes any yearless money and the excess of a position with a positive Soll; a tenant position takes money
     of its own year, also the excess of a position without Soll. Shares: oldest claim first (position before refund
     on a day), each as much as it can without taking from an older one. Money: oldest claim first takes the oldest
     money allowed to it, younger shares preserved.
  B. Interest: on each day t in (due, D] a claim open at D bears what the allocation A of the ledger of day t leaves
     uncovered on t, where the ledger of day t is every row except assigned outgoing payments valued after t, and
     cover on t is its own rows valued by t plus the money allocated to it with a value date by t (money without a
     value date always). Principal is A on the whole ledger.
"""

from __future__ import annotations

import random
from collections import defaultdict, deque
from datetime import date, timedelta
from fractions import Fraction

BASE = {
    (2025, 2): 127,
    (2026, 1): 127,
    (2026, 2): 152,
    (2027, 1): 127,
    (2027, 2): 152,
}  # in hundredths of a percent
INF = 10**15


def cents(x) -> int:
    return int(round(Fraction(str(x)) * 100))


# ------------------------------------------------------------------------------------------------ flows (small graphs)
class Graph:
    def __init__(self, n):
        self.n = n
        self.adj = [[] for _ in range(n)]
        self.edges = []  # [to, cap, cost, rev_index]

    def add(self, a, b, cap, cost=0):
        self.adj[a].append(len(self.edges))
        self.edges.append([b, cap, cost])
        self.adj[b].append(len(self.edges))
        self.edges.append([a, 0, -cost])
        return len(self.edges) - 2

    def maxflow(self, s, t):
        total = 0
        while True:
            parent = [-1] * self.n
            parent[s] = -2
            queue = deque([s])
            while queue and parent[t] == -1:
                u = queue.popleft()
                for e in self.adj[u]:
                    v, cap, _ = self.edges[e]
                    if cap > 0 and parent[v] == -1:
                        parent[v] = e
                        queue.append(v)
            if parent[t] == -1:
                return total
            push, v = INF, t
            while v != s:
                e = parent[v]
                push = min(push, self.edges[e][1])
                v = self.edges[e ^ 1][0]
            v = t
            while v != s:
                e = parent[v]
                self.edges[e][1] -= push
                self.edges[e ^ 1][1] += push
                v = self.edges[e ^ 1][0]
            total += push

    def mincost(self, s, t, want):
        flow = 0
        while flow < want:
            dist = [None] * self.n
            parent = [-1] * self.n
            dist[s] = 0
            changed = True
            while changed:  # Bellman-Ford
                changed = False
                for u in range(self.n):
                    if dist[u] is None:
                        continue
                    for e in self.adj[u]:
                        v, cap, cost = self.edges[e]
                        if cap > 0 and (dist[v] is None or dist[u] + cost < dist[v]):
                            dist[v] = dist[u] + cost
                            parent[v] = e
                            changed = True
            if dist[t] is None:
                raise AssertionError("shares not feasible")
            push, v = want - flow, t
            while v != s:
                e = parent[v]
                push = min(push, self.edges[e][1])
                v = self.edges[e ^ 1][0]
            v = t
            while v != s:
                e = parent[v]
                self.edges[e][1] -= push
                self.edges[e ^ 1][1] += push
                v = self.edges[e ^ 1][0]
            flow += push


# ------------------------------------------------------------------------------------------------ the allocation (A)
def excess_lots(soll, rows):
    """Lots of a position's excess: dated rows in date order cover the Soll first, an OUT takes the latest lots back;
    money without a date is the rest, first (written from the docstring rule of an overpaid position)."""
    lots, paid, held = [], 0, 0
    for day, amount in sorted(
        (r for r in rows if r[0] is not None), key=lambda r: r[0]
    ):
        paid += amount
        excess = max(paid - soll, 0)
        change = excess - held
        held = excess
        if change > 0:
            lots.append([day, change])
        while change < 0 and lots:
            take = min(-change, lots[-1][1])
            lots[-1][1] -= take
            change += take
            if not lots[-1][1]:
                lots.pop()
    credit = max(sum(a for _, a in rows) - soll, 0)
    known = sum(a for _, a in lots)
    if known < credit:
        lots.insert(0, [None, credit - known])
    while known > credit:
        take = min(known - credit, lots[-1][1])
        lots[-1][1] -= take
        known -= take
        if not lots[-1][1]:
            lots.pop()
    return [(d, a) for d, a in lots if a]


def allocate(kind, charges, rows, D):
    """A for one account and type. charges: {(y, m): (soll, due)}; rows: [(dir_sign*amount, y|None, m|None, day|None)].
    Returns {claim key: dict(need, share, own=[(day, amount)], money=[(day, amount)], soll, due)} for every position and
    every refund (key ('P', y, m) or ('R', day))."""
    tenant = kind == "tenant"
    positions = {}
    for (y, m), (soll, due) in charges.items():
        positions[y, m] = dict(soll=soll, due=due, own=[])
    yearless = defaultdict(int)
    for amount, y, m, day in rows:
        if y is None:
            yearless[day] += amount
        else:
            p = positions.setdefault(
                (y, m), dict(soll=0, due=date(y, m or 1, 1), own=[])
            )
            p["own"].append((day, amount))
    lots = []  # (day, year, source_rank, amount, for_refunds, for_year)
    claims = []
    out = {}
    for (y, m), p in sorted(positions.items()):
        ist = sum(a for _, a in p["own"])
        need = p["soll"] - ist
        key = ("P", y, m)
        out[key] = dict(
            need=max(need, 0),
            share=0,
            own=p["own"],
            money=[],
            soll=p["soll"],
            due=p["due"],
            refund=False,
        )
        if need > 0 and p["due"] <= D and tenant:
            claims.append(key)
        elif need < 0:
            if p["soll"] <= 0 and not tenant:
                continue  # an owner's assigned money without a charge is no money of the pool
            for day, amount in excess_lots(p["soll"], p["own"]):
                lots.append(
                    dict(
                        day=day,
                        year=y,
                        rank=(1, y, m),
                        amount=amount,
                        refunds=p["soll"] > 0,
                    )
                )
    for day, net in sorted(yearless.items(), key=lambda kv: kv[0] or date.min):
        if net > 0:
            lots.append(
                dict(
                    day=day,
                    year=day.year if day else None,
                    rank=(0, 0, 0),
                    amount=net,
                    refunds=True,
                )
            )
        elif net < 0 and day is not None and day <= D:
            key = ("R", day)
            out[key] = dict(
                need=-net,
                share=0,
                own=[(day, net)],
                money=[],
                soll=0,
                due=day,
                refund=True,
            )
            claims.append(key)
        elif net < 0 and day is None:
            raise ValueError("undated refund")
    claims.sort(
        key=lambda k: (
            out[k]["due"],
            out[k]["refund"],
            k[1] if not out[k]["refund"] else 0,
            k[2] if not out[k]["refund"] else 0,
        )
    )
    lots.sort(key=lambda l: (l["day"] or date.min, l["rank"]))

    def eligible(claim, lot):
        if out[claim]["refund"]:
            return lot["refunds"]
        return lot["year"] == claim[1]

    L, K = len(lots), len(claims)

    def network(caps):
        g = Graph(L + K + 2)
        s, t = L + K, L + K + 1
        for i, lot in enumerate(lots):
            g.add(s, i, lot["amount"])
        for j, c in enumerate(claims):
            for i, lot in enumerate(lots):
                if eligible(c, lot):
                    g.add(i, L + j, INF)
            g.add(L + j, t, caps[j])
        return g, s, t

    # Shares: prefix maxima (oldest claim first, each as much as it can without taking from an older one).
    prefix = [0]
    for k in range(1, K + 1):
        caps = [out[c]["need"] if j < k else 0 for j, c in enumerate(claims)]
        g, s, t = network(caps)
        prefix.append(g.maxflow(s, t))
    shares = [prefix[k + 1] - prefix[k] for k in range(K)]
    for c, share in zip(claims, shares):
        out[c]["share"] = share
    # Money: lexicographic, oldest claim first takes the oldest money allowed to it.
    total = sum(shares)
    if total:
        base = (L + 1) * (total + 1) * (K + 1) + 1
        g = Graph(L + K + 2)
        s, t = L + K, L + K + 1
        for i, lot in enumerate(lots):
            g.add(s, i, lot["amount"])
        edges = {}
        for j, c in enumerate(claims):
            for i, lot in enumerate(lots):
                if eligible(c, lot):
                    edges[i, j] = g.add(i, L + j, INF, i * base ** (K - 1 - j))
            g.add(L + j, t, shares[j])
        g.mincost(s, t, total)
        for (i, j), e in edges.items():
            used = g.edges[e ^ 1][1]
            if used:
                out[claims[j]]["money"].append((lots[i]["day"], used))
    return out


# ------------------------------------------------------------------------------------------------ accounts and the day loop
def accounts(ledger):
    """Split a ledger into (kind, type, charges, rows) per debtor account and type, as the rule reads one account."""
    kind = ledger["kind"]
    owners = ledger.get("owners")

    def holder(day):
        if not owners:
            return 0
        for oid, start, end in owners:
            if start <= day and (end is None or day <= end):
                return oid
        last = [o for o in owners if o[2] is not None and o[2] < day]
        return max(last, key=lambda o: o[2])[0] if last else owners[0][0]

    charge_group = {}
    groups = defaultdict(lambda: (dict(), []))
    for t, y, m, a, due in ledger["charges"]:
        g = holder(due) if kind == "owner" else 0
        charge_group[t, y, m] = g
        groups[g, t][0][y, m] = (cents(a), due)
    for t, direction, a, y, m, v, *payer in ledger["rows"]:
        amount = cents(a) * (1 if direction == "IN" else -1)
        if kind == "owner":
            who = payer[0] if payer else holder(v)
            g = (
                charge_group.get((t, y, m))
                if y is not None and charge_group.get((t, y, m)) == who
                else holder(v)
            )
            if not owners:
                g = 0
            if y is None and direction == "OUT" and v is not None and v > ledger["D"]:
                continue  # an owner's refund after D takes no part, before netting
        else:
            g = 0
        groups[g, t][1].append((amount, y, m, v))
    return [(kind, t, charges, rows, g) for (g, t), (charges, rows) in groups.items()]


def bearing(entry, day):
    if entry is None:
        return 0
    cover = sum(a for d, a in entry["own"] if d is None or d <= day) + sum(
        a for d, a in entry["money"] if d is None or d <= day
    )
    return (entry["soll"] if not entry["refund"] else 0) - cover


def notice(ledger, scope="refund-types"):
    """{(type, key): (open cents, interest cents, principal-days by half-year)} of the items the notice shows."""
    D = ledger["D"]
    result = {}
    for kind, t, charges, rows, group in accounts(ledger):
        final = allocate(kind, charges, rows, D)
        memo = {}
        history = scope == "all" or any(e["refund"] for e in final.values())

        def state(day):
            cut = (
                tuple(
                    sorted(
                        i
                        for i, r in enumerate(rows)
                        if (scope == "daily" or (r[1] is not None and r[0] < 0))
                        and r[3] is not None
                        and r[3] > day
                    )
                )
                if history
                else ()
            )
            if cut not in memo:
                memo[cut] = allocate(
                    kind, charges, [r for i, r in enumerate(rows) if i not in cut], D
                )
            return memo[cut]

        for key, entry in final.items():
            open_ = entry["need"] - entry["share"]
            if open_ <= 0 or not entry["due"] < D:
                continue
            accrued = Fraction(0)
            days_by_half = defaultdict(int)
            day = entry["due"] + timedelta(days=1)
            while day <= D:
                b = max(bearing(state(day).get(key), day), 0)
                half = (day.year, 1 if day.month < 7 else 2)
                accrued += Fraction(b * (BASE[half] + 500), 100 * 36500 * 100)  # euros
                days_by_half[half] += b
                day += timedelta(days=1)
            interest = int((accrued * 100 + Fraction(1, 2)) // 1)
            result[t, key, group] = (open_, interest, dict(days_by_half))
    return result


R, NK, HG, SZ = "KALTMIETE", "NK_VORAUSZAHLUNG", "HAUSGELD_VORSCHUSS", "SONDERZAHLUNG"
TENANT_CLASSES = ("one-claim", "months", "two-types", "cross-year", "after-D")
OWNER_CLASSES = ("one-claim", "months", "two-types", "cross-year", "owner-change")


def money(rng):
    base = rng.choice([50, 100, 100, 200, 200, 300, 400, 500, 600, 900])
    return f"{base + (rng.choice([0, 0, 0, 0.01, 0.5, 33.33]) if rng.random() < 0.2 else 0):.2f}"


def day_between(rng, start, end):
    return start + timedelta(days=rng.randrange((end - start).days + 1))


def ledger(seed, kind, cls):
    rng = random.Random(f"{kind}-{cls}-{seed}")
    cross = cls == "cross-year"
    D = date(2027, 2, 15) if cross else date(2026, 10, 1)
    types = [R if kind == "tenant" else HG]
    if cls == "two-types":
        types.append(NK if kind == "tenant" else SZ)
    if cls == "one-claim":
        months = [(2026, 3)]
    elif cross:
        months = [(2026, 11), (2026, 12), (2027, 1), (2027, 2)][: rng.randint(2, 4)]
    else:
        first = rng.randint(2, 5)
        months = [(2026, m) for m in range(first, first + rng.randint(1, 4))]
    charges = []
    for t in types:
        for y, m in months:
            if t != types[0] and rng.random() < 0.4:
                continue
            due = date(y, m, 3) if t != SZ else date(y, m, rng.choice([3, 15]))
            charges.append(
                (
                    t,
                    y,
                    m,
                    rng.choice(["100.00", "200.00", "400.00", "400.00", "500.00"]),
                    due,
                )
            )
    start = date(months[0][0], months[0][1], 1) - timedelta(days=20)
    end = D + timedelta(days=40) if cls == "after-D" or rng.random() < 0.15 else D
    rows = []
    n = rng.randint(2, 4) if cls == "one-claim" else rng.randint(3, 9)
    tagged_months = months + (
        [(months[-1][0], months[-1][1] + 1 if months[-1][1] < 12 else 1)]
        if rng.random() < 0.2
        else []
    )
    for _ in range(n):
        t = rng.choice(types)
        v = day_between(rng, start, end)
        r = rng.random()
        if r < 0.3:
            y, m = rng.choice(tagged_months)
            rows.append((t, "IN", money(rng), y, m, v))
        elif r < 0.5:
            y, m = rng.choice(tagged_months)
            rows.append((t, "OUT", money(rng), y, m, v))
        elif r < 0.75:
            rows.append(
                (
                    t,
                    "IN",
                    money(rng),
                    None,
                    None,
                    None if rng.random() < 0.07 and kind == "tenant" else v,
                )
            )
        else:
            rows.append((t, "OUT", money(rng), None, None, v))
    # Every ledger of a class has a refund by D and money that can cover it, and most a take-back.
    t = types[0]
    y, m = months[0]
    if not any(r[3] is None and r[1] == "OUT" and r[5] and r[5] <= D for r in rows):
        rows.append((t, "OUT", money(rng), None, None, day_between(rng, start, D)))
    if rng.random() < 0.8:
        rows.append(
            (
                t,
                "IN",
                f"{float(money(rng)) + 400:.2f}",
                y,
                m,
                day_between(rng, start, D),
            )
        )
        rows.append((t, "OUT", money(rng), y, m, day_between(rng, start, end)))
    result = dict(kind=kind, D=D, charges=charges, rows=rows)
    if cls == "owner-change":
        change = date(2026, rng.choice([4, 6, 8]), 1)
        result["owners"] = [
            (1, date(2020, 1, 1), change - timedelta(days=1)),
            (2, change, None),
        ]
    return result


def ledgers(kind, count):
    classes = TENANT_CLASSES if kind == "tenant" else OWNER_CLASSES
    for i in range(count):
        cls = classes[i % len(classes)]
        yield f"{kind}/{cls}/{i}", ledger(i, kind, cls)
