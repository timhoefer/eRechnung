"""Storage recovery must preserve a complete issuer archive, even on non-linking volumes."""
import errno
import json
import os
import shutil
from pathlib import Path

import pytest
from helpers import editor_client, export_invoice
from test_invoice_revisions import SOURCE, begin, save
from test_issuer_profiles import FORM, SELLER, add_issuer
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app as m
import invoice_archive
import invoice_revisions


@pytest.mark.parametrize("additional", [False, True])
def test_known_duplicate_number_rejected_before_copy(client, fast_generation, tmp_path, additional):
    original = m.DATA_DIR
    issuer, profile = add_issuer(client) if additional else ("default", original)
    if additional:
        m._write_json(profile / "seller.json", SELLER)
    assert export_invoice(client, data=dict(FORM, issuer=issuer)).status_code == 200
    target = tmp_path / "existing"
    out = target / profile.relative_to(original) / "output"
    out.mkdir(parents=True)
    (out / "Other.json").write_text(json.dumps({"invoice": {"number": FORM["number"]}}))
    (out / "Other.pdf").write_bytes(b"legacy")

    def contents():
        return {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file() and p.name != ".erechnung.lock"}

    before = contents()
    assert m.set_data_dir(str(target)) == (False, "issuer_move_conflict")
    assert m.DATA_DIR == original
    assert contents() == before


@pytest.mark.parametrize("with_metadata", [False, True])
def test_open_existing_archive_without_adding_a_number_owner(client, fast_generation, with_metadata):
    assert export_invoice(client, data=FORM).status_code == 200
    m.BASE.mkdir(exist_ok=True)
    output = m.BASE / "output"
    m.OUTPUT_DIR.rename(output)
    m.OUTPUT_DIR.mkdir()
    m.SELLER_FILE.rename(m.BASE / "seller.json")
    m.CUSTOMERS_FILE.rename(m.BASE / "customers.json")
    pdf = output / SOURCE
    legacy = pdf.with_name(pdf.stem + " (2).pdf")
    shutil.copyfile(pdf, legacy)
    if with_metadata:
        shutil.copyfile(pdf.with_suffix(".json"), legacy.with_suffix(".json"))
    expected = {p: p.read_bytes() for p in output.iterdir() if p.is_file()}
    assert not list(m.OUTPUT_DIR.iterdir()) and not m.SELLER_FILE.exists()
    client = editor_client()  # The fixture has just replaced output with a fresh directory.
    result = client.post("/data-dir", data={"data_dir": str(m.BASE), "origin": "onboarding"},
                         headers={"X-Requested-With": "fetch"}).json
    assert result["ok"] and m.DATA_DIR == m.BASE
    assert {p: p.read_bytes() for p in output.iterdir() if p.is_file()} == expected


@pytest.mark.parametrize("with_metadata", [False, True])
def test_move_preserves_legacy_copies_from_source(client, fast_generation, with_metadata):
    assert export_invoice(client, data=FORM).status_code == 200
    pdf = m.OUTPUT_DIR / SOURCE
    legacy = pdf.with_name(pdf.stem + " (2).pdf")
    shutil.copyfile(pdf, legacy)
    if with_metadata:
        shutil.copyfile(pdf.with_suffix(".json"), legacy.with_suffix(".json"))
    expected = {p.name: p.read_bytes() for p in m.OUTPUT_DIR.iterdir() if p.is_file()}
    assert not (m.BASE / "output").exists()
    assert m.set_data_dir("") == (True, "data_dir_ok")
    assert m.DATA_DIR == m.BASE
    assert all((m.OUTPUT_DIR / name).read_bytes() == raw for name, raw in expected.items())


