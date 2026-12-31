"""A restart must neither reset a used archive nor finish an old migration."""
import json
import shutil
from pathlib import Path

import pytest
from helpers import accept_existing_archive, configure_test_store, export_invoice
from test_issuer_profiles import FORM, SELLER, YEAR, add_issuer, number_on_page
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app
import data_move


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
    accept_existing_archive(client)
    assert number_on_page(client) == f"{YEAR}-002"
    assert app.load_seller()["last_invoice_number"] == first


@pytest.mark.parametrize("existing", [".erechnung.lock", "seller.json", "customers.json", "issuers", "config.json"])
def test_preexisting_default_without_output_is_not_onboarding(tmp_path, monkeypatch, existing):
    base = configure_test_store(monkeypatch, tmp_path / "default")
    app.OUTPUT_DIR.rmdir()
    if existing == "issuers":
        (base / existing).mkdir()
    elif existing == ".erechnung.lock":
        (base / existing).touch()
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

    assert (app.OUTPUT_DIR / app.archive_guard.MARKER).is_file()
    app.OUTPUT_DIR.rename(tmp_path / "offline")
    assert app._open_configured_archive()
    assert not app.OUTPUT_DIR.exists()


def test_retry_new_install_after_temporary_output_failure(tmp_path, monkeypatch):
    base = configure_test_store(monkeypatch, tmp_path / "default")
    app.OUTPUT_DIR.rmdir()
    mkdir = Path.mkdir

    def blocked(path, *args, **kwargs):
        if path == app.OUTPUT_DIR:
            raise OSError("Temporary failure")
        return mkdir(path, *args, **kwargs)

    with monkeypatch.context() as first_start:
        first_start.setattr(Path, "mkdir", blocked)
        assert app._open_configured_archive()
        assert app.app.test_client().get("/").status_code == 503
    assert not (base / ".erechnung.lock").exists()
    assert app._open_configured_archive()
    assert app.app.test_client().get("/").status_code == 200
    assert app.OUTPUT_DIR.is_dir()
    app.OUTPUT_DIR.rename(tmp_path / "offline")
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

    def replace_with_link(target, **kwargs):
        assert activate(target, **kwargs)
        destination = target / linked
        destination.rename(tmp_path / "separate-copy")
        destination.symlink_to(original / linked, target_is_directory=linked == "output")
        return True

    monkeypatch.setattr(app, "_activate_data_dir", replace_with_link)
    result = app.set_data_dir(str(tmp_path / "custom"))
    assert result == (False, "data_dir_err_write")
    assert app.DATA_DIR == original
    assert app._open_configured_archive() and app.DATA_DIR == original
    for path, data in saved.items():
        assert path.read_bytes() == data


@pytest.mark.parametrize("additional", [False, True])
@pytest.mark.parametrize("replacement", ["link", "different_directory", "missing"])
def test_move_preserves_source_if_empty_archive_swapped_at_activation(
        client, tmp_path, monkeypatch, additional, replacement):
    original = app.DATA_DIR
    profile = add_issuer(client)[1] if additional else original
    target = tmp_path / "custom"
    saved = {path: path.read_bytes() for path in (app.SELLER_FILE, profile / "seller.json")}
    activate = app._activate_data_dir

    def swap_empty_directory(directory, **kwargs):
        assert activate(directory, **kwargs)
        destination = directory / profile.relative_to(original) / "output"
        destination.rename(tmp_path / "empty-copy")
        if replacement == "link":
            destination.symlink_to(profile / "output", target_is_directory=True)
        elif replacement == "different_directory":
            destination.mkdir()
        return True

    monkeypatch.setattr(app, "_activate_data_dir", swap_empty_directory)
    assert app.set_data_dir(str(target)) == (False, "data_dir_err_write")
    assert app.DATA_DIR == original
    assert app._open_configured_archive() and app.DATA_DIR == original
    assert client.get("/").status_code == 200
    assert (profile / "output").is_dir() and app.OUTPUT_DIR.is_dir()
    for path, data in saved.items():
        assert path.read_bytes() == data


def test_move_lost_invoices(client, fast_generation, tmp_path, monkeypatch):
    assert export_invoice(client, data=FORM).status_code == 200
    original = app.DATA_DIR
    saved = {original / p: (original / p).read_bytes() for p in data_move.Inventory.scan(original).hashes}
    activate = app._activate_data_dir

    def sync(dst, **kwargs):
        assert activate(dst, **kwargs)
        for file in (dst / "output").iterdir():
            if file.suffix in {".pdf", ".json", ".xml"}:
                file.rename(tmp_path / file.name)
        return True

    monkeypatch.setattr(app, "_activate_data_dir", sync)
    assert app.set_data_dir(str(tmp_path / "dest")) == (False, "data_dir_err_write")
    assert app.DATA_DIR == original
    assert all(path.read_bytes() == data for path, data in saved.items())
    assert app._open_configured_archive() and app.DATA_DIR == original
    accept_existing_archive(client)
    receipt = export_invoice(app.app.test_client(), data=dict(FORM, unit_price="777"))
    assert receipt.status_code == 409


@pytest.mark.parametrize("event", ["changed_copy", "changed_existing", "new_file"])
def test_move_rechecks_complete_target_after_activation(client, tmp_path, monkeypatch, event):
    original = app.DATA_DIR
    saved = app.SELLER_FILE.read_bytes()
    target = tmp_path / "custom"
    (target / "output").mkdir(parents=True)
    existing = target / "output" / "existing.csv"
    existing.write_bytes(b"before")
    changed = {"changed_copy": target / "seller.json", "changed_existing": existing,
               "new_file": target / "output" / "new.csv"}[event]
    activate = app._activate_data_dir

    def change_file(directory, **kwargs):
        assert activate(directory, **kwargs)
        changed.write_bytes(b"after")
        return True

    monkeypatch.setattr(app, "_activate_data_dir", change_file)
    assert app.set_data_dir(str(target)) == (False, "data_dir_err_write")
    assert changed.read_bytes() == b"after"
    assert app._open_configured_archive() and app.DATA_DIR == original
    assert app.SELLER_FILE.read_bytes() == saved


@pytest.mark.parametrize("event", ["changed_source", "changed_both", "failed_save", "other_config"])
def test_failed_move_rollback_blocks_writes(client, tmp_path, monkeypatch, event):
    original = app.DATA_DIR
    target = tmp_path / "custom"
    other = tmp_path / "other"
    activate = app._activate_data_dir

    def interrupt(directory, **kwargs):
        assert activate(directory, **kwargs)
        if event != "changed_source":
            (directory / "seller.json").rename(tmp_path / "separate-copy")
        if event in {"changed_source", "changed_both"}:
            (original / "seller.json").write_bytes(b"changed")
        elif event == "failed_save":
            monkeypatch.setattr(app, "_save_app_config", lambda config: False)
        else:
            app._write_json(app.CONFIG_FILE, {"data_dir": str(other)})
        return True

    monkeypatch.setattr(app, "_activate_data_dir", interrupt)
    assert app.set_data_dir(str(target)) == (False, "data_dir_err_save")
    assert app.DATA_DIR == original
    assert app._resolve_data_dir() == (other if event == "other_config" else target)
    assert client.post("/generate", data=FORM).status_code == 503
    assert (original / "seller.json").exists() and (original / "output").is_dir()
    if event in {"changed_source", "changed_both"}:
        assert (original / "seller.json").read_bytes() == b"changed"
