"""The retained-record hash of a bank line covers its text exactly while that text is kept (#1056)."""
import pytest

from app.services.organization_deletion_service import retained_hash

pytestmark = pytest.mark.no_db

ROW = {'id': '00000000-0000-0000-0000-000000000001', 'organization_id': '00000000-0000-0000-0000-000000000002',
       'amount': '650.00', 'status': 'ZUGEORDNET', 'import_hash': 'a' * 64, 'updated_at': '2026-03-01T00:00:00+00:00',
       'counterparty_name': 'Lisa Beispiel', 'counterparty_iban': 'DE02120300000000202051', 'purpose': 'Miete 03/2026'}


@pytest.mark.parametrize('column', ['counterparty_name', 'counterparty_iban', 'purpose'])
def test_the_hash_of_a_kept_bank_line_covers_each_text_column(column):
    changed = {**ROW, column: 'Gelöscht'}
    assert retained_hash('bank_transaction', changed, keep_text=True) != retained_hash('bank_transaction', ROW, keep_text=True)


@pytest.mark.parametrize('column', ['counterparty_name', 'counterparty_iban', 'purpose'])
def test_the_hash_of_a_scrubbed_bank_line_leaves_the_text_out_as_before(column):
    changed = {**ROW, column: 'Gelöscht'}
    assert retained_hash('bank_transaction', changed) == retained_hash('bank_transaction', ROW)
    assert retained_hash('bank_transaction', {**ROW, 'amount': '651.00'}) != retained_hash('bank_transaction', ROW)
