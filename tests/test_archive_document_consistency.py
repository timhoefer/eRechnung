"""Archive rows and templates must describe the document actually on disk."""

import csv
import io
import json
from functools import lru_cache
from pathlib import Path

import pytest
from helpers import write_receipted_sidecar
from lxml import html
from pypdf import PdfReader
from test_archive_action_revisions import archive_row, issue
from test_invoice_inputs import injected
from test_invoice_revisions import SOURCE, begin, save
from test_issuer_profiles import FORM, SELLER, YEAR, add_issuer
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation
from test_review_regressions import seed_archive

import app
import invoice_documents
import invoice_journal
import validation_status
from invoice_archive import invoice_stems
from zugferd import TAX_TREATMENTS, build_xml


def assert_conflict(row, buyer):
    assert buyer not in row.text_content()
    assert buyer not in row.get("aria-label")
    assert not row.xpath('.//span[@class="arch-amt"]')
    assert not row.xpath('.//span[@class="arch-validation valid"]')
    assert not row.xpath('.//a[@data-load-invoice]')
    assert not row.xpath('.//form[@class="archive-revise-form"]')
    assert row.xpath('.//input[@data-archive-entry and @disabled]')
    assert row.xpath('.//td[@class="arch-buyer"]//span[@class="hint" and normalize-space()]')


def assert_template_blocked(client, filename):
    # A direct request has no revision token that would catch a later file change.
    response = client.get("/", query_string={"from": filename})
    assert response.status_code == 409
    assert "window.DRAFT" not in response.text


def csv_rows(response):
    assert response.status_code == 200 and response.mimetype == "text/csv"
    return list(csv.DictReader(io.StringIO(response.data.decode("utf-8-sig")), delimiter=";"))


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
@pytest.mark.parametrize("language,old,new", [("en", "non_eu", "eu_reverse"), ("de", "eu_reverse", "non_eu")])
def test_reverse_charge_revision_checks_treatment_even_with_equal_code_rate_and_totals(
    client, fast_generation, profile, language, old, new,
):
    fields = dict(profile=profile, language=language, buyer_country="AT", buyer_vat_id="ATU12345678")
    issue(client, tax_treatment=old, **fields)
    pdf, = app.OUTPUT_DIR.glob("*.pdf")
    sidecar = pdf.with_suffix(".json")
    previous = sidecar.read_bytes()
    before, = csv_rows(client.get("/export/csv"))
    assert before["Behandlung"] == TAX_TREATMENTS[old]["label"]["de"]
    assert save(client, begin(client, source=pdf.name), tax_treatment=new, **fields).status_code == 200
    current = sidecar.read_bytes()
    after, = csv_rows(client.get("/export/csv"))
    assert after == dict(before, Behandlung=TAX_TREATMENTS[new]["label"]["de"])

    sidecar.write_bytes(previous)
    assert_template_blocked(client, pdf.name)
    for response in (
        client.get("/export/csv"),
        client.get("/export/csv", query_string={"file": pdf.name}),
        client.get("/export/csv?to=2000-01-01"),
        client.post("/export/csv", json={"entries": [["default", pdf.name]]}),
    ):
        assert response.status_code == 409 and "Content-Disposition" not in response.headers
    assert sidecar.read_bytes() == previous
    sidecar.write_bytes(current)
    assert csv_rows(client.get("/export/csv")) == [after]


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
@pytest.mark.parametrize("conflict", ["receipt", "legacy", "amount"])
def test_select_all_excludes_conflicts_on_every_page_of_filtered_archive(client, fast_generation, profile, conflict):
    issue(client, profile=profile)
    pdf = app.OUTPUT_DIR / SOURCE
    sidecar = pdf.with_suffix(".json")
    if conflict == "legacy":
        data = json.loads(sidecar.read_bytes())
        del data["_archive"]
        app._write_json(sidecar, data)
    issue(client, number="OLD", issue_date=f"{YEAR-1}-12-01", due_date=f"{YEAR-1}-12-15")
    issuer, directory = add_issuer(client)
    app._write_json(directory / "seller.json", dict(SELLER, name="Second Company"))
    issue(client, issuer=issuer)
    seed_archive(100)

    def candidates(page, **filters):
        query = {"page": page, "sort": "number", "year": YEAR, "issuer": "default"} | filters
        response = client.get("/settings/panel", query_string=query)
        doc = html.fromstring(response.data)
        entries = json.loads(doc.xpath("//script[@data-archive-candidates]/text()")[0])
        selected = {(owner, name, revision) for owner, name, _, revision in entries}
        for box in doc.xpath("//input[@data-archive-entry]"):
            assert (tuple(json.loads(box.get("value"))) in selected) == ("disabled" not in box.attrib)
        return entries

    valid = candidates(1)
    assert len(valid) == 101 and valid[-1][:3] == ["default", SOURCE, f"{YEAR}-Q4"]
    target = pdf if conflict == "receipt" else sidecar
    original = target.read_bytes()
    if conflict == "amount":
        # A receipt alone cannot guarantee that an old amount is still calculable.
        data = json.loads(sidecar.read_bytes())
        data["items"][0]["unit_price"] = "1e100"
        write_receipted_sidecar(pdf, data)
    elif conflict == "legacy":
        data["items"][0]["unit_price"] = "900"
        app._write_json(sidecar, data)
    else:
        # A cosmetic change leaves the XML exportable, but the row no longer matches its receipt.
        pdf.write_bytes(original + b"\n% annotation\n")
        assert len(csv_rows(client.get("/export/csv", query_string={"file": SOURCE}))) == 1
    for page in (1, 2):
        entries = candidates(page)
        assert entries == valid[:-1]
        rows = csv_rows(client.post("/export/csv", json={
            "entries": [[owner, name, revision] for owner, name, _, revision in entries],
        }))
        assert {row["Nummer"] for row in rows} == {f"TEST-{index:04d}" for index in range(100)}
    assert len(candidates(1, issuer="all")) == 101
    assert len(candidates(1, year="all")) == 101
    target.write_bytes(original)
    assert len(candidates(1)) == len(candidates(2)) == 101


