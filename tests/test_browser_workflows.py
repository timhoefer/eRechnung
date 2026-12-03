"""Real DOM/navigation regressions; only fictional data in pytest's isolated store.

CI installs Chromium. Locally, ERECHNUNG_BROWSER_CHANNEL=chrome can use Chrome.
Set ERECHNUNG_REQUIRE_BROWSER=1 to require these checks instead of skipping when
Playwright or its browser is unavailable.
"""
import json
import os
import threading

import pytest
from helpers import export_invoice
from test_issuer_profiles import FORM
from test_issuer_profiles import client as client
from test_review_regressions import seed_archive
from werkzeug.serving import make_server

import app as m


@pytest.fixture(scope='module')
def browser():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        if os.environ.get('ERECHNUNG_REQUIRE_BROWSER') == '1':
            pytest.fail('Playwright is required for browser regression tests')
        pytest.skip('Install requirements-browser.txt to run browser tests')
    with sync_playwright() as runtime:
        try:
            instance = runtime.chromium.launch(channel=os.environ.get('ERECHNUNG_BROWSER_CHANNEL') or None)
        except Exception as exc:
            if os.environ.get('ERECHNUNG_REQUIRE_BROWSER') == '1':
                pytest.fail(f'Browser launch failed: {exc}')
            pytest.skip('Chromium unavailable; run python -m playwright install chromium')
        yield instance
        instance.close()


