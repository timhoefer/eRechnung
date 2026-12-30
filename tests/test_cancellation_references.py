"""A second negative entry cannot reverse a cancellation."""
import csv
import io
import json

import pytest
from helpers import confirmed_post, export_invoice
from lxml import html
from test_invoice_inputs import injected, preserved
from test_issuer_profiles import FORM, SELLER, add_issuer
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app
import archive_management


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
@pytest.mark.parametrize("tax,discount", [("kleinunternehmer", "0"), ("de_19", "100")])
def test_cancellation_csv_never_negates_zero(client, profile, tax, discount):
    fields = dict(FORM, number="ORIG", profile=profile, tax_treatment=tax,
                  discount=discount, discount_type="pct")
    assert export_invoice(client, data=fields).status_code == 200
    cancellation = dict(fields, number="STORNO", doc_type="381", correction_source="Invoice_ORIG.pdf")
    assert export_invoice(client, data=cancellation).status_code == 200
    for language, delimiter, zero, amount in [("de", ";", "0,00", "100,00"), ("en", ",", "0.00", "100.00")]:
        client.set_cookie("lang", language)
        response = client.get("/export/csv")
        assert response.status_code == 200
        _, original, reversal = csv.reader(io.StringIO(response.data.decode("utf-8-sig")), delimiter=delimiter)
        assert reversal[0] == "STORNO" and reversal[14] == original[0] == "ORIG"
        total = amount if discount == "0" else zero
        negative = "-" + total if discount == "0" else zero
        assert original[7:12] == [total, zero, total, zero, total]
        assert reversal[7:12] == [negative, zero, negative, zero, negative]


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_cancellation_rejects_another_cancellation_but_allows_correction(client, profile):
    base = dict(FORM, profile=profile)
    assert export_invoice(client, data=base).status_code == 200
    fields = dict(base, doc_type="381", number="CN-01", correction_source=f"Invoice_{FORM['number']}.pdf")
    assert export_invoice(client, data=fields).status_code == 200
    records = injected(client.get("/"), "REF_INVOICES")
    first = next(row for row in records if row["number"] == "CN-01")
    assert first["is_cancellation"] and "381" not in first
    assert client.get(first["384"]).status_code == 200
    original = next(row for row in records if row["number"] == FORM["number"])
    assert "381" in original and "384" in original

    def snapshot():
        return app.SELLER_FILE.read_bytes(), {p.name: p.read_bytes() for p in app.OUTPUT_DIR.iterdir() if p.is_file()}

    before = snapshot()
    link = {"correction_source": "Invoice_CN-01.pdf", "doc_type": "381"}
    assert client.get("/", query_string=link).status_code == 422
    assert confirmed_post(client, "/generate", data=dict(base, number="CN-02", **link)).status_code == 422
    manual = dict(base, number="CN-02", ref_number=" CN-01 ", doc_type="381")
    response = export_invoice(client, data=manual)
    errors = preserved(response, {"ref_number": manual["ref_number"]})
    assert errors[0]["field"] == "ref_number"
    assert snapshot() == before
    journal = client.get("/export/csv")
    assert journal.status_code == 200
    rows = list(csv.DictReader(io.StringIO(journal.data.decode("utf-8-sig")), delimiter=";"))
    assert {row["Nummer"]: row["Brutto"] for row in rows} == {FORM["number"]: "119,00", "CN-01": "-119,00"}
    assert export_invoice(client, data=dict(base, number="ADJ-01", doc_type="384",
                                            correction_source=link["correction_source"])).status_code == 200


def test_known_cancellation_is_scoped_to_issuer_and_retired_menu(client, fast_generation):
    issuer, folder = add_issuer(client)
    (folder / "seller.json").write_text(json.dumps(SELLER))
    fields = dict(FORM, issuer=issuer, number="CANCEL", ref_number="EXTERNAL", doc_type="381")
    assert export_invoice(client, data=fields).status_code == 200
    assert confirmed_post(client, "/issuers/delete", data={"issuer": issuer, "confirm": "delete"}).json["ok"]
    page = html.fromstring(client.get("/settings/panel", query_string={"issuer": issuer, "year": "all"}).data)
    links = page.xpath('//a[contains(@href,"correction_source=Invoice_CANCEL.pdf")]/@href')
    assert len(links) == 1 and "doc_type=384" in links[0]
    assert client.get(links[0]).status_code == 200
    other = dict(FORM, issuer="default", number="CN-2", ref_number="CANCEL", doc_type="381")
    assert export_invoice(client, data=other).status_code == 200


def test_identical_retry_of_an_existing_cancellation_does_not_create_a_new_one(client, fast_generation):
    first = dict(FORM, doc_type="381", number="CN-02", ref_number="CN-01")
    assert export_invoice(client, data=first).status_code == 200
    assert export_invoice(client, data=dict(first, number="CN-01", ref_number="EXTERNAL")).status_code == 200
    before = {p.name: p.read_bytes() for p in app.OUTPUT_DIR.iterdir() if p.is_file()}
    assert export_invoice(client, data=first).status_code == 200
    assert {p.name: p.read_bytes() for p in app.OUTPUT_DIR.iterdir() if p.is_file()} == before


def test_reference_arriving_while_rendering_is_rechecked_before_publication(client, fast_generation, monkeypatch, tmp_path):
    import invoice_generation

    first = dict(FORM, doc_type="381", number="CN-01", ref_number="EXTERNAL")
    assert export_invoice(client, data=first).status_code == 200
    files = [p.rename(tmp_path / p.name) for p in app.OUTPUT_DIR.glob("Invoice_CN-01.*")]
    assert len(files) >= 2
    original = invoice_generation.build_pdf

    def sync(*args, **kwargs):
        result = original(*args, **kwargs)
        for path in files:
            path.rename(app.OUTPUT_DIR / path.name)
        return result

    monkeypatch.setattr(invoice_generation, "build_pdf", sync)
    before = app.SELLER_FILE.read_bytes()
    result = export_invoice(client, data=dict(first, number="CN-02", ref_number="CN-01"))
    assert result.status_code == 422
    assert not list(app.OUTPUT_DIR.glob("*CN-02*"))
    assert not (app.OUTPUT_DIR / ".archive-pending").exists()
    assert app.SELLER_FILE.read_bytes() == before


def test_inconsistent_metadata_is_a_conflict_before_cancellation_rules(client, fast_generation):
    assert export_invoice(client, data=FORM).status_code == 200
    path = next(app.OUTPUT_DIR.glob("Invoice_*.json"))
    data = json.loads(path.read_bytes())
    data["invoice"]["doc_type"] = "381"
    path.write_text(json.dumps(data))
    query = {"correction_source": path.with_suffix(".pdf").name, "doc_type": "381"}
    assert client.get("/", query_string=query).status_code == 409


def test_absent_picker_summary_cannot_authorize_another_cancellation(client, fast_generation, monkeypatch):
    first = dict(FORM, doc_type="381", number="CN-01", ref_number="EXTERNAL")
    assert export_invoice(client, data=first).status_code == 200
    monkeypatch.setattr(archive_management, "_summary_for_scan", lambda path, additions: None)
    assert not injected(client.get("/"), "REF_INVOICES")
    result = export_invoice(client, data=dict(first, number="CN-02", ref_number="CN-01"))
    assert result.status_code == 422
    assert not list(app.OUTPUT_DIR.glob("*CN-02*"))
