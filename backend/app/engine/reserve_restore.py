"""Necessary funding conditions for a restored reserve ledger (#1506).

Follow corrections in dependency order. A timestamp cannot prove the order
of movements within an item. The bounds therefore test totals and individual
amounts without requiring a particular split into intermediate balances.
"""
from collections import defaultdict, deque
from collections.abc import Hashable, Iterable, Mapping
from decimal import Decimal
from typing import NamedTuple

ZERO = Decimal(0)


def excess_contributions(amounts, pools):
    """Find uncovered units when a payment could have used different historical plans.

    A pool has one total and a maximum for each unit. Independent shares can be
    spent first. For the remaining demand, augment along paths of unused room,
    allowing a previous allocation to move to another payer of the same unit.
    """
    demand = dict(amounts)
    shared = []
    for total, shares in pools:
        if total < sum(shares.values()):
            shared.append((total, shares))
        else:
            for unit in demand.keys() & shares.keys():
                demand[unit] -= shares[unit]
    demand = {unit: amount for unit, amount in demand.items() if amount > 0}
    if not demand:
        return set()

    source, sink = object(), object()
    room = defaultdict(dict)
    for unit, amount in demand.items():
        room[unit][sink] = amount
    for total, shares in shared:
        pool = object()
        room[source][pool] = total
        for unit, amount in shares.items():
            if unit in demand:
                room[pool][unit] = amount
                room[unit][pool] = ZERO

    while True:
        previous = {source: None}
        pending = deque([source])
        while pending and sink not in previous:
            start = pending.popleft()
            for end, amount in room[start].items():
                if amount > 0 and end not in previous:
                    previous[end] = start
                    pending.append(end)
        if sink not in previous:
            return {unit for unit in demand if room[unit][sink] > 0}
        path = []
        end = sink
        while end is not source:
            start = previous[end]
            path.append((start, end))
            end = start
        amount = min(room[start][end] for start, end in path)
        for start, end in path:
            room[start][end] -= amount
            room[end][start] = room[end].get(start, ZERO) + amount


class Movement(NamedTuple):
    cost: Hashable
    amount: Decimal  # Positive for a withdrawal, payout or negative adjustment.
    stands: bool  # Neither taken back nor reversed.
    settled: bool  # Listed in a finalized statement or a payout with its own evidence.


class _Chain(NamedTuple):
    raised: Decimal  # Standing raises including all predecessors.
    gone: Decimal  # Raises taken back or reversed.
    lowered: Decimal  # Standing positive adjustments.
    back: Decimal  # Positive adjustments taken back.
    bound: Decimal  # Greatest funding admitted by this item or its predecessors together.
    before: Decimal  # Funding the standing predecessor raises could have reached.


def unreachable_funding(gross: Mapping, successor: Mapping, movements: Iterable[Movement]) -> tuple[set, set]:
    """Return overfunded and underfunded items. Unconfirmed items have zero gross."""
    own, earlier = defaultdict(list), defaultdict(list)
    for movement in movements:
        if movement.cost not in gross:
            raise ValueError('Missing cost item')
        own[movement.cost].append(movement)
    for key, following in successor.items():
        if following is not None:
            if following not in gross:
                raise ValueError('Missing successor')
            earlier[following].append(key)

    over, under, chain = set(), set(), {}
    waiting = {key: len(earlier[key]) for key in gross}
    ready = [key for key in gross if not waiting[key]]
    while ready:
        key = ready.pop()
        items = [chain[item] for item in earlier[key]]
        rows = own[key]
        previous = sum((item.raised for item in items), ZERO)
        prior_lowered = sum((item.lowered for item in items), ZERO)
        prior_bound = sum((item.bound for item in items), ZERO)
        standing = sum((m.amount for m in rows if m.amount > 0 and m.stands), ZERO)
        now = _Chain(
            previous + standing,
            sum((item.gone for item in items), ZERO) + sum(m.amount for m in rows if m.amount > 0 and not m.stands),
            prior_lowered - sum(m.amount for m in rows if m.amount < 0 and m.stands),
            sum((item.back for item in items), ZERO) - sum(m.amount for m in rows if m.amount < 0 and not m.stands),
            max(gross[key], prior_bound),
            min(previous, prior_bound),
        )
        # Even if every adjustment came first, each raise had to fit from a nonnegative balance.
        left = previous - now.lowered - now.back
        if (standing and left + standing > gross[key]) or any(
                max(left, ZERO) + m.amount > gross[key] for m in rows if m.amount > 0):
            over.add(key)
        available = min(now.raised + now.gone - prior_lowered, now.bound)
        if any(-m.amount > available for m in rows if m.amount < 0) or now.raised + now.gone < now.lowered:
            under.add(key)
        chain[key] = now
        following = successor.get(key)
        if following is not None:
            waiting[following] -= 1
            if not waiting[following]:
                ready.append(following)
    if len(chain) != len(gross):
        raise ValueError('The receipt chain has a cycle or names a missing item.')

    for last in (key for key in gross if successor.get(key) is None):
        whole = chain[last]
        funding = whole.raised - whole.lowered
        if funding < 0:
            under.add(last)
        if funding > whole.bound:
            over.add(last)
        if whole.back:
            over.update(_above_take_back_ceiling(last, chain, earlier, own, gross))
    return over, under


def _above_take_back_ceiling(last, chain, earlier, own, gross):
    """Apply 0252 to raises that relied on a subsequently cancelled adjustment."""
    members, pending = [], [last]
    while pending:
        key = pending.pop()
        members.append(key)
        pending.extend(earlier[key])
    rows = [m for key in members for m in own[key]]
    settled = min(sum((m.amount for m in rows if m.amount > 0 and m.stands and m.settled), ZERO),
                  max(gross[m.cost] for m in rows if m.amount < 0 and not m.stands))
    # Work backwards carrying the largest later gross and the room from merged branches.
    stack = [(last, ZERO, ZERO)]
    while stack:
        key, later, beside = stack.pop()
        later = max(later, gross[key])
        here = chain[key]
        level = here.raised - here.lowered
        if level > gross[key] and any(m.amount > 0 and m.stands for m in own[key]):
            if level - (chain[last].lowered - here.lowered) > max(later, settled, here.before) + beside:
                yield key
        others = {item: min(chain[item].raised + chain[item].gone, chain[item].bound) for item in earlier[key]}
        combined = beside + sum(others.values())
        stack.extend((item, later, combined - room) for item, room in others.items())
