"""Archive completeness, interrupted publication and changes during a move."""

import json
import sys
from pathlib import Path

import pytest
from helpers import accept_existing_archive, configure_test_store, confirmed_post, export_invoice
from lxml import html
from pypdf import PdfReader
from test_export_consistency import exported_files
from test_invoice_integration import native_dependencies as native_dependencies
from test_invoice_revisions import SOURCE, begin, save
from test_issuer_profiles import FORM, SELLER, YEAR, add_issuer, revision
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app
import data_directory
import invoice_archive


def test_partial_history_cannot_look_like_empty_journal(client, tmp_path):
    assert export_invoice(client, data=FORM).status_code == 200
    assert save(client, begin(client), unit_price="700").status_code == 200
    pdf = app.OUTPUT_DIR / SOURCE
    for part in (pdf, pdf.with_suffix(".json")):
        part.rename(tmp_path / part.name)
    assert FORM["number"] in invoice_archive.archived_numbers(app.OUTPUT_DIR)
    response = client.get("/export/csv")
    assert response.status_code == 409, response.text


@pytest.mark.parametrize("retired", [False, True])
def test_first_open_respects_destination_preference(tmp_path, monkeypatch, retired):
    monkeypatch.setattr(app, "_config_state", data_directory.ConfigState())
    monkeypatch.setitem(app.app.config, "DESKTOP", True)
    configure_test_store(monkeypatch, tmp_path / "empty")
    app.OUTPUT_DIR.rmdir()  # A pre-existing empty output now requires review.
    assert app._open_configured_archive()
    other = tmp_path / "existing"
    (other / "output").mkdir(parents=True)
    (other / "seller.json").write_text(json.dumps(dict(SELLER, _deleted=retired)))
    chosen = "a" * 32
    target = other / "issuers" / chosen
    (target / "output").mkdir(parents=True)
    (target / "seller.json").write_text(json.dumps(dict(SELLER, name="Second Example")))
    (other / "issuer_preferences.json").write_text(json.dumps({"default_issuer": chosen}))
    web = app.app.test_client()
    (form,) = html.fromstring(web.get("/").data).xpath('//*[@id="onboard-modal"]//form')
    fields = dict(form.form_values(), data_dir=str(other))
    result = web.post(form.action, data=fields, follow_redirects=True)
    assert app.DATA_DIR == other
    for response in (web.get("/"), result):
        assert response.status_code == 200
        assert html.fromstring(response.data).xpath(
            '//*[@id="invoice-form"]/input[@name="issuer"]/@value'
        ) == [chosen]


def test_pdf_page_numbers_preserve_invoice_identifier(client):
    data = dict(FORM, number="RE-A&B")
    for key in ["description", "quantity", "unit", "unit_price"]:
        data[key] = [data[key]] * 25
    assert export_invoice(client, data=data).status_code == 200
    (pdf,) = app.OUTPUT_DIR.glob("*.pdf")
    pages = PdfReader(pdf).pages
    assert len(pages) >= 2
    for page in pages:
        assert "Invoice RE-A&B" in page.extract_text()[-96:]


@pytest.mark.parametrize("legacy", [False, True])
def test_unrelated_view_copy_not_in_xrechnung_zip(client, legacy):
    from io import BytesIO
    from zipfile import ZipFile

    first = dict(FORM, profile="xrechnung")
    second = dict(first, number=f"{YEAR}-012", buyer_name="Different Example", unit_price="777")
    assert export_invoice(client, data=first).status_code == 200
    assert export_invoice(client, data=second).status_code == 200
    pdf = app.OUTPUT_DIR / SOURCE
    if legacy:
        sidecar = pdf.with_suffix(".json")
        record = json.loads(sidecar.read_bytes())
        record.pop("_archive")
        sidecar.write_text(json.dumps(record))
    (other,) = [file for file in app.OUTPUT_DIR.glob("*.pdf") if file != pdf]
    pdf.write_bytes(other.read_bytes())
    response = client.get("/download-zip/" + SOURCE)
    if legacy:
        assert response.status_code == 200
        with ZipFile(BytesIO(response.data)) as archive:
            xml = pdf.with_suffix(".xml")
            assert archive.namelist() == [xml.name]
            assert archive.read(xml.name) == xml.read_bytes()
        panel = html.fromstring(client.get("/validate").data)
        (row,) = panel.xpath("//tr[contains(@data-view-url, $name)]", name=xml.name)
        assert row.attrib["data-preview-type"] == "xml"
        view = client.get(row.attrib["data-view-url"])
        assert view.status_code == 200 and b"Example Client" in view.data
        assert b"Different Example" not in view.data
        assert client.get(row.attrib["data-preview-url"]).status_code == 200
    else:
        assert response.status_code == 409


