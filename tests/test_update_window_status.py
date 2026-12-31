"""Local window status and shutdown with fake releases, downloads and installers."""

import socket
import socketserver
import sys
import threading
from unittest.mock import MagicMock, Mock

import pytest
from test_update_lifecycle import tab
from test_update_packages import (
    INSTALL,
    LOCAL,
    NEW,
    STATUS,
    confirmation,
    critical,
    enable,
    signed,
    wait,
)
from test_update_packages import browser as browser
from test_update_packages import client as client
from test_update_packages import conn as conn
from test_update_packages import key as key
from werkzeug.serving import ThreadedWSGIServer, WSGIRequestHandler

import app
import app_updates
import desktop


def open_prompt(page):
    from playwright.sync_api import expect

    with page.expect_response("**/updates/download-status"):
        page.locator("#update-badge").click()
    page.locator("#update-install").click()
    expect(page.locator("#update-install-confirm")).to_be_visible()


def test_local_notice_cannot_start_or_repeat_an_install(client, browser, conn):
    from playwright.sync_api import expect

    enable(client)
    adapter = app.app.config["UPDATE_INSTALLER"]
    path = app.BASE / "update-check.json"
    with tab(browser, client) as (page, _):
        open_prompt(page)
        before = path.read_bytes()
        stale = client.get("/updates/notice").json
        assert stale["download"] == "ready" and stale["job"] == confirmation(client)["job"]
        assert path.read_bytes() == before
        adapter.install.assert_not_called()
        with page.expect_response("**/updates/install") as response:
            page.locator("#update-install-confirm").click()
        assert response.value.status == 202
        wait()
        status = page.locator("#update-download-status")
        expect(status).to_have_attribute("data-state", "queued")
        before = path.read_bytes()
        # A local read taken just before confirmation is delivered afterwards.
        page.route("**/updates/notice?*", lambda route: route.fulfill(json=stale), times=1)
        with page.expect_response("**/updates/download-status"):
            assert page.evaluate("window.UpdateChecks.confirmExport()")
        expect(status).to_have_attribute("data-state", "queued")
        expect(page.locator("#update-install")).to_be_hidden()
        with page.expect_response("**/updates/notice?*") as fresh:
            assert page.evaluate("window.UpdateChecks.confirmExport()")
        assert fresh.value.json()["download"] == "queued"
        expect(status).to_have_attribute("data-state", "queued")
        assert path.read_bytes() == before
        app_updates.fetch_release.assert_called_once()
        conn.assert_called_once()
        adapter.install.assert_called_once()
        adapter.finish_install.assert_not_called()


def test_second_confirmation_same_version(client, browser):
    from playwright.sync_api import expect

    enable(client)
    adapter = app.app.config["UPDATE_INSTALLER"]
    with tab(browser, client) as (page, _), tab(browser, app.app.test_client()) as (other, _):
        open_prompt(page)
        open_prompt(other)
        with other.expect_response("**/updates/install") as first:
            other.locator("#update-install-confirm").click()
        assert first.value.status == 202
        wait()
        with page.expect_response("**/updates/install") as second:
            page.locator("#update-install-confirm").click()
        assert second.value.status == 409
        assert client.get(STATUS).json["download"] == "queued"
        expect(page.locator("#update-download-status")).to_have_attribute("data-state", "queued")
        expect(page.locator("#update-install")).to_be_hidden()
        app._downloads.finish(adapter, app._current_package)
        adapter.install.assert_called_once()
        adapter.finish_install.assert_called_once()


@pytest.mark.parametrize("checks", [True, False])
def test_revoke_updates_open_panel(client, browser, checks):
    from playwright.sync_api import expect

    enable(client)
    with tab(browser, client) as (page, _), tab(browser, app.app.test_client()) as (other, _):
        switch = "#auto-update-downloads" if checks else "#auto-update-checks"
        with other.expect_response("**/updates/preference"):
            other.locator(switch).uncheck()
        assert client.get(STATUS).json["download"] == "off"
        with page.expect_response("**/updates/download-status"):
            page.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(page.locator("#update-download-status")).to_have_attribute("data-state", "off")
        downloads = page.locator("#auto-update-downloads")
        expect(downloads).not_to_be_checked()
        expect(downloads).to_be_enabled(enabled=checks)
        expect(page.locator("#auto-update-checks")).to_be_checked(checked=checks)
        app_updates.fetch_release.assert_called_once()
        # The next explicit opt-in must use the revision of the refreshed switches.
        with page.expect_response("**/updates/preference") as response:
            page.locator(switch).check()
        assert response.value.ok


