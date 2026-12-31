"""Two settings pages served from Flask in memory, no HTTP connections.
Use only the project's mocked release API, package server and installer."""

from contextlib import contextmanager
from urllib.parse import urlsplit

import pytest
from test_update_order import downloads
from test_update_packages import LOCAL, PREF, START, STATUS, enable, wait
from test_update_packages import browser as browser
from test_update_packages import client as client
from test_update_packages import conn as conn
from test_update_packages import key as key

import app
import app_updates as updates

BASE = "http://localhost"


@contextmanager
def tab(browser, client):
    from playwright.sync_api import expect

    context = browser.new_context(service_workers="block")
    page = context.new_page()
    posted = []

    def route_local(route):
        req = route.request
        url = urlsplit(req.url)
        if url.netloc != "localhost":
            route.abort()
            return
        path = url.path + ("?" + url.query if url.query else "")
        if path == PREF:
            posted.append(req.post_data_json)
        r = client.open(
            path,
            method=req.method,
            headers={**LOCAL, **{k: v for k, v in req.headers.items() if k.startswith("x-update-")}},
            data=req.post_data_buffer,
            content_type=req.headers.get("content-type"),
        )
        route.fulfill(
            headers={k: v for k, v in r.headers if k.lower().startswith("x-update-")},
            status=r.status_code, content_type=r.content_type, body=r.get_data()
        )
        r.close()

    context.route("**/*", route_local)
    try:
        page.clock.install()
        page.goto(BASE + "/validate")
        expect(page.locator("#update-badge")).to_be_visible(timeout=5000)
        yield page, posted
    finally:
        context.close()


@pytest.mark.parametrize("previous", [False, True])
def test_download_change_must_not_reenable_withdrawn_checks(
    client, browser, previous, conn
):
    from playwright.sync_api import expect

    if previous:
        enable(client)
    else:
        downloads(client, False)
        assert client.post(START).json["download"] == "off"
    with tab(browser, client) as (page, posted):
        with tab(browser, app.app.test_client()) as (other, _):
            field = page.locator("#auto-update-downloads")
            assert field.is_checked() == previous
            with other.expect_response("**/updates/preference"):
                other.locator("#auto-update-checks").uncheck()
            assert client.get(STATUS).json["enabled"] is False
            initial_transfers = conn.call_count
            with page.expect_response("**/updates/preference"):
                field.set_checked(not previous)
            if app._downloads.job:
                wait()
            status = client.get(STATUS).json
            assert posted == [{"enabled": True, "download": not previous, "downloads_only": True}]
            expect(page.locator("#auto-update-checks")).not_to_be_checked()
            expect(field).not_to_be_checked()
            expect(field).to_be_disabled()
            assert status["download"] == "off"
            assert not status["enabled"]
            assert conn.call_count == initial_transfers


def test_confirmed_install_must_not_keep_promising_restart_after_expiry(
    client, browser, monkeypatch
):
    from playwright.sync_api import expect

    enable(client)
    time = updates.read_state(app.BASE / "update-check.json")["last_success"]
    fake_clock = time + 86398 * 10**9
    monkeypatch.setattr(app.time, "time_ns", lambda: fake_clock)
    adapter = app.app.config["UPDATE_INSTALLER"]
    with tab(browser, client) as (page, _):
        page.locator("#update-badge").click()
        page.locator("#update-install").click()
        with page.expect_response("**/updates/install"):
            page.locator("#update-install-confirm").click()
        wait()
        expect(page.locator("#update-download-status")).to_have_attribute(
            "data-state", "queued", timeout=5000
        )
        fake_clock = time + 86520 * 10**9
        page.clock.fast_forward(122000)
        assert client.get(STATUS).json["download"] == "unavailable"
        text = page.locator("#update-download-status").text_content()
        shown = page.locator("#update-download-status").get_attribute("data-state")
    app._downloads.finish(adapter, app._current_package)
    adapter.cancel_install.assert_called_once()
    adapter.finish_install.assert_not_called()
    assert shown == "expired", text


@pytest.mark.parametrize("event", [
    "window.dispatchEvent(new Event('focus'))",
    "window.UpdateChecks.preparePanel()()",
    "document.querySelector('#update-badge').click()",
])
def test_refresh_ready_package_after_wake_or_panel_reopen(client, browser, monkeypatch, event):
    from playwright.sync_api import expect

    enable(client)
    success = updates.read_state(app.BASE / "update-check.json")["last_success"]
    with tab(browser, client) as (page, _):
        status = page.locator("#update-download-status")
        expect(status).to_have_attribute("data-state", "ready")
        checks = updates.fetch_release.call_count
        # The renderer's timer hasn't run yet, but the approval is stale.
        monkeypatch.setattr(app.time, "time_ns", lambda: success + updates.INTERVAL_NS)
        with page.expect_response("**/updates/download-status"):
            page.evaluate(event)
        expect(status).to_have_attribute("data-state", "expired")
        expect(page.locator("#update-install")).to_be_hidden()
        assert updates.fetch_release.call_count == checks