@pytest.mark.parametrize("sidecar", [None, "{", "{}"])
def test_move_rejects_legacy_copy_in_target_even_with_bad_metadata(client, fast_generation, sidecar):
    assert export_invoice(client, data=FORM).status_code == 200
    pdf = m.OUTPUT_DIR / SOURCE
    old = m.DATA_DIR
    out = m.BASE / "output"
    out.mkdir(parents=True)
    copy = out / (pdf.stem + " (2).pdf")
    shutil.copyfile(pdf, copy)
    if sidecar is not None:
        copy.with_suffix(".json").write_text(sidecar)
    result = client.post("/data-dir", data={"data_dir": ""}, headers={"X-Requested-With": "fetch"})
    assert not result.json["ok"]
    if sidecar is not None:
        assert copy.with_suffix(".json").name in result.json["message"]
    assert m.DATA_DIR == old and not m.CONFIG_FILE.exists()
    assert not (out / pdf.name).exists() and pdf.read_bytes() == copy.read_bytes()


def test_move_rechecks_existing_target_metadata_after_copy(client, fast_generation, monkeypatch):
    assert export_invoice(client, data=FORM).status_code == 200
    old = m.DATA_DIR
    out = m.BASE / "output"
    out.mkdir(parents=True)
    extra = out / "Other.json"
    m._write_json(extra, {"invoice": {"number": "Other"}})
    copy = m.copy_new_file

    def copy_and_sync(src, dest, checksum):
        copy(src, dest, checksum)
        if src.name == SOURCE:
            m._write_json(extra, {"invoice": {"number": FORM["number"]}})

    monkeypatch.setattr(m, "copy_new_file", copy_and_sync)
    assert m.set_data_dir("") == (False, "issuer_move_conflict")
    assert m.DATA_DIR == old and (m.OUTPUT_DIR / SOURCE).exists()


def test_move_rejects_changed_owners_of_existing_target_duplicate(client, monkeypatch):
    old = m.DATA_DIR
    out = m.BASE / "output"
    out.mkdir(parents=True)
    first, second, third = (out / name for name in ("First.json", "Second.json", "Third.json"))
    for path in (first, second):
        m._write_json(path, {"invoice": {"number": "A"}})
    m._write_json(third, {"invoice": {"number": "B"}})
    copy = m.copy_new_file

    def copy_and_sync(src, dest, checksum):
        copy(src, dest, checksum)
        if src == m.SELLER_FILE:
            # The number of owners did not change, but a new document now shares A.
            m._write_json(second, {"invoice": {"number": "B"}})
            m._write_json(third, {"invoice": {"number": "A"}})

    monkeypatch.setattr(m, "copy_new_file", copy_and_sync)
    assert m.set_data_dir("") == (False, "issuer_move_conflict")
    assert m.DATA_DIR == old and m.SELLER_FILE.exists()
    assert json.loads(third.read_text())["invoice"]["number"] == "A"


def test_move_allows_completing_identical_partial_invoice(client, fast_generation, tmp_path):
    assert export_invoice(client, data=FORM).status_code == 200
    target = tmp_path / "partial"
    out = target / "output"
    out.mkdir(parents=True)
    shutil.copyfile(m.OUTPUT_DIR / SOURCE, out / SOURCE)
    assert m.set_data_dir(str(target)) == (True, "data_dir_ok")
    assert (out / SOURCE).is_file() and (out / SOURCE).with_suffix(".json").is_file()


@pytest.mark.parametrize("separate", [(".xml",), (".pdf", ".json"), (".json",)])
@pytest.mark.parametrize("changed", [False, True])
def test_move_checks_split_xrechnung_against_receipt(client, fast_generation, separate, changed):
    issuer, profile = add_issuer(client)
    m._write_json(profile / "seller.json", SELLER)
    assert export_invoice(client, data=dict(FORM, issuer=issuer, profile="xrechnung")).status_code == 200
    old = m.DATA_DIR
    out = m.BASE / profile.relative_to(old) / "output"
    out.mkdir(parents=True)
    for suffix in separate:
        part = (profile / "output" / SOURCE).with_suffix(suffix)
        part.rename(out / part.name)
    if changed:
        xml = ((out if ".xml" in separate else profile / "output") / SOURCE).with_suffix(".xml")
        xml.write_bytes(b"<unrelated/>")
        before = {p: p.read_bytes() for p in out.iterdir()}
        assert m.set_data_dir("") == (False, "issuer_move_conflict")
        assert m.DATA_DIR == old and {p: p.read_bytes() for p in out.iterdir()} == before
    else:
        assert m.set_data_dir("") == (True, "data_dir_ok")
        assert all((out / SOURCE).with_suffix(s).is_file() for s in (".pdf", ".json", ".xml"))


