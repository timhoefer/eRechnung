"""End-to-end update links and recovery on disposable installation directories."""
import json

import pytest
from helpers import configure_test_store, editor_client
from test_issuer_profiles import SELLER, YEAR, number_on_page

import app
import upgrade_snapshot


@pytest.fixture
def installed(tmp_path, monkeypatch):
    folder = configure_test_store(monkeypatch, tmp_path / "install")
    app._write_json(app.CONFIG_FILE, {"data_dir": "", "preserved": True})
    app._write_json(app.SELLER_FILE, SELLER)
    monkeypatch.setattr(app, "_config_state", app.data_directory.ConfigState())
    assert app._open_configured_archive()
    client = editor_client()
    assert number_on_page(client) == f"{YEAR}-011"
    assert len(upgrade_snapshot.available_snapshots(folder)) == 1
    return client


def test_recovery_opens_only_a_copy_and_survives_restart(installed):
    base = app.BASE
    backup, = upgrade_snapshot.available_snapshots(base)
    # This file was created *after* the snapshot and is now required.
    app._write_json(base / "customers.json", [])
    app._protection.remember_files(base, app._write_json)
    original = app.OUTPUT_DIR.rename(base / "missing")
    before = {p.name: p.read_bytes() for p in original.iterdir()}
    response = installed.get("/")
    assert response.status_code == 503 and backup.name in response.text
    data = {"backup": backup.name, "confirm": "yes"}
    response = installed.post("/data-dir/restore", data=data)
    assert response.status_code == 303
    restored = app.DATA_DIR
    assert restored != base and restored.parent.parent == base
    assert (restored / "seller.json").read_bytes() == (base / "seller.json").read_bytes()
    assert not (restored / "customers.json").exists()
    assert not (base / "output").exists()
    assert {p.name: p.read_bytes() for p in original.iterdir()} == before
    assert (base / "customers.json").exists()
    assert json.loads(app.CONFIG_FILE.read_bytes()) == {"data_dir": str(restored), "preserved": True}
    assert app._open_configured_archive() and app.DATA_DIR == restored
    assert number_on_page(editor_client()) == f"{YEAR}-011"
    assert upgrade_snapshot.available_snapshots(base) == [backup]


@pytest.mark.parametrize("reason", ["healthy", "no consent", "unlisted", "incomplete", "different", "move"])
def test_failed_or_stale_restore_never_rebinds(installed, reason):
    base = app.BASE
    backup, = upgrade_snapshot.available_snapshots(base)
    if reason == "different":
        other = base.parent / "other"
        (other / "output").mkdir(parents=True)
        backup = upgrade_snapshot.create_snapshot(base, other, "1.6.3", archive_id="f" * 32)
    if reason != "healthy":
        app.OUTPUT_DIR.rename(base / "offline")
    if reason == "incomplete":
        backup.write_bytes(b"damaged")
    if reason == "move":
        app._config_state.pending_move = app.CONFIG_FILE
    before = app.CONFIG_FILE.read_bytes(), app.SELLER_FILE.read_bytes()
    data = {"backup": ("../Backups/" if reason == "unlisted" else "") + backup.name}
    if reason != "no consent":
        data["confirm"] = "yes"
    response = installed.post("/data-dir/restore", data=data)
    assert response.status_code == (303 if reason in ("healthy", "move") else 503)
    assert app.DATA_DIR == base
    assert not list(base.glob("Restored-*"))
    assert (app.CONFIG_FILE.read_bytes(), app.SELLER_FILE.read_bytes()) == before


