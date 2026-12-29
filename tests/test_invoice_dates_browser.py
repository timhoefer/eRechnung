"""Supply dates in the archive editor, the resulting documents and revision history."""
import pytest
from helpers import export_invoice
from test_browser_workflows import browser as browser
from test_browser_workflows import fill_invoice, open_editor, submit_invoice
from test_browser_workflows import live_page as live_page
from test_export_consistency import exported_files
from test_invoice_item_recovery_browser import add_position, switch_language
from test_invoice_revisions import SOURCE, files
from test_issuer_profiles import FORM, YEAR
from test_issuer_profiles import client as client

import app
import invoice_revisions


@pytest.mark.parametrize("profile,language", [("en16931", "en"), ("xrechnung", "de")])
@pytest.mark.parametrize("period", [None, "service", "item"])
def test_unedited_revision_preserves_period_and_all_files(live_page, profile, language, period):
    page = open_editor(live_page)
    if profile == "xrechnung":
        page.locator("#format-trigger").click()
        page.locator('#format-menu [data-profile="xrechnung"]').click()
    fill_invoice(page, language=language)
    if period == "item":
        page.locator(".position .add-extras").click()
    if period:
        # An explicitly entered single day equal to the issue date is still a period.
        for field in ("start", "end"):
            page.locator(f"[name={period}_{field}]").fill(FORM["issue_date"])
    assert submit_invoice(page) == 200
    source, = app.OUTPUT_DIR.glob("*.pdf")
    before = files(app.OUTPUT_DIR)
    _, xml = exported_files(profile)
    assert (xml.find(".//{*}BillingSpecifiedPeriod") is not None) == bool(period)

    page = open_editor(live_page)
    page.locator("#settings-toggle").click()
    page.locator(".row-menu summary").click()
    page.locator(".archive-revise-form button").click()
    page.locator("#change-acknowledged").check()
    with page.expect_navigation():
        page.locator("#change-confirm-button").click()
    assert "revision_ticket=" in page.url
    for level in ("service", "item"):
        expected = FORM["issue_date"] if period == level else ""
        for field in ("start", "end"):
            assert page.locator(f"[name={level}_{field}]").input_value() == expected
    assert page.locator("#period-hint").is_visible() == (period is None)
    assert submit_invoice(page) == 200
    assert not invoice_revisions.versions(app.OUTPUT_DIR, source.name)
    assert files(app.OUTPUT_DIR) == before


@pytest.mark.parametrize("kind", ["381", "384"])
def test_prepayment_reference_keeps_empty_dates_across_language_switch(client, live_page, kind):
    assert export_invoice(client, data=dict(FORM, doc_type="386")).status_code == 200
    page = open_editor(live_page, f"/?correction_source={SOURCE}&doc_type={kind}")
    for lang in ("de", "en"):
        if lang == "en":
            switch_language(page)
        assert page.locator("#period-hint").inner_text() == app.translate(lang)["service_period_hint_prepay_ref"]
        for field in ("service_start", "service_end"):
            assert page.locator(f"[name={field}]").input_value() == ""
    assert submit_invoice(page) == 200
    followup, = set(app.OUTPUT_DIR.glob("*.pdf")) - {app.OUTPUT_DIR / SOURCE}
    _, xml = exported_files("en16931", followup)
    assert xml.find(".//{*}ActualDeliverySupplyChainEvent") is None


@pytest.mark.parametrize("kind,period", [("380", None), ("386", "service"), ("386", "item")])
def test_correction_keeps_original_supply_date_when_issue_date_changes(client, live_page, kind, period):
    fields = dict(FORM, doc_type=kind)
    if period:
        fields.update({f"{period}_start": f"{YEAR}-11-04", f"{period}_end": f"{YEAR}-11-07"})
    assert export_invoice(client, data=fields).status_code == 200
    page = open_editor(live_page, f"/?correction_source={SOURCE}&doc_type=384")
    page.locator("[name=issue_date]").fill(f"{YEAR}-10-23")
    for level in ("service", "item"):
        for field in ("start", "end"):
            name = f"{level}_{field}"
            expected = fields.get(name, "")
            if not period and level == "service":
                expected = FORM["issue_date"]
            assert page.locator(f"[name={name}]").input_value() == expected
    assert submit_invoice(page) == 200
    followup, = set(app.OUTPUT_DIR.glob("*.pdf")) - {app.OUTPUT_DIR / SOURCE}
    _, xml = exported_files("en16931", followup)
    assert xml.findtext(".//{*}OccurrenceDateTime/{*}DateTimeString") == (f"{YEAR}1107" if period else f"{YEAR}1001")


def test_period_hint_tracks_line_details_and_removal(live_page):
    page = open_editor(live_page)
    fill_invoice(page)
    hint = page.locator("#period-hint")
    assert hint.is_visible()
    line = add_position(page, "Review", "50")
    line.locator(".add-extras").click()
    line.locator("[name=item_start]").fill(f"{YEAR}-09-11")
    line.locator("[name=item_end]").fill(f"{YEAR}-09-13")
    assert hint.is_hidden()
    line.locator(".del-extras").click()
    assert hint.is_visible()
    line.locator(".add-extras").click()
    line.locator("[name=item_start]").fill(f"{YEAR}-09-12")
    line.locator("[name=item_end]").fill(f"{YEAR}-09-14")
    assert hint.is_hidden()
    line.locator(".del").click()
    assert hint.is_visible()
