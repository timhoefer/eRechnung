"""Exercise the local updater only with test keys, a fake package and simulated handoff."""

from threading import Event
from unittest.mock import Mock

import pytest
import test_update_packages
from test_update_lifecycle import tab
from test_update_packages import (
    INSTALL,
    LOCAL,
    NEW,
    START,
    STATUS,
    Response,
    confirmation,
    enable,
    signed,
    wait,
)
from test_update_packages import browser as browser
from test_update_packages import client as client
from test_update_packages import conn as conn
from test_update_packages import key as key

import app
import app_updates as updates
import update_packages as packages


def test_other_instance_has_already_staged_package(client, monkeypatch, conn):
    enable(client)
    first, first_adapter = app._downloads, app.app.config["UPDATE_INSTALLER"]
    assert client.get(STATUS).json["download"] == "ready"
    click = confirmation(client)
    with monkeypatch.context() as second:
        # Keep the second queue (and its live process lease) alive for the assertion.
        other = packages.Downloads()
        second.setattr(app, "_downloads", other)
        second.setitem(app.app.config, "UPDATE_INSTALLER", Mock())
        client.post(START)
        wait()
        assert client.get(STATUS).json["download"] == "ready"
        assert client.post(INSTALL, headers=LOCAL, json=confirmation(client)).status_code == 202
        wait()
        assert client.get(STATUS).json["download"] == "queued"
    assert app._downloads is first
    status = client.get(STATUS).json["download"]
    result = client.post(INSTALL, headers=LOCAL, json=click)
    wait()
    first_adapter.install.assert_not_called()
    assert (status, result.status_code) == ("unavailable", 409)


def fail_handoff(client, monkeypatch):
    enable(client)
    adapter = app.app.config["UPDATE_INSTALLER"]
    assert client.post(INSTALL, headers=LOCAL, json=confirmation(client)).status_code == 202
    wait()
    assert client.get(STATUS).json["download"] == "queued"
    adapter.finish_install.side_effect = OSError("Exchange failed")
    with pytest.raises(OSError, match="Exchange failed"):
        app._downloads.finish(adapter, app._current_package)
    adapter.finish_install.assert_called_once()
    monkeypatch.setattr(app, "_downloads", packages.Downloads())
    return adapter


def test_failed_handoff_is_visible_on_restart(client, monkeypatch, conn):
    adapter = fail_handoff(client, monkeypatch)
    info = client.post(START).json
    assert info["download"] == "install_failed"
    assert client.get(STATUS).json["download"] == "install_failed"
    assert app._current_package() is None
    conn.assert_called_once()
    updates.fetch_release.assert_called_once()
    adapter.install.assert_called_once()


def test_failed_handoff_lock_is_visible_on_restart(client, monkeypatch, conn):
    enable(client)
    adapter = app.app.config["UPDATE_INSTALLER"]
    assert client.post(INSTALL, headers=LOCAL, json=confirmation(client)).status_code == 202
    wait()
    assert client.get(STATUS).json["download"] == "queued"
    # A transient error acquiring the lock must not strand the install claim.
    with monkeypatch.context() as unavailable:
        unavailable.setattr(packages, "_approval_lock", Mock(side_effect=OSError("lock unavailable")))
        with pytest.raises(OSError, match="lock unavailable"):
            app._downloads.finish(adapter, app._current_package)
    adapter.finish_install.assert_not_called()
    adapter.cancel_install.assert_called_once()
    monkeypatch.setattr(app, "_downloads", packages.Downloads())
    assert client.post(START).json["download"] == "install_failed"
    assert client.get(STATUS).json["download"] == "install_failed"
    conn.assert_called_once()
    conn.return_value.getresponse.return_value = Response()
    assert client.post("/check-updates").status_code == 200
    wait()
    assert client.get(STATUS).json["download"] == "ready"
    adapter.install.assert_called_once()