@pytest.mark.parametrize("stage", ["counter", "closing"])
def test_xml_goes_offline_during_publication(client, monkeypatch, tmp_path, stage):
    original = invoice_archive._remember_number

    def sync_during_publish(*args, **kwargs):
        (xml,) = app.OUTPUT_DIR.glob("*.xml")
        xml.rename(tmp_path / xml.name)
        return original(*args, **kwargs)

    rename = Path.rename

    def sync_during_close(path, target):
        if path == app.OUTPUT_DIR / ".archive-pending":
            xml = (app.OUTPUT_DIR / SOURCE).with_suffix(".xml")
            rename(xml, tmp_path / xml.name)
        return rename(path, target)

    fields = dict(FORM, profile="xrechnung")
    with monkeypatch.context() as patch:
        if stage == "counter":
            patch.setattr(invoice_archive, "_remember_number", sync_during_publish)
        else:
            patch.setattr(Path, "rename", sync_during_close)
        first = export_invoice(client, data=fields)
    xml = (app.OUTPUT_DIR / SOURCE).with_suffix(".xml")
    assert first.status_code == 409
    backup = app.OUTPUT_DIR / ".archive-pending" / xml.name
    assert backup.read_bytes() == (tmp_path / xml.name).read_bytes()
    assert export_invoice(client, data=fields).status_code == 200
    assert xml.read_bytes() == (tmp_path / xml.name).read_bytes()
    assert not backup.parent.exists()


def test_first_open_of_partially_synced_archive(tmp_path, monkeypatch):
    monkeypatch.setitem(app.app.config, "DESKTOP", True)
    monkeypatch.setattr(app, "_config_state", data_directory.ConfigState())
    existing = configure_test_store(monkeypatch, tmp_path / "existing")
    assert app._open_configured_archive()
    app._write_json(app.SELLER_FILE, SELLER)
    web = app.app.test_client()
    accept_existing_archive(web)
    fields = dict(FORM, number="INV-CUSTOM", buyer_name="First customer")
    assert export_invoice(web, data=fields).status_code == 200
    offline = (existing / "output").rename(tmp_path / "offline")
    assert web.get("/").status_code == 503
    configure_test_store(monkeypatch, tmp_path / "fresh_desktop")
    app.OUTPUT_DIR.rmdir()
    monkeypatch.setattr(app, "_config_state", data_directory.ConfigState())
    assert app._open_configured_archive()
    new = app.app.test_client()
    (form,) = html.fromstring(new.get("/").data).xpath('//*[@id="onboard-modal"]//form')
    selection = dict(form.form_values(), data_dir=str(existing))
    opened = new.post(form.action, data=selection, follow_redirects=True)
    assert app.DATA_DIR != existing
    assert (offline / "Invoice_INV-CUSTOM.json").is_file()
    assert opened.status_code == 200
    assert not (existing / "output").exists()


def test_interrupted_move_finder(tmp_path, monkeypatch, fast_generation):
    root = configure_test_store(monkeypatch, tmp_path / "source")
    app._write_json(app.SELLER_FILE, SELLER)
    assert app._open_configured_archive()
    client = app.app.test_client()
    accept_existing_archive(client)
    assert export_invoice(client, data=FORM).status_code == 200
    files = {f.name: f.read_bytes() for f in app.OUTPUT_DIR.iterdir() if f.is_file()}
    target = tmp_path / "destination"

    class SimulateAppCrash(Exception):
        pass

    with monkeypatch.context() as m:

        def stop(*a, **k):
            raise SimulateAppCrash()

        m.setattr(app.validation_status, "relocate_unsaved", stop)
        with pytest.raises(SimulateAppCrash):
            app.set_data_dir(str(target))
    assert not (root / "output").exists()
    assert app._load_app_config()["pending_move"]
    monkeypatch.setattr(app, "_config_state", data_directory.ConfigState())
    assert app._open_configured_archive()
    assert app.DATA_DIR == target
    assert client.get("/").status_code == 503
    assert {f.name: f.read_bytes() for f in app.OUTPUT_DIR.iterdir() if f.is_file()} == files
    finder = app.OUTPUT_DIR / ".DS_Store"
    finder.write_bytes(b"synthetic-Finder-view-settings")
    response1 = client.post("/data-dir/reconnect", data={"data_dir": str(target)})

    assert response1.status_code == 303
    assert client.get("/").status_code == 200


