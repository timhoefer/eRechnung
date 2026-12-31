"""Archived payment choices can be pending in a visual preview, never in an export."""
import json
from io import BytesIO

import pytest
from helpers import export_invoice
from lxml import html
from pypdf import PdfReader
from test_archived_bank_selection import switch_bank_after_legacy_export
from test_browser_workflows import browser as browser
from test_browser_workflows import live_page as live_page
from test_browser_workflows import open_editor
from test_invoice_integration import native_dependencies as native_dependencies
from test_invoice_revisions import SOURCE, files
from test_issuer_profiles import FORM, SELLER, YEAR
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app
import invoice_design
from i18n import t
from invoice_core import UNRESOLVED_ACCOUNT_KEY, account_key, seller_accounts


@pytest.mark.parametrize("language", ["de", "en"])
def test_pending_bank_visual_previews_omit_both_accounts(client, language):
    _, _, current = switch_bank_after_legacy_export(client, receipted=False)
    client.set_cookie("lang", "de" if language == "en" else "en")
    fields = dict(FORM, number=f"{YEAR}-012", language=language, bank_account=UNRESOLVED_ACCOUNT_KEY)
    mini = client.post("/preview-html", data=dict(fields, _full="mini"))
    full = client.post("/preview-pdf", data=fields)
    assert mini.status_code == full.status_code == 200
    assert mini.headers["X-Preview-Bank-Pending"] == "1"
    assert mini.headers["X-Preview-Revision"] == full.headers["X-Preview-Revision"]
    pdf = PdfReader(BytesIO(full.data))
    assert not pdf.attachments
    text = " ".join(pdf.pages[0].extract_text().split())
    assert t(language)["preview_without_bank"] in text
    for preview in (html.fromstring(mini.data).text_content(), text):
        assert FORM["buyer_name"] in preview and FORM["description"] in preview
        for account in (SELLER, current):
            for key in ("iban", "bic", "bank_name"):
                assert account[key] not in preview

    selected = account_key(seller_accounts(current)[0])
    ready = client.post("/preview-html", data=dict(fields, _full="mini", bank_account=selected))
    assert ready.status_code == 200
    assert ready.headers.get("X-Preview-Bank-Pending") != "1"
    assert ready.headers["X-Preview-Revision"] != mini.headers["X-Preview-Revision"]
    assert current["iban"] in ready.text and SELLER["iban"] not in ready.text
    final_pdf = client.post("/preview-pdf", data=dict(fields, bank_account=selected))
    assert final_pdf.status_code == 200
    final_text = PdfReader(BytesIO(final_pdf.data)).pages[0].extract_text()
    assert t(language)["preview_without_bank"] not in " ".join(final_text.split())
    assert current["iban"] in "".join(final_text.split())


def test_pending_bank_is_marked_on_each_designer_page_with_bank_footer(client, fast_generation):
    _, _, current = switch_bank_after_legacy_export(client, receipted=False)
    settings = dict(invoice_design.DEFAULT, footer_position="page", page_footer_style="two_columns",
                    page_footer_bank_align="left", page_footer_bank_labels="on")
    # Only the current invoice sends payment and line item fields to the designer.
    fields = dict(FORM, design_scope=client.get("/designs").json["scope"], design=json.dumps(settings),
                  design_sample="current", design_pages="1", language="de", bank_account=UNRESOLVED_ACCOUNT_KEY)
    for key in ("description", "quantity", "unit", "unit_price"):
        fields[key] = [FORM[key]] * 32
    response = client.post("/designs/preview", data=fields)
    assert response.status_code == 200
    pages = html.fromstring(response.data).xpath('//p[@class="page-text"]')
    assert len(pages) > 1 and FORM["buyer_name"] in pages[0].text_content()
    for page in pages:
        text = " ".join(page.text_content().split())
        assert t("de")["preview_without_bank"] in text
        for account in (SELLER, current):
            assert account["iban"] not in text and account["bank_name"] not in text

    selected = account_key(seller_accounts(current)[0])
    ready = client.post("/designs/preview", data=dict(fields, bank_account=selected))
    assert ready.status_code == 200
    shown = html.fromstring(ready.data).xpath('//p[@class="page-text"]')
    assert shown and all(current["iban"] in page.text_content() for page in shown)
    assert t("de")["preview_without_bank"] not in ready.text


