"""A cancellation may be corrected or revised, but cannot be cancelled again."""

import pytest
from helpers import export_invoice
from test_browser_workflows import browser as browser
from test_browser_workflows import live_page as live_page
from test_browser_workflows import open_editor
from test_issuer_profiles import FORM, YEAR
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation


@pytest.fixture
def cancellation(client, fast_generation):
    fields = dict(FORM, doc_type='381', number=f'{YEAR}-012', issue_date=f'{YEAR}-10-02',
                  ref_number='EXTERNAL-42', ref_date='2024-02-29')
    assert export_invoice(client, data=fields).status_code == 200
    return fields


def test_cancellation_reference_is_only_offered_for_corrections(client, live_page, cancellation):
    from playwright.sync_api import expect

    assert export_invoice(client, data=FORM).status_code == 200
    page = open_editor(live_page)
    kind = page.locator('#doc_type')
    ref = page.locator('[name=ref_number]')
    date = page.locator('[name=ref_date]')
    choices = page.locator('.combo-menu:visible .combo-opt-desc')
    kind.select_option('381')
    ref.click()
    expect(choices).to_have_text([FORM['number']])
    ref.fill(FORM['number'])
    expect(date).to_have_value(FORM['issue_date'])
    ref.fill(cancellation['number'])
    expect(choices).to_have_count(0)
    expect(date).to_have_value('')
    ref.press('Tab')
    expect(ref).to_be_editable()
    ref.fill('')

    kind.select_option('384')
    ref.click()
    with page.expect_navigation():
        choices.filter(has_text=cancellation['number']).click()
    expect(kind).to_have_value('384')
    expect(kind.locator('option[value="381"]')).to_have_count(0)
    expect(ref).not_to_be_editable()
    expect(ref).to_have_value(cancellation['number'])
    expect(date).to_have_value(cancellation['issue_date'])


def test_reference_menu_distinguishes_internal_spaces(client, live_page, fast_generation):
    from playwright.sync_api import expect

    numbers = ["A 12", "A  12"]
    for number in numbers:
        assert export_invoice(client, data=dict(FORM, number=number)).status_code == 200
    page = open_editor(live_page)
    page.locator('#doc_type').select_option('384')
    page.locator('[name=ref_number]').click()
    options = page.locator('.combo-menu:visible .combo-opt-desc')
    expect(options).to_have_count(2)
    assert sorted(options.all_inner_texts()) == sorted(numbers)


def test_reference_menu_measures_preserved_spaces_before_opening_upwards(client, live_page, fast_generation):
    from playwright.sync_api import expect

    for i in (1, 2):
        number = f"2026-0{i}234        000-2026-0{i}"
        assert export_invoice(client, data=dict(FORM, number=number)).status_code == 200
    page = open_editor(live_page)
    page.set_viewport_size({"width": 1040, "height": 420})
    page.locator("#doc_type").select_option("384")
    field = page.locator("[name=ref_number]")
    page.evaluate("async () => { await document.fonts.ready; }")
    field.focus()
    menu = page.locator(".combo-menu:visible")
    expect(menu).to_be_in_viewport(ratio=1)
    box = menu.bounding_box()
    assert box["y"] + box["height"] <= field.bounding_box()["y"]


def test_switch_to_cancellation_clears_only_the_suggested_date(live_page, cancellation):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    page.locator('[name=description]').fill('Unsaved draft')
    kind = page.locator('#doc_type')
    ref = page.locator('[name=ref_number]')
    date = page.locator('[name=ref_date]')
    kind.select_option('384')
    ref.fill(cancellation['number'])
    expect(date).to_have_value(cancellation['issue_date'])
    ref.press('Tab')
    page.locator('#reference-load-dialog').press('Escape')
    kind.select_option('381')
    expect(date).to_have_value('')
    expect(ref).to_have_value(cancellation['number'])
    kind.select_option('384')
    page.locator('#reference-load-dialog').press('Escape')
    expect(date).to_have_value(cancellation['issue_date'])
    date.fill('2025-03-04')
    kind.select_option('381')
    expect(date).to_have_value('2025-03-04')


def test_revising_cancellation_keeps_type_and_original_reference(live_page, cancellation):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    page.locator('#settings-toggle').click()
    page.locator('.row-menu summary').click()
    page.locator('.archive-revise-form button').click()
    page.locator('#change-acknowledged').check()
    with page.expect_navigation():
        page.locator('#change-confirm-button').click()
    expect(page.locator('#doc_type')).to_have_value('381')
    expect(page.locator('#doc_type option')).to_have_count(1)
    for field in ('ref_number', 'ref_date'):
        control = page.locator(f'[name={field}]')
        expect(control).not_to_be_editable()
        expect(control).to_have_value(cancellation[field])
