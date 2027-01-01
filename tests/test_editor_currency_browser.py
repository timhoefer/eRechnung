"""Exercise currency search and customer suggestions with both browser engines."""
from helpers import export_invoice
from test_browser_workflows import browser as browser
from test_browser_workflows import choose_currency, fill_invoice, open_editor, open_language_option
from test_browser_workflows import live_page as live_page
from test_invoice_revisions import SOURCE
from test_issuer_profiles import FORM, YEAR
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app


def test_search_names_codes_and_ambiguous_symbols_do_not_edit_invoice(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    trigger = page.locator("#currency-trigger")
    search = page.locator("#currency-search")
    currency = page.locator("[name=currency]")
    expect(trigger).to_have_text("EUR · Euro")
    assert page.evaluate("!invoiceHasContent()")
    trigger.press("ArrowDown")
    expect(search).to_be_focused()
    for term in ["Euro", "€", "eur"]:
        search.fill(term)
        expect(page.locator("#currency-EUR")).to_be_visible()
    for term in ["$", "dollar"]:
        search.fill(term)
        for code in ["USD", "AUD", "CAD"]:
            expect(page.locator("#currency-" + code)).to_be_visible()
        search.press("Enter")
        expect(search).to_be_visible()
        expect(currency).to_have_value("EUR")
    search.fill("C$")
    expect(page.locator("#currency-CAD")).to_be_visible()
    expect(page.locator("#currency-NIO")).to_be_visible()
    search.press("Enter")
    expect(currency).to_have_value("EUR")
    search.fill("US$")
    expect(page.locator("#currency-USD")).to_be_visible()
    search.fill("ZZZ")
    expect(page.locator("#currency-empty")).to_be_visible()
    search.press("Enter")
    assert page.locator("#invoice-form").evaluate("f => new FormData(f).getAll('currency')") == ["EUR"]
    assert page.evaluate("!invoiceHasContent()")
    search.press("Escape")
    expect(trigger).to_be_focused()
    expect(search).to_be_hidden()
    trigger.click()
    search.fill("britisches pfund")
    search.press("Enter")
    expect(currency).to_have_value("GBP")
    assert page.evaluate("invoiceHasContent()")
    assert not list(app.OUTPUT_DIR.iterdir())


def test_menu_keyboard_and_language_switch_keep_committed_currency(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    choose_currency(page, "chf")
    with page.expect_navigation():
        open_language_option(page).click()
    trigger = page.locator("#currency-trigger")
    expect(trigger).to_contain_text("CHF · Swiss Franc")
    trigger.click()
    search = page.locator("#currency-search")
    search.fill("$")
    search.press("ArrowDown")
    expect(search).to_have_attribute("aria-activedescendant", "currency-USD")
    search.press("ArrowDown")
    expect(search).to_have_attribute("aria-activedescendant", "currency-CAD")
    search.press("Enter")
    expect(trigger).to_contain_text("CAD · Canadian Dollar")
    trigger.click()
    search.fill("€")
    search.press("Tab")
    expect(search).to_be_hidden()
    expect(page.locator("[name=currency]")).to_have_value("CAD")
    trigger.click()
    page.locator("#invoice-number").click()
    expect(search).to_be_hidden()


def test_existing_amounts_need_explicit_confirmation_without_conversion(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    dialog = page.locator("#currency-change")
    currency = page.locator("[name=currency]")
    page.locator("#add-row").click()
    price = page.locator("[name=unit_price]").last
    price.fill("123,45")
    choose_currency(page, "CAD")
    expect(dialog).to_be_visible()
    expect(currency).to_have_value("EUR")
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    expect(currency).to_have_value("EUR")
    choose_currency(page, "CAD", confirm=True)
    expect(currency).to_have_value("CAD")
    expect(price).to_have_value("123,45")
    price.fill("0")
    page.locator("#add-prepaid").click()
    page.locator("#prepaid").fill("5")
    choose_currency(page, "CHF")
    dialog.locator("[value=cancel]").click()
    expect(currency).to_have_value("CAD")
    page.locator("#prepaid").fill("0")
    page.locator("#add-discount").click()
    page.locator("#discount").fill("10")
    choose_currency(page, "CHF")  # Percentage-only discounts do not need conversion.
    expect(currency).to_have_value("CHF")
    page.locator("#discount-row .unitsel-btn").click()
    page.locator(".combo-menu:visible .combo-opt").get_by_text("CHF", exact=True).click()
    choose_currency(page, "EUR", confirm=True)
    expect(page.locator("#discount")).to_have_value("10")
    expect(currency).to_have_value("EUR")


def test_customer_suggestion_follows_selection_never_silently_changes_prices(client, live_page, fast_generation):
    from playwright.sync_api import expect

    assert export_invoice(client, data=dict(FORM, currency="USD")).status_code == 200
    assert export_invoice(client, data=dict(FORM, currency="CHF", buyer_name="Another",
                                            number=f"{YEAR}-022")).status_code == 200
    page = open_editor(live_page)
    name = page.locator("[name=buyer_name]")
    hint = page.locator("#currency-suggestion")
    currency = page.locator("[name=currency]")
    name.fill("Example")
    expect(hint).to_be_hidden()
    page.locator(".combo-menu:visible .combo-opt").click()
    expect(hint).to_contain_text("USD")
    expect(currency).to_have_value("EUR")
    name.fill("Another")
    expect(hint).to_be_hidden()
    page.locator(".combo-menu:visible .combo-opt").click()
    expect(hint).to_contain_text("CHF")
    price = page.locator("[name=unit_price]")
    price.fill("86")
    hint.locator("button").click()
    page.locator("#currency-change [value=cancel]").click()
    expect(currency).to_have_value("EUR")
    expect(hint).to_be_visible()
    hint.locator("button").click()
    page.locator("#currency-change [value=apply]").click()
    expect(currency).to_have_value("CHF")
    expect(hint).to_be_hidden()
    expect(price).to_have_value("86")
    choose_currency(page, "GBP", confirm=True)
    expect(hint).to_contain_text("CHF")
    page.locator("#cust-new-btn").click()
    expect(hint).to_be_hidden()
    expect(currency).to_have_value("GBP")


def test_template_and_correction_keep_their_own_currency(client, live_page, fast_generation):
    from playwright.sync_api import expect

    assert export_invoice(client, data=dict(FORM, currency="CHF")).status_code == 200
    assert export_invoice(client, data=dict(FORM, currency="USD", number=f"{YEAR}-012")).status_code == 200
    page = open_editor(live_page, f"/?from={SOURCE}")
    expect(page.locator("#currency-trigger")).to_contain_text("CHF")
    expect(page.locator("#currency-suggestion")).to_contain_text("USD")
    with page.expect_navigation():
        open_language_option(page).click()
    expect(page.locator("[name=currency]")).to_have_value("CHF")
    open_editor(live_page, f"/?correction_source={SOURCE}&doc_type=384")
    expect(page.locator("[name=currency]")).to_have_value("CHF")
    expect(page.locator("#currency-suggestion")).to_be_hidden()


def test_changing_customer_identity_dismisses_currency_hint(client, live_page, fast_generation):
    from playwright.sync_api import expect

    assert export_invoice(client, data=dict(FORM, currency="JPY")).status_code == 200
    page = open_editor(live_page)
    page.locator("[name=buyer_name]").fill("Example")
    page.locator(".combo-menu:visible .combo-opt").click()
    hint = page.locator("#currency-suggestion")
    expect(hint).to_be_visible()
    page.locator("[name=buyer_city]").fill("Elsewhere")
    expect(hint).to_be_hidden()
    expect(page.locator("[name=currency]")).to_have_value("EUR")


def test_currency_change_during_export_needs_another_click(live_page, fast_generation):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    fill_invoice(page)
    held = []
    page.route("**/settings/autosave*", lambda route: held.append(route), times=1)
    with page.expect_request("**/settings/autosave*"):
        page.locator("#generate-btn").click()
    choose_currency(page, "USD")
    expect(page.locator("#currency-change")).to_be_visible()
    held.pop().continue_()
    expect(page.locator("#generate-btn")).to_be_enabled()
    page.locator("#currency-change [value=apply]").click()
    expect(page.locator("[name=currency]")).to_have_value("USD")
    assert not list(app.OUTPUT_DIR.glob("*.json"))


def test_duplicate_customer_no_longer_matches_unique_address_after_edit(client, live_page, fast_generation):
    from playwright.sync_api import expect

    assert export_invoice(client, data=dict(FORM, currency="USD")).status_code == 200
    buyer, = app.load_customers()
    app.save_customers([buyer, dict(buyer, city="Bremen", contact="Office")])
    page = open_editor(live_page)
    page.locator("[name=buyer_name]").fill("Example")
    page.locator(".combo-menu:visible .combo-opt").filter(has_text="Bremen").click()
    page.locator("[name=buyer_city]").fill(buyer["city"])
    page.locator("#cust-save-btn").click()
    expect(page.locator("#change-confirm-button")).to_be_visible()
    with page.expect_response("**/customers/save*") as saved:
        page.locator("#change-confirm-button").click()
    assert saved.value.ok
    expect(page.locator("#cust-delete-btn")).to_be_enabled()
    expect(page.locator("#currency-suggestion")).to_be_hidden()


def test_deleting_latest_invoice_refreshes_suggestion_without_reloading(client, live_page, fast_generation):
    from playwright.sync_api import expect

    assert export_invoice(client, data=dict(FORM, currency="CHF")).status_code == 200
    latest = f"{YEAR}-022"
    assert export_invoice(client, data=dict(FORM, number=latest, currency="USD")).status_code == 200
    page = open_editor(live_page)
    page.locator("[name=buyer_name]").fill("Example")
    page.locator(".combo-menu:visible .combo-opt").click()
    hint = page.locator("#currency-suggestion")
    expect(hint).to_contain_text("USD")
    page.locator("#settings-toggle").click()
    delete = page.locator('.js-delete[data-filename*="' + latest + '"]')
    delete.locator("xpath=ancestor::details").locator("summary").click()
    delete.click()
    page.locator("#change-confirm-button").click()
    expect(delete).to_have_count(0)
    page.locator("#settings-toggle").click()
    expect(hint).to_contain_text("CHF")
    expect(page.locator("[name=currency]")).to_have_value("EUR")
