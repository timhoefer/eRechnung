"""An editor may follow a move only to the same, fully verified archive."""

import shutil
from pathlib import Path

import pytest
from helpers import export_invoice
from test_editor_data_scope import _invoice_form
from test_issuer_profiles import FORM, SELLER, add_issuer
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app


@pytest.mark.parametrize("secondary", [False, True])
@pytest.mark.parametrize("when", ["before_scan", "cleanup", "before_reply"])
def test_swapped_output_cannot_renew_draft_for_duplicate_invoice(
        client, fast_generation, tmp_path, monkeypatch, secondary, when):
    source = app.DATA_DIR
    issuer, profile = add_issuer(client) if secondary else ("default", source)
    app._write_json(profile / "seller.json", SELLER)
    tab = app.app.test_client()
    url, draft = _invoice_form(tab, issuer)
    data = dict(FORM, issuer=issuer)
    assert export_invoice(client, data=data).status_code == 200

    target = tmp_path / "target"
    original = profile / "output"
    saved = {p.name: p.read_bytes() for p in original.iterdir()}
    moved = target / original.relative_to(source)
    offline = tmp_path / "offline"

    def swap(directory):
        directory.rename(offline)
        directory.mkdir()

    if when == "before_scan":
        move = app._set_data_dir

        def before_scan(path):
            swap(original)
            return move(path)

        monkeypatch.setattr(app, "_set_data_dir", before_scan)
    elif when == "cleanup":
        unlink = Path.unlink

        def during_cleanup(path, *args, **kwargs):
            result = unlink(path, *args, **kwargs)
            if path == source / "seller.json":
                swap(moved)
            return result

        monkeypatch.setattr(Path, "unlink", during_cleanup)
    else:
        relocate = app.validation_status.relocate_unsaved

        def before_reply(old, new):
            relocate(old, new)
            swap(moved)

        monkeypatch.setattr(app.validation_status, "relocate_unsaved", before_reply)

    fields = {k: draft[k] for k in ("data_scope", "output_scope") if k in draft}
    response = tab.post("/data-dir", query_string={"issuer": issuer},
                        data={**fields, "data_dir": str(target)}, headers={"X-Requested-With": "fetch"})
    assert not response.json["ok"]
    assert {"issuer_scope", "output_scope"}.isdisjoint(response.json)
    assert {p.name: p.read_bytes() for p in offline.iterdir()} == saved
    retry = tab.post(url, data={**draft, **FORM, "unit_price": "789"})
    if when == "before_scan":
        assert response.status_code == retry.status_code == 409
        assert app.DATA_DIR == source and not list(original.iterdir())
        return

    assert response.status_code == retry.status_code == 503
    assert app.DATA_DIR == target and not list(moved.iterdir())
    # No automatic fallback to the partially removed source, even on restart.
    assert app._open_configured_archive()
    assert tab.get("/").status_code == 503
    for incomplete in (source, target):
        assert tab.post("/data-dir/reconnect", data={"data_dir": str(incomplete)}).status_code == 503
    moved.rmdir()
    offline.rename(moved)
    assert tab.post("/data-dir/reconnect", data={"data_dir": str(target)}).status_code == 303
    assert app._open_configured_archive() and tab.get("/").status_code == 200
    assert export_invoice(tab, data={**data, "unit_price": "789"}).status_code == 409
    assert {p.name: p.read_bytes() for p in moved.iterdir()} == saved


@pytest.mark.parametrize("failure", ["begin", "complete"])
def test_failed_move_marker_write_does_not_open_an_unchecked_folder(
        client, fast_generation, tmp_path, monkeypatch, failure):
    source = app.DATA_DIR
    target = tmp_path / "new"
    assert export_invoice(client, data=FORM).status_code == 200
    save = app._save_app_config

    def fail(config):
        if ("pending_move" in config) == (failure == "begin"):
            return False
        return save(config)

    with monkeypatch.context() as phase:
        phase.setattr(app, "_save_app_config", fail)
        assert not app.set_data_dir(str(target))[0]
    if failure == "begin":
        assert app.DATA_DIR == source and app.SELLER_FILE.exists() and list(app.OUTPUT_DIR.glob("*.pdf"))
        return
    assert app._open_configured_archive() and client.get("/").status_code == 503
    assert client.post("/data-dir/reconnect", data={"data_dir": str(target)}).status_code == 303
    assert "pending_move" not in app._load_app_config()
    assert client.get("/").status_code == 200


def test_missing_destination_file_blocks_restart_but_accepts_explicit_backup(
        client, fast_generation, tmp_path, monkeypatch):
    assert export_invoice(client, data=FORM).status_code == 200
    target = tmp_path / "new"
    backup = shutil.copytree(app.DATA_DIR, tmp_path / "backup")
    relocate = app.validation_status.relocate_unsaved

    def remove_one_invoice(old, new):
        relocate(old, new)
        next((new / "output").glob("*.pdf")).unlink()

    monkeypatch.setattr(app.validation_status, "relocate_unsaved", remove_one_invoice)
    assert app.set_data_dir(str(target)) == (False, "data_dir_move_incomplete")
    assert app._open_configured_archive()
    assert client.get("/").status_code == 503
    assert client.post("/data-dir/reconnect", data={"data_dir": str(target)}).status_code == 503
    assert client.post("/data-dir/reconnect", data={"data_dir": str(backup)}).status_code == 303
    assert app._open_configured_archive() and app.DATA_DIR == backup
    assert client.get("/").status_code == 200
