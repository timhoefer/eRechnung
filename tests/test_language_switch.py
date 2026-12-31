"""The app language is separate from the language of the current invoice."""

from urllib.parse import urlparse

import pytest
from test_browser_workflows import browser as browser
from test_browser_workflows import live_page as live_page
from test_browser_workflows import open_editor
from test_issuer_profiles import client as client


@pytest.mark.parametrize("path", ["/", "/validate"])
def test_language_disclosure_keyboard_and_dismissal(live_page, path):
    from playwright.sync_api import expect

    page = open_editor(live_page, path)
    button = page.get_by_role("button", name="App-Sprache (Deutsch)")
    link = page.locator(".langswitch a")
    expect(button).to_have_text("DE")
    expect(button).to_have_attribute("aria-expanded", "false")
    expect(link).to_have_count(1)
    expect(link).to_be_hidden()
    button.press("ArrowDown")
    expect(button).to_have_attribute("aria-expanded", "true")
    expect(link).to_have_text("English")
    expect(link).to_be_focused()
    link.press("Escape")
    expect(link).to_be_hidden()
    expect(button).to_be_focused()
    button.press("Space")
    expect(link).to_be_focused()
    page.keyboard.press("Tab")
    expect(link).to_be_hidden()
    button.click()
    expect(link).to_be_visible()
    page.locator("#theme-toggle").click()
    expect(link).to_be_hidden()
    expect(button).to_have_attribute("aria-expanded", "false")


def test_opening_language_menu_dismisses_format_menu(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    page.set_viewport_size({"width": 520, "height": 780})
    trigger = page.locator("#format-trigger")
    trigger.press("Enter")
    expect(page.locator("#format-menu")).to_be_visible()
    # macOS can skip buttons on Tab. A direct focus change must also dismiss
    # the format selector without relying on its Tab or mouse handlers.
    page.locator("#language-toggle").focus()
    expect(page.locator("#format-menu")).to_be_hidden()
    page.keyboard.press("ArrowDown")
    expect(page.locator("#language-options")).to_be_visible()
    expect(page.locator("#format-menu")).to_be_hidden(timeout=1000)
    expect(trigger).to_have_attribute("aria-expanded", "false")


@pytest.mark.parametrize("path", ["/", "/validate"])
def test_language_round_trip_keeps_page_theme_and_invoice(live_page, path):
    from playwright.sync_api import expect

    page = open_editor(live_page, path)
    page.locator("#theme-toggle .icon-moon").click()
    if path == "/":
        page.locator('select[name="language"]').select_option("de")
        page.locator("#invoice-number").fill("2026-023")
    for code, name in (("en", "English"), ("de", "Deutsch")):
        page.locator("#language-toggle").click()
        with page.expect_navigation():
            page.get_by_role("link", name=name, exact=True).click()
        assert urlparse(page.url).path == path
        expect(page.locator("html")).to_have_attribute("lang", code)
        expect(page.locator("html")).to_have_attribute("data-theme", "dark")
        expect(page.locator("#language-toggle")).to_have_text(code.upper())
        expect(page.locator("#language-options")).to_be_hidden()
        if path == "/":
            expect(page.locator('select[name="language"]')).to_have_value("de")
            expect(page.locator("#invoice-number")).to_have_value("2026-023")
