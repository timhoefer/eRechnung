"""A data move must not join an active invoice to another invoice's versions."""

import shutil
from pathlib import Path

import pytest
from helpers import accept_existing_archive, editor_client, export_invoice
from test_invoice_revisions import SOURCE, begin, files, save
from test_issuer_profiles import FORM, SELLER, add_issuer, number_on_page
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app
import data_move
import invoice_revisions


@pytest.mark.parametrize("language", ["en", "de"])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("owner", ["matching", "unrelated", "revised_elsewhere"])
def test_move_between_active_invoice_and_history(client, fast_generation, tmp_path, language, reverse, owner):
    original = app.DATA_DIR
    output = app.OUTPUT_DIR
    target = tmp_path / "sync"
    other = target / "output"
    other.mkdir(parents=True)
    alpha = dict(FORM, buyer_name="Alpha", language=language)
    assert export_invoice(client, data=alpha).status_code == 200
    (document,) = output.glob("*.pdf")
    assert save(client, begin(client, source=document.name), buyer_name="Alpha",
                language=language, unit_price="700").status_code == 200
    (output / ".versions").rename(other / ".versions")
    active = dict(alpha, unit_price="700")
    if owner != "matching":
        output.rename(tmp_path / "offline")
        output.mkdir()
        active = dict(FORM, buyer_name="Beta", unit_price="801")
        client = editor_client()
        assert export_invoice(client, data=active).status_code == 200
        if owner == "revised_elsewhere":
            assert save(client, begin(client), buyer_name="Beta", unit_price="900").status_code == 200
            active["unit_price"] = "900"
    assert export_invoice(client, data=active).status_code == 200
    if reverse:
        other.rename(tmp_path / "swap")
        output.rename(other)
        (tmp_path / "swap").rename(output)
    before = files(output), files(other)
    if owner == "matching":
        assert app.set_data_dir(str(target)) == (True, "data_dir_ok")
        assert files(other) == before[0] | before[1]
        assert len(invoice_revisions.versions(other, document.name)) == 1
        assert export_invoice(editor_client(), data=active).status_code == 200
    else:
        assert app.set_data_dir(str(target)) == (False, "issuer_move_conflict")
        assert (files(output), files(other)) == before
        assert app.DATA_DIR == original and not app.CONFIG_FILE.exists()
        assert not (target / "seller.json").exists()
        if not reverse:
            assert export_invoice(editor_client(), data=active).status_code == 200


@pytest.mark.parametrize("prefix", ["Invoice_", "Rechnung_"])
def test_move_rechecks_empty_history_arriving_during_copy(client, fast_generation, tmp_path, monkeypatch, prefix):
    assert export_invoice(client, data=FORM).status_code == 200
    original = app.OUTPUT_DIR
    before = files(original)
    target = tmp_path / "sync"
    copy = data_move.copy_new_file

    def sync_after_copy(src, dst, checksum):
        copy(src, dst, checksum)
        if src == original / SOURCE:
            (dst.parent / ".versions" / (prefix + FORM["number"])).mkdir(parents=True)

    with monkeypatch.context() as patch:
        patch.setattr(data_move, "copy_new_file", sync_after_copy)
        assert app.set_data_dir(str(target)) == (False, "issuer_move_conflict")
    # The first copy left identical files at the destination. A second
    # attempt must still reject the unrelated history.
    assert app.set_data_dir(str(target)) == (False, "issuer_move_conflict")
    assert app.OUTPUT_DIR == original and files(original) == before
    assert export_invoice(editor_client(), data=FORM).status_code == 200


@pytest.mark.parametrize("damage", ["active", "backup", "incomplete"])
def test_secondary_issuer_must_verify_history_before_move(client, fast_generation, tmp_path, damage):
    issuer, profile = add_issuer(client)
    app._write_json(profile / "seller.json", SELLER)
    assert export_invoice(client, data=dict(FORM, issuer=issuer)).status_code == 200
    assert save(client, begin(client, issuer=issuer), description="Revised").status_code == 200
    output = profile / "output"
    target = tmp_path / "sync"
    other = target / profile.relative_to(app.DATA_DIR) / "output"
    other.mkdir(parents=True)
    (output / ".versions").rename(other / ".versions")
    (backup,) = other.rglob(SOURCE)
    if damage == "incomplete":
        backup.rename(tmp_path / "offline.pdf")
    else:
        (backup if damage == "backup" else output / SOURCE).write_bytes(b"Unrelated document")
    before = files(output), files(other)
    assert app.set_data_dir(str(target)) == (False, "issuer_move_conflict")
    assert (files(output), files(other)) == before
    assert not (target / "seller.json").exists()


