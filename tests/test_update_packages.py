"""No external connections, persistent signing keys or native installs."""
import base64
import hashlib
import io
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
from zipfile import ZipFile

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from helpers import configure_test_store
from test_browser_workflows import browser as browser
from test_browser_workflows import browser_session

import app
import app_updates as updates
import update_packages as packages
import upgrade_snapshot

PREF = "/updates/preference"
START = "/updates/startup"
STATUS = "/updates/download-status"
INSTALL = "/updates/install"
LOCAL = {"Origin": "http://localhost"}
DATA = b"example signed bytes, not an actual program"
NEW = "1.6.4"


def b64(data):
    return base64.b64encode(data).decode("ascii")


def signed(key, platform="macos", *, release_version=NEW, **changes):
    file = {"name": packages.filename(platform, release_version), "size": len(DATA),
            "sha256": hashlib.sha256(DATA).hexdigest()}
    manifest = {"schema": "erechnung-packages-v1", "app": updates.REPO, "version": release_version,
                "files": {platform: file}}
    manifest.update(changes)
    payload = json.dumps(manifest).encode()
    envelope = json.dumps({"payload": b64(payload), "signature": b64(key.sign(payload))})
    return {"tag_name": "v" + release_version, "body": f"{updates.PACKAGE_MARKER}\n{envelope}\n-->"}


class Response(io.BytesIO):
    def __init__(self, content=DATA, status=200, **headers):
        super().__init__(content)
        self.status = status
        self.getheader = headers.get


@pytest.fixture
def key(monkeypatch):
    key = Ed25519PrivateKey.generate()
    monkeypatch.setattr(packages, "PUBLIC_KEY", b64(key.public_key().public_bytes_raw()))
    return key


@pytest.fixture
def conn(monkeypatch):
    connection = Mock()
    connection.return_value.getresponse.return_value = Response()
    monkeypatch.setattr(packages, "HTTPSConnection", connection)
    return connection


@pytest.fixture
def client(key, tmp_path, monkeypatch, conn):
    configure_test_store(monkeypatch, tmp_path / "invoices", base=tmp_path)
    monkeypatch.setattr(app, "APP_VERSION", "1.6.3")
    monkeypatch.setattr(app, "_downloads", packages.Downloads())
    monkeypatch.setitem(app.app.config, "UPDATE_INSTALLER", Mock())
    monkeypatch.setitem(app.app.config, "UPDATE_PLATFORM", "macos")
    monkeypatch.setattr(updates, "fetch_release", Mock(return_value=signed(key)))
    yield app.app.test_client()
    if app._downloads.job:
        wait()


def wait():
    worker = app._downloads.job.worker
    worker.join(timeout=5)
    assert not worker.is_alive()


def confirmation(client):
    return {"version": NEW, "job": client.get(STATUS).json["job"]}


def enable(client):
    pref = {"enabled": True, "download": True}
    assert client.post(PREF, json=pref, headers=LOCAL).json == pref
    assert client.post(START).json["download"] in {"downloading", "ready", "failed"}
    wait()


