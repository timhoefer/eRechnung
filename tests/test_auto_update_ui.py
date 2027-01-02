"""Use real forms and local preferences. Never fetch or install a package."""
import re
from unittest.mock import Mock

import pytest
from test_browser_workflows import browser as browser
from test_browser_workflows import browser_session
from test_issuer_profiles import client as client

import app
import app_updates

VERSION = "9.9.9"
JOB = "0123456789abcdef" * 2


@pytest.fixture
def desktop(client, browser, monkeypatch):
    app.BASE.mkdir(exist_ok=True)
    monkeypatch.setattr(app, "ANNOUNCEMENT", None)
    monkeypatch.setitem(app.app.config, "UPDATE_PLATFORM", "macos")
    installer = Mock()
    monkeypatch.setitem(app.app.config, "UPDATE_INSTALLER", installer)
    fetch = Mock(side_effect=OSError("offline"))
    monkeypatch.setattr(app_updates, "fetch_release", fetch)
    external, installs = [], []
    with browser_session(browser, monkeypatch) as (page, base):
        def block_external(route):
            external.append(route.request.url)
            route.abort()

        def install(route):
            installs.append(route.request)
            route.fulfill(json={"download": "installing"})

        page.route(re.compile(r"^https?://(?!127\.0\.0\.1:)"), block_external)
        page.route(base + "/updates/install", install)
        yield page, base, installs
    installer.install.assert_not_called()
    fetch.assert_not_called()
    assert external == []


def release(state):
    return {"current": app.APP_VERSION, "latest": VERSION, "enabled": True, "update_available": True,
            "update_session": app._UPDATE_SESSION, "check_order": next(app._update_check_order),
            "download": state, "job": JOB if state == "ready" else None, "severity": "normal", "message": "", "error": None}


def test_download_requires_separate_consent_and_can_be_disabled(desktop):
    from playwright.sync_api import expect

    page, base, installs = desktop
    page.route("**/updates/startup*", lambda route: route.fulfill(json=release("off")))
    page.route("**/check-updates", lambda route: route.fulfill(json=release("off")))
    page.goto(base)
    with page.expect_request("**/updates/preference") as choice:
        page.locator("#update-enable").click()
    assert choice.value.post_data_json == {"enabled": True, "initial": True}
    page.locator("#settings-toggle").click()
    checks = page.locator("#auto-update-checks")
    downloads = page.locator("#auto-update-downloads")
    expect(downloads).to_be_enabled()
    expect(downloads).not_to_be_checked()
    expect(page.locator("#update-download-hint")).to_contain_text("GitHub")
    with page.expect_response("**/updates/preference") as choice:
        downloads.check()
    assert choice.value.request.post_data_json == {"enabled": True, "download": True, "downloads_only": True}
    expect(downloads).to_be_checked()
    with page.expect_response("**/updates/preference"):
        checks.uncheck()
    expect(downloads).to_be_disabled()
    expect(downloads).not_to_be_checked()
    page.goto(base + "/validate")
    expect(checks).not_to_be_checked()
    expect(downloads).to_be_disabled()
    page.locator("#check-updates-btn").click()
    expect(page.locator("#update-result")).to_contain_text(VERSION)
    page.locator("#update-badge").click()
    expect(page.locator("#update-install")).to_be_hidden()
    expect(page.locator("#update-details a")).to_be_visible()
    assert installs == []


def test_reopening_settings_during_download_consent(desktop):
    from playwright.sync_api import expect

    page, base, installs = desktop
    page.route("**/updates/startup*", lambda route: route.fulfill(json=release("ready")))
    page.goto(base)
    page.locator("#update-enable").click()
    toggle = page.locator("#settings-toggle")
    toggle.click()
    delayed = []
    page.route("**/updates/preference", lambda route: delayed.append(route), times=1)
    downloads = page.locator("#auto-update-downloads")
    with page.expect_request("**/updates/preference"):
        downloads.check()
    toggle.click()
    toggle.click()
    expect(downloads).to_be_disabled()
    expect(page.locator("#auto-update-checks")).to_be_disabled()
    delayed.pop().continue_()
    expect(downloads).to_be_enabled()
    expect(downloads).to_be_checked()
    expect(page.locator("#update-download-details")).to_be_visible()
    assert not installs


