"""A journal entry and a successful check require one unambiguous invoice."""
import io
import json

import pytest
from helpers import export_invoice
from pypdf import PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, NameObject, TextStringObject
from test_invoice_integration import native_dependencies as native_dependencies
from test_issuer_profiles import FORM
from test_issuer_profiles import client as client

import app
import validation_status
import zugferd


def pdf_bytes(writer):
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def test_two_valid_invoices_under_same_name_block_validation_and_csv(client, monkeypatch):
    assert export_invoice(client, data=FORM).status_code == 200
    document, = app.OUTPUT_DIR.glob("*.pdf")
    original = document.read_bytes()
    assert b">119.00<" in zugferd.extract_xml_from_pdf(original)
    data = json.loads(document.with_suffix(".json").read_bytes())
    data["items"][0]["unit_price"] = "200"
    other = zugferd.build_xml(data)
    assert b">238.00<" in other
    assert app.document_validation.check_xml(other, expected_profile="en16931").ok

    writer = PdfWriter(clone_from=io.BytesIO(original))
    writer.add_attachment("factur-x.xml", other)
    changed = pdf_bytes(writer)
    document.write_bytes(changed)
    with monkeypatch.context() as patch:
        patch.setattr(zugferd, "_VALIDATION_REVISION", 6)
        assert validation_status.save(document, changed, zugferd.validation_ruleset(), "valid", "en16931")
    rules = zugferd.validation_ruleset()
    assert validation_status.read(document, rules)["state"] == "rules_changed"

    assert client.get("/export/csv?issuer=all").status_code == 409
    response = client.post("/validate", data={"filename": document.name})
    assert app.translate("de")["validation_missing_xml"] in response.text
    assert validation_status.read(document, rules)["state"] == "invalid"
    client.set_cookie("lang", "en")
    upload = client.post("/validate", data={"file": (io.BytesIO(changed), "invoice.pdf")})
    assert app.translate("en")["validation_missing_xml"] in upload.text
    assert document.read_bytes() == changed


@pytest.mark.parametrize("second", ["ZUGFeRD-invoice.xml", "other.XML"])
def test_different_names_do_not_resolve_ambiguity(second):
    writer = PdfWriter()
    writer.add_attachment("factur-x.xml", b"<CrossIndustryInvoice/>")
    writer.add_attachment(second, b"<CrossIndustryInvoice>other</CrossIndustryInvoice>")
    assert zugferd.extract_xml_from_pdf(pdf_bytes(writer)) is None


@pytest.mark.parametrize("name", ["ZUGFeRD-invoice.xml", "legacy.XML"])
def test_one_invoice_with_aliases_and_supplementary_files(name):
    writer = PdfWriter()
    xml = b"<CrossIndustryInvoice/>"
    entry = writer.add_attachment(name, xml)
    entry.alternative_name = TextStringObject("description.xml")
    writer.root_object[NameObject("/AF")] = ArrayObject([entry.pdf_object.indirect_reference])
    writer.add_attachment("annex.pdf", b"unrelated")
    writer.add_attachment("details.xml", b"<Supplement/>")
    assert zugferd.extract_xml_from_pdf(pdf_bytes(writer)) == xml


@pytest.mark.parametrize("location", ["catalog", "alternate-stream", "nested"])
def test_second_invoice_outside_the_flat_attachment_list_is_detected(location):
    writer = PdfWriter()
    first = writer.add_attachment("factur-x.xml", b"<CrossIndustryInvoice/>")
    other = writer.add_attachment("other.xml", b"<Invoice/>")
    tree = writer.root_object["/Names"]["/EmbeddedFiles"]
    names = tree["/Names"]
    nested = ArrayObject(names[-2:])
    del names[-2:]
    if location == "catalog":
        writer.root_object[NameObject("/AF")] = ArrayObject([other.pdf_object.indirect_reference])
    elif location == "alternate-stream":
        first.pdf_object["/EF"][NameObject("/UF")] = other.pdf_object["/EF"].raw_get("/F")
    else:
        leaf = DictionaryObject({NameObject("/Names"): nested})
        branch = DictionaryObject({NameObject("/Kids"): ArrayObject([leaf])})
        direct = DictionaryObject({NameObject("/Names"): tree.pop("/Names")})
        tree[NameObject("/Kids")] = ArrayObject([direct, branch])
    assert zugferd.extract_xml_from_pdf(pdf_bytes(writer)) is None