def test_explicit_no_account_clears_the_pending_notice(client, fast_generation):
    switch_bank_after_legacy_export(client, receipted=True)
    app.save_seller(dict(app.load_seller(), iban="", bic="", bank_name="", account_name=""))
    fields = dict(FORM, doc_type="384", correction_source=SOURCE, number=f"{YEAR}-012", _full="mini")
    pending = client.post("/preview-html", data=dict(fields, bank_account=UNRESOLVED_ACCOUNT_KEY))
    confirmed = client.post("/preview-html", data=dict(fields, bank_account=""))
    assert pending.status_code == confirmed.status_code == 200
    assert pending.headers["X-Preview-Bank-Pending"] == "1"
    assert "X-Preview-Bank-Pending" not in confirmed.headers
    assert pending.headers["X-Preview-Revision"] != confirmed.headers["X-Preview-Revision"]
    assert SELLER["iban"] not in pending.text and SELLER["iban"] not in confirmed.text


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_mini_flag_cannot_bypass_bank_selection_for_xml_or_export(client, fast_generation, profile):
    switch_bank_after_legacy_export(client, receipted=True)
    before = files(app.DATA_DIR)
    fields = dict(FORM, number=f"{YEAR}-012", profile=profile, bank_account=UNRESOLVED_ACCOUNT_KEY, _full="mini")
    assert client.post("/preview", data=fields).status_code == 422
    assert export_invoice(client, data=fields).status_code == 422
    assert files(app.DATA_DIR) == before


def assert_invoice_row_aligned(page, bank_control):
    number = page.locator("#invoice-number").bounding_box()
    for field in (bank_control, page.locator('[name="issue_date"]')):
        box = field.bounding_box()
        assert box["y"] == pytest.approx(number["y"], abs=0.5)
        assert box["height"] == pytest.approx(number["height"], abs=0.5)
    due = page.locator('[name="due_date"]').bounding_box()
    assert due["height"] == pytest.approx(number["height"], abs=0.5)


def test_legacy_template_previews_edits_until_bank_is_chosen(client, live_page):
    from playwright.sync_api import expect

    _, _, current = switch_bank_after_legacy_export(client, receipted=False)
    page = open_editor(live_page, "/?from=" + SOURCE)
    notice = page.locator("#preview-bank-notice")
    preview = page.frame_locator("#preview-frame").locator("body")
    bank_control = page.locator("#bank-select-wrap .unitsel-btn")
    expect(page.locator("#bank-account-select")).to_have_value(UNRESOLVED_ACCOUNT_KEY)
    expect(bank_control).to_have_attribute("aria-invalid", "true")
    expect(notice).to_be_visible()
    assert_invoice_row_aligned(page, bank_control)
    page.locator("#items [name=description]").first.fill("Edited while choosing a bank")
    expect(preview).to_contain_text("Edited while choosing a bank")
    expect(preview).not_to_contain_text(SELLER["iban"])
    expect(preview).not_to_contain_text(current["iban"])
    expect(notice).to_be_visible()

    choose = notice.locator("button")
    settings = page.locator("#settings-toggle")
    settings.click()
    row = page.locator("#settings-pane .arch-row").first
    expect(row).to_be_visible()
    expect(preview).to_contain_text("Edited while choosing a bank")
    expect(notice).to_be_visible()
    expect(choose).to_be_hidden()
    row.hover()
    expect(notice).to_be_hidden()
    settings.click()
    expect(choose).to_be_visible()
    expect(preview).to_contain_text("Edited while choosing a bank")
    choose.click()
    expect(bank_control).to_be_focused()
    error_color = bank_control.evaluate("""el => {
        const style = document.createElement('span').style;
        style.color = getComputedStyle(el).getPropertyValue('--err');
        return style.color;
    }""")
    expect(bank_control).to_have_css("border-top-color", error_color)
    bank_control.click()
    page.locator(".combo-menu:visible .combo-opt").get_by_text("New Bank", exact=False).click()
    expect(bank_control).not_to_have_attribute("aria-invalid", "true")
    expect(bank_control).not_to_have_css("border-top-color", error_color)
    assert_invoice_row_aligned(page, bank_control)
    expect(preview).to_contain_text(current["iban"])
    expect(preview).not_to_contain_text(SELLER["iban"])
    expect(notice).to_be_hidden()
