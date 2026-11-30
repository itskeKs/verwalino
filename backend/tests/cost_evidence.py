"""Evidence of payment for fixture costs: the WEG statement charges a cost in the year it was paid (#903).

A cost that a fixture inserts is charged by a WEG statement only with an assigned outgoing bank line on a
community account of its property. These helpers add that line, with the cost's gross amount and a value date
inside the period the fixture computes, on the property's first LAUFEND account.
"""
from datetime import date

_INSERT = """INSERT INTO bank_transaction(id, organization_id, bank_account_id, booking_date, value_date, amount,
    counterparty_name, purpose, import_hash, status, cost_entry_id)
  SELECT gen_random_uuid(), c.organization_id, a.id, CAST(%(day)s AS date), CAST(%(day)s AS date),
    -COALESCE(CAST(%(amount)s AS numeric), c.gross_amount),
    'Synthetic supplier', 'Synthetic payment', md5(c.id::text || CAST(%(day)s AS date)::text), 'ZUGEORDNET', c.id
  FROM cost_entry c JOIN LATERAL (SELECT id FROM bank_account WHERE organization_id=c.organization_id
    AND property_id=c.property_id AND account_type='LAUFEND' ORDER BY created_at, id LIMIT 1) a ON true
  WHERE c.id=%(cost)s"""


def pay_cost_sync(cursor, cost_id, day=date(2025, 6, 3), amount=None):
    """Assign an outgoing bank line of `amount` (default: the gross amount) on `day` to the cost; psycopg2 cursor."""
    cursor.execute(_INSERT, {'cost': str(cost_id), 'day': day, 'amount': amount})
    assert cursor.rowcount == 1, f'cost {cost_id} has no LAUFEND account to pay from'


async def pay_cost_async(session, cost_id, day=date(2025, 6, 3), amount=None):
    """The same for a SQLAlchemy async session."""
    from sqlalchemy import text
    statement = _INSERT.replace('%(', ':').replace(')s', '')
    import uuid
    result = await session.execute(text(statement), {'cost': uuid.UUID(str(cost_id)), 'day': day, 'amount': amount})
    assert result.rowcount == 1, f'cost {cost_id} has no LAUFEND account to pay from'