@pytest.mark.parametrize("legacy", [True, False])
def test_page_change_only_rereads_overflow_and_changed_documents(client, monkeypatch, legacy):
    # Exercise a scan one row larger than the caches without writing thousands of invoices.
    monkeypatch.setattr(validation_status, "ARCHIVE_CACHE_ROWS", 100)
    monkeypatch.setattr(invoice_documents, "_legacy_record",
                        lru_cache(100)(invoice_documents._legacy_record.__wrapped__))
    monkeypatch.setattr(validation_status, "_digest",
                        lru_cache(200)(validation_status._digest.__wrapped__))
    seed_archive(101)
    if not legacy:
        for pdf in app.OUTPUT_DIR.glob("*.pdf"):
            data = json.loads(pdf.with_suffix(".json").read_bytes())
            data["invoice"]["profile"] = "xrechnung"
            pdf.with_suffix(".xml").write_bytes(build_xml(data))
            write_receipted_sidecar(pdf, data)

    reads = []
    original = Path.open

    def counted(path, *args, **kwargs):
        if path.parent == app.OUTPUT_DIR and path.suffix in {".pdf", ".xml"}:
            reads.append(path)
        return original(path, *args, **kwargs)

    def candidates(page):
        response = client.get("/settings/panel", query_string={"page": page, "sort": "number"})
        entries = json.loads(html.fromstring(response.data).xpath("//script[@data-archive-candidates]/text()")[0])
        return [app.OUTPUT_DIR / entry[1] for entry in entries]

    monkeypatch.setattr(Path, "open", counted)
    documents = candidates(1)
    assert len(documents) == 101
    overflow = documents[-1]
    for page in (2, 1):
        reads.clear()
        assert candidates(page) == documents
        assert sorted(reads) == ([overflow] if legacy else [overflow, overflow.with_suffix(".xml")])
    for document in (documents[0], overflow):
        document.write_bytes(b"partial sync")
    assert candidates(2) == documents[1:-1]


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_prior_sidecar_cannot_supply_a_newer_document(client, profile):
    issue(client, profile=profile)
    pdf = app.OUTPUT_DIR / SOURCE
    sidecar = pdf.with_suffix(".json")
    previous = sidecar.read_bytes()
    assert "EUR 119,00" in archive_row(client).text_content()
    assert save(client, begin(client), profile=profile, unit_price="200", buyer_name="New Studio").status_code == 200
    assert "238.00" in PdfReader(pdf).pages[0].extract_text()
    current = sidecar.read_bytes()

    # Simulate the old metadata arriving alongside the new document and validation.
    sidecar.write_bytes(previous)
    assert client.get("/export/csv").status_code == 409
    assert_template_blocked(client, pdf.name)
    conflict = archive_row(client)
    assert_conflict(conflict, FORM["buyer_name"])
    # The independent history is still accessible for recovery.
    history = conflict.xpath('.//a[@data-archive-history]/@href')[0]
    assert client.get(history).status_code == 200

    # A complete sync should repair the view without restarting the app.
    sidecar.write_bytes(current)
    row = archive_row(client)
    assert "EUR 238,00" in row.text_content() and "New Studio" in row.text_content()
    assert row.xpath('.//span[@class="arch-validation valid"]')
    url = row.xpath('.//a[@data-load-invoice and contains(@href, "from=")]/@href')[0]
    draft = injected(client.get(url), "DRAFT")
    assert draft["buyer"]["name"] == "New Studio"
    assert draft["items"][0]["unit_price"] == "200"
    assert client.get("/export/csv").status_code == 200


