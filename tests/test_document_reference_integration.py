"""Revisions retain the document identity and reference in all output formats."""
import json
from urllib.parse import urlparse

import pytest
from helpers import export_invoice
from lxml import html
from test_export_consistency import exported_files
from test_invoice_integration import native_dependencies as native_dependencies
from test_invoice_revisions import SOURCE, begin, save
from test_issuer_profiles import FORM
from test_issuer_profiles import client as client

import app


@pytest.mark.parametrize("kind,submitted,title,profile", [
    ("384", "386", "CORRECTED INVOICE", "xrechnung"),
    ("386", "384", "PREPAYMENT INVOICE", "en16931"),
])
def test_revision_preserves_document_identity_across_preview_and_export(client, kind, submitted, title, profile):
    source = dict(FORM, doc_type=kind, profile=profile)
    if kind == "384":
        source.update(ref_number="ORIGINAL-18", ref_date="2024-02-29")
    assert export_invoice(client, data=source).status_code == 200
    editor = begin(client)
    page = html.fromstring(client.get(editor).data)
    assert page.xpath('//*[@id="doc_type"]/option/@value') == [kind]
    for key in ("number", "ref_number", "ref_date"):
        assert page.xpath(f'//input[@name="{key}" and @readonly]/@value') == [source.get(key, "")]
    changes = dict(number="WRONG-42", doc_type=submitted, ref_number="WRONG-REF",
                   ref_date="2000-01-01", profile=profile, description="Revised design")
    preview = client.post("/preview-html?" + urlparse(editor).query, data=FORM | changes)
    assert preview.status_code == 200
    assert save(client, editor, **changes).status_code == 200
    pdf, xml = exported_files(profile)
    for text in (" ".join(html.fromstring(preview.data).text_content().split()), pdf):
        assert title in text and FORM["number"] in text and "Revised design" in text
        assert "WRONG" not in text and "01.01.2000" not in text
        assert ("ORIGINAL-18" in text) == (kind == "384")
        assert ("29.02.2024" in text) == (kind == "384")

    invoice = json.loads((app.OUTPUT_DIR / SOURCE).with_suffix(".json").read_bytes())["invoice"]
    for key in ("number", "doc_type", "ref_number", "ref_date"):
        assert invoice[key] == source.get(key)
    header = xml.find(".//{*}ExchangedDocument")
    assert header.findtext("{*}ID") == FORM["number"]
    assert header.findtext("{*}TypeCode") == kind
    refs = xml.findall(".//{*}InvoiceReferencedDocument")
    if kind == "384":
        assert len(refs) == 1
        assert refs[0].findtext("{*}IssuerAssignedID") == source["ref_number"]
        assert refs[0].findtext(".//{*}DateTimeString") == "20240229"
    else:
        assert not refs
