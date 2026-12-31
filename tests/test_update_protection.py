"""Restart the real request guards with isolated, fictional app and archive folders."""
import json
from zipfile import ZipFile

import pytest
from helpers import accept_existing_archive, configure_test_store, confirmed_post, editor_client
from lxml import html
from test_issuer_profiles import SELLER, YEAR, number_on_page, revision

import app
import invoice_archive
import upgrade_snapshot
from archive_guard import INSTALLATION, MARKER


@pytest.fixture
def local(tmp_path, monkeypatch):
    folder = configure_test_store(monkeypatch, tmp_path / "local")
    monkeypatch.setattr(app, "_config_state", app.data_directory.ConfigState())
    monkeypatch.setattr(app, "_archive_initialized", True)
    monkeypatch.setattr(app, "APP_VERSION", "1.7.0")
    return folder


def restart():
    app._config_state = app.data_directory.ConfigState()
    assert app._open_configured_archive()
    return app.app.test_client()


def backups(local):
    return set((local / upgrade_snapshot.BACKUP_DIR).glob("*.zip"))


def existing(folder, name=SELLER["name"]):
    (folder / "output").mkdir(parents=True, exist_ok=True)
    app._write_json(folder / "seller.json", dict(SELLER, name=name))
    return folder


def review_form(client):
    response = client.get("/")
    assert response.status_code == 200 and 'id="invoice-number"' not in response.text
    return html.fromstring(response.data).get_element_by_id("confirm-existing-archive").getparent()


