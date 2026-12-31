"""Simultaneous local apps must agree on one active archive."""
import json
import os
import shutil
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath

import pytest
from helpers import accept_existing_archive
from test_issuer_profiles import client as client

import app
import data_move
from invoice_archive import config_lock, data_lock


@pytest.mark.parametrize("operation", ["reconnect", "move"])
def test_two_processes_cannot_confirm_different_backups(client, tmp_path, monkeypatch, request, operation):
    # Both processes have their own DATA_LOCK and lock different target archives.
    # Run the same pytest fixture in a child to attempt B just before A commits.
    worker = os.environ.get("ERECHNUNG_TEST_CONCURRENT_RECONNECT")
    root = Path(worker) if worker else tmp_path
    monkeypatch.setattr(app, "BASE", root)
    monkeypatch.setattr(app, "CONFIG_FILE", root / "config.json")
    source = root / ("offline" if operation == "reconnect" else "data")
    original = {"data_dir": str(source), "seen_announcements": ["previous"]}

    if worker:
        assert app._open_configured_archive()
        observed = app._load_app_config()
        if operation == "reconnect":
            assert observed == original
        else:
            assert app.DATA_DIR == root / "A" and observed["pending_move"]["source"] == str(source)
        result = client.post("/data-dir/reconnect", data={"data_dir": str(root / "B")})
        assert result.status_code == 503
        assert app._load_app_config() == observed
        return

    for name in ("A", "B"):
        shutil.copytree(app.DATA_DIR, root / name)
    app.CONFIG_FILE.write_text(json.dumps(original), encoding="utf-8")
    assert app._open_configured_archive()
    replace = os.replace
    cleanup = data_move.VerifiedMove.cleanup
    competed = False

    def try_other_backup():
        nonlocal competed
        subprocess.run(
            [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q",
             f"{__file__}::{request.node.name}"],
            env={**os.environ, "ERECHNUNG_TEST_CONCURRENT_RECONNECT": str(root)},
            check=True, timeout=30,
        )
        competed = True

    def before_replace(old, new):
        if new == app.CONFIG_FILE:
            try_other_backup()
        return replace(old, new)

    def before_cleanup(move):
        try_other_backup()
        return cleanup(move)

    with monkeypatch.context() as phase:
        if operation == "reconnect":
            phase.setattr(os, "replace", before_replace)
            assert client.post("/data-dir/reconnect", data={"data_dir": str(root / "A")}).status_code == 303
        else:
            phase.setattr(data_move.VerifiedMove, "cleanup", before_cleanup)
            assert app.set_data_dir(str(root / "A")) == (True, "data_dir_ok")
    assert competed
    accept_existing_archive(client)
    assert client.post("/whats-new/seen", json={"id": app.ANNOUNCEMENT["id"]}).status_code == 200
    assert app._open_configured_archive() and app.DATA_DIR == root / "A"
    assert app._load_app_config() == {
        "data_dir": str(root / "A"),
        "seen_announcements": ["previous", app.ANNOUNCEMENT["id"]],
    }


@pytest.mark.parametrize("operation", ["reconnect", "acknowledge"])
def test_config_selection_rechecked_after_taking_shared_lock(client, tmp_path, monkeypatch, operation):
    target = shutil.copytree(app.DATA_DIR, tmp_path / "backup")
    current = tmp_path / "offline" if operation == "reconnect" else app.DATA_DIR
    app.CONFIG_FILE.write_text(json.dumps({"data_dir": str(current)}), encoding="utf-8")
    assert app._open_configured_archive()
    if operation == "acknowledge":
        accept_existing_archive(client)
    winner = {"data_dir": str(tmp_path / "winner"), "seen_announcements": ["other"]}

    @contextmanager
    def after_other_writer(config):
        config.write_text(json.dumps(winner), encoding="utf-8")
        with config_lock(config):
            yield

    monkeypatch.setattr(app, "config_lock", after_other_writer)
    if operation == "reconnect":
        response = client.post("/data-dir/reconnect", data={"data_dir": str(target)})
    else:
        response = client.post("/whats-new/seen", json={"id": app.ANNOUNCEMENT["id"]})
    assert response.status_code == 503
    assert app._load_app_config() == winner
    assert app.DATA_DIR == current


def test_config_lock_independent_of_active_default_archive(tmp_path):
    with data_lock(tmp_path):
        with config_lock(tmp_path / "config.json"):
            assert (tmp_path / ".erechnung.config.lock").is_file()


def test_broken_settings_lock_keeps_original_archive(client, tmp_path):
    original = app.DATA_DIR
    app.CONFIG_FILE.write_text(json.dumps({"data_dir": str(original)}), encoding="utf-8")
    assert app._open_configured_archive()
    saved = app.CONFIG_FILE.read_bytes()
    (tmp_path / ".erechnung.config.lock").mkdir()
    assert not app.set_data_dir(str(tmp_path / "new"))[0]
    assert app._open_configured_archive() and app.DATA_DIR == original
    assert app.SELLER_FILE.exists() and app.CONFIG_FILE.read_bytes() == saved


def test_reentrant_archive_lock_distinguishes_case_sensitive_windows_folders(tmp_path):
    roots = {"A": tmp_path / "first", "a": tmp_path / "second"}
    for folder in roots.values():
        folder.mkdir()

    class SharePath(PureWindowsPath):
        def resolve(self):
            return self

        def stat(self):
            return roots[self.name].stat()

        def __truediv__(self, filename):
            return roots[self.name] / filename

    first, second = SharePath("X:/A"), SharePath("X:/a")
    assert first == second
    with data_lock(first), data_lock(second, blocking=False):
        assert all((folder / ".erechnung.lock").is_file() for folder in roots.values())
