"""A draft must not silently adopt a different template on export."""
import json

import pytest
from confirmation_helpers import BUYER
from helpers import confirmed_post
from lxml import html
from test_browser_workflows import browser as browser
from test_browser_workflows import fill_invoice, open_editor, submit_invoice
from test_browser_workflows import live_page as live_page
from test_invoice_design import save
from test_invoice_inputs import injected
from test_issuer_profiles import FORM, add_issuer
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app as m
import invoice_design as design


def editor_fields(response):
    form = html.fromstring(response.data).get_element_by_id('invoice-form')
    return {name: form.xpath(f'./input[@name="{name}"]/@value')[0]
            for name in ('seller_revision', 'design_revision')}


def assert_draft(response, fields, message):
    assert response.status_code == 409 and response.mimetype == 'text/html'
    warning = html.fromstring(response.data).get_element_by_id('export-design-conflict')
    assert 'hidden' not in warning.attrib
    assert m.translate('de')[message] in warning.text_content()
    draft = injected(response, 'SUBMITTED_FORM')
    for key in ('number', 'description', 'unit_price', 'note', 'closing_note'):
        assert draft[key] == [fields[key]]
    assert not list(m.OUTPUT_DIR.iterdir())
    assert not m.CUSTOMERS_FILE.exists()


@pytest.mark.parametrize('change', ['assign', 'update', 'reset', 'legacy'])
def test_concurrent_design_edit_requires_review_before_export(client, fast_generation, change):
    if change in ('update', 'reset'):
        saved = save(client, settings={'signoff': 'Original signoff'})
        assert saved.status_code == 200
    fields = FORM | editor_fields(client.get('/')) | {'note': 'Invoice draft', 'closing_note': 'Keep this'}
    if change == 'legacy':
        fields.pop('design_revision')
    preview = client.post('/preview-html', data=fields)
    assert preview.status_code == 200 and 'Updated signoff' not in preview.text
    if change == 'reset':
        changed = save(client, action='assign', id='standard')
    elif change == 'update':
        changed = save(client, action='update', id=saved.json['assigned'], settings={'signoff': 'Updated signoff'})
    else:
        changed = save(client, settings={'signoff': 'Updated signoff'})
    assert changed.status_code == 200
    seller = m.SELLER_FILE.read_bytes()
    assert client.post('/preview-html', data=fields).status_code == 409
    response = confirmed_post(client, '/generate', data=fields)
    assert_draft(response, fields, 'export_design_conflict')
    assert m.SELLER_FILE.read_bytes() == seller

    reviewed = fields | editor_fields(response)
    assert reviewed['design_revision'] == changed.json['assigned_revision']
    preview = client.post('/preview-html', data=reviewed)
    assert preview.status_code == 200
    assert ('Updated signoff' in preview.text) == (change != 'reset')
    assert confirmed_post(client, '/generate', data=reviewed).status_code == 200
    invoice = json.loads(next(m.OUTPUT_DIR.glob('*.json')).read_text(encoding='utf-8'))['invoice']
    assert invoice.get('design', design.DEFAULT)['signoff'] == (
        design.DEFAULT['signoff'] if change == 'reset' else 'Updated signoff')


def test_another_issuer_editing_their_own_template_does_not_invalidate_draft(client, fast_generation):
    issuer, _ = add_issuer(client)
    assert save(client, settings={'signoff': 'Original signoff'}).status_code == 200
    fields = FORM | editor_fields(client.get('/'))
    assert save(client, issuer=issuer, settings={'signoff': 'Other issuer'}).status_code == 200
    assert 'Original signoff' in client.post('/preview-html', data=fields).text
    assert confirmed_post(client, '/generate', data=fields).status_code == 200


def test_legacy_form_cannot_preview_an_untracked_custom_design(client):
    fields = FORM | {'seller_revision': editor_fields(client.get('/'))['seller_revision']}
    assert save(client, settings={'signoff': 'Untracked signoff'}).status_code == 200
    assert client.post('/preview-html', data=fields).status_code == 409
    assert save(client, action='assign', id='standard').status_code == 200
    response = client.post('/preview-html', data=fields)
    assert response.status_code == 200 and 'Untracked signoff' not in response.text


