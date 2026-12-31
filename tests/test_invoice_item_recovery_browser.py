"""Exercise incomplete submissions through correction and the embedded invoice XML."""
import json
from decimal import Decimal

import pytest
from lxml import etree
from test_browser_workflows import browser as browser
from test_browser_workflows import fill_invoice, open_editor, submit_invoice
from test_browser_workflows import live_page as live_page
from test_export_consistency import exported_files
from test_invoice_revisions import files
from test_issuer_profiles import client as client

import app
import invoice_revisions
from zugferd import extract_xml_from_pdf


def add_position(page, description, price):
    page.locator("#add-row").click()
    row = page.locator("#items .position-row").last
    row.locator("[name=description]").fill(description)
    row.locator("[name=unit_price]").fill(price)
    return row


def switch_language(page):
    with page.expect_navigation():
        page.locator(".langswitch a").filter(has_text="EN").click()


def select_option(row, field, value):
    select = row.locator(f"[name={field}]")
    label = select.locator(f'option[value="{value}"]').inner_text()
    row.locator(f"[name={field}] + button").click()
    row.page.locator(".combo-menu:visible .combo-opt").get_by_text(label, exact=True).click()


def assert_exported_totals(lines, total):
    pdf, = app.OUTPUT_DIR.glob("*.pdf")
    root = etree.fromstring(extract_xml_from_pdf(pdf.read_bytes()))
    net = root.xpath('//*[local-name()="SpecifiedTradeSettlementLineMonetarySummation"]'
                     '/*[local-name()="LineTotalAmount"]/text()')
    assert [Decimal(amount) for amount in net] == lines
    assert root.xpath('//*[local-name()="GrandTotalAmount"]/text()') == [total]


def open_profile(live_page, profile):
    page = open_editor(live_page)
    if profile == "xrechnung":
        page.locator("#format-trigger").click()
        page.locator('#format-menu [data-profile="xrechnung"]').click()
    return page


@pytest.mark.parametrize("profile,blank", [("en16931", "\ufeff"), ("xrechnung", "\u0085")])
def test_invisible_description_cannot_add_a_charge(live_page, profile, blank):
    from playwright.sync_api import expect

    page = open_profile(live_page, profile)
    fill_invoice(page)
    row = add_position(page, blank, "50")
    preview = page.frame_locator("#preview-frame")
    expect(row.locator(".line-sum")).to_have_text("—")
    expect(page.locator("#totals-provisional")).to_be_visible()
    expect(page.locator("#t-grand")).to_have_text("119,00")
    expect(preview.locator(".grand .amt")).to_have_text("EUR 119.00")
    assert submit_invoice(page) == 422
    assert not list(app.OUTPUT_DIR.iterdir())
    description = row.locator("[name=description]")
    expect(description).to_have_attribute("aria-invalid", "true")
    description.fill("Editing")
    expect(page.locator("#totals-provisional")).to_be_hidden()
    expect(page.locator("#t-grand")).to_have_text("178,50")
    expect(preview.locator(".grand .amt")).to_have_text("EUR 178.50")
    assert submit_invoice(page) == 200
    pdf, xml = exported_files(profile)
    assert "EUR 178.50" in pdf and xml.findtext(".//{*}GrandTotalAmount") == "178.50"


def open_revision(live_page):
    page = open_editor(live_page)
    page.locator("#settings-toggle").click()
    page.locator(".row-menu summary").click()
    page.locator(".archive-revise-form button").click()
    page.locator("#change-acknowledged").check()
    with page.expect_navigation():
        page.locator("#change-confirm-button").click()
    return page


@pytest.mark.parametrize("profile,edit", [("en16931", "quantity"), ("xrechnung", "unit_price")])
def test_quantity_spelling_survives_unchanged_revision(live_page, profile, edit):
    page = open_profile(live_page, profile)
    precise = "+1.000000000000000001"
    fill_invoice(page, quantity=precise)
    add_position(page, "Editing", "50").locator("[name=quantity]").fill("2,")
    assert submit_invoice(page) == 200
    source, = app.OUTPUT_DIR.glob("*.pdf")
    before = files(app.OUTPUT_DIR)
    page = open_revision(live_page)
    for switch in (False, True):
        if switch:
            switch_language(page)
        assert page.locator("[name=quantity]").evaluate_all("els => els.map(el => el.value)") == [precise, "2."]
    assert submit_invoice(page) == 200
    assert not invoice_revisions.versions(app.OUTPUT_DIR, source.name)
    assert files(app.OUTPUT_DIR) == before

    # A deliberate change below cent precision still needs a new revision.
    page = open_revision(live_page)
    changed = "1.000000000000000002" if edit == "quantity" else "100.000000000000000002"
    page.locator(f"[name={edit}]").first.fill(changed)
    assert submit_invoice(page) == 200
    assert len(invoice_revisions.versions(app.OUTPUT_DIR, source.name)) == 1
    _, xml = exported_files(profile)
    tag = "BilledQuantity" if edit == "quantity" else "ChargeAmount"
    assert xml.findtext(".//{*}" + tag) == changed
    assert xml.findtext(".//{*}GrandTotalAmount") == "238.00"