@pytest.mark.parametrize("latest", [NEW, "1.6.5"])
def test_refresh_adopts_critical_notice_and_retires_old_confirmation(client, browser, key, latest):
    from playwright.sync_api import expect

    enable(client)
    with tab(browser, client) as (page, _), tab(browser, app.app.test_client()) as (other, _):
        open_prompt(page)
        before = client.get(STATUS).json["job"]
        release = signed(key) if latest == NEW else {"tag_name": "v" + latest}
        app_updates.fetch_release.return_value = critical(latest, release)
        with other.expect_response("**/check-updates"):
            other.locator("#check-updates-btn").click()
        if latest == NEW:
            wait()
        with page.expect_response("**/updates/download-status") as refresh:
            page.evaluate("window.dispatchEvent(new Event('focus'))")
        actual = refresh.value.json()
        assert actual["severity"] == "critical" and actual.get("job") != before
        assert actual["download"] == ("ready" if latest == NEW else "unavailable")
        badge = page.locator("#update-badge")
        expect(badge).to_contain_text(latest)
        expect(badge).to_have_attribute("data-severity", "critical")
        expect(page.locator("#update-details")).to_contain_text("Testwarnung")
        expect(page.locator("#update-details a")).to_have_attribute(
            "href", f"https://github.com/timhoefer/eRechnung/releases/tag/v{latest}"
        )
        expect(page.locator("#update-install-prompt")).to_be_hidden()
        app.app.config["UPDATE_INSTALLER"].install.assert_not_called()
        assert app_updates.fetch_release.call_count == 2


def test_focus_clears_superseded_package_then_tracks_optout_without_badge(client, browser):
    from playwright.sync_api import expect

    enable(client)
    with tab(browser, client) as (page, _), tab(browser, app.app.test_client()) as (other, _):
        open_prompt(page)
        app_updates.fetch_release.return_value = {"tag_name": "v1.6.3"}
        with other.expect_response("**/check-updates"):
            other.locator("#check-updates-btn").click()
        with page.expect_response("**/updates/download-status"):
            page.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(page.locator("#update-badge")).to_be_hidden()
        expect(page.locator("#update-details")).to_be_hidden()
        with other.expect_response("**/updates/preference"):
            other.locator("#auto-update-downloads").uncheck()
        with page.expect_response("**/updates/download-status"):
            page.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(page.locator("#auto-update-downloads")).not_to_be_checked()
        app.app.config["UPDATE_INSTALLER"].install.assert_not_called()
        assert app_updates.fetch_release.call_count == 2


@pytest.mark.parametrize("idle", [True, False])
def test_shutdown_bounds_idle_connections_and_requires_resolved_preferences(client, monkeypatch, idle):
    enable(client)
    adapter = app.app.config["UPDATE_INSTALLER"]
    assert client.post(INSTALL, headers=LOCAL, json=confirmation(client)).status_code == 202
    wait()
    assert client.get(STATUS).json["download"] == "queued"
    webview = MagicMock()
    monkeypatch.setitem(sys.modules, "webview", webview)
    monkeypatch.setitem(app.app.config, "DESKTOP", True)
    server = ThreadedWSGIServer.__new__(ThreadedWSGIServer)
    socketserver.BaseServer.__init__(server, ("127.0.0.1", 0), WSGIRequestHandler)
    server.socket, control = socket.socketpair()
    request, browser = socket.socketpair()
    server.server_port = 0
    server.app = app.app
    server.ssl_context = None
    monkeypatch.setattr(desktop, "make_server", Mock(return_value=server))

    def close_window(**kwargs):
        if idle:
            # One webview preconnection that never sends an HTTP request.
            server.process_request(request, ("127.0.0.1", 0))

    webview.start.side_effect = close_window
    if not idle:
        monkeypatch.setattr(app_updates, "wait_for_preferences", Mock(return_value=False))
    with control, server.socket, request, browser:
        appthread = threading.Thread(target=desktop.main)
        appthread.start()
        try:
            appthread.join(timeout=15)
            assert not appthread.is_alive()
        finally:
            browser.close()
            appthread.join(timeout=3)
    if idle:
        adapter.finish_install.assert_called_once()
    else:
        adapter.finish_install.assert_not_called()
        adapter.cancel_install.assert_called_once()
