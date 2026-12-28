"""Normalized invoice options must agree across the preview and exported documents."""
import json
from io import BytesIO

import pytest
from helpers import export_invoice
from lxml import html
from pypdf import PdfReader
from test_export_consistency import exported_files
from test_invoice_integration import native_dependencies as native_dependencies
from test_issuer_profiles import FORM
from test_issuer_profiles import client as client

import app
from zugferd import PROFILE_GUIDELINES


def test_invalid_currency_is_a_placeholder_in_visual_previews_only(client):
    fields = dict(FORM, currency="uſd")
    design = dict(fields, design_scope=client.get("/designs").json["scope"], design="{}")
    for path, data in [("/preview-html", fields), ("/designs/preview", design)]:
        response = client.post(path, data=data)
        assert response.status_code == 200
        text = " ".join(" ".join(html.fromstring(response.data).itertext()).split())
        assert "? 100.00" in text and "Total due ? 119.00" in text and "USD" not in text
    response = client.post("/preview-pdf", data=fields)
    assert response.status_code == 200
    text = " ".join(PdfReader(BytesIO(response.data)).pages[0].extract_text().split())
    assert "Total due ? 119.00" in text and "USD" not in text
    assert client.post("/preview", data=fields).status_code == 422  # Would embed XML.
    assert not list(app.OUTPUT_DIR.iterdir())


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