def test_oversized_number(client):
    data = {"invoice": {"number": str(YEAR) + "-" + "9" * 5000}}
    (app.OUTPUT_DIR / "legacy.json").write_text(json.dumps(data))
    (app.OUTPUT_DIR / "legacy.pdf").write_bytes(b"synthetic")
    r = client.get("/")
    assert r.status_code == 200
    assert not html.fromstring(r.data).xpath('//input[@name="number"]/@value')[0]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX flock")
def test_unlock(client, monkeypatch):
    import fcntl
    from concurrent.futures import ThreadPoolExecutor

    original = fcntl.flock

    def fail_unlock(f, op):
        if op == fcntl.LOCK_UN:
            raise OSError("Volume offline")
        return original(f, op)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(fcntl, "flock", fail_unlock)
            client.get("/")
    except OSError as exc:
        assert "Volume offline" in str(exc)
    with ThreadPoolExecutor(max_workers=1) as pool:

        def other():
            grabbed = app.DATA_LOCK.acquire(timeout=0.1)
            if grabbed:
                app.DATA_LOCK.release()
            return grabbed

        success = pool.submit(other).result()
        assert success


@pytest.mark.parametrize("secondary", [False, True])
def test_swapped_seller(client, monkeypatch, tmp_path, secondary):
    # Windows cannot rename a directory containing an open lock file.
    request_lock = app.data_lock
    monkeypatch.setattr(app, "data_lock", lambda directory: request_lock(tmp_path))
    original = app.save_seller
    identity, root = add_issuer(client) if secondary else ("default", app.DATA_DIR)
    swapped = tmp_path / "other"
    (swapped / "output").mkdir(parents=True)
    (swapped / "seller.json").write_text(
        json.dumps(dict(SELLER, name="Other Issuer", last_invoice_number=str(YEAR) + "-095"))
    )

    def redirect(data):
        root.rename(tmp_path / "offline")
        swapped.rename(root)
        original(data)

    monkeypatch.setattr(app, "save_seller", redirect)
    expected = revision(client, identity)
    r = confirmed_post(
        client,
        "/settings/autosave",
        data={"issuer": identity, "seller_revision": expected, "city": "Essen"},
    )
    result = json.loads((root / "seller.json").read_bytes())
    assert r.status_code == 409
    assert result == dict(SELLER, name="Other Issuer", last_invoice_number=str(YEAR) + "-095")


def test_synced_copy_preserving_mtime(client, tmp_path, monkeypatch):
    import os

    import data_move

    real = data_move._verify_pair
    old = app.DATA_DIR
    old_file = old / "seller.json"
    initial = old_file.read_bytes()
    target = tmp_path / "target"
    other = target / "seller.json"

    def behind(src, dst):
        result = real(src, dst)
        if app.DATA_DIR == target:
            original = other.stat()
            changed = initial.replace(b"Berlin", b"Sydney")
            other.write_bytes(changed)
            os.utime(other, ns=(original.st_atime_ns, original.st_mtime_ns))
            assert changed != initial and len(changed) == len(initial)

        return result

    monkeypatch.setattr(data_move, "_verify_pair", behind)
    assert not app.set_data_dir(str(target))[0]
    assert old_file.read_bytes() == initial


def test_sidecar_only_number_is_reserved_in_editor(client):
    (app.OUTPUT_DIR / f"Invoice_{YEAR}-011.json").write_text(
        json.dumps({"invoice": {"number": FORM["number"]}})
    )
    page = html.fromstring(client.get("/").data)
    assert page.xpath('//input[@name="number"]/@value') == [f"{YEAR}-012"]


@pytest.mark.parametrize("bad_date", ["", "2026-02-31"])
def test_pdf_preview_rejects_bad_issue_dates(client, bad_date):
    assert client.post("/preview", data=dict(FORM, issue_date=bad_date)).status_code == 422


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_prepayment_reference_preserved_in_xml(client, profile):
    fields = dict(FORM, profile=profile, prepaid="10", prepaid_ref="Receipt A & B")
    assert export_invoice(client, data=fields).status_code == 200
    text, xml = exported_files(profile)
    assert "Receipt A & B" in text
    assert "Prepayment reference: Receipt A & B" in xml.xpath(
        "//*[local-name()='IncludedNote']/*[local-name()='Content']/text()"
    )
    assert not xml.xpath("//*[local-name()='InvoiceReferencedDocument']")


