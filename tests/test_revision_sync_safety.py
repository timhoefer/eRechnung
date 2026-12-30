"""Sync arrivals and interruptions must never overwrite an unapproved document."""
import json

import pytest
from helpers import confirmed_post, export_invoice, pdf_with_xml
from test_invoice_revisions import SOURCE, begin, files, save
from test_issuer_profiles import FORM, SELLER
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app
import invoice_archive as archive
import invoice_revisions as revisions
from zugferd import build_xml


@pytest.fixture
def invoice(client, fast_generation):
    assert export_invoice(client, data=FORM).status_code == 200
    return app.OUTPUT_DIR / SOURCE


@pytest.mark.parametrize("arrival", ["writing", "displacing", "publishing", "new_xml"])
def test_revision_preserves_external_document(client, invoice, monkeypatch, arrival):
    original = invoice.read_bytes()
    url = begin(client)
    target = invoice.with_suffix(".xml") if arrival == "new_xml" else invoice
    write, rename = revisions._write, revisions._rename_exclusive

    def sync_on_write(path, content):
        write(path, content)
        if arrival == "writing" and path.name == SOURCE + ".publish":
            target.write_bytes(b"External document")

    def sync_on_rename(source, destination):
        if arrival == "displacing" and source == target:
            target.write_bytes(b"External document")
        if arrival in {"publishing", "new_xml"} and destination == target:
            assert not target.exists()
            target.write_bytes(b"External document")
        rename(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(revisions, "_write", sync_on_write)
        patch.setattr(archive, "_rename_exclusive", sync_on_rename)
        patch.setattr(revisions, "_rename_exclusive", sync_on_rename)
        profile = "xrechnung" if arrival == "new_xml" else "en16931"
        assert save(client, url, profile=profile, description="Revised").status_code == 409
    assert target.read_bytes() == b"External document"
    assert (invoice.parent / ".archive-pending").is_dir()
    history, = revisions.versions(invoice.parent, SOURCE)
    assert revisions.version_file(invoice.parent, SOURCE, history["id"], "pdf").read_bytes() == original
    before = files(invoice.parent)
    with archive.data_lock(app.DATA_DIR), pytest.raises(archive.ArchiveError):
        archive.recover_archive(invoice.parent, app.SELLER_FILE)
    assert files(invoice.parent) == before


@pytest.mark.parametrize("suffix", [".json", ".xml", ".pdf"])
@pytest.mark.parametrize("restored", [False, True])
def test_recovery_between_exclusive_moves(client, fast_generation, monkeypatch, suffix, restored):
    profile = "xrechnung" if suffix == ".xml" else "en16931"
    assert export_invoice(client, data=dict(FORM, profile=profile)).status_code == 200
    output = app.OUTPUT_DIR
    target = (output / SOURCE).with_suffix(suffix)
    old = target.read_bytes()
    seller = app.SELLER_FILE.read_bytes()
    rename = revisions._rename_exclusive

    def interrupt(source, destination):
        if destination == target:
            raise OSError("Interrupted between moving aside and publishing")
        rename(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(revisions, "_rename_exclusive", interrupt)
        assert save(client, begin(client), profile=profile, description="Revised", unit_price="777").status_code == 409
    assert not target.exists()
    assert (output / ".archive-pending" / (target.name + ".displaced")).read_bytes() == old
    if restored:
        target.write_bytes(old)  # Sync restored the original before recovery.
    assert not archive.archive_documents(output)
    with archive.data_lock(app.DATA_DIR):
        before = files(output)
        with pytest.raises(archive.ArchiveError) as error:
            archive.recover_archive(output, app.SELLER_FILE, expected_issuer="b" * 32)
        assert error.value.code == "revision_conflict"
        assert files(output) == before
        archive.recover_archive(output, app.SELLER_FILE)
    current, _ = revisions.snapshot(output, SOURCE, "default")
    assert current["items"][0]["description"] == "Revised"
    assert len(revisions.versions(output, SOURCE)) == 1
    assert app.SELLER_FILE.read_bytes() == seller
    assert not (output / ".archive-pending").exists()
    assert not list(output.glob(".archive-completed*"))


@pytest.mark.parametrize("duplicate", ["sidecar", "german_invoice"])
def test_revision_recovery_rechecks_number_ownership(client, invoice, monkeypatch, tmp_path, duplicate):
    other = tmp_path / "second"
    incoming = other / "output"
    incoming.mkdir(parents=True)
    if duplicate == "sidecar":
        (incoming / "another.json").write_text(json.dumps({"invoice": {"number": FORM["number"]}}))
    else:
        (other / "seller.json").write_text(json.dumps(SELLER))
        data = json.loads(invoice.with_suffix(".json").read_bytes())
        data["items"][0]["unit_price"] = "333"
        data["invoice"]["language"] = "de"
        xml = build_xml(data)
        result = archive.archive_invoice(data, pdf_with_xml(xml), xml, incoming, other / "seller.json")
        assert result["filename"] != SOURCE

    displace = revisions._displace

    def interrupt(target, checksum):
        if target == invoice:
            raise OSError("Interrupted")
        displace(target, checksum)

    with monkeypatch.context() as patch:
        patch.setattr(revisions, "_displace", interrupt)
        assert save(client, begin(client), description="Revised").status_code == 409
    for path in incoming.iterdir():
        path.rename(invoice.parent / path.name)
    before = files(invoice.parent)
    with archive.data_lock(app.DATA_DIR), pytest.raises(archive.ArchiveError):
        archive.recover_archive(invoice.parent, app.SELLER_FILE)
    assert files(invoice.parent) == before
    assert (invoice.parent / ".archive-pending").is_dir()
    assert invoice not in archive.archive_documents(invoice.parent)


@pytest.mark.parametrize("timing", ["before_pdf", "after_pdf"])
def test_number_sync_during_publication_keeps_journal(client, invoice, monkeypatch, timing):
    duplicate = invoice.parent / "other.json"
    original = invoice.read_bytes()
    write, rename = revisions._write, revisions._rename_exclusive

    def sync():
        duplicate.write_text(json.dumps({"invoice": {"number": FORM["number"]}}))

    def sync_on_write(path, content):
        write(path, content)
        if timing == "before_pdf" and path.name == SOURCE + ".publish":
            sync()

    def sync_on_rename(source, destination):
        rename(source, destination)
        if timing == "after_pdf" and destination == invoice:
            sync()

    with monkeypatch.context() as patch:
        patch.setattr(revisions, "_write", sync_on_write)
        patch.setattr(revisions, "_rename_exclusive", sync_on_rename)
        assert save(client, begin(client), description="Revised").status_code == 409
    assert duplicate.is_file()
    if timing == "before_pdf":
        assert invoice.read_bytes() == original
    assert (invoice.parent / ".archive-pending").is_dir()
    assert not archive.archive_documents(invoice.parent)
    duplicate.unlink()
    with archive.data_lock(app.DATA_DIR):
        archive.recover_archive(invoice.parent, app.SELLER_FILE)
    assert revisions.snapshot(invoice.parent, SOURCE, "default")[0]["items"][0]["description"] == "Revised"


@pytest.mark.parametrize("kind", ["revision", "deletion"])
def test_failed_staging_only_removes_owned_files(client, invoice, monkeypatch, kind):
    module = revisions if kind == "revision" else archive
    write = module._write
    original = invoice.read_bytes()

    def interrupt(path, content):
        if path.name == "manifest.json":
            (path.parent / "external.pdf").write_bytes(b"External")
            (path.parent / "previous" / "extra.pdf").write_bytes(b"Extra")
            # A new file under a previously owned name must survive as well.
            (path.parent / SOURCE).write_bytes(b"Replaced")
            raise OSError("Disk full")
        write(path, content)

    monkeypatch.setattr(module, "_write", interrupt)
    if kind == "revision":
        response = save(client, begin(client), description="Revised")
    else:
        response = confirmed_post(client, "/archive/delete", data={"filename": SOURCE},
                                  headers={"X-Requested-With": "fetch"})
    assert response.status_code == 409
    assert invoice.read_bytes() == original
    stage, = invoice.parent.glob(".archive-stage-*")
    assert (stage / "external.pdf").read_bytes() == b"External"
    assert (stage / "previous" / "extra.pdf").read_bytes() == b"Extra"
    assert (stage / SOURCE).read_bytes() == b"Replaced"
    assert len(files(stage)) == 3


@pytest.mark.parametrize("stamp", [None, "invalid", "2026-01-01T10:00:00"])
def test_revision_requires_a_recorded_creation_time(client, invoice, stamp):
    sidecar = invoice.with_suffix(".json")
    data = json.loads(sidecar.read_bytes())
    if stamp is None:
        del data["_archive"]["created_at"]
    else:
        data["_archive"]["created_at"] = stamp
    sidecar.write_text(json.dumps(data))
    before = files(invoice.parent)
    response = client.post("/archive/revise", data={"filename": SOURCE}, headers={"X-Requested-With": "fetch"})
    assert response.status_code == 409
    assert response.json["message"]
    assert files(invoice.parent) == before
