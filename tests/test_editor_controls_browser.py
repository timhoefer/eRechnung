"""Shared controls in the actual editor, including dynamically added rows."""

from test_browser_workflows import browser as browser
from test_browser_workflows import live_page as live_page
from test_browser_workflows import open_editor
from test_issuer_profiles import client as client

import app


def test_reused_menu_tracks_only_the_current_row(live_page):
    from playwright.sync_api import expect

    app._write_json(app.CUSTOMERS_FILE, [{"name": "Studio", "items": [
        {"description": "Design", "quantity": "2", "unit": "DAY", "unit_price": "300"},
        {"description": "Text", "quantity": "1", "unit": "HUR", "unit_price": "80"},
    ]}])
    page = open_editor(live_page)
    page.locator("#add-row").click()
    rows = page.locator("#items .position-row")
    first = rows.first.locator("[name=description]")
    second = rows.last.locator("[name=description]")
    first.focus()
    expect(first).to_have_attribute("aria-expanded", "true")
    first.press("ArrowUp")
    expect(page.locator(".combo-menu:visible .combo-opt:last-child.active")).to_have_count(1)
    # A direct focus change does not dispatch mousedown or Tab.
    second.focus()
    expect(first).to_have_attribute("aria-expanded", "false")
    expect(second).to_have_attribute("aria-expanded", "true")
    second.fill("tex")
    options = page.locator(".combo-menu:visible .combo-opt")
    expect(options).to_have_count(1)
    options.locator(".combo-opt-desc").click()
    expect(second).to_have_value("Text")
    expect(rows.last.locator("[name=unit_price]")).to_have_value("80")
    expect(first).to_have_value("")
    expect(second).to_have_attribute("aria-expanded", "false")


def test_format_menu_commits_only_the_chosen_profile(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    trigger = page.locator("#format-trigger")
    profile = page.locator("#profile")
    trigger.press("ArrowDown")
    trigger.press("Tab")
    expect(trigger).not_to_be_focused()
    expect(trigger).to_have_attribute("aria-expanded", "false")
    expect(profile).to_have_value("en16931")
    trigger.press("ArrowDown")
    trigger.press("ArrowDown")
    expect(page.locator("#format-menu .active")).to_contain_text("XRechnung")
    trigger.press("Escape")
    expect(trigger).to_have_attribute("aria-expanded", "false")
    expect(profile).to_have_value("en16931")
    trigger.press("Enter")
    trigger.press("ArrowDown")
    trigger.press("Enter")
    expect(profile).to_have_value("xrechnung")
    expect(trigger).to_have_attribute("aria-expanded", "false")
    trigger.click()
    page.locator('#format-menu [data-profile="en16931"] .combo-opt-desc').click()
    expect(profile).to_have_value("en16931")
    expect(trigger).to_have_attribute("aria-expanded", "false")


def test_confirmation_is_consumed_once_and_escape_resets_it(live_page):
    page = open_editor(live_page)
    # The close event is queued. A second request in the same turn must not
    # consume the first dialog's affirmative result.
    page.evaluate("""() => {
        const first = confirmCustomerSwitch();
        document.querySelector('#customer-switch-dialog [value=discard]').click();
        Promise.all([first, confirmCustomerSwitch()]).then(answers => { window.answers = answers; });
    }""")
    page.wait_for_function("() => Array.isArray(window.answers)")
    assert page.evaluate("window.answers") == [True, False]
    page.evaluate("() => { confirmCustomerSwitch().then(answer => { window.nextAnswer = answer; }); }")
    page.locator("#customer-switch-dialog").press("Escape")
    page.wait_for_function("() => typeof window.nextAnswer === 'boolean'")
    assert page.evaluate("window.nextAnswer") is False


def test_success_and_error_notices_leave_undo_available(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    page.locator("#add-row").click()
    rows = page.locator("#items .position-row")
    rows.last.locator("[name=description]").fill("Testposition")
    rows.last.locator(".del").click()
    expect(rows).to_have_count(1)
    expect(page.locator("#a11y-live")).to_have_text(page.evaluate("window.MSG_ITEM_DELETED"))
    page.evaluate("window.EditorNotifications.success('OK')")
    notice = page.locator("#toast")
    expect(notice).to_have_attribute("role", "status")
    page.evaluate("window.EditorNotifications.error('<b>Fehler</b>')")
    expect(notice).to_have_attribute("role", "alert")
    expect(notice).to_have_text("<b>Fehler</b>")
    page.locator("#undo-toast button").click()
    expect(page.locator("#undo-toast")).to_be_hidden()
    expect(rows).to_have_count(2)
    expect(rows.last.locator("[name=description]")).to_have_value("Testposition")
