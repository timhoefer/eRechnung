"""Archive transactions use isolated fictional records, without agent adapters."""
import json
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import pytest
from helpers import configure_test_store, confirmed_post

import app as appmod
import invoice_archive as archive
from invoice_core import suggest_invoice_number
from issuer_store import seller_revision


def read_seller(source):
    return json.loads((source / "seller.json").read_text())


@pytest.fixture
def setup(tmp_path, monkeypatch):
    source = configure_test_store(monkeypatch, tmp_path / "data")
    seller = {"name": "Example Studio", "country": "DE", "city": "Berlin",
              "address_line": "Teststr. 1", "postcode": "10829", "vat_id": "DE123456789"}
    (source / "seller.json").write_text(json.dumps(seller))
    data = {"issuer_id": "default", "seller_revision": seller_revision(seller), "seller": seller,
            "buyer": {"name": "Example Customer", "country": "DE"},
            "invoice": {"number": f"{date.today().year}-042", "issue_date": "2026-10-07",
                        "profile": "en16931", "tax_treatment": "de_19"},
            "items": [{"description": "Design", "quantity": "1", "unit_price": "100", "unit": "HUR"}]}
    return source, data


def publish(source, data):
    return archive.archive_invoice(data, b"%PDF-test", b"<xml/>", source / "output", source / "seller.json")


def test_renamed_uppercase_metadata_also_reserves_filename(setup):
    source, data = setup
    stem, _ = archive.invoice_stems(data["invoice"]["number"])
    sidecar = source / "output" / (stem + ".JSON")
    raw = archive.canonical({"invoice": {"number": "OTHER"}})
    sidecar.write_bytes(raw)
    with pytest.raises(archive.ArchiveError) as error:
        publish(source, data)
    assert error.value.code == "number_conflict"
    assert list(sidecar.parent.iterdir()) == [sidecar] and sidecar.read_bytes() == raw


def test_sidecar_extension_case_never_creates_two_number_owners(setup):
    source, data = setup
    output = source / "output"
    number = data["invoice"]["number"]
    metadata = (output / publish(source, data)["filename"]).with_suffix(".json")
    mixed = metadata.with_suffix(".JsOn")
    metadata.rename(mixed)
    owners = archive.archived_number_files(output, strict=True)
    assert list(owners) == [number] and len(owners[number]) == 1
    if metadata.exists():
        assert publish(source, data)["reused"]
    else:
        # Two distinct metadata files on a case-sensitive filesystem.
        metadata.write_bytes(mixed.read_bytes())
        with pytest.raises(archive.ArchiveError, match="Cannot check invoice numbers"):
            publish(source, data)
        assert metadata.read_bytes() == mixed.read_bytes()


def test_staging_cleanup_keeps_a_synced_file_that_prevented_creation(setup, monkeypatch):
    source, data = setup
    write = archive._write

    def arrive_first(path, content):
        if path.suffix == ".pdf":
            path.write_bytes(content)  # Identical bytes alone don't prove ownership.
        write(path, content)

    monkeypatch.setattr(archive, "_write", arrive_first)
    with pytest.raises(FileExistsError):
        publish(source, data)
    synced, = (source / "output").glob(".archive-stage-*/*.pdf")
    assert synced.read_bytes() == b"%PDF-test"


def test_changed_pdf_during_sidecar_commit_is_not_published(setup, monkeypatch):
    source, data = setup
    output = source / "output"
    link = archive._link_or_copy_checked

    def sync_after_link(src, dst, checksum, **kwargs):
        link(src, dst, checksum, **kwargs)
        if dst.suffix == ".json":
            src.with_suffix(".pdf").write_bytes(b"other document")

    monkeypatch.setattr(archive, "_link_or_copy_checked", sync_after_link)
    with pytest.raises(archive.ArchiveError, match="pending invoice file changed"):
        publish(source, data)
    assert not list(output.glob("*.pdf"))
    assert list(output.glob("*.json")) and (output / ".archive-pending").is_dir()
    assert "last_invoice_number" not in read_seller(source)