def assert_blocked(client, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("A blocked request reached the editor or invoice recovery")

    with monkeypatch.context() as blocked:
        blocked.setattr(app.archive_recovery, "recover_archive", unexpected)
        for name in ("recover_interrupted_deletion", "load_seller", "issuer_profiles"):
            blocked.setattr(app, name, unexpected)
        assert client.get("/").status_code == 503
        assert client.post("/customers/autosave", data={"buyer_name": "Blocked"}).status_code == 503
        assert client.post("/generate").status_code == 503


def test_new_install_tracks_first_save_without_backup(local, monkeypatch):
    (local / "output").rmdir()
    assert 'id="onboard-modal"' in restart().get("/").text
    client = editor_client()
    fields = dict(name=SELLER["name"], issuer="default", seller_revision=revision(client))
    assert confirmed_post(client, "/settings/autosave", data=fields).status_code == 204
    assert "seller.json" in json.loads((local / INSTALLATION).read_bytes())["required"]
    assert number_on_page(restart()) == f"{YEAR}-001"
    assert app.load_seller()["name"] == SELLER["name"]
    assert not backups(local)
    (local / "seller.json").rename(local / "offline.json")
    assert_blocked(restart(), monkeypatch)
    assert not (local / "seller.json").exists()


@pytest.mark.parametrize("arrived", ["seller", "exports"])
def test_fresh_start_cannot_silently_adopt_data_arriving_before_first_request(local, arrived):
    (local / "output").rmdir()
    client = restart()
    if arrived == "seller":
        existing(local)
        accept_existing_archive(client)
        assert number_on_page(client) == f"{YEAR}-011"
    else:
        (local / "exports").mkdir()
        (local / "exports" / "history.csv").write_bytes(b"example")
        form = review_form(client)
        assert client.post(form.action, data=dict(form.form_values(), confirm="yes")).status_code == 303
    assert len(backups(local)) == 1


def test_previous_empty_output_requires_explicit_checkbox(local):
    client = restart()
    form = review_form(client)
    fields = dict(form.form_values())
    assert "confirm" not in fields
    assert client.post(form.action, data=fields).status_code == 503
    assert not (local / INSTALLATION).exists() and not backups(local)
    assert client.post(form.action, data=dict(fields, confirm="yes")).status_code == 303
    assert 'id="invoice-number"' in client.get("/").text
    assert len(backups(local)) == 1


@pytest.mark.parametrize("external", [False, True])
def test_legacy_profile_needs_current_approval_before_editor_or_writes(local, external):
    source = existing(local.parent / "shared" if external else local)
    if external:
        app._write_json(app.CONFIG_FILE, {"data_dir": str(source)})
    client = restart()
    form = review_form(client)
    assert SELLER["name"] in form.getparent().text_content()
    assert SELLER["last_invoice_number"] in form.getparent().text_content()
    existing(source, "Changed while reviewing")
    assert client.post(form.action, data=dict(form.form_values())).status_code == 503
    assert client.post("/customers/autosave", data={"buyer_name": "Blocked"}).status_code == 503
    assert not (source / "customers.json").exists()
    assert not (source / "output" / MARKER).exists()
    assert not (local / INSTALLATION).exists() and not backups(local)
    accept_existing_archive(client)
    assert number_on_page(client) == f"{YEAR}-011"
    assert "Changed while reviewing" in client.get("/").text
    assert len(backups(local)) == 1


def test_profile_changed_during_backup_requires_new_approval(local, monkeypatch):
    existing(local)
    client = restart()
    form = review_form(client)
    snapshot = upgrade_snapshot.create_snapshot

    def sync_before_copy(*args, **kwargs):
        existing(local, "New profile")
        return snapshot(*args, **kwargs)

    monkeypatch.setattr(upgrade_snapshot, "create_snapshot", sync_before_copy)
    assert client.post(form.action, data=dict(form.form_values())).status_code == 503
    assert not (local / INSTALLATION).exists() and not (local / "output" / MARKER).exists()
    assert "New profile" in review_form(client).getparent().text_content()


def test_same_path_with_new_pending_move_cannot_be_enrolled(local):
    existing(local)
    app._write_json(app.CONFIG_FILE, {"data_dir": ""})
    client = restart()
    app._write_json(app.CONFIG_FILE, {"data_dir": "", "pending_move": {"source": str(local.parent / "other")}})
    assert client.get("/").status_code == 503
    assert not (local / INSTALLATION).exists() and not (local / "output" / MARKER).exists()
    assert not backups(local)


def test_verified_backup_precedes_first_write_and_runs_once_per_version(local, monkeypatch):
    existing(local)
    app._write_json(app.CONFIG_FILE, {"data_dir": ""})
    seller = (local / "seller.json").read_bytes()
    restart()
    client = editor_client()
    assert client.post("/customers/autosave", data={"buyer_name": "First customer"}).status_code == 200
    assert (local / "customers.json").is_file()
    first, = backups(local)
    identity = (local / "output" / MARKER).read_text()
    assert upgrade_snapshot.verify_snapshot(first)["archive_id"] == identity
    with ZipFile(first) as archive:
        assert archive.read("data/seller.json") == seller
        assert "data/customers.json" not in archive.namelist()
        assert "data/output/" + MARKER not in archive.namelist()
    assert number_on_page(restart()) == f"{YEAR}-011"
    assert backups(local) == {first}

    monkeypatch.setattr(app, "APP_VERSION", "1.7.1")
    assert number_on_page(restart()) == f"{YEAR}-011"
    second, = backups(local) - {first}
    with ZipFile(second) as archive:
        assert archive.read("data/customers.json") == (local / "customers.json").read_bytes()
        assert archive.read("data/output/" + MARKER).decode() == identity
    assert number_on_page(restart()) == f"{YEAR}-011"
    assert backups(local) == {first, second}


def test_backup_failure_blocks_all_access_and_retries_without_advancing_version(local, monkeypatch):
    existing(local)
    accept_existing_archive(restart())
    state = (local / INSTALLATION).read_bytes()
    previous = backups(local)
    monkeypatch.setattr(app, "APP_VERSION", "1.7.1")
    client = restart()

    def fail(*args, **kwargs):
        raise upgrade_snapshot.SnapshotError("private backup detail")

    with monkeypatch.context() as broken:
        broken.setattr(upgrade_snapshot, "create_snapshot", fail)
        assert_blocked(client, monkeypatch)
        assert "private backup detail" not in client.get("/").text
        assert (local / INSTALLATION).read_bytes() == state
        assert backups(local) == previous
    assert number_on_page(client) == f"{YEAR}-011"
    assert len(backups(local) - previous) == 1


def test_missing_config_cannot_activate_stale_local_or_unrelated_archive(local, monkeypatch):
    original = existing(local.parent / "original")
    foreign = existing(local.parent / "foreign", "Different seller")
    existing(local, "Old local profile")
    app._write_json(app.CONFIG_FILE, {"data_dir": str(original)})
    accept_existing_archive(restart())
    app.CONFIG_FILE.unlink()
    client = restart()
    assert_blocked(client, monkeypatch)
    assert client.post("/data-dir/reconnect", data={"data_dir": str(foreign)}).status_code == 503
    assert not app.CONFIG_FILE.exists()
    assert not (foreign / "output" / MARKER).exists()
    assert client.post("/data-dir/reconnect", data={"data_dir": str(original)}).status_code == 303
    assert number_on_page(restart()) == f"{YEAR}-011"
    assert app.DATA_DIR == original
    assert len(backups(local)) == 1


@pytest.mark.parametrize("lost", ["marker", "foreign", "seller.json", "customers.json", "profile"])
def test_swapped_or_incomplete_archive_blocks_even_an_open_tab(local, monkeypatch, lost):
    existing(local)
    app._write_json(local / "customers.json", [])
    profile = existing(local / "issuers" / ("b" * 32), "Secondary")
    client = restart()
    accept_existing_archive(client)
    assert number_on_page(client) == f"{YEAR}-011"
    marker = local / "output" / MARKER
    if lost == "foreign":
        marker.write_text("a" * 32)
    elif lost == "marker":
        marker.unlink()
    elif lost == "profile":
        profile.rename(local.parent / "offline")
    else:
        (local / lost).unlink()
    state = (local / INSTALLATION).read_bytes()
    assert_blocked(client, monkeypatch)
    assert_blocked(restart(), monkeypatch)
    assert (local / INSTALLATION).read_bytes() == state
    assert len(backups(local)) == 1


@pytest.mark.parametrize("registered", [False, True])
@pytest.mark.parametrize("finder", [False, True])
def test_first_start_explicitly_opens_existing_archive_without_merging(local, registered, finder):
    shared = existing(local.parent / "shared")
    marker = shared / "output" / MARKER
    if registered:
        marker.write_text("c" * 32)
    seller = (shared / "seller.json").read_bytes()
    (local / "output").rmdir()
    client = restart()
    page = html.fromstring(client.get("/").data)
    form = page.get_element_by_id("onboard-dir-input").xpath("ancestor::form")[0]
    fields = dict(form.form_values(), data_dir=str(shared))
    assert fields["origin"] == "onboarding"
    if finder:
        (local / "output" / ".DS_Store").write_bytes(b"local view")
        (shared / "output" / ".DS_Store").write_bytes(b"other view")
    assert client.post(form.action, data=fields).status_code == 302
    assert app.DATA_DIR == shared
    assert number_on_page(restart()) == f"{YEAR}-011"
    assert (shared / "seller.json").read_bytes() == seller
    assert not (local / "seller.json").exists()
    assert not (local / "output" / MARKER).exists()
    assert marker.read_text() == json.loads((local / INSTALLATION).read_bytes())["id"]
    if registered:
        assert marker.read_text() == "c" * 32
    backup, = backups(local)
    assert not backups(shared)
    if finder:
        assert (local / "output" / ".DS_Store").read_bytes() == b"local view"
        assert (shared / "output" / ".DS_Store").read_bytes() == b"other view"
    with ZipFile(backup) as archive:
        assert archive.read("data/seller.json") == seller
    assert app.set_data_dir("") == (True, "data_dir_ok")
    assert app.DATA_DIR == local
    assert number_on_page(restart()) == f"{YEAR}-011"


def test_first_start_cannot_initialize_missing_output_in_a_used_folder(local):
    (local / "output").rmdir()
    shared = existing(local.parent / "partial")
    (shared / "output").rmdir()
    client = restart()
    page = html.fromstring(client.get("/").data)
    form = page.get_element_by_id("onboard-dir-input").xpath("ancestor::form")[0]
    client.post(form.action, data=dict(form.form_values(), data_dir=str(shared)))
    assert not (shared / "output").exists()
    assert app.DATA_DIR == local


def test_initial_backup_failure_leaves_interrupted_deletion_for_retry(local, monkeypatch):
    existing(local)
    app._write_json(app.CONFIG_FILE, {"data_dir": ""})
    document = local / "output" / "Rechnung_001.pdf"
    contents = b"fictional invoice"
    document.write_bytes(contents)

    class ProcessStopped(BaseException):
        """Simulate an interruption without running the ordinary rollback."""

    def stop(*args, **kwargs):
        raise ProcessStopped

    with monkeypatch.context() as interrupted:
        interrupted.setattr(invoice_archive, "_finish_journal", stop)
        with pytest.raises(ProcessStopped):
            invoice_archive.delete_archive_bundle(document, {document.name: invoice_archive.digest(contents)})
    pending = document.parent / ".archive-pending"
    assert not document.exists() and pending.is_dir()

    def fail(*args, **kwargs):
        raise upgrade_snapshot.SnapshotError

    client = restart()
    with monkeypatch.context() as unavailable:
        unavailable.setattr(upgrade_snapshot, "create_snapshot", fail)
        assert_blocked(client, monkeypatch)
        assert not document.exists() and pending.is_dir()
        assert not (local / INSTALLATION).exists()
        assert not (document.parent / MARKER).exists()
        assert not backups(local)

    assert client.get("/").status_code == 200
    assert document.read_bytes() == contents and not pending.exists()
    saved, = backups(local)
    with ZipFile(saved) as archive:
        assert archive.read("data/output/.archive-pending/previous/" + document.name) == contents
        assert "data/output/" + document.name not in archive.namelist()


def test_previously_retired_default_still_shows_surviving_profile(local):
    existing(local)
    app._write_json(local / "seller.json", dict(SELLER, _deleted=True))
    app._write_json(local / "issuer_preferences.json", {"default_issuer": "default"})
    existing(local / "issuers" / ("b" * 32), "Active profile")
    client = restart()
    assert "Active profile" in review_form(client).getparent().text_content()
    accept_existing_archive(client)
    assert "Active profile" in client.get("/").text


def test_preferred_profile_absent_during_sync_is_not_a_retirement(local, monkeypatch):
    existing(local)
    app._write_json(local / "issuer_preferences.json", {"default_issuer": "b" * 32})
    assert_blocked(restart(), monkeypatch)
    assert not backups(local)
