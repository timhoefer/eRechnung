"""Upgrade copies must round-trip user data or leave the original alone."""
import hashlib
import json
import os
import stat
from pathlib import Path
from zipfile import ZipFile

import pytest

import upgrade_snapshot as snapshots
from upgrade_snapshot import SnapshotError, create_snapshot, restore_snapshot, verify_snapshot

VERSION = "1.7.0-rc.1"


def write(path: Path, content: bytes = b"example") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def files(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes()
            for path in root.rglob("*") if path.is_file()}


@pytest.mark.parametrize("custom", [False, True])
@pytest.mark.parametrize("legacy", [False, True])
def test_restore_profile_counters_and_all_nested_history(tmp_path, custom, legacy):
    base = tmp_path / "Application Support"
    root = tmp_path / "Cloud" if custom else base
    write(root / "seller.json", b'{"name":"Example","last_invoice_number":"2026-010"}')
    write(root / "customers.json", b'[{"name":"Example","items":[]}]')
    write(root / "invoice_designs.json", b'{"version":1,"templates":{},"assignments":{}}')
    write(root / "issuer_preferences.json", b'{"default_issuer":"default"}')
    write(root / "output" / "Rechnung.pdf", b"pdf" * 500_000)
    write(root / "output" / ".Rechnung.pdf.validation")
    write(root / "output" / ".versions" / "Rechnung" / "v1" / "Rechnung.pdf")
    write(root / "output" / ".archive-pending" / "previous" / "Rechnung.json")
    write(root / "output" / "Zusätze" / "extra.bin", bytes(range(256)))
    profile = root / "issuers" / ("b" * 32)
    write(profile / "seller.json", b'{"last_invoice_number":"2026-023"}')
    write(profile / "output" / "Invoice_2026-023.xml")
    write(profile / "output" / "Invoice_2026-023.json")
    write(root / "exports" / "2026" / "Export.csv")
    (profile / "output" / ".versions" / "Invoice" / "v1").mkdir(parents=True)
    if not legacy:
        write(root / "output" / ".erechnung-archive-id", b"stable-identifier")
    expected = files(root)

    config = json.dumps({"data_dir": str(root) if custom else "", "keep": True}).encode()
    write(base / "config.json", config)
    write(base / ".erechnung-installation.json")
    write(base / "cache" / "font.conf")
    write(base / "Backups" / "earlier.zip")
    write(root / ".erechnung.lock")
    write(profile / ".erechnung.lock")
    if custom:
        write(base / "seller.json", b"unrelated default")
        write(root / "config.json", b"unrelated config")
    before = files(tmp_path)

    backup = create_snapshot(base, root, VERSION)
    assert backup.parent == base / "Backups"
    assert VERSION in backup.name
    if os.name == "posix":
        assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    manifest = verify_snapshot(backup)
    assert manifest["version"] == VERSION
    assert manifest["files"].keys() == {"config.json", *("data/" + key for key in expected)}
    for key, content in expected.items():
        info = manifest["files"]["data/" + key]
        assert info["size"] == len(content)
        assert info["sha256"] == hashlib.sha256(content).hexdigest()

    restored = restore_snapshot(backup, tmp_path / "recovery")
    assert restored == tmp_path / "recovery" / "data"
    assert (restored.parent / "config.json").read_bytes() == config
    assert files(restored) == expected
    assert (restored / profile.relative_to(root) / "output/.versions/Invoice/v1").is_dir()
    assert (restored / "output/Rechnung.pdf").stat().st_mtime_ns == (root / "output/Rechnung.pdf").stat().st_mtime_ns
    assert all((tmp_path / name).read_bytes() == value for name, value in before.items())


