"""The thumbnail follows the current PDF, and stops fetching during export."""
from io import BytesIO
from urllib.parse import urlparse

import pytest
from helpers import export_invoice
from pypdf import PdfReader
from test_browser_workflows import browser as browser
from test_browser_workflows import fill_invoice, open_editor, open_language_option, submit_invoice
from test_browser_workflows import live_page as live_page
from test_issuer_profiles import FORM, YEAR
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app


def drawer_pages(page):
    with page.expect_response("**/preview-pdf*") as response:
        page.locator("#preview-expand").click()
    assert response.value.ok
    pages = len(PdfReader(BytesIO(response.value.body())).pages)
    assert response.value.headers["x-preview-pages"] == str(pages)
    page.wait_for_function("document.getElementById('drawer-frame').src.startsWith('blob:')")
    page.locator("#drawer-close").click()
    return pages


@pytest.mark.parametrize("profile,lang", [("en16931", "de"), ("xrechnung", "en")])
def test_fitted_correction_uses_real_pdf_pagination(client, live_page, profile, lang):
    from playwright.sync_api import expect

    original = dict(
        FORM, profile=profile, language=lang, buyer_reference="04011000-12345-67",
        service_start=f"{YEAR}-09-01", service_end=f"{YEAR}-09-30",
        description=["Layout & Satz", "Review"], quantity=["2.5", "2"], unit=["HUR", "C62"],
        unit_price=["100", "80"], item_start=[f"{YEAR}-09-11", ""], item_end=[f"{YEAR}-09-12", ""],
        item_discount=["", "15"], item_discount_type=["pct", "abs"], item_discount_reason=["", "Bundle"],
        discount="10", discount_type="pct", discount_reason="Stammkunde", order_reference="PO-123 & A",
        prepaid="50", prepaid_ref="DEP-5", closing_note="Danke, Büro Grün!",
    )
    assert export_invoice(client, data=original).status_code == 200
    source, = app.OUTPUT_DIR.glob("*.pdf")
    page, base = live_page
    page.context.add_cookies([{"name": "lang", "value": lang, "url": base}])
    pdf_requests = []
    page.on("request", lambda r: pdf_requests.append(r) if "/preview-pdf" in r.url else None)
    open_editor(live_page, f"/?correction_source={source.name}&doc_type=384")
    page.locator("[name=issue_date]").fill(f"{YEAR}-10-03")
    page.locator("[name=quantity]").first.fill("3")
    page.locator("[name=description]").last.fill("Review Plus")
    preview = page.frame_locator("#preview-frame")
    expect(preview.locator("body")).to_contain_text("Review Plus")
    preview.locator("body").evaluate("async b => { await b.ownerDocument.fonts.ready; }")
    hint = page.locator("#preview-pages-hint")
    check = "· Umbruch im PDF prüfen" if lang == "de" else "· Check page breaks in PDF"
    expect(hint).to_have_text(check)
    assert not pdf_requests
    assert drawer_pages(page) == 1
    expect(hint).to_be_hidden()

    # A new draft needs its own pagination, even if the PDF finishes first.
    held = []
    page.route("**/preview-html*", lambda route: held.append(route), times=1)
    with page.expect_request("**/preview-html*"):
        page.locator("#items").evaluate("""items => {
            for (let i = 0; i < 32; i++) items.append(items.firstElementChild.cloneNode(true));
            items.lastElementChild.querySelector('[name=description]').value = 'Final item';
            items.lastElementChild.querySelector('[name=description]').dispatchEvent(
                new Event('input', {bubbles: true}));
        }""")
    pages = drawer_pages(page)
    assert pages > 1
    expect(hint).to_be_hidden()
    held.pop().continue_()
    expect(preview.locator("body")).to_contain_text("Final item")
    expect(hint).to_have_text(f"· {pages} Seiten im PDF" if lang == "de" else f"· {pages} pages in PDF")
    page.locator("[name=description]").last.fill("Updated item")
    expect(preview.locator("body")).to_contain_text("Updated item")
    expect(hint).to_have_text(check)
    assert len(pdf_requests) == 2


def test_export_after_rejected_price_does_not_restart_preview(live_page, fast_generation):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    page.locator("#format-trigger").click()
    page.locator("#format-menu [data-profile=xrechnung]").click()
    fill_invoice(page, unit_price="80 EUR")
    assert submit_invoice(page) == 422
    price = page.locator("[name=unit_price]")
    expect(price).to_have_attribute("aria-invalid", "true")
    calls = []
    page.on("request", lambda r: calls.append(urlparse(r.url).path))
    with page.expect_navigation():
        open_language_option(page).click()
    before_switch = calls[calls.index("/settings/autosave"):calls.index("/setlang/en")]
    assert "/preview-html" not in before_switch
    expect(price).to_have_value("80 EUR")
    price.fill("80,00")
    expect(page.frame_locator("#preview-frame").locator(".grand .amt")).to_have_text("EUR 95.20")

    # WebKit cancels autosave's extra fetch during the POST navigation. Watch
    # for the request itself so the regression is deterministic on Chromium too.
    calls.clear()
    assert submit_invoice(page) == 200
    assert "/settings/autosave" in calls
    assert "/preview-html" not in calls


