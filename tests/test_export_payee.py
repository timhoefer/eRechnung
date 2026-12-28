"""Export must recheck the selected account's payee after saving master data."""
import json

import pytest
from test_browser_workflows import browser as browser
from test_browser_workflows import fill_invoice, open_editor, submit_invoice
from test_browser_workflows import live_page as live_page
from test_export_consistency import exported_files
from test_invoice_revisions import SOURCE
from test_issuer_profiles import SELLER
from test_issuer_profiles import client as client

import app as m


@pytest.mark.parametrize("seller,needs_retry", [
    pytest.param(dict(SELLER, account_name=""), True, id="default-fallback"),
    pytest.param(dict(SELLER, accounts=[dict(kind="iban", iban="DE89370400440532013000", bic="",
                                             bank_name="Second Bank", account_name="")]), True, id="selected-fallback"),
    pytest.param(SELLER, False, id="explicit-holder"),
    pytest.param(dict(SELLER, iban="", account_name=""), False, id="no-account"),
])
def test_renaming_issuer_during_export_only_requires_retry_if_payee_changes(
        live_page, seller, needs_retry):
    from playwright.sync_api import expect

    m.save_seller(seller)
    page = open_editor(live_page)
    fill_invoice(page)
    if seller.get("accounts"):
        page.locator("#bank-select-wrap .unitsel-btn").click()
        page.locator(".combo-menu:visible .combo-opt").get_by_text("Second Bank", exact=False).click()
    page.locator("#master-data > summary").click()
    bank = page.locator("#bank-account-select")
    key = bank.input_value()
    held = []
    page.route("**/settings/autosave*", lambda route: held.append(route), times=1)
    with page.expect_request("**/settings/autosave*"):
        page.locator("#generate-btn").click()
    new_name = "Another Fictional Company"
    page.locator("#settings-form [name=name]").fill(new_name)
    assert bank.input_value() == key
    held.pop().continue_()
    confirm = page.locator("#change-confirm-button")
    if needs_retry:
        confirm.click()
        expect(page.locator("#toast")).to_have_text(m.translate("de")["export_draft_changed"])
        expect(page.locator("#generate-btn")).to_be_enabled()
        assert not list(m.OUTPUT_DIR.glob("*.json"))
        assert not list(m.OUTPUT_DIR.glob("*.pdf"))
        assert submit_invoice(page) == 200
    else:
        with page.expect_navigation() as response:
            confirm.click()
        assert response.value.status == 200
    archived = json.loads((m.OUTPUT_DIR / SOURCE).with_suffix(".json").read_bytes())
    assert archived["seller"]["name"] == new_name
    assert archived["invoice"]["bank_account"] == key
    pdf, _ = exported_files("en16931")
    if needs_retry:
        assert f"Payable to {new_name}" in pdf
    elif seller["iban"]:
        assert f"Payable to {seller['account_name']}" in pdf
    else:
        assert "Payable to" not in pdf