def test_independent_backups_never_overwrite_an_earlier_copy_or_destination(tmp_path):
    base = tmp_path / "local"
    (base / "output").mkdir(parents=True)
    first = create_snapshot(base, base, VERSION)
    write(base / "customers.json", b"[]")
    second = create_snapshot(base, base, VERSION)
    assert first != second
    dest = tmp_path / "recovery"
    data = restore_snapshot(first, dest)
    assert (data / "output").is_dir() and not (dest / "config.json").exists()
    assert files(data) == {}
    write(data / "user-file", b"keep")
    with pytest.raises(SnapshotError):
        restore_snapshot(second, dest)
    assert files(data) == {"user-file": b"keep"}
    assert files(restore_snapshot(second, tmp_path / "another")) == {"customers.json": b"[]"}


@pytest.mark.parametrize("change", ["new", "replace", "missing", "empty_folder", "settings"])
def test_failed_if_sync_changes_data_before_publication(tmp_path, monkeypatch, change):
    base = tmp_path / "app"
    source = tmp_path / "selected"
    write(base / "config.json", b"{}")
    file = source / "output" / "Invoice.pdf"
    write(file)
    verify = snapshots.verify_snapshot

    def change_after_verify(path):
        result = verify(path)
        if change == "new":
            write(source / "output" / "new.xml")
        if change == "replace":
            stamp = file.stat()
            write(file, b"changed")
            os.utime(file, ns=(stamp.st_mtime_ns, stamp.st_mtime_ns))
        if change == "missing":
            file.unlink()
        if change == "empty_folder":
            (source / "exports").mkdir()
        if change == "settings":
            (base / "config.json").unlink()
        return result

    monkeypatch.setattr(snapshots, "verify_snapshot", change_after_verify)
    with pytest.raises(SnapshotError):
        create_snapshot(base, source, VERSION)
    assert not list((base / "Backups").iterdir())


@pytest.mark.parametrize("kind", ["file", "folder", "backup", "ancestor", "config"])
def test_no_links_in_data_or_backup_storage(tmp_path, kind):
    base = tmp_path / "base"
    target = tmp_path / "target"
    write(target / "hidden.json")
    (base / "output").mkdir(parents=True)
    link = {
        "file": base / "output" / "file",
        "folder": base / "output" / "folder",
        "backup": base / "Backups",
        "ancestor": tmp_path / "alias",
        "config": base / "config.json",
    }[kind]
    directory = kind not in {"file", "config"}
    try:
        link.symlink_to(target if directory else target / "hidden.json", target_is_directory=directory)
    except OSError:
        pytest.skip("Symlink creation unavailable")
    source = base
    if kind == "ancestor":
        (target / "archive/output").mkdir(parents=True)
        source = link / "archive"
    with pytest.raises(SnapshotError):
        create_snapshot(base, source, VERSION)
    assert files(target) == {"hidden.json": b"example"}


@pytest.mark.parametrize("broken", ["checksum", "missing", "invalid_json", "truncated", "outside"])
def test_corrupt_backup_does_not_leave_partial_recovery(tmp_path, broken):
    source = tmp_path / "source"
    write(source / "output" / "hello.pdf")
    good = create_snapshot(source, source, VERSION)
    other = tmp_path / "invalid.zip"
    with ZipFile(good) as original:
        content = {name: original.read(name) for name in original.namelist()}
    if broken == "missing":
        del content["data/output/hello.pdf"]
    if broken == "checksum":
        content["data/output/hello.pdf"] = b"changed"
    if broken == "invalid_json":
        content["manifest.json"] = b"{"
    if broken == "outside":
        manifest = json.loads(content["manifest.json"])
        name = "data/output/../../../outside"
        manifest["files"][name] = manifest["files"].pop("data/output/hello.pdf")
        content[name] = content.pop("data/output/hello.pdf")
        content["manifest.json"] = json.dumps(manifest).encode()
    with ZipFile(other, "w") as archive:
        for name, data in content.items():
            archive.writestr(name, data)
    if broken == "truncated":
        other.write_bytes(good.read_bytes()[:-32])
    with pytest.raises(SnapshotError):
        verify_snapshot(other)
    with pytest.raises(SnapshotError):
        restore_snapshot(other, tmp_path / "restored")
    assert not (tmp_path / "restored").exists()
    assert not list(tmp_path.glob(".restore-*"))
    assert not (tmp_path / "outside").exists()
    assert (source / "output" / "hello.pdf").read_bytes() == b"example"