def test_empty_pending_folder_does_not_block_exports_or_change_saved_invoices(setup):
    source, data = setup
    output = source / "output"
    previous = dict(data, invoice=dict(data["invoice"], number="2026-041"))
    publish(source, previous)
    # A deleted unsent export may have already advanced the saved counter.
    seller = read_seller(source)
    seller["last_invoice_number"] = data["invoice"]["number"]
    (source / "seller.json").write_text(json.dumps(seller))
    before = {p.name: p.read_bytes() for p in output.iterdir() if p.is_file()}
    seller_before = (source / "seller.json").read_bytes()
    (output / ".archive-pending").mkdir()

    result = publish(source, data)

    assert not result["reused"]
    assert (output / result["filename"]).read_bytes() == b"%PDF-test"
    assert (output / result["filename"]).with_suffix(".json").is_file()
    assert not (output / ".archive-pending").exists()
    assert (source / "seller.json").read_bytes() == seller_before
    assert all((output / name).read_bytes() == content for name, content in before.items())


def test_empty_pending_folder_does_not_bypass_invoice_number_conflicts(setup):
    source, data = setup
    publish(source, data)
    output = source / "output"
    before = {p.name: p.read_bytes() for p in output.iterdir() if p.is_file()}
    (output / ".archive-pending").mkdir()
    changed = dict(data, buyer=dict(data["buyer"], name="Another customer"))

    with pytest.raises(archive.ArchiveError) as error:
        publish(source, changed)

    assert error.value.code == "number_conflict"
    assert all((output / name).read_bytes() == content for name, content in before.items())


def test_nonempty_pending_folder_without_manifest_is_preserved(setup):
    source, data = setup
    pending = source / "output" / ".archive-pending"
    pending.mkdir()
    payload = pending / "Rechnung_unfinished.pdf"
    payload.write_bytes(b"keep unfinished invoice")
    seller_before = (source / "seller.json").read_bytes()

    with pytest.raises(FileNotFoundError):
        publish(source, data)

    assert payload.read_bytes() == b"keep unfinished invoice"
    assert (source / "seller.json").read_bytes() == seller_before
    assert not list((source / "output").glob("Rechnung_*"))


def test_pending_folder_receiving_a_file_during_cleanup_is_preserved(setup, monkeypatch):
    source, data = setup
    pending = source / "output" / ".archive-pending"
    pending.mkdir()
    real_rmdir = Path.rmdir
    payload = pending / "Rechnung_arriving.pdf"

    def file_arrives(path):
        if path == pending:
            payload.write_bytes(b"keep arriving invoice")
        return real_rmdir(path)

    monkeypatch.setattr(Path, "rmdir", file_arrives)
    with pytest.raises(FileNotFoundError):
        publish(source, data)
    assert payload.read_bytes() == b"keep arriving invoice"


