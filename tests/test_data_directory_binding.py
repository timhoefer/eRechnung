"""A second running app must respect folder changes and interrupted moves."""
import json
import shutil
from pathlib import Path

import pytest
from helpers import accept_existing_archive
from test_issuer_profiles import YEAR, number_on_page
from test_issuer_profiles import client as client

import app
import data_move


@pytest.mark.parametrize("change", ["moved", "pending"])
@pytest.mark.parametrize("action", ["index", "autosave", "select", "direct", "preview", "designs"])
def test_stale_instance_cannot_resume_or_reselect_previous_archive(client, tmp_path, change, action):
    source = app.DATA_DIR
    target = tmp_path / "other"
    (source / "output" / ".versions" / f"Invoice_{YEAR}-004").mkdir(parents=True)
    app.CONFIG_FILE.write_text(json.dumps({"data_dir": str(source)}))
    assert app._open_configured_archive()
    accept_existing_archive(client)
    assert number_on_page(client) == f"{YEAR}-011"
    seller = app.SELLER_FILE.read_bytes()

    # Model the other process's disk changes without rebinding this process.
    # Empty history directories keep the original output and editor scope alive.
    if change == "moved":
        shutil.copytree(source, target)
        (source / "seller.json").unlink()
        selected = target
        config = {"data_dir": str(target)}
    else:
        selected = source
        pending = {"source": str(target), "fingerprint": data_move.Inventory.scan(source).fingerprint()}
        config = {"data_dir": str(source), "pending_move": pending}
    app.CONFIG_FILE.write_text(json.dumps(config))
    saved = app.CONFIG_FILE.read_bytes()
    assert app.issuer_scope() == client.environ_base["HTTP_X_DATA_SCOPE"]

    if action == "index":
        response = client.get("/")
        assert response.status_code == 503 and 'id="invoice-form"' not in response.text
    elif action == "preview":
        assert client.post("/preview-html", data={"data_scope": app.issuer_scope()}).status_code == 503
    elif action == "designs":
        assert client.get("/designs").status_code == 503
    elif action == "autosave":
        response = client.post("/customers/autosave", data={"buyer_name": "Example Studio"})
        assert response.status_code == 503
    elif action == "select":
        response = client.post("/data-dir", data={"data_dir": str(source)}, headers={"X-Requested-With": "fetch"})
        assert response.status_code == 503 and not response.json["ok"]
    else:
        assert not app.set_data_dir(str(source))[0]

    assert app.CONFIG_FILE.read_bytes() == saved
    assert (selected / "seller.json").read_bytes() == seller
    assert not any((path / "customers.json").exists() for path in (source, target))
    assert app._open_configured_archive()
    if change == "moved":
        assert app.DATA_DIR == target
        assert number_on_page(app.app.test_client()) == f"{YEAR}-011"
    else:
        assert client.get("/").status_code == 503


def test_stale_reconnect_cannot_confirm_another_move_to_the_same_folder(client, tmp_path):
    target = app.DATA_DIR
    pending = {"source": str(tmp_path / "first"), "fingerprint": data_move.Inventory.scan(target).fingerprint()}
    config = {"data_dir": str(target), "pending_move": pending}
    app.CONFIG_FILE.write_text(json.dumps(config))
    assert app._open_configured_archive()

    # The folder and its contents still match, but the open confirmation
    # belongs to an earlier move from another source.
    pending["source"] = str(tmp_path / "second")
    app.CONFIG_FILE.write_text(json.dumps(config))
    saved = app.CONFIG_FILE.read_bytes()
    assert client.post("/data-dir/reconnect", data={"data_dir": str(target)}).status_code == 503
    assert app.CONFIG_FILE.read_bytes() == saved

    assert app._open_configured_archive()
    assert client.post("/data-dir/reconnect", data={"data_dir": str(target)}).status_code == 303
    assert "pending_move" not in json.loads(app.CONFIG_FILE.read_bytes())


@pytest.mark.parametrize("participant", ["source", "target"])
def test_reconnect_checks_incomplete_move_despite_different_path_case(client, tmp_path, monkeypatch, participant):
    source = app.DATA_DIR
    target = shutil.copytree(source, tmp_path / "target")
    pending = {"source": str(source), "fingerprint": data_move.Inventory.scan(target).fingerprint()}
    app.CONFIG_FILE.write_text(json.dumps({"data_dir": str(target), "pending_move": pending}))
    saved = app.CONFIG_FILE.read_bytes()
    incomplete = source if participant == "source" else target
    seller = incomplete / "seller.json"
    original = seller.read_bytes()
    seller.unlink()
    assert app._open_configured_archive()

    alias = incomplete.with_name(incomplete.name.upper())
    if not alias.exists():
        # On Linux model APFS: both names reach the same directory, but
        # resolve() preserves the spelling chosen in the folder picker.
        alias.symlink_to(incomplete, target_is_directory=True)
        resolve = Path.resolve

        def preserve_spelling(path, strict=False):
            return alias if path == alias else resolve(path, strict=strict)

        monkeypatch.setattr(Path, "resolve", preserve_spelling)
    assert alias.samefile(incomplete)
    for path in (incomplete, alias):
        response = client.post("/data-dir/reconnect", data={"data_dir": str(path)})
        assert response.status_code == 503
        assert app.CONFIG_FILE.read_bytes() == saved
        assert not seller.exists()

    seller.write_bytes(original)
    assert client.post("/data-dir/reconnect", data={"data_dir": str(incomplete)}).status_code == 303
    assert app._open_configured_archive()
    accept_existing_archive(client)
    assert number_on_page(app.app.test_client()) == f"{YEAR}-011"


def test_unusable_process_lock_blocks_editor_without_redirect_loop(client, tmp_path):
    lock = app.DATA_DIR / ".erechnung.lock"
    lock.symlink_to(tmp_path / "offline")
    response = client.get("/")
    assert response.status_code == 503
    assert 'id="invoice-form"' not in response.text
    assert not (tmp_path / "offline").exists()
    lock.unlink()
    assert number_on_page(client) == f"{YEAR}-011"


def test_selection_changes_while_customer_write_waits_for_lock(client, tmp_path, monkeypatch):
    from contextlib import contextmanager

    source = app.DATA_DIR
    target = tmp_path / "moved"
    app.CONFIG_FILE.write_text(json.dumps({"data_dir": str(source)}))
    assert app._open_configured_archive()
    accept_existing_archive(client)
    other_settings = json.dumps({"data_dir": str(target)})
    request_lock = app.data_lock

    @contextmanager
    def after_other_instance(directory):
        # The request saw the current folder before waiting. A second instance
        # has persisted a new selection by the time the lock becomes available.
        app.CONFIG_FILE.write_text(other_settings)
        with request_lock(directory):
            yield

    monkeypatch.setattr(app, "data_lock", after_other_instance)
    assert client.post("/customers/autosave", data={"buyer_name": "Other Studio"}).status_code == 503
    assert not (source / "customers.json").exists()
    assert app.CONFIG_FILE.read_text() == other_settings
