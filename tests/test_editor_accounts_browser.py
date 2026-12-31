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
    picker = page.locator("#bank-select-wrap .unitsel-btn")
    expect(select).to_have_value("bank:v1:unresolved")
    expect(picker).to_have_attribute("aria-invalid", "true")
    expect(page.locator("#bank-select-wrap")).to_be_visible()
    page.locator("#generate-btn").click()
    with page.expect_navigation() as rejected:
        page.locator("#change-confirm-button").click()
    assert rejected.value.status == 422
    assert not list(app.OUTPUT_DIR.glob("*.json"))
    expect(select).to_have_value("bank:v1:unresolved")
    expect(picker).to_have_attribute("aria-invalid", "true")
    choose_bank(page, SELLER["bank_name"])
    expect(picker).not_to_have_attribute("aria-invalid", "true")
    assert submit_invoice(page) == 200
    (archive,) = app.OUTPUT_DIR.glob("*.json")
    assert json.loads(archive.read_bytes())["invoice"]["bank_account"] == account_key(seller_accounts(seller)[0])


@pytest.mark.parametrize("legacy", ["1", "de89 3704 0044 0532 0130 00"])
def test_opening_legacy_invoice_promotes_an_unambiguous_selection_to_the_exact_key(live_page, legacy):
    from playwright.sync_api import expect

    seller = dict(SELLER, accounts=[SECOND])
    app.save_seller(seller)
    archived = {"seller": seller, "invoice": {"number": "OLD", "bank_account": legacy},
                "buyer": {"name": "Former customer"}, "items": []}
    (app.OUTPUT_DIR / "Rechnung_OLD.json").write_text(json.dumps(archived), encoding="utf-8")
    page = open_editor(live_page, "/?from=Rechnung_OLD.pdf")
    expect(page.locator("#bank-account-select")).to_have_value(account_key(seller_accounts(seller)[1]))
    expect(page.locator("#bank-select-wrap .unitsel-label")).to_contain_text(SECOND["bank_name"])
    expect(page.frame_locator("#preview-frame").locator("body")).to_contain_text(SECOND["iban"])


@pytest.mark.parametrize("legacy,with_issuer", [
    ("\ufeff1", True), ("\ufeff", True), ("00001", True),
    ("1", False), ("de89 3704 0044 0532 0130 00", False),
])
def test_unknown_archived_account_stays_unresolved_until_explicit_choice(live_page, legacy, with_issuer):
    from playwright.sync_api import expect

    seller = dict(SELLER, accounts=[SECOND])
    app.save_seller(seller)
    archived = {"invoice": {"number": "OLD", "bank_account": legacy}, "buyer": {}, "items": []}
    # Corrupted values are unsafe even with the original issuer. A standalone
    # template has no issuer to identify even a well-formed legacy reference.
    if with_issuer:
        archived["seller"] = seller
    app._write_json(app.OUTPUT_DIR / "Rechnung_OLD.json", archived)
    page = open_editor(live_page, "/?from=Rechnung_OLD.pdf")
    bank = page.locator("#bank-account-select")
    expect(bank).to_have_value("bank:v1:unresolved")
    fill_invoice(page)
    assert submit_invoice(page) == 422
    assert not list(app.OUTPUT_DIR.glob("*.pdf"))
    with page.expect_navigation():
        page.locator(".langswitch a").filter(has_text="EN").click()
    expect(bank).to_have_value("bank:v1:unresolved")
    choose_bank(page, SECOND["bank_name"])
    assert submit_invoice(page) == 200
    pdf, xml = exported_files("en16931")
    assert SECOND["iban"] in pdf and SELLER["iban"] not in pdf
    assert xml.findtext(".//{*}IBANID") == SECOND["iban"]


