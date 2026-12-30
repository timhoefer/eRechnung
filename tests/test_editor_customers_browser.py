"""Customer edits made while explicit requests are being processed."""

import pytest
from test_browser_workflows import browser as browser
from test_browser_workflows import live_page as live_page
from test_browser_workflows import submit_invoice
from test_editor_state_browser import saved_clients as saved_clients
from test_issuer_profiles import client as client

import app


def hold_confirmed_request(page, button, url):
    from playwright.sync_api import expect

    button.click()
    confirm = page.locator("#change-confirm-button")
    expect(confirm).to_be_visible()
    # Only delay the confirmed POST. The initial request still goes to Flask.
    held = []
    page.route(url, lambda route: held.append(route), times=1)
    with page.expect_request(url):
        confirm.click()
    return held


@pytest.mark.parametrize("edit", ["none", "contact", "name", "due", "tax"])
def test_deletion_detaches_customer_without_erasing_later_edits(saved_clients, edit):
    from playwright.sync_api import expect

    page, (first, second), _ = saved_clients
    identity = page.locator("[name=_customer_identity]")
    name = page.locator("[name=buyer_name]")
    contact = page.locator("[name=buyer_contact]")
    term = page.locator("[name=buyer_payment_term_days]")
    due = page.locator("[name=due_date]")
    original_due = due.input_value()
    delete = page.locator("#cust-delete-btn")
    held = hold_confirmed_request(page, delete, "**/customers/delete*")
    expect(delete).to_be_disabled()
    if edit == "contact":
        contact.fill("New contact")
        term.fill("37")
        assert due.input_value() != original_due
    if edit == "name":
        name.fill("New studio")
    if edit == "tax":
        page.locator("#tax_treatment").select_option("de_7")
    if edit == "due":
        due.fill("2032-04-15")
    page.locator("[name=description]").fill("Updated design")
    expected_due = due.input_value()
    with page.expect_response("**/customers/delete*") as deleted:
        held.pop().continue_()
    assert deleted.value.ok
    expect(identity).to_have_value("")
    expect(page.locator("#cust-new-btn")).to_be_enabled()
    expect(delete).to_be_disabled()
    expect(page.locator("[name=description]")).to_have_value("Updated design")
    expect(due).to_have_value(expected_due)
    assert app.load_customers() == [second]
    if edit == "tax":
        expect(page.locator("#tax_treatment")).to_have_value("de_7")
    if edit in {"none", "due", "tax"}:
        expect(name).to_have_value("")
        expect(contact).to_have_value("")
        expect(term).to_have_value("14")
        expect(page.locator("#cust-save-btn")).to_be_disabled()
    elif edit == "contact":
        expect(contact).to_have_value("New contact")
        expect(term).to_have_value("37")
        expect(name).to_have_value("")
        expect(page.locator("#cust-save-btn")).to_be_disabled()
        assert name.evaluate("el => el.validity.valueMissing")
        page.locator("#generate-btn").click()
        expect(name).to_be_focused()
        assert app.load_customers() == [second]
        name.fill("New studio")
        assert submit_invoice(page) == 200
        assert {c["name"]: c["contact"] for c in app.load_customers()} == {
            second["name"]: second["contact"], "New studio": "New contact",
        }
    else:
        expect(name).to_have_value("New studio")
        expect(contact).to_have_value(first["contact"])
        expect(term).to_have_value("14")
        expect(page.locator("#cust-save-btn")).to_be_enabled()


def test_explicit_customer_save_uses_confirmed_values_and_leaves_new_edits_pending(saved_clients):
    from playwright.sync_api import expect

    page, (first, second), _ = saved_clients
    contact = page.locator("[name=buyer_contact]")
    save = page.locator("#cust-save-btn")
    contact.fill("Confirmed contact")
    held = hold_confirmed_request(page, save, "**/customers/save*")
    expect(page.locator("#cust-new-btn")).to_be_disabled()
    expect(page.locator("#cust-delete-btn")).to_be_disabled()
    expect(save).to_be_disabled()
    contact.fill("Next edit")
    held.pop().continue_()
    expect(save).to_be_enabled()
    expect(contact).to_have_value("Next edit")
    expect(page.locator("[name=_customer_identity]")).to_have_value(first["name"])
    assert app.load_customers() == [dict(first, contact="Confirmed contact"), second]
    save.click()
    expect(page.locator("#change-rows td")).to_have_text(["Confirmed contact", "Next edit"])
    page.locator("#change-confirm-button").click()
    expect(page.locator("#cust-new-btn")).to_be_enabled()
    expect(save).to_be_disabled()
    assert app.load_customers() == [dict(first, contact="Next edit"), second]


def test_customer_save_failure_keeps_the_selected_customer_for_retry(saved_clients):
    from playwright.sync_api import expect

    page, (first, second), _ = saved_clients
    contact = page.locator("[name=buyer_contact]")
    contact.fill("Edited contact")
    save = page.locator("#cust-save-btn")
    page.route("**/customers/save*", lambda route: route.fulfill(status=503), times=1)
    save.click()
    expect(page.locator("#toast")).to_have_attribute("role", "alert")
    expect(save).to_be_enabled()
    expect(page.locator("#cust-delete-btn")).to_be_enabled()
    expect(page.locator("[name=_customer_identity]")).to_have_value(first["name"])
    expect(page.locator("[name=description]")).to_have_value("Design")
    expect(contact).to_have_value("Edited contact")
    assert app.load_customers() == [first, second]

    save.click()
    expect(page.locator("#change-rows td")).to_have_text([first["contact"], "Edited contact"])
    page.locator("#change-confirm-button").click()
    expect(page.locator("#cust-new-btn")).to_be_enabled()
    expect(save).to_be_disabled()
    assert app.load_customers() == [dict(first, contact="Edited contact"), second]
