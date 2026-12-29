"""Recover full and interrupted writes in isolated, fictional invoice stores."""
import errno
import json
from pathlib import Path

import pytest
from helpers import export_invoice
from lxml import html
from test_invoice_revisions import SOURCE, begin, save
from test_issuer_profiles import FORM, SELLER, YEAR, add_issuer, number_on_page
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app
import invoice_archive as archive
import invoice_revisions as revisions


def bundle(output):
    """Include the original receipt in JSON, exclude disposable validation caches."""
    return {path.name: path.read_bytes() for path in output.iterdir()
            if path.suffix in {".pdf", ".json", ".xml"}}


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
@pytest.mark.parametrize("counter_saved", [False, True])
def test_retry_after_counter_write_failure_is_local_to_issuer(
        client, fast_generation, monkeypatch, profile, counter_saved):
    issuer, company = add_issuer(client)
    seller = company / "seller.json"
    output = company / "output"
    app._write_json(seller, dict(SELLER, name="Example Company"))
    assert export_invoice(client, data=FORM).status_code == 200
    first_seller, first_archive = app.SELLER_FILE.read_bytes(), bundle(app.OUTPUT_DIR)
    # Both issuers legitimately issue the same number to different customers.
    form = dict(FORM, profile=profile, issuer=issuer, buyer_name="Company customer")
    replace = archive.os.replace
    sync_dir = archive._sync_dir

    def fail_before_replace(source, target):
        if Path(target) == seller:
            raise OSError(errno.ENOSPC, "No room for the new counter")
        return replace(source, target)

    def fail_after_replace(directory):
        if directory == company:
            raise OSError(errno.EIO, "Counter replaced, but directory sync failed")
        return sync_dir(directory)

    with monkeypatch.context() as patch:
        if counter_saved:
            patch.setattr(archive, "_sync_dir", fail_after_replace)
        else:
            patch.setattr(archive.os, "replace", fail_before_replace)
        assert export_invoice(client, data=form).status_code == 409

    pending = output / ".archive-pending"
    assert (pending / "manifest.json").is_file()
    approved = bundle(output)
    expected = {SOURCE, Path(SOURCE).with_suffix(".json").name}
    if profile == "xrechnung":
        expected.add(Path(SOURCE).with_suffix(".xml").name)
    assert set(approved) == expected
    receipt = json.loads(approved[Path(SOURCE).with_suffix(".json").name])
    assert receipt["issuer_id"] == issuer and receipt["buyer"]["name"] == form["buyer_name"]
    assert not archive.archive_documents(output)
    assert json.loads(seller.read_bytes())["last_invoice_number"] == (
        FORM["number"] if counter_saved else SELLER["last_invoice_number"])
    assert not list(company.glob(".seller-*"))
    # Do not let a conflicting retry replace any already published payload.
    assert export_invoice(client, data=dict(form, unit_price="777")).status_code == 409
    assert export_invoice(client, data=form).status_code == 200
    assert not pending.exists() and bundle(output) == approved
    assert archive.archive_documents(output) == [output / SOURCE]
    assert json.loads(seller.read_bytes())["last_invoice_number"] == FORM["number"]
    assert number_on_page(client, issuer) == f"{YEAR}-012"
    assert app.SELLER_FILE.read_bytes() == first_seller and bundle(app.OUTPUT_DIR) == first_archive


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_partial_customer_write_after_export_keeps_receipt_and_original_contacts(
        client, fast_generation, monkeypatch, profile):
    contacts = [{"name": "Other client"}, {"name": FORM["buyer_name"], "city": "Bremen"}]
    app._write_json(app.CUSTOMERS_FILE, contacts)
    original = app.CUSTOMERS_FILE.read_bytes()
    form = dict(FORM, profile=profile)
    dump = json.dump
    partial_files = []

    def disk_full(data, stream, **kwargs):
        if isinstance(data, list) and Path(stream.name).parent == app.CUSTOMERS_FILE.parent:
            partial_files.append(Path(stream.name))
            stream.write('[{"name":')
            raise OSError(errno.ENOSPC, "Interrupted customer write")
        return dump(data, stream, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(app.json, "dump", disk_full)
        result = export_invoice(client, data=form)
    partial, = partial_files
    assert not partial.exists()
    assert result.status_code == 200 and SOURCE in result.text
    assert app.translate("de")["customer_save_after_export_failed"] in result.text
    assert app.CUSTOMERS_FILE.read_bytes() == original
    committed = bundle(app.OUTPUT_DIR)
    assert archive.archive_documents(app.OUTPUT_DIR) == [app.OUTPUT_DIR / SOURCE]
    assert number_on_page(client) == f"{YEAR}-012"
    # Retrying the same export may repair contacts, never consume a second number.
    assert export_invoice(client, data=form).status_code == 200
    assert bundle(app.OUTPUT_DIR) == committed and number_on_page(client) == f"{YEAR}-012"
    other, saved = app.load_customers()
    assert other == contacts[0] and saved["city"] == FORM["buyer_city"]


@pytest.mark.parametrize("old,new", [("en16931", "xrechnung"), ("xrechnung", "en16931")])
def test_revision_recovers_when_original_metadata_already_displaced(
        client, fast_generation, monkeypatch, old, new):
    assert export_invoice(client, data=dict(FORM, profile=old)).status_code == 200
    output = app.OUTPUT_DIR
    original = bundle(output)
    seller = app.SELLER_FILE.read_bytes()
    url = begin(client)
    metadata = (output / SOURCE).with_suffix(".json")
    rename = revisions._rename_exclusive

    def interrupt(source, target):
        if target == metadata:
            raise OSError(errno.ENOSPC, "No room for new metadata")
        return rename(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(revisions, "_rename_exclusive", interrupt)
        rejected = save(client, url, profile=new, description="Revised design")
        assert rejected.status_code == 409
    assert not metadata.exists() and not archive.archive_documents(output)
    # Resubmit from the error page. A separate GET of the old revision URL
    # cannot authorize a change while the original receipt is in the journal.
    form = html.fromstring(rejected.data).get_element_by_id("invoice-form")
    fields = dict(FORM, profile=new, description="Revised design")
    for key in ("issuer", "data_scope", "seller_revision", "revision_ticket"):
        fields[key] = form.xpath(f'./input[@name="{key}"]/@value')[0]
    assert client.post("/generate", data=fields).status_code == 200
    assert app.SELLER_FILE.read_bytes() == seller and number_on_page(client) == f"{YEAR}-012"
    assert not (output / ".archive-pending").exists()
    current, _ = revisions.snapshot(output, SOURCE, "default")
    assert current["invoice"]["profile"] == new and current["items"][0]["description"] == "Revised design"
    assert metadata.with_suffix(".xml").exists() == (new == "xrechnung")
    version, = revisions.versions(output, SOURCE)
    history = output / ".versions" / metadata.stem / version["id"]
    for name, blob in original.items():
        assert (history / name).read_bytes() == blob