@pytest.mark.parametrize(("path", "lang", "platform"), [
    ("/", "de", "macos"), ("/validate", "en", "windows"),
])
def test_confirmed_install_only_and_manual_restart(desktop, monkeypatch, path, lang, platform):
    from playwright.sync_api import expect

    page, base, installs = desktop
    monkeypatch.setitem(app.app.config, "UPDATE_PLATFORM", platform)
    page.context.add_cookies([{"name": "lang", "value": lang, "url": base}])
    page.route("**/updates/startup*", lambda route: route.fulfill(json=release("downloading")))
    page.route("**/updates/download-status", lambda route: route.fulfill(
        json={"download": "queued" if installs else "ready", "latest": VERSION, "job": JOB}))
    page.goto(base)
    page.locator("#update-manual").click()
    if path == "/":
        page.locator("#settings-toggle").click()
    else:
        expect(page.locator("#update-consent")).to_be_hidden()
        page.goto(base + path)
    page.locator("#auto-update-checks").check()
    page.locator("#auto-update-downloads").check()
    page.locator("#update-download-details").click()
    dialog = page.locator("#update-details")
    install = page.locator("#update-install")
    expect(install).to_be_visible()
    install.click()
    page.locator("#update-install-cancel").click()
    assert not installs
    install.click()
    page.locator("#update-install-confirm").click()
    status = page.locator("#update-download-status")
    expect(status).to_have_attribute("data-state", "queued")
    expect(status).to_contain_text("erneut" if lang == "de" else "Reopen")
    expect(dialog).to_be_visible()
    expect(install).to_be_hidden()
    expect(dialog.locator("a")).to_be_visible()
    assert len(installs) == 1
    request = installs[0]
    assert request.method == "POST"
    assert request.headers["origin"] == base
    assert request.headers["x-data-scope"] == app.issuer_scope()
    assert request.headers["content-type"] == "application/json"
    assert request.post_data_json == {"version": VERSION, "job": JOB}
    page.keyboard.press("Escape")
    expect(page.locator("#update-badge")).to_contain_text("Neustart" if lang == "de" else "Restart")


def test_manual_check_backup_error_takes_priority_over_ready_package(desktop, monkeypatch):
    from playwright.sync_api import expect

    page, base, installs = desktop
    settings = app._update_settings
    monkeypatch.setattr(app, "_update_settings", lambda: settings() | {"update_backup_required": True})
    page.context.add_cookies([{"name": "lang", "value": "en", "url": base}])
    ui = app.translate("en")
    page.route("**/updates/startup*", lambda route: route.fulfill(json=release("ready")))
    page.route("**/updates/download-status", lambda route: route.fulfill(json=release("ready")))
    checks, retries = [], []

    def check(route):
        checks.append(route.request)
        route.fulfill(json=release("ready") | {
            "error": "backup", "backup_error": ui["backup_sync_failed"], "download_valid_ms": 120_000,
        })

    page.route("**/check-updates", check)
    page.route("**/updates/backup", lambda route: retries.append(route))
    page.goto(base)
    page.locator("#update-enable").click()
    page.locator("#settings-toggle").click()
    page.locator("#auto-update-downloads").check()
    panel = page.locator("#update-download-state")
    expect(panel).to_be_visible()
    page.locator("#check-updates-btn").click()
    result = page.locator("#update-result")
    expect(result.locator("[data-backup-status]")).to_have_text(ui["backup_sync_failed"])
    expect(panel).to_be_hidden()

    # Opening the dialog refreshes the local package state. A ready download
    # cannot undo the failed backup or authorize the installation.
    with page.expect_response("**/updates/download-status"):
        page.locator("#update-badge").click()
    details = page.locator("#update-details")
    status = page.locator("#update-download-status")
    install = page.locator("#update-install")
    expect(details.locator("[data-backup-status]")).to_have_text(ui["backup_sync_failed"])
    expect(status).to_be_hidden()
    expect(install).to_be_hidden()
    with page.expect_request("**/updates/backup"):
        details.locator("[data-prepare-backup]").click()
    for notice in (result, details):
        expect(notice.locator("[data-prepare-backup]")).to_be_disabled()
        expect(notice.locator("[data-backup-status]")).to_have_text(ui["update_preparing_backup"])
    expect(install).to_be_disabled()
    expect(status).to_be_hidden()
    retries.pop().fulfill(json={"ok": True, "backup": ui["backup_done"]})
    for notice in (result, details):
        expect(notice.locator("[data-backup-status]")).to_have_text(ui["backup_done"])
        expect(notice.locator("[data-prepare-backup]")).to_be_hidden()
    expect(status).to_be_visible()
    expect(status).to_have_text(ui["update_ready"])
    expect(panel).to_be_visible()
    expect(install).to_be_enabled()
    install.click()
    expect(page.locator("#update-install-confirm")).to_be_visible()
    assert len(checks) == 1
    assert not installs


