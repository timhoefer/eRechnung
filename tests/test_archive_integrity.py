"""Stale adjustments, journal completeness, and recoverable archive operations."""
import json
import os
import shutil
from pathlib import Path

import pytest
from helpers import confirmed_post, export_invoice
from lxml import html
from test_invoice_inputs import injected
from test_invoice_revisions import SOURCE, begin, files, save
from test_issuer_profiles import FORM, YEAR
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app as m
import data_directory
import invoice_archive as archive
from validation_status import receipt_path


def adjustment(client, kind):
    context = {"issuer": "default", "correction_source": SOURCE, "doc_type": kind}
    page = html.fromstring(client.get("/", query_string=context).data)
    fields = dict(FORM, **context, number=f"{YEAR}-012", note="Keep my draft")
    for key in ("seller_revision", "correction_revision", "ref_number", "ref_date"):
        fields[key] = page.xpath(f'//*[@id="invoice-form"]//input[@name="{key}"]/@value')[0]
    return fields


@pytest.mark.parametrize("kind", ["381", "384"])
def test_adjustment_requires_review_after_original_was_revised(client, fast_generation, kind):
    assert export_invoice(client, data=FORM).status_code == 200
    fields = adjustment(client, kind)
    assert save(client, begin(client), issue_date=f"{YEAR}-10-07", unit_price="999").status_code == 200
    before = files(m.DATA_DIR)
    response = confirmed_post(client, "/generate", data=fields)
    assert response.status_code == 409
    assert files(m.DATA_DIR) == before
    restored = injected(response, "SUBMITTED_FORM")
    assert restored["note"] == ["Keep my draft"] and restored["unit_price"] == ["100"]
    assert "correction_revision" not in restored
    page = html.fromstring(response.data)
    checkbox = page.xpath('//*[@id="correction-conflict"]//input[@required and @type="checkbox"]')[0]
    assert "checked" not in checkbox.attrib and checkbox.get("value") != fields["correction_revision"]
    assert page.xpath('//input[@name="ref_date"]/@value') == [f"{YEAR}-10-07"]
    fields["correction_revision"] = checkbox.get("value")
    fields["unit_price"] = "999"
    assert confirmed_post(client, "/generate", data=fields).status_code == 200
    saved = json.loads((m.OUTPUT_DIR / f"Invoice_{YEAR}-012.json").read_bytes())
    assert saved["invoice"]["ref_date"] == f"{YEAR}-10-07"
    assert saved["invoice"]["doc_type"] == kind


@pytest.mark.parametrize("change", ["document", "folder", "missing-token"])
def test_adjustment_is_bound_to_the_actual_document_and_data_folder(client, fast_generation, tmp_path, change):
    assert export_invoice(client, data=FORM).status_code == 200
    fields = adjustment(client, "381")
    if change == "document":
        (m.OUTPUT_DIR / SOURCE).write_bytes(b"Different PDF")
    elif change == "folder":
        assert m.set_data_dir(str(tmp_path / "moved"))[0]
    else:
        del fields["correction_revision"]
    before = files(m.DATA_DIR)
    response = confirmed_post(client, "/generate", data=fields)
    assert response.status_code == 409 and files(m.DATA_DIR) == before


