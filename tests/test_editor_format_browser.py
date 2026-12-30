"""The visible invoice format must match the submitted draft and its requirements."""

import pytest
from test_browser_workflows import browser as browser
from test_browser_workflows import fill_invoice, open_editor, submit_invoice
from test_browser_workflows import live_page as live_page
from test_issuer_profiles import SELLER
from test_issuer_profiles import client as client

import app


def choose_format(page, profile):
    page.locator("#format-trigger").click()
    page.locator(f'#format-menu [data-profile="{profile}"]').click()


def check_format(page, language, profile):
    from playwright.sync_api import expect

    xr = profile == "xrechnung"
    ui = app.translate(language)
    expect(page.locator("#format-trigger")).to_have_text("XRechnung" if xr else "ZUGFeRD")
    assert page.locator("#invoice-form").evaluate("form => new FormData(form).get('profile')") == profile
    expect(page.locator(".lbl[data-xr]")).to_have_text(ui["buyer_reference_xr" if xr else "buyer_reference"])
    expect(page.locator("#generate-btn")).to_have_text(ui["generate_xr" if xr else "generate"])
    expect(page.locator(".preview-note")).to_have_text(ui["app_sub_xr" if xr else "app_sub"])
    for name in ("buyer_email", "buyer_reference", "phone", "email"):
        field = page.locator(f'[name="{name}"]')
        assert field.evaluate("el => el.required") is (xr and name.startswith("buyer_"))
        assert field.evaluate("el => el.closest('label').querySelector('.req-mark').hidden") is not xr


@pytest.mark.parametrize("language,other", [("de", "en"), ("en", "de")])
def test_format_survives_language_switch_without_overwriting_buyer_reference(live_page, language, other):
    page, base = live_page
    page.context.add_cookies([{"name": "lang", "value": language, "url": base}])
    page = open_editor(live_page)
    check_format(page, language, "en16931")
    page.locator("[name=buyer_reference]").fill("ORDER-42")
    choose_format(page, "xrechnung")
    check_format(page, language, "xrechnung")
    with page.expect_navigation():
        page.locator(".langswitch a").filter(has_text=other.upper()).click()
    check_format(page, other, "xrechnung")
    choose_format(page, "en16931")
    check_format(page, other, "en16931")
    assert page.locator("[name=buyer_reference]").input_value() == "ORDER-42"


def test_xrechnung_only_errors_expire_when_format_changes(live_page):
    app._write_json(app.SELLER_FILE, dict(SELLER, phone=""))
    page = open_editor(live_page, "/?edit_issuer=1")
    fill_invoice(page, note="Keep my draft")
    choose_format(page, "xrechnung")
    assert submit_invoice(page) == 422
    phone = page.locator('#settings-form [name="phone"]')
    hint = page.locator("#invoice-input-error-phone-0")
    assert hint.is_visible() and phone.get_attribute("aria-invalid") == "true"
    choose_format(page, "xrechnung")
    assert hint.is_visible()
    choose_format(page, "en16931")
    assert hint.count() == 0
    assert phone.get_attribute("aria-invalid") is None
    assert "invoice-input-error-phone-0" not in (phone.get_attribute("aria-describedby") or "")
    assert page.locator("[name=note]").input_value() == "Keep my draft"


def test_invalid_price_stays_marked_after_switching_format(live_page):
    page = open_editor(live_page)
    fill_invoice(page, unit_price="80 EUR")
    choose_format(page, "xrechnung")
    assert submit_invoice(page) == 422
    price = page.locator("[name=unit_price]")
    assert price.get_attribute("aria-invalid") == "true"
    choose_format(page, "en16931")
    assert price.input_value() == "80 EUR"
    assert price.get_attribute("aria-invalid") == "true"
    assert page.locator("#invoice-input-error-unit_price-0").is_visible()


def test_reselecting_format_can_retry_an_interrupted_preview(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    fill_invoice(page)
    expect(page.frame_locator("#preview-frame").locator(".grand .amt")).to_have_text("EUR 119.00")
    page.route("**/preview-html*", lambda route: route.fulfill(status=503), times=1)
    choose_format(page, "xrechnung")
    title = page.locator("#preview-label")
    expect(title).to_have_text(app.translate("de")["preview_stale"])
    with page.expect_request("**/preview-html*") as retry:
        choose_format(page, "xrechnung")
    assert "profile=xrechnung" in retry.value.post_data
    expect(title).to_have_text(app.translate("de")["live_preview"])