@pytest.mark.parametrize("language,prefix", [("de", "Rechnung"), ("en", "Invoice")])
@pytest.mark.parametrize("failure", ["sidecar", "pdf", "number"])
def test_interrupted_commit_is_completed_on_retry(setup, monkeypatch, failure, language, prefix):
    source, data = setup
    data["invoice"]["language"] = language
    output = source / "output"
    real_link, remember = archive.os.link, archive._remember_number
    def fail_link(src, dst):
        if Path(dst).suffix == (".pdf" if failure == "pdf" else ".json"):
            raise OSError("Disk unavailable")
        real_link(src, dst)
    def fail_number(*args):
        raise OSError("Disk unavailable")
    with monkeypatch.context() as patch:
        if failure == "number":
            patch.setattr(archive, "_remember_number", fail_number)
        else:
            patch.setattr(archive.os, "link", fail_link)
        with pytest.raises(OSError):
            publish(source, data)
    assert (output / ".archive-pending/manifest.json").exists()
    staged_sidecar = output / ".archive-pending" / f'{prefix}_{data["invoice"]["number"]}.json'
    original_created_at = json.loads(staged_sidecar.read_text())["_archive"]["created_at"]
    if failure != "number":
        assert not list(output.glob("*.pdf"))
    # A PDF, if visible, already has every associated invoice file.
    for pdf in output.glob("*.pdf"):
        assert pdf.with_suffix(".json").exists()
    assert archive._remember_number is remember
    retry = publish(source, data)
    assert retry["reused"]
    assert len(list(output.glob("*.pdf"))) == 1
    assert json.loads((output / staged_sidecar.name).read_text())["_archive"]["created_at"] == original_created_at
    assert not (output / ".archive-pending").exists()
    assert read_seller(source)["last_invoice_number"] == data["invoice"]["number"]


def test_recovery_never_overwrites_external_conflict(setup, monkeypatch):
    source, data = setup
    with monkeypatch.context() as patch:
        patch.setattr(archive.os, "link", lambda *_: (_ for _ in ()).throw(OSError("Unavailable")))
        with pytest.raises(OSError):
            publish(source, data)
    target = source / "output" / ("Rechnung_" + data["invoice"]["number"] + ".json")
    target.write_text("keep this file")
    with pytest.raises(archive.ArchiveError, match="recovery conflict"):
        publish(source, data)
    assert target.read_text() == "keep this file"


@pytest.mark.parametrize("legacy", [False, True])
def test_pending_invoice_rechecks_issuer_without_rewinding_counter(setup, monkeypatch, legacy):
    source, data = setup
    with monkeypatch.context() as patch:
        patch.setattr(archive.os, "link", lambda *_: (_ for _ in ()).throw(OSError("Unavailable")))
        with pytest.raises(OSError):
            publish(source, data)
    output = source / "output"
    manifest = output / ".archive-pending" / "manifest.json"
    seller = source / "seller.json"
    if legacy:
        # Older journals cannot include a digest of the original issuer profile.
        journal = json.loads(manifest.read_bytes())
        del journal["seller_revision"]
        manifest.write_bytes(archive.canonical(journal))
    else:
        replacement = dict(data["seller"], name="Other Studio")
        seller.write_bytes(archive.canonical(replacement))
        with pytest.raises(archive.ArchiveError) as error:
            archive.recover_archive(output, seller)
        assert error.value.code == "stale_seller"
        assert read_seller(source) == replacement
        assert manifest.exists() and not list(output.glob("*.pdf")) and not list(output.glob("*.json"))
    restored = dict(data["seller"], last_invoice_number=f"{date.today().year}-050")
    seller.write_bytes(archive.canonical(restored))
    archive.recover_archive(output, seller)
    assert read_seller(source) == restored
    assert not manifest.exists() and len(list(output.glob("*.pdf"))) == 1


@pytest.mark.parametrize("language,other", [("en", "Rechnung"), ("de", "Invoice")])
@pytest.mark.parametrize("interrupted", [False, True])
@pytest.mark.parametrize("suffix", [".pdf", ".json", ".xml", ".csv"])
def test_retry_rejects_another_language_arriving_after_export(
        setup, monkeypatch, language, other, interrupted, suffix):
    source, data = setup
    data["invoice"]["language"] = language
    if interrupted:
        with monkeypatch.context() as patch:
            patch.setattr(archive.os, "link", lambda *_: (_ for _ in ()).throw(OSError("Unavailable")))
            with pytest.raises(OSError):
                publish(source, data)
    else:
        publish(source, data)
    # A sync client brought in a differently named file for this issuer and number.
    output = source / "output"
    incoming = output / f'{other}_{data["invoice"]["number"]}{suffix}'
    incoming.write_bytes(archive.canonical({"invoice": data["invoice"]}) if suffix == ".json" else b"other")
    before = {p: p.read_bytes() for p in source.rglob("*") if p.is_file()}
    with pytest.raises(archive.ArchiveError) as error:
        publish(source, data)
    assert error.value.code == "number_conflict"
    assert {p: p.read_bytes() for p in source.rglob("*") if p.is_file()} == before
    incoming.unlink()
    assert publish(source, data)["reused"]
    assert len(list(output.glob("*.pdf"))) == 1