@pytest.mark.parametrize("extension", [".xml", ".json"])
def test_interrupted_correction_rechecks_source_before_recovery(client, fast_generation, monkeypatch, extension):
    assert export_invoice(client, data=dict(FORM, profile="xrechnung")).status_code == 200
    fields = adjustment(client, "384")
    target = m.OUTPUT_DIR / f"Invoice_{YEAR}-012.pdf"

    def offline(*args, **kwargs):
        raise OSError("Disk unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(archive, "_link_or_copy_checked", offline)
        assert confirmed_post(client, "/generate", data=fields).status_code == 409
    assert (m.OUTPUT_DIR / ".archive-pending/manifest.json").is_file()
    source = (m.OUTPUT_DIR / SOURCE).with_suffix(extension)
    original = source.read_bytes()
    if extension == ".json":
        record = json.loads(original)
        record["buyer"]["name"] = "Different customer"
        source.write_bytes(archive.canonical(record))
    else:
        source.write_bytes(b"<another-invoice/>")
    with pytest.raises(archive.ArchiveError) as error:
        archive.recover_archive(m.OUTPUT_DIR, m.SELLER_FILE)
    assert error.value.code == "revision_conflict"
    assert not target.exists() and not target.with_suffix(".json").exists()
    source.write_bytes(original)
    archive.recover_archive(m.OUTPUT_DIR, m.SELLER_FILE)
    assert target.is_file() and not (m.OUTPUT_DIR / ".archive-pending").exists()


def duplicate(source, suffix):
    copy = source.with_name(source.stem + suffix + ".pdf")
    for ext in (".pdf", ".json"):
        shutil.copyfile(source.with_suffix(ext), copy.with_suffix(ext))
    return copy


@pytest.mark.parametrize("suffix", [
    " (Studio's conflicted copy 2026-10-11)", " (In Konflikt stehende Kopie)", "-in-Konflikt", "_Konfliktkopie",
])
def test_sync_conflicts_are_reported_but_excluded_from_all_archive_selections(client, fast_generation, suffix):
    assert export_invoice(client, data=FORM).status_code == 200
    source = m.OUTPUT_DIR / SOURCE
    copy = duplicate(source, suffix)
    assert any(c["name"] == copy.name for c in data_directory.conflicts(m.BASE, m.DATA_DIR))
    assert archive.archive_documents(m.OUTPUT_DIR) == [source]
    assert archive.archived_number_files(m.OUTPUT_DIR, strict=True) == {
        FORM["number"]: [source.with_suffix(".json").name],
    }
    response = client.get("/export/csv")
    assert response.status_code == 200 and response.data.count(FORM["number"].encode()) == 1
    response = client.post("/export/csv", json={"entries": [["default", p.name] for p in (source, copy)]})
    assert response.status_code == 409


@pytest.mark.parametrize("number", ["2026-Konfliktkopie-01", "IN-KONFLIKT-02"])
@pytest.mark.parametrize("language,prefix", [("de", "Rechnung"), ("en", "Invoice")])
def test_real_invoice_number_containing_marker_is_never_hidden(client, fast_generation, number, language, prefix):
    assert export_invoice(client, data=dict(FORM, number=number, language=language)).status_code == 200
    pdf = m.OUTPUT_DIR / f"{prefix}_{number}.pdf"
    assert archive.archive_documents(m.OUTPUT_DIR) == [pdf]
    assert archive.archived_numbers(m.OUTPUT_DIR, strict=True) == {number}
    assert not data_directory.conflicts(m.BASE, m.DATA_DIR)
    assert number.encode() in client.get("/export/csv").data
    pdf.with_suffix(".json").unlink()
    assert archive.archive_documents(m.OUTPUT_DIR) == [pdf]
    assert archive.archived_numbers(m.OUTPUT_DIR, strict=True) == {number}
    assert injected(client.get("/"), "USED_NUMBERS") == [number]
    assert client.get("/export/csv").status_code == 409


def test_ambiguous_same_issuer_number_stops_range_and_selection_csv(client, fast_generation):
    assert export_invoice(client, data=FORM).status_code == 200
    source = m.OUTPUT_DIR / SOURCE
    copy = duplicate(source, " (2)")
    entries = [["default", p.name] for p in (source, copy)]
    for response in (client.get("/export/csv", headers={"X-Requested-With": "fetch"}),
                     client.post("/export/csv", json={"entries": entries})):
        assert response.status_code == 409
        assert "mehrfach" in response.json["message"]
    assert client.post("/export/csv", json={"entries": entries[:1]}).status_code == 200


def test_reference_picker_never_chooses_between_language_variants(client, fast_generation):
    assert export_invoice(client, data=FORM).status_code == 200
    source = m.OUTPUT_DIR / SOURCE
    alternate = m.OUTPUT_DIR / f'Rechnung_{FORM["number"]}.pdf'
    alternate.write_bytes(b"Another invoice")
    data = json.loads(source.with_suffix(".json").read_bytes())
    data["invoice"]["language"] = "de"
    data["buyer"]["name"] = "Other buyer"
    alternate.with_suffix(".json").write_bytes(archive.canonical(data))
    page = client.get("/")
    assert FORM["number"] in injected(page, "USED_NUMBERS")
    assert injected(page, "REF_INVOICES") == []


def test_range_requires_accounting_data_before_filtering_but_explicit_selection_is_scoped(client, fast_generation):
    assert export_invoice(client, data=FORM).status_code == 200
    assert export_invoice(client, data=dict(FORM, number=f"{YEAR}-012")).status_code == 200
    (m.OUTPUT_DIR / "foreign.pdf").write_bytes(b"unrelated file")
    assert client.get("/export/csv").status_code == 200
    (m.OUTPUT_DIR / SOURCE).with_suffix(".json").unlink()
    for year in (YEAR, YEAR + 1):
        response = client.get("/export/csv", query_string={"from": f"{year}-01-01"},
                              headers={"X-Requested-With": "fetch"})
        assert response.status_code == 409 and SOURCE in response.json["message"]
    selected = client.post("/export/csv", json={"entries": [["default", f"Invoice_{YEAR}-012.pdf"]]})
    assert selected.status_code == 200


@pytest.mark.parametrize("failure", ["xml-locked", "rollback-interrupted", "no-hard-links"])
def test_failed_delete_rolls_back_documents_csv_and_validation_receipts(client, fast_generation, monkeypatch, failure):
    assert export_invoice(client, data=dict(FORM, profile="xrechnung")).status_code == 200
    pdf = m.OUTPUT_DIR / SOURCE
    xml = pdf.with_suffix(".xml")
    pdf.with_suffix(".csv").write_bytes(b"Journal")
    for path in (pdf, xml):
        receipt_path(path).write_bytes(b"Previously validated")
    before = files(m.OUTPUT_DIR)
    rename, copy = archive._rename_exclusive, archive._link_or_copy_checked

    def deny_xml(source, target):
        if source == xml:
            raise PermissionError("XML locked")
        return rename(source, target)

    def deny_restore(source, target, checksum):
        if target == pdf:
            raise PermissionError("Temporary restore failure")
        return copy(source, target, checksum)

    def no_links(*args, **kwargs):
        raise OSError("Hard links not supported")

    if failure == "no-hard-links":
        monkeypatch.setattr(os, "link", no_links)
    with monkeypatch.context() as patch:
        patch.setattr(archive, "_rename_exclusive", deny_xml)
        if failure == "rollback-interrupted":
            patch.setattr(archive, "_link_or_copy_checked", deny_restore)
        response = confirmed_post(client, "/archive/delete", data={"filename": SOURCE},
                                  headers={"X-Requested-With": "fetch"})
    assert response.status_code == 409
    if failure == "rollback-interrupted":
        assert archive.archive_documents(m.OUTPUT_DIR) == []
        assert client.get("/").status_code == 200
    assert files(m.OUTPUT_DIR) == before
    assert confirmed_post(client, "/archive/delete", data={"filename": SOURCE}).status_code == 302
    assert not list(m.OUTPUT_DIR.iterdir())


@pytest.mark.parametrize("change", ["in-place", "replacement", "sibling", "backup", "missing"])
def test_failed_delete_keeps_original_when_sync_during_restore(tmp_path, monkeypatch, change):
    pdf, xml = tmp_path / "legacy.pdf", tmp_path / "legacy.xml"
    pdf.write_bytes(b"Original PDF")
    xml.write_bytes(b"Original XML")
    hashes = {path.name: archive.digest(path.read_bytes()) for path in (pdf, xml)}
    pending = tmp_path / ".archive-pending"
    backup = pending / "previous"
    changed = {"sibling": xml, "backup": backup / xml.name}.get(change, pdf)
    rename, restore = archive._rename_exclusive, archive._link_or_copy_checked

    def deny_xml(source, target):
        if source == xml:
            raise PermissionError("XML locked")
        return rename(source, target)

    def sync_after_restore(source, target, checksum):
        restore(source, target, checksum)
        assert target == pdf and pdf.read_bytes() == b"Original PDF"
        if change == "replacement":
            incoming = tmp_path / "incoming"
            incoming.write_bytes(b"Synced")
            incoming.replace(changed)
        elif change == "missing":
            changed.unlink()
        else:
            changed.write_bytes(b"Synced")

    with monkeypatch.context() as patch:
        patch.setattr(archive, "_rename_exclusive", deny_xml)
        patch.setattr(archive, "_link_or_copy_checked", sync_after_restore)
        with pytest.raises(archive.ArchiveError) as error:
            archive.delete_archive_bundle(pdf, hashes)
    assert error.value.code == "changed_archive"
    assert (backup / pdf.name).read_bytes() == b"Original PDF"
    assert (pending / "manifest.json").is_file()
    if change == "missing":
        assert not pdf.exists()
        archive.recover_interrupted_deletion(tmp_path)
        assert pdf.read_bytes() == b"Original PDF" and not pending.exists()
    else:
        assert changed.read_bytes() == b"Synced"
        assert not pdf.samefile(backup / pdf.name)
        assert (xml if change == "backup" else backup / xml.name).read_bytes() == b"Original XML"
        before = files(tmp_path)
        with pytest.raises(archive.ArchiveError):
            archive.recover_interrupted_deletion(tmp_path)
        assert files(tmp_path) == before


@pytest.mark.parametrize("when", ["pdf-read", "xml-read", "journal-rename", "cleanup", "cleanup-read"])
@pytest.mark.parametrize("change", ["in-place", "replacement", "removed"])
def test_failed_delete_preserves_backup_through_last_rollback_check(
        client, fast_generation, tmp_path, monkeypatch, when, change):
    assert export_invoice(client, data=dict(FORM, profile="xrechnung")).status_code == 200
    pdf = m.OUTPUT_DIR / SOURCE
    xml = pdf.with_suffix(".xml")
    pending = m.OUTPUT_DIR / ".archive-pending"
    completed = m.OUTPUT_DIR / ".archive-completed"
    original = pdf.read_bytes()
    rename, read, move = archive._rename_exclusive, Path.read_bytes, Path.rename
    restored = changed = False

    def deny_xml(source, target):
        nonlocal restored
        if source == xml:
            raise PermissionError("XML locked")
        rename(source, target)
        if target == pdf:
            restored = True

    def sync():
        nonlocal changed
        if not restored or changed:
            return
        changed = True
        if change == "replacement":
            incoming = tmp_path / "incoming"
            incoming.write_bytes(b"Incoming")
            incoming.replace(pdf)
        elif change == "removed":
            pdf.unlink()
        else:
            pdf.write_bytes(b"x" * len(original))

    trigger = {"pdf-read": pdf, "xml-read": pending / "previous" / xml.name,
               "cleanup": completed / "previous" / pdf.name}.get(when)

    def sync_during_check(path):
        raw = read(path)
        if path == trigger or (when == "cleanup-read" and path == pdf and completed.exists()):
            sync()
        return raw

    def sync_during_commit(path, target):
        if path == pending and when == "journal-rename":
            sync()
        return move(path, target)

    with monkeypatch.context() as patch:
        patch.setattr(archive, "_rename_exclusive", deny_xml)
        patch.setattr(Path, "read_bytes", sync_during_check)
        patch.setattr(Path, "rename", sync_during_commit)
        response = confirmed_post(client, "/archive/delete", data={"filename": SOURCE},
                                  headers={"X-Requested-With": "fetch"})
    assert response.status_code == 409 and changed
    backup, = m.OUTPUT_DIR.glob(f".archive-*/previous/{SOURCE}")
    assert backup.read_bytes() == original
    assert (backup.parent.parent / "manifest.json").is_file()
    if change == "removed":
        assert not pdf.exists()
    else:
        assert pdf.read_bytes() == (b"Incoming" if change == "replacement" else b"x" * len(original))


def test_long_legacy_filename_can_be_recovered_and_deleted(tmp_path, monkeypatch):
    # Even the validation receipt fits within 255 bytes. Adding another
    # suffix to a legacy filename in the pending journal would exceed it.
    pdf = tmp_path / ("A" * 234 + ".pdf")
    pdf.write_bytes(b"Legacy")
    receipt = receipt_path(pdf)
    receipt.write_bytes(b"Validation")
    original = files(tmp_path)
    hashes = {path.name: archive.digest(path.read_bytes()) for path in (pdf, receipt)}
    rename = archive._rename_exclusive

    def interrupt(source, target):
        rename(source, target)
        if source == pdf:
            raise RuntimeError("Interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(archive, "_rename_exclusive", interrupt)
        with pytest.raises(RuntimeError, match="Interrupted"):
            archive.delete_archive_bundle(pdf, hashes)
    archive.recover_interrupted_deletion(tmp_path)
    assert files(tmp_path) == original
    archive.delete_archive_bundle(pdf, hashes)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("replacement", [False, True])
def test_interrupted_delete_rechecks_displaced_file_before_rollback(client, fast_generation, monkeypatch, replacement):
    assert export_invoice(client, data=FORM).status_code == 200
    output = m.OUTPUT_DIR
    pdf = output / SOURCE
    before = files(output)
    original = pdf.read_bytes()
    rename = archive._rename_exclusive

    def interrupt(source, target):
        if source == pdf and replacement:
            incoming = output.parent / "incoming"
            incoming.write_bytes(b"Incoming document")
            incoming.replace(source)
        rename(source, target)
        if source == pdf:
            raise RuntimeError("Interrupted after rename")

    with monkeypatch.context() as patch:
        patch.setattr(archive, "_rename_exclusive", interrupt)
        with pytest.raises(RuntimeError, match="Interrupted after rename"):
            archive.delete_archive_bundle(pdf, {SOURCE: archive.digest(original)})
    pending = output / ".archive-pending"
    assert (pending / "previous" / SOURCE).read_bytes() == original
    if replacement:
        with pytest.raises(archive.ArchiveError):
            archive.recover_interrupted_deletion(output)
        assert not pdf.exists()
        assert (pending / archive._deletion_entry(SOURCE)).read_bytes() == b"Incoming document"
        assert (pending / "previous" / SOURCE).read_bytes() == original
    else:
        archive.recover_interrupted_deletion(output)
        assert files(output) == before
        assert not pending.exists()


@pytest.mark.parametrize("identical", [True, False])
def test_customer_list_checked_before_moving_between_custom_data_folders(client, tmp_path, identical):
    old = m.DATA_DIR
    target = tmp_path / "other"
    target.mkdir()
    customers = m.CUSTOMERS_FILE
    customers.write_bytes(b'[{"name":"A"}]')
    other = target / "customers.json"
    other.write_bytes(customers.read_bytes() if identical else b'[{"name":"B"}]')
    saved = other.read_bytes()
    if identical:
        assert m.set_data_dir(str(target)) == (True, "data_dir_ok")
        assert m.DATA_DIR == target and not customers.exists()
    else:
        assert m.set_data_dir(str(target)) == (False, "data_dir_err_customer_conflict")
        assert m.DATA_DIR == old and not m.CONFIG_FILE.exists()
        assert customers.read_bytes() == b'[{"name":"A"}]'
        assert not (target / "seller.json").exists() and not (target / "output").exists()
    assert other.read_bytes() == saved