def test_explicit_download_then_explicit_install(client, conn):
    assert client.get(STATUS).json["download"] == "off"
    assert client.get(INSTALL).status_code == 405
    assert client.post(INSTALL, headers=LOCAL, json={"version": NEW}).status_code == 409
    assert client.post(PREF, json={"enabled": True}).status_code == 200
    assert client.post(START).json["download"] == "off"
    assert client.post(PREF, json={"enabled": True, "download": "yes"}).status_code == 400
    assert client.post(PREF, json={"enabled": False, "download": True}, headers=LOCAL).status_code == 400
    assert client.post(PREF, json={"enabled": True, "download": True}).status_code == 403
    conn.assert_not_called()
    enable(client)  # The release is cached. This needs no extra check.
    updates.fetch_release.assert_called_once()
    status = client.get(STATUS).json
    assert status["download"] == "ready" and status["latest"] == NEW
    assert status["severity"] == "normal" and not status["message"]
    adapter = app.app.config["UPDATE_INSTALLER"]
    adapter.install.assert_not_called()
    for origin in ({}, {"Origin": "http://localhost:9000"}, {"Origin": "https://example.org"}):
        assert client.post(INSTALL, json={"version": NEW}, headers=origin).status_code == 403
    assert client.post(INSTALL, json={"version": NEW}, headers=LOCAL).status_code == 409
    assert client.post(INSTALL, json={"version": NEW, "job": "stale"}, headers=LOCAL).status_code == 409
    assert client.post(INSTALL, json={"version": "2.0.0", "job": status["job"]}, headers=LOCAL).status_code == 409
    assert client.post(INSTALL, json={"version": NEW, "path": "other"}, headers=LOCAL).status_code == 400
    adapter.install.assert_not_called()
    approved = confirmation(client)
    assert client.post(INSTALL, json=approved, headers=LOCAL).status_code == 202
    wait()
    assert client.get(STATUS).json["download"] == "queued"
    adapter.finish_install.assert_not_called()
    assert client.post(INSTALL, json=approved, headers=LOCAL).status_code == 409
    app._downloads.finish(adapter, lambda: app._downloads.job.package)
    adapter.finish_install.assert_called_once()
    adapter.install.assert_called_once()
    path, version, digest = adapter.install.call_args.args
    assert path.name == "eRechnung.app.zip" and not path.exists()
    assert version == NEW and digest == hashlib.sha256(DATA).hexdigest()
    conn.assert_called_once()


@pytest.fixture
def protected(client, monkeypatch):
    from test_issuer_profiles import SELLER

    # Simulate the protected desktop installation exclusively in the test store.
    monkeypatch.setattr(app, "BASE", app.DATA_DIR)
    monkeypatch.setattr(app, "_config_state", app.data_directory.ConfigState())
    app._write_json(app.CONFIG_FILE, {"data_dir": ""})
    app._write_json(app.SELLER_FILE, SELLER)
    assert app._open_configured_archive()
    assert client.get("/").status_code == 200
    return client


@pytest.mark.parametrize("case", ["ready", "stale", "failed", "uninitialized"])
def test_install_requires_current_archive_backup(protected, monkeypatch, case):
    client = protected
    before = upgrade_snapshot.available_snapshots(app.BASE)
    assert len(before) == 1
    enable(client)
    assert upgrade_snapshot.available_snapshots(app.BASE) == before
    approved = confirmation(client)
    headers = LOCAL | {"X-Data-Scope": app.issuer_scope()}
    if case == "stale":
        headers["X-Data-Scope"] = "previous-folder"
    elif case == "failed":
        monkeypatch.setattr(upgrade_snapshot, "create_snapshot", Mock(side_effect=upgrade_snapshot.SnapshotError()))
    elif case == "uninitialized":
        monkeypatch.setattr(app, "_archive_initialized", False)
    response = client.post(INSTALL, json=approved, headers=headers)
    adapter = app.app.config["UPDATE_INSTALLER"]
    if case == "ready":
        assert response.status_code == 202
        wait()
        adapter.install.assert_called_once()
        assert len(upgrade_snapshot.available_snapshots(app.BASE)) == 2
    else:
        assert response.status_code == (503 if case == "failed" else 409)
        assert response.json["error"] == ("backup" if case == "failed" else "scope")
        assert upgrade_snapshot.available_snapshots(app.BASE) == before
        assert confirmation(client) == approved
        adapter.install.assert_not_called()


