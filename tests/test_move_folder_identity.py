"""An editor may follow a move only to the same, fully verified archive."""

import shutil
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from helpers import accept_existing_archive, export_invoice
from test_archive_integrity import adjustment
from test_editor_data_scope import _invoice_form
from test_invoice_revisions import SOURCE, begin, files, save
from test_issuer_profiles import FORM, SELLER, add_issuer
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app


@pytest.mark.parametrize("change", ["other_session", "original", "correction", "reconnect"])
def test_stale_approval_does_not_authorize_a_move(client, tmp_path, fast_generation, change):
    assert export_invoice(client, data=FORM).status_code == 200
    edit = begin(client)
    ticket = parse_qs(urlparse(edit).query)["revision_ticket"][0]
    fields = {"revision_ticket": ticket, "data_scope": app.issuer_scope()}
    if change == "other_session":
        client = app.app.test_client()
    elif change == "reconnect":
        # A different mount can contain identical copies of every file.
        other = shutil.copytree(app.DATA_DIR, tmp_path / "other")
        app.DATA_DIR.rename(tmp_path / "offline")
        assert client.post("/data-dir/reconnect", data={"data_dir": str(other)}).status_code == 303
        # Even with a current panel and header the old approval belongs to the old root.
        client.environ_base["HTTP_X_DATA_SCOPE"] = fields["data_scope"] = app.issuer_scope()
    else:
        if change == "correction":
            fields = adjustment(client, "384") | {"data_scope": app.issuer_scope()}
        assert save(client, begin(client), description="Replaced original").status_code == 200

    before = files(app.DATA_DIR)
    target = tmp_path / "new"
    response = client.post("/data-dir", data=dict(fields, data_dir=str(target)), headers={"X-Requested-With": "fetch"})
    assert response.status_code == 409 and not response.json["ok"]
    assert {"issuer_scope", "revision_ticket", "correction_revision"}.isdisjoint(response.json)
    assert not target.exists() and files(app.DATA_DIR) == before


def test_replaced_target_during_reference_refresh_returns_no_approval(client, tmp_path, fast_generation, monkeypatch):
    assert export_invoice(client, data=FORM).status_code == 200
    edit = begin(client)
    scan = app.archived_invoices

    def replace_output():
        rows = scan()
        offline = tmp_path / "offline"
        app.OUTPUT_DIR.rename(offline)
        shutil.copytree(offline, app.OUTPUT_DIR)
        return rows

    monkeypatch.setattr(app, "archived_invoices", replace_output)
    fields = {"data_dir": str(tmp_path / "new"), "revision_ticket": parse_qs(urlparse(edit).query)["revision_ticket"][0]}
    response = client.post("/data-dir", data=fields, headers={"X-Requested-With": "fetch"})
    assert response.status_code == 409 and not response.json["ok"]
    assert {"ref_invoices", "issuer_scope", "revision_ticket"}.isdisjoint(response.json)
    assert files(app.OUTPUT_DIR) == files(tmp_path / "offline")


def test_repeat_move_preserves_revision_deadline_and_owner(client, tmp_path, monkeypatch, fast_generation):
    assert export_invoice(client, data=FORM).status_code == 200
    tab = app.app.test_client()
    now = int(time.time())
    monkeypatch.setattr(time, "time", lambda: now)
    edit = begin(tab)
    for folder in ("first", "second"):
        now += 3600
        fields = {"data_scope": app.issuer_scope(), "data_dir": str(tmp_path / folder),
                  "revision_ticket": parse_qs(urlparse(edit).query)["revision_ticket"][0]}
        response = tab.post("/data-dir", data=fields, headers={"X-Requested-With": "fetch"})
        assert response.json["ok"]
        edit = response.json["form_url"]
        assert tab.get(edit).status_code == 200
        assert app.app.test_client().get(edit).status_code == 409
    now += 2 * 3600 + 1
    assert tab.get(edit).status_code == 409
    assert (app.OUTPUT_DIR / SOURCE).is_file()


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
    accept_existing_archive(tab)
    assert export_invoice(tab, data={**data, "unit_price": "789"}).status_code == 409
    assert {p.name: p.read_bytes() for p in moved.iterdir() if p.name != app.archive_guard.MARKER} == saved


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
