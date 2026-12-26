"""Form and designer regressions across customer, language and issuer changes."""

from datetime import date, timedelta

import pytest
from helpers import confirmed_post, export_invoice
from lxml import html
from test_browser_workflows import browser as browser
from test_browser_workflows import live_page as live_page
from test_browser_workflows import open_editor, submit_invoice
from test_invoice_revisions import SOURCE, begin, save
from test_issuer_profiles import FORM, YEAR, add_issuer
from test_issuer_profiles import client as client

import app


@pytest.mark.parametrize("first_submit", [False, True])
def test_language_switch_preserves_correction_conflict(live_page, client, first_submit):
    assert export_invoice(client, data=FORM).status_code == 200
    page = open_editor(live_page, f"/?issuer=default&correction_source={SOURCE}&doc_type=384")
    assert save(client, begin(client), issue_date=f"{YEAR}-10-07", unit_price="999").status_code == 200
    page.locator('[name="number"]').fill(f"{YEAR}-012")
    if first_submit:
        assert submit_invoice(page) == 409
        assert not page.locator('[name="correction_revision"]').is_checked()
    with page.expect_navigation():
        page.locator(".langswitch a").filter(has_text="EN").click()
    assert page.locator('[name="unit_price"]').input_value() == "100"
    acknowledgement = page.locator('[name="correction_revision"]')
    assert acknowledgement.is_visible() and not acknowledgement.is_checked()
    assert acknowledgement.evaluate("el => el.required && !el.validity.valid")
    acknowledgement.check()
    assert submit_invoice(page) == 200


def test_items_cannot_switch_customers_on_name_collision(live_page):
    from playwright.sync_api import expect

    customers = [dict(name="Alpha", address_line="Old"), dict(name="Beta", address_line="Current")]
    app._write_json(app.CUSTOMERS_FILE, customers)
    page = open_editor(live_page)
    page.evaluate("chooseCust(0)")
    name = page.locator('[name="buyer_name"]')
    name.fill("Beta")
    page.locator('[name="description"]').fill("Alpha service")
    page.locator('[name="unit_price"]').fill("10")
    with page.expect_response("**/customers/items/save*") as request:
        page.locator("#save-items").click()
    assert request.value.status == 409
    expect(name).to_have_attribute("aria-invalid", "true")
    assert page.locator('[name="_customer_identity"]').input_value() == "Alpha"
    assert app.load_customers() == customers
    page.evaluate("chooseCust(1)")
    assert page.locator('[name="buyer_address_line"]').input_value() == "Current"


@pytest.mark.parametrize("delete", [False, True])
def test_clearing_buyer_preserves_correction_deadline(client, live_page, delete):
    due = (date.today() + timedelta(days=40)).isoformat()
    data = dict(FORM, issue_date=date.today().isoformat(), due_date=due)
    assert export_invoice(client, data=data).status_code == 200
    page = open_editor(live_page, f"/?issuer=default&correction_source={SOURCE}&doc_type=384")
    assert page.locator('[name="due_date"]').input_value() == due
    if delete:
        page.locator("#cust-delete-btn").click()
        page.locator("#change-confirm-button").click()
    else:
        page.locator("#cust-new-btn").click()
        page.wait_for_function("""() => document.querySelector('#customer-switch-dialog').open
            || !document.querySelector('[name="buyer_name"]').value""")
        if page.locator("#customer-switch-dialog").is_visible():
            page.locator("#customer-switch-dialog [value=discard]").click()
    page.wait_for_function("""() => !document.querySelector('[name="buyer_name"]').value""")
    assert page.locator('[name="due_date"]').input_value() == due


def test_delete_buyer_refreshes_tax_sum(live_page):
    app._write_json(app.CUSTOMERS_FILE, [dict(name="Example", country="US")])
    page = open_editor(live_page)
    page.evaluate("chooseCust(0)")
    page.locator('[name="description"]').fill("Design")
    page.locator('[name="unit_price"]').fill("100")
    assert page.locator("#tax_treatment").input_value() == "non_eu"
    page.locator("#cust-delete-btn").click()
    page.locator("#change-confirm-button").click()
    page.wait_for_function("() => document.querySelector('#tax_treatment').value === 'de_19'")
    assert page.locator("#t-grand").inner_text() == "119,00"


@pytest.mark.parametrize(("description", "quantity", "price", "expected"), [
    ("Design", "", "100", "0,00"),
    ("   ", "1", "100", "0,00"),
    ("Design", "9999999", "9999999.99", "118.999.987.981.000,01"),
])
def test_form_and_preview_agree(client, live_page, description, quantity, price, expected):
    page = open_editor(live_page)
    page.locator('[name="description"]').fill(description)
    page.locator('[name="quantity"]').fill(quantity)
    page.locator('[name="unit_price"]').fill(price)
    assert page.locator("#t-grand").inner_text() == expected
    data = dict(FORM, language="de", description=description, quantity=quantity, unit_price=price)
    response = confirmed_post(client, "/preview-html", data=data)
    assert response.status_code == 200
    assert html.fromstring(response.data).xpath('//div[@class="grand"]/span[@class="amt"]/text()') == ["EUR " + expected]
    if not quantity or not description.strip():
        assert page.locator(".line-sum").inner_text() == "—"
        assert page.locator("#totals-provisional").is_visible()
        assert export_invoice(client, data=data).status_code == 422
    else:
        assert page.locator("#totals-provisional").is_hidden()
        with page.expect_navigation():
            page.locator(".langswitch a").filter(has_text="EN").click()
        assert page.locator("#t-grand").inner_text() == "118,999,987,981,000.01"


def test_failed_designer_issuer_switch_clears_previous_pdf(live_page, client):
    from playwright.sync_api import expect

    identity, _ = add_issuer(client)
    page = open_editor(live_page)
    page.locator("#design-open").click()
    expect(page.locator("#design-save")).to_be_enabled()
    page.locator("#design-pdf").click()
    pdf = page.locator("#design-pdf-frame")
    expect(pdf).to_be_visible()
    page.route("**/designs?*", lambda route: route.fulfill(status=503, json={}))
    page.locator("#design-issuer").select_option(identity)
    expect(page.locator("#design-reload")).to_be_visible()
    expect(pdf).to_be_hidden()
    assert pdf.get_attribute("src") is None
    assert page.locator("#design-frame").get_attribute("srcdoc") is None
    expect(page.locator(".design-controls")).to_be_hidden()
    expect(page.locator("#design-save")).to_be_disabled()
    page.unroute("**/designs?*")
    page.locator("#design-reload").click()
    expect(page.locator("#design-save")).to_be_enabled()
    expect(page.locator(".design-controls")).to_be_visible()
