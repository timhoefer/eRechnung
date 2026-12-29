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
