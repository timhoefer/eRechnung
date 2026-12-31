"""Interruption and retry using fictional files. Never launch an installer."""
import os
import subprocess
import sys
import threading
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from test_update_packages import (
    INSTALL,
    LOCAL,
    NEW,
    PREF,
    START,
    STATUS,
    Response,
    confirmation,
    enable,
    signed,
    wait,
)
from test_update_packages import client as client
from test_update_packages import conn as conn
from test_update_packages import key as key
from test_windows_update import installer as installer

import app
import app_updates as updates
import update_installation
import update_packages as packages
import windows_update


def restart(client, monkeypatch):
    adapter = Mock()
    monkeypatch.setattr(app, "_downloads", packages.Downloads())
    monkeypatch.setitem(app.app.config, "UPDATE_INSTALLER", adapter)
    startup = client.post(START)
    adapter.install.assert_not_called()
    return startup.json


def test_restart_after_incomplete_install(client, conn, monkeypatch):
    enable(client)
    click = confirmation(client)
    assert client.post(INSTALL, headers=LOCAL, json=click).status_code == 202
    wait()
    request = app._downloads
    assert client.get(STATUS).json["download"] == "queued"
    # The second window must not claim a live install or mark it as failed.
    assert restart(client, monkeypatch)["download"] == "unavailable"
    assert client.get(STATUS).json["download"] == "unavailable"
    # Simulate the OS closing the previous process's file descriptors.
    request.job.release()
    assert client.get(STATUS).json["download"] == "install_failed"
    assert restart(client, monkeypatch)["download"] == "install_failed"
    assert client.post(INSTALL, headers=LOCAL, json=click).status_code == 409
    assert not updates.read_state(app.BASE / "update-check.json").get("install_claim")
    conn.return_value.getresponse.return_value = Response()
    assert client.post("/check-updates").status_code == 200
    wait()
    assert client.get(STATUS).json["download"] == "ready"
    assert confirmation(client) != click
    app.app.config["UPDATE_INSTALLER"].install.assert_not_called()


@pytest.mark.parametrize(("exit_byte", "installed"), [
    (b"", False), (b"\x01", False), (b"\x00", False), (b"\x00", True),
])
def test_windows_helper_result_after_restart(installer, client, key, monkeypatch, exit_byte, installed):
    monkeypatch.setattr(windows_update, "__version__", "1.6.3")
    monkeypatch.setitem(app.app.config, "UPDATE_PLATFORM", "windows")
    monkeypatch.setitem(app.app.config, "UPDATE_INSTALLER", windows_update)
    updates.fetch_release.return_value = signed(key, platform="windows")
    enable(client)
    assert client.post(INSTALL, headers=LOCAL, json=confirmation(client)).status_code == 202
    wait()
    assert client.get(STATUS).json["download"] == "queued"
    installation = app._downloads.job.installation

    def handoff(*args, **kwargs):
        assert Path(kwargs["env"]["ERECHNUNG_RECEIPT"]) == installation.receipt
        installation.receipt.touch(exist_ok=False)
        return Mock(poll=Mock(return_value=None))

    windows_update.subprocess.Popen.side_effect = handoff
    app._downloads.finish(windows_update, app._current_package)
    windows_update.subprocess.Popen.assert_called_once()
    assert not installation.owner.exists()
    installation.receipt.write_bytes(exit_byte)
    if installed:
        monkeypatch.setattr(app, "APP_VERSION", NEW)
    startup = restart(client, monkeypatch)
    assert startup["update_available"] is not installed
    assert (startup["download"] == "install_failed") is not installed
    state = updates.read_state(app.BASE / "update-check.json")
    assert state.get("failed_install") == (None if installed else NEW)
    assert "install_claim" not in state and "approval" not in state
    assert not installation.receipt.exists()


@pytest.mark.parametrize("phase", ["download", "install"])
@pytest.mark.parametrize("failure", ["create", "start"])
def test_worker_start_failure(phase, failure, client):
    if phase == "install":
        enable(client)
        payload = confirmation(client)
    else:
        response = client.post(PREF, headers=LOCAL, json={"enabled": True, "download": True})
        assert response.status_code == 200
    target = (threading, "Thread") if failure == "create" else (threading.Thread, "start")
    with patch.object(*target, side_effect=RuntimeError("can't start new thread")):
        if phase == "install":
            assert client.post(INSTALL, headers=LOCAL, json=payload).status_code == 503
        else:
            assert client.post(START).status_code == 200
    status = "install_failed" if phase == "install" else "failed"
    assert client.get(STATUS).json["download"] == status
    assert app._downloads.job.worker is None
    assert not list((app.BASE / "update-cache").glob("*.owner"))
    app._downloads.finish(app.app.config["UPDATE_INSTALLER"], app._current_package)
    app.app.config["UPDATE_INSTALLER"].finish_install.assert_not_called()
    assert client.post("/check-updates").status_code == 200
    wait()
    assert client.get(STATUS).json["download"] == "ready"


