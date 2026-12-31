"""Necessary funding conditions for a restored reserve ledger (#1506).

The live rules decided each movement on the balance of its moment. The archive
does not prove that moment: a later take-back leaves no trace of the room its
row once made, and overlapping requests can record their times in another order
than they were decided in. Every bound here follows from two facts that hold in
any order: a draw had to fit the gross amount of its item on top of a balance
that is never negative, and only a positive adjustment lowers standing draws.
"""
from collections import defaultdict
from collections.abc import Hashable, Iterable, Mapping
from decimal import Decimal
from typing import NamedTuple

ZERO = Decimal(0)


class Movement(NamedTuple):
    cost: Hashable
    amount: Decimal  # Positive for a withdrawal, payout or negative adjustment.
    stands: bool  # Neither taken back nor reversed.


class _Chain(NamedTuple):
    drawn: Decimal  # Standing draws including all predecessors.
    ever: Decimal  # The same with draws taken back or reversed.
    lowered: Decimal  # Standing positive adjustments.
    adjusted: Decimal  # The same with adjustments taken back.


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
        before = _Chain(*(sum(amounts, ZERO) for amounts in zip(*(chain[item] for item in earlier[key])))) if earlier[key] \
            else _Chain(ZERO, ZERO, ZERO, ZERO)
        draws = [m for m in own[key] if m.amount > 0]
        lowering = [m for m in own[key] if m.amount < 0]
        now = _Chain(
            before.drawn + sum(m.amount for m in draws if m.stands),
            before.ever + sum(m.amount for m in draws),
            before.lowered - sum(m.amount for m in lowering if m.stands),
            before.adjusted - sum(m.amount for m in lowering),
        )
        # At the last standing draw of this item all others were there. No more than all adjustments,
        # including those taken back later, can have made room for it.
        carried = max(before.drawn - now.adjusted, ZERO)
        if any(carried + m.amount > gross[key] for m in draws) or (
                any(m.stands for m in draws) and now.drawn - now.adjusted > gross[key]):
            over.add(key)
        if now.ever < now.lowered or any(before.lowered - m.amount > now.ever for m in lowering):
            under.add(key)
        chain[key] = now
        following = successor.get(key)
        if following is None:
            if now.drawn < now.lowered:
                under.add(key)
        else:
            waiting[following] -= 1
            if not waiting[following]:
                ready.append(following)
    if len(chain) != len(gross):
        raise ValueError('The receipt chain has a cycle or names a missing item.')
    return over, under
