"""Simulate local sync arrivals during invoice publication and recovery."""
from contextlib import suppress
from pathlib import Path

import pytest
from helpers import export_invoice
from test_archive_action_revisions import replacement
from test_archive_storage import publish, read_seller
from test_archive_storage import setup as setup
from test_invoice_revisions import SOURCE
from test_issuer_profiles import FORM, SELLER
from test_issuer_profiles import client as client

import app
import invoice_archive as archive


def test_recovery_rechecks_cancellation_from_legacy_journal(setup, monkeypatch):
    root, data = setup
    data["invoice"].update(doc_type="381", ref_number="CN-01")
    output = root / "output"
    pending = output / ".archive-pending"

    def interrupt(*args, **kwargs):
        raise OSError("Interrupted before first link")

    with monkeypatch.context() as patch:
        patch.setattr(archive, "_link_or_copy_checked", interrupt)
        with pytest.raises(OSError, match="Interrupted"):
            publish(root, data)
    # Older releases only stored the reference in the staged invoice.
    manifest = pending / "manifest.json"
    previous = archive._read(manifest)
    previous.pop("cancellation_reference", None)
    manifest.write_bytes(archive.canonical(previous))
    before = {p.name: p.read_bytes() for p in pending.iterdir()}
    (output / "Synced.json").write_bytes(archive.canonical({"invoice": {"number": "CN-01", "doc_type": "381"}}))
    with pytest.raises(archive.ArchiveError) as error:
        archive.recover_archive(output, root / "seller.json")
    assert error.value.code == "cancel_cancellation"
    assert before == {p.name: p.read_bytes() for p in pending.iterdir()}
    assert not list(output.glob("*.pdf"))
    assert "last_invoice_number" not in read_seller(root)


def test_foreign_cancellation_in_same_directory_does_not_block_manual_reference(setup):
    root, data = setup
    data["invoice"].update(doc_type="381", ref_number="CN-01")
    foreign = {"issuer_id": "other", "invoice": {"number": "CN-01", "doc_type": "381"}}
    path = root / "output" / "Synced.json"
    path.write_bytes(archive.canonical(foreign))
    assert not publish(root, data)["reused"]
    assert path.read_bytes() == archive.canonical(foreign)


def on_manifest_read(monkeypatch, output, sync):
    read = archive._read
    arrived = []

    def read_then_sync(path):
        manifest = read(path)
        if path == output / ".archive-pending" / "manifest.json" and not arrived:
            sync()
            arrived.append(path)
        return manifest

    monkeypatch.setattr(archive, "_read", read_then_sync)
    return arrived


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_other_language_invoice_arrives_during_manifest_read(client, monkeypatch, profile):
    # Sync a real English invoice for Beta while the German one for Alpha is staged.
    sync = replacement(client, profile)
    app.save_seller(SELLER)
    arrived = on_manifest_read(monkeypatch, app.OUTPUT_DIR, sync)
    form = dict(FORM, profile=profile, language="de", buyer_name="Alpha")
    result = export_invoice(client, data=form)
    assert arrived
    assert result.status_code == 409
    assert not list(app.OUTPUT_DIR.glob("Rechnung_*"))
    assert list(app.OUTPUT_DIR.glob("*.pdf")) == [app.OUTPUT_DIR / SOURCE]
    assert app.load_seller()["last_invoice_number"] == SELLER["last_invoice_number"]


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_renamed_number_owner_after_first_link_survives_recovery(setup, monkeypatch, profile):
    root, data = setup
    data["invoice"]["profile"] = profile
    output = root / "output"
    foreign = output / "Legacy.json"
    raw = archive.canonical({"invoice": {"number": data["invoice"]["number"]}})
    link = archive._link_or_copy_checked

    def sync_after_link(src, dst, checksum, **kwargs):
        link(src, dst, checksum, **kwargs)
        if dst.suffix == ".json":
            foreign.write_bytes(raw)

    with monkeypatch.context() as patch:
        patch.setattr(archive, "_link_or_copy_checked", sync_after_link)
        with pytest.raises(archive.ArchiveError):
            publish(root, data)
    for _ in range(2):
        # Recovery may remain blocked on a pending conflict or have rolled back.
        with archive.data_lock(root), suppress(archive.ArchiveError):
            archive.recover_archive(output, root / "seller.json")
        assert foreign.read_bytes() == raw
        assert not archive.archive_documents(output)
        assert "last_invoice_number" not in read_seller(root)


