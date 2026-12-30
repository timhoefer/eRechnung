"""A damaged or temporarily unreadable config must never select another archive."""
import json
from pathlib import Path

import pytest
from test_issuer_profiles import client as client

import app
import data_move


def _acknowledge(client):
    return client.post("/whats-new/seen", json={"id": app.ANNOUNCEMENT["id"]})


@pytest.mark.parametrize("error", [OSError, FileNotFoundError, PermissionError])
def test_unreadable_config_does_not_forget_custom_directory(client, monkeypatch, error):
    chosen = app.DATA_DIR
    app.CONFIG_FILE.write_text(json.dumps({"data_dir": str(chosen), "keep": True}), encoding="utf-8")
    original = app.CONFIG_FILE.read_bytes()
    monkeypatch.setattr(app, "ANNOUNCEMENT", {"id": "test", "items": [{}]})
    read = Path.read_text

    def transient_failure(path, *args, **kwargs):
        if path == app.CONFIG_FILE:
            raise error("Temporary read failure (test)")
        return read(path, *args, **kwargs)

    with monkeypatch.context() as phase:
        phase.setattr(Path, "read_text", transient_failure)
        response = _acknowledge(client)
    assert response.status_code == 503 and not response.json["ok"]
    assert app.CONFIG_FILE.read_bytes() == original
    assert app._resolve_data_dir() == chosen
    assert _acknowledge(client).json == {"ok": True}
    assert app._load_app_config() == {"data_dir": str(chosen), "keep": True, "seen_announcements": ["test"]}


@pytest.mark.parametrize("raw", [
    b"[]", b"{", b"\xff", b'{"data_dir":42}', b'{"data_dir":false}', b'{"data_dir":null}',
    b'{"data_dir":"   "}', b'{"data_dir":"bad\\u0000path"}', b'{"data_dir":"/broken/\\ud800"}',
    b'{"seen_announcements":"oops"}',
])
def test_invalid_config_blocks_startup_and_recovers_only_the_restored_archive(client, monkeypatch, raw):
    selected = app.DATA_DIR
    app.CONFIG_FILE.write_bytes(raw)
    assert app._resolve_data_dir() is None
    for name in ("DATA_DIR", "SELLER_FILE", "OUTPUT_DIR", "CUSTOMERS_FILE"):
        monkeypatch.delattr(app, name)
    monkeypatch.setattr(app, "_archive_initialized", app._open_configured_archive())

    for language, message in [("de", "Einstellungen für den Datenordner"), ("en", "data folder settings")]:
        client.set_cookie("lang", language)
        result = client.get("/")
        assert result.status_code == 503 and message in result.text
        assert "config.json" in result.text and 'id="onboard-modal"' not in result.text
    assert client.get("/static/style.css").status_code == 200
    for path in ("/generate", "/settings/autosave", "/whats-new/seen", "/data-dir", "/data-dir/reconnect"):
        result = client.post(path, json={"data_dir": str(selected)})
        assert result.status_code == 503 and not result.json["ok"]
    assert app.CONFIG_FILE.read_bytes() == raw and not app.BASE.exists()

    # An intermediate sync state must not be interpreted as a fresh installation.
    app.CONFIG_FILE.unlink()
    assert client.get("/").status_code == 503 and not app.BASE.exists()
    app.CONFIG_FILE.write_text(json.dumps({"data_dir": str(selected)}), encoding="utf-8")
    assert client.get("/").status_code == 200
    assert app.DATA_DIR == selected and app.SELLER_FILE == selected / "seller.json"
    assert not app.BASE.exists()


@pytest.mark.parametrize("language, restart", [("de", "starte eRechnung neu"), ("en", "restart eRechnung")])
def test_retry_in_running_app_requires_the_same_archive(client, tmp_path, language, restart):
    client.set_cookie("lang", language)
    active = app.DATA_DIR
    settings = json.dumps({"data_dir": str(active)})
    app.CONFIG_FILE.write_text(settings, encoding="utf-8")
    assert client.get("/").status_code == 200
    app.CONFIG_FILE.write_bytes(b"{")
    assert client.get("/").status_code == 503

    other = tmp_path / "other"
    (other / "output").mkdir(parents=True)
    restored = json.dumps({"data_dir": str(other)})
    app.CONFIG_FILE.write_text(restored, encoding="utf-8")
    retry = client.get("/")
    assert retry.status_code == 503 and restart in retry.text
    assert 'id="invoice-form"' not in retry.text
    for path in ("/generate", "/settings/autosave", "/whats-new/seen", "/data-dir", "/data-dir/reconnect"):
        result = client.post(path, json={"data_dir": str(active)})
        assert result.status_code == 503 and restart in result.json["message"]
    assert app.DATA_DIR == active and app.CONFIG_FILE.read_text(encoding="utf-8") == restored

    app.CONFIG_FILE.write_text(settings, encoding="utf-8")
    retry = client.get("/")
    assert retry.status_code == 200 and 'id="invoice-form"' in retry.text
    assert app.DATA_DIR == active


def test_missing_config_after_an_acknowledged_write_cannot_be_reinitialized(client):
    assert _acknowledge(client).status_code == 200
    app.CONFIG_FILE.unlink()
    assert _acknowledge(client).status_code == 503
    assert not app.CONFIG_FILE.exists()


def test_dangling_config_link_is_not_an_initial_install(client, tmp_path):
    app.CONFIG_FILE.symlink_to(tmp_path / "offline.json")
    assert app._resolve_data_dir() is None
    assert _acknowledge(client).status_code == 503
    assert app.CONFIG_FILE.is_symlink()


@pytest.mark.parametrize("operation", ["move", "reconnect", "acknowledge"])
def test_corrupt_config_is_never_replaced_in_running_app(client, tmp_path, operation):
    current = app.DATA_DIR
    target = tmp_path / "target"
    app.CONFIG_FILE.write_bytes(b"{")
    if operation == "move":
        assert app.set_data_dir(str(target)) == (False, "config_unreadable")
        assert not target.exists() and app.SELLER_FILE.exists()
    elif operation == "reconnect":
        current.rename(target)
        assert client.post("/data-dir/reconnect", data={"data_dir": str(target)}).status_code == 503
    else:
        assert _acknowledge(client).status_code == 503
    assert app.DATA_DIR == current and app.CONFIG_FILE.read_bytes() == b"{"


def test_failed_config_read_after_copy_keeps_original_archive(client, tmp_path, monkeypatch):
    current = app.DATA_DIR
    target = tmp_path / "target"
    saved = app.SELLER_FILE.read_bytes()
    copy = data_move.copy_new_file

    def interrupt(src, dst, checksum):
        copy(src, dst, checksum)
        app.CONFIG_FILE.write_bytes(b"{")

    monkeypatch.setattr(data_move, "copy_new_file", interrupt)
    assert app.set_data_dir(str(target)) == (False, "data_dir_err_save")
    assert app.CONFIG_FILE.read_bytes() == b"{"
    assert app.DATA_DIR == current and app.SELLER_FILE.read_bytes() == saved