@pytest.mark.parametrize("locale", ["en-US", "de-DE"])
@pytest.mark.parametrize("text", ["1.5", "1,5"])
def test_typed_decimal_quantity_reaches_preview_pdf_and_xml(live_page, browser, locale, text):
    from playwright.sync_api import expect

    _, base = live_page
    context = browser.new_context(locale=locale)
    try:
        context.add_cookies([{"name": "lang", "value": "de", "url": base}])
        page = open_editor((context.new_page(), base))
        fill_invoice(page)
        quantity = page.locator("[name=quantity]")
        quantity.fill("")
        # A browser can discard a single comma keystroke in a number input.
        quantity.press_sequentially(text)
        expect(quantity).to_have_value(text)
        expect(page.locator("#t-grand")).to_have_text("178,50")
        preview = page.frame_locator("#preview-frame")
        expect(preview.locator("table.items tbody td").nth(1)).to_have_text("1.5 Pieces")
        expect(preview.locator(".grand .amt")).to_have_text("EUR 178.50")
        assert submit_invoice(page) == 200
        pdf, xml = exported_files("en16931")
        assert "1.5 Pieces" in pdf and "EUR 178.50" in pdf
        assert Decimal(xml.findtext(".//{*}BilledQuantity")) == Decimal("1.5")
        assert Decimal(xml.findtext(".//{*}GrandTotalAmount")) == Decimal("178.50")
    finally:
        context.close()


@pytest.mark.parametrize("invalid", ["-1", "1,,5", "1e", ""])
def test_quantity_rejected_then_corrected_by_pasting_and_restored(live_page, invalid):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    fill_invoice(page, quantity=invalid)
    quantity = page.locator("[name=quantity]")
    expect(page.locator("#totals-provisional")).to_be_visible()
    assert submit_invoice(page) == 422
    expect(quantity).to_have_value(invalid)
    expect(quantity).to_have_attribute("aria-invalid", "true")
    assert not list(app.OUTPUT_DIR.iterdir())
    quantity.select_text()
    page.keyboard.insert_text("1,5")
    expect(quantity).to_have_value("1,5")
    expect(page.locator("#totals-provisional")).to_be_hidden()
    switch_language(page)
    expect(quantity).to_have_value("1.5")
    expect(page.locator("#t-grand")).to_have_text("178.50")
    assert submit_invoice(page) == 200
    assert_exported_totals([150], "178.50")


@pytest.mark.parametrize("quantity,price", [(2, 0), (2, "0"), (0, 0)])
def test_saved_free_item_replaces_previous_price_through_export(live_page, quantity, price):
    from playwright.sync_api import expect

    item = dict(description="Included", quantity=quantity, unit="HUR", unit_price=price)
    app._write_json(app.CUSTOMERS_FILE, [dict(name="Client", items=[item])])
    page = open_editor(live_page)
    fill_invoice(page)
    row = add_position(page, "", "150")
    row.locator("[name=description]").click()
    page.locator(".combo-menu:visible .combo-opt").filter(has_text="Included").click()
    expect(row.locator("[name=quantity]")).to_have_value(str(quantity))
    expect(row.locator("[name=unit_price]")).to_have_value("0")
    expect(row.locator(".line-sum")).to_have_text("0,00")
    amounts = page.frame_locator("#preview-frame").locator("table.items tbody tr").last.locator("td").last
    expect(amounts).to_have_text("EUR 0.00")
    assert submit_invoice(page) == 200
    pdf, xml = exported_files("en16931")
    amount = "2 Hours" if quantity else "0 Hour"
    assert f"Included {amount} EUR 0.00 EUR 0.00" in pdf
    prices = xml.findall(".//{*}NetPriceProductTradePrice/{*}ChargeAmount")
    assert [Decimal(amount.text) for amount in prices] == [100, 0]
    assert_exported_totals([100, 0], "119.00")


