"""A rejected export must keep every line editable, including a missing description."""
import json

import pytest
from test_browser_workflows import browser as browser
from test_browser_workflows import fill_invoice, open_editor, submit_invoice
from test_browser_workflows import live_page as live_page
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app


@pytest.mark.parametrize("missing", [True, False], ids=["omitted", "empty"])
def test_rejected_invoice_keeps_last_row_until_corrected(live_page, fast_generation, missing):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    fill_invoice(page)
    page.locator("#add-row").click()
    rows = page.locator("#items .item")
    second = rows.nth(1)
    description = second.locator("[name=description]")
    second.locator("[name=quantity]").fill("2")
    second.locator("[name=unit_price]").fill("250")
    if missing:
        # A disabled control is omitted entirely from the native form submission.
        description.evaluate("el => el.disabled = true")

    for _ in range(2):  # Retrying without a correction must never export just the first row.
        assert submit_invoice(page) == 422
        assert not list(app.OUTPUT_DIR.iterdir())
        expect(rows).to_have_count(2)
        expect(description).to_be_editable()
        expect(description).to_have_attribute("aria-invalid", "true")
        expect(page.locator("#invoice-input-error-description-1")).to_be_visible()
        expect(second.locator("[name=quantity]")).to_have_value("2")
        expect(second.locator("[name=unit_price]")).to_have_value("250")

    description.fill("Editing")
    expect(description).not_to_have_attribute("aria-invalid", "true")
    assert submit_invoice(page) == 200
    sidecar, = app.OUTPUT_DIR.glob("*.json")
    items = json.loads(sidecar.read_text(encoding="utf-8"))["items"]
    assert [(i["description"], i["quantity"], i["unit"], i["unit_price"]) for i in items] == [
        ("Design", "1", "C62", "100"), ("Editing", "2", "HUR", "250"),
    ]


@pytest.mark.parametrize("field", ["quantity", "unit", "unit_price"])
def test_missing_line_value_never_becomes_a_template_default(live_page, fast_generation, field):
    page = open_editor(live_page)
    fill_invoice(page)
    page.locator("#add-row").click()
    row = page.locator("#items .item").last
    row.locator("[name=description]").fill("Editing")
    row.locator("[name=quantity]").fill("2")
    row.locator("[name=unit_price]").fill("250")
    control = row.locator(f"[name={field}]")
    control.evaluate("el => el.disabled = true")
    assert submit_invoice(page) == 422
    assert control.input_value() == ""
    assert control.get_attribute("aria-invalid") == "true"
    assert submit_invoice(page) == 422
    assert not list(app.OUTPUT_DIR.iterdir())

    if field == "unit":
        label = control.locator('option[value="HUR"]').inner_text()
        row.locator(".qtyunit .unitsel-btn").click()
        page.locator(".combo-menu:visible .combo-opt").get_by_text(label, exact=True).click()
    else:
        control.fill("2" if field == "quantity" else "250")
    assert control.get_attribute("aria-invalid") is None
    assert submit_invoice(page) == 200


def test_saved_position_clears_an_omitted_unit_error(live_page, fast_generation):
    item = dict(description="Design", quantity="2", unit="DAY", unit_price="300")
    app._write_json(app.CUSTOMERS_FILE, [dict(name="Client", items=[item])])
    page = open_editor(live_page)
    fill_invoice(page)
    unit = page.locator("#items [name=unit]")
    unit.evaluate("el => el.disabled = true")
    assert submit_invoice(page) == 422
    assert unit.get_attribute("aria-invalid") == "true"
    page.locator("#items [name=description]").click()
    page.locator(".combo-menu:visible .combo-opt").filter(has_text="Design").click()
    assert unit.input_value() == "DAY"
    assert unit.get_attribute("aria-invalid") is None
    assert submit_invoice(page) == 200


def test_extra_line_details_survive_rejection_and_language_switch(live_page):
    page = open_editor(live_page)
    fill_invoice(page)
    page.locator("#add-row").click()
    row = page.locator("#items .position-row").last
    row.locator(".add-extras").click()
    row.locator("[name=item_discount_reason]").fill("Loyalty")
    row.locator(".item [name]").evaluate_all("fields => fields.forEach(el => el.disabled = true)")
    assert submit_invoice(page) == 422
    with page.expect_navigation():
        page.locator(".langswitch a").filter(has_text="EN").click()
    assert page.locator("#items .position-row").count() == 2
    assert row.locator("[name=item_discount_reason]").input_value() == "Loyalty"
    assert submit_invoice(page) == 422
    assert not list(app.OUTPUT_DIR.iterdir())


def test_missing_second_discount_mode_requires_a_choice(live_page, fast_generation):
    page = open_editor(live_page)
    fill_invoice(page)
    page.locator("#add-row").click()
    row = page.locator("#items .position-row").last
    row.locator("[name=description]").fill("Editing")
    row.locator("[name=unit_price]").fill("250")
    row.locator(".add-extras").click()
    row.locator("[name=item_discount]").fill("10")
    mode = row.locator("[name=item_discount_type]")
    mode.evaluate("el => el.disabled = true")

    assert submit_invoice(page) == 422
    assert mode.input_value() == "invalid"
    assert not page.locator("#invoice-form").evaluate("el => el.checkValidity()")
    row.locator("[name=item_discount_type] + button").click()
    page.locator(".combo-menu:visible .combo-opt").get_by_text("€", exact=True).click()
    assert submit_invoice(page) == 200
    sidecar, = app.OUTPUT_DIR.glob("*.json")
    items = json.loads(sidecar.read_text(encoding="utf-8"))["items"]
    assert items[1]["item_discount_type"] == "abs"
    assert items[1]["item_discount"] == "10"