@pytest.mark.skipif(sys.platform != "win32", reason="Requires native Windows file sharing")
def test_windows_exclusive_receipt_owns_handoff(tmp_path):
    # No setup file or process. Exercise only the native exclusive handle.
    (tmp_path / "update-cache").mkdir()
    installation = update_installation.Installation(tmp_path, "a" * 32)
    script = """
        $ErrorActionPreference = 'Stop'
        $receipt = [IO.File]::Open($env:ERECHNUNG_RECEIPT, 'CreateNew', 'Write', 'None')
        try {
            for ($i = 0; $i -lt 200; $i++) {
                if ([IO.File]::Exists($env:ERECHNUNG_RELEASE)) { break }
                Start-Sleep -Milliseconds 50
            }
            $receipt.WriteByte(1)
        } finally { $receipt.Dispose() }
    """
    release = tmp_path / "allow-exit"
    env = dict(os.environ, ERECHNUNG_RECEIPT=str(installation.receipt), ERECHNUNG_RELEASE=str(release))
    with subprocess.Popen(windows_update._command(script), env=env) as helper:
        try:
            for _ in range(100):
                if installation.receipt.exists():
                    break
                assert helper.poll() is None
                threading.Event().wait(0.05)
            assert installation.receipt.exists()
            assert installation.outcome() == "applying"
            assert update_installation.setup_running(tmp_path)
        finally:
            release.touch()
            helper.wait(timeout=15)
        assert helper.returncode == 0
    assert installation.outcome() == "failed"
    assert not update_installation.setup_running(tmp_path)


def test_relaunch_during_windows_setup_preserves_its_claim(client, monkeypatch):
    enable(client)
    assert client.post(INSTALL, headers=LOCAL, json=confirmation(client)).status_code == 202
    wait()
    job = app._downloads.job
    job.release()
    with monkeypatch.context() as running:
        running.setattr(update_installation.Installation, "outcome", lambda _: "applying")
        assert restart(client, monkeypatch)["download"] == "installing"
        assert client.post("/check-updates").json["download"] == "installing"
        assert updates.read_state(app.BASE / "update-check.json")["install_claim"] == job.package.approval
        updates.fetch_release.assert_called_once()
    assert client.get(STATUS).json["download"] == "install_failed"


def test_abrupt_process_exit_releases_ownership(tmp_path):
    (tmp_path / "update-cache").mkdir()
    token = "b" * 32
    # Deliberately skip normal cleanup, leaving a marker without an OS lock.
    code = (
        "import os, sys, pathlib, update_installation; "
        "claim = update_installation.Installation(pathlib.Path(sys.argv[1]), sys.argv[2]); "
        "claim.acquire(); os._exit(0)"
    )
    subprocess.run([sys.executable, "-c", code, str(tmp_path), token], check=True, timeout=15,
                   cwd=Path(__file__).resolve().parents[1])
    installation = update_installation.Installation(tmp_path, token)
    assert installation.owner.exists()
    assert installation.outcome() == "interrupted"


def test_windows_setup_survives_download_consent_toggle(client, conn, key, monkeypatch):
    monkeypatch.setitem(app.app.config, "UPDATE_PLATFORM", "windows")
    updates.fetch_release.return_value = signed(key, platform="windows")
    enable(client)
    assert client.post(INSTALL, headers=LOCAL, json=confirmation(client)).status_code == 202
    wait()
    installation = app._downloads.job.installation
    app._downloads.finish(app.app.config["UPDATE_INSTALLER"], app._current_package)
    installation.receipt.touch()
    monkeypatch.setattr(update_installation, "_setup_outcome", lambda _: "applying")
    assert restart(client, monkeypatch)["download"] == "installing"
    for enabled in (False, True):
        conn.return_value.getresponse.return_value = Response()
        body = {"enabled": True, "download": enabled, "downloads_only": True}
        assert client.post(PREF, headers=LOCAL, json=body).status_code == 200
    wait()
    assert client.get(STATUS).json["download"] == "installing"
    stale = {"version": NEW, "job": app._downloads.job.identity}
    assert client.post(INSTALL, headers=LOCAL, json=stale).status_code == 409
    app.app.config["UPDATE_INSTALLER"].install.assert_not_called()


def test_stale_owner_before_claim_allows_new_click(client, monkeypatch):
    enable(client)
    installation = update_installation.Installation(app.BASE, app._downloads.job.package.approval)
    # A previous process created its marker and died before writing install_claim.
    installation.owner.touch(exist_ok=False)
    assert "install_claim" not in updates.read_state(app.BASE / "update-check.json")
    restart(client, monkeypatch)
    wait()
    assert client.get(STATUS).json["download"] == "ready"
    assert client.post(INSTALL, headers=LOCAL, json=confirmation(client)).status_code == 202
    wait()
    assert client.get(STATUS).json["download"] == "queued"
    assert installation.outcome() == "active"
    app._downloads.finish(app.app.config["UPDATE_INSTALLER"], app._current_package)
    app.app.config["UPDATE_INSTALLER"].finish_install.assert_called_once()
    assert not installation.owner.exists()


def test_live_owner_is_never_replaced_or_unlinked(tmp_path):
    (tmp_path / "update-cache").mkdir()
    first = update_installation.Installation(tmp_path, "c" * 32)
    second = update_installation.Installation(tmp_path, "c" * 32)
    first.acquire()
    try:
        with pytest.raises(OSError):
            second.acquire()
        second.close()
        assert second.outcome() == "active"
    finally:
        first.close()
    assert not first.owner.exists()
