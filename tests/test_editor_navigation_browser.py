"""Protect edits while the editor prepares to replace an invoice."""

import pytest
from helpers import export_invoice
from test_browser_workflows import browser as browser
from test_browser_workflows import fill_invoice, open_editor
from test_browser_workflows import live_page as live_page
from test_issuer_profiles import FORM, SELLER, add_issuer
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app


def test_new_edits_during_issuer_switch_require_confirmation(client, live_page):
    from playwright.sync_api import expect

    other, _ = add_issuer(client)
    page = open_editor(live_page, "/?issuer=default")
    issuer = page.locator("#issuer-select")
    description = page.locator("[name=description]")
    held = []
    page.route("**/settings/autosave*", lambda route: held.append(route), times=1)
    # The invoice was clean when switching started. There was no discard prompt.
    with page.expect_request("**/settings/autosave*"):
        issuer.select_option(other)
    expect(issuer).to_be_disabled()
    description.fill("First edit")
    held.pop().continue_()
    expect(page.locator("#toast")).to_have_text(app.translate("de")["navigation_draft_changed"])
    expect(issuer).to_be_enabled()
    expect(issuer).to_have_value("default")
    expect(description).to_have_value("First edit")

    issuer.select_option(other)
    with page.expect_navigation():
        page.locator("#issuer-switch-dialog [value=switch]").click()
    expect(issuer).to_have_value(other)
    expect(description).to_have_value("")


def test_reference_load_cannot_discard_edits_after_confirmation(client, live_page, fast_generation):
    from playwright.sync_api import expect

    assert export_invoice(client, data=FORM).status_code == 200
    page, base = live_page
    page.context.add_cookies([{"name": "lang", "value": "en", "url": base}])
    page = open_editor(live_page)
    description = page.locator("[name=description]")
    description.fill("Initial draft")
    page.locator("#doc_type").select_option("384")
    reference = page.locator("[name=ref_number]")
    option = page.locator(".combo-menu:visible .combo-opt-desc").filter(has_text=FORM["number"])
    confirm = page.locator("#reference-load-dialog [value=load]")
    reference.click()
    option.click()
    held = []
    page.route("**/settings/autosave*", lambda route: held.append(route), times=1)
    with page.expect_request("**/settings/autosave*"):
        confirm.click()
    description.fill("Written after confirmation")
    held.pop().continue_()
    expect(page.locator("#toast")).to_have_text(app.translate("en")["navigation_draft_changed"])
    expect(description).to_have_value("Written after confirmation")
    expect(reference).to_be_editable()

    reference.click()
    option.click()
    with page.expect_navigation():
        confirm.click()
    expect(reference).not_to_be_editable()
    expect(reference).to_have_value(FORM["number"])
    expect(description).to_have_value(FORM["description"])


def test_issuer_switch_is_ignored_during_explicit_customer_save(client, live_page):
    from playwright.sync_api import expect

    other, _ = add_issuer(client)
    page = open_editor(live_page, "/?issuer=default")
    fill_invoice(page)
    save = page.locator("#cust-save-btn")
    held = []
    page.route("**/customers/save*", lambda route: held.append(route), times=1)
    with page.expect_request("**/customers/save*"):
        save.click()
    issuer = page.locator("#issuer-select")
    issuer.select_option(other)
    expect(issuer).to_have_value("default")
    expect(issuer).to_be_enabled()
    expect(page.locator("#issuer-switch-dialog")).to_be_hidden()
    with page.expect_response("**/customers/save*") as saved:
        held.pop().continue_()
    assert saved.value.ok
    expect(page.locator("[name=_customer_identity]")).to_have_value(FORM["buyer_name"])
    assert [customer["name"] for customer in app.load_customers()] == [FORM["buyer_name"]]
    issuer.select_option(other)
    expect(page.locator("#issuer-switch-dialog")).to_be_visible()