@pytest.mark.parametrize("language,prefix", [("de", "Rechnung"), ("de", "Invoice"), ("en", "Rechnung")])
@pytest.mark.parametrize("file_kind", [".pdf", ".json", ".xml", ".csv"])
def test_orphan_and_sanitized_filename_collisions_are_rejected(setup, file_kind, language, prefix):
    source, data = setup
    data["invoice"].update(number="A/B", language=language, profile="xrechnung")
    existing = source / "output" / (prefix + "_A_B" + file_kind)
    existing.write_bytes(b"keep")
    with pytest.raises(archive.ArchiveError):
        publish(source, data)
    assert existing.read_bytes() == b"keep"


def test_language_change_cannot_reuse_an_invoice_number(setup):
    source, data = setup
    data["invoice"]["language"] = "en"
    original = publish(source, data)
    data["invoice"]["language"] = "de"
    with pytest.raises(archive.ArchiveError) as error:
        publish(source, data)
    assert error.value.code == "number_conflict"
    assert archive.archive_documents(source / "output") == [source / "output" / original["filename"]]


def test_recovery_rejects_mixed_language_file_sets(setup):
    source, data = setup
    pending = source / "output" / ".archive-pending"
    pending.mkdir()
    files = {"Invoice_123.pdf": b"pdf", "Rechnung_123.json": b"{}"}
    for name, content in files.items():
        (pending / name).write_bytes(content)
    hashes = {name: archive.digest(content) for name, content in files.items()}
    (pending / "manifest.json").write_text(json.dumps({"number": "123", "sha256": hashes}))
    with pytest.raises(archive.ArchiveError) as error:
        publish(source, data)
    assert error.value.code == "invalid_archive"
    assert all(not (source / "output" / name).exists() for name in files)


@pytest.mark.parametrize("changed", ["pdf", "sidecar"])
def test_retry_detects_changed_invoice_files(setup, changed):
    source, data = setup
    result = publish(source, data)
    path = source / "output" / result["filename"]
    if changed == "pdf":
        path.write_bytes(b"changed")
    else:
        path = path.with_suffix(".json")
        sidecar = json.loads(path.read_text())
        sidecar["items"][0]["unit_price"] = "9999"
        path.write_bytes(archive.canonical(sidecar))
    original = path.read_bytes()
    with pytest.raises(archive.ArchiveError, match="changed"):
        publish(source, data)
    assert path.read_bytes() == original


def test_delayed_invoice_or_retry_does_not_move_number_back(setup):
    source, data = setup
    year = date.today().year
    data["invoice"]["number"] = f"{year}-050"
    publish(source, data)
    data["invoice"]["number"] = f"{year}-042"
    publish(source, data)
    assert read_seller(source)["last_invoice_number"] == f"{year}-050"
    assert suggest_invoice_number(read_seller(source), archive.archived_numbers(source / "output")) == f"{year}-051"


def test_parallel_local_processes_cannot_publish_conflicting_invoices(setup, tmp_path):
    source, data = setup
    draft = tmp_path / "data.json"
    draft.write_bytes(archive.canonical(data))
    script = '''
import json, sys
from pathlib import Path
from invoice_archive import archive_invoice, ArchiveError
source, path, buyer = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
data = json.loads(path.read_text())
data['buyer']['name'] = buyer
try:
    archive_invoice(data, b'%PDF-test', b'<xml/>', source/'output', source/'seller.json')
    print('saved')
except ArchiveError as exc:
    print(exc.code)
'''
    def worker(i):
        return subprocess.run([sys.executable, "-c", script, str(source), str(draft), str(i)],
                              cwd=Path(archive.__file__).parent, text=True, capture_output=True, check=True).stdout.strip()
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(worker, range(4)))
    assert results.count("saved") == 1
    assert results.count("number_conflict") == 3
    assert len(list((source / "output").glob("*.pdf"))) == 1