def test_failed_install_backup_keeps_release_link_unavailable(desktop, monkeypatch):
    from playwright.sync_api import expect

    page, base, installs = desktop
    settings = app._update_settings
    monkeypatch.setattr(app, "_update_settings", lambda: settings() | {"update_backup_required": True})
    page.route("**/updates/startup*", lambda route: route.fulfill(json=release("ready")))
    page.route("**/updates/download-status", lambda route: route.fulfill(json=release("ready")))
    backups, confirmations = [], []
    page.route("**/updates/backup", lambda route: backups.append(route))
    page.route("**/updates/install", lambda route: confirmations.append(route))
    page.goto(base)
    page.locator("#update-enable").click()
    page.locator("#settings-toggle").click()
    page.locator("#auto-update-downloads").check()
    page.locator("#update-download-details").click()
    link = page.locator("#update-details a")
    expect(link).to_be_hidden()
    backup = page.locator("#update-details [data-prepare-backup]")
    install = page.locator("#update-install")
    with page.expect_request("**/updates/backup"):
        backup.click()
    expect(install).to_be_disabled()
    backups.pop().fulfill(json={"ok": True, "backup": "Backup completed"})
    expect(link).to_be_visible()
    expect(install).to_be_enabled()
    install.click()
    with page.expect_request("**/updates/install"):
        page.locator("#update-install-confirm").click()
    expect(backup).to_be_disabled()
    expect(link).to_be_hidden()
    assert link.get_attribute("href") is None
    confirmations.pop().fulfill(status=503, json={"ok": False, "error": "backup", "message": "Backup failed"})
    expect(page.locator("#update-details [data-backup-status]")).to_have_text("Backup failed")
    expect(link).to_be_hidden()
    assert link.get_attribute("href") is None
    expect(page.locator("#update-install-confirm")).to_be_hidden()
    expect(backup).to_be_enabled()
    expect(install).to_be_hidden()
    expect(page.locator("#update-download-status")).to_be_hidden()
    expect(page.locator("#update-download-state span")).to_have_text("Backup failed")
    expect(page.locator("#update-download-details")).to_be_visible()
    # Another window can confirm the install. Hide the obsolete retry hint
    # during handoff, but keep the failed backup if that install is cancelled.
    page.route("**/updates/download-status", lambda route: route.fulfill(json=release("queued")), times=1)
    with page.expect_response("**/updates/download-status"):
        page.evaluate("window.dispatchEvent(new Event('focus'))")
    status = page.locator("#update-download-status")
    expect(status).to_have_attribute("data-state", "queued")
    expect(backup).to_be_hidden()
    expect(page.locator("#update-details [data-backup-status]")).to_be_hidden()
    with page.expect_response("**/updates/download-status"):
        page.evaluate("window.dispatchEvent(new Event('focus'))")
    expect(status).to_have_attribute("data-state", "ready")
    expect(status).to_be_hidden()
    expect(install).to_be_hidden()
    expect(backup).to_be_visible()
    expect(page.locator("#update-details [data-backup-status]")).to_have_text("Backup failed")
    assert not confirmations
    assert not installs


def test_unsaved_invoice_blocks_both_install_steps(desktop):
    from playwright.sync_api import expect

    page, base, installs = desktop
    page.route("**/updates/startup*", lambda route: route.fulfill(json=release("ready")))
    page.goto(base)
    page.locator("#update-enable").click()
    page.locator("#settings-toggle").click()
    page.locator("#auto-update-downloads").check()
    expect(page.locator("#update-download-details")).to_be_visible()
    page.locator("#settings-toggle").click()
    number = page.locator("#invoice-number")
    original = number.input_value()
    number.fill("TEST-EDIT")
    page.locator("#update-badge").click()
    page.locator("#update-install").click()
    expect(page.locator("#update-install-error")).to_be_visible()
    expect(page.locator("#update-install-confirm")).to_be_hidden()
    page.keyboard.press("Escape")
    expect(number).to_have_value("TEST-EDIT")
    number.fill(original)
    page.locator("#update-badge").click()
    page.locator("#update-install").click()
    # Model a late form change while confirmation is already on screen.
    number.evaluate("input => input.value = 'TEST-LATE-EDIT'")
    page.locator("#update-install-confirm").click()
    expect(page.locator("#update-install-error")).to_be_visible()
    assert not installs


@pytest.mark.parametrize("offer", [{"latest": "9.9.8", "job": JOB}, {"latest": VERSION}])
def test_stale_or_unidentified_download_cannot_install_and_refresh_is_local(desktop, offer):
    from playwright.sync_api import expect

    page, base, installs = desktop
    checks = []

    def startup(route):
        checks.append(route.request.url)
        route.fulfill(json=release("downloading"))

    page.route("**/updates/startup*", startup)
    page.route("**/updates/download-status", lambda route: route.fulfill(
        json={"download": "ready", **offer}))
    page.goto(base)
    page.locator("#update-enable").click()
    page.locator("#settings-toggle").click()
    page.locator("#auto-update-downloads").check()
    page.locator("#update-download-details").click()
    status = page.locator("#update-download-status")
    expect(status).to_have_attribute("data-state", "unknown")
    expect(page.locator("#update-install")).to_be_hidden()
    before_refresh = len(checks)
    page.route("**/updates/download-status", lambda route: route.fulfill(
        json={"download": "failed", "latest": VERSION}))
    page.locator("#update-refresh").click()
    expect(status).to_have_attribute("data-state", "failed")
    expect(page.locator("#update-install")).to_be_hidden()
    expect(page.locator("#update-details a")).to_have_attribute(
        "href", f"https://github.com/timhoefer/eRechnung/releases/tag/v{VERSION}")
    assert len(checks) == before_refresh
    assert not installs
