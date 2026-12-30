"""Reconnecting a backup must distinguish a broken lock file from a busy archive."""
import errno
import json
import shutil
from pathlib import Path

import pytest
from test_issuer_profiles import client as client

import app


@pytest.mark.parametrize("default_folder", [False, True])
@pytest.mark.parametrize("failure", ["directory", "dangling_link", "read_only"])
def test_open_backup_from_unusable_lock_screen(client, tmp_path, default_folder, failure, monkeypatch):
    original = app.DATA_DIR
    backup = shutil.copytree(original, tmp_path / "backup")
    if default_folder:
        # Saving config.json must work even when its sibling archive lock is broken.
        monkeypatch.setattr(app, "BASE", original)
        monkeypatch.setattr(app, "CONFIG_FILE", original / "config.json")
    app.CONFIG_FILE.write_text(json.dumps({"data_dir": "" if default_folder else str(original)}))
    assert app._open_configured_archive()
    lock = original / ".erechnung.lock"
    if failure == "directory":
        lock.mkdir()
    elif failure == "dangling_link":
        lock.symlink_to(tmp_path / "missing")
    else:
        lock.touch()
        # The test runner may have permission to write through chmod(0400).
        real_open = Path.open

        def read_only(path, mode="r", *args, **kwargs):
            if path == lock and "+" in mode:
                raise PermissionError(errno.EACCES, "Read-only lock")
            return real_open(path, mode, *args, **kwargs)

        monkeypatch.setattr(Path, "open", read_only)
    page = client.get("/")
    assert page.status_code == 503 and "/data-dir/reconnect" in page.text
    response = client.post("/data-dir/reconnect", data={"data_dir": str(backup)}, follow_redirects=True)
    assert response.status_code == 200 and app.DATA_DIR == backup
    assert (original / "seller.json").read_bytes() == app.SELLER_FILE.read_bytes()
    assert not (tmp_path / "missing").exists()
    assert app._open_configured_archive() and app.DATA_DIR == backup


@pytest.mark.parametrize("event", ["repaired", "busy", "sharing_violation"])
def test_stale_reconnect_keeps_repaired_or_busy_archive(client, tmp_path, monkeypatch, event):
    original = app.DATA_DIR
    backup = shutil.copytree(original, tmp_path / "backup")
    lock = original / ".erechnung.lock"
    lock.mkdir()
    assert client.get("/").status_code == 503
    lock.rmdir()
    lock.touch()
    if event != "repaired":
        real_open = Path.open

        def busy(path, *args, **kwargs):
            if path == lock:
                if event == "busy":
                    raise BlockingIOError(errno.EAGAIN, "Busy")
                denied = PermissionError(errno.EACCES, "Sharing violation")
                denied.winerror = 32
                raise denied
            return real_open(path, *args, **kwargs)

        monkeypatch.setattr(Path, "open", busy)
    assert client.post("/data-dir/reconnect", data={"data_dir": str(backup)}).status_code == 303
    assert app.DATA_DIR == original and not app.CONFIG_FILE.exists()
    assert not (backup / ".erechnung.lock").exists()