@pytest.fixture
def live_page(client, browser, monkeypatch):
    monkeypatch.setattr(m, 'drafthorse_version_info', lambda: {})
    server = make_server('127.0.0.1', 0, m.app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    context = browser.new_context(viewport={'width': 1280, 'height': 1000})
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    try:
        yield page, f'http://127.0.0.1:{server.server_port}'
    finally:
        context.close()
        server.shutdown()
        thread.join(timeout=5)
    assert errors == []


def open_editor(live_page, path='/'):
    page, base = live_page
    page.goto(base + path)
    page.keyboard.press('Escape')  # Dismiss release notes in the fresh test session.
    return page


def fill_invoice(page, **updates):
    for key, value in (FORM | updates).items():
        control = page.locator(f'#invoice-form [name="{key}"]')
        if control.evaluate('element => element.tagName') == 'SELECT':
            if control.is_visible():
                control.select_option(value)
            else:
                label = control.locator(f'option[value="{value}"]').inner_text()
                button = control.locator('..').locator('.unitsel-btn')
                button.evaluate('element => element.scrollIntoView({block: "center"})')
                button.click()
                page.locator('.combo-menu:visible .combo-opt').get_by_text(label, exact=True).click()
        else:
            control.fill(value)


def submit_invoice(page):
    with page.expect_navigation() as response:
        page.locator('#generate-btn').click()
    return response.value.status


def test_description_typo_correction_preserves_original_amounts(client, live_page):
    from playwright.sync_api import expect
    assert export_invoice(client, data=dict(FORM, description='Desgin', quantity='5', unit_price='200')).status_code == 200
    customers = m.load_customers()
    customers[0]['items'] = [{'description': 'Design', 'quantity': '1', 'unit': 'C62', 'unit_price': '100'}]
    m._write_json(m.CUSTOMERS_FILE, customers)
    page = open_editor(live_page, f'/?correction_source=Rechnung_{FORM["number"]}.pdf&doc_type=384')
    page.locator('[name="description"]').fill('Design')
    page.locator('[name="description"]').press('Tab')
    expect(page.locator('[name="quantity"]')).to_have_value('5')
    expect(page.locator('[name="unit_price"]')).to_have_value('200')
    assert submit_invoice(page) == 200
    corrected = [json.loads(p.read_text()) for p in m.OUTPUT_DIR.glob('*.json')
                 if json.loads(p.read_text())['invoice']['doc_type'] == '384']
    assert len(corrected) == 1
    assert corrected[0]['items'][0]['quantity'] == '5'
    assert corrected[0]['items'][0]['unit_price'] == '200'


def test_saved_position_requires_explicit_selection(live_page):
    from playwright.sync_api import expect
    m._write_json(m.CUSTOMERS_FILE, [{'name': 'Client', 'items': [
        {'description': 'Design', 'quantity': '2', 'unit': 'DAY', 'unit_price': '300'}]}])
    page = open_editor(live_page)
    page.locator('[name="description"]').fill('Design')
    page.locator('[name="description"]').press('Tab')
    expect(page.locator('[name="unit_price"]')).to_have_value('0')
    page.locator('[name="description"]').click()
    page.locator('.combo-menu:visible .combo-opt').filter(has_text='Design').click()
    expect(page.locator('[name="quantity"]')).to_have_value('2')
    expect(page.locator('[name="unit_price"]')).to_have_value('300')


def test_error_row_can_be_reset_or_followed_by_a_clean_row(live_page):
    from playwright.sync_api import expect
    page = open_editor(live_page)
    fill_invoice(page, unit_price='100 EUR')
    assert submit_invoice(page) == 422
    expect(page.locator('[name="unit_price"]')).to_have_attribute('aria-invalid', 'true')
    page.locator('#add-row').click()
    expect(page.locator('.position-row').nth(1).locator('.input-error-message')).to_have_count(0)
    expect(page.locator('.position-row').nth(1).locator('[aria-invalid]')).to_have_count(0)
    page.locator('.position-row').nth(1).locator('.del').click()
    page.locator('.position-row').first.locator('.del').click()
    expect(page.locator('.input-error-message')).to_have_count(0)
    expect(page.locator('[name="unit_price"]')).to_have_value('0')
    fill_invoice(page, unit_price='200')
    assert submit_invoice(page) == 200



def test_invalid_optional_amounts_survive_rejection_and_clear_when_removed(live_page):
    from playwright.sync_api import expect
    page = open_editor(live_page)
    fill_invoice(page)
    page.locator('.position-row .add-extras').click()
    page.locator('[name="item_discount"]').fill('invalid')
    page.locator('#add-discount').click()
    page.locator('[name="discount"]').fill('invalid')
    page.locator('#add-prepaid').click()
    page.locator('[name="prepaid"]').fill('invalid')
    assert submit_invoice(page) == 422
    for name in ['item_discount', 'discount', 'prepaid']:
        expect(page.locator(f'[name="{name}"]')).to_be_visible()
        expect(page.locator(f'[name="{name}"]')).to_have_value('invalid')
    page.locator('.position-row .del-extras').click()
    page.locator('#del-discount').click()
    page.locator('#del-prepaid').click()
    expect(page.locator('.input-error-message')).to_have_count(0)
    expect(page.locator('[aria-invalid]')).to_have_count(0)
    assert submit_invoice(page) == 200


def test_customer_rename_survives_failed_export_and_confirmation(live_page):
    from playwright.sync_api import expect
    m._write_json(m.CUSTOMERS_FILE, [{'name': 'Original customer', 'country': 'DE', 'city': 'Berlin',
                                    'postcode': '10115', 'address_line': 'Teststr. 2', 'payment_term_days': 14}])
    page = open_editor(live_page)
    page.locator('[name="buyer_name"]').fill('Original')
    page.locator('.combo-menu:visible .combo-opt').filter(has_text='Original customer').click()
    page.locator('[name="buyer_name"]').fill('Renamed customer')
    page.locator('[name="description"]').fill('Work')
    page.locator('[name="unit_price"]').fill('100 EUR')
    assert submit_invoice(page) == 422
    expect(page.locator('[name="_customer_identity"]')).to_have_value('Original customer')
    page.locator('#cust-save-btn').click()
    expect(page.locator('#change-confirmation')).to_be_visible()
    with page.expect_response(lambda response: '/customers/save?' in response.url and response.status == 200):
        page.locator('#change-confirm-button').click()
    expect(page.locator('[name="_customer_identity"]')).to_have_value('Renamed customer')
    expect(page.locator('#cust-save-btn')).to_be_disabled()
    assert [customer['name'] for customer in m.load_customers()] == ['Renamed customer']


@pytest.mark.parametrize('inplace', [False, True])
def test_archive_page_navigation_preserves_selections(live_page, inplace):
    from playwright.sync_api import expect
    seed_archive(205)
    page, base = live_page
    if inplace:
        page = open_editor(live_page)
        page.locator('#settings-toggle').click()
    else:
        page.goto(base + '/validate')
    expect(page.locator('.arch-row')).to_have_count(100)
    page.locator('[data-archive-select]').click()
    page.locator('[data-archive-entry]').first.check()
    expect(page.locator('[data-archive-count]')).to_contain_text('1')
    page.locator('[data-archive-page]').last.click()
    expect(page.locator('.archive-pagination')).to_contain_text('2')
    expect(page.locator('[data-archive-count]')).to_contain_text('1')
    page.locator('[data-archive-all]').check()
    expect(page.locator('[data-archive-count]')).to_contain_text('205')
    page.locator('[data-archive-page]').last.click()
    expect(page.locator('.arch-row')).to_have_count(5)
    expect(page.locator('[data-archive-entry]:checked')).to_have_count(5)
    expect(page.locator('[data-archive-count]')).to_contain_text('205')
