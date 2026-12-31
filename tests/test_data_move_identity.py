"""Reconnecting a verified copy and distinguishing Windows path spellings."""
import json
import shutil
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace

import pytest
from helpers import accept_existing_archive
from test_issuer_profiles import YEAR, number_on_page
from test_issuer_profiles import client as client

import app
import data_directory
import data_move


@pytest.mark.parametrize("restore", ["source", "backup"])
@pytest.mark.parametrize("reason", ["permissions", "changed_parent"])
def test_reopen_complete_copy_with_inaccessible_move_target(client, tmp_path, monkeypatch, restore, reason):
    source = app.DATA_DIR
    target = shutil.copytree(source, tmp_path / "mount" / "unavailable")
    safe = source if restore == "source" else shutil.copytree(source, tmp_path / "backup")
    pending = {"source": str(source), "fingerprint": data_move.Inventory.scan(source).fingerprint()}
    config = {"data_dir": str(target), "pending_move": pending}
    app.CONFIG_FILE.write_text(json.dumps(config))
    assert app._open_configured_archive()

    if reason == "permissions":
        # Mode bits do not reliably deny access on Windows or when running as root.
        samefile = Path.samefile

        def denied(path, other):
            if other == target:
                raise PermissionError
            return samefile(path, other)

        monkeypatch.setattr(Path, "samefile", denied)
        seller = safe / "seller.json"
        original = seller.read_bytes()
        seller.unlink()
        assert client.post("/data-dir/reconnect", data={"data_dir": str(safe)}).status_code == 503
        assert json.loads(app.CONFIG_FILE.read_bytes()) == config
        seller.write_bytes(original)
    else:
        target.parent.rename(tmp_path / "disconnected")
        target.parent.touch()

    assert client.post("/data-dir/reconnect", data={"data_dir": str(safe)}).status_code == 303
    assert app._open_configured_archive() and app.DATA_DIR == safe
    assert "pending_move" not in app._load_app_config()
    accept_existing_archive(client)
    assert number_on_page(app.app.test_client()) == f"{YEAR}-011"


def test_explicit_different_backup_remains_selectable_when_target_is_offline(client, tmp_path):
    source = app.DATA_DIR
    pending = {"source": str(source), "fingerprint": data_move.Inventory.scan(source).fingerprint()}
    backup = shutil.copytree(source, tmp_path / "backup")
    (backup / "customers.json").write_text("[]")
    assert data_move.may_reconnect(tmp_path / "offline", backup, {"pending_move": pending})


def test_configuration_changed_by_case_on_case_sensitive_share(monkeypatch):
    cfg = PureWindowsPath("C:/App/config.json")
    active = PureWindowsPath("X:/Archive/ClientA")
    restored = PureWindowsPath("X:/Archive/clienta")
    monkeypatch.setattr(data_directory, "Path", PureWindowsPath)
    state = data_directory.ConfigState()
    state.bound(cfg, {"data_dir": str(active)})
    assert state.matches(cfg, {"data_dir": str(active)}, cfg.parent, active)
    assert not state.matches(cfg, {"data_dir": str(restored)}, cfg.parent, active)


@pytest.mark.parametrize(("old_id", "new_id"), [(1, 2), (0, 0), (1, 1)])
def test_windows_case_only_reselection_requires_matching_folder_ids(old_id, new_id):
    class SharePath(PureWindowsPath):
        def resolve(self):
            return self

        def stat(self):
            return SimpleNamespace(st_dev=1, st_ino=old_id if self.name == "ClientA" else new_id)

    source = SharePath("X:/Archive/ClientA")
    target = SharePath("X:/Archive/clienta")
    if old_id and old_id == new_id:
        assert data_move._same_move_root(source, target)
    else:
        with pytest.raises(OSError, match="Ambiguous archive roots"):
            data_move.recover_profiles(source, target)


@pytest.mark.parametrize(("parent", "names"), [
    ("", ["Invoice_001-A", "Invoice_001-a"]),
    ("Invoice_001", ["Version", "version"]),
])
def test_windows_case_collisions_in_empty_history_folders_abort_scan(monkeypatch, parent, names):
    class SharePath(PureWindowsPath):
        def is_symlink(self):
            return False

        def is_junction(self):
            return False

        def is_dir(self):
            return True

    root = SharePath("X:/Archive")
    history = root / "output" / ".versions"
    monkeypatch.setattr(data_move, "Path", SharePath)
    monkeypatch.setattr(data_move.os, "walk", lambda *args, **kwargs: [(str(history / parent), names, [])])
    with pytest.raises(OSError, match="Ambiguous invoice history names"):
        list(data_move._history_files(root, history, set()))


def test_move_preserves_distinct_finder_settings_and_old_recovery_markers(client, tmp_path):
    source = app.OUTPUT_DIR
    target = tmp_path / "destination"
    output = target / "output"
    output.mkdir(parents=True)
    (source / ".DS_Store").write_bytes(b"old-view")
    (output / ".DS_Store").write_bytes(b"new-view")
    (source / "notes.txt").write_bytes(b"keep")
    assert app.set_data_dir(str(target)) == (True, "data_dir_ok")
    assert (source / ".DS_Store").read_bytes() == b"old-view"
    assert (output / ".DS_Store").read_bytes() == b"new-view"
    assert (output / "notes.txt").read_bytes() == b"keep"

    # Pre-1.7 markers can still include the target's Finder settings.
    inventory = data_move.Inventory.scan(target)
    hashes = inventory.hashes | {Path("output/.DS_Store"): data_directory.file_hash(output / ".DS_Store")}
    pending = {"source": str(source.parent), "fingerprint": data_move._fingerprint(hashes, inventory.histories)}
    assert data_move.may_reconnect(target, target, {"pending_move": pending})
    (output / "notes.txt").write_bytes(b"changed")
    assert not data_move.may_reconnect(target, target, {"pending_move": pending})