@pytest.mark.parametrize(("profile", "changed"), [
    ("en16931", ".pdf"),
    ("xrechnung", ".xml"),
    ("xrechnung", ".pdf"),
])
def test_document_change_invalidates_cached_row_without_metadata_change(client, fast_generation, profile, changed):
    issue(client, profile=profile)
    pdf = app.OUTPUT_DIR / SOURCE
    document = pdf.with_suffix(changed)
    original = document.read_bytes()
    assert "EUR 119,00" in archive_row(client).text_content()
    document.write_bytes(original + b"\n")
    assert_conflict(archive_row(client), FORM["buyer_name"])
    assert_template_blocked(client, pdf.name)
    document.write_bytes(original)
    assert "EUR 119,00" in archive_row(client).text_content()


def test_standalone_xrechnung_can_supply_a_template_without_view_copy(client, fast_generation):
    issue(client, profile="xrechnung")
    pdf = app.OUTPUT_DIR / SOURCE
    xml = pdf.with_suffix(".xml")
    pdf.unlink()
    row = archive_row(client)
    assert row.get("data-preview-type") == "xml"
    assert "EUR 119,00" in row.text_content()
    response = client.get("/", query_string={"from": xml.name})
    assert injected(response, "DRAFT")["items"][0]["unit_price"] == FORM["unit_price"]
    xml.write_bytes(xml.read_bytes() + b"\n")
    assert_template_blocked(client, xml.name)
    assert_conflict(archive_row(client), FORM["buyer_name"])


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_warm_legacy_row_rechecks_documents_and_template_uses_fresh_bytes(client, fast_generation, monkeypatch, profile):
    issue(client, profile=profile)
    pdf = app.OUTPUT_DIR / SOURCE
    primary = pdf.with_suffix(".xml") if profile == "xrechnung" else pdf
    sidecar = pdf.with_suffix(".json")
    data = json.loads(sidecar.read_bytes())
    del data["_archive"]
    app._write_json(sidecar, data)
    original = primary.read_bytes()
    read, reads = Path.read_bytes, []

    def counted(path):
        if path == primary:
            reads.append(path)
        return read(path)

    monkeypatch.setattr(Path, "read_bytes", counted)
    for _ in range(2):
        assert "EUR 119,00" in archive_row(client).text_content()
    assert len(reads) == 1
    assert client.get("/", query_string={"from": pdf.name}).status_code == 200
    assert len(reads) == 2

    data["items"][0]["unit_price"] = "200"
    app._write_json(sidecar, data)
    assert_conflict(archive_row(client), FORM["buyer_name"])
    assert_template_blocked(client, pdf.name)
    data["items"][0]["unit_price"] = "100"
    app._write_json(sidecar, data)
    primary.write_bytes(b"partial sync")
    assert_conflict(archive_row(client), FORM["buyer_name"])
    assert_template_blocked(client, pdf.name)
    primary.write_bytes(original)
    assert "EUR 119,00" in archive_row(client).text_content()


