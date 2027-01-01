"""The blocked startup screen must work without the normal editor scripts."""

from types import SimpleNamespace

import pytest
from test_browser_workflows import browser as browser
from test_browser_workflows import client as client
from test_issuer_profiles import SELLER, YEAR
from test_updates_browser import MESSAGES, release
from test_updates_browser import update_page as update_page

import app
import upgrade_snapshot


def windows_desktop(monkeypatch):
    monkeypatch.setattr(app, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setitem(app.app.config, "DESKTOP", True)


@pytest.mark.parametrize("language, path, label", [("de", "", "Zur Downloadseite"), ("en", "/validate", "Go to downloads")])
def test_windows_manual_update_links(update_page, client, monkeypatch, language, path, label):
    from playwright.sync_api import expect

    page, url, fetch = update_page
    windows_desktop(monkeypatch)
    assert client.post("/updates/preference", json={"enabled": False}).status_code == 200
    page.context.add_cookies([{"name": "lang", "value": language, "url": url}])
    page.goto(url + path)
    if not path:
        page.locator("#settings-toggle").click()
    page.locator("#check-updates-btn").click()
    result = page.locator("#update-result")
    details = page.locator("#update-details")
    expect(page.locator("#auto-update-checks")).to_be_visible()
    expect(page.locator("#auto-update-downloads, #update-install")).to_have_count(0)
    page.locator("#update-badge").click()
    expect(details).to_be_visible()
    expect(details).to_contain_text(app.translate(language)["update_windows_manual"])
    website = "https://timhoefer.github.io/eRechnung/" + ("en/" if language == "en" else "") + "#download"
    for notice in (details, result):
        primary = notice.locator("a[data-download-page]")
        expect(primary).to_have_text(label)
        expect(primary).to_have_attribute("href", website)
        expect(primary).to_have_attribute("target", "_blank")
        expect(primary).to_have_attribute("rel", "noopener noreferrer")
        expect(notice.locator(".update-release-link")).to_have_attribute(
            "href", "https://github.com/timhoefer/eRechnung/releases/tag/v9.9.9")
    page.locator("#update-continue").click()
    fetch.return_value = {"tag_name": "v" + app.APP_VERSION}
    page.locator("#check-updates-btn").click()
    expect(page.locator("#update-badge")).to_be_hidden()
    expect(page.locator("#update-result a[href], #update-details a[href]")).to_have_count(0)


@pytest.mark.parametrize("language", ["de", "en"])
def test_accept_update_and_restore_in_webview(update_page, client, language, tmp_path):
    from playwright.sync_api import expect

    page, url, fetch = update_page
    assert client.post("/updates/preference", json={"enabled": False}).status_code == 200
    page.context.add_cookies([{"name": "lang", "value": language, "url": url}])
    original = app.DATA_DIR
    app._write_json(app.CONFIG_FILE, {"data_dir": str(original)})
    assert app._open_configured_archive()
    page.goto(url)
    expect(page.locator("html")).to_have_attribute("lang", language)
    expect(page.locator("main")).to_contain_text(SELLER["name"])
    expect(page.locator("#invoice-number")).to_have_count(0)
    page.locator("#confirm-existing-archive").click()
    expect(page.locator("#invoice-number")).to_have_value(f"{YEAR}-011")
    page.keyboard.press("Escape")
    assert len(upgrade_snapshot.available_snapshots(app.CONFIG_FILE.parent)) == 1

    page.locator("#settings-toggle").click()
    page.locator("#check-updates-btn").click()
    result = page.locator("#update-result")
    expect(result.locator("a")).to_have_attribute("href", "https://github.com/timhoefer/eRechnung/releases/tag/v9.9.9")
    fetch.assert_called_once()
    expect(result).to_contain_text(app.translate(language)["backup_done"])
    assert len(upgrade_snapshot.available_snapshots(app.CONFIG_FILE.parent)) == 2

    app.OUTPUT_DIR.rename(tmp_path / "offline")
    page.goto(url)
    expect(page.locator("#invoice-number")).to_have_count(0)
    restore = page.locator('form[action="/data-dir/restore"]')
    expect(restore.locator("option")).to_have_count(2)
    restore.locator("button").click()
    expect(restore).to_be_visible()
    restore.locator('[name="confirm"]').check()
    restore.locator("button").click()
    expect(page.locator("#invoice-number")).to_have_value(f"{YEAR}-011")
    assert app.DATA_DIR != original
    assert (app.DATA_DIR / "seller.json").read_bytes() == (original / "seller.json").read_bytes()
    assert not (original / "output").exists()


@pytest.mark.parametrize("tag, windows", [("v9.9.9", False), ("9.9.9", False), ("9.9.9", True)])
def test_manual_critical_notice_survives_failed_backup(update_page, client, monkeypatch, tag, windows):
    """Keep the warning and retry the snapshot without repeating the release check."""
    from playwright.sync_api import expect

    page, url, fetch = update_page
    if windows:
        windows_desktop(monkeypatch)
    assert client.post("/updates/preference", json={"enabled": False}).status_code == 200
    app._write_json(app.CONFIG_FILE, {"data_dir": str(app.DATA_DIR)})
    assert app._open_configured_archive()
    page.goto(url)
    page.locator("#confirm-existing-archive").click()
    page.locator("#settings-toggle").click()
    fetch.return_value = {**release("critical"), "tag_name": tag}

    def fail(*args, **kwargs):
        raise upgrade_snapshot.SnapshotError()

    details = page.locator("#update-details")
    result = page.locator("#update-result")
    with monkeypatch.context() as failed:
        failed.setattr(upgrade_snapshot, "create_snapshot", fail)
        page.locator("#check-updates-btn").click()
        expect(page.locator("#update-badge")).to_have_attribute("data-severity", "critical")
        expect(details).to_be_visible()
        if windows:
            expect(details).to_have_accessible_description(
                " ".join((MESSAGES["de"], app.translate("de")["update_windows_manual"],
                          app.translate("de")["update_recommendation"])))
        for notice in (details, result):
            expect(notice.locator("[data-update-message]")).to_have_text(MESSAGES["de"])
            expect(notice.locator("[data-backup-status]")).to_have_text(app.translate("de")["backup_failed"])
            expect(notice.locator("a[href]")).to_have_count(0)

    details.locator("[data-prepare-backup]").click()
    for notice in (details, result):
        if windows:
            expect(notice.locator("[data-download-page]")).to_have_attribute(
                "href", "https://timhoefer.github.io/eRechnung/#download")
        expect(notice.locator("a:not([data-download-page])")).to_have_attribute(
            "href", f"https://github.com/timhoefer/eRechnung/releases/tag/{tag}")
        expect(notice.locator("[data-backup-status]")).to_have_text(app.translate("de")["backup_done"])
    fetch.assert_called_once()


@pytest.mark.parametrize("path, windows", [("", False), ("/validate", False), ("/validate", True)])
def test_cached_release_requires_a_local_backup_before_opening(update_page, client, monkeypatch, path, windows):
    """The notice remains visible offline. Only the user's click starts a backup."""
    from playwright.sync_api import expect

    page, url, fetch = update_page
    if windows:
        windows_desktop(monkeypatch)
    assert client.post("/updates/preference", json={"enabled": True}).status_code == 200
    app._write_json(app.CONFIG_FILE, {"data_dir": str(app.DATA_DIR)})
    assert app._open_configured_archive()
    page.goto(url)
    with page.expect_response("**/updates/startup*"):
        page.locator("#confirm-existing-archive").click()
    badge = page.locator("#update-badge")
    expect(badge).to_contain_text("9.9.9")
    if path:
        page.goto(url + path)
    badge.click()
    details = page.locator("#update-details")
    link = details.locator("a[href]")
    button = details.locator("[data-prepare-backup]")
    expect(link).to_have_count(0)
    expect(button).to_be_visible()
    assert len(upgrade_snapshot.available_snapshots(app.CONFIG_FILE.parent)) == 1

    def fail(*args, **kwargs):
        raise upgrade_snapshot.SnapshotError()

    with monkeypatch.context() as failed:
        failed.setattr(upgrade_snapshot, "create_snapshot", fail)
        button.click()
        expect(details.locator("[data-backup-status]")).to_have_text(app.translate("de")["backup_failed"])
        expect(link).to_have_count(0)
        expect(button).to_be_enabled()

    button.click()
    if windows:
        expect(details.locator("[data-download-page]")).to_have_attribute(
            "href", "https://timhoefer.github.io/eRechnung/#download")
    expect(details.locator("a:not([data-download-page])")).to_have_attribute(
        "href", "https://github.com/timhoefer/eRechnung/releases/tag/v9.9.9")
    expect(button).to_be_hidden()
    assert len(upgrade_snapshot.available_snapshots(app.CONFIG_FILE.parent)) == 2
    fetch.assert_called_once()