@pytest.mark.parametrize("action", ["create", "restore"])
def test_running_out_of_space_never_publishes_partial_data(tmp_path, monkeypatch, action):
    source = tmp_path / "source"
    write(source / "output" / "hello.pdf")
    original = create_snapshot(source, source, VERSION)
    before = files(tmp_path)

    def no_space(*args):
        raise OSError("Temporary write failure")

    monkeypatch.setattr(os, "fsync", no_space)
    with pytest.raises(SnapshotError):
        if action == "create":
            create_snapshot(source, source, VERSION)
        else:
            restore_snapshot(original, tmp_path / "new")
    assert files(tmp_path) == before
    assert not (tmp_path / "new").exists()


@pytest.mark.parametrize("legacy", [False, True])
def test_upgraded_archive_identity_survives_restore_without_touching_source(tmp_path, legacy):
    root = tmp_path / "source"
    write(root / "output" / "example.pdf")
    identity = "abc123de" * 4
    marker = Path("output/.erechnung-archive-id")
    if not legacy:
        write(root / marker, identity.encode("ascii"))
    before = files(root)
    backup = create_snapshot(root, root, VERSION, archive_id=identity)
    manifest = verify_snapshot(backup)
    assert manifest["archive_id"] == identity
    assert ("data/output/.erechnung-archive-id" in manifest["files"]) == (not legacy)
    restored = restore_snapshot(backup, tmp_path / "recovery")
    assert files(restored) == before | {marker.as_posix(): identity.encode("ascii")}
    assert (root / marker).exists() == (not legacy)


@pytest.mark.parametrize("identity", ["", "../not-an-id", "0" * 31, "a" * 32])
def test_wrong_or_invalid_identity_prevents_backup(tmp_path, identity):
    write(tmp_path / "output/.erechnung-archive-id", b"b" * 32)
    with pytest.raises(SnapshotError):
        create_snapshot(tmp_path, tmp_path, VERSION, archive_id=identity)
    assert files(tmp_path) == {"output/.erechnung-archive-id": b"b" * 32}


def test_unexpected_changes_cannot_hide_behind_unchanged_timestamps(tmp_path, monkeypatch):
    file = tmp_path / "output" / "example.pdf"
    write(file, b"example")
    original_stat = snapshots._stat
    stamp = original_stat(file, False)
    verify = snapshots.verify_snapshot

    def sync(path):
        result = verify(path)
        write(file, b"changed")
        return result

    def same_timestamp(path, directory):
        return stamp if path == file else original_stat(path, directory)

    monkeypatch.setattr(snapshots, "verify_snapshot", sync)
    monkeypatch.setattr(snapshots, "_stat", same_timestamp)
    with pytest.raises(SnapshotError):
        create_snapshot(tmp_path, tmp_path, VERSION)
    assert files(tmp_path) == {"output/example.pdf": b"changed"}


@pytest.mark.parametrize("operation", ["create", "restore"])
def test_unrelated_concurrent_arrival_survives_publication(tmp_path, monkeypatch, operation):
    write(tmp_path / "output" / "example.pdf")
    backup = create_snapshot(tmp_path, tmp_path, VERSION)
    publish = snapshots._rename_exclusive

    def conflict(source, target):
        if operation == "create":
            write(target, b"other backup")
        else:
            write(target / "important", b"unrelated file")
        publish(source, target)

    monkeypatch.setattr(snapshots, "_rename_exclusive", conflict)
    with pytest.raises(SnapshotError):
        if operation == "create":
            create_snapshot(tmp_path, tmp_path, VERSION)
        else:
            restore_snapshot(backup, tmp_path / "recovery")
    if operation == "create":
        arrival, = set(backup.parent.iterdir()) - {backup}
        assert arrival.read_bytes() == b"other backup"
    else:
        assert files(tmp_path / "recovery") == {"important": b"unrelated file"}
    assert verify_snapshot(backup)["version"] == VERSION
