"""A customer-name collision must not discard an invoice or alter saved data."""
import json

import pytest
from helpers import export_invoice
from test_invoice_inputs import injected
from test_invoice_revisions import SOURCE, begin, files, save
from test_issuer_profiles import FORM, YEAR
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app as m


def seed_customers():
    m.CUSTOMERS_FILE.write_text(json.dumps([
        {'name': 'Customer Alpha', 'country': 'DE', 'items': [{'description': 'Saved service'}]},
        {'name': 'Customer Beta', 'country': 'DE'},
    ]))


@pytest.mark.parametrize('language', ['de', 'en'])
@pytest.mark.parametrize('endpoint,fetch', [
    ('/generate', False), ('/customers/save', False),
    ('/customers/save', True), ('/customers/autosave', True), ('/customers/items/save', True),
])
@pytest.mark.parametrize('previous,name,error', [
    ('Customer Alpha', 'Customer Beta', 'customer_name_conflict'),
    ('Deleted', 'Deleted', 'customer_selection_missing'),
    ('Deleted', 'Customer Beta', 'customer_selection_missing'),
])
def test_customer_conflict_preserves_draft_and_json_clients(client, endpoint, fetch, language, previous, name, error):
    seed_customers()
    client.set_cookie('lang', language)
    fields = dict(FORM, buyer_name=name, _customer_identity=previous,
                  note='Keep this draft', order_reference='PO-123',
                  service_start=f'{YEAR}-09-01', service_end=f'{YEAR}-09-30')
    before_seller, before_customers = m.SELLER_FILE.read_bytes(), m.CUSTOMERS_FILE.read_bytes()
    if endpoint == '/generate':
        response = export_invoice(client, data=fields)
    else:
        response = client.post(endpoint, data=fields,
                               headers={'X-Requested-With': 'fetch'} if fetch else {})
    assert response.status_code == 409
    message = m.translate(language)[error]
    if not fetch:
        assert response.mimetype == 'text/html'
        restored = injected(response, 'SUBMITTED_FORM')
        for key, value in fields.items():
            assert restored[key] == [value]
        assert injected(response, 'FORM_ERRORS') == [
            {'field': 'buyer_name', 'index': 0, 'message': message},
        ]
    else:
        assert response.json == {'ok': False, 'message': message, 'form_errors': [
            {'field': 'buyer_name', 'index': 0, 'message': message},
        ]}
    assert m.SELLER_FILE.read_bytes() == before_seller
    assert m.CUSTOMERS_FILE.read_bytes() == before_customers
    assert not list(m.OUTPUT_DIR.iterdir())


@pytest.mark.parametrize('mode', ['invoice', 'correction', 'revision'])
def test_customer_conflict_can_be_resolved_without_losing_adjustment_context(client, fast_generation, mode):
    seed_customers()
    assert export_invoice(client, data=dict(FORM, buyer_name='Customer Alpha')).status_code == 200
    fields = dict(FORM, buyer_name='Customer Beta', _customer_identity='Customer Alpha', order_reference='KEEP')
    if mode == 'revision':
        url = begin(client)
        def submit(fields):
            return save(client, url, **fields)
    else:
        fields['number'] = f'{YEAR}-012'
        if mode == 'correction':
            fields.update(correction_source=SOURCE, doc_type='384')
        def submit(fields):
            return export_invoice(client, data=fields)
    before = files(m.DATA_DIR)
    response = submit(fields)
    assert response.status_code == 409 and response.mimetype == 'text/html'
    restored = injected(response, 'SUBMITTED_FORM')
    assert restored['_customer_identity'] == ['Customer Alpha']
    assert restored['order_reference'] == ['KEEP']
    if mode != 'invoice':
        context = 'revision_ticket' if mode == 'revision' else 'correction_source'
        assert restored[context][0]
        assert f'name="{context}"' in response.get_data(as_text=True)
    assert files(m.DATA_DIR) == before
    renamed = dict(fields, buyer_name='Renamed customer')
    assert submit(renamed).status_code == 200
    customers = m.load_customers()
    assert [customer['name'] for customer in customers] == ['Renamed customer', 'Customer Beta']
    assert customers[0]['items'] == [{'description': 'Saved service'}]

    # The original form still identifies Alpha even after the confirmed rename.
    before = files(m.DATA_DIR)
    retry = submit(renamed)
    assert retry.status_code == 200
    assert m.translate('de')['archive_reused'] in retry.text
    if mode == 'revision':
        url = begin(client)  # A fresh grant would otherwise allow replacement.
    else:
        assert submit(dict(renamed, number=f'{YEAR}-013')).status_code == 409
    assert submit(dict(renamed, unit_price='101')).status_code == 409
    assert files(m.DATA_DIR) == before

    customers[0]['city'] = 'Bremen'
    m._write_json(m.CUSTOMERS_FILE, customers)
    changed = files(m.DATA_DIR)
    assert submit(renamed).status_code == 409
    assert files(m.DATA_DIR) == changed
