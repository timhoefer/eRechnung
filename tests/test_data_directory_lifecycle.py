"""Public folder-change and recovery contracts, including existing config files."""
import hashlib
import json

from helpers import accept_existing_archive, editor_client
from test_issuer_profiles import SELLER, YEAR, number_on_page
from test_issuer_profiles import client as client

import app


def move(client, target):
    response = client.post("/data-dir", data={"data_dir": str(target)}, headers={"X-Requested-With": "fetch"})
    assert response.status_code == 200
    return response.json


def test_reselecting_active_folder_keeps_open_editor_and_unrelated_settings(client):
    root = app.DATA_DIR
    settings = {"data_dir": str(root), "other_setting": {"saved": True}}
    app.CONFIG_FILE.write_text(json.dumps(settings))
    seller = (root / "seller.json").read_bytes()
    result = move(client, f"  {root}  ")
    assert result["ok"]
    assert result["issuer_scope"] == result["output_scope"] == client.environ_base["HTTP_X_DATA_SCOPE"]
    assert json.loads(app.CONFIG_FILE.read_bytes()) == settings
    assert (root / "seller.json").read_bytes() == seller
    assert client.post("/customers/autosave", data={"buyer_name": "Example Studio"}).status_code == 200


def test_destination_only_invoice_reserves_number_in_editor_and_after_restart(client, tmp_path):
    target = tmp_path / "existing"
    (target / "output").mkdir(parents=True)
    number = f"{YEAR}-011"
    previous = target / "output" / f"Invoice_{number}.pdf"
    previous.write_bytes(b"%PDF-legacy")
    assert number_on_page(client) == number
    result = move(client, target)
    assert result["ok"] and number in result["used_numbers"]
    assert previous.read_bytes() == b"%PDF-legacy"
    assert app._open_configured_archive()
    accept_existing_archive(client)
    assert number_on_page(app.app.test_client()) == f"{YEAR}-012"


def test_rejects_destination_that_would_contain_source_under_exports(client, tmp_path):
    target = tmp_path / "parent"
    nested = target / "exports" / "old-data"
    assert move(client, nested)["ok"]
    settings = app.CONFIG_FILE.read_bytes()
    assert not move(editor_client(), target)["ok"]
    assert (nested / "seller.json").is_file()
    assert not (target / "seller.json").exists()
    assert app.CONFIG_FILE.read_bytes() == settings


def test_design_conflict_aborts_before_any_copy_and_allows_retry(client, tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    original = app.DATA_DIR / "invoice_designs.json"
    other = target / original.name
    primary = {"version": 1, "assignments": {"default": "clear-v3"}, "templates": {}}
    secondary = dict(primary, assignments={"default": "editorial-v2"})
    original.write_text(json.dumps(primary))
    other.write_text(json.dumps(secondary))
    assert not move(client, target)["ok"]
    assert not app.CONFIG_FILE.exists() and not (target / "seller.json").exists()
    assert json.loads(original.read_bytes()) == primary
    assert json.loads(other.read_bytes()) == secondary
    other.write_bytes(original.read_bytes())
    assert move(client, target)["ok"]
    assert not original.exists() and json.loads(other.read_bytes()) == primary
    assert client.get("/designs").json["assigned"] == "clear-v3"


def test_pending_work_in_destination_only_issuer_must_not_be_recovered_by_move(client, tmp_path):
    target = tmp_path / "existing"
    profile = target / "issuers" / ("b" * 32)
    pending = profile / "output" / ".archive-pending"
    pending.mkdir(parents=True)
    (profile / "seller.json").write_text(json.dumps(SELLER))
    # An empty journal can be cleaned on an authorized write to its own archive.
    assert not move(client, target)["ok"]
    assert pending.is_dir() and not (target / "seller.json").exists()
    assert not app.CONFIG_FILE.exists()
    pending.rmdir()
    assert move(client, target)["ok"]
    assert (profile / "seller.json").is_file()


def test_interrupted_move_can_reopen_complete_original_but_not_partial_source(client, tmp_path):
    source = app.DATA_DIR
    target = tmp_path / "target"
    (target / "output").mkdir(parents=True)
    # Recreate the persisted format independently of the current move implementation.
    seller = source / "seller.json"
    original = seller.read_bytes()
    inventory = [["seller.json", hashlib.sha256(original).hexdigest()]]
    fingerprint = hashlib.sha256(json.dumps(inventory).encode()).hexdigest()
    pending = {"source": str(source), "fingerprint": fingerprint}
    config = {"data_dir": str(target), "pending_move": pending, "keep": True}
    app.CONFIG_FILE.write_text(json.dumps(config))
    seller.unlink()
    assert app._open_configured_archive()
    assert client.get("/").status_code == 503
    assert client.post("/data-dir/reconnect", data={"data_dir": str(source)}).status_code == 503
    assert json.loads(app.CONFIG_FILE.read_bytes()) == config
    seller.write_bytes(original)
    assert client.post("/data-dir/reconnect", data={"data_dir": str(source)}).status_code == 303
    assert json.loads(app.CONFIG_FILE.read_bytes()) == {"data_dir": str(source), "keep": True}
    assert app._open_configured_archive()
    accept_existing_archive(client)
    assert number_on_page(app.app.test_client()) == f"{YEAR}-011"
