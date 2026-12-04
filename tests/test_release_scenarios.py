"""Remaining release-checklist journeys using real UI, PDF/XML and test storage."""
import json

import pytest
from helpers import export_invoice
from lxml import etree
from test_browser_workflows import browser as browser
from test_browser_workflows import fill_invoice, open_editor, submit_invoice
from test_browser_workflows import live_page as live_page
from test_issuer_profiles import FORM, YEAR
from test_issuer_profiles import client as client

import app as m
import invoice_revisions
from zugferd import extract_xml_from_pdf, validate_schematron, validate_xml_bytes


def invoice_xml(path):
    xml = path.with_suffix('.xml').read_bytes() if path.with_suffix('.xml').exists() else extract_xml_from_pdf(path.read_bytes())
    assert xml is not None
    ok, errors = validate_xml_bytes(xml)
    assert ok, errors
    result = validate_schematron(xml)
    assert result['available'] and result['ok'], result
    return etree.fromstring(xml)


@pytest.mark.parametrize('language', ['de', 'en'])
def test_new_customer_is_saved_only_explicitly_without_overwrite_warning(live_page, language):
    from playwright.sync_api import expect

    page, base = live_page
    page.context.add_cookies([{'name': 'lang', 'value': language, 'url': base}])
    page = open_editor(live_page)
    requests = []
    page.on('request', lambda request: requests.append(request.url) if '/customers/' in request.url else None)
    page.locator('[name="buyer_name"]').fill('New fictional customer')
    # Wait longer than the 700 ms autosave debounce, then complete the customer.
    page.wait_for_timeout(1000)
    assert m.load_customers() == []
    page.locator('[name="buyer_address_line"]').fill('Example Street 42')
    page.locator('[name="buyer_city"]').fill('Berlin')
    page.locator('[name="buyer_email"]').fill('new@example.org')
    page.locator('[name="note"]').focus()
    page.wait_for_timeout(1000)
    assert m.load_customers() == []
    assert requests == []
    expect(page.locator('#change-confirmation')).not_to_be_visible()
    with page.expect_response(lambda response: '/customers/save?' in response.url) as saved:
        page.locator('#cust-save-btn').click()
    assert saved.value.status == 200
    expect(page.locator('#change-confirmation')).not_to_be_visible()
    expect(page.locator('#cust-save-btn')).to_be_disabled()
    customers = m.load_customers()
    assert len(customers) == 1
    assert customers[0]['name'] == 'New fictional customer'
    assert customers[0]['address_line'] == 'Example Street 42'
    assert customers[0]['email'] == 'new@example.org'


@pytest.mark.parametrize('profile', ['en16931', 'xrechnung'])
def test_priced_line_requires_description_and_can_be_repaired(live_page, profile):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    fill_invoice(page)
    page.locator('#format-trigger').click()
    page.locator(f'[data-profile="{profile}"]').click()
    page.locator('#add-row').click()
    second = page.locator('.position-row').nth(1)
    second.locator('[name="unit_price"]').fill('200')
    assert submit_invoice(page) == 422
    second = page.locator('.position-row').nth(1)
    expect(second.locator('[name="description"]')).to_have_attribute('aria-invalid', 'true')
    expect(second.locator('[name="unit_price"]')).to_have_value('200')
    assert not list(m.OUTPUT_DIR.glob('*.pdf'))
    second.locator('[name="description"]').fill('Second service')
    assert submit_invoice(page) == 200
    pdf = m.OUTPUT_DIR / f'Rechnung_{FORM["number"]}.pdf'
    root = invoice_xml(pdf)
    assert root.xpath('string(//*[local-name()="GrandTotalAmount"])') == '357.00'
    assert len(root.xpath('//*[local-name()="IncludedSupplyChainTradeLineItem"]')) == 2


