"""Partial sync must not reassign previous versions or adopt an unrelated XML."""
from pathlib import Path

import pytest
from helpers import export_invoice
from test_archive_action_revisions import archive_row, replacement
from test_archive_storage import publish, read_seller
from test_archive_storage import setup as setup
from test_invoice_inputs import injected
from test_invoice_revisions import SOURCE, begin, files, save
from test_issuer_profiles import FORM, SELLER, YEAR, add_issuer, number_on_page
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app
import invoice_archive as archive
import invoice_revisions as revisions


@pytest.mark.parametrize("language", ["en", "de"])
def test_missing_current_files_keep_number_reserved(client, fast_generation, tmp_path, language):
    form = dict(FORM, buyer_name="Alpha")
    assert export_invoice(client, data=form).status_code == 200
    document = app.OUTPUT_DIR / SOURCE
    original = document.read_bytes()
    assert save(client, begin(client), buyer_name="Alpha", unit_price="700").status_code == 200
    previous, = revisions.versions(app.OUTPUT_DIR, SOURCE)
    paths = (document, document.with_suffix(".json"))
    for path in paths:
        path.rename(tmp_path / path.name)
    app.save_seller(SELLER)  # Simulate sync bringing back the older number counter.
    before = files(app.OUTPUT_DIR)
    assert number_on_page(client) == f"{YEAR}-012"
    assert archive.archived_numbers(app.OUTPUT_DIR) == {FORM["number"]}
    new = dict(FORM, language=language, buyer_name="Beta", unit_price="801")
    assert export_invoice(client, data=new).status_code == 409
    assert files(app.OUTPUT_DIR) == before
    assert not (app.OUTPUT_DIR / ".archive-pending").exists()
    assert app.load_seller()["last_invoice_number"] == SELLER["last_invoice_number"]
    # Reservations belong to one issuer. Restoring the original files also
    # restores access to the exact previous bytes and permits an identical retry.
    who, folder = add_issuer(client)
    app._write_json(folder / "seller.json", SELLER)
    assert export_invoice(client, data=dict(new, issuer=who)).status_code == 200
    for path in paths:
        (tmp_path / path.name).rename(path)
    assert export_invoice(client, data=dict(form, unit_price="700", issuer="default")).status_code == 200
    url = f"/archive/versions/{SOURCE}/{previous['id']}/pdf?issuer=default"
    assert client.get(url).data == original


@pytest.mark.parametrize("only_pdf", [False, True])
def test_synced_replacement_cannot_inherit_history(client, fast_generation, monkeypatch, only_pdf):
    sync = replacement(client)
    assert export_invoice(client, data=dict(FORM, buyer_name="Alpha")).status_code == 200
    assert save(client, begin(client), buyer_name="Alpha", unit_price="700").status_code == 200
    previous, = revisions.versions(app.OUTPUT_DIR, SOURCE)
    sidecar = (app.OUTPUT_DIR / SOURCE).with_suffix(".json")
    receipt = sidecar.read_bytes()
    sync()  # A valid but unrelated invoice arrived outside the app.
    if only_pdf:
        sidecar.write_bytes(receipt)
    before = files(app.OUTPUT_DIR)
    monkeypatch.setattr(app, "reveal_in_finder", lambda path: pytest.fail("Unrelated version"))
    url = f"/archive/versions/{SOURCE}"
    row = archive_row(client)
    assert not row.xpath(".//a[@data-archive-history] | .//form[@class='archive-revise-form']")
    assert client.get(url).status_code == 404
    assert client.get(f"{url}/{previous['id']}/pdf").status_code == 404
    assert client.post(f"{url}/{previous['id']}/pdf/reveal").status_code == 404
    assert client.post("/archive/revise", data={"filename": SOURCE}).status_code == 409
    assert files(app.OUTPUT_DIR) == before


def test_only_versions_in_receipt_chain_are_accessible(client, fast_generation, tmp_path):
    assert export_invoice(client, data=FORM).status_code == 200
    assert save(client, begin(client), description="Second").status_code == 200
    (first,) = revisions.versions(app.OUTPUT_DIR, SOURCE)
    assert save(client, begin(client), description="Third", profile="xrechnung").status_code == 200
    history = revisions.linked_versions(app.OUTPUT_DIR, SOURCE, "default").records
    assert len(history) == 2 and history[-1] == first
    folder = app.OUTPUT_DIR / ".versions" / Path(SOURCE).stem
    (folder / history[0]["id"]).rename(tmp_path / "offline")
    assert client.get(f"/archive/versions/{SOURCE}/{first['id']}/pdf").status_code == 404


