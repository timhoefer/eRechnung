"""Field hints must not move neighbouring inputs out of their row."""
import json

import pytest
from test_browser_workflows import browser as browser
from test_browser_workflows import fill_invoice, open_editor, submit_invoice
from test_browser_workflows import live_page as live_page
from test_issuer_profiles import client as client

import app as m


@pytest.mark.parametrize('language', ['de', 'en'])
@pytest.mark.parametrize('width', [1440, 960])
def test_missing_phone_keeps_contact_inputs_aligned(live_page, language, width):
    from playwright.sync_api import expect

    seller = json.loads(m.SELLER_FILE.read_text())
    seller['phone'] = ''
    m._write_json(m.SELLER_FILE, seller)
    page, base = live_page
    page.context.add_cookies([{'name': 'lang', 'value': language, 'url': base}])
    page = open_editor(live_page, '/?edit_issuer=1')
    fill_invoice(page, note='Keep the draft')
    page.locator('#format-trigger').click()
    page.locator('[data-profile="xrechnung"]').click()
    assert submit_invoice(page) == 422
    page.set_viewport_size({'width': width, 'height': 1000})
    phone = page.locator('#settings-form [name="phone"]')
    hint = phone.locator('..').locator('.input-error-message')
    expect(hint).to_be_visible()
    boxes = [page.locator(f'#settings-form [name="{name}"]').bounding_box()
             for name in ['phone', 'email', 'web']]
    assert max(box['y'] for box in boxes) - min(box['y'] for box in boxes) < 1
    assert hint.bounding_box()['y'] >= boxes[0]['y'] + boxes[0]['height']
    expect(page.locator('[name="note"]')).to_have_value('Keep the draft')
    phone.fill('+493012345678')
    expect(hint).to_have_count(0)
    boxes = [page.locator(f'#settings-form [name="{name}"]').bounding_box()
             for name in ['phone', 'email', 'web']]
    assert max(box['y'] for box in boxes) - min(box['y'] for box in boxes) < 1
