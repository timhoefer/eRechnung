"""Path spellings must identify one stable data folder throughout a move."""
import json
from pathlib import PureWindowsPath

import pytest
from helpers import accept_existing_archive
from test_issuer_profiles import client as client

import app
import data_directory
import data_move


def _link(alias, folder):
    try:
        alias.symlink_to(folder, target_is_directory=True)
    except (NotImplementedError, OSError) as exc:
        pytest.skip(f"Directory symlinks unavailable: {exc}")


def test_target_replaced_by_alias_to_active_folder_before_move(client, tmp_path, monkeypatch):
    source = app.DATA_DIR
    seller = app.SELLER_FILE.read_bytes()
    target = tmp_path.resolve() / "chosen"
    move = app._set_data_dir
    lock = app.data_lock

    # Windows cannot rename a directory containing an open lock file.
    def lock_beside_target(directory, *, blocking=True):
        return lock(tmp_path if directory == target else directory, blocking=blocking)

    def swap_before_scan(path):
        assert path == target
        path.rename(tmp_path / "disconnected")
        _link(path, source)
        return move(path)

    monkeypatch.setattr(app, "data_lock", lock_beside_target)
    monkeypatch.setattr(app, "_set_data_dir", swap_before_scan)
    assert app.set_data_dir(str(target)) == (False, "data_dir_err_write")
    assert target.is_symlink()
    assert app.DATA_DIR == source and not app.CONFIG_FILE.exists()
    assert (source / "seller.json").read_bytes() == seller


def test_windows_case_sensitive_share_cannot_collapse_two_export_names(tmp_path, monkeypatch):
    # A case-sensitive share can return both spellings, even though Windows
    # Path keys compare equal. Identical bytes would hide a dropped entry.
    paths = [PureWindowsPath("exports/REPORT.csv"), PureWindowsPath("exports/report.csv")]
    monkeypatch.setattr(data_move, "_shared_export_files", lambda directory: paths)
    monkeypatch.setattr(data_directory, "file_hash", lambda path: "a" * 64)
    with pytest.raises(OSError, match="Ambiguous archive file names"):
        data_move.Inventory.scan(tmp_path)


@pytest.mark.parametrize("operation", ["move", "reconnect"])
@pytest.mark.parametrize("selection", ["direct", "alias", "padded"])
def test_trailing_space_never_redirects_selection_to_sibling(client, tmp_path, operation, selection):
    source = app.DATA_DIR
    seller = app.SELLER_FILE.read_bytes()
    folder = tmp_path / "invoices "
    trimmed = tmp_path / "invoices"
    try:
        folder.mkdir()
    except OSError as exc:
        pytest.skip(f"Trailing space in directory name unavailable: {exc}")
    if trimmed.exists() or not folder.resolve().name.endswith(" "):
        pytest.skip("Filesystem strips trailing spaces")
    (folder / "output").mkdir()
    # A trimmed configuration would open a different, usable archive.
    (trimmed / "output").mkdir(parents=True)
    previous = trimmed / "output" / "Invoice_001.pdf"
    previous.write_bytes(b"Unrelated draft")
    raw = str(folder)
    if selection == "alias":
        alias = tmp_path / "selected"
        _link(alias, folder)
        if alias.resolve() != folder.resolve():
            pytest.skip("Symlink resolution strips trailing spaces")
        raw = str(alias)
    elif selection == "padded":
        raw = "  " + raw
    if operation == "move":
        response = client.post("/data-dir", data={"data_dir": raw}, headers={"X-Requested-With": "fetch"})
        assert not response.json["ok"]
    else:
        app.OUTPUT_DIR.rename(tmp_path / "offline")
        response = client.post("/data-dir/reconnect", data={"data_dir": raw})
        assert response.status_code == 503
    assert app.DATA_DIR == source and not app.CONFIG_FILE.exists()
    assert (source / "seller.json").read_bytes() == seller
    assert not (folder / "seller.json").exists()
    assert not (trimmed / "seller.json").exists()
    assert previous.read_bytes() == b"Unrelated draft"
    assert not (trimmed / ".erechnung.lock").exists()


def test_saved_folder_name_is_literal_even_when_it_has_spaces(tmp_path):
    folder = str(tmp_path / "old archive ")
    assert str(data_directory.configured_folder(tmp_path, {"data_dir": folder})) == folder


def test_reselect_default_through_alias_keeps_same_binding_and_editor(client, tmp_path, monkeypatch):
    alias = tmp_path / "default-folder"
    _link(alias, app.DATA_DIR)
    # Enroll and back up the physical folder before testing a changed alias.
    monkeypatch.setattr(app, "BASE", app.DATA_DIR)
    assert app._open_configured_archive()
    accept_existing_archive(client)
    monkeypatch.setattr(app, "BASE", alias)
    assert app._open_configured_archive()
    scope = app.issuer_scope()
    for path in ("", str(alias)):
        response = client.post("/data-dir", data={"data_dir": path}, headers={"X-Requested-With": "fetch"})
        assert response.status_code == 200 and response.json["ok"]
        assert response.json["issuer_scope"] == scope
        assert app._resolve_data_dir() == app.DATA_DIR
        assert client.get("/").status_code == 200
    assert app._open_configured_archive()
    assert app.issuer_scope() == scope


def test_moving_back_to_aliased_default_reopens_same_complete_archive(client, tmp_path, monkeypatch):
    folder = tmp_path / "folder"
    folder.mkdir()
    alias = tmp_path / "alias"
    _link(alias, folder)
    monkeypatch.setattr(app, "BASE", alias)
    seller = app.SELLER_FILE.read_bytes()
    response = client.post("/data-dir", data={"data_dir": ""}, headers={"X-Requested-With": "fetch"})
    assert response.status_code == 200 and response.json["ok"]
    assert app._resolve_data_dir() == app.DATA_DIR
    assert "pending_move" not in app._load_app_config()
    assert app._open_configured_archive()
    assert app.SELLER_FILE.read_bytes() == seller
    assert app.issuer_scope() == response.json["issuer_scope"]


@pytest.mark.parametrize("restart", [False, True])
def test_next_move_after_reselecting_linked_default(client, tmp_path, monkeypatch, restart):
    folder = app.DATA_DIR
    alias = tmp_path / "linked-default"
    _link(alias, folder)
    monkeypatch.setattr(app, "BASE", alias)
    monkeypatch.setattr(app, "CONFIG_FILE", alias / "config.json")
    assert app._open_configured_archive()
    seller = app.SELLER_FILE.read_bytes()
    assert app.set_data_dir(str(alias)) == (True, "data_dir_ok")
    assert json.loads(app.CONFIG_FILE.read_bytes())["data_dir"] == ""
    if restart:
        assert app._open_configured_archive()
    target = tmp_path / "next"
    assert app.set_data_dir(str(target)) == (True, "data_dir_ok")
    assert app._open_configured_archive() and app.DATA_DIR == target.resolve()
    assert app.SELLER_FILE.read_bytes() == seller and not (folder / "seller.json").exists()