@pytest.mark.parametrize("field,add_third,switch", [
    ("item_discount", False, False),
    ("item_discount", True, True),
    ("item_discount_type", False, False),
    ("item_discount_type", True, False),
    ("item_discount_type", True, True),
])
def test_retry_cannot_silently_change_a_line_discount(live_page, field, add_third, switch):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    fill_invoice(page)
    add_position(page, "Editing", "500")
    second = page.locator("#items .position-row").nth(1)
    second.locator(".add-extras").click()
    second.locator("[name=item_discount]").fill("20")
    select_option(second, "item_discount_type", "abs")
    if add_third:
        add_position(page, "Layout", "300")
    # Simulate the same omitted field as the existing browser tests.
    second.locator(f"[name={field}]").evaluate("el => el.disabled = true")
    assert submit_invoice(page) == 422
    if switch:
        switch_language(page)
    assert page.locator("#totals-provisional").is_visible()
    line = page.frame_locator("#preview-frame").locator("table.items tbody tr").nth(1)
    expect(line.locator("td").nth(1)).to_have_text("—")
    expect(line.locator("td").last).to_have_text("—")
    # Either the form or the server must prevent an uncorrected second export.
    if page.locator("#invoice-form").evaluate("form => form.checkValidity()"):
        assert submit_invoice(page) == 422
    assert not list(app.OUTPUT_DIR.iterdir())
    if field == "item_discount":
        assert second.locator("[name=item_discount_type]").input_value() == "abs"
        second.locator("[name=item_discount]").fill("20")
    else:
        assert second.locator("[name=item_discount]").input_value() == "20"
        select_option(second, "item_discount_type", "abs")
    assert submit_invoice(page) == 200
    assert_exported_totals([100, 480, 300] if add_third else [100, 480], "1047.20" if add_third else "690.20")


def test_missing_middle_price_does_not_borrow_the_next_price(live_page):
    page = open_editor(live_page)
    fill_invoice(page)
    add_position(page, "Editing", "500")
    add_position(page, "Layout", "300")
    prices = page.locator("#items [name=unit_price]")
    prices.nth(1).evaluate("el => el.disabled = true")
    assert submit_invoice(page) == 422
    assert prices.evaluate_all("fields => fields.map(el => el.value)") == ["100", "", "300"]
    prices.nth(1).fill("500")
    assert submit_invoice(page) == 200
    assert_exported_totals([100, 500, 300], "1071.00")