@pytest.mark.parametrize("settles", [True, False])
def test_install_retries_only_snapshot_and_keeps_confirmation_scoped(protected, monkeypatch, conn, settles):
    enable(protected)
    approved = confirmation(protected)
    headers = LOCAL | {"X-Data-Scope": app.issuer_scope()}
    adapter = app.app.config["UPDATE_INSTALLER"]
    before = upgrade_snapshot.available_snapshots(app.BASE)
    verify = upgrade_snapshot.verify_snapshot
    waits = []

    def syncing(path):
        if not waits or not settles:
            raise upgrade_snapshot.SnapshotUnstable
        return verify(path)

    with monkeypatch.context() as sync:
        sync.setattr(upgrade_snapshot, "sleep", waits.append)
        sync.setattr(upgrade_snapshot, "verify_snapshot", syncing)
        response = protected.post(INSTALL, json=approved, headers=headers)
    if not settles:
        assert len(waits) == 2 and response.status_code == 503
        assert response.json["error"] == "backup"
        assert response.json["message"] == app.translate("de")["backup_sync_failed"]
        assert upgrade_snapshot.available_snapshots(app.BASE) == before
        assert confirmation(protected) == approved
        assert protected.post("/updates/backup", headers=headers).json["ok"]
        adapter.install.assert_not_called()
        assert protected.get(STATUS).json["download"] == "ready"
        response = protected.post(INSTALL, json=approved, headers=headers)
    else:
        assert len(waits) == 1
    assert response.status_code == 202
    wait()
    adapter.install.assert_called_once()
    updates.fetch_release.assert_called_once()
    conn.assert_called_once()


@pytest.fixture
def queued_update(protected):
    enable(protected)
    headers = LOCAL | {"X-Data-Scope": app.issuer_scope()}
    assert protected.post(INSTALL, json=confirmation(protected), headers=headers).status_code == 202
    wait()
    assert protected.get(STATUS).json["download"] == "queued"
    return app.app.config["UPDATE_INSTALLER"]