def test_sidecar_changes_outside_summary_invalidate_receipt(client, fast_generation):
    issue(client)
    pdf = app.OUTPUT_DIR / SOURCE
    assert "EUR 119,00" in archive_row(client).text_content()
    sidecar = pdf.with_suffix(".json")
    data = json.loads(sidecar.read_bytes())
    data["items"][0]["description"] = "Description from another version"
    app._write_json(sidecar, data)
    assert_conflict(archive_row(client, "/settings/panel?year=unknown"), FORM["buyer_name"])
    assert_template_blocked(client, pdf.name)


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_receipt_without_issuer_only_belongs_to_default_issuer(client, fast_generation, profile):
    issue(client, profile=profile)
    issuer, directory = add_issuer(client)
    document = app.OUTPUT_DIR / SOURCE
    if profile == "xrechnung":
        document.unlink()
        document = document.with_suffix(".xml")
    data = json.loads(document.with_suffix(".json").read_bytes())
    del data["issuer_id"]
    app._write_json(document.with_suffix(".json"), data)
    assert client.get("/", query_string={"issuer": "default", "from": document.name}).status_code == 200
    assert client.get("/export/csv?issuer=all").status_code == 200

    copy = directory / "output" / document.name
    copy.write_bytes(document.read_bytes())
    app._write_json(copy.with_suffix(".json"), data)
    assert_conflict(archive_row(client, f"/settings/panel?issuer={issuer}&year=unknown"), FORM["buyer_name"])
    assert client.get("/", query_string={"issuer": issuer, "from": copy.name}).status_code == 409
    assert injected(client.get("/", query_string={"issuer": issuer}), "REF_INVOICES") == []
    assert client.get("/export/csv?issuer=default").status_code == 200
    for response in (
        client.get("/export/csv?issuer=all"),
        client.get(f"/export/csv?issuer={issuer}"),
        client.get("/export/csv", query_string={"issuer": issuer, "file": copy.name}),
        client.post("/export/csv?issuer=all", json={"entries": [["default", document.name], [issuer, copy.name]]}),
    ):
        assert response.status_code == 409 and "Content-Disposition" not in response.headers
        assert response.mimetype != "text/csv"


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
@pytest.mark.parametrize("forged_id", [None, "default"])
def test_secondary_receipt_copied_to_default_cannot_duplicate_csv(client, fast_generation, profile, forged_id):
    issuer, directory = add_issuer(client)
    app._write_json(directory / "seller.json", dict(SELLER, name="Second Company"))
    issue(client, issuer=issuer, profile=profile, issue_date="2001-08-15", due_date="2001-08-30")
    local = directory / "output" / SOURCE
    if profile == "xrechnung":
        local = local.with_suffix(".xml")
    copy = app.OUTPUT_DIR / local.name
    copy.write_bytes(local.read_bytes())
    data = json.loads(local.with_suffix(".json").read_bytes())
    if forged_id is None:
        del data["issuer_id"]
    else:
        data["issuer_id"] = forged_id
    data["_archive"]["created_at"] = "2001-08-15T12:00:00+00:00"
    app._write_json(copy.with_suffix(".json"), data)

    row = archive_row(client, "/settings/panel?issuer=default&year=unknown")
    assert_conflict(row, FORM["buyer_name"])
    assert "2001-Q3" not in row.xpath(".//input[@data-archive-entry]/@data-quarter")
    assert "2001-08-15" not in row.text_content()
    assert_template_blocked(client, copy.name)
    assert injected(client.get("/?issuer=default"), "REF_INVOICES") == []
    assert client.get(f"/export/csv?issuer={issuer}").status_code == 200
    for response in (
        client.get("/export/csv?issuer=all"),
        client.get("/export/csv?issuer=default"),
        client.post("/export/csv?issuer=all", json={"entries": [["default", copy.name]]}),
    ):
        assert response.status_code == 409 and "Content-Disposition" not in response.headers


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_foreign_sidecar_cannot_supply_an_archive_date(client, fast_generation, profile):
    issuer, directory = add_issuer(client)
    issue(client, profile=profile)
    original = app.OUTPUT_DIR / SOURCE
    if profile == "xrechnung":
        original = original.with_suffix(".xml")
    copy = directory / "output" / original.name
    copy.write_bytes(original.read_bytes())
    data = json.loads(original.with_suffix(".json").read_bytes())
    data["_archive"]["created_at"] = "2001-08-15T12:00:00+00:00"
    app._write_json(copy.with_suffix(".json"), data)
    row = archive_row(client, f"/settings/panel?issuer={issuer}&year=unknown")
    assert_conflict(row, FORM["buyer_name"])
    assert "2001-Q3" not in row.xpath(".//input[@data-archive-entry]/@data-quarter")
    assert "2001-08-15" not in row.text_content()