@pytest.mark.parametrize("stage", ["manifest", "linked", "completed"])
def test_publication_cleanup_preserves_new_sync_files(setup, monkeypatch, stage):
    root, data = setup
    output = root / "output"
    pending = output / ".archive-pending"
    name = "newly-synced.pdf"
    raw = b"unrelated invoice"
    link, rename = archive._link_or_copy_checked, Path.rename

    def sync_after_link(src, dst, checksum, **kwargs):
        link(src, dst, checksum, **kwargs)
        if dst.suffix == ".pdf":
            (pending / name).write_bytes(raw)

    def sync_after_rename(src, dst):
        result = rename(src, dst)
        if dst == output / ".archive-completed":
            (dst / name).write_bytes(raw)
        return result

    with monkeypatch.context() as patch:
        if stage == "manifest":
            on_manifest_read(patch, output, lambda: (pending / name).write_bytes(raw))
        elif stage == "linked":
            patch.setattr(archive, "_link_or_copy_checked", sync_after_link)
        else:
            patch.setattr(Path, "rename", sync_after_rename)
        if stage == "completed":
            publish(root, data)
        else:
            with pytest.raises(archive.ArchiveError, match="unexpected files"):
                publish(root, data)
            assert "last_invoice_number" not in read_seller(root)
    for _ in range(2):
        with archive.data_lock(root), suppress(archive.ArchiveError):
            archive.recover_archive(output, root / "seller.json")
        assert [p.read_bytes() for p in output.rglob(name)] == [raw]
    # A subsequent export must not sweep up a completed directory with foreign contents.
    with suppress(archive.ArchiveError):
        publish(root, dict(data, invoice=dict(data["invoice"], number="NEXT")))
    assert [p.read_bytes() for p in output.rglob(name)] == [raw]


@pytest.mark.parametrize("event", ["busy", "replaced"])
def test_cleanup_after_commit_leaves_unavailable_or_replaced_files(setup, monkeypatch, event):
    root, data = setup
    output = root / "output"
    completed = output / ".archive-completed"
    matches, unlink = archive._matches, Path.unlink
    observed = []

    def replace_after_hash(path, checksum):
        ok = matches(path, checksum)
        if path.parent == completed and path.suffix == ".pdf":
            incoming = output / "incoming.tmp"
            incoming.write_bytes(b"external")
            incoming.replace(path)
            observed.append(path)
        return ok

    def hold_file(path, *args, **kwargs):
        if path.parent == completed and path.suffix == ".pdf":
            observed.append(path)
            raise PermissionError("busy")
        unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        if event == "replaced":
            patch.setattr(archive, "_matches", replace_after_hash)
        else:
            patch.setattr(Path, "unlink", hold_file)
        result = publish(root, data)
    assert observed == [completed / result["filename"]]
    assert observed[0].read_bytes() == (b"external" if event == "replaced" else b"%PDF-test")
    assert (output / result["filename"]).read_bytes() == b"%PDF-test"
    assert read_seller(root)["last_invoice_number"] == data["invoice"]["number"]
    assert publish(root, data)["reused"]


@pytest.mark.parametrize("suffix", [".json", ".xml"])
def test_missing_published_file_keeps_only_recoverable_copy(setup, monkeypatch, suffix):
    root, data = setup
    data["invoice"]["profile"] = "xrechnung"
    output = root / "output"
    link = archive._link_or_copy_checked

    def remove_target(src, dst, checksum, **kwargs):
        link(src, dst, checksum, **kwargs)
        if dst.suffix == suffix:
            dst.unlink()

    with monkeypatch.context() as patch:
        patch.setattr(archive, "_link_or_copy_checked", remove_target)
        with pytest.raises(archive.ArchiveError, match="publication conflict"):
            publish(root, data)
    assert "last_invoice_number" not in read_seller(root)
    assert not archive.archive_documents(output)
    assert publish(root, data)["reused"]
    assert len(archive.archive_documents(output)) == 1
