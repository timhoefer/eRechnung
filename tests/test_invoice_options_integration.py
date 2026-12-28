"""Normalized invoice options must agree across the preview and exported documents."""
import json

import pytest
from helpers import export_invoice
from lxml import html
from test_export_consistency import exported_files
from test_invoice_integration import native_dependencies as native_dependencies
from test_issuer_profiles import FORM
from test_issuer_profiles import client as client

import app
from zugferd import PROFILE_GUIDELINES


@pytest.mark.parametrize("profile,treatment,category,total", [
    ("en16931", "de_7", "S", "107.00"),
    ("xrechnung", "kleinunternehmer", "E", "100.00"),
])
def test_invoice_options_match_preview_pdf_xml_and_archive(client, profile, treatment, category, total):
    fields = dict(FORM, profile=profile, tax_treatment=treatment, currency=" gbp ",
                  closing_note="  Project A\r\nPhase B\rThank you  ")
    preview = client.post("/preview-html", data=fields)
    assert preview.status_code == 200
    assert export_invoice(client, data=fields).status_code == 200
    pdf, xml = exported_files(profile)
    invoice = json.loads(next(app.OUTPUT_DIR.glob("*.json")).read_bytes())["invoice"]
    note = "Project A\nPhase B\nThank you"
    assert (invoice["profile"], invoice["tax_treatment"]) == (profile, treatment)
    assert (invoice["currency"], invoice["closing_note"]) == ("GBP", note)
    assert xml.findtext(".//{*}GuidelineSpecifiedDocumentContextParameter/{*}ID") == PROFILE_GUIDELINES[profile]
    assert note in xml.xpath("//*[local-name()='IncludedNote']/*[local-name()='Content']/text()")
    settlement = xml.find(".//{*}ApplicableHeaderTradeSettlement")
    assert settlement.findtext("{*}InvoiceCurrencyCode") == "GBP"
    assert settlement.findtext("{*}ApplicableTradeTax/{*}CategoryCode") == category
    assert settlement.findtext(".//{*}GrandTotalAmount") == total
    preview_text = " ".join(html.fromstring(preview.data).itertext())
    for text in (" ".join(preview_text.split()), pdf):
        assert f"Total due GBP {total}" in text
        assert "Project A Phase B Thank you" in text
