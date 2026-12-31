"""The blocked startup screen must work without the normal editor scripts."""
import io

import pytest
from test_browser_workflows import browser as browser
from test_browser_workflows import client as client
from test_browser_workflows import live_page as live_page
from test_issuer_profiles import SELLER, YEAR

import app
import upgrade_snapshot


@pytest.mark.parametrize("language", ["de", "en"])
def test_accept_update_and_restore_in_webview(live_page, monkeypatch, language, tmp_path):
    from playwright.sync_api import expect

    page, url = live_page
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

    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: io.BytesIO(b'{"tag_name":"v9.9.9"}'))
    page.locator("#settings-toggle").click()
    page.locator("#check-updates-btn").click()
    result = page.locator("#update-result")
    expect(result.locator("a")).to_have_attribute("href", app.GITHUB_RELEASES_URL)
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