def test_app_seller_autosave_waits_for_shared_archive_lock(setup):
    source, data = setup
    started, finished = threading.Event(), threading.Event()
    def autosave():
        started.set()
        with appmod.app.test_client() as client:
            assert confirmed_post(client, "/settings/autosave", data={"name": "Changed name",
                               "seller_revision": data["seller_revision"]}).status_code == 204
        finished.set()
    with archive.data_lock(source):
        thread = threading.Thread(target=autosave)
        thread.start()
        assert started.wait(2)
        assert not finished.wait(0.1)
        publish(source, data)
    thread.join(timeout=5)
    assert finished.is_set()
    seller = read_seller(source)
    assert seller["name"] == "Changed name"
    assert seller["last_invoice_number"] == data["invoice"]["number"]


def write_141_archive(source, data):
    # 1.4.1 always used Rechnung_ and did not store an empty closing_note.
    # Build its receipt independently of the current archive writer.
    output = source / "output"
    stem = "Rechnung_" + data["invoice"]["number"]
    payloads = {stem + ".pdf": b"%PDF-1.4.1"}
    if data["invoice"]["profile"] == "xrechnung":
        payloads[stem + ".xml"] = b"<original/>"
    record = {key: data[key] for key in ("issuer_id", "seller", "buyer", "invoice", "items")}
    assert "closing_note" not in record["invoice"]
    record["_archive"] = {
        "fingerprint": archive.digest(archive.canonical(record)),
        "created_at": "2026-10-07T10:00:00+00:00",
        "sha256": {name: archive.digest(raw) for name, raw in payloads.items()},
    }
    payloads[stem + ".json"] = archive.canonical(record)
    for name, raw in payloads.items():
        (output / name).write_bytes(raw)
    return output / (stem + ".pdf")


@pytest.mark.parametrize("language", ["de", "en"])
@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_141_retry_reuses_original_receipt_and_filenames(setup, language, profile):
    source, data = setup
    data["invoice"].update(language=language, profile=profile)
    original = write_141_archive(source, data)
    before = {p.name: p.read_bytes() for p in original.parent.iterdir()}
    data["invoice"]["closing_note"] = None

    result = publish(source, data)

    assert result["reused"] and result["filename"] == original.name
    assert {Path(name).name for name in result["files"]} == set(before)
    assert {p.name: p.read_bytes() for p in original.parent.iterdir()} == before


@pytest.mark.parametrize("change", ["closing_note", "buyer", "pdf", "xml", "sidecar"])
def test_141_retry_rejects_changed_input_or_tampered_archive(setup, change):
    source, data = setup
    data["invoice"].update(language="en", profile="xrechnung")
    original = write_141_archive(source, data)
    data["invoice"]["closing_note"] = None
    if change == "closing_note":
        data["invoice"]["closing_note"] = "New note"
    elif change == "buyer":
        data["buyer"]["name"] = "Another customer"
    elif change == "sidecar":
        path = original.with_suffix(".json")
        record = json.loads(path.read_bytes())
        record["items"][0]["unit_price"] = "9999"
        path.write_bytes(archive.canonical(record))
    else:
        original.with_suffix("." + change).write_bytes(b"tampered")
    before = {p.name: p.read_bytes() for p in original.parent.iterdir()}

    with pytest.raises(archive.ArchiveError):
        publish(source, data)

    assert {p.name: p.read_bytes() for p in original.parent.iterdir()} == before
