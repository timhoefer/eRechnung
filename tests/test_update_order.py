"""Simulate overlapping local requests with fake releases, downloads and installers."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPSConnection
from threading import Event, current_thread
from unittest.mock import Mock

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
    critical,
    enable,
    signed,
    wait,
)
from test_update_packages import client as client
from test_update_packages import conn as conn
from test_update_packages import key as key
from test_updates import second_instance as second_instance

import app
import app_updates as updates
import update_packages as packages


def downloads(client, enabled):
    response = client.post(PREF, headers=LOCAL, json={"enabled": True, "download": enabled})
    assert response.status_code == 200


def queued(client):
    enable(client)
    assert client.post(INSTALL, headers=LOCAL, json=confirmation(client)).status_code == 202
    wait()
    assert client.get(STATUS).json["download"] == "queued"
    return app.app.config["UPDATE_INSTALLER"]


@pytest.mark.parametrize("offline", [False, True])
def test_failed_reservation_must_revoke_old_install(client, monkeypatch, offline):
    adapter = queued(client)
    monkeypatch.setattr(app, "_write_json", Mock(side_effect=OSError("disk full")))
    if offline:
        updates.fetch_release.side_effect = OSError("offline")
    else:
        updates.fetch_release.return_value = critical("1.6.5", {"tag_name": "v1.6.5"})
    response = client.post("/check-updates").json
    if offline:
        assert response["error"] == "offline"
    else:
        assert response["latest"] == "1.6.5" and response["severity"] == "critical"
    assert response["download"] == client.get(STATUS).json["download"] == "unavailable"
    app._downloads.finish(adapter, app._current_package)
    adapter.cancel_install.assert_called_once()
    adapter.finish_install.assert_not_called()


@pytest.mark.parametrize("revoke", ["preference", "failed_check"])
def test_other_instance_revoking_same_version_requires_reconfirmation(client, monkeypatch, conn, revoke):
    adapter = queued(client)
    with monkeypatch.context() as second:
        # Another app has the same store, but an independent queue and adapter.
        second.setattr(app, "_downloads", packages.Downloads())
        second.setitem(app.app.config, "UPDATE_INSTALLER", Mock())
        conn.return_value.getresponse.return_value = Response()
        if revoke == "preference":
            downloads(client, False)
            assert client.get(STATUS).json["download"] == "off"
            downloads(client, True)
        else:
            updates.fetch_release.side_effect = OSError("offline")
            assert client.post("/check-updates").json["download"] == "unavailable"
            updates.fetch_release.side_effect = None
            assert client.post("/check-updates").status_code == 200
        wait()
        assert client.get(STATUS).json["download"] == "ready"
    assert client.get(STATUS).json["download"] == "unavailable"
    app._downloads.finish(adapter, app._current_package)
    adapter.cancel_install.assert_called_once()
    adapter.finish_install.assert_not_called()


@contextmanager
def overlap(monkeypatch, path, payload, *, delay_sync=False):
    """Stop one request before syncing its opt-out or just after reading approval."""
    paused, resume = Event(), Event()

    def pause_once():
        if not paused.is_set():
            paused.set()
            assert resume.wait(10)

    if delay_sync:
        sync = app._sync_download

        def delayed_sync(*, fetch):
            pause_once()
            return sync(fetch=fetch)

        monkeypatch.setattr(app, "_sync_download", delayed_sync)
    else:
        permitted = app._permitted_package

        def delayed_approval(state):
            package = permitted(state)
            if package:
                pause_once()
            return package

        monkeypatch.setattr(app, "_permitted_package", delayed_approval)

    with ThreadPoolExecutor(max_workers=1) as pool:
        request = pool.submit(app.app.test_client().post, path, headers=LOCAL, json=payload)
        try:
            assert paused.wait(5)
            yield request
        finally:
            resume.set()


def test_concurrent_reenable_does_not_skip_local_revocation(client, monkeypatch, conn):
    adapter = queued(client)
    conn.return_value.getresponse.return_value = Response()
    with overlap(monkeypatch, PREF, {"enabled": True, "download": False}, delay_sync=True) as request:
        assert client.get(STATUS).json["download"] == "off"
        downloads(client, True)
    assert request.result().status_code == 200
    wait()
    assert client.get(STATUS).json["download"] == "ready"
    app._downloads.finish(adapter, app._current_package)
    adapter.cancel_install.assert_called_once()
    adapter.finish_install.assert_not_called()


def test_do_not_download_superseded_release_before_new_startup(client, conn):
    assert client.post(PREF, json={"enabled": True}).status_code == 200
    assert client.post(START).json["latest"] == NEW
    assert client.post(PREF, json={"enabled": False}).status_code == 200
    updates.fetch_release.return_value = critical("1.6.5", {"tag_name": "v1.6.5"})
    assert client.post("/check-updates").json["latest"] == "1.6.5"
    downloads(client, False)
    downloads(client, True)
    assert client.get(STATUS).json["latest"] == "1.6.5"
    assert client.get(STATUS).json["download"] == "unavailable"
    assert client.post(START).json["latest"] == "1.6.5"
    assert app._downloads.job is None
    conn.assert_not_called()


def test_no_new_download_after_acknowledged_optout(client, monkeypatch, conn):
    downloads(client, False)
    assert client.post(START).json["latest"] == NEW
    with overlap(monkeypatch, PREF, {"enabled": True, "download": True}) as request:
        downloads(client, False)
        assert client.get(STATUS).json["download"] == "off"
        conn.assert_not_called()
    assert request.result().status_code == 200
    assert client.get(STATUS).json["download"] == "off"
    assert app._downloads.job is None
    assert not (app.BASE / "update-cache" / "package").is_file()
    conn.assert_not_called()


def test_revoking_during_install_request_requires_new_confirmation(client, monkeypatch):
    enable(client)
    adapter = app.app.config["UPDATE_INSTALLER"]
    confirmed = confirmation(client)
    with overlap(monkeypatch, INSTALL, confirmed) as request:
        downloads(client, False)
        assert client.get(STATUS).json["download"] == "off"
        downloads(client, True)
        wait()
        assert client.get(STATUS).json["download"] == "ready"
    assert request.result().status_code == 409
    # The same confirmation arriving late at the server must fail, too.
    assert confirmation(client) != confirmed
    assert client.post(INSTALL, headers=LOCAL, json=confirmed).status_code == 409
    assert client.get(STATUS).json["download"] == "ready"
    app._downloads.finish(adapter, app._current_package)
    adapter.finish_install.assert_not_called()
    adapter.install.assert_not_called()


def test_other_instance_revokes_after_final_state_read(client, second_instance, monkeypatch):
    adapter = queued(client)
    record_failure = Mock(wraps=app._downloads.job.record_failure)
    monkeypatch.setattr(app._downloads.job, "record_failure", record_failure)
    started, resume = Event(), Event()
    read = updates.read_state

    def stale_snapshot(path, **kwargs):
        state = read(path, **kwargs)
        if not started.is_set():
            started.set()
            assert resume.wait(10)
        return state

    monkeypatch.setattr(updates, "read_state", stale_snapshot)
    with ThreadPoolExecutor(max_workers=1) as pool:
        complete = pool.submit(app._downloads.finish, adapter, app._current_package)
        try:
            assert started.wait(5)
            downloads(second_instance, False)
            assert client.get(STATUS).json["download"] == "off"
        finally:
            resume.set()
        complete.result()
    adapter.finish_install.assert_not_called()
    adapter.cancel_install.assert_called_once()
    record_failure.assert_not_called()


def test_revoking_after_worker_reads_approval_prevents_http_request(client, monkeypatch, conn):
    downloads(client, False)
    assert client.post(START).json["latest"] == NEW
    started, resume = Event(), Event()
    read = updates.read_state

    def stale_snapshot(path, **kwargs):
        state = read(path, **kwargs)
        job = app._downloads.job
        if conn.called and job and current_thread() is job.worker and not started.is_set():
            started.set()
            assert resume.wait(10)
        return state

    monkeypatch.setattr(updates, "read_state", stale_snapshot)
    downloads(client, True)
    worker = app._downloads.job.worker
    try:
        assert started.wait(5)
        downloads(client, False)
        assert client.get(STATUS).json["download"] == "off"
    finally:
        resume.set()
        worker.join(timeout=5)
    assert not worker.is_alive()
    conn.return_value.request.assert_not_called()


@pytest.mark.parametrize("redirect", [False, True])
@pytest.mark.parametrize("other_instance", [False, True])
def test_download_opt_out_during_connect_prevents_get(
    client, second_instance, monkeypatch, redirect, other_instance
):
    connecting, resume = Event(), Event()
    sent = []

    class PausedConnection(HTTPSConnection):
        def connect(self):
            if self.host != "github.com" or not redirect:
                connecting.set()
                assert resume.wait(10)
            self.sock = Mock()
            self.sock.sendall.side_effect = lambda _: sent.append(self.host)

        def getresponse(self):
            if redirect and self.host == "github.com":
                return Response(status=302, Location="https://release-assets.githubusercontent.com/package")
            return Response()

    monkeypatch.setattr(packages, "HTTPSConnection", PausedConnection)
    downloads(client, True)
    assert client.post(START).status_code == 200
    job = app._downloads.job
    other = second_instance if other_instance else app.app.test_client()
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            assert connecting.wait(5)
            # The opt-out must complete before we allow connect() to return.
            request = pool.submit(other.post, PREF, headers=LOCAL,
                                  json={"enabled": True, "download": False, "downloads_only": True})
            assert request.result(timeout=5).status_code == 200
        finally:
            resume.set()
            job.worker.join(timeout=5)
    assert not job.worker.is_alive()
    assert sent == (["github.com"] if redirect else [])
    assert not job.cache.exists()
    assert client.get(STATUS).json["download"] == "off"


def test_dispatch_does_not_hold_the_invoice_lock(client, conn):
    started, resume = Event(), Event()

    def send(*args, **kwargs):
        started.set()
        assert resume.wait(10)

    def invoice_work():
        with app.data_lock(app.BASE):
            return True

    conn.return_value.request.side_effect = send
    downloads(client, True)
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            client.post(START)
            assert started.wait(5)
            assert pool.submit(invoice_work).result(timeout=5)
        finally:
            resume.set()
    wait()
    assert client.get(STATUS).json["download"] == "ready"


def test_failed_result_write_preserves_warning_but_cancels_queued_install(
        client, monkeypatch, key, conn):
    adapter = queued(client)
    write = app._write_json

    def fail_result(path, state):
        if state.get("last_success"):
            raise OSError("disk full")
        return write(path, state)

    monkeypatch.setattr(app, "_write_json", fail_result)
    updates.fetch_release.return_value = critical("1.6.5", signed(key, release_version="1.6.5"))
    for response in (client.post("/check-updates"), client.get(STATUS),
                     client.post(START + "?cached=1"), client.get(STATUS)):
        assert response.json["latest"] == "1.6.5"
        assert response.json["severity"] == "critical"
        assert response.json["download"] == "unavailable"
    app._downloads.finish(adapter, app._current_package)
    adapter.finish_install.assert_not_called()
    adapter.cancel_install.assert_called_once()
    conn.assert_called_once()


@pytest.mark.parametrize("other_process", [False, True])
def test_stop_reading_after_download_optout(
    client, second_instance, monkeypatch, conn, other_process
):
    # A first response read is already in flight. The next read must stop.
    first, resume = Event(), Event()
    after_revocation = []

    class Stream(Response):
        def read(self, size):
            if not first.is_set():
                first.set()
                assert resume.wait(10)
                return super().read(size)
            part = super().read(size)
            after_revocation.append(part)
            return part

    monkeypatch.setattr(packages, "CHUNK", 3)
    conn.return_value.getresponse.return_value = Stream()
    downloads(client, True)
    client.post(START)
    job = app._downloads.job
    try:
        assert first.wait(5)
        downloads(second_instance if other_process else client, False)
        assert client.get(STATUS).json["download"] == "off"
    finally:
        resume.set()
        job.worker.join(timeout=5)
    assert not job.worker.is_alive()
    assert not job.cache.exists()
    assert not after_revocation, "Continued reading after opt-out"


@pytest.mark.parametrize("age_seconds", [86399, 86401])
def test_expired_after_confirmation(client, monkeypatch, age_seconds):
    # Move only the app's package clock. The user confirms a still-fresh cached package.
    enable(client)
    time = updates.read_state(app.BASE / "update-check.json")["last_success"]
    fake_clock = time + 86398 * 10**9
    monkeypatch.setattr(app.time, "time_ns", lambda: fake_clock)
    adapter = app.app.config["UPDATE_INSTALLER"]
    assert (
        client.post(INSTALL, headers=LOCAL, json=confirmation(client)).status_code
        == 202
    )
    wait()
    status = client.get(STATUS).json
    assert status["download"] == "queued"
    assert status["download_valid_ms"] == 2000
    fake_clock = time + age_seconds * 10**9
    app._downloads.finish(adapter, app._current_package)
    # Control: stale handoffs must stay blocked, fresh ones proceed exactly once.
    if age_seconds > 86400:
        adapter.cancel_install.assert_called_once()
        adapter.finish_install.assert_not_called()
        assert client.get(STATUS).json["download"] == "unavailable"
        assert client.get(STATUS).json["download_valid_ms"] == 0
    else:
        adapter.finish_install.assert_called_once()
        adapter.cancel_install.assert_not_called()


def test_late_critical_warning_after_failed_check_does_not_authorize_download(
        client, second_instance, key, conn, monkeypatch):
    # Both processes have exactly the same timestamp. Only the newer check
    # could authorize downloads, but the older result should remain visible.
    monkeypatch.setattr(app.time, "time_ns", lambda: updates.INTERVAL_NS * 50)
    downloads(client, True)

    def delayed():
        updates.fetch_release.side_effect = OSError("offline")
        assert second_instance.post("/check-updates").json["error"] == "offline"
        return critical(NEW, signed(key))

    updates.fetch_release.side_effect = delayed
    checked = client.post(START).json
    cached = client.get(STATUS).json
    for result in (checked, cached):
        assert result["severity"] == "critical"
        assert result["download"] == "unavailable"
    assert app._current_package() is None
    conn.assert_not_called()


def test_download_revocation_during_check_keeps_metadata_but_blocks_transfer(client, key, conn):
    downloads(client, True)
    revision = client.get("/updates/state").json["consent_revision"]
    headers = {**LOCAL, "X-Update-Consent": revision}

    def delayed():
        change = {"enabled": True, "download": False, "downloads_only": True}
        assert app.app.test_client().post(PREF, headers=headers, json=change).status_code == 200
        return critical(NEW, signed(key))

    updates.fetch_release.side_effect = delayed
    checked = client.post(START).json
    assert checked["severity"] == "critical"
    assert checked["download"] == "off"
    assert client.post(START + "?cached=1").json["severity"] == "critical"
    stale = {"enabled": True, "download": True, "downloads_only": True}
    assert client.post(PREF, headers=headers, json=stale).status_code == 409
    assert client.get("/updates/state").json["download"] is False
    conn.assert_not_called()
