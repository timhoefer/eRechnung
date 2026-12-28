"""Export must recheck the selected payment details after saving master data."""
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


def export_while_editing(page, field, value, *, needs_retry):
    """Edit issuer details during a pending export without changing the account key."""
    from playwright.sync_api import expect

    page.locator("#master-data > summary").click()
    bank = page.locator("#bank-account-select")
    key = bank.input_value()
    held = []
    page.route("**/settings/autosave*", lambda route: held.append(route), times=1)
    with page.expect_request("**/settings/autosave*"):
        page.locator("#generate-btn").click()
    page.locator(f"#settings-form [name={field}]").fill(value)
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
    assert archived["invoice"]["bank_account"] == key
    return archived


@pytest.mark.parametrize("seller,needs_retry", [
    pytest.param(dict(SELLER, account_name=""), True, id="default-fallback"),
    pytest.param(dict(SELLER, accounts=[dict(kind="iban", iban="DE89370400440532013000", bic="",
                                             bank_name="Second Bank", account_name="")]), True, id="selected-fallback"),
    pytest.param(SELLER, False, id="explicit-holder"),
    pytest.param(dict(SELLER, iban="", account_name=""), False, id="no-account"),
])
def test_renaming_issuer_during_export_only_requires_retry_if_payee_changes(
        live_page, seller, needs_retry):
    m.save_seller(seller)
    page = open_editor(live_page)
    fill_invoice(page)
    if seller.get("accounts"):
        page.locator("#bank-select-wrap .unitsel-btn").click()
        page.locator(".combo-menu:visible .combo-opt").get_by_text("Second Bank", exact=False).click()
    new_name = "Another Fictional Company"
    archived = export_while_editing(page, "name", new_name, needs_retry=needs_retry)
    assert archived["seller"]["name"] == new_name
    pdf, _ = exported_files("en16931")
    if needs_retry:
        assert f"Payable to {new_name}" in pdf
    elif seller["iban"]:
        assert f"Payable to {seller['account_name']}" in pdf
    else:
        assert "Payable to" not in pdf


@pytest.mark.parametrize("account,field,value", [
    ("primary", "account_number", "abC123x"),
    ("selected", "account_number", "ABC 123X"),
    ("primary", "routing", "123 456789"),
    ("selected", "swift", "CHASUS33"),
    ("unselected", "account_number", "ABC 123X"),
])
def test_export_compares_exact_values_only_for_selected_account(live_page, account, field, value):
    details = dict(account_number="ABC123X", routing="123456789", swift="chasus33", bank_name="Intl Bank")
    if account == "primary":
        m.save_seller(dict(SELLER, iban="", bic="", bank_kind="intl", **details))
    else:
        m.save_seller(dict(SELLER, accounts=[dict(kind="intl", account_name="", **details)]))
    page = open_editor(live_page)
    fill_invoice(page)
    if account == "selected":
        page.locator("#bank-select-wrap .unitsel-btn").click()
        page.locator(".combo-menu:visible .combo-opt").get_by_text("Intl Bank", exact=False).click()
    name = field if account == "primary" else "acct_" + field
    archived = export_while_editing(page, name, value, needs_retry=account != "unselected")
    pdf, xml = exported_files("en16931")
    if account == "unselected":
        assert value not in pdf
        assert xml.xpath('//*[local-name()="IBANID"]/text()') == [SELLER["iban"]]
    else:
        seller = archived["seller"]
        assert (seller if account == "primary" else seller["accounts"][0])[field] == value
        assert value in pdf
        if field == "account_number":
            assert xml.xpath('//*[local-name()="ProprietaryID"]/text()') == [value]
        if field == "swift":
            assert xml.xpath('//*[local-name()="BICID"]/text()') == [value]
