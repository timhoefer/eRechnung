"""Round-trip sparse line details through the archive editor and a UI language change."""
import json

import pytest
from helpers import export_invoice
from test_browser_workflows import browser as browser
from test_browser_workflows import live_page as live_page
from test_browser_workflows import open_editor, submit_invoice
from test_invoice_item_recovery_browser import switch_language
from test_invoice_revisions import SOURCE
from test_issuer_profiles import FORM, YEAR
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app


@pytest.mark.parametrize("correction", [False, True], ids=["template", "correction"])
def test_archive_line_details_survive_language_switch_and_export(client, live_page, fast_generation, correction):
    start, end = f"{YEAR}-09-11", f"{YEAR}-09-12"
    data = dict(
        FORM, service_start=f"{YEAR}-09-01", service_end=f"{YEAR}-09-30",
        description=["Design", "Editing"], quantity=["2", "1"], unit=["DAY", "HUR"],
        unit_price=["100", "250"], item_start=[start, ""], item_end=[end, ""],
        item_discount=["0", "15"], item_discount_type=["pct", "abs"],
        item_discount_reason=["", "Bundle"],
    )
    assert export_invoice(client, data=data).status_code == 200
    query = f"correction_source={SOURCE}&doc_type=384" if correction else f"from={SOURCE}"
    page = open_editor(live_page, f"/?issuer=default&{query}")
    rows = page.locator("#items .position-row")
    # Only the period keeps the first row expanded. The second has just a discount.
    assert rows.first.locator(".extra-row").is_visible() == correction
    reason = rows.last.locator("[name=item_discount_reason]")
    assert reason.input_value() == "Bundle"
    reason.fill("Updated bundle")
    switch_language(page)
    assert rows.first.locator(".extra-row").is_visible() == correction
    assert reason.is_visible() and reason.input_value() == "Updated bundle"
    assert submit_invoice(page) == 200

    source = (app.OUTPUT_DIR / SOURCE).with_suffix(".json")
    result, = set(app.OUTPUT_DIR.glob("*.json")) - {source}
    saved = json.loads(result.read_bytes())
    invoice = saved["invoice"]
    assert invoice["doc_type"] == ("384" if correction else "380")
    for field in ("service_start", "service_end"):
        assert invoice[field] == (data[field] if correction else None)
    first, second = saved["items"]
    assert (first["item_start"], first["item_end"]) == ((start, end) if correction else (None, None))
    assert second["item_start"] is None and second["item_end"] is None
    assert first["item_discount"] == "0" and first["item_discount_reason"] is None
    assert (second["item_discount"], second["item_discount_type"], second["item_discount_reason"]) == (
        "15", "abs", "Updated bundle",
    )