@pytest.mark.parametrize("edit", ["invoice", "seller"])
def test_archive_revision_preserves_edits_during_the_final_request(client, live_page, fast_generation, edit):
    from playwright.sync_api import expect

    assert export_invoice(client, data=FORM).status_code == 200
    page = open_editor(live_page)
    settings = page.locator("#settings-toggle")
    settings.click()
    page.locator(".row-menu summary").click()
    page.locator(".archive-revise-form button").click()
    page.locator("#change-acknowledged").check()
    # The save queues are already empty. Hold only the confirmed revision POST.
    held = []
    page.route("**/archive/revise*", lambda route: held.append(route), times=1)
    with page.expect_request("**/archive/revise*"):
        page.locator("#change-confirm-button").click()
    settings.click()
    description = page.locator("[name=description]")
    if edit == "seller":
        page.locator("#master-data > summary").click()
        field, value = page.locator("#settings-form [name=city]"), "Kiel"
    else:
        field, value = description, "Edited while preparing the revision"
    field.fill(value)
    with page.expect_response("**/archive/revise*") as response:
        held.pop().continue_()
    assert response.value.ok
    expect(page.locator("#toast")).to_have_text(app.translate("de")["navigation_draft_changed"])
    expect(field).to_have_value(value)
    expect(page.locator("#invoice-number")).to_be_editable()

    settings.click()
    page.locator(".row-menu summary").click()
    page.locator(".archive-revise-form button").click()
    if edit == "seller":
        expect(page.locator("#change-rows td")).to_have_text([SELLER["city"], value])
        page.locator("#change-confirm-button").click()
    else:
        page.locator("#archive-load-dialog [value=load]").click()
    page.locator("#change-confirmation[open] #change-acknowledged").check()
    with page.expect_navigation():
        page.locator("#change-confirm-button").click()
    expect(page.locator("#invoice-number")).not_to_be_editable()
    expect(page.locator("#invoice-number")).to_have_value(FORM["number"])
    expect(description).to_have_value(FORM["description"])
    if edit == "seller":
        assert app.load_seller()["city"] == value


def test_stopped_issuer_navigation_keeps_the_loaded_profile(client, live_page):
    from urllib.parse import parse_qs, urlsplit

    from playwright.sync_api import expect

    other, _ = add_issuer(client)
    page = open_editor(live_page, "/?issuer=default")
    issuer = page.locator("#issuer-select")

    def switching(url):
        return parse_qs(urlsplit(url).query).get("issuer") == [other] and urlsplit(url).path == "/"

    page.route(switching, lambda route: route.fulfill(status=204), times=1)
    with page.expect_response(lambda response: switching(response.url)) as first:
        issuer.select_option(other)
    assert first.value.status == 204
    expect(issuer).to_have_value("default", timeout=2500)
    expect(issuer).to_be_enabled()
    expect(page.locator("#invoice-form [name=issuer]")).to_have_value("default")
    with page.expect_navigation():
        issuer.select_option(other)
    expect(issuer).to_have_value(other)
    expect(page.locator("#invoice-form [name=issuer]")).to_have_value(other)


def test_closing_profile_dialog_cancels_creation_even_if_reopened(client, live_page):
    from playwright.sync_api import expect

    other, _ = add_issuer(client)
    page = open_editor(live_page, "/?issuer=default&edit_issuer=1")
    issuer = page.locator("#issuer-select")
    create = page.locator("#issuer-add-button")
    dialog = page.locator("#issuer-create-dialog")
    name = dialog.locator("[name=profile_label]")
    create.click()
    name.fill("Studio Nord")
    held = []
    page.route("**/settings/autosave*", lambda route: held.append(route), times=1)
    with page.expect_request("**/settings/autosave*"):
        dialog.locator("#issuer-create-form [type=submit]").click()
    expect(issuer).to_be_disabled()
    dialog.locator("#issuer-create-cancel").click()
    create.click()
    held.pop().continue_()
    expect(issuer).to_be_enabled()
    expect(dialog).to_be_visible()
    expect(name).to_have_value("Studio Nord")
    dialog.locator("#issuer-create-cancel").click()
    page.reload()
    expect(issuer.locator("option")).to_have_count(2)
    expect(issuer).to_have_value("default")
    expect(issuer.locator(f'option[value="{other}"]')).to_have_count(1)