def test_price_whitespace_matches_server_before_and_after_retry(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    fill_invoice(page, language="de")
    # Python str.strip() keeps the byte order mark but strips NEXT LINE.
    row = add_position(page, "Editing", "\ufeff0")
    row.locator("[name=quantity]").fill("2")
    price = row.locator("[name=unit_price]")
    provisional = page.locator("#totals-provisional")
    preview = page.frame_locator("#preview-frame")
    amounts = preview.locator("table.items tbody tr").nth(1).locator("td:nth-last-child(-n+2)")

    expect(provisional).to_be_visible()
    expect(row.locator(".line-sum")).to_have_text("—")
    expect(amounts).to_have_text(["—", "—"])
    assert submit_invoice(page) == 422
    assert not list(app.OUTPUT_DIR.iterdir())
    assert price.input_value() == "\ufeff0"
    expect(provisional).to_be_visible()
    expect(row.locator(".line-sum")).to_have_text("—")
    expect(amounts).to_have_text(["—", "—"])

    price.fill("12\u0085")
    expect(provisional).to_be_hidden()
    expect(row.locator(".line-sum")).to_have_text("24,00")
    expect(page.locator("#t-grand")).to_have_text("147,56")
    expect(amounts).to_have_text(["EUR 12,00", "EUR 24,00"])
    expect(preview.locator(".grand .amt")).to_have_text("EUR 147,56")
    assert submit_invoice(page) == 200
    assert_exported_totals([100, 24], "147.56")


def test_invalid_invisible_amounts_stay_editable_after_rejection(live_page):
    page = open_editor(live_page)
    fill_invoice(page)
    for button in ("#items .add-extras", "#add-discount", "#add-prepaid"):
        page.locator(button).click()
    amounts = [page.locator(f'[name="{name}"]') for name in ("item_discount", "discount", "prepaid")]
    for amount in amounts:
        amount.fill("\ufeff")
    assert submit_invoice(page) == 422
    for amount in amounts:
        assert amount.is_visible()
        assert amount.input_value() == "\ufeff"
        assert amount.get_attribute("aria-invalid") == "true"
    assert not list(app.OUTPUT_DIR.iterdir())


@pytest.mark.parametrize("omitted", [
    {"description": "Complimentary editing"},
    {"item_start": "2026-01-01", "item_end": "2026-01-30"},
    {"item_discount_reason": "Loyalty"},
])
def test_omitted_text_or_dates_cannot_silently_disappear(live_page, omitted):
    page = open_editor(live_page)
    fill_invoice(page)
    row = add_position(page, "Complimentary editing", "0")
    if "description" not in omitted:
        row.locator(".add-extras").click()
    for name, value in omitted.items():
        field = row.locator(f"[name={name}]")
        field.fill(value)
        field.evaluate("el => el.disabled = true")

    assert submit_invoice(page) == 422
    assert not list(app.OUTPUT_DIR.iterdir())
    switch_language(page)
    assert not page.locator("#invoice-form").evaluate("form => form.checkValidity()")
    if "description" not in omitted and row.locator(".add-extras").is_visible():
        row.locator(".add-extras").click()
    for name, value in omitted.items():
        row.locator(f"[name={name}]").fill(value)
    page.locator("#review-items").check()
    assert submit_invoice(page) == 200
    sidecar, = app.OUTPUT_DIR.glob("*.json")
    items = json.loads(sidecar.read_text(encoding="utf-8"))["items"]
    assert [item["description"] for item in items] == ["Design", "Complimentary editing"]
    assert {name: items[1][name] for name in omitted} == omitted


def test_rejected_unit_is_provisional_after_switching_languages(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    fill_invoice(page)
    row = add_position(page, "Editing", "500")
    row.locator("[name=unit]").evaluate("el => el.disabled = true")
    assert submit_invoice(page) == 422
    switch_language(page)
    assert row.locator("[name=unit]").input_value() == ""
    assert page.locator("#totals-provisional").is_visible()
    assert page.locator("#t-grand").inner_text() == "119.00"
    preview = page.frame_locator("#preview-frame").locator("table.items tbody tr").nth(1)
    expect(preview.locator("td").nth(1)).to_have_text("—")
    expect(preview.locator("td").last).to_have_text("—")
    assert submit_invoice(page) == 422
    select_option(row, "unit", "HUR")
    assert page.locator("#totals-provisional").is_hidden()
    assert page.locator("#t-grand").inner_text() == "714.00"
    expect(preview.locator("td").nth(1)).to_have_text("1 Hour")
    expect(preview.locator("td").last).to_have_text("EUR 500.00")


def test_rejected_unit_focus_goes_to_the_visible_control(live_page):
    page = open_editor(live_page)
    fill_invoice(page)
    for i in range(8):
        add_position(page, f"Line {i}", "120")
    row = add_position(page, "Editing", "500")
    row.locator("[name=unit]").evaluate("el => el.disabled = true")
    assert submit_invoice(page) == 422
    picker = row.locator(".qtyunit .unitsel-btn")
    assert picker.evaluate("el => document.activeElement === el")
    assert picker.get_attribute("aria-invalid") == "true"
    assert picker.get_attribute("aria-describedby")
    select_option(row, "unit", "HUR")
    assert picker.get_attribute("aria-invalid") is None
    assert picker.get_attribute("aria-describedby") is None
    assert row.locator(".input-error-message").count() == 0


def test_legacy_partial_column_requires_review_even_after_language_switch(live_page):
    page = open_editor(live_page)
    fill_invoice(page)
    add_position(page, "Editing", "500")
    add_position(page, "Layout", "300")
    # Older snapshots lack the position of the omitted field.
    page.evaluate("""() => {
        const draft = window.InvoiceDraft.snapshot(document.getElementById('invoice-form'));
        draft.unit_price.splice(1, 1);
        sessionStorage.setItem(window.EditorDrafts.key(), JSON.stringify(draft));
    }""")
    page.reload()
    review = page.locator("#review-items")
    assert review.is_visible()
    switch_language(page)
    assert review.is_visible()
    prices = page.locator("#items [name=unit_price]")
    prices.nth(1).fill("500")
    prices.nth(2).fill("300")
    assert not page.locator("#invoice-form").evaluate("el => el.checkValidity()")
    review.check()
    assert submit_invoice(page) == 200
    assert_exported_totals([100, 500, 300], "1071.00")
