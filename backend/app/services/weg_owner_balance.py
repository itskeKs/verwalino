"""Read the frozen WEG result for both the page and the PDF; never recalculate money."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal

_UNIT_KEYS = ('unit_number', 'cost_total', 'plan_reserve_soll', 'plan_advance', 'levy_soll', 'abrechnungsspitze')


def recipients_of_the_day_apply(payload: dict | None, recipients: Sequence | None, resolution_date: date | None) -> bool:
    """Whether the statement's Spitze goes to the owners frozen with its resolution link (#901).

    Only a statement with a Spitze per unit (engine m4.14.0) whose link froze recipients; any other statement keeps the
    recipients of its key date and the layout it was finalized with.
    """
    return bool(recipients) and resolution_date is not None and 'units' in ((payload or {}).get('result') or {})


def owner_balance_results(payload: dict | None, recipients: Sequence | None = None,
                          resolution_date: date | None = None,
                          takebacks: Mapping[str, Sequence[dict]] | None = None,
                          late_bookings: Mapping[str, Sequence[dict]] | None = None,
                          refund_takebacks: Mapping[str, Sequence[dict]] | None = None) -> list[dict]:
    """The owners' figures of a frozen statement.

    `recipients` are the owners of each unit on `resolution_date`, the day of the linked resolution, frozen with the link
    (#901, rows with `unit_id`, `owner_profile_id` and the cent-exact `amount`): the Spitze of each unit then belongs to them
    instead of to the owners of the key date. An owner who no longer receives it keeps their own Hausgeld block and
    their Zahlbetrag loses the Spitze; a recipient without a result in the statement (no day in the period) has only the Spitze.

    `takebacks` are the lines that name the credits a Storno took back, per owner (`app.services.weg_takebacks.takeback_lines`,
    #1121): an owner who has some gets them as `takebacks`; the key exists for no other owner, so a statement without a
    `credited_by` in its record has the results it always had. `late_bookings` are the lines that name the payments the statement
    credits for a year that was already closed, per owner (`app.services.weg_late_bookings.late_booking_lines`, #1122), kept the same
    way under `late_bookings`: a statement without a `closed_by` in its record has the results it always had. `refund_takebacks` are the
    lines that name the refunds a Storno gave back, per owner (`app.services.weg_takebacks.refund_takeback_lines`, #1260), kept under
    `refund_takebacks` the same way: a statement without a `charged_by` in its record has the results it always had.
    """
    results = _frozen_results(payload)
    if recipients_of_the_day_apply(payload, recipients, resolution_date):
        _lay_over_the_recipients_of_the_day(payload, results, recipients, resolution_date)
    for result in results:
        if takebacks and takebacks.get(result['owner_profile_id']):
            result['takebacks'] = list(takebacks[result['owner_profile_id']])
        if late_bookings and late_bookings.get(result['owner_profile_id']):
            result['late_bookings'] = list(late_bookings[result['owner_profile_id']])
        if refund_takebacks and refund_takebacks.get(result['owner_profile_id']):
            result['refund_takebacks'] = list(refund_takebacks[result['owner_profile_id']])
    return results


def _lay_over_the_recipients_of_the_day(payload: dict, results: list[dict], recipients: Sequence, day: date) -> None:
    received: dict[str, list[dict]] = {}
    for unit in payload['result']['units']:
        for row in recipients:
            if str(row.unit_id) == unit['unit_id']:
                received.setdefault(str(row.owner_profile_id), []).append(
                    {**{key: unit[key] for key in _UNIT_KEYS}, 'key_date': day.isoformat(), 'amount': str(row.amount)})
    known = {result['owner_profile_id'] for result in results}
    for owner_id in sorted(set(received) - known):
        # No Hausgeld figure of the owner is in the statement: none is shown, none is invented.
        results.append({'owner_profile_id': owner_id, 'owner_cost_total': '0.00', 'abrechnungsspitze': '0.00',
                        'plan_soll': None, 'paid': None, 'account_balance': None, 'payment_amount': '0.00',
                        'ownership_periods': []})
    for result in results:
        units = received.get(result['owner_profile_id'], [])
        spitze = sum((Decimal(unit['amount']) for unit in units), Decimal('0.00'))
        result['payment_amount'] = str(Decimal(result['payment_amount']) - Decimal(result['abrechnungsspitze']) + spitze)
        result['abrechnungsspitze'] = str(spitze)
        result['units'] = units


def _frozen_results(payload: dict | None) -> list[dict]:
    if not payload or payload.get('run_type') != 'WEG_JAHRESABRECHNUNG':
        return []
    inputs = payload.get('inputs', {})
    units = {u['id']: u['number'] for u in inputs.get('units', [])}
    period = payload['period']
    results = []
    for owner in payload.get('result', {}).get('owners', []):
        # Legacy snapshots retain their original render path and digest.
        if owner.get('payment_amount') is None:
            continue
        result = {key: owner[key] for key in (
            'owner_profile_id', 'owner_cost_total', 'abrechnungsspitze',
            'plan_soll', 'paid', 'account_balance', 'payment_amount')}
        # The special levy block exists only for an owner whose run froze levy figures (#405).
        if 'levy_soll' in owner:
            result.update({key: owner[key] for key in ('levy_soll', 'levy_paid', 'levy_balance')})
        # The Abrechnungsspitze per unit (#899, engine m4.14.0): the units whose Spitze this owner receives as an
        # owner on the key date, with the unit's figures and the owner's share. An empty list is a statement
        # of that engine whose owner receives none; an older payload has no key and keeps its layout.
        if 'units' in payload.get('result', {}):
            result['units'] = [
                {**{key: unit[key] for key in (
                    'unit_number', 'key_date', 'cost_total', 'plan_reserve_soll', 'plan_advance', 'levy_soll',
                    'abrechnungsspitze')}, 'amount': recipient['amount']}
                for unit in payload['result']['units'] for recipient in unit['recipients']
                if recipient['owner_profile_id'] == owner['owner_profile_id']
            ]
        result['ownership_periods'] = [
            {'unit_number': units[p['unit_id']],
             'valid_from': max(p['from'], period['start']),
             'valid_to': min(p['to'] or period['end'], period['end'])}
            for p in inputs.get('owner_periods', [])
            if p['owner_profile_id'] == owner['owner_profile_id']
            and p['from'] <= period['end'] and (p['to'] is None or p['to'] >= period['start'])
        ]
        results.append(result)
    return results