@pytest.mark.parametrize("foreign", [False, True])
def test_move_checks_older_records_across_both_histories(client, fast_generation, tmp_path, foreign):
    output = app.OUTPUT_DIR
    target = tmp_path / "sync"
    other = target / "output"
    other.mkdir(parents=True)
    if foreign:
        assert export_invoice(client, data=dict(FORM, buyer_name="Alpha")).status_code == 200
        assert save(client, begin(client), buyer_name="Alpha", description="Revised").status_code == 200
        offline = output.rename(tmp_path / "offline")
        (offline / ".versions").rename(other / ".versions")
        output.mkdir()
        client = editor_client()

    assert export_invoice(client, data=FORM).status_code == 200
    assert save(client, begin(client), description="Second").status_code == 200
    (first,) = invoice_revisions.versions(output, SOURCE)
    assert save(client, begin(client), description="Third").status_code == 200
    if foreign:
        # Even the immediate predecessor is present in both places. The extra
        # branch is unrelated and must not be added to this invoice.
        shutil.copytree(output / ".versions", other / ".versions", dirs_exist_ok=True)
        before = files(output), files(other)
        assert app.set_data_dir(str(target)) == (False, "issuer_move_conflict")
        assert (files(output), files(other)) == before
        assert not (target / "seller.json").exists()
    else:
        # The newer backup itself proves which older version it replaced.
        earlier = output / ".versions" / Path(SOURCE).stem / first["id"]
        destination = other / earlier.relative_to(output)
        destination.parent.mkdir(parents=True)
        earlier.rename(destination)
        before = files(output) | files(other)
        assert app.set_data_dir(str(target)) == (True, "data_dir_ok")
        assert files(other) == before
        assert len(invoice_revisions.versions(other, SOURCE)) == 2
        assert export_invoice(editor_client(), data=dict(FORM, description="Third")).status_code == 200


@pytest.mark.parametrize("part", [SOURCE, Path(SOURCE).with_suffix(".json").name, "version.json", "all"])
def test_move_reunites_one_split_backup(client, fast_generation, tmp_path, part):
    output = app.OUTPUT_DIR
    assert export_invoice(client, data=FORM).status_code == 200
    assert save(client, begin(client), description="Second").status_code == 200
    before = files(output)
    backup, = (output / ".versions" / Path(SOURCE).stem).iterdir()
    target = tmp_path / "sync"
    other = target / "output" / backup.relative_to(output)
    other.mkdir(parents=True)
    for path in list(backup.iterdir()):
        if part == "all" or path.name == part:
            path.rename(other / path.name)
    assert app.set_data_dir(str(target)) == (True, "data_dir_ok")
    assert files(app.OUTPUT_DIR) == before
    assert export_invoice(editor_client(), data=dict(FORM, description="Second")).status_code == 200


@pytest.mark.parametrize("arrival", ["before", "during", "matching"])
def test_move_checks_empty_version_directories(client, fast_generation, monkeypatch, tmp_path, arrival):
    output = app.OUTPUT_DIR
    assert export_invoice(client, data=FORM).status_code == 200
    assert save(client, begin(client), description="Second").status_code == 200
    before = files(output)
    backup, = (output / ".versions" / Path(SOURCE).stem).iterdir()
    target = tmp_path / "sync"
    other = target / "output" / backup.relative_to(output)
    copy = data_move.copy_new_file

    def sync_after_copy(src, dst, checksum):
        copy(src, dst, checksum)
        if src == output / SOURCE:
            other.with_name("a" * 32).mkdir(parents=True)

    if arrival == "during":
        monkeypatch.setattr(data_move, "copy_new_file", sync_after_copy)
    else:
        (other if arrival == "matching" else other.with_name("a" * 32)).mkdir(parents=True)
    assert app.set_data_dir(str(target))[0] == (arrival == "matching")
    if arrival != "matching":
        assert app.OUTPUT_DIR == output and files(output) == before
        assert app.set_data_dir(str(target)) == (False, "issuer_move_conflict")
    assert export_invoice(editor_client(), data=dict(FORM, description="Second")).status_code == 200


def test_move_keeps_unrelated_orphan_histories_separate(client, fast_generation, tmp_path):
    output = app.OUTPUT_DIR
    target = tmp_path / "sync"
    other = target / "output"
    other.mkdir(parents=True)
    for buyer in ("Alpha", "Beta"):
        assert export_invoice(client, data=dict(FORM, buyer_name=buyer)).status_code == 200
        assert save(client, begin(client), buyer_name=buyer, description="Second").status_code == 200
        offline = tmp_path / buyer
        offline.mkdir()
        for path in output.iterdir():
            if path.is_file():
                path.rename(offline / path.name)
        if buyer == "Alpha":
            (output / ".versions").rename(other / ".versions")
            client = editor_client()
    before = files(output), files(other)
    assert app.set_data_dir(str(target)) == (False, "issuer_move_conflict")
    assert (files(output), files(other)) == before


@pytest.mark.parametrize("interrupted", [False, True])
def test_move_preserves_empty_history_reservation(client, fast_generation, tmp_path, monkeypatch, interrupted):
    history = Path("output") / ".versions" / Path(SOURCE).stem
    (app.DATA_DIR / history).mkdir(parents=True)
    number = number_on_page(client)
    assert number != FORM["number"] and export_invoice(client, data=FORM).status_code == 409
    target = tmp_path / "sync"
    if interrupted:
        relocate = app.validation_status.relocate_unsaved

        def remove_reservation(old, new):
            relocate(old, new)
            (new / history).rmdir()

        monkeypatch.setattr(app.validation_status, "relocate_unsaved", remove_reservation)
        assert app.set_data_dir(str(target)) == (False, "data_dir_move_incomplete")
        assert app._open_configured_archive()
        assert client.post("/data-dir/reconnect", data={"data_dir": str(target)}).status_code == 503
        (target / history).mkdir()
        assert client.post("/data-dir/reconnect", data={"data_dir": str(target)}).status_code == 303
    else:
        assert app.set_data_dir(str(target)) == (True, "data_dir_ok")
    assert app.DATA_DIR == target and (target / history).is_dir()
    client = editor_client()
    if interrupted:
        accept_existing_archive(client)
    assert number_on_page(client) == number and export_invoice(client, data=FORM).status_code == 409
