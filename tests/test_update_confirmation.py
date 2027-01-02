"""Exercise a slow backup and committed or rejected data folder changes with a fake installer."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock

import pytest
from test_browser_workflows import browser_session, open_editor
from test_editor_scope_browser import _save_directory
from test_update_lifecycle import tab
from test_update_packages import (
    INSTALL,
    LOCAL,
    PREF,
    START,
    STATUS,
    Response,
    confirmation,
    enable,
    wait,
)
from test_update_packages import browser as browser
from test_update_packages import client as client
from test_update_packages import conn as conn
from test_update_packages import key as key
from test_update_packages import protected as protected
from test_update_packages import queued_update as queued_update
from test_update_window_status import open_prompt

import app
import app_updates
import upgrade_snapshot


@pytest.mark.parametrize("fails", [False, True])
def test_install_drop_during_backup(browser, protected, monkeypatch, fails):
    from playwright.sync_api import expect

    enable(protected)
    adapter = app.app.config["UPDATE_INSTALLER"]
    entered, resume = Event(), Event()
    backup = app._backup_before_update
    if fails:
        monkeypatch.setattr(upgrade_snapshot, "create_snapshot", Mock(side_effect=upgrade_snapshot.SnapshotError()))

    def slow_backup():
        entered.set()
        assert resume.wait(15)
        return backup()

    monkeypatch.setattr(app, "_backup_before_update", slow_backup)
    with ThreadPoolExecutor(max_workers=1) as pool, tab(browser, protected) as (page, _):
        open_prompt(page)
        status = page.locator("#update-download-status")
        posted = []

        def lost_reply(route):
            request = route.request
            headers = LOCAL | {"X-Data-Scope": request.headers["x-data-scope"]}
            posted.append(pool.submit(app.app.test_client().post, INSTALL, json=request.post_data_json, headers=headers))
            assert entered.wait(5)
            route.abort("connectionreset")

        page.route("**/updates/install", lost_reply)
        try:
            with page.expect_response("**/updates/download-status") as reconciled:
                page.locator("#update-install-confirm").click()
            assert reconciled.value.json()["download"] == "installing"
            expect(status).to_have_attribute("data-state", "installing")
            expect(page.locator("#update-install")).to_be_hidden()
            assert not app_updates.read_state(app.BASE / "update-check.json").get("install_claim")
            adapter.install.assert_not_called()
        finally:
            resume.set()
        assert posted[0].result(timeout=5).status_code == (503 if fails else 202)
        wait()
        expect(status).to_have_attribute("data-state", "ready" if fails else "queued")
        assert len(posted) == 1
        app_updates.fetch_release.assert_called_once()
        if fails:
            expect(page.locator("#update-install")).to_be_enabled()
            expect(page.locator("#update-details a")).to_be_hidden()
            adapter.install.assert_not_called()
            adapter.finish_install.assert_not_called()
        else:
            expect(page.locator("#update-install")).to_be_hidden()
            app._downloads.finish(adapter, app._current_package)
            adapter.install.assert_called_once()
            adapter.finish_install.assert_called_once()


def test_preparing_blocks_duplicate_click_but_allows_opt_out(protected, monkeypatch):
    enable(protected)
    click = confirmation(protected)
    headers = LOCAL | {"X-Data-Scope": app.issuer_scope()}
    entered, resume = Event(), Event()
    backup = app._backup_before_update

    def slow_backup():
        entered.set()
        assert resume.wait(10)
        return backup()

    monkeypatch.setattr(app, "_backup_before_update", slow_backup)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(app.app.test_client().post, INSTALL, headers=headers, json=click)
        try:
            assert entered.wait(5)
            assert protected.get(STATUS).json["download"] == "installing"
            assert protected.post(INSTALL, headers=headers, json=click).status_code == 409
            assert protected.post(PREF, headers=LOCAL, json={"enabled": False}).status_code == 200
        finally:
            resume.set()
        assert first.result(timeout=5).status_code == 409
    assert protected.get(STATUS).json["download"] == "off"
    app.app.config["UPDATE_INSTALLER"].install.assert_not_called()


def test_folder_switch_clears_queued(queued_update, client, tmp_path):
    scope = app.issuer_scope()
    assert app.set_data_dir(str(tmp_path / "new")) == (True, "data_dir_ok")
    assert scope != app.issuer_scope()
    for info in (client.get(STATUS).json, client.post(START + "?cached=1").json, client.get("/updates/notice").json):
        assert info["download"] == "folder_changed" and "job" not in info
    assert app.set_data_dir("") == (True, "data_dir_ok")
    assert client.get(STATUS).json["download"] == "folder_changed"
    with pytest.raises(OSError):
        app._downloads.finish(queued_update, app._current_package)
    queued_update.cancel_install.assert_called_once()
    queued_update.finish_install.assert_not_called()


def test_new_check_after_move_requires_new_confirmation_and_current_backup(queued_update, client, conn, tmp_path):
    old = LOCAL | {"X-Data-Scope": app.issuer_scope()}
    assert app.set_data_dir(str(tmp_path / "new")) == (True, "data_dir_ok")
    headers = LOCAL | {"X-Data-Scope": app.issuer_scope()}
    conn.return_value.getresponse.return_value = Response()
    assert client.post("/check-updates", headers=headers).status_code == 200
    wait()
    queued_update.cancel_install.assert_called_once()
    assert client.get(STATUS).json["download"] == "ready"
    click = confirmation(client)
    assert client.post(INSTALL, headers=old, json=click).status_code == 409
    queued_update.install.assert_called_once()
    assert client.post(INSTALL, headers=headers, json=click).status_code == 202
    wait()
    assert client.get(STATUS).json["download"] == "queued"
    app._downloads.finish(queued_update, app._current_package)
    queued_update.finish_install.assert_called_once()


def test_failed_folder_switch_preserves_confirmation(queued_update, client, tmp_path, monkeypatch):
    monkeypatch.setattr(app, "_save_app_config", lambda *args: False)
    assert app.set_data_dir(str(tmp_path / "new")) == (False, "data_dir_err_save")
    assert client.get(STATUS).json["download"] == "queued"
    app._downloads.finish(queued_update, app._current_package)
    queued_update.finish_install.assert_called_once()


def test_rolled_back_external_move_preserves_confirmation(queued_update, client, tmp_path):
    original = app.CONFIG_FILE.read_bytes()
    app._write_json(app.CONFIG_FILE, {"data_dir": str(tmp_path / "other"), "pending_move": {}})
    assert client.get(STATUS).json["download"] == "queued"
    app.CONFIG_FILE.write_bytes(original)
    app._downloads.finish(queued_update, app._current_package)
    queued_update.finish_install.assert_called_once()


def test_external_folder_change_retires_restart_notice(queued_update, client, tmp_path):
    original = app.CONFIG_FILE.read_bytes()
    app._write_json(app.CONFIG_FILE, {"data_dir": str(tmp_path / "other")})
    status = client.get(STATUS).json
    assert status["download"] == "folder_changed" and "job" not in status
    app.CONFIG_FILE.write_bytes(original)
    assert client.get(STATUS).json["download"] == "folder_changed"
    with pytest.raises(OSError):
        app._downloads.finish(queued_update, app._current_package)
    queued_update.finish_install.assert_not_called()


@pytest.mark.parametrize(("language", "title", "hint"), [
    ("de", "Installation verworfen", "Der Datenordner hat sich geändert."),
    ("en", "Installation cancelled", "The data folder changed."),
])
def test_editor_retires_confirmed_install_after_moving_folder(queued_update, browser, tmp_path, monkeypatch, language, title, hint):
    from playwright.sync_api import expect

    with browser_session(browser, monkeypatch) as live:
        page, base = live
        page.context.add_cookies([{"name": "lang", "value": language, "url": base}])
        page = open_editor(live)
        status = page.locator("#update-download-status")
        expect(status).to_have_attribute("data-state", "queued")
        # A queued job has already secured the folder. Do not offer a second
        # backup next to the restart instruction.
        expect(page.locator("#update-details [data-prepare-backup]")).to_have_attribute("hidden", "")
        assert _save_directory(page, tmp_path / "new", change_filter=False).json()["ok"]
        expect(status).to_have_attribute("data-state", "folder_changed")
        expect(status).to_contain_text(hint)
        expect(page.locator("#update-badge")).to_contain_text(title)
        queued_update.finish_install.assert_not_called()
        app_updates.fetch_release.assert_called_once()