def test_foreign_seller_lists_german_destination(client):
    app._write_json(app.SELLER_FILE, dict(SELLER, country="AT"))
    page = html.fromstring(client.post("/preview-html", data=FORM).data)
    assert "Germany" in page.text_content()


def test_stable_release_after_release_candidate():
    assert app._version_gt("1.7.0", "1.7.0-rc.2")
    assert app._version_gt("1.7.0-rc.10", "1.7.0-rc.2")
    assert not app._version_gt("1.7.0-rc.2", "1.7.0")
    assert not app._version_gt("invalid", "1.7.0")
    assert not app._version_gt("2." + "0" * 5000, "1.7.0")


def test_conflicting_sync_before_journal_close_preserves_both_copies(
    client, fast_generation, monkeypatch
):
    from test_archive_action_revisions import replacement

    replace = replacement(client)
    original = invoice_archive._remember_number

    def sync(*args, **kwargs):
        original(*args, **kwargs)
        replace()

    monkeypatch.setattr(invoice_archive, "_remember_number", sync)
    response = export_invoice(client, data=dict(FORM, buyer_name="Alpha"))
    assert response.status_code == 409
    active = (app.OUTPUT_DIR / SOURCE).with_suffix(".json")
    pending = app.OUTPUT_DIR / ".archive-pending" / active.name
    assert json.loads(active.read_bytes())["buyer"]["name"] == "Beta"
    assert json.loads(pending.read_bytes())["buyer"]["name"] == "Alpha"


@pytest.mark.parametrize("year", [YEAR - 1, YEAR])
def test_oversized_saved_counter_does_not_block_manual_publication(client, year):
    malformed = f"{year}-" + "9" * 5000
    app._write_json(app.SELLER_FILE, dict(SELLER, last_invoice_number=malformed))
    assert client.get("/").status_code == 200
    assert export_invoice(client, data=FORM).status_code == 200
    assert not (app.OUTPUT_DIR / ".archive-pending").exists()
    assert app.load_seller()["last_invoice_number"] == (
        malformed if year == YEAR else FORM["number"]
    )


@pytest.mark.parametrize(
    "marker", ["customers.json", "issuer_preferences.json", "issuers", "exports", None]
)
def test_first_open_checks_markers_before_creating_output(tmp_path, monkeypatch, marker):
    monkeypatch.setitem(app.app.config, "DESKTOP", True)
    monkeypatch.setattr(app, "_config_state", data_directory.ConfigState())
    initial = configure_test_store(monkeypatch, tmp_path / "initial")
    app.OUTPUT_DIR.rmdir()
    assert app._open_configured_archive()
    other = tmp_path / "other"
    other.mkdir()
    if marker and marker.endswith(".json"):
        (other / marker).write_text("[]" if marker == "customers.json" else "{}")
    elif marker:
        (other / marker).mkdir()
    web = app.app.test_client()
    (form,) = html.fromstring(web.get("/").data).xpath('//*[@id="onboard-modal"]//form')
    fields = dict(form.form_values(), data_dir=str(other))
    result = web.post(form.action, data=fields, follow_redirects=True)
    assert result.status_code == 200
    assert app.DATA_DIR == (initial if marker else other)
    assert (other / "output").is_dir() == (marker is None)


def test_mixed_case_metadata_can_reserve_an_independent_number(client, monkeypatch):
    from test_issuer_profiles import number_on_page
    from test_legacy_number_identity import distinct_extension

    legacy = app.OUTPUT_DIR / "Invoice_OLD.pdf"
    legacy.write_bytes(b"old")
    upper = legacy.with_suffix(".JSON")
    upper.write_text(json.dumps({"invoice": {"number": FORM["number"]}}))
    distinct_extension(monkeypatch, upper)
    assert FORM["number"] in invoice_archive.archived_numbers(app.OUTPUT_DIR, strict=True)
    assert number_on_page(client) == f"{YEAR}-012"


def test_invalid_xml_in_prepayment_reference_does_not_break_preview(client):
    fields = dict(FORM, prepaid="10", prepaid_ref="First\x08Second")
    assert client.post("/preview", data=fields).status_code == 422
    assert export_invoice(client, data=fields).status_code == 422
    assert not list(app.OUTPUT_DIR.iterdir())
