"""Evidence of payment for a cost: an outgoing bank line on a community account (#903)."""
from datetime import date
from decimal import Decimal


def pay_cost(world, account_id, cost_id, amount, value_date, *, name='Lieferant'):
    """Import an outgoing bank line of `amount` with `value_date` and assign it to the cost; returns its id."""
    day = date.fromisoformat(value_date)
    text = str(Decimal(amount)).replace('.', ',')
    statement = ('Buchungstag;Wertstellung;Betrag;Name;IBAN;Verwendungszweck;Währung\n'
                 f'{day:%d.%m.%Y};{day:%d.%m.%Y};-{text};{name};;Rechnung {cost_id};EUR\n').encode()
    response = world.act('POST', f'/api/bank-accounts/{account_id}/imports', params={'dry_run': 'false'},
                         files={'file': ('payment.csv', statement, 'text/csv')})
    assert response.status_code == 200, response.text
    rows = world.act('GET', '/api/bank-transactions',
                     params={'bank_account_id': account_id, 'status': 'NEU'}).json()['items']
    line = next(row for row in rows if f'Rechnung {cost_id}' in (row.get('purpose') or ''))
    response = world.act('POST', f"/api/bank-transactions/{line['id']}/assign", json={'cost_entry_id': cost_id})
    assert response.status_code == 200, response.text
    return line['id']