@pytest.mark.parametrize("change", ["unchanged", "seller", "new_file", "deleted_backup"])
def test_shutdown_uses_verified_backup_of_last_writes(queued_update, change):
    before = set(upgrade_snapshot.available_snapshots(app.BASE))
    assert len(before) == 2
    if change == "seller":
        # A sync client may preserve both size and modification time.
        stamp = app.SELLER_FILE.stat()
        seller = json.loads(app.SELLER_FILE.read_bytes())
        seller["name"] = seller["name"].upper()
        app._write_json(app.SELLER_FILE, seller)
        os.utime(app.SELLER_FILE, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        assert app.SELLER_FILE.stat().st_size == stamp.st_size
    elif change == "new_file":
        (app.OUTPUT_DIR / "saved.pdf").write_bytes(b"synthetic late export")
    elif change == "deleted_backup":
        for path in before:
            path.unlink()

    app._downloads.finish(queued_update, app._current_package)
    queued_update.finish_install.assert_called_once()
    after = set(upgrade_snapshot.available_snapshots(app.BASE))
    if change == "unchanged":
        assert after == before
    else:
        latest, = after - before
        assert upgrade_snapshot.verify_snapshot(latest)["archive_id"] == app._protection.active
        with ZipFile(latest) as backup:
            assert backup.read("data/seller.json") == app.SELLER_FILE.read_bytes()
            if change == "new_file":
                assert backup.read("data/output/saved.pdf") == b"synthetic late export"


@pytest.mark.parametrize("case", [
    "moved", "moved_offline", "external_move", "lost_guard", "pending", "failed", "after_verify", "before_handoff",
])
def test_shutdown_rejects_another_or_unprotected_archive(queued_update, client, tmp_path, monkeypatch, case):
    scope = app.issuer_scope()
    other = tmp_path / "new"
    if case.startswith("moved"):
        assert app.set_data_dir(str(other)) == (True, "data_dir_ok")
        assert scope != app.issuer_scope()
        assert client.post("/updates/backup", headers={"X-Data-Scope": scope}).status_code == 409
        app._write_json(app.SELLER_FILE, {"name": "Other archive"})
        if case == "moved_offline":
            other.rename(tmp_path / "offline")
    elif case == "external_move":
        app._write_json(app.CONFIG_FILE, {"data_dir": str(other)})
    elif case == "lost_guard":
        monkeypatch.setattr(app, "_protection", None)
    elif case == "pending":
        monkeypatch.setattr(app._config_state, "pending_move", app.CONFIG_FILE)
    elif case == "failed":
        app._write_json(app.CUSTOMERS_FILE, [])
    elif case in {"after_verify", "before_handoff"}:
        # A mount can be replaced without respecting advisory locks.
        lock = packages._approval_lock

        def replace_output(*args, **kwargs):
            app.OUTPUT_DIR.rename(tmp_path / "offline-output")
            app.OUTPUT_DIR.mkdir()
            return False if case == "after_verify" else lock(*args, **kwargs)

        if case == "after_verify":
            monkeypatch.setattr(upgrade_snapshot, "matches_snapshot", replace_output)
        else:
            monkeypatch.setattr(packages, "_approval_lock", replace_output)
    create = Mock(side_effect=upgrade_snapshot.SnapshotError())
    monkeypatch.setattr(upgrade_snapshot, "create_snapshot", create)
    with pytest.raises((OSError, upgrade_snapshot.SnapshotError)):
        app._downloads.finish(queued_update, app._current_package)
    assert create.call_count == (1 if case == "failed" else 0)
    queued_update.finish_install.assert_not_called()
    queued_update.cancel_install.assert_called_once()
    assert client.get(STATUS).json["download"] == "install_failed"


def test_revoke_consent_while_waiting_for_final_snapshot(queued_update, client, monkeypatch):
    app._write_json(app.CUSTOMERS_FILE, [])
    started, resume = threading.Event(), threading.Event()
    create = upgrade_snapshot.create_snapshot

    def slow(*args, **kwargs):
        started.set()
        assert resume.wait(10)
        return create(*args, **kwargs)

    monkeypatch.setattr(upgrade_snapshot, "create_snapshot", slow)
    downloads = app._downloads
    with ThreadPoolExecutor(max_workers=2) as pool:
        finished = pool.submit(downloads.finish, queued_update, app._current_package)
        try:
            assert started.wait(5)
            # The other instance shares the settings file but has its own queue.
            monkeypatch.setattr(app, "_downloads", packages.Downloads())
            opt_out = pool.submit(client.post, PREF, headers=LOCAL, json={"enabled": True, "download": False})
            assert opt_out.result(timeout=3).status_code == 200
        finally:
            resume.set()
        finished.result(timeout=5)
    queued_update.finish_install.assert_not_called()
    queued_update.cancel_install.assert_called_once()
    assert client.get(STATUS).json["download"] == "off"


def test_recheck_on_second_session_and_after_cache_change(client, conn, monkeypatch):
    enable(client)
    monkeypatch.setattr(app, "_downloads", packages.Downloads())
    client.post(START)
    wait()
    conn.assert_called_once()
    assert client.get(STATUS).json["download"] == "ready"
    app._downloads.job.cache.write_bytes(b"X" * len(DATA))
    assert client.post(INSTALL, json=confirmation(client), headers=LOCAL).status_code == 202
    wait()
    assert client.get(STATUS).json["download"] == "install_failed"
    app.app.config["UPDATE_INSTALLER"].install.assert_not_called()


def test_cancel_before_download_finishes(client, monkeypatch):
    started, cancelled = threading.Event(), threading.Event()

    def fetch(job, target, approved):
        started.set()
        if job.cancelled.wait(5):
            cancelled.set()
        raise InterruptedError()

    monkeypatch.setattr(packages, "_fetch", fetch)
    client.post(PREF, headers=LOCAL, json={"enabled": True, "download": True})
    client.post(START)
    assert started.wait(5)
    assert client.post(PREF, json={"enabled": False}).status_code == 200
    assert cancelled.wait(5)
    assert client.get(STATUS).json["download"] == "off"
    assert client.post(INSTALL, json={"version": NEW}, headers=LOCAL).status_code == 409
    assert app._downloads.job is None


def test_cannot_use_revoked_or_replaced_release(client):
    enable(client)
    approved = confirmation(client)
    updates.fetch_release.return_value = {"tag_name": "v2.0.0"}
    assert client.post("/check-updates").json["download"] == "unavailable"
    assert client.post(INSTALL, json=approved, headers=LOCAL).status_code == 409
    assert client.post(INSTALL, json=approved | {"version": "2.0.0"}, headers=LOCAL).status_code == 409
    app.app.config["UPDATE_INSTALLER"].install.assert_not_called()


def test_windows_is_only_queued_after_confirmation(client, key, monkeypatch):
    monkeypatch.setitem(app.app.config, "UPDATE_PLATFORM", "windows")
    updates.fetch_release.return_value = signed(key, "windows")
    enable(client)
    adapter = app.app.config["UPDATE_INSTALLER"]
    adapter.install.assert_not_called()
    assert client.post(INSTALL, json=confirmation(client), headers=LOCAL).status_code == 202
    wait()
    assert client.get(STATUS).json["download"] == "queued"
    assert adapter.install.call_args.args[0].name == f"eRechnung-{NEW}-windows-x64-beta.1-setup.exe"
    adapter.finish_install.assert_not_called()


def test_opt_out_after_confirmation_cancels_staged_install(client):
    enable(client)
    adapter = app.app.config["UPDATE_INSTALLER"]
    assert client.post(INSTALL, json=confirmation(client), headers=LOCAL).status_code == 202
    wait()
    client.post(PREF, json={"enabled": False})
    assert client.get(STATUS).json["download"] == "off"
    app._downloads.finish(adapter, lambda: app._downloads.job.package)
    adapter.cancel_install.assert_called_once()
    adapter.finish_install.assert_not_called()


def test_restore_after_cancelling_a_queued_package(client, conn):
    enable(client)
    adapter = app.app.config["UPDATE_INSTALLER"]
    assert client.post(INSTALL, headers=LOCAL, json=confirmation(client)).status_code == 202
    wait()
    assert client.get(STATUS).json["download"] == "queued"
    client.post(PREF, headers=LOCAL, json={"enabled": True, "download": False})
    adapter.cancel_install.assert_called_once()
    assert app._downloads.job is None
    conn.return_value.getresponse.return_value = Response()
    client.post(PREF, headers=LOCAL, json={"enabled": True, "download": True})
    client.post(START)
    wait()
    assert client.get(STATUS).json["download"] == "ready"
    assert conn.call_count == 2
    adapter.install.assert_called_once()
    assert client.post(INSTALL, headers=LOCAL, json=confirmation(client)).status_code == 202
    wait()
    assert client.get(STATUS).json["download"] == "queued"
    assert adapter.install.call_count == 2
    adapter.finish_install.assert_not_called()


def test_revoking_during_staging_cancels_even_if_the_same_release_is_reenabled(client, conn):
    enable(client)
    adapter = app.app.config["UPDATE_INSTALLER"]
    started, resume = threading.Event(), threading.Event()

    def stage(*args):
        started.set()
        assert resume.wait(10)

    adapter.install.side_effect = stage
    assert client.post(INSTALL, headers=LOCAL, json=confirmation(client)).status_code == 202
    first = app._downloads.job.worker
    try:
        assert started.wait(5)
        client.post(PREF, headers=LOCAL, json={"enabled": True, "download": False})
        conn.return_value.getresponse.return_value = Response()
        client.post(PREF, headers=LOCAL, json={"enabled": True, "download": True})
        wait()
        assert client.get(STATUS).json["download"] == "ready"
    finally:
        resume.set()
        first.join(timeout=5)
    adapter.cancel_install.assert_called_once()
    app._downloads.finish(adapter, lambda: app._downloads.job.package)
    adapter.finish_install.assert_not_called()


def test_unsigned_and_unsupported_stay_manual(client, conn, monkeypatch):
    updates.fetch_release.return_value = {"tag_name": "v" + NEW}
    client.post(PREF, json={"enabled": True, "download": True}, headers=LOCAL)
    assert client.post(START).json["download"] == "unavailable"
    assert client.get(STATUS).json["latest"] == NEW
    monkeypatch.delitem(app.app.config, "UPDATE_INSTALLER")
    assert client.post(PREF, json={"enabled": True, "download": True}, headers=LOCAL).status_code == 400
    conn.assert_not_called()


def test_only_verified_exact_newer_package(key, monkeypatch):
    valid = updates.parse_release(signed(key))
    assert packages.verify(valid, "1.6.3", "macos")
    assert not packages.verify(valid, "1.6.3", "windows")
    assert not packages.verify(valid, NEW, "macos")
    assert not packages.verify(valid, "2.0.0", "macos")
    assert not packages.verify(valid | {"tag": "v1.6.5"}, "1.6.3", "macos")
    for changes in ({"app": "different"}, {"version": "2.0.0"}, {"schema": "old"}, {"files": []},
                    {"files": {"macos": {"name": "other.zip"}}}):
        assert not packages.verify(updates.parse_release(signed(key, **changes)), "1.6.3", "macos")
    for block in (None, {}, "[]", "{}", '{"signature":"a","payload":"b"}', "!" * 5000):
        assert not packages.verify(valid | {"packages": block}, "1.6.3", "macos")
    for wrong in ("", "not a key", b64(Ed25519PrivateKey.generate().public_key().public_bytes_raw())):
        monkeypatch.setattr(packages, "PUBLIC_KEY", wrong)
        assert not packages.verify(valid, "1.6.3", "macos")


@pytest.mark.parametrize("reason", ["bad host", "bad scheme", "extra hop", "corrupt", "too long", "partial", "wrong size"])
def test_failed_download_never_ready_or_retried_on_poll(client, conn, reason):
    redirect = Response(status=302, Location="https://release-assets.githubusercontent.com/package")
    responses = {
        "bad host": [Response(status=302, Location="https://example.org/package")],
        "bad scheme": [Response(status=302, Location="http://objects.githubusercontent.com/package")],
        "extra hop": [redirect, redirect],
        "corrupt": [Response(b"!" * len(DATA))],
        "too long": [Response(DATA + b"!")],
        "partial": [Response(DATA[:-1])],
        "wrong size": [Response(**{"Content-Length": "1"})],
    }
    conn.return_value.getresponse.side_effect = responses[reason]
    enable(client)
    assert client.get(STATUS).json["download"] == "failed"
    assert not app._downloads.job.cache.exists()
    assert client.post(START).json["download"] == "failed"
    assert client.post(INSTALL, json={"version": NEW}, headers=LOCAL).status_code == 409
    assert conn.call_count == len(responses[reason])


def test_github_redirect_is_bounded_and_contains_no_local_data(client, conn):
    conn.return_value.getresponse.side_effect = [
        Response(status=302, Location="https://release-assets.githubusercontent.com/example?code=example"),
        Response(),
    ]
    enable(client)
    assert client.get(STATUS).json["download"] == "ready"
    assert [call.args[0] for call in conn.call_args_list] == ["github.com", "release-assets.githubusercontent.com"]
    assert conn.return_value.request.call_args.args == ("GET", "/example?code=example")
    assert conn.return_value.request.call_args.kwargs == {"headers": {"User-Agent": "eRechnung"}}


def test_missing_or_stale_approval_does_not_download_old_package(client, conn):
    client.post(PREF, json={"enabled": True})
    client.post(START)
    updates.fetch_release.side_effect = OSError("offline")
    client.post("/check-updates")
    client.post(PREF, headers=LOCAL, json={"enabled": True, "download": True})
    assert client.post(START).json["download"] == "unavailable"
    conn.assert_not_called()


@pytest.mark.parametrize("clock_rollback", [True, False])
def test_restored_notice_cannot_reuse_an_old_package_approval(client, key, conn, monkeypatch, clock_rollback):
    now = updates.INTERVAL_NS * 500
    monkeypatch.setattr(app.time, "time_ns", lambda: now)
    client.post(PREF, json={"enabled": True})
    client.post(START)
    expected = NEW
    if clock_rollback:
        now -= updates.INTERVAL_NS * 300
    else:
        expected = "1.6.5"
        client.post(PREF, json={"enabled": False})
        updates.fetch_release.return_value = signed(key, release_version=expected)
        client.post("/check-updates")
        client.post(PREF, json={"enabled": True})
    assert client.post(START).json["latest"] == expected
    client.post(PREF, headers=LOCAL, json={"enabled": True, "download": True})
    assert client.get(STATUS).json["download"] == "unavailable"
    conn.assert_not_called()
    assert client.post(INSTALL, headers=LOCAL, json={"version": expected}).status_code == 409
    # A fresh successful check may fetch the verified file but never install it.
    client.post("/check-updates")
    wait()
    assert client.get(STATUS).json["download"] == "ready"
    app.app.config["UPDATE_INSTALLER"].install.assert_not_called()


def test_expired_metadata_requires_fresh_check(client, monkeypatch):
    enable(client)
    approved = confirmation(client)
    state = updates.read_state(app.BASE / "update-check.json")
    monkeypatch.setattr(app.time, "time_ns", lambda: state["last_success"] + updates.INTERVAL_NS)
    assert client.post(INSTALL, headers=LOCAL, json=approved).status_code == 409
    app.app.config["UPDATE_INSTALLER"].install.assert_not_called()


def test_browser_to_staged_package(client, browser, monkeypatch, conn):
    """Only the GitHub response, HTTPS connection and native installer are fakes."""
    from playwright.sync_api import expect
    from test_issuer_profiles import SELLER

    app.SELLER_FILE.write_text(json.dumps(SELLER))
    installer = app.app.config["UPDATE_INSTALLER"]
    monkeypatch.setattr(app, "ANNOUNCEMENT", None)
    with browser_session(browser, monkeypatch) as (page, base):
        page.goto(base)
        page.locator("#update-enable").click()
        expect(page.locator("#update-badge")).to_contain_text(NEW)
        conn.assert_not_called()
        page.locator("#settings-toggle").click()
        page.locator("#auto-update-downloads").check()
        page.locator("#update-download-details").click()
        expect(page.locator("#update-install")).to_be_visible()
        installer.install.assert_not_called()
        page.locator("#update-install").click()
        installer.install.assert_not_called()
        page.locator("#update-install-confirm").click()
        expect(page.locator("#update-download-status")).to_have_attribute("data-state", "queued")
    conn.assert_called_once()
    updates.fetch_release.assert_called_once()
    installer.install.assert_called_once()
    installer.finish_install.assert_not_called()


def critical(tag, release):
    note = {"severity": "critical", "from": "1.0.0", "before": tag, "de": "Testwarnung", "en": "Test warning"}
    release["body"] = release.get("body", "") + "\n" + updates.MARKER + "\n" + json.dumps([note]) + "\n-->"
    return release


@pytest.mark.parametrize(("language", "warning"), [("de", "Testwarnung"), ("en", "Test warning")])
def test_validate_retains_critical_notice(client, key, browser, monkeypatch, language, warning):
    from playwright.sync_api import expect
    from test_issuer_profiles import SELLER

    app.SELLER_FILE.write_text(json.dumps(SELLER))
    monkeypatch.setattr(app, "ANNOUNCEMENT", None)
    updates.fetch_release.return_value = critical(NEW, signed(key))
    enable(client)
    assert client.post(START).json["severity"] == "critical"
    with browser_session(browser, monkeypatch) as (page, base):
        page.context.add_cookies([{"name": "lang", "value": language, "url": base}])
        page.goto(base + "/validate")
        badge = page.locator("#update-badge")
        expect(badge).to_be_visible()
        expect(badge).to_have_attribute("data-severity", "critical")
        expect(page.locator("#update-details")).to_be_hidden()
        badge.click()
        expect(page.locator("#update-details")).to_contain_text(warning)
    updates.fetch_release.assert_called_once()


@pytest.mark.parametrize("queued", [False, True])
@pytest.mark.parametrize("delivery", ["normal", "delayed", "delayed-cached"])
def test_offline_recheck_revokes_install_but_keeps_warning(client, key, browser, monkeypatch, queued, delivery):
    from playwright.sync_api import expect
    from test_issuer_profiles import SELLER

    app.SELLER_FILE.write_text(json.dumps(SELLER))
    monkeypatch.setattr(app, "ANNOUNCEMENT", None)
    updates.fetch_release.return_value = critical(NEW, signed(key))
    delayed = delivery != "normal"
    assert client.post(PREF, headers=LOCAL, json={"enabled": True, "download": True}).status_code == 200

    def prepare_package():
        assert client.post(START).json["latest"] == NEW
        wait()
        approved = confirmation(client)
        if queued:
            assert client.post(INSTALL, headers=LOCAL, json=approved).status_code == 202
            wait()
        return approved

    if delivery != "delayed":
        approved = prepare_package()
    before = "queued" if queued else "ready"
    with browser_session(browser, monkeypatch) as (page, base):
        held = []
        if delayed:
            page.route("**/updates/startup*", lambda route: held.append(route), times=1)
        with page.expect_request("**/updates/startup*"):
            page.goto(base)
        status = page.locator("#update-download-status")
        if not delayed:
            expect(status).to_have_attribute("data-state", before)
        if delivery == "delayed":
            # The editor opened before the release became available.
            approved = prepare_package()
        else:
            # A cached critical warning appears even while startup is still pending.
            expect(page.locator("#update-details")).to_be_visible()
            page.locator("#update-continue").click()
        page.locator("#settings-toggle").click()
        if delayed:
            startup = held[0].fetch()
            assert startup.json()["download"] == before
        updates.fetch_release.side_effect = OSError("offline")
        page.locator("#check-updates-btn").click()
        result = page.locator("#update-result")
        expect(result.locator("[data-status]")).to_have_text(result.get_attribute("data-offline"))
        assert client.get(STATUS).json["download"] == "unavailable"
        if delayed:
            held[0].fulfill(response=startup)
        if delivery == "delayed":
            expect(page.locator("#update-details")).to_be_visible()
        else:
            expect(page.locator("#update-details")).to_be_hidden()
            page.locator("#update-badge").click()
        expect(page.locator("#update-details")).to_contain_text("Testwarnung")
        expect(status).to_have_attribute("data-state", "unavailable")
        expect(page.locator("#update-install")).to_be_hidden()
        expect(page.locator("#update-badge")).not_to_contain_text("Neustart")
        assert client.post(INSTALL, headers=LOCAL, json=approved).status_code == 409


@pytest.mark.parametrize("with_package", [False, True])
def test_queued_download_superseded_by_new_critical_notice(client, browser, monkeypatch, key, conn, with_package):
    from playwright.sync_api import expect
    from test_issuer_profiles import SELLER

    app.SELLER_FILE.write_text(json.dumps(SELLER))
    monkeypatch.setattr(app, "ANNOUNCEMENT", None)
    enable(client)
    assert client.post(INSTALL, headers=LOCAL, json=confirmation(client)).status_code == 202
    wait()
    assert client.get(STATUS).json["download"] == "queued"
    with browser_session(browser, monkeypatch) as (page, base):
        page.goto(base)
        badge = page.locator("#update-badge")
        expect(badge).to_contain_text(NEW)
        replacement = signed(key, release_version="1.6.5") if with_package else {"tag_name": "v1.6.5"}
        updates.fetch_release.return_value = critical("1.6.5", replacement)
        conn.return_value.getresponse.return_value = Response()
        page.locator("#settings-toggle").click()
        with page.expect_response("**/check-updates"):
            page.locator("#check-updates-btn").click()
        expect(page.locator("#update-result")).to_contain_text("1.6.5")
        expect(page.locator("#update-result")).to_contain_text("Installation wurde verworfen")
        assert client.get(STATUS).json["download"] != "queued"
        expect(badge).to_contain_text("1.6.5")
        expect(badge).to_have_attribute("data-severity", "critical")
        expect(badge).not_to_contain_text("Neustart")
        if with_package:
            wait()
            assert client.get(STATUS).json["download"] == "ready"
            expect(page.locator("#update-download-status")).to_have_attribute("data-state", "ready")
            expect(page.locator("#update-install-prompt")).to_be_hidden()
        else:
            expect(page.locator("#update-install")).to_be_hidden()
    adapter = app.app.config["UPDATE_INSTALLER"]
    adapter.cancel_install.assert_called_once()
    adapter.install.assert_called_once()
    app._downloads.finish(adapter, lambda: app._downloads.job.package)
    adapter.finish_install.assert_not_called()