def test_old_installer_preserves_new_download_from_second_instance(client, conn, key, monkeypatch):
    enable(client)
    first, adapter = app._downloads, app.app.config["UPDATE_INSTALLER"]
    paused, resume = Event(), Event()
    lock = packages._approval_lock

    def before_cache_lock(base):
        # Pause the first installer after hashing but before acquiring the
        # shared cache lock. The new approval must win when it resumes.
        if not paused.is_set():
            paused.set()
            assert resume.wait(10)
        return lock(base)

    monkeypatch.setattr(packages, "_approval_lock", before_cache_lock)
    assert client.post(INSTALL, headers=LOCAL, json=confirmation(client)).status_code == 202
    replacement = b"new signed package"
    try:
        assert paused.wait(5)
        second = packages.Downloads()
        monkeypatch.setattr(app, "_downloads", second)
        monkeypatch.setitem(app.app.config, "UPDATE_INSTALLER", Mock())
        monkeypatch.setattr(test_update_packages, "DATA", replacement)
        conn.return_value.getresponse.return_value = Response(replacement)
        updates.fetch_release.return_value = signed(key, release_version="1.6.5")
        assert client.post("/check-updates").json["latest"] == "1.6.5"
        wait()
        assert client.get(STATUS).json["download"] == "ready"
    finally:
        resume.set()
        first.job.worker.join(timeout=5)
    assert not first.job.worker.is_alive()
    adapter.install.assert_not_called()
    assert second.job.cache.read_bytes() == replacement
    assert client.get(STATUS).json["download"] == "ready"


def test_claim_survives_overlap_before_worker_moves_cache(client, monkeypatch):
    enable(client)
    click = confirmation(client)
    first = app._downloads
    pause, resume = Event(), Event()
    check = packages._check_file

    def before_move(path, package):
        if path.name == "package":
            pause.set()
            assert resume.wait(10)
        check(path, package)

    with monkeypatch.context() as second:
        queue = packages.Downloads()
        second.setattr(app, "_downloads", queue)
        second.setitem(app.app.config, "UPDATE_INSTALLER", Mock())
        client.post(START)
        wait()
        monkeypatch.setattr(packages, "_check_file", before_move)
        assert client.post(INSTALL, headers=LOCAL, json=confirmation(client)).status_code == 202
    try:
        assert pause.wait(5)
        assert first.job.cache.is_file()
        status = client.get(STATUS).json
        assert status["download"] == "unavailable" and "job" not in status
        assert client.post(INSTALL, headers=LOCAL, json=click).status_code == 409
        app.app.config["UPDATE_INSTALLER"].install.assert_not_called()
    finally:
        resume.set()
        queue.job.worker.join(timeout=5)
    assert queue.job.state == "queued"


def test_failed_claim_write_does_not_consume_package(client, monkeypatch):
    enable(client)
    click = confirmation(client)
    with monkeypatch.context() as unavailable:
        unavailable.setattr(app, "_write_json", Mock(side_effect=OSError("disk full")))
        assert client.post(INSTALL, headers=LOCAL, json=click).status_code == 503
    assert client.get(STATUS).json["download"] == "ready"
    app.app.config["UPDATE_INSTALLER"].install.assert_not_called()
    assert client.post(INSTALL, headers=LOCAL, json=click).status_code == 202
    wait()
    assert client.get(STATUS).json["download"] == "queued"


@pytest.mark.parametrize("new_release", [False, True])
def test_failure_survives_automatic_recheck_for_same_version(client, monkeypatch, conn, key, new_release):
    adapter = fail_handoff(client, monkeypatch)
    last = updates.read_state(app.BASE / "update-check.json")["last_attempt"]
    monkeypatch.setattr(app.time, "time_ns", lambda: last + updates.INTERVAL_NS)
    conn.return_value.getresponse.return_value = Response()
    if new_release:
        updates.fetch_release.return_value = signed(key, release_version="1.6.5")
    startup = client.post(START).json
    if not new_release:
        assert startup["download"] == "install_failed"
        conn.assert_called_once()
        assert client.post("/check-updates").json["latest"] == NEW
    wait()
    status = client.get(STATUS).json
    assert status["download"] == "ready"
    assert status["latest"] == ("1.6.5" if new_release else NEW)
    assert conn.call_count == 2
    # Neither a retry nor a new version reuses a previous confirmation.
    adapter.install.assert_called_once()
    adapter.finish_install.assert_called_once()


@pytest.mark.parametrize(("lang", "title"), [("de", "Installation fehlgeschlagen"), ("en", "Installation failed")])
def test_failed_installation_badge_after_restart(client, monkeypatch, browser, lang, title):
    from playwright.sync_api import expect

    fail_handoff(client, monkeypatch)
    client.set_cookie("lang", lang)
    with tab(browser, client) as (page, _):
        badge = page.locator("#update-badge")
        expect(badge).to_contain_text(title)
        badge.click()
        expect(page.locator("#update-details")).to_contain_text(title)
        expect(page.locator("#update-download-status")).to_have_attribute("data-state", "install_failed")
        expect(page.locator("#update-install")).to_be_hidden()
        expect(page.locator("#update-details a")).to_be_visible()
    updates.fetch_release.assert_called_once()
