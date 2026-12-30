"""Archive snapshots, fresh action reads and interrupted writes without an HTTP request."""
import json

import pytest

import archive_management as management
import archive_recovery as recovery
import data_move
import invoice_archive as archive
import invoice_revisions as revisions
from issuer_store import issuer_scope


@pytest.fixture
def store(tmp_path):
    seller_file = tmp_path / "seller.json"
    output = tmp_path / "output"
    output.mkdir()
    data = {
        "seller": {"name": "Example Studio"},
        "buyer": {"name": "Example Customer"},
        "invoice": {"number": "2026-001", "profile": "xrechnung"},
        "items": [{"description": "Test", "quantity": "1", "unit_price": "100"}],
    }
    seller_file.write_bytes(archive.canonical(data["seller"]))
    with archive.data_lock(tmp_path):
        yield output, seller_file, data


def test_snapshot_keeps_displayed_revision_but_actions_read_current_files(store):
    output, seller_file, data = store
    result = archive.archive_invoice(data, b"view", b"invoice", output, seller_file)
    pdf = output / result["filename"]
    xml = pdf.with_suffix(".xml")
    snapshot = management.ArchiveSnapshot()
    directories = [("default", output)]
    rows = snapshot.scan(directories)["default"]
    assert rows[0][1]["buyer"] == data["buyer"]
    assert management.read_bundle(pdf, "default") == {pdf.name: b"view", xml.name: b"invoice"}

    # A sync client can replace files while the local process holds its lock.
    xml.write_bytes(b"partial sync")
    assert snapshot.scan(directories)["default"] is rows
    assert snapshot.revision(pdf, "default") == result["archive_revision"]
    fresh = management.ArchiveSnapshot()
    fresh.scan(directories)
    assert fresh.revision(pdf, "default") != snapshot.revision(pdf, "default")
    for action, path in [(management.read_document, xml), (management.read_bundle, pdf),
                         (management.deletion_snapshot, pdf)]:
        with pytest.raises(archive.ArchiveError) as error:
            action(path, "default")
        assert error.value.code == "revision_conflict"


def test_pending_sibling_hides_legacy_file_without_recovering_it(store):
    output, _, _ = store
    xml = output / "Legacy.xml"
    xml.write_bytes(b"original")
    assert management.document_file(output, xml.name) == xml
    assert management.is_committed(xml)
    assert management.read_document(xml, "default") == b"original"
    pending = output / ".archive-pending"
    pending.mkdir()
    marker = pending / "Legacy.pdf"
    marker.write_bytes(b"staged")
    assert not management.is_committed(xml)
    assert management.ArchiveSnapshot().scan([("default", output)]) == {"default": []}
    assert marker.read_bytes() == b"staged" and xml.read_bytes() == b"original"


def _offline(*args, **kwargs):
    raise OSError("storage offline")


@pytest.fixture
def pending(store, monkeypatch):
    output, seller_file, data = store
    data["invoice"]["number"] = "A/B"
    with monkeypatch.context() as patch:
        patch.setattr(archive, "_link_or_copy_checked", _offline)
        with pytest.raises(OSError, match="storage offline"):
            archive.archive_invoice(data, b"view", b"invoice", output, seller_file)
    return store


@pytest.fixture
def interrupted(pending):
    output, seller_file, data = pending
    seller_file.write_bytes(archive.canonical(dict(data["seller"], city="Bonn")))
    return pending


@pytest.mark.parametrize("operation", ["write", "export", "retry", "move"])
def test_identical_profiles_do_not_authorize_another_issuers_journal(pending, operation):
    source, seller_file, data = pending
    issuer = "a" * 32
    root = seller_file.parent
    directory = root / "issuers" / issuer
    output = directory / "output"
    output.mkdir(parents=True)
    seller = directory / "seller.json"
    seller.write_bytes(seller_file.read_bytes())
    journal = output / ".archive-pending"
    (source / journal.name).rename(journal)
    before = {p.name: p.read_bytes() for p in journal.iterdir()}
    with pytest.raises(archive.ArchiveError) as failure:
        if operation == "write":
            recovery.before_write(output, seller, issuer)
        elif operation == "export":
            recovery.before_export(output, seller, issuer, expected_output_scope=issuer_scope(directory),
                                   confirm=lambda *_: pytest.fail("unexpected review"))
        elif operation == "retry":
            archive.archive_invoice(dict(data, issuer_id=issuer), b"view", b"invoice",
                                    output, seller, lock_directory=root)
        else:
            data_move.recover_profiles(root, root)
    assert failure.value.code == "changed_archive"
    assert list(output.iterdir()) == [journal]
    assert {p.name: p.read_bytes() for p in journal.iterdir()} == before
    assert seller.read_bytes() == seller_file.read_bytes() == archive.canonical(data["seller"])

    journal.rename(source / journal.name)
    recovery.before_write(source, seller_file, "default")
    assert len(archive.archive_documents(source)) == 1
    assert json.loads(seller_file.read_bytes())["last_invoice_number"] == data["invoice"]["number"]
    assert seller.read_bytes() == archive.canonical(data["seller"])


