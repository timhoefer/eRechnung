"""Revision commits must preserve interrupted publications for retry."""
from pathlib import Path

import pytest
from helpers import export_invoice
from test_invoice_revisions import SOURCE, begin, save
from test_issuer_profiles import FORM
from test_issuer_profiles import client as client

import app
import invoice_revisions as revisions


@pytest.mark.parametrize("stage", ["normal", "closing", "rehashing", "after_xml_read"])
def test_xml_goes_offline_during_revision(client, monkeypatch, tmp_path, stage):
    fields = dict(FORM, profile="xrechnung")
    assert export_invoice(client, data=fields).status_code == 200
    output = app.OUTPUT_DIR
    pdf = output / SOURCE
    xml = pdf.with_suffix(".xml")
    original_xml = xml.read_bytes()
    pending = output / ".archive-pending"
    offline = tmp_path / xml.name
    url = begin(client)
    rename = Path.rename
    read = Path.read_bytes

    def during_close(path, target):
        if path == pending:
            rename(xml, offline)
        return rename(path, target)

    def during_hash(path):
        # Distinguish the final history check from preflight by checking
        # that the revised files have already been published.
        journal = pending if pending.exists() else output / ".archive-completed"
        raw = read(path)
        if (stage == "rehashing" and path.name == SOURCE and path.parent.parent.parent == output / ".versions"
                and pdf.exists() and (journal / SOURCE).exists() and read(pdf) == read(journal / SOURCE)
                and xml.exists() and read(xml) != original_xml):
            rename(xml, offline)
        if stage == "after_xml_read" and path == xml and journal.name == ".archive-completed" and journal.exists():
            rename(xml, offline)
        return raw

    with monkeypatch.context() as patch:
        if stage == "closing":
            patch.setattr(Path, "rename", during_close)
        if stage in {"rehashing", "after_xml_read"}:
            patch.setattr(Path, "read_bytes", during_hash)
        first = save(client, url, profile="xrechnung", description="Updated")
    if stage != "normal":
        assert offline.is_file() and original_xml != offline.read_bytes()
        assert (first.status_code, xml.exists(), (pending / xml.name).exists()) == (409, False, True)
        assert (pending / xml.name).read_bytes() == offline.read_bytes()
        again = save(client, url, profile="xrechnung", description="Updated")
        assert again.status_code == 200
        assert xml.read_bytes() == offline.read_bytes()
    else:
        assert first.status_code == 200
    assert xml.read_bytes() != original_xml
    assert len(revisions.versions(output, SOURCE)) == 1
    assert not pending.exists()


@pytest.mark.parametrize("extension", [".xml", ".csv"])
def test_late_arrival_survives_revision_commit_and_retry(client, monkeypatch, tmp_path, extension):
    assert export_invoice(client, data=dict(FORM, profile="xrechnung")).status_code == 200
    output = app.OUTPUT_DIR
    pending = output / ".archive-pending"
    target = (output / SOURCE).with_suffix(extension)
    url = begin(client)
    rename = Path.rename

    def sync(path, destination):
        result = rename(path, destination)
        if path == pending:
            # A different document appears before the journal can be removed.
            if target.exists():
                rename(target, tmp_path / target.name)
            target.write_bytes(b"Concurrent arrival")
        return result

    def retry():
        return save(client, url, profile="xrechnung", description="Updated")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", sync)
        assert retry().status_code == 409
    assert (pending / SOURCE).is_file()
    assert target.read_bytes() == b"Concurrent arrival"
    target.rename(tmp_path / "set-aside")
    assert retry().status_code == 200
    assert len(revisions.versions(output, SOURCE)) == 1
    assert not pending.exists()


def test_stale_csv_arrives_during_last_pdf_read(client, monkeypatch, tmp_path):
    assert export_invoice(client, data=dict(FORM)).status_code == 200
    output = app.OUTPUT_DIR
    pdf = output / SOURCE
    csv = pdf.with_suffix(".csv")
    url = begin(client)
    read = Path.read_bytes

    def sync(path):
        content = read(path)
        if path == pdf and (output / ".archive-completed").exists() and not csv.exists():
            csv.write_bytes(b"Concurrent arrival")
        return content

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", sync)
        assert save(client, url, description="Updated").status_code == 409
    assert (output / ".archive-pending" / SOURCE).is_file()
    assert csv.read_bytes() == b"Concurrent arrival"
    csv.rename(tmp_path / csv.name)
    assert save(client, url, description="Updated").status_code == 200
    assert len(revisions.versions(output, SOURCE)) == 1
