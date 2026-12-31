"""Editor saves across delayed responses, profile changes and concurrent edits."""

from helpers import confirmed_post
from test_browser_workflows import browser as browser
from test_browser_workflows import hold_editor_script, open_editor
from test_browser_workflows import live_page as live_page
from test_editor_state_browser import saved_clients as saved_clients
from test_issuer_profiles import SELLER, add_issuer
from test_issuer_profiles import client as client

import app


def test_queued_seller_save_reviews_the_revision_created_by_autosave(live_page):
    from playwright.sync_api import expect

    # A blank profile accepts its first edit without a confirmation.
    app.save_seller({"country": "DE"})
    page = open_editor(live_page)
    name = page.locator("#settings-form [name=name]")
    held = []
    page.route("**/settings/autosave*", lambda route: held.append(route), times=1)
    with page.expect_request("**/settings/autosave*"):
        name.fill("Studio Nord")
    name.fill("Studio West")
    page.locator("#settings-form button[type=submit]").click()
    held.pop().continue_()

    expect(page.locator("#change-rows td")).to_have_text(["Studio Nord", "Studio West"])
    assert app.load_seller()["name"] == "Studio Nord"
    expect(page.locator("#master-conflict")).to_be_hidden()
    with page.expect_response("**/settings/autosave*") as saved:
        page.locator("#change-confirm-button").click()
    assert saved.value.status == 204
    page.reload()
    expect(name).to_have_value("Studio West")
    assert app.load_seller()["name"] == "Studio West"


def test_failed_seller_save_keeps_profile_and_edits_until_switch_retry(client, live_page):
    from playwright.sync_api import expect

    other, _ = add_issuer(client)
    page = open_editor(live_page, "/?issuer=default&edit_issuer=1")
    issuer = page.locator("#issuer-select")
    city = page.locator("#settings-form [name=city]")
    city.fill("Kiel")
    expect(page.locator("#master-change-pending")).to_be_visible()
    page.route("**/settings/autosave*", lambda route: route.fulfill(status=503), times=1)
    issuer.select_option(other)
    expect(page.locator("#toast")).to_have_attribute("role", "alert")
    expect(issuer).to_be_enabled()
    expect(issuer).to_have_value("default")
    expect(city).to_have_value("Kiel")
    assert app.load_seller()["city"] == SELLER["city"]

    issuer.select_option(other)
    expect(page.locator("#change-rows td")).to_have_text([SELLER["city"], "Kiel"])
    with page.expect_navigation():
        page.locator("#change-confirm-button").click()
    expect(issuer).to_have_value(other)
    expect(city).to_have_value("")
    assert app.load_seller()["city"] == "Kiel"


def test_late_name_collision_does_not_invalidate_corrected_rename(saved_clients):
    from playwright.sync_api import expect

    page, (first, second), choose = saved_clients
    name = page.locator("[name=buyer_name]")
    contact = page.locator("[name=buyer_contact]")
    held = []
    page.route("**/customers/autosave*", lambda route: held.append(route), times=1)
    with page.expect_request("**/customers/autosave*"):
        name.fill(second["name"])
    name.fill("Studio Gamma")
    contact.focus()
    with page.expect_response("**/customers/autosave*") as collision:
        held.pop().continue_()
    assert collision.value.status == 409
    # The next autosave has now processed the corrected name.
    expect(page.locator("#customer-change-pending")).to_be_visible()
    expect(name).not_to_have_attribute("aria-invalid", "true")
    expect(contact).to_be_focused()
    expect(page.locator("[name=_customer_identity]")).to_have_value(first["name"])
    page.locator("#cust-save-btn").click()
    page.locator("#change-confirm-button").click()
    expect(page.locator("[name=_customer_identity]")).to_have_value("Studio Gamma")
    renamed = dict(first, name="Studio Gamma")
    assert app.load_customers() == [renamed, second]
    page.reload()
    choose(renamed)
    expect(contact).to_have_value(first["contact"])


def test_customer_changed_during_confirmation_requires_new_review(client, saved_clients):
    from playwright.sync_api import expect

    page, (first, second), choose = saved_clients
    contact = page.locator("[name=buyer_contact]")
    contact.fill("Local contact")
    expect(page.locator("#customer-change-pending")).to_be_visible()
    save = page.locator("#cust-save-btn")
    save.click()
    cells = page.locator("#change-rows td")
    expect(cells).to_have_text([first["contact"], "Local contact"])

    # Another editor commits a change while the original review is open.
    updated = dict(first, contact="Other contact")
    fields = {"buyer_" + key: value for key, value in updated.items()}
    assert confirmed_post(client, "/customers/autosave", data=fields).status_code == 200
    page.locator("#change-confirm-button").click()
    expect(cells).to_have_text([updated["contact"], "Local contact"])
    page.locator("#change-confirmation [value=cancel]").click()
    expect(save).to_be_enabled()
    expect(contact).to_have_value("Local contact")
    expect(page.locator("[name=description]")).to_have_value("Design")
    assert app.load_customers() == [updated, second]
    page.reload()
    choose(updated)
    expect(contact).to_have_value(updated["contact"])


def test_incomplete_editor_load_blocks_untracked_changes_until_reload(live_page, monkeypatch):
    from playwright.sync_api import expect

    page, base = live_page
    alert = page.locator("#editor-load-error")
    controls = page.locator("#master-data[inert], #invoice-form[inert], #generate-btn[inert]")
    # WebKit can request the script more than once. Fail every attempt
    # for the first page, then restore the real handler before reload.
    with monkeypatch.context() as patch:
        requested, release = hold_editor_script(page, patch, missing=True)
        try:
            page.goto(base + "/", wait_until="commit")
            expect(controls).to_have_count(3)
            assert requested.wait(5)
            expect(alert).to_be_hidden()
        finally:
            release.set()
        expect(alert).to_be_visible()
        expect(controls).to_have_count(3)
    page.reload()
    expect(alert).to_be_hidden()
    expect(controls).to_have_count(0)
    assert page.evaluate("typeof window.EditorAutosave.create") == "function"


def test_master_form_remains_usable_without_javascript(browser, live_page):
    from playwright.sync_api import expect

    _, base = live_page
    page = browser.new_page(java_script_enabled=False)
    try:
        page.goto(base + "/?edit_issuer=1")
        expect(page.locator("#master-data")).not_to_have_attribute("inert", "")
        name = page.locator("#settings-form [name=name]")
        name.fill("Studio Nord")
        expect(name).to_have_value("Studio Nord")
        expect(page.locator("#editor-load-error")).to_be_hidden()
    finally:
        page.close()
