"""Keep the latest editor values when several draft restoration paths overlap."""
import json

from helpers import export_invoice
from test_browser_workflows import browser as browser
from test_browser_workflows import choose_currency, inject_currency, open_editor, submit_invoice
from test_browser_workflows import live_page as live_page
from test_invoice_item_recovery_browser import switch_language
from test_invoice_revisions import SOURCE
from test_issuer_profiles import FORM, YEAR
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app
import invoice_revisions


def test_template_keeps_state_and_manual_deadline_through_language_switch_and_retry(client, live_page, fast_generation):
    fields = dict(FORM, buyer_country="US", buyer_state="CA", buyer_city="Example City",
                  buyer_postcode="90001", buyer_payment_term_days="0", tax_treatment="non_eu_g")
    assert export_invoice(client, data=fields).status_code == 200
    page = open_editor(live_page, f"/?from={SOURCE}")
    due = page.locator("[name=due_date]")
    assert page.locator("#buyer_state").input_value() == "CA"
    assert due.input_value() == page.locator("[name=issue_date]").input_value()

    # Only the initial template load may derive the deadline from the saved term.
    page.locator("[name=issue_date]").fill(f"{YEAR}-11-04")
    deadline = f"{YEAR}-11-09"
    due.fill(deadline)
    page.locator("#invoice-form [name=language]").select_option("de")
    switch_language(page)
    assert due.input_value() == deadline
    assert page.locator("#buyer_state").input_value() == "CA"
    inject_currency(page, "1X2")
    assert submit_invoice(page) == 422
    assert due.input_value() == deadline
    assert page.locator("#buyer_state").input_value() == "CA"
    choose_currency(page, "USD", confirm=True)
    assert submit_invoice(page) == 200
    source = (app.OUTPUT_DIR / SOURCE).with_suffix(".json")
    copy, = set(app.OUTPUT_DIR.glob("*.json")) - {source}
    saved = json.loads(copy.read_bytes())
    assert saved["buyer"]["state"] == "CA"
    assert saved["invoice"]["language"] == "de"
    assert saved["invoice"]["due_date"] == deadline


def test_cancelled_customer_rename_returns_to_the_same_correction_draft(client, live_page, fast_generation):
    assert export_invoice(client, data=FORM).status_code == 200
    page = open_editor(live_page, f"/?correction_source={SOURCE}&doc_type=384")
    due = page.locator("[name=due_date]")
    deadline = f"{YEAR}-11-12"
    due.fill(deadline)
    kind = page.locator("#doc_type")
    kind.select_option("381")
    page.locator("[name=buyer_name]").fill("Renamed Example")
    assert submit_invoice(page) == 428
    with page.expect_navigation():
        page.locator("[form=change-cancel-form]").click()

    assert kind.input_value() == "381" and due.is_disabled()
    switch_language(page)
    assert page.locator("[name=buyer_name]").input_value() == "Renamed Example"
    assert page.locator("[name=_customer_identity]").input_value() == FORM["buyer_name"]
    assert page.locator("[name=ref_number]").input_value() == FORM["number"]
    assert not page.locator("[name=ref_date]").is_editable()
    kind.select_option("384")
    assert due.is_visible() and due.input_value() == deadline
    assert [customer["name"] for customer in app.load_customers()] == [FORM["buyer_name"]]
    assert list(app.OUTPUT_DIR.glob("*.pdf")) == [app.OUTPUT_DIR / SOURCE]


def test_revision_retry_does_not_restore_removed_archive_extras(client, live_page, fast_generation):
    fields = dict(FORM, order_reference="PO-OLD", discount="10", discount_type="abs",
                  discount_reason="Bundle", prepaid="15", prepaid_ref="Advance")
    assert export_invoice(client, data=fields).status_code == 200
    page = open_editor(live_page)
    page.locator("#settings-toggle").click()
    page.locator(".row-menu summary").click()
    page.locator(".archive-revise-form button").click()
    page.locator("#change-acknowledged").check()
    with page.expect_navigation():
        page.locator("#change-confirm-button").click()

    page.locator("#del-order-reference").click()
    page.locator("#del-discount").click()
    page.locator("[name=prepaid_ref]").fill("Revised advance")
    price = page.locator("[name=unit_price]")
    price.fill("invalid")
    assert submit_invoice(page) == 422
    switch_language(page)
    assert price.input_value() == "invalid"
    assert page.locator("#order-reference-row").is_hidden()
    assert page.locator("#discount-row").is_hidden()
    assert page.locator("[name=prepaid_ref]").input_value() == "Revised advance"
    assert not page.locator("#invoice-number").is_editable()
    price.fill("120")
    assert submit_invoice(page) == 200
    assert len(invoice_revisions.versions(app.OUTPUT_DIR, SOURCE)) == 1
    saved = json.loads((app.OUTPUT_DIR / SOURCE).with_suffix(".json").read_bytes())
    invoice = saved["invoice"]
    assert invoice["order_reference"] is None
    assert invoice["discount"] == "0" and invoice["discount_reason"] is None
    assert invoice["prepaid"] == "15" and invoice["prepaid_ref"] == "Revised advance"


def test_foreign_draft_cannot_override_archive_or_request_design_review(client, live_page, fast_generation):
    assert export_invoice(client, data=FORM).status_code == 200
    page = open_editor(live_page)
    # Legacy handoffs have no navigation fragment. Check the stored issuer
    # before modifying the editor or resolving any conflict notifications.
    page.evaluate("""() => {
        sessionStorage.setItem(window.EditorDrafts.key(), JSON.stringify({
            issuer: ['another-issuer'], buyer_name: ['Other client'], _review_design: ['1']
        }));
    }""")
    page.goto(f"{live_page[1]}/?from={SOURCE}")
    assert page.locator("#invoice-form [name=buyer_name]").input_value() == FORM["buyer_name"]
    assert page.locator("#invoice-form [name=description]").input_value() == FORM["description"]
    assert page.locator("#export-design-conflict").is_hidden()
    assert not page.evaluate("sessionStorage.getItem(window.EditorDrafts.key())")
