"""Dropdowns must remain usable without scrolling the surrounding invoice form."""

import pytest
from test_browser_workflows import browser as browser
from test_browser_workflows import live_page as live_page
from test_browser_workflows import open_editor
from test_issuer_profiles import client as client

import app


@pytest.mark.parametrize("height", [800, 1000])
@pytest.mark.parametrize("interaction", ["mouse", "keyboard"])
def test_item_discount_at_bottom_edge(live_page, height, interaction):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    page.set_viewport_size({"width": 1280, "height": height})
    row = page.locator("#items .position-row").first
    row.locator(".add-extras").click()
    row.locator("[name=description]").fill("Design")
    row.locator("[name=unit_price]").fill("90")
    row.locator("[name=item_discount]").fill("15")
    expect(row.locator(".line-sum")).to_have_text("76,50")

    trigger = row.locator("[name=item_discount_type] + button")
    trigger.evaluate("el => window.scrollBy(0, el.getBoundingClientRect().bottom + 22 - innerHeight)")
    assert trigger.evaluate("el => el.getBoundingClientRect().bottom") == pytest.approx(height - 22, abs=1)
    scroll_y = page.evaluate("window.scrollY")
    if interaction == "mouse":
        trigger.click()
    else:
        trigger.press("Enter")
    menu = page.locator(".combo-menu:visible")
    euro = menu.locator(".combo-opt").filter(has_text="€")
    # Check before clicking, since Playwright could otherwise scroll the target into view.
    expect(euro).to_be_in_viewport(ratio=1)
    if interaction == "mouse":
        euro.click()
    else:
        trigger.press("ArrowDown")
        expect(menu.locator(".active")).to_have_text("€")
        trigger.press("Enter")
    expect(menu).to_have_count(0)
    expect(row.locator("[name=item_discount_type]")).to_have_value("abs")
    expect(row.locator(".line-sum")).to_have_text("75,00")
    assert page.evaluate("window.scrollY") == scroll_y


def test_reverse_tab_closes_upward_customer_list_before_editing_order_reference(live_page):
    from playwright.sync_api import expect

    app._write_json(app.CUSTOMERS_FILE, [{"name": f"Customer {i}"} for i in range(10)])
    page = open_editor(live_page)
    page.set_viewport_size({"width": 1280, "height": 800})
    page.locator("#add-order-reference").click()
    trigger = page.locator("[name=buyer_name]")
    trigger.evaluate("el => window.scrollBy(0, el.getBoundingClientRect().bottom + 22 - innerHeight)")
    trigger.focus()
    menu = page.locator(".combo-menu:visible")
    expect(menu).to_be_in_viewport(ratio=1)
    page.keyboard.press("Shift+Tab")
    expect(menu).to_have_count(0)
    expect(trigger).to_have_attribute("aria-expanded", "false")
    expect(trigger).not_to_be_focused()
    expect(trigger).to_have_value("")


def test_customer_highlight_survives_reflow_at_two_column_breakpoint(live_page):
    from playwright.sync_api import expect

    app._write_json(app.CUSTOMERS_FILE, [
        {"name": f"Firma {i}", "city": "Neustadt an der Weinstraße", "vat_id": "DE123456789"}
        for i in range(10)
    ])
    page = open_editor(live_page)
    page.set_viewport_size({"width": 1040, "height": 800})
    trigger = page.locator("[name=buyer_name]")
    trigger.evaluate("el => window.scrollBy(0, el.getBoundingClientRect().top - 135)")
    trigger.focus()
    for _ in range(6):
        trigger.press("ArrowDown")
    menu = page.locator(".combo-menu:visible")
    width = menu.bounding_box()["width"]
    page.set_viewport_size({"width": 1120, "height": 800})
    page.wait_for_function(
        "w => document.querySelector('.combo-menu:not([hidden])').getBoundingClientRect().width < w",
        arg=width,
    )
    expect(menu.locator(".active")).to_be_in_viewport(ratio=1)
    expect(menu.locator(".active .combo-opt-desc")).to_have_text("Firma 5")
    trigger.press("Enter")
    expect(trigger).to_have_value("Firma 5")


def test_customer_dropdown_scrolls_internally_and_grows_on_resize(live_page):
    from playwright.sync_api import expect

    customers = [{"name": f"Customer {i}"} for i in range(8)]
    customers[0] = {"name": "Customer " + "A" * 40, "city": "B" * 40}
    app._write_json(app.CUSTOMERS_FILE, customers)
    page = open_editor(live_page)
    page.set_viewport_size({"width": 260, "height": 320})
    trigger = page.locator("[name=buyer_name]")
    trigger.evaluate("el => window.scrollBy(0, el.getBoundingClientRect().top - 90)")
    scroll_y = page.evaluate("window.scrollY")
    trigger.focus()
    menu = page.locator(".combo-menu:visible")
    expect(menu).to_be_in_viewport(ratio=1)
    assert menu.evaluate("el => el.scrollWidth === el.clientWidth")
    height = menu.bounding_box()["height"]
    for _ in range(8):
        trigger.press("ArrowDown")
    expect(menu.locator(".active")).to_have_text("Customer 7")
    expect(menu.locator(".active")).to_be_in_viewport(ratio=1)
    # Fractional line heights can round the scroll offset to the nearest pixel.
    # The highlight should still clear the inner edge of the menu.
    assert menu.evaluate("""el => {
        const row = el.querySelector(".active").getBoundingClientRect();
        return el.getBoundingClientRect().bottom - el.clientTop - row.bottom >= 2;
    }""")
    assert menu.evaluate("el => el.scrollTop") > 0
    assert page.evaluate("window.scrollY") == scroll_y

    page.set_viewport_size({"width": 260, "height": 650})
    page.wait_for_function(
        "h => document.querySelector('.combo-menu:not([hidden])').getBoundingClientRect().height > h",
        arg=height,
    )
    expect(menu).to_be_in_viewport(ratio=1)
    page.set_viewport_size({"width": 260, "height": 275})
    expect(menu.locator(".active")).to_be_in_viewport(ratio=1)