@pytest.mark.parametrize("stop", ["language-request", "language-browser", "export-no-navigation-api"])
def test_stopped_navigation_during_preview_debounce(live_page, stop):
    from playwright.sync_api import expect

    page, _ = live_page
    exporting = stop == "export-no-navigation-api"
    if exporting:
        page.add_init_script("Object.defineProperty(window, 'navigation', {value: undefined})")
    if stop == "language-browser" and page.context.browser.browser_type.name != "chromium":
        pytest.skip("Page.stopLoading is a Chromium DevTools command")
    devtools = page.context.new_cdp_session(page) if stop == "language-browser" else None
    open_editor(live_page)
    fill_invoice(page)
    total = page.frame_locator("#preview-frame").locator(".grand .amt")
    expect(total).to_have_text("EUR 119.00")

    def interrupt(route):
        if devtools:
            devtools.send("Page.stopLoading")
        else:
            route.abort("aborted")

    path = "/generate" if exporting else "/setlang/"
    page.route("**" + path + "**", interrupt)
    price = page.locator("[name=unit_price]")
    # Make the edit and start navigation in one task, before the debounce.
    with page.expect_event("requestfailed", predicate=lambda req: path in req.url):
        price.evaluate("""(field, selector) => {
            field.value = '200';
            field.dispatchEvent(new Event('input', {bubbles: true}));
            document.querySelector(selector).click();
        }""", "#generate-btn" if exporting else ".langswitch a")
    # A transport cancellation may not deliver a navigation abort signal.
    if exporting:
        expect(page.locator("#preview-label")).to_have_text("Vorschau pausiert")
    if stop == "language-request" and page.locator("#cancel-language").is_visible():
        # A silent cancellation has no signal distinguishing it from a slow GET.
        page.locator("#cancel-language").click()
    if not devtools:
        price.click()
    expect(price).to_be_editable()
    expect(total).to_have_text("EUR 238.00")
    expect(page.locator("#preview-label")).to_have_text("Live-Vorschau")
    if exporting:
        expect(page.locator("#generate-btn")).to_be_disabled()


def test_stopping_language_switch_that_replaced_export_unlocks_form(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    if page.context.browser.browser_type.name != "chromium":
        pytest.skip("Page.stopLoading is a Chromium DevTools command")
    devtools = page.context.new_cdp_session(page)
    fill_invoice(page)
    language = open_language_option(page)
    link = language.bounding_box()
    button = page.locator("#language-toggle").bounding_box()
    generate = page.locator("#generate-btn")
    held = []
    page.route("**/generate*", lambda route: held.append(route))
    page.route("**/setlang/**", lambda route: held.append(route))
    with page.expect_request("**/generate*"):
        generate.click(no_wait_after=True)
    # A locator would wait for the pending navigation before clicking.
    with page.expect_request("**/setlang/**"):
        page.mouse.click(button["x"] + 5, button["y"] + 5)
        page.mouse.click(link["x"] + 5, link["y"] + 5)
    devtools.send("Page.stopLoading")
    expect(generate).to_be_enabled()
    page.locator("[name=unit_price]").fill("200")
    expect(page.frame_locator("#preview-frame").locator(".grand .amt")).to_have_text("EUR 238.00")
    assert [route.request.method for route in held] == ["POST", "GET"]
    assert not list(app.OUTPUT_DIR.glob("*.json"))


def test_preview_resumes_after_edit_interrupts_export_and_reports_failure(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    fill_invoice(page)
    total = page.frame_locator("#preview-frame").locator(".grand .amt")
    expect(total).to_have_text("EUR 119.00")
    held = []
    page.route("**/settings/autosave*", lambda route: held.append(route), times=1)
    with page.expect_request("**/settings/autosave*"):
        page.locator("#generate-btn").click()
    price = page.locator("[name=unit_price]")
    price.fill("200")
    held.pop().continue_()
    expect(page.locator("#generate-btn")).to_be_enabled()
    expect(total).to_have_text("EUR 238.00")
    page.route("**/preview-html*", lambda route: route.fulfill(status=503), times=1)
    price.fill("300")
    expect(page.locator("#preview-label")).to_have_text(app.translate("de")["preview_stale"])
    expect(total).to_have_text("EUR 238.00")
    price.fill("400")
    expect(total).to_have_text("EUR 476.00")
    expect(page.locator("#preview-label")).to_have_text(app.translate("de")["live_preview"])


def test_expanded_archive_uses_original_and_returns_to_live_draft(client, live_page, fast_generation):
    from playwright.sync_api import expect

    assert export_invoice(client, data=FORM).status_code == 200
    page = open_editor(live_page)
    pdf_requests = []
    page.on("request", lambda r: pdf_requests.append(r) if "/preview-pdf" in r.url else None)
    page.locator("[name=description]").first.fill("Unsaved work")
    page.locator("#settings-toggle").click()
    row = page.locator(".arch-row").first
    row.focus()
    url = row.get_attribute("data-preview-url")
    assert url
    page.locator("#preview-expand").click()
    drawer = page.locator("#preview-drawer")
    expect(drawer).to_be_visible()
    expect(page.locator("#drawer-close")).to_be_focused()
    expect(page.locator("#drawer-frame")).to_have_attribute("src", url)
    # A modal must prevent keyboard and scripted focus escaping to export.
    page.locator("#generate-btn").evaluate("button => button.focus()")
    expect(page.locator("#drawer-close")).to_be_focused()
    page.keyboard.press("Escape")
    expect(drawer).to_be_hidden()
    expect(page.locator("#preview-expand")).to_be_focused()
    assert page.locator("#drawer-frame").get_attribute("src") is None
    page.locator("#settings-toggle").click()
    expect(page.frame_locator("#preview-frame").locator("body")).to_contain_text("Unsaved work")
    assert not pdf_requests


def test_drawer_close_without_visible_trigger_restores_focus_and_unblocks_editor(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    trigger = page.locator("#preview-expand")
    trigger.click()
    expect(page.locator("#drawer-close")).to_be_focused()
    trigger.evaluate("button => button.hidden = true")
    page.keyboard.press("Escape")
    expect(page.locator("#preview-drawer")).to_be_hidden()
    expect(page.locator("#settings-toggle")).to_be_focused()
    assert not page.locator("body.drawer-open").count()