@pytest.mark.parametrize("case", ["new", "current", "failed", "stale"])
def test_update_check_protects_local_data_before_offering_link(installed, case, monkeypatch):
    latest = app.APP_VERSION if case == "current" else "9.9.9"
    monkeypatch.setattr(app.app_updates, "fetch_release", lambda: {"tag_name": latest})
    if case == "failed":
        def fail(*args, **kwargs):
            raise upgrade_snapshot.SnapshotError()
        monkeypatch.setattr(upgrade_snapshot, "create_snapshot", fail)
    if case == "stale":
        installed.environ_base["HTTP_X_DATA_SCOPE"] = "old-folder"
    r = installed.post("/check-updates", headers={"X-Requested-With": "fetch"})
    if case == "new":
        assert r.json["backup"] and r.json["update_available"] and r.json["url"]
        assert len(upgrade_snapshot.available_snapshots(app.BASE)) == 2
    else:
        assert len(upgrade_snapshot.available_snapshots(app.BASE)) == 1
        if case == "failed":
            assert r.json["error"] == "backup" and not r.json["url"]
        elif case == "stale":
            assert r.status_code == 409 and "url" not in r.json
        else:
            assert r.json["update_available"] is False


@pytest.mark.parametrize("lang", ["de", "en"])
def test_unstable_folder_keeps_update_link_hidden_until_local_retry(installed, monkeypatch, lang):
    installed.set_cookie("lang", lang)
    calls = []

    def fetch():
        calls.append(True)
        return {"tag_name": "v9.9.9"}

    def unstable(path):
        raise upgrade_snapshot.SnapshotUnstable("private sync detail")

    monkeypatch.setattr(app.app_updates, "fetch_release", fetch)
    with monkeypatch.context() as sync:
        sync.setattr(upgrade_snapshot, "sleep", lambda delay: None)
        sync.setattr(upgrade_snapshot, "verify_snapshot", unstable)
        result = installed.post("/check-updates").json
        backup = installed.post("/updates/backup")
    assert result["error"] == "backup" and result["tag"] == "v9.9.9" and not result["url"]
    assert backup.status_code == 503
    assert result["backup_error"] == backup.json["message"] == app.translate(lang)["backup_sync_failed"]
    assert len(upgrade_snapshot.available_snapshots(app.BASE)) == 1
    assert installed.post("/updates/backup").json["ok"]
    assert len(upgrade_snapshot.available_snapshots(app.BASE)) == 2
    assert calls == [True]


@pytest.mark.parametrize("case", ["ok", "stale", "failed"])
def test_startup_notice_only_backs_up_on_explicit_request(installed, monkeypatch, case):
    calls = []

    def fetch():
        calls.append(True)
        return {"tag_name": "v9.9.9"}

    monkeypatch.setattr(app.app_updates, "fetch_release", fetch)
    app._write_json(app.BASE / "update-check.json", {"enabled": True})
    for path in ("/updates/startup", "/updates/startup?cached=1"):
        assert installed.post(path).json["update_available"]
    assert installed.get("/updates/notice").json["update_available"]
    assert len(upgrade_snapshot.available_snapshots(app.BASE)) == 1
    assert installed.get("/updates/backup").status_code == 405
    if case == "stale":
        installed.environ_base["HTTP_X_DATA_SCOPE"] = "previous-folder"
    elif case == "failed":
        def fail(*args, **kwargs):
            raise upgrade_snapshot.SnapshotError("private backup detail")
        monkeypatch.setattr(upgrade_snapshot, "create_snapshot", fail)
    response = installed.post("/updates/backup")
    assert calls == [True]
    assert response.status_code == {"ok": 200, "stale": 409, "failed": 503}[case]
    assert response.json["ok"] is (case == "ok")
    assert "private backup detail" not in response.text
    assert len(upgrade_snapshot.available_snapshots(app.BASE)) == (2 if case == "ok" else 1)


def test_update_optout_works_even_if_the_archive_can_no_longer_be_opened(installed, monkeypatch):
    app._write_json(app.BASE / "update-check.json", {"enabled": True})
    monkeypatch.setattr(app, "_archive_initialized", False)
    assert installed.post("/updates/preference", json={"enabled": False}).json["enabled"] is False
    assert installed.get("/updates/state").json["enabled"] is False
    assert installed.post("/updates/backup").status_code == 503
    assert len(upgrade_snapshot.available_snapshots(app.BASE)) == 1