@pytest.mark.parametrize("language", ["en", "de"])
def test_unexpected_xml_during_recovery_explains_blocked_export(client, fast_generation, monkeypatch, language):
    def offline(*args, **kwargs):
        raise OSError("Offline")

    client.set_cookie("lang", language)
    with monkeypatch.context() as patch:
        patch.setattr(archive.os, "link", offline)
        assert export_invoice(client, data=FORM).status_code == 409
    document = app.OUTPUT_DIR / SOURCE
    xml = document.with_suffix(".xml")
    xml.write_bytes(b"Unrelated document")
    before = files(app.OUTPUT_DIR)
    response = export_invoice(client, data=FORM)
    assert response.status_code == 409
    expected = app.translate(language)["archive_unexpected_xml"].format(filename=xml.name)
    assert ["err", expected] in injected(response, "FLASHES")
    assert files(app.OUTPUT_DIR) == before and not document.exists()
    xml.unlink()
    assert export_invoice(client, data=FORM).status_code == 200 and document.is_file()


@pytest.mark.parametrize("interrupted", [False, True])
@pytest.mark.parametrize("extension", [".xml", ".XML"])
def test_unexpected_xml_blocks_retry_without_consuming_the_journal(setup, monkeypatch, interrupted, extension):
    root, data = setup
    output = root / "output"
    stem, _ = archive.invoice_stems(data["invoice"]["number"])

    def offline(*args, **kwargs):
        raise OSError("Offline")

    if interrupted:
        with monkeypatch.context() as patch:
            patch.setattr(archive, "_link_or_copy_checked", offline)
            with pytest.raises(OSError):
                publish(root, data)
        assert (output / ".archive-pending" / (stem + ".pdf")).is_file()
    else:
        publish(root, data)
    xml = output / (stem + extension)
    xml.write_bytes(b"Unrelated document")
    before = files(root)
    with pytest.raises(archive.ArchiveError):
        publish(root, data)
    assert files(root) == before
    xml.unlink()
    assert publish(root, data)["reused"]
    assert not (output / ".archive-pending").exists()


def test_xml_arrives_during_pdf_revision(client, fast_generation, monkeypatch):
    assert export_invoice(client, data=FORM).status_code == 200
    url = begin(client)
    document = app.OUTPUT_DIR / SOURCE
    old = document.read_bytes()
    xml = document.with_suffix(".xml")
    rename = revisions._rename_exclusive

    def sync_after_sidecar(src, dst):
        rename(src, dst)
        if dst == document.with_suffix(".json"):
            xml.write_bytes(b"Unrelated document")

    with monkeypatch.context() as patch:
        patch.setattr(revisions, "_rename_exclusive", sync_after_sidecar)
        assert save(client, url, description="Second").status_code == 409
    assert document.read_bytes() == old and xml.read_bytes() == b"Unrelated document"
    xml.unlink()
    assert save(client, url, description="Second").status_code == 200
    assert len(revisions.versions(app.OUTPUT_DIR, SOURCE)) == 1


@pytest.mark.parametrize("conflict", ["xml", "history"])
def test_sync_while_recording_number_keeps_journal(setup, monkeypatch, conflict):
    root, data = setup
    output = root / "output"
    stem, other = archive.invoice_stems(data["invoice"]["number"])
    folder = output / ".versions" / other
    xml = output / (stem + ".xml")
    remember = archive._remember_number

    def sync_after_number(*args):
        remember(*args)
        if conflict == "history":
            folder.mkdir(parents=True)
        else:
            xml.write_bytes(b"Unrelated")

    with monkeypatch.context() as patch:
        patch.setattr(archive, "_remember_number", sync_after_number)
        with pytest.raises(archive.ArchiveError):
            publish(root, data)
    assert (output / ".archive-pending").is_dir()
    with pytest.raises(archive.ArchiveError):
        publish(root, data)
    if conflict == "history":
        folder.rmdir()
    else:
        xml.unlink()
    assert publish(root, data)["reused"]
    assert not (output / ".archive-pending").exists()


@pytest.mark.parametrize("conflict", ["xml", "history"])
def test_partial_sync_during_publication_blocks_recovery(setup, monkeypatch, conflict):
    root, data = setup
    output = root / "output"
    stem, other = archive.invoice_stems(data["invoice"]["number"])
    folder = output / ".versions" / other
    link = archive._link_or_copy_checked

    def sync_after_link(src, dst, checksum, **kwargs):
        link(src, dst, checksum, **kwargs)
        if dst.suffix == ".json":
            if conflict == "history":
                folder.mkdir(parents=True)
            else:
                dst.with_suffix(".xml").write_bytes(b"Other XML")

    with monkeypatch.context() as patch:
        patch.setattr(archive, "_link_or_copy_checked", sync_after_link)
        with pytest.raises(archive.ArchiveError):
            publish(root, data)
    before = files(root)
    with pytest.raises(archive.ArchiveError):
        publish(root, data)
    assert files(root) == before
    assert not (output / (stem + ".pdf")).exists()
    assert "last_invoice_number" not in read_seller(root)
    if conflict == "history":
        folder.rmdir()
    else:
        (output / (stem + ".xml")).unlink()
    assert publish(root, data)["reused"]
