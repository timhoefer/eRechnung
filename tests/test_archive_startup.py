"""A restart must neither reset a used archive nor finish an old migration."""
import json
import shutil

import pytest
from helpers import configure_test_store, export_invoice
from test_issuer_profiles import FORM, SELLER, YEAR, number_on_page
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app


def test_missing_default_archive_blocks_restart_until_restored(client, tmp_path, monkeypatch):
    monkeypatch.setattr(app, "BASE", app.DATA_DIR)
    app.save_seller(dict(SELLER, last_invoice_number=""))
    first = number_on_page(client)
    assert first == f"{YEAR}-001"
    assert export_invoice(client, data=dict(FORM, number=first)).status_code == 200
    assert export_invoice(client, data=dict(FORM, number="CUSTOM")).status_code == 200
    original = app.OUTPUT_DIR.rename(tmp_path / "offline")
    before = {p.name: p.read_bytes() for p in original.iterdir()}

    assert app._open_configured_archive()
    response = client.get("/")
    assert response.status_code == 503 and "/data-dir/reconnect" in response.text
    assert client.post("/generate", data=dict(FORM, number=first, unit_price="543")).status_code == 503
    assert not app.OUTPUT_DIR.exists()
    assert {p.name: p.read_bytes() for p in original.iterdir()} == before

    original.rename(app.OUTPUT_DIR)
    assert number_on_page(client) == f"{YEAR}-002"
    assert app.load_seller()["last_invoice_number"] == first


@pytest.mark.parametrize("existing", ["seller.json", "customers.json", "issuers", "config.json"])
def test_preexisting_default_without_output_is_not_onboarding(tmp_path, monkeypatch, existing):
    base = configure_test_store(monkeypatch, tmp_path / "default")
    app.OUTPUT_DIR.rmdir()
    if existing == "issuers":
        (base / existing).mkdir()
    else:
        payload = {"seller.json": SELLER, "customers.json": [], "config.json": {"data_dir": ""}}
        app._write_json(base / existing, payload[existing])
    assert app._open_configured_archive()
    assert app.app.test_client().get("/").status_code == 503
    assert not app.OUTPUT_DIR.exists()


def test_new_install_creates_output_only_once(tmp_path, monkeypatch):
    base = configure_test_store(monkeypatch, tmp_path / "default")
    app.OUTPUT_DIR.rmdir()
    (base / "cache").mkdir()  # The Windows runtime creates its font cache first.
    assert app._open_configured_archive()
    assert app.OUTPUT_DIR.is_dir()
    assert 'id="onboard-modal"' in app.app.test_client().get("/").text

    app.OUTPUT_DIR.rmdir()
    assert app._open_configured_archive()
    assert not app.OUTPUT_DIR.exists()


def test_legacy_output_alone_remains_protected_after_first_open(tmp_path, monkeypatch):
    configure_test_store(monkeypatch, tmp_path / "default")
    (app.OUTPUT_DIR / "Rechnung_001.pdf").write_bytes(b"legacy")
    assert app._open_configured_archive()
    app.OUTPUT_DIR.rename(tmp_path / "offline")
    assert app._open_configured_archive()
    assert not app.OUTPUT_DIR.exists()


def test_move_back_to_default_preserves_archive_across_restart(client, fast_generation, tmp_path, monkeypatch):
    original = app.DATA_DIR
    monkeypatch.setattr(app, "BASE", original)
    assert export_invoice(client, data=FORM).status_code == 200
    saved = {p.name: p.read_bytes() for p in app.OUTPUT_DIR.iterdir()}
    custom = tmp_path / "custom"
    assert app.set_data_dir(str(custom)) == (True, "data_dir_ok")
    assert not (original / "output").exists()
    assert app._open_configured_archive() and app.DATA_DIR == custom
    assert app.set_data_dir("") == (True, "data_dir_ok")
    assert app._open_configured_archive() and app.DATA_DIR == original
    assert {p.name: p.read_bytes() for p in app.OUTPUT_DIR.iterdir()} == saved
    assert not (custom / "seller.json").exists()
    assert not (custom / "customers.json").exists()


@pytest.mark.parametrize("kind", ["symlink", "copy"])
def test_startup_never_cleans_original_files(client, fast_generation, tmp_path, monkeypatch, kind):
    original = app.DATA_DIR
    monkeypatch.setattr(app, "BASE", original)
    assert export_invoice(client, data=FORM).status_code == 200
    custom = tmp_path / "custom"
    (custom / "output").mkdir(parents=True)
    paths = [app.SELLER_FILE, app.CUSTOMERS_FILE, *app.OUTPUT_DIR.iterdir()]
    saved = {p: p.read_bytes() for p in paths}
    for path in paths:
        target = custom / path.relative_to(original)
        if kind == "symlink":
            target.symlink_to(path)
        else:
            shutil.copyfile(path, target)
    app.CONFIG_FILE.write_text(json.dumps({"data_dir": str(custom)}), encoding="utf-8")
    assert app._open_configured_archive() and app.DATA_DIR == custom
    for path, data in saved.items():
        assert path.read_bytes() == data
        assert (custom / path.relative_to(original)).read_bytes() == data


def test_move_rejects_a_hard_link_in_place_of_an_independent_copy(client, tmp_path):
    source = app.SELLER_FILE
    custom = tmp_path / "custom"
    custom.mkdir()
    (custom / "seller.json").hardlink_to(source)
    assert app.set_data_dir(str(custom)) == (False, "data_dir_err_write")
    assert source.is_file() and app.DATA_DIR == source.parent
    assert not app.CONFIG_FILE.exists()


@pytest.mark.parametrize("linked", ["customers.json", "output", f"output/Invoice_{YEAR}-011.pdf"])
def test_move_rechecks_links_before_cleanup(client, fast_generation, tmp_path, monkeypatch, linked):
    original = app.DATA_DIR
    assert export_invoice(client, data=FORM).status_code == 200
    saved = {p: p.read_bytes() for p in (app.SELLER_FILE, app.CUSTOMERS_FILE, *app.OUTPUT_DIR.iterdir())}
    activate = app._activate_data_dir

    def replace_with_link(target):
        assert activate(target)
        destination = target / linked
        destination.rename(tmp_path / "separate-copy")
        destination.symlink_to(original / linked, target_is_directory=linked == "output")
        return True

    monkeypatch.setattr(app, "_activate_data_dir", replace_with_link)
    assert app.set_data_dir(str(tmp_path / "custom")) == (True, "data_dir_ok")
    for path, data in saved.items():
        assert path.read_bytes() == data
