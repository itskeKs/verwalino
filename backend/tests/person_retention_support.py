"""Synthetic records for personal retention checks."""


async def repayment_recipient(api, property_id, *, role='tenant', value_date='2026-02-01', book=True):
    async def create(path, body):
        response = await api.post(path, json=body)
        assert response.status_code == 201, response.text
        return response.json()

    person = await create('/api/persons', {'first_name': 'Rita', 'last_name': 'Rückzahlung'})
    profile = await create(f'/api/{role}-profiles', {'person_id': person['id']})
    bank = await create('/api/bank-accounts', {'property_id': str(property_id),
        'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000', 'label': 'Synthetic repayment account'})
    payment = await create('/api/payments', {'bank_account_id': bank['id'], 'direction': 'OUT',
        'amount': '125.00', 'value_date': value_date, f'{role}_profile_id': profile['id'],
        'payment_type': 'KALTMIETE' if role == 'tenant' else 'SONDERZAHLUNG',
        'period_year': int(value_date[:4]), 'period_month': 2})
    if book:
        response = await api.post(f"/api/payments/{payment['id']}/book")
        assert response.status_code == 200, response.text
        payment = response.json()
    return person, payment


async def manual_cost_recipient(api, property_id, *, invoice_year=2020, service_year=2017):
    async def create(path, body):
        response = await api.post(path, json=body)
        assert response.status_code == 201, response.text
        return response.json()

    person = await create('/api/persons', {'first_name': 'Udo', 'last_name': 'Rechnung'})
    vendor = await create('/api/vendors', {'person_id': person['id']})
    response = await api.get('/api/cost-categories')
    assert response.status_code == 200, response.text
    category = next(row for row in response.json() if row['code'] == 'GRUNDSTEUER' and row['plan_version'] == 1)
    cost = await create('/api/cost-entries', {'property_id': str(property_id), 'vendor_id': vendor['id'],
        'cost_category_id': category['id'], 'cost_category_plan_version': 1, 'source': 'MANUAL',
        'invoice_date': f'{invoice_year}-06-01', 'service_period_from': f'{service_year}-01-01',
        'service_period_to': f'{service_year}-12-31', 'gross_amount': '99.00',
        'tenant_apportionable': 'NICHT_UMLAGEFAEHIG'})
    confirmed = await api.post(f"/api/cost-entries/{cost['id']}/confirm")
    assert confirmed.status_code == 200, confirmed.text
    return person, confirmed.json()


async def issued_unscoped_notice(api, source, *, period_start, period_end, issue_date):
    bank = await api.post('/api/bank-accounts', json={'property_id': str(source['property']),
        'account_type': 'LAUFEND', 'iban': 'DE89370400440532013000', 'label': 'Synthetic reminder account'})
    assert bank.status_code == 201, bank.text
    draft = await api.post('/api/dunning/tenant', json={'tenant_profile_id': str(source['tenant']),
        'lease_agreement_id': str(source['lease']), 'period_start': period_start, 'period_end': period_end,
        'reference_date': issue_date})
    assert draft.status_code == 201, draft.text
    issued = await api.post(f"/api/dunning/{draft.json()['id']}/issue")
    assert issued.status_code == 200, issued.text
    notice = issued.json()
    assert (notice['issue_date'], notice['status'], notice['accounting_scope_id']) == (issue_date, 'issued', None)
    return notice
