"""Desktop journal sidecars and revision scratch files across upgrades and crashes."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from helpers import export_invoice
from test_invoice_revisions import SOURCE, begin, files, save
from test_issuer_profiles import FORM, YEAR
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app
import invoice_archive as archive
import invoice_revisions as revisions


def desktop_csv(client, monkeypatch, source=SOURCE):
    with monkeypatch.context() as patch:
        patch.setitem(app.app.config, "DESKTOP", True)
        patch.setattr(app, "sys", SimpleNamespace(platform="darwin"))
        patch.setattr(app, "reveal_in_finder", lambda _: True)
        response = client.get("/export/csv", query_string={"file": source})
    assert response.status_code == 200 and response.is_json
    csv = (app.OUTPUT_DIR / source).with_suffix(".csv")
    assert response.json["name"] == csv.name and csv.is_file()
    return csv


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
@pytest.mark.parametrize("single_csv", [False, True])
def test_revision_retires_only_the_approved_csv_and_allows_next_export(client, monkeypatch, profile, single_csv):
    form = dict(FORM, profile=profile)
    assert export_invoice(client, data=form).status_code == 200
    output = app.OUTPUT_DIR
    csv = (output / SOURCE).with_suffix(".csv")
    if single_csv:
        old_csv = desktop_csv(client, monkeypatch).read_bytes()
        other = csv.with_stem(csv.stem + " (2)")
        other.write_bytes(b"Unrelated export")
    assert save(client, begin(client), profile=profile, unit_price="700").status_code == 200
    assert not csv.exists()
    history = revisions.linked_versions(output, SOURCE, "default")
    assert not history.incomplete
    version, = history.records
    assert (csv.name in version["sha256"]) == single_csv
    if single_csv:
        previous = output / ".versions" / csv.stem / version["id"]
        assert (previous / csv.name).read_bytes() == old_csv
        assert version["sha256"][csv.name] == archive.digest(old_csv)
        assert other.read_bytes() == b"Unrelated export"
        assert desktop_csv(client, monkeypatch).read_bytes() != old_csv
    assert export_invoice(client, data=dict(form, number=f"{YEAR}-099")).status_code == 200
    assert not list(output.glob(".archive-*"))


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
@pytest.mark.parametrize("damage", [None, "missing", "changed", "wrong_name", "extra"])
def test_163_history_accepts_only_a_verified_matching_csv(client, fast_generation, profile, damage):
    """1.6.3 listed the single CSV in version.json, never in the invoice receipt."""
    assert export_invoice(client, data=dict(FORM, profile=profile)).status_code == 200
    csv = client.get("/export/csv", query_string={"file": SOURCE})
    assert csv.status_code == 200 and not csv.is_json
    assert save(client, begin(client), profile=profile, unit_price="700").status_code == 200
    output = app.OUTPUT_DIR
    version, = (output / ".versions").glob("*/*/version.json")
    record = json.loads(version.read_bytes())
    path = version.parent / Path(SOURCE).with_suffix(".csv")
    if damage == "wrong_name":
        path = path.with_name("another.csv")
    if damage != "missing":
        path.write_bytes(csv.data if damage != "changed" else b"Changed")
    record["sha256"][path.name] = archive.digest(csv.data)
    if damage == "extra":
        (version.parent / "other.csv").write_bytes(csv.data)
        record["sha256"]["other.csv"] = archive.digest(csv.data)
    version.write_bytes(archive.canonical(record))
    before = files(output)
    history = revisions.linked_versions(output, SOURCE, "default")
    if damage:
        assert history.incomplete and not history.records
        assert client.post("/archive/revise", data={"filename": SOURCE}).status_code == 409
        assert files(output) == before
    else:
        assert history.records == [record] and not history.incomplete
        assert save(client, begin(client), profile=profile, unit_price="701").status_code == 200
        assert len(revisions.linked_versions(output, SOURCE, "default").records) == 2


@pytest.mark.parametrize("interruption", ["long_name", "before_pdf", "after_publish"])
def test_resume_blocked_revision_and_remove_only_verified_scratch_files(
        client, monkeypatch, interruption):
    number = "Q" * 237 if interruption != "before_pdf" else FORM["number"]
    source = f"Invoice_{number}.pdf"
    assert export_invoice(client, data=dict(FORM, number=number, profile="xrechnung")).status_code == 200
    output = app.OUTPUT_DIR
    pdf = output / source
    old = pdf.read_bytes()
    csv = desktop_csv(client, monkeypatch, source)
    old_csv = csv.read_bytes()
    seller = app.SELLER_FILE.read_bytes()
    check = revisions._check_revision_history

    def interrupt(*args, **kwargs):
        raise OSError("Interrupted")

    def before_pdf(*args, **kwargs):
        if not kwargs["backup_pending"]:
            interrupt()
        check(*args, **kwargs)

    with monkeypatch.context() as patch:
        if interruption == "long_name":
            # The old implementation could not even stat <name>.displaced.
            patch.setattr(revisions, "recover_revision", interrupt)
        elif interruption == "before_pdf":
            # The new JSON and XML are visible, but 1.7 rejected the CSV backup here.
            patch.setattr(revisions, "_check_revision_history", before_pdf)
        else:
            patch.setattr(revisions, "_finish_journal", interrupt)
        assert save(client, begin(client, source=source), number=number, profile="xrechnung",
                    unit_price="700").status_code == 409
    pending = output / ".archive-pending"
    assert pending.is_dir()
    if interruption == "long_name":
        assert (pending / "previous" / csv.name).read_bytes() == old_csv
    elif interruption == "before_pdf":
        assert (pending / (source + ".publish")).is_file() and pdf.read_bytes() == old
    else:
        assert not csv.exists() and pdf.read_bytes() != old
    with archive.data_lock(app.DATA_DIR):
        archive.recover_archive(output, app.SELLER_FILE)
    assert app.SELLER_FILE.read_bytes() == seller
    assert not list(output.glob(".archive-*"))
    assert not csv.exists() and pdf.read_bytes() != old
    current, _ = revisions.snapshot(output, source, "default")
    assert float(current["items"][0]["unit_price"]) == 700
    version, = revisions.linked_versions(output, source, "default").records
    previous = output / ".versions" / pdf.stem / version["id"]
    assert (previous / source).read_bytes() == old and (previous / csv.name).read_bytes() == old_csv
    assert export_invoice(client, data=dict(FORM, number=f"{YEAR}-099")).status_code == 200


@pytest.mark.parametrize("length", [237, 242])
def test_long_number_revision_without_csv_is_reusable(client, length):
    number = "Q" * length
    source = f"Invoice_{number}.pdf"
    assert export_invoice(client, data=dict(FORM, number=number)).status_code == 200
    url = begin(client, source=source)
    for _ in range(2):
        assert save(client, url, number=number, unit_price="700").status_code == 200
    pdf = app.OUTPUT_DIR / source
    receipt = app.validation_status.receipt_path(pdf)
    assert receipt.is_file() and receipt.name in archive.archive_bundle_names(pdf.stem)
    assert app.validation_status.read(pdf, app.document_validation.validation_ruleset())["state"] == "valid"
    assert len(revisions.linked_versions(app.OUTPUT_DIR, source, "default").records) == 1
    assert export_invoice(client, data=FORM).status_code == 200
    assert not list(app.OUTPUT_DIR.glob(".archive-*"))


@pytest.mark.parametrize("timing", ["staging", "committing"])
def test_csv_sync_never_removes_an_unapproved_file(client, fast_generation, monkeypatch, timing):
    assert export_invoice(client, data=FORM).status_code == 200
    output = app.OUTPUT_DIR
    csv = desktop_csv(client, monkeypatch)
    old_csv = csv.read_bytes()
    editor = begin(client)
    stage, verify = revisions._stage_with_backup, revisions._verify_files

    def replace_before_backup(directory):
        csv.write_bytes(b"Incoming export")
        return stage(directory)

    def replace_after_displacement(directory, hashes):
        verify(directory, hashes)
        if directory == output and (output / ".archive-pending").is_dir():
            assert not csv.exists()
            csv.write_bytes(b"Incoming export")

    with monkeypatch.context() as patch:
        if timing == "staging":
            patch.setattr(revisions, "_stage_with_backup", replace_before_backup)
        else:
            patch.setattr(revisions, "_verify_files", replace_after_displacement)
        assert save(client, editor, unit_price="700").status_code == 409
    assert csv.read_bytes() == b"Incoming export"
    if timing == "committing":
        before = files(output)
        with archive.data_lock(app.DATA_DIR), pytest.raises(archive.ArchiveError):
            archive.recover_archive(output, app.SELLER_FILE)
        assert files(output) == before
        csv.rename(output / "incoming.csv")
        with archive.data_lock(app.DATA_DIR):
            archive.recover_archive(output, app.SELLER_FILE)
        saved, = (output / ".versions").glob("*/*/*.csv")
        assert saved.read_bytes() == old_csv
    assert not list(output.glob(".archive-*"))
    assert export_invoice(client, data=dict(FORM, number=f"{YEAR}-099")).status_code == 200


def test_revision_reuses_a_legacy_publication_copy_at_the_filename_limit(client, fast_generation, monkeypatch):
    # This .pdf.publish is exactly 255 bytes. Appending .displaced would exceed it.
    number = "Q" * 235
    source = f"Invoice_{number}.pdf"
    assert export_invoice(client, data=dict(FORM, number=number)).status_code == 200
    output = app.OUTPUT_DIR
    pdf = output / source
    displace = revisions._displace

    def interrupt(target, checksum):
        if target == pdf:
            raise OSError("Interrupted")
        displace(target, checksum)

    with monkeypatch.context() as patch:
        patch.setattr(revisions, "_displace", interrupt)
        assert save(client, begin(client, source=source), number=number, unit_price="700").status_code == 409
    scratch = output / ".archive-pending" / (source + ".publish")
    # A sync supplies the exact revised PDF before recovery needs its scratch copy.
    pdf.write_bytes(scratch.read_bytes())
    with archive.data_lock(app.DATA_DIR):
        archive.recover_archive(output, app.SELLER_FILE)
    assert not list(output.glob(".archive-*"))
    assert len(revisions.linked_versions(output, source, "default").records) == 1


@pytest.mark.parametrize("suffix", [".pdf", ".xml", ".csv"])
def test_long_alternate_name_still_reserves_shorter_suffixes(tmp_path, suffix):
    number = "Q" * 242
    target = tmp_path / f"Invoice_{number}.pdf"
    assert not archive.has_alternate_invoice(target)
    alias = tmp_path / f"Rechnung_{number}{suffix}"
    alias.write_bytes(b"reserved")
    assert archive.has_alternate_invoice(target)


def test_revision_stops_for_late_csv_in_other_language(client, fast_generation, monkeypatch):
    assert export_invoice(client, data=FORM).status_code == 200
    desktop_csv(client, monkeypatch)
    alternate = app.OUTPUT_DIR / f"Rechnung_{FORM['number']}.csv"
    write = revisions._write

    def sync(path, content):
        write(path, content)
        if path.name == SOURCE + ".publish":
            alternate.write_bytes(b"Incoming export")

    with monkeypatch.context() as patch:
        patch.setattr(revisions, "_write", sync)
        assert save(client, begin(client), unit_price="777").status_code == 409
    assert alternate.read_bytes() == b"Incoming export"
    alternate.rename(app.OUTPUT_DIR / "incoming.csv")
    with archive.data_lock(app.DATA_DIR):
        archive.recover_archive(app.OUTPUT_DIR, app.SELLER_FILE)
    assert revisions.snapshot(app.OUTPUT_DIR, SOURCE, "default")
    assert not list(app.OUTPUT_DIR.glob(".archive-*"))
