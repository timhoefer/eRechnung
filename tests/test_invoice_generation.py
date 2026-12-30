"""Exercise the reviewed export without a Flask request or a production archive."""
import json

import pytest
from helpers import pdf_with_xml
from test_xml import make_data

import document_validation
import invoice_generation as generation
import validation_status
import zugferd
from invoice_archive import ArchiveError, archive_row_revision, data_lock
from issuer_store import issuer_scope


@pytest.fixture
def reviewed(tmp_path, monkeypatch):
    data = make_data()
    data["buyer"]["reference"] = "ORDER-1"
    issuer = "a" * 32
    folder = tmp_path / "issuers" / issuer
    output = folder / "output"
    output.mkdir(parents=True)
    seller = folder / "seller.json"
    seller.write_text(json.dumps(data["seller"]))
    target = generation.ArchiveTarget(
        issuer=issuer, output=output, seller_file=seller, lock_directory=tmp_path,
        expected_seller=data["seller"], expected_output_scope=issuer_scope(folder),
    )
    monkeypatch.setattr(document_validation, "validation_ruleset", lambda: "rules-1")
    monkeypatch.setattr(zugferd, "_run_schematron", lambda path, xml: ([], []))
    monkeypatch.setattr(generation, "build_pdf", lambda html, xml: pdf_with_xml(xml))
    monkeypatch.setattr(generation, "render_html_pdf", lambda html: pdf_with_xml(None))
    with data_lock(tmp_path):
        yield data, target


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_profile_owns_the_checked_document_on_export_and_retry(reviewed, profile):
    data, target = reviewed
    data["invoice"]["profile"] = profile
    receipt = generation.export_invoice(data, "<p>Example</p>", target, reuse_only=False)
    assert not receipt.reused and not receipt.validation_save_failed
    pdf = target.output / receipt.filename
    checked = pdf.with_suffix(".xml") if profile == "xrechnung" else pdf
    assert receipt.xml_filename == (checked.name if profile == "xrechnung" else None)
    assert validation_status.read(checked, "rules-1", profile)["state"] == "valid"
    assert receipt.archive_revision == archive_row_revision(pdf, target.issuer)
    assert json.loads(pdf.with_suffix(".json").read_bytes())["issuer_id"] == target.issuer
    assert "issuer_id" not in data

    before = {path: path.read_bytes() for path in target.output.iterdir()}
    retry = generation.export_invoice(data, "<p>Another rendering</p>", target, reuse_only=True)
    assert retry.reused and retry.archive_revision == receipt.archive_revision
    assert {path: path.read_bytes() for path in target.output.iterdir()} == before


@pytest.mark.parametrize("change,code", [
    ("retry_only", "retry_missing"), ("seller", "stale_seller"), ("folder", "changed_archive"),
])
def test_reviewed_guards_prevent_publication(reviewed, change, code):
    data, target = reviewed
    if change == "seller":
        target.seller_file.write_text(json.dumps(dict(data["seller"], name="Changed company")))
    elif change == "folder":
        target.output.rename(target.output.with_name("previous"))
        target.output.mkdir()
    before = target.seller_file.read_bytes()
    with pytest.raises(ArchiveError) as failure:
        generation.export_invoice(data, "<p>Example</p>", target, reuse_only=change == "retry_only")
    assert failure.value.code == code
    assert not list(target.output.iterdir())
    assert target.seller_file.read_bytes() == before


def test_rules_changing_during_render_keep_the_invoice_without_a_stale_check(reviewed, monkeypatch):
    data, target = reviewed

    def render(html, xml):
        monkeypatch.setattr(document_validation, "validation_ruleset", lambda: "rules-2")
        return pdf_with_xml(xml)

    monkeypatch.setattr(generation, "build_pdf", render)
    receipt = generation.export_invoice(data, "<p>Example</p>", target, reuse_only=False)
    pdf = target.output / receipt.filename
    assert receipt.validation_save_failed and pdf.is_file()
    assert not validation_status.receipt_path(pdf).exists()
    assert json.loads(target.seller_file.read_bytes())["last_invoice_number"] == data["invoice"]["number"]