def test_disconnected_volume_blocks_writes_and_allows_reconnect(client, tmp_path):
    old = m.DATA_DIR
    m.CONFIG_FILE.write_text(json.dumps({"data_dir": str(old), "keep": True}), encoding="utf-8")
    new = old.rename(tmp_path / "restored")
    assert m._resolve_data_dir() == old
    response = client.get("/")
    assert response.status_code == 503
    assert str(old) in response.text and 'id="invoice-form"' not in response.text
    for route in ["/settings/autosave", "/generate", "/data-dir"]:
        result = client.post(route, json={})
        assert result.status_code == 503 and not result.json["ok"]
    assert client.post("/data-dir/reconnect", data={"data_dir": str(old)}).status_code == 503
    assert not old.exists() and not m.BASE.exists()
    assert client.post("/data-dir/reconnect", data={"data_dir": str(new)}).status_code == 303
    assert not old.exists() and m.DATA_DIR == new
    assert m._load_app_config() == {"data_dir": str(new), "keep": True}
    assert (new / "seller.json").is_file() and client.get("/").status_code == 200
    # A stale reconnect form cannot switch away from a healthy archive.
    client.post("/data-dir/reconnect", data={"data_dir": str(old)})
    assert m.DATA_DIR == new


def test_reconnecting_the_drive_restores_access_without_a_configuration_change(client, tmp_path):
    original = m.DATA_DIR
    offline = original.rename(tmp_path / "offline")
    client.set_cookie("lang", "en")
    assert "The selected data folder is unavailable" in client.get("/").text
    offline.rename(original)
    assert client.get("/").status_code == 200
    assert not m.CONFIG_FILE.exists()


@pytest.mark.parametrize("operation", ["move", "reconnect"])
@pytest.mark.parametrize("name", ["customers.json", "issuer_preferences.json", m.invoice_design.FILE_NAME])
def test_linked_shared_files_block_target_even_when_absent_from_source(client, tmp_path, operation, name):
    old = m.DATA_DIR
    assert not (old / name).exists()
    target = tmp_path / "target"
    (target / "output").mkdir(parents=True)
    external = tmp_path / "external.json"
    original = b'[{"name":"External example"}]'
    external.write_bytes(original)
    (target / name).symlink_to(external)
    if operation == "move":
        assert m.set_data_dir(str(target)) == (False, "data_dir_err_write")
        assert (old / "seller.json").is_file() and not (target / "seller.json").exists()
    else:
        old.rename(tmp_path / "offline")
        response = client.post("/data-dir/reconnect", data={"data_dir": str(target)})
        assert response.status_code == 503
    assert m.DATA_DIR == old and not m.CONFIG_FILE.exists()
    assert (target / name).is_symlink() and external.read_bytes() == original


def test_relative_data_path_is_persisted_absolutely(client, tmp_path, monkeypatch):
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    monkeypatch.chdir(first)
    assert m.set_data_dir("archive") == (True, "data_dir_ok")
    monkeypatch.chdir(second)
    assert m._resolve_data_dir() == m.DATA_DIR == (first / "archive").resolve()
    assert not (second / "archive").exists()