@pytest.mark.parametrize("with_receipt", [False, True])
def test_invalid_xml_metadata_cannot_supply_a_timestamp(client, fast_generation, with_receipt):
    issue(client, profile="xrechnung")
    document = app.OUTPUT_DIR / SOURCE
    document.unlink()
    sidecar = document.with_suffix(".json")
    data = json.loads(sidecar.read_bytes())
    del data["buyer"]
    if not with_receipt:
        del data["_archive"]
    else:
        data["_archive"]["created_at"] = "2001-08-15T12:00:00+00:00"
    app._write_json(sidecar, data)
    row = archive_row(client, "/settings/panel?year=unknown")
    assert row.xpath(".//input[@data-archive-entry and @disabled]")
    assert "2001-Q3" not in row.xpath(".//input[@data-archive-entry]/@data-quarter")
    assert "2001-08-15" not in row.text_content()


@pytest.mark.parametrize("twin", ["wrong_id", "foreign", "missing_sidecar", "legacy_copy", "wrong_number"])
@pytest.mark.parametrize("number", [FORM["number"], "TR-1/02"])
def test_unusable_twin_never_selects_the_other_buyer(client, fast_generation, tmp_path, twin, number):
    issue(client, language="de", buyer_name="First Customer", number=number)
    directory = app.OUTPUT_DIR
    first, second = (directory / (stem + ".pdf") for stem in invoice_stems(number))
    assert invoice_journal.document_record(first, first.read_bytes())["buyer"] == "First Customer"
    assert [row["number"] for row in injected(client.get("/"), "REF_INVOICES")] == [number]
    if twin == "foreign":
        issuer, profile = add_issuer(client)
        app._write_json(profile / "seller.json", dict(SELLER, name="Second Company"))
        issue(client, issuer=issuer, buyer_name="Second Customer", number=number)
        for path in (profile / "output").glob(second.stem + ".*"):
            (directory / path.name).write_bytes(path.read_bytes())
    else:
        saved = tmp_path / "saved"
        saved.mkdir()
        for path in directory.glob(first.stem + ".*"):
            path.rename(saved / path.name)
        issue(client, language="en", buyer_name="Second Customer", number=number)
        for path in saved.iterdir():
            path.rename(directory / path.name)
        sidecar = second.with_suffix(".json")
        if twin in {"wrong_id", "wrong_number"}:
            data = json.loads(sidecar.read_bytes())
            if twin == "wrong_id":
                data["issuer_id"] = "e" * 32
            else:
                data["invoice"]["number"] = "TR-103"
            app._write_json(sidecar, data)
        else:
            sidecar.unlink()
    assert invoice_journal.document_record(second, second.read_bytes())["buyer"] == "Second Customer"
    if twin == "legacy_copy":
        second.rename(second.with_stem(second.stem + " (2)"))
    assert client.get("/export/csv?issuer=default").status_code == 409
    assert injected(client.get("/?issuer=default"), "REF_INVOICES") == []
    row = archive_row(client, "/settings/panel?issuer=default&year=all")
    assert row.xpath('.//a[contains(@href, "correction_source=")]')


def test_receiptless_legacy_invoice_can_belong_to_an_additional_issuer(client, fast_generation):
    issuer, directory = add_issuer(client)
    app._write_json(directory / "seller.json", dict(SELLER, name="Other Company"))
    issue(client, issuer=issuer)
    sidecar = (directory / "output" / SOURCE).with_suffix(".json")
    data = json.loads(sidecar.read_bytes())
    del data["_archive"], data["issuer_id"]
    app._write_json(sidecar, data)
    assert FORM["buyer_name"] in archive_row(client, f"/settings/panel?issuer={issuer}").text_content()
    assert client.get("/", query_string={"issuer": issuer, "from": SOURCE}).status_code == 200
    assert client.get("/export/csv?issuer=all").status_code == 200


def test_standalone_template_checks_explicit_issuer(client):
    sidecar = (app.OUTPUT_DIR / SOURCE).with_suffix(".json")
    data = {"issuer_id": "a" * 32, "invoice": {"number": "OLD"}, "items": []}
    app._write_json(sidecar, data)
    assert_template_blocked(client, SOURCE)
    del data["issuer_id"]
    app._write_json(sidecar, data)
    assert injected(client.get("/", query_string={"from": SOURCE}), "DRAFT")["invoice"]["number"] == "OLD"