def test_pasted_iban_bom_is_absent_from_selected_key_and_documents(live_page):
    page = open_editor(live_page, "/?edit_issuer=1")
    fill_invoice(page)
    page.locator("#settings-form [name=iban]").fill("\ufeff" + SELLER["iban"])
    assert page.locator("#bank-account-select").input_value() == account_key(seller_accounts(SELLER)[0])
    assert submit_invoice(page) == 200
    assert app.load_seller()["iban"] == SELLER["iban"]
    pdf, xml = exported_files("en16931")
    assert SELLER["iban"] in pdf
    assert xml.findtext(".//{*}IBANID") == SELLER["iban"]


@pytest.mark.parametrize("action", ["save", "language", "export"])
def test_started_extra_account_blocks_handoff_until_completed(live_page, action):
    from playwright.sync_api import expect

    page = open_editor(live_page, "/?edit_issuer=1")
    fill_invoice(page)
    page.locator("#add-account").click()
    holder = page.locator("[name=acct_account_name]")
    holder.fill(SECOND["account_name"])
    page.locator("[name=acct_bank_name]").fill(SECOND["bank_name"])
    page.locator("[name=acct_bic]").fill(SECOND["bic"])
    language = page.locator(".langswitch a").filter(has_text="EN")
    trigger = {"save": page.locator("#settings-form button[type=submit]"),
               "language": language, "export": page.locator("#generate-btn")}[action]
    with page.expect_response("**/settings/autosave*") as saved:
        trigger.click()
    assert saved.value.status == 422
    expect(page.locator("#toast")).to_have_text(app.translate("de")["acct_incomplete"])
    expect(page.locator("#master-change-pending")).to_be_visible()
    expect(page.locator(".master-status .ok-check")).to_be_hidden()
    expect(page.locator(".field-error [name=acct_iban]")).to_be_visible()
    expect(holder).to_have_value(SECOND["account_name"])
    assert app.load_seller() == SELLER
    assert not list(app.OUTPUT_DIR.iterdir())
    page.locator("[name=acct_iban]").fill(SECOND["iban"])
    expect(page.locator(".master-status .ok-check")).to_be_visible()
    language.click()
    with page.expect_navigation():
        page.locator("#change-confirm-button").click()
    expect(holder).to_have_value(SECOND["account_name"])
    assert app.load_seller()["accounts"] == [SECOND]


def test_blank_international_number_blocks_export_until_corrected(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page, "/?edit_issuer=1")
    fill_invoice(page)
    page.locator("#add-account").click()
    page.locator("[name=acct_kind]").select_option("intl")
    page.locator("[name=acct_bank_name]").fill("Example Bank")
    number = page.locator("[name=acct_account_number]")
    number.fill("\ufeff \ufeff")
    expect(page.locator(".field-error [name=acct_account_number]")).to_be_visible()
    expect(page.locator("#bank-account-select option")).to_have_count(1)
    with page.expect_response("**/settings/autosave*") as saved:
        page.locator("#generate-btn").click()
    assert saved.value.status == 422
    expect(page.locator("#toast")).to_have_text(app.translate("de")["acct_incomplete"])
    assert app.load_seller() == SELLER
    assert not list(app.OUTPUT_DIR.iterdir())
    number.fill("ACb 123")
    choose_bank(page, "Example Bank")
    page.locator("#generate-btn").click()
    with page.expect_navigation() as exported:
        page.locator("#change-confirm-button").click()
    assert exported.value.status == 200
    pdf, xml = exported_files("en16931")
    assert "ACb 123" in pdf
    assert xml.findtext(".//{*}PayeePartyCreditorFinancialAccount/{*}ProprietaryID") == "ACb 123"


@pytest.mark.parametrize("bank_name", ["Example Bank", "Example  Bank"])
def test_otherwise_identical_labels_show_only_the_extra_digit_needed_to_choose(live_page, bank_name):
    from playwright.sync_api import expect

    # These accounts share the bank, holder, BIC and last four digits.
    similar = dict(SECOND, iban="DE49120300000000232051", bic=SELLER["bic"],
                   bank_name=bank_name, account_name=SELLER["account_name"])
    seller = dict(SELLER, bank_name="Example Bank", accounts=[similar, SECOND])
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
