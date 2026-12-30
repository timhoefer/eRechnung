"""Export decisions made in the editor before the browser posts an invoice."""
import json
from urllib.parse import parse_qs, urlparse

from test_browser_workflows import browser as browser
from test_browser_workflows import fill_invoice, open_editor, submit_invoice
from test_browser_workflows import live_page as live_page
from test_interrupted_export import interrupt
from test_issuer_profiles import FORM, SELLER
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app


def test_whitespace_vat_blocks_writes_until_corrected_in_place(live_page, fast_generation):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    fill_invoice(page, buyer_country="AT", buyer_vat_id="   ")
    vat = page.locator("[name=buyer_vat_id]")
    paths = []
    page.on("request", lambda r: paths.append(urlparse(r.url).path))
    page.locator("#generate-btn").click()
    expect(vat).to_be_focused()
    assert vat.evaluate("input => input.validity.customError")
    assert "/settings/autosave" not in paths and "/generate" not in paths

    # Keep both the country and tax treatment unchanged while fixing the ID.
    vat.fill("ATU12345678")
    assert vat.evaluate("input => input.validity.valid")
    assert submit_invoice(page) == 200
    metadata, = app.OUTPUT_DIR.glob("*.json")
    saved = json.loads(metadata.read_bytes())
    assert saved["buyer"]["vat_id"] == "ATU12345678"
    assert saved["invoice"]["tax_treatment"] == "eu_reverse"


def test_cancelled_seller_review_requires_new_export_with_approved_revision(live_page, fast_generation):
    from playwright.sync_api import expect

    page = open_editor(live_page, "/?edit_issuer=1")
    fill_invoice(page)
    city = page.locator("#settings-form [name=city]")
    city.fill("Kiel")
    expect(page.locator("#master-change-pending")).to_be_visible()
    generate = page.locator("#generate-btn")
    generate.click()
    expect(page.locator("#change-rows td")).to_have_text([SELLER["city"], "Kiel"])
    expect(generate).to_be_disabled()
    page.locator("#change-confirmation [value=cancel]").click()
    expect(generate).to_be_enabled()
    expect(city).to_have_value("Kiel")
    assert app.load_seller()["city"] == SELLER["city"]
    assert not list(app.OUTPUT_DIR.glob("*.pdf"))

    generate.click()
    expect(page.locator("#change-confirm-button")).to_be_visible()
    with page.expect_navigation() as exported, page.expect_response("**/settings/autosave*") as saved:
        page.locator("#change-confirm-button").click()
    assert exported.value.status == 200
    revision = saved.value.headers["x-seller-revision"]
    assert parse_qs(exported.value.request.post_data)["seller_revision"] == [revision]
    metadata, = app.OUTPUT_DIR.glob("*.json")
    assert json.loads(metadata.read_bytes())["seller"]["city"] == "Kiel"


def test_format_change_while_saving_requires_explicit_xrechnung_export(live_page, fast_generation):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    fill_invoice(page)
    held = []
    page.route("**/settings/autosave*", lambda route: held.append(route), times=1)
    with page.expect_request("**/settings/autosave*"):
        page.locator("#generate-btn").click()
    # The format picker changes a hidden field while all visible values stay the same.
    page.locator("#format-trigger").click()
    page.locator("#format-menu [data-profile=xrechnung]").click()
    held.pop().continue_()
    expect(page.locator("#toast")).to_have_text(app.translate("de")["export_draft_changed"])
    expect(page.locator("#generate-btn")).to_be_enabled()
    assert not list(app.OUTPUT_DIR.glob("*.json"))

    assert submit_invoice(page) == 200
    xml, = app.OUTPUT_DIR.glob("*.xml")
    assert json.loads(xml.with_suffix(".json").read_bytes())["invoice"]["profile"] == "xrechnung"


def test_failed_recovery_retries_only_the_pending_document(client, live_page, monkeypatch, fast_generation):
    from playwright.sync_api import expect

    pending = interrupt(client, monkeypatch)
    page = open_editor(live_page)
    fill_invoice(page, number="DRAFT-ONLY")
    review = page.locator("#export-recovery button")
    held = []
    page.route("**/generate*", lambda route: held.append(route), times=1)
    with page.expect_request("**/generate*") as request:
        review.click()
    expect(review).to_be_disabled()
    assert parse_qs(request.value.post_data, keep_blank_values=True) == {
        "_review_pending": ["1"], "issuer": ["default"], "doc_type": ["380"],
        "data_scope": [page.locator("#invoice-form [name=data_scope]").input_value()],
    }
    held.pop().fulfill(status=503, json={"ok": False, "message": "Archive unavailable"})
    expect(page.locator("#toast")).to_have_text("Archive unavailable")
    expect(review).to_be_enabled()
    assert pending.exists()
    assert not list(app.OUTPUT_DIR.glob("*.pdf"))

    review.click()
    page.locator("#change-confirm-button").click()
    expect(page.locator("#export-recovered")).to_contain_text(FORM["number"])
    expect(page.locator("#invoice-number")).to_have_value("DRAFT-ONLY")
    assert not pending.exists()
    metadata, = app.OUTPUT_DIR.glob("*.json")
    assert json.loads(metadata.read_bytes())["invoice"]["number"] == FORM["number"]