@pytest.mark.parametrize('language', ['de', 'en'])
@pytest.mark.parametrize('profile', ['en16931', 'xrechnung'])
@pytest.mark.parametrize('entry', ['archive', 'editor'])
def test_address_correction_prefills_all_fields_and_preserves_original(client, live_page, language, profile, entry):
    from playwright.sync_api import expect

    fields = FORM | {'profile': profile, 'language': language,
        'quantity': '2', 'unit': 'HUR', 'unit_price': '125',
        'service_start': f'{YEAR}-09-01', 'service_end': f'{YEAR}-09-30',
        'item_start': f'{YEAR}-09-02', 'item_end': f'{YEAR}-09-29',
        'discount': '10', 'discount_type': 'pct', 'discount_reason': 'Loyalty',
        'prepaid': '50', 'prepaid_ref': 'Advance 001', 'order_reference': 'PO-ORIGINAL',
        'note': 'Original note'}
    assert export_invoice(client, data=fields).status_code == 200
    source = m.OUTPUT_DIR / f'Rechnung_{FORM["number"]}.pdf'
    original = {p.name: p.read_bytes() for p in m.OUTPUT_DIR.iterdir() if p.suffix in {'.pdf', '.json', '.xml'}}
    data = json.loads(source.with_suffix('.json').read_text())
    page, base = live_page
    page.context.add_cookies([{'name': 'lang', 'value': language, 'url': base}])
    page = open_editor(live_page)
    if entry == 'archive':
        page.locator('#settings-toggle').click()
        page.locator('.row-menu summary').first.click()
        with page.expect_navigation():
            page.locator('.row-menu a[href*="doc_type=384"]').first.click()
    else:
        page.locator('[name="description"]').fill('Unsaved draft')
        page.locator('[name="note"]').fill('Do not lose this without asking')
        page.locator('#doc_type').select_option('384')
        ref = page.locator('[name="ref_number"]')
        ref.click()
        page.locator('.combo-menu:visible .combo-opt').get_by_text(FORM['number'], exact=True).click()
        dialog = page.locator('#reference-load-dialog')
        expect(dialog).to_be_visible()
        dialog.locator('[value="cancel"]').click()
        expect(page.locator('[name="description"]')).to_have_value('Unsaved draft')
        expect(page.locator('[name="note"]')).to_have_value('Do not lose this without asking')
        assert 'correction_source=' not in page.url
        ref.click()
        page.locator('.combo-menu:visible .combo-opt').get_by_text(FORM['number'], exact=True).click()
        with page.expect_navigation():
            dialog.locator('[value="load"]').click()
    for field in ['buyer_name', 'buyer_email', 'buyer_address_line', 'description', 'quantity', 'unit',
                  'unit_price', 'due_date', 'service_start', 'service_end', 'item_start', 'item_end',
                  'discount', 'discount_type', 'discount_reason', 'prepaid', 'prepaid_ref', 'order_reference', 'note', 'profile']:
        expect(page.locator(f'#invoice-form [name="{field}"]')).to_have_value(fields[field])
    for field in ['item_start', 'discount', 'prepaid', 'order_reference']:
        expect(page.locator(f'[name="{field}"]')).to_be_visible()
    expect(page.locator('#invoice-number')).to_have_value(f'{YEAR}-012')
    expect(page.locator('[name="ref_number"]')).to_have_value(FORM['number'])
    expect(page.locator('[name="ref_date"]')).to_have_value(FORM['issue_date'])
    page.locator('[name="buyer_address_line"]').fill('Corrected Street 99')
    page.locator('#cust-save-btn').click()
    expect(page.locator('#change-confirmation')).to_be_visible()
    with page.expect_response(lambda response: '/customers/save?' in response.url and response.status == 200):
        page.locator('#change-confirm-button').click()
    assert submit_invoice(page) == 200
    corrected_path = m.OUTPUT_DIR / f'Rechnung_{YEAR}-012.pdf'
    corrected = json.loads(corrected_path.with_suffix('.json').read_text())
    assert corrected['items'] == data['items']
    assert corrected['buyer'] == data['buyer'] | {'address_line': 'Corrected Street 99'}
    for field in ['due_date', 'service_start', 'service_end', 'discount', 'prepaid', 'order_reference']:
        assert corrected['invoice'][field] == data['invoice'][field]
    for name, content in original.items():
        assert (m.OUTPUT_DIR / name).read_bytes() == content
    before_xml, after_xml = invoice_xml(source), invoice_xml(corrected_path)
    monetary = '//*[local-name()="SpecifiedTradeSettlementHeaderMonetarySummation"]'
    amounts_before = [(node.tag, node.text, dict(node.attrib)) for node in before_xml.xpath(monetary)[0]]
    amounts_after = [(node.tag, node.text, dict(node.attrib)) for node in after_xml.xpath(monetary)[0]]
    assert amounts_before == amounts_after
    assert after_xml.xpath('string(//*[local-name()="DuePayableAmount"])') == '217.75'
    page.goto(base + '/validate')
    expect(page.locator('.arch-row')).to_have_count(2)
    expect(page.locator('.arch-row').filter(has_text=FORM['number'])).to_be_visible()
    expect(page.locator('.arch-row').filter(has_text=f'{YEAR}-012')).to_be_visible()


@pytest.mark.parametrize('profile', ['en16931', 'xrechnung'])
def test_edit_description_preserves_amounts_and_downloadable_previous_version(client, live_page, profile):
    from playwright.sync_api import expect

    fields = FORM | {'profile': profile, 'description': 'Desgin', 'quantity': '5', 'unit': 'HUR', 'unit_price': '200'}
    assert export_invoice(client, data=fields).status_code == 200
    source = m.OUTPUT_DIR / f'Rechnung_{FORM["number"]}.pdf'
    old_pdf = source.read_bytes()
    old_data = json.loads(source.with_suffix('.json').read_text())
    seller = m.SELLER_FILE.read_bytes()
    customers = m.load_customers()
    customers[0]['items'] = [{'description': 'Design', 'quantity': '1', 'unit': 'C62', 'unit_price': '100'}]
    m._write_json(m.CUSTOMERS_FILE, customers)
    page = open_editor(live_page)
    page.locator('#settings-toggle').click()
    page.locator('.row-menu summary').first.click()
    page.locator('.archive-revise-form button').first.click()
    page.locator('#change-acknowledged').check()
    with page.expect_navigation():
        page.locator('#change-confirm-button').click()
    page.locator('[name="description"]').fill('Design')
    page.locator('[name="description"]').press('Tab')
    for field in ['number', 'quantity', 'unit', 'unit_price']:
        expect(page.locator(f'#invoice-form [name="{field}"]')).to_have_value(fields[field])
    assert submit_invoice(page) == 200
    assert m.SELLER_FILE.read_bytes() == seller
    new_data = json.loads(source.with_suffix('.json').read_text())
    assert new_data['items'] == [old_data['items'][0] | {'description': 'Design'}]
    assert invoice_xml(source).xpath('string(//*[local-name()="GrandTotalAmount"])') == '1190.00'
    assert len(invoice_revisions.versions(m.OUTPUT_DIR, source.name)) == 1
    page.goto(live_page[1] + '/validate')
    expect(page.locator('.arch-row')).to_have_count(1)
    page.locator('.row-menu summary').first.click()
    page.locator('a[href*="/archive/versions/"]').first.click()
    previous_pdf = page.locator('a[href*="/pdf?"]').first.get_attribute('href')
    assert page.request.get(live_page[1] + previous_pdf).body() == old_pdf
    page = open_editor(live_page)
    expect(page.locator('#invoice-number')).to_have_value(f'{YEAR}-012')