@pytest.mark.parametrize("change", ["number", "payload", "missing_receipt", "missing_xml"])
def test_unreviewed_recovery_checks_the_receipt_before_publishing(pending, change):
    output, seller_file, data = pending
    folder = output / ".archive-pending"
    manifest = folder / "manifest.json"
    journal = json.loads(manifest.read_bytes())
    pdf, = folder.glob("*.pdf")
    if change == "number":
        # A/B and A_B produce the same filename but must not share a counter.
        journal["number"] = "A_B"
    elif change == "missing_xml":
        # A partial bundle must not turn an XRechnung into just the view copy.
        xml = pdf.with_suffix(".xml")
        sidecar = pdf.with_suffix(".json")
        record = json.loads(sidecar.read_bytes())
        xml.unlink()
        del journal["sha256"][xml.name]
        del record["_archive"]["sha256"][xml.name]
        sidecar.write_bytes(archive.canonical(record))
        journal["sha256"][sidecar.name] = archive.digest(sidecar.read_bytes())
    else:
        changed = pdf if change == "payload" else pdf.with_suffix(".json")
        raw = b"other document" if change == "payload" else archive.canonical(data)
        changed.write_bytes(raw)
        journal["sha256"][changed.name] = archive.digest(raw)
    manifest.write_bytes(archive.canonical(journal))
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    with pytest.raises(archive.ArchiveError) as failure:
        recovery.before_write(output, seller_file, "default")
    assert failure.value.code == "changed_archive"
    assert list(output.iterdir()) == [folder]
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == before
    assert seller_file.read_bytes() == archive.canonical(data["seller"])


@pytest.mark.parametrize("mismatch", ["issuer", "scope"])
def test_mismatched_recovery_is_rejected_before_review(interrupted, mismatch):
    output, seller_file, _ = interrupted
    issuer = "another" if mismatch == "issuer" else "default"
    scope = "replaced" if mismatch == "scope" else issuer_scope(output.parent)
    with pytest.raises(archive.ArchiveError) as error:
        recovery.before_export(output, seller_file, issuer, expected_output_scope=scope,
                               confirm=lambda *_: pytest.fail("unexpected review"))
    assert error.value.code == "changed_archive"
    assert (output / ".archive-pending").is_dir() and not list(output.glob("*.pdf"))


@pytest.mark.parametrize("legacy_journal", [False, True])
def test_rollback_stays_with_its_issuer_even_without_a_new_manifest(store, monkeypatch, legacy_journal):
    output, seller_file, data = store
    result = archive.archive_invoice(data, b"view", b"invoice", output, seller_file)
    pdf = output / result["filename"]
    _, hashes = management.deletion_snapshot(pdf, "default")
    original = {p.name: p.read_bytes() for p in output.iterdir()}
    # Simulate a crash after all files have moved but before cleanup or rollback.
    with monkeypatch.context() as patch:
        patch.setattr(archive, "_finish_journal", _offline)
        patch.setattr(archive, "_link_or_copy_checked", _offline)
        with pytest.raises(OSError, match="storage offline"):
            archive.delete_archive_bundle(pdf, hashes)
    pending = output / ".archive-pending"
    if legacy_journal:
        manifest = pending / "manifest.json"
        previous = json.loads(manifest.read_bytes())
        del previous["issuer_id"]
        manifest.write_bytes(archive.canonical(previous))

    before = {p: p.read_bytes() for p in pending.rglob("*") if p.is_file()}
    with pytest.raises(archive.ArchiveError, match="another issuer"):
        archive.recover_interrupted_deletion(output, expected_issuer="b" * 32)
    assert list(output.iterdir()) == [pending]
    assert {p: p.read_bytes() for p in pending.rglob("*") if p.is_file()} == before
    archive.recover_interrupted_deletion(output)
    assert {p.name: p.read_bytes() for p in output.iterdir()} == original


