"""Metadata refreshes while a cloud folder is being read for an update."""
import os
from pathlib import Path
from unittest.mock import Mock

import pytest

import upgrade_snapshot as snapshots

VERSION = "1.7.2"


@pytest.fixture
def pause(monkeypatch):
    wait = Mock()
    monkeypatch.setattr(snapshots, "sleep", wait)
    return wait


@pytest.fixture
def profile(tmp_path, monkeypatch):
    base = tmp_path / "local"
    source = tmp_path / "cloud"
    base.mkdir()
    (source / "output").mkdir(parents=True)
    invoice = source / "output" / "example.pdf"
    invoice.write_bytes(b"invoice")
    # Model ctime explicitly so this also exercises Unix metadata churn on Windows.
    original = snapshots._stat
    revision = [0]

    def stat(path, directory):
        stamp = original(path, directory)
        if path == invoice:
            return (*stamp[:-1], stamp[-1] + revision[0])
        return stamp

    def change():
        revision[0] += 1

    monkeypatch.setattr(snapshots, "_stat", stat)
    return base, source, invoice, change


@pytest.mark.parametrize("when", ["before_copy", "before_verify", "after_read"])
def test_refresh_during_backup_retries_and_publishes_only_one_complete_copy(profile, monkeypatch, pause, when):
    base, source, invoice, change = profile
    target = {"before_copy": "_write_snapshot", "before_verify": "verify_snapshot",
              "after_read": "_copy_digest"}[when]
    original = getattr(snapshots, target)
    refreshed = False

    def refresh(*args, **kwargs):
        nonlocal refreshed
        if when == "after_read":
            result = original(*args, **kwargs)
            if not refreshed and len(args) == 1 and Path(args[0].name) == invoice:
                refreshed = True
                change()
            return result
        if not refreshed:
            refreshed = True
            change()
        return original(*args, **kwargs)

    monkeypatch.setattr(snapshots, target, refresh)
    backup = snapshots.create_snapshot(base, source, VERSION)
    assert refreshed and list((base / "Backups").iterdir()) == [backup]
    pause.assert_called_once()
    restored = snapshots.restore_snapshot(backup, base / "restored")
    assert (restored / "output" / invoice.name).read_bytes() == invoice.read_bytes() == b"invoice"


@pytest.mark.parametrize("settles", [True, False])
def test_sync_retry_is_bounded_and_removes_each_staged_copy(profile, monkeypatch, pause, settles):
    base, source, _, change = profile
    verify = snapshots.verify_snapshot
    attempts = []

    def syncing(path):
        attempts.append(path)
        if not settles or len(attempts) < 3:
            change()
        return verify(path)

    def waiting(delay):
        assert delay > 0
        assert not list((base / "Backups").iterdir())

    pause.side_effect = waiting
    monkeypatch.setattr(snapshots, "verify_snapshot", syncing)
    if settles:
        backup = snapshots.create_snapshot(base, source, VERSION)
        assert list((base / "Backups").iterdir()) == [backup]
    else:
        with pytest.raises(snapshots.SnapshotUnstable):
            snapshots.create_snapshot(base, source, VERSION)
        assert not list((base / "Backups").iterdir())
    assert len(set(attempts)) == 3 and pause.call_count == 2


@pytest.mark.parametrize("event", ["same_size_before_copy", "same_size", "missing", "new", "switch", "destination", "link"])
def test_retry_cannot_adopt_changed_data(profile, monkeypatch, pause, event):
    base, source, invoice, change = profile
    phase = "_write_snapshot" if event == "same_size_before_copy" else "verify_snapshot"
    original = getattr(snapshots, phase)

    def refresh_once(*args):
        if not pause.called:
            change()
        return original(*args)

    def edit_while_waiting(delay):
        if event.startswith("same_size"):
            before = invoice.stat()
            invoice.write_bytes(b"changed")
            os.utime(invoice, ns=(before.st_atime_ns, before.st_mtime_ns))
        elif event == "missing":
            invoice.unlink()
        elif event == "new":
            (invoice.parent / "new.xml").write_bytes(b"new")
        elif event == "switch":
            previous = source.rename(source.with_name("previous"))
            invoice.parent.mkdir(parents=True)
            (previous / "output" / invoice.name).rename(invoice)
        elif event == "destination":
            (base / "Backups").rename(base / "previous")
            (base / "Backups").mkdir()
        else:
            other = invoice.rename(source / "other")
            try:
                invoice.symlink_to(other)
            except OSError:
                pytest.skip("Symlink creation unavailable")

    monkeypatch.setattr(snapshots, phase, refresh_once)
    pause.side_effect = edit_while_waiting
    with pytest.raises(snapshots.SnapshotError) as error:
        snapshots.create_snapshot(base, source, VERSION)
    assert not isinstance(error.value, snapshots.SnapshotUnstable)
    pause.assert_called_once()
    assert not list((base / "Backups").iterdir())


def test_changed_bytes_take_precedence_over_a_metadata_refresh(profile, monkeypatch, pause):
    base, source, invoice, change = profile
    verify = snapshots.verify_snapshot

    def edit(path):
        before = invoice.stat()
        invoice.write_bytes(b"changed")
        os.utime(invoice, ns=(before.st_atime_ns, before.st_mtime_ns))
        change()
        return verify(path)

    monkeypatch.setattr(snapshots, "verify_snapshot", edit)
    with pytest.raises(snapshots.SnapshotError):
        snapshots.create_snapshot(base, source, VERSION)
    pause.assert_not_called()
    assert not list((base / "Backups").iterdir())


@pytest.mark.parametrize("error", [PermissionError(), OSError("no space"), snapshots.SnapshotError()])
def test_storage_and_verification_failures_do_not_retry(profile, monkeypatch, pause, error):
    base, source, _, _ = profile
    monkeypatch.setattr(snapshots, "verify_snapshot", Mock(side_effect=error))
    with pytest.raises(snapshots.SnapshotError):
        snapshots.create_snapshot(base, source, VERSION)
    pause.assert_not_called()
    assert not list((base / "Backups").iterdir())
