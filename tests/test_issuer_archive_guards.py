"""A partial sync must not create a second archive or remove revision protection."""
import csv
import io
import json

import pytest
from helpers import confirmed_post, export_invoice
from lxml import html
from test_invoice_revisions import SOURCE, begin, save
from test_issuer_profiles import FORM, SELLER, add_issuer, number_on_page
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app
import invoice_archive
import invoice_journal


def test_missing_profile_output_blocks_reissue_and_move(client, fast_generation, tmp_path):
    other, folder = add_issuer(client)
    app._write_json(folder / "seller.json", SELLER)
    fields = dict(FORM, issuer=other)
    assert export_invoice(client, data=fields).status_code == 200
    (folder / "output").rename(tmp_path / "not-synced")
    original = (tmp_path / "not-synced" / SOURCE).read_bytes()
    assert client.get("/export/csv", query_string={"issuer": other}).status_code == 409
    assert export_invoice(client, data=dict(fields, unit_price="777")).status_code == 409
    assert not app.set_data_dir(str(tmp_path / "new"))[0]
    assert (tmp_path / "not-synced" / SOURCE).read_bytes() == original
    assert not (folder / "output").exists()
    assert (folder / "seller.json").is_file()
    assert number_on_page(client, "default")


def test_no_number_suggestion_while_secondary_archive_is_missing(client, fast_generation, tmp_path):
    other, folder = add_issuer(client)
    app._write_json(folder / "seller.json", dict(SELLER, last_invoice_number=""))
    number = number_on_page(client, other)
    for value in (number, "ORDER-CUSTOM"):
        assert export_invoice(client, data=dict(FORM, issuer=other, number=value)).status_code == 200
    (folder / "output").rename(tmp_path / "offline")
    page = html.fromstring(client.get("/", query_string={"issuer": other}).data)
    assert page.get_element_by_id("invoice-number").value == ""
    assert page.get_element_by_id("issuer-archive-missing").get("role") == "alert"
    assert "disabled" in page.get_element_by_id("generate-btn").attrib
    assert export_invoice(client, data=dict(FORM, issuer=other, number=number, unit_price="777")).status_code == 409
    assert not (folder / "output").exists()
    (tmp_path / "offline").rename(folder / "output")
    assert number_on_page(client, other) not in ("", number)


def test_archive_lost_between_form_check_and_publication(client, fast_generation, monkeypatch, tmp_path):
    other, folder = add_issuer(client)
    app._write_json(folder / "seller.json", SELLER)
    publish = invoice_archive.archive_invoice

    def disconnect(*args, **kwargs):
        (folder / "output").rename(tmp_path / "offline")
        return publish(*args, **kwargs)

    monkeypatch.setattr(invoice_archive, "archive_invoice", disconnect)
    assert export_invoice(client, data=dict(FORM, issuer=other)).status_code == 409
    assert not (folder / "output").exists()


def test_revision_marker_protects_deletion_without_synced_history(client, fast_generation, tmp_path):
    assert export_invoice(client, data=FORM).status_code == 200
    assert save(client, begin(client), description="Revised").status_code == 200
    invoice = app.OUTPUT_DIR / SOURCE
    assert json.loads(invoice.with_suffix(".json").read_bytes())["_archive"]["revision_id"]
    assert confirmed_post(client, "/archive/delete", data={"filename": SOURCE}).status_code == 409
    (invoice.parent / ".versions").rename(tmp_path / "history")
    page = html.fromstring(client.get("/settings/panel").data)
    assert not page.xpath('//button[contains(@class,"js-delete") and @data-filename=$name]', name=SOURCE)
    assert confirmed_post(client, "/archive/delete", data={"filename": SOURCE}).status_code == 409
    assert invoice.exists()


@pytest.mark.parametrize(("lang", "separator", "column"), [("de", ";", "Aussteller"), ("en", ",", "Issuer")])
def test_same_profile_label_distinguishes_issuers_in_shared_csv(client, fast_generation, lang, separator, column):
    assert export_invoice(client, data=FORM).status_code == 200
    other, folder = add_issuer(client)
    app._write_json(folder / "seller.json", dict(
        SELLER, profile_label=SELLER["name"], name="Other Organization GmbH", vat_id="DE987654321"))
    assert export_invoice(client, data=dict(FORM, issuer=other)).status_code == 200
    third, folder = add_issuer(client)
    app._write_json(folder / "seller.json", dict(
        SELLER, profile_label=f"{SELLER['name']} [default]", name="Test GmbH", vat_id="DE987654322"))
    assert export_invoice(client, data=dict(FORM, issuer=third)).status_code == 200
    client.set_cookie("lang", lang)
    response = client.get("/export/csv?issuer=all")
    assert response.status_code == 200
    rows = list(csv.DictReader(io.StringIO(response.data.decode("utf-8-sig")), delimiter=separator))
    assert len(rows) == 3
    assert {row[column] for row in rows} == {
        f"{SELLER['name']} [default]", f"{SELLER['name']} [{other}]", f"{SELLER['name']} [default] [{third}]"
    }


def test_desktop_csv_does_not_recreate_disconnected_archive(client, fast_generation, monkeypatch, tmp_path):
    from types import SimpleNamespace

    other, folder = add_issuer(client)
    app._write_json(folder / "seller.json", SELLER)
    fields = dict(FORM, issuer=other)
    assert export_invoice(client, data=fields).status_code == 200
    verify = invoice_journal.verify_csv_inventory

    def disconnect(*args, **kwargs):
        result = verify(*args, **kwargs)
        if "previous" in kwargs:
            (folder / "output").rename(tmp_path / "offline")
        return result

    with monkeypatch.context() as patch:
        patch.setattr(invoice_journal, "verify_csv_inventory", disconnect)
        patch.setitem(app.app.config, "DESKTOP", True)
        patch.setattr(app, "sys", SimpleNamespace(platform="darwin"))
        patch.setattr(app, "reveal_in_finder", lambda path: True)
        response = client.get("/export/csv", query_string={"issuer": other})

    assert (tmp_path / "offline" / SOURCE).is_file()
    assert response.status_code == 409
    assert export_invoice(client, data=dict(fields, unit_price="777")).status_code == 409
    assert not (folder / "output").exists()
