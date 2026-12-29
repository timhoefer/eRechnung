"""A journal entry and a successful check require one unambiguous invoice."""
import io
import json

import pytest
from helpers import export_invoice
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, NameObject, NullObject, TextStringObject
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


def attach_to_last_page(writer, ref, location):
    if location == "page_af":
        writer.pages[-1][NameObject("/AF")] = ArrayObject([ref])
        return
    annotation = writer.add_annotation(
        len(writer.pages) - 1,
        {"/Type": "/Annot", "/Subtype": "/FileAttachment", "/Rect": [35, 35, 60, 60]},
    )
    annotation[NameObject("/FS")] = ref


def pdf_with_page_reference(writer, ref, location, original, attached):
    attach_to_last_page(writer, ref, location)
    changed = pdf_bytes(writer)
    # Verify both locations in the serialized PDF, independently of our extractor.
    reader = PdfReader(io.BytesIO(changed))
    names = reader.root_object["/Names"]["/EmbeddedFiles"]["/Names"]
    assert len(names) == 2 and names[1].get_object()["/EF"]["/F"].get_data() == original
    page = reader.pages[-1]
    if location == "page_af":
        spec = page["/AF"][0].get_object()
    else:
        spec = page["/Annots"][-1].get_object()["/FS"]
    assert spec["/F"] == "factur-x.xml"
    assert spec["/EF"]["/F"].get_data() == attached
    return changed


@pytest.mark.parametrize("location", ["name_tree", "page_af", "annotation"])
def test_two_valid_invoices_under_same_name_block_validation_and_csv(client, monkeypatch, location):
    assert export_invoice(client, data=FORM).status_code == 200
    document, = app.OUTPUT_DIR.glob("*.pdf")
    original = document.read_bytes()
    xml = zugferd.extract_xml_from_pdf(original)
    assert b">119.00<" in xml
    data = json.loads(document.with_suffix(".json").read_bytes())
    data["items"][0]["unit_price"] = "200"
    other = zugferd.build_xml(data)
    assert b">238.00<" in other
    assert app.document_validation.check_xml(other, expected_profile="en16931").ok

    writer = PdfWriter(clone_from=io.BytesIO(original))
    entry = writer.add_attachment("factur-x.xml", other)
    entry.associated_file_relationship = NameObject("/Data")
    entry.subtype = NameObject("/application/xml")
    entry.alternative_name = entry.pdf_object["/F"]
    if location == "name_tree":
        changed = pdf_bytes(writer)
    else:
        # Keep the second file reachable only through the page.
        names = writer.root_object["/Names"]["/EmbeddedFiles"]["/Names"]
        ref = entry.pdf_object.indirect_reference
        index = names.index(ref)
        del names[index - 1:index + 1]
        changed = pdf_with_page_reference(writer, ref, location, xml, other)
    assert zugferd.extract_xml_from_pdf(changed) is None
    document.write_bytes(changed)
    with monkeypatch.context() as patch:
        patch.setattr(zugferd, "_VALIDATION_REVISION", 6 if location == "name_tree" else 7)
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


def test_same_invoice_referenced_by_annotation_still_validates_and_exports(client):
    assert export_invoice(client, data=FORM).status_code == 200
    document, = app.OUTPUT_DIR.glob("*.pdf")
    original = document.read_bytes()
    xml = zugferd.extract_xml_from_pdf(original)
    writer = PdfWriter(clone_from=io.BytesIO(original))
    ref = writer.root_object["/Names"]["/EmbeddedFiles"]["/Names"][1]
    changed = pdf_with_page_reference(writer, ref, "annotation", xml, xml)
    assert zugferd.extract_xml_from_pdf(changed) == xml
    document.write_bytes(changed)
    assert client.get("/export/csv?issuer=all").status_code == 200
    assert client.post("/validate", data={"filename": document.name}).status_code == 200
    assert validation_status.read(document, zugferd.validation_ruleset())["state"] == "valid"
    assert document.read_bytes() == changed


@pytest.mark.parametrize("location", ["page_af", "annotation", "annotation_af"])
def test_page_attachment_on_later_page_without_name_tree(location):
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    page = writer.add_blank_page(width=100, height=100)
    xml = b"<CrossIndustryInvoice/>"
    ref = writer.add_attachment("invoice.xml", xml).pdf_object.indirect_reference
    del writer.root_object["/Names"]
    page[NameObject("/Annots")] = ArrayObject([NullObject()])
    if location == "annotation_af":
        annotation = writer.add_annotation(
            1, {"/Type": "/Annot", "/Subtype": "/Text", "/Rect": [1, 1, 10, 10]},
        )
        annotation[NameObject("/AF")] = ArrayObject([ref])
    else:
        attach_to_last_page(writer, ref, location)
    assert zugferd.extract_xml_from_pdf(pdf_bytes(writer)) == xml


@pytest.mark.parametrize("missing", ["invoice_alias", "supplement_alias", "external_file"])
def test_null_optional_file_entries_do_not_invalidate_the_invoice(missing):
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    xml = b"<CrossIndustryInvoice/>"
    invoice = writer.add_attachment("factur-x.xml", xml).pdf_object
    supplement = writer.add_attachment("annex.pdf", b"Supplement").pdf_object
    names = writer.root_object["/Names"]["/EmbeddedFiles"]["/Names"]
    index = names.index(supplement.indirect_reference)
    del names[index - 1:index + 1]
    attach_to_last_page(writer, supplement.indirect_reference, "annotation")
    if missing == "external_file":
        supplement[NameObject("/EF")] = NullObject()
    else:
        spec = invoice if missing == "invoice_alias" else supplement
        spec["/EF"][NameObject("/UF")] = NullObject()
    assert zugferd.extract_xml_from_pdf(pdf_bytes(writer)) == xml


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