def test_legacy_relative_setting_needs_explicit_reconnection(client, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    m.CONFIG_FILE.write_text(json.dumps({"data_dir": "data"}), encoding="utf-8")
    monkeypatch.setattr(m, "DATA_DIR", m._resolve_data_dir())
    # Even though a matching directory exists here, it may not be the same
    # one the app previously used in a different working directory.
    assert client.get("/").status_code == 503
    assert client.post("/data-dir/reconnect", data={"data_dir": "data"}).status_code == 503
    assert client.post("/data-dir/reconnect", data={"data_dir": str(tmp_path / "data")}).status_code == 303
    assert client.get("/").status_code == 200 and m._resolve_data_dir().is_absolute()


def test_unreadable_history_prevents_move_and_cleanup(client, fast_generation, tmp_path, monkeypatch):
    assert export_invoice(client, data=FORM).status_code == 200
    assert save(client, begin(client), description="Revised").status_code == 200
    old = m.OUTPUT_DIR
    history = old / ".versions" / Path(SOURCE).stem
    real_scan = os.scandir

    def inaccessible(path):
        if str(path) == str(history):
            raise PermissionError(errno.EACCES, "Temporarily offline", str(path))
        return real_scan(path)

    with monkeypatch.context() as patch:
        patch.setattr(os, "scandir", inaccessible)
        assert m.set_data_dir(str(tmp_path / "target")) == (False, "data_dir_err_write")
        assert any(c["type"] == "unavailable" and c["a"]["path"] == str(history) for c in m.data_conflicts())
    assert m.OUTPUT_DIR == old and m.SELLER_FILE.exists() and not m.CONFIG_FILE.exists()
    assert len(invoice_revisions.versions(old, SOURCE)) == 1


def test_unsafe_history_is_isolated_during_settings_scan_only(client, tmp_path):
    _, profile = add_issuer(client)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "example (conflicted copy).pdf").touch()
    linked = profile / "output" / ".versions"
    linked.symlink_to(outside, target_is_directory=True)
    response = client.get("/settings/panel?issuer=default")
    assert response.status_code == 200 and str(linked) in response.text
    assert "example (conflicted copy)" not in response.text
    assert m.set_data_dir(str(tmp_path / "target")) == (False, "data_dir_err_write")


@pytest.mark.parametrize("event", ["disk_full", "corrupt_copy", "new_version", "concurrent_target"])
def test_failed_copy_does_not_switch_or_overwrite(client, fast_generation, tmp_path, monkeypatch, event):
    assert export_invoice(client, data=FORM).status_code == 200
    old = m.DATA_DIR
    target = tmp_path / "target"
    original = (m.OUTPUT_DIR / SOURCE).read_bytes()
    destination = target / "output" / SOURCE
    copy = shutil.copy2

    def interrupted(src, dst):
        if src.suffix == ".pdf":
            if event == "disk_full":
                dst.write_bytes(original[:10])
                raise OSError(errno.ENOSPC, "Disk full")
            if event == "corrupt_copy":
                return dst.write_bytes(b"corrupted")
            if event == "new_version":
                history = m.OUTPUT_DIR / ".versions" / src.stem
                history.mkdir(parents=True)
                (history / "version.json").write_bytes(b"{}")
            if event == "concurrent_target":
                destination.write_bytes(b"another writer")
        return copy(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(shutil, "copy2", interrupted)
        assert m.set_data_dir(str(target)) == (False, "data_dir_err_write")
    assert m.DATA_DIR == old and not m.CONFIG_FILE.exists()
    assert (m.OUTPUT_DIR / SOURCE).read_bytes() == original
    assert not list(target.rglob(".erechnung-copy-*"))
    if event == "concurrent_target":
        assert destination.read_bytes() == b"another writer"
        return
    if event != "new_version":
        assert not destination.exists()
    assert m.set_data_dir(str(target)) == (True, "data_dir_ok")
    assert destination.read_bytes() == original


@pytest.mark.parametrize("interrupted", [False, True])
def test_export_and_recovery_without_hardlinks(client, fast_generation, tmp_path, monkeypatch, interrupted):
    def no_links(src, dst):
        raise OSError(errno.ENOTSUP, "No hardlinks")

    def io_error(src, dst):
        raise OSError(errno.EIO, "Temporary I/O failure")

    if interrupted:
        monkeypatch.setattr(invoice_archive.os, "link", io_error)
        assert export_invoice(client, data=FORM).status_code == 409
        assert (m.OUTPUT_DIR / ".archive-pending").is_dir()
    monkeypatch.setattr(invoice_archive.os, "link", no_links)
    assert export_invoice(client, data=FORM).status_code == 200
    assert not (m.OUTPUT_DIR / ".archive-pending").exists()
    assert m.set_data_dir(str(tmp_path / "new")) == (True, "data_dir_ok")
    assert (m.OUTPUT_DIR / SOURCE).exists()
    assert m.load_seller()["last_invoice_number"] == FORM["number"]