def test_export_rechecks_design_after_customer_confirmation(client):
    original = json.dumps([BUYER])
    m.CUSTOMERS_FILE.write_text(original, encoding='utf-8')
    fields = FORM | editor_fields(client.get('/')) | {'buyer_city': 'Hamburg'}
    response = client.post('/generate', data=fields, headers={'X-Requested-With': 'fetch'})
    assert response.status_code == 428
    token = response.json['confirmation']['token']
    assert save(client, settings={'signoff': 'Updated signoff'}).status_code == 200
    response = client.post('/generate', data=fields, headers={'X-Change-Confirmation': token})
    assert response.status_code == 409 and m.translate('de')['export_design_conflict'] in response.text
    assert not list(m.OUTPUT_DIR.iterdir())
    assert m.CUSTOMERS_FILE.read_text(encoding='utf-8') == original


@pytest.mark.parametrize('contents', ['{', '{"version": 999}', pytest.param('[' * 5000, id='deeply-nested')])
def test_bad_design_submission_keeps_form(client, contents):
    fields = FORM | editor_fields(client.get('/')) | {'note': 'Invoice draft', 'closing_note': 'Keep this'}
    path = m.SELLER_FILE.parent / design.FILE_NAME
    path.write_text(contents, encoding='utf-8')
    response = confirmed_post(client, '/generate', data=fields)
    assert_draft(response, fields, 'design_unreadable')
    assert not editor_fields(response)['design_revision']
    api = client.get('/designs')
    assert api.status_code == 409 and api.json['error'] == m.translate('de')['design_unreadable']
    assert path.read_text(encoding='utf-8') == contents


def test_saving_in_designer_then_switching_language_keeps_the_reviewed_template(live_page, fast_generation):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    fill_invoice(page)
    revision = page.locator('#invoice-form [name="design_revision"]')
    original = revision.input_value()
    page.locator('#design-open').click()
    page.locator('[data-module="footer"]').click()
    page.locator('#design-signoff').fill('My reviewed signoff')
    page.locator('#design-manage').click()
    page.locator('#design-name').fill('Studio')
    page.locator('#design-save').click()
    expect(page.locator('#invoice-designer')).to_be_hidden()
    expect(revision).not_to_have_value(original)
    reviewed = revision.input_value()
    with page.expect_navigation():
        page.locator('.langswitch a').filter(has_text='EN').click()
    expect(revision).to_have_value(reviewed)
    expect(page.locator('#export-design-conflict')).to_be_hidden()
    expect(page.frame_locator('#preview-frame').locator('body')).to_contain_text('My reviewed signoff')
    assert submit_invoice(page) == 200


@pytest.mark.parametrize('action', ['delete_unrelated', 'switch_language', 'legacy_language'])
def test_draft_exposes_external_design_change(client, live_page, fast_generation, action):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    fill_invoice(page)
    revision = page.locator('#invoice-form [name="design_revision"]')
    original = revision.input_value()
    unused = save(client, name='Unused').json['assigned']
    changed = save(client, settings={'signoff': 'New external signoff'}).json
    if action == 'legacy_language':
        revision.evaluate("field => field.remove()")
    if action == 'delete_unrelated':
        page.locator('#design-open').click()
        page.locator('#design-manage').click()
        page.locator(f'[data-template-id="{unused}"]').click()
        page.locator('#design-delete').click()
        page.locator('#design-delete-confirm').click()
        expect(page.locator('#design-delete-dialog')).to_be_hidden()
        page.locator('#design-close').click()
        expect(revision).to_have_value(original)
        assert submit_invoice(page) == 409
    else:
        with page.expect_navigation():
            page.locator('.langswitch a').filter(has_text='EN').click()
        expect(page.locator('#export-design-conflict')).to_be_visible()
        with page.expect_navigation():
            page.locator('.langswitch a').filter(has_text='DE').click()
    expect(page.locator('#export-design-conflict')).to_be_visible()
    expect(revision).to_have_value(changed['assigned_revision'])
    expect(page.locator('#invoice-form [name="description"]')).to_have_value(FORM['description'])
    expect(page.frame_locator('#preview-frame').locator('body')).to_contain_text('New external signoff')
    assert submit_invoice(page) == 200
