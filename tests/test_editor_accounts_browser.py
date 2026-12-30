"""Keep the selected payment account stable through editing and navigation."""

import json

import pytest
from test_account_and_recovery import BANKS
from test_browser_workflows import browser as browser
from test_browser_workflows import fill_invoice, open_editor, submit_invoice
from test_browser_workflows import live_page as live_page
from test_export_consistency import exported_files
from test_issuer_profiles import SELLER
from test_issuer_profiles import client as client

import app
from invoice_core import account_key, seller_accounts

SECOND = dict(kind="iban", iban="DE89370400440532013000", bic="COBADEFFXXX",
              bank_name="Second Bank", account_name="Design Studio")


def choose_bank(page, label):
    page.locator("#bank-select-wrap .unitsel-btn").click()
    page.locator(".combo-menu:visible .combo-opt").filter(has_text=label).click()


def test_shared_bank_label_keeps_the_selected_routing_through_language_switch_and_export(live_page):
    from playwright.sync_api import expect

    seller = dict(BANKS, bank_name="Béta Bank")
    app.save_seller(seller)
    first, second = seller_accounts(seller)
    page = open_editor(live_page)
    fill_invoice(page)
    choose_bank(page, second["routing"])
    with page.expect_navigation():
        page.locator(".langswitch a").filter(has_text="EN").click()

    expect(page.locator("#bank-account-select")).to_have_value(account_key(second))
    expect(page.locator("#bank-select-wrap .unitsel-label")).to_contain_text(second["routing"])
    preview = page.frame_locator("#preview-frame").locator("body")
    expect(preview).to_contain_text(second["routing"])
    expect(preview).not_to_contain_text(first["routing"])

    assert submit_invoice(page) == 200
    pdf, xml = exported_files("en16931")
    assert second["routing"] in pdf and first["routing"] not in pdf
    assert xml.xpath('//*[local-name()="BICID"]/text()') == [second["swift"]]


def test_editing_selected_extra_account_follows_that_row_only(live_page):
    from playwright.sync_api import expect

    seller = dict(SELLER, accounts=[SECOND])
    app.save_seller(seller)
    page = open_editor(live_page, "/?edit_issuer=1")
    choose_bank(page, SECOND["bank_name"])
    select = page.locator("#bank-account-select")
    page.locator("#settings-form [name=bank_name]").fill("Primary edited")
    expect(select).to_have_value(account_key(seller_accounts(seller)[1]))
    page.locator("[name=acct_bank_name]").fill("Studio West")
    edited = dict(seller_accounts(seller)[1], bank_name="Studio West")
    expect(select).to_have_value(account_key(edited))
    expect(page.locator("#bank-select-wrap .unitsel-label")).to_contain_text("Studio West")
    page.locator("#settings-form button[type=submit]").click()
    page.locator("#change-confirm-button").click()
    expect(page.frame_locator("#preview-frame").locator("body")).to_contain_text("Studio West")


def test_removing_selected_extra_account_requires_confirming_the_remaining_account(live_page):
    from playwright.sync_api import expect

    seller = dict(SELLER, accounts=[SECOND])
    app.save_seller(seller)
    page = open_editor(live_page, "/?edit_issuer=1")
    fill_invoice(page)
    choose_bank(page, SECOND["bank_name"])
    page.locator(".acct-remove").click()
    select = page.locator("#bank-account-select")
    expect(select).to_have_value("bank:v1:unresolved")
    expect(page.locator("#bank-select-wrap")).to_be_visible()
    page.locator("#generate-btn").click()
    with page.expect_navigation() as rejected:
        page.locator("#change-confirm-button").click()
    assert rejected.value.status == 422
    assert not list(app.OUTPUT_DIR.glob("*.json"))
    expect(select).to_have_value("bank:v1:unresolved")
    choose_bank(page, SELLER["bank_name"])
    assert submit_invoice(page) == 200
    (archive,) = app.OUTPUT_DIR.glob("*.json")
    assert json.loads(archive.read_bytes())["invoice"]["bank_account"] == account_key(seller_accounts(seller)[0])


@pytest.mark.parametrize("legacy", ["1", "de89 3704 0044 0532 0130 00"])
def test_opening_legacy_invoice_promotes_an_unambiguous_selection_to_the_exact_key(live_page, legacy):
    from playwright.sync_api import expect

    seller = dict(SELLER, accounts=[SECOND])
    app.save_seller(seller)
    archived = {"invoice": {"number": "OLD", "bank_account": legacy},
                "buyer": {"name": "Former customer"}, "items": []}
    (app.OUTPUT_DIR / "Rechnung_OLD.json").write_text(json.dumps(archived), encoding="utf-8")
    page = open_editor(live_page, "/?from=Rechnung_OLD.pdf")
    expect(page.locator("#bank-account-select")).to_have_value(account_key(seller_accounts(seller)[1]))
    expect(page.locator("#bank-select-wrap .unitsel-label")).to_contain_text(SECOND["bank_name"])
    expect(page.frame_locator("#preview-frame").locator("body")).to_contain_text(SECOND["iban"])


def test_otherwise_identical_labels_show_only_the_extra_digit_needed_to_choose(live_page):
    from playwright.sync_api import expect

    # These accounts share the bank, holder, BIC and last four digits.
    similar = dict(SECOND, iban="DE49120300000000232051", bic=SELLER["bic"],
                   bank_name=SELLER["bank_name"], account_name=SELLER["account_name"])
    seller = dict(SELLER, accounts=[similar, SECOND])
    app.save_seller(seller)
    page = open_editor(live_page)
    page.locator("#bank-select-wrap .unitsel-btn").click()
    options = page.locator(".combo-menu:visible .combo-opt")
    expect(options).to_have_count(3)
    expect(options.nth(0)).to_contain_text("…02051")
    expect(options.nth(1)).to_contain_text("…32051")
    expect(options.nth(2)).to_contain_text("…3000")
    options.nth(1).click()
    expect(page.locator("#bank-account-select")).to_have_value(account_key(seller_accounts(seller)[1]))
    expect(page.locator("#bank-select-wrap .unitsel-label")).to_contain_text("…32051")