@pytest.mark.parametrize("old_metadata", [b"[]", b"{malformed", b"[" * 10000],
                         ids=["non-object", "malformed", "deeply-nested"])
def test_legacy_deletion_restores_verified_bytes_with_unreadable_metadata(store, old_metadata):
    output, _, _ = store
    pending = output / ".archive-pending"
    backup = pending / "previous"
    backup.mkdir(parents=True)
    files = {"Legacy.pdf": b"original invoice", "Legacy.json": old_metadata}
    for name, raw in files.items():
        (backup / name).write_bytes(raw)
    manifest = {"type": "deletion", "source": "Legacy.pdf",
                "sha256": {name: archive.digest(raw) for name, raw in files.items()}}
    (pending / "manifest.json").write_bytes(archive.canonical(manifest))
    archive.recover_interrupted_deletion(output)
    assert {p.name: p.read_bytes() for p in output.iterdir()} == files
    assert management.ArchiveSnapshot().scan([("default", output)])["default"] == [(output / "Legacy.pdf", None)]


@pytest.mark.parametrize("change", ["previous_pdf", "replacement_pdf", "missing_xml"])
def test_revision_recovery_checks_both_receipts_before_writing(store, monkeypatch, change):
    output, seller_file, data = store
    data["invoice"]["profile"] = "en16931"
    source = archive.archive_invoice(data, b"original", b"invoice", output, seller_file)["filename"]
    _, hashes = revisions.snapshot(output, source, "default")
    grant = {"id": "a" * 32, "sha256": hashes, "source": source}
    data["invoice"]["profile"] = "xrechnung"
    with monkeypatch.context() as patch:
        patch.setattr(revisions, "recover_revision", _offline)
        with pytest.raises(OSError, match="storage offline"):
            archive.archive_invoice(data, b"new view", b"new invoice", output, seller_file, revision=grant)

    folder = output / ".archive-pending"
    manifest = folder / "manifest.json"
    journal = json.loads(manifest.read_bytes())
    if change == "missing_xml":
        del journal["sha256"][(folder / source).with_suffix(".xml").name]
    elif change == "replacement_pdf":
        (folder / source).write_bytes(b"other view")
        journal["sha256"][source] = archive.digest(b"other view")
    else:
        (folder / "previous" / source).write_bytes(b"other original")
        (output / source).write_bytes(b"other original")
        journal["previous"][source] = archive.digest(b"other original")
        journal["record"]["sha256"] = journal["previous"]
        (folder / "previous" / "version.json").write_bytes(archive.canonical(journal["record"]))
    manifest.write_bytes(archive.canonical(journal))
    before = {p: p.read_bytes() for p in output.rglob("*") if p.is_file()}
    with pytest.raises(archive.ArchiveError) as failure:
        recovery.before_write(output, seller_file, "default")
    assert failure.value.code == "revision_conflict"
    assert {p: p.read_bytes() for p in output.rglob("*") if p.is_file()} == before


def test_review_only_returns_a_number_after_publication(interrupted, monkeypatch):
    output, seller_file, data = interrupted
    scope = issuer_scope(output.parent)
    reviews = []

    def confirm(manifest, record, profile):
        reviews.append((manifest["number"], record["seller"], profile["city"]))

    number = data["invoice"]["number"]
    assert recovery.pending_review(output, json.loads(seller_file.read_bytes())) == number
    with monkeypatch.context() as patch:
        patch.setattr(archive, "_remember_number", _offline)
        with pytest.raises(OSError, match="storage offline"):
            recovery.before_export(output, seller_file, "default", expected_output_scope=scope, confirm=confirm)
    assert reviews == [(number, data["seller"], "Bonn")]
    assert "last_invoice_number" not in json.loads(seller_file.read_bytes())
    assert archive.archive_documents(output) == []

    assert recovery.before_export(output, seller_file, "default", expected_output_scope=scope, confirm=confirm) == number
    assert len(reviews) == 2
    assert json.loads(seller_file.read_bytes())["last_invoice_number"] == number
    assert not (output / ".archive-pending").exists()
    assert recovery.before_export(output, seller_file, "default", expected_output_scope=scope, confirm=confirm) is None
    assert len(reviews) == 2
