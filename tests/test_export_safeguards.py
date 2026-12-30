"""Regression cases for review, publication, retries and external sync changes."""
import errno
import shutil
from pathlib import Path

import pytest
from helpers import export_invoice
from lxml import html
from test_invoice_revisions import SOURCE
from test_issuer_profiles import FORM, SELLER, YEAR
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app as m
import data_move
import invoice_archive as archive
import invoice_generation


def during_render(monkeypatch, sync):
    render = invoice_generation.build_pdf

    def render_and_sync(markup, xml):
        result = render(markup, xml)
        sync()
        return result

    monkeypatch.setattr(invoice_generation, "build_pdf", render_and_sync)


def test_customer_sync_preserves_unrelated_changes(client, fast_generation, monkeypatch):
    old = {"name": "Old name", "city": "Berlin", "items": [{"description": "Saved"}]}
    m._write_json(m.CUSTOMERS_FILE, [old, {"name": "Removed"}])
    added = {"name": "Added", "city": "Bremen"}
    during_render(monkeypatch, lambda: m._write_json(m.CUSTOMERS_FILE, [added, old]))
    response = export_invoice(client, data=dict(FORM, _customer_identity=old["name"]))
    assert response.status_code == 200
    first, second = m.load_customers()
    assert first == added
    assert second["name"] == FORM["buyer_name"] and second["items"] == old["items"]


@pytest.mark.parametrize("raw", [
    rb'[{"name":"Other customer","city":"\ud800"}]',
    b'[{"name":"Other customer","items":' + b'[' * 5000 + b']' * 5000 + b'}]',
], ids=["unpaired-surrogate", "deeply-nested"])
def test_unwritable_synced_customers_do_not_hide_the_archived_invoice(client, fast_generation, monkeypatch, raw):
    during_render(monkeypatch, lambda: m.CUSTOMERS_FILE.write_bytes(raw))
    response = export_invoice(client, data=FORM)
    assert response.status_code == 200
    page = html.fromstring(response.data)
    assert m.translate("de")["customer_save_after_export_failed"] in page.xpath('//p[@role="alert"]/text()')
    link, = page.xpath('//a[contains(@href, "/download/")]/@href')
    download = client.get(link)
    assert download.status_code == 200 and download.data == (m.OUTPUT_DIR / SOURCE).read_bytes()
    assert m.load_seller()["last_invoice_number"] == FORM["number"]
    assert m.CUSTOMERS_FILE.read_bytes() == raw


@pytest.mark.parametrize("event", ["edit", "delete", "rename_target", "invalid"])
def test_customer_sync_conflict_keeps_committed_invoice(client, fast_generation, monkeypatch, event):
    old = {"name": "Old name", "city": "Berlin"}
    m._write_json(m.CUSTOMERS_FILE, [old])
    changes = {"edit": [dict(old, city="Bremen")], "delete": [],
               "rename_target": [old, {"name": FORM["buyer_name"]}], "invalid": [None]}
    during_render(monkeypatch, lambda: m._write_json(m.CUSTOMERS_FILE, changes[event]))
    response = export_invoice(client, data=dict(FORM, _customer_identity=old["name"]))
    assert response.status_code == 200 and (m.OUTPUT_DIR / SOURCE).is_file()
    page = html.fromstring(response.data)
    assert page.xpath('//p[@role="alert"]')
    assert page.xpath('//a[contains(@href, "/download/")]')
    assert m._read_master(m.CUSTOMERS_FILE, None) == changes[event]
    if event != "invalid":
        link = page.xpath('//p[@role="alert"]/a/@href')[0]
        assert client.get(link).status_code == 200


def test_seller_sync_aborts_before_publication(client, fast_generation, monkeypatch):
    changed = dict(SELLER, address_line="Another Street 2")
    during_render(monkeypatch, lambda: m._write_json(m.SELLER_FILE, changed))
    assert export_invoice(client, data=FORM).status_code == 409
    assert not list(m.OUTPUT_DIR.glob("*")) and not m.CUSTOMERS_FILE.exists()
    assert m.load_seller() == changed


@pytest.mark.parametrize("key", ["last_invoice_number", "iban"])
def test_invalid_issuer_during_render(client, fast_generation, monkeypatch, key):
    invalid = {**SELLER, key: 123}
    during_render(monkeypatch, lambda: m.save_seller(invalid))
    response = export_invoice(client, data=FORM)
    following = client.post("/settings/autosave", data={"name": "Test"})
    for result in (response, following):
        assert result.status_code == 409 and b"seller.json" in result.data
    assert not list(m.OUTPUT_DIR.iterdir()) and not m.CUSTOMERS_FILE.exists()
    assert m._read_master(m.SELLER_FILE, None) == invalid


def test_newer_counter_during_render_survives_export(client, fast_generation, monkeypatch):
    updated = dict(SELLER, last_invoice_number=f"{YEAR}-050")
    during_render(monkeypatch, lambda: m.save_seller(updated))
    assert export_invoice(client, data=FORM).status_code == 200
    assert (m.OUTPUT_DIR / SOURCE).is_file() and m.load_seller() == updated


@pytest.mark.parametrize("changes", [
    {"name": "Changed Company", "_deleted": True}, {"name": "Changed Company"}, {"_deleted": True},
])
def test_staging_rechecks_changed_issuer(client, fast_generation, monkeypatch, changes):
    write = archive._write
    changed = {**SELLER, **changes}

    def sync_after_write(path, data):
        write(path, data)
        if path.name == "manifest.json":
            m.save_seller(changed)

    monkeypatch.setattr(archive, "_write", sync_after_write)
    assert export_invoice(client, data=FORM).status_code == 409
    assert not list(m.OUTPUT_DIR.iterdir())
    assert m.load_seller() == changed and not m.CUSTOMERS_FILE.exists()


@pytest.mark.parametrize("language", ["de", "en"])
@pytest.mark.parametrize("event", ["between_scans", "journal_rename"])
@pytest.mark.parametrize("renamed", [False, True])
def test_other_language_arrives_during_publication(client, fast_generation, monkeypatch, language, event, renamed):
    other = dict(FORM, language="de" if language == "en" else "en", buyer_name="Beta", unit_price="777")
    assert export_invoice(client, data=other).status_code == 200
    bundle = {p: p.read_bytes() for p in m.OUTPUT_DIR.iterdir() if p.suffix in {".pdf", ".json"}}
    for path in bundle:
        path.unlink()
    if renamed:
        bundle = {p.with_stem("Other"): data for p, data in bundle.items()}
    m.save_seller(SELLER)
    arrived = False

    def arrive():
        nonlocal arrived
        if not arrived:
            for path, data in bundle.items():
                tmp = path.with_suffix(".sync")
                tmp.write_bytes(data)
                tmp.replace(path)
            arrived = True

    if event == "between_scans":
        original = archive.archive_documents

        def sync_before_document_scan(directory):
            if directory == m.OUTPUT_DIR:
                arrive()
            return original(directory)

        monkeypatch.setattr(archive, "archive_documents", sync_before_document_scan)
    else:
        rename = Path.rename

        def sync_before_rename(path, target):
            if Path(target) == m.OUTPUT_DIR / ".archive-pending":
                arrive()
            return rename(path, target)

        monkeypatch.setattr(Path, "rename", sync_before_rename)
    response = export_invoice(client, data=dict(FORM, language=language, buyer_name="Alpha"))
    pdfs = sorted(p.name for p in m.OUTPUT_DIR.glob("*.pdf"))
    assert arrived
    assert response.status_code == 409, (response.status_code, pdfs)
    assert len(pdfs) == 1 and all(p.read_bytes() == raw for p, raw in bundle.items())
    assert m.load_seller()["last_invoice_number"] == SELLER["last_invoice_number"]
    assert not (m.OUTPUT_DIR / ".archive-pending").exists()
    assert not list(m.OUTPUT_DIR.glob(".archive-stage-*"))


@pytest.mark.parametrize("conflict", [False, True])
def test_changed_sidecar_during_rename_rechecks_owner(client, fast_generation, monkeypatch, conflict):
    sidecar = m.OUTPUT_DIR / "Other.json"
    m._write_json(sidecar, {"invoice": {"number": f"{YEAR}-013"}})
    incoming = {"invoice": {"number": FORM["number"] if conflict else f"{YEAR}-012"}}
    rename = Path.rename

    def sync_after_rename(path, target):
        result = rename(path, target)
        if target == m.OUTPUT_DIR / ".archive-pending":
            m._write_json(sidecar, incoming)
        return result

    monkeypatch.setattr(Path, "rename", sync_after_rename)
    assert export_invoice(client, data=FORM).status_code == (409 if conflict else 200)
    assert (m.OUTPUT_DIR / SOURCE).exists() != conflict
    assert archive._read(sidecar) == incoming
    assert not (m.OUTPUT_DIR / ".archive-pending").exists()


def test_publication_conflict_leaves_foreign_journal_files_intact(client, fast_generation, monkeypatch):
    pending = m.OUTPUT_DIR / ".archive-pending"
    rename = Path.rename

    def sync_after_rename(path, target):
        result = rename(path, target)
        if target == pending:
            (pending / "Foreign.pdf").write_bytes(b"synced")
            m._write_json(m.OUTPUT_DIR / "Other.json", {"invoice": {"number": FORM["number"]}})
        return result

    monkeypatch.setattr(Path, "rename", sync_after_rename)
    assert export_invoice(client, data=FORM).status_code == 409
    (m.OUTPUT_DIR / "Other.json").unlink()
    with pytest.raises(archive.ArchiveError, match="unexpected files"):
        archive.recover_archive(m.OUTPUT_DIR, m.SELLER_FILE)
    assert (pending / "Foreign.pdf").read_bytes() == b"synced"
    assert (pending / SOURCE).is_file() and not (m.OUTPUT_DIR / SOURCE).exists()
    assert m.load_seller() == SELLER


@pytest.mark.parametrize("partial", [False, True])
def test_recovery_detects_another_number_owner(client, fast_generation, monkeypatch, partial):
    assert export_invoice(client, data=dict(FORM, buyer_name="Beta", unit_price="777")).status_code == 200
    source = m.OUTPUT_DIR / SOURCE
    other = {path.with_stem("Other"): path.read_bytes() for path in (source, source.with_suffix(".json"))}
    source.unlink()
    source.with_suffix(".json").unlink()
    m.save_seller(SELLER)
    link = archive.os.link

    def interrupted(src, dst):
        if partial and dst.suffix == ".json":
            return link(src, dst)
        raise OSError(errno.EIO, "simulated interrupted publication")

    with monkeypatch.context() as patch:
        patch.setattr(archive.os, "link", interrupted)
        assert export_invoice(client, data=dict(FORM, buyer_name="Alpha")).status_code == 409
    pending = m.OUTPUT_DIR / ".archive-pending"
    assert pending.is_dir() and source.with_suffix(".json").exists() == partial
    assert not source.exists()
    for path, data in other.items():
        path.write_bytes(data)
    before = {p: p.read_bytes() for p in m.OUTPUT_DIR.rglob("*") if p.is_file()}
    fields = {"seller_revision": m.seller_revision(SELLER)}
    response = client.post("/settings/autosave?issuer=default", data=fields, headers={"X-Requested-With": "fetch"})
    assert response.status_code == 409
    assert {p: p.read_bytes() for p in m.OUTPUT_DIR.rglob("*") if p.is_file()} == before
    assert m.load_seller() == SELLER
    for path in other:
        path.unlink()
    assert client.post("/settings/autosave?issuer=default", data=fields).status_code == 204
    assert source.is_file() and not pending.exists()
    assert m.load_seller()["last_invoice_number"] == FORM["number"]


def test_pending_invoice_waits_for_counter_repair(client, fast_generation, monkeypatch):
    pending = m.OUTPUT_DIR / ".archive-pending"
    invalid = dict(SELLER, last_invoice_number=123)
    remember = archive._remember_number

    def sync_before_counter_update(path, number, expected_revision):
        m.save_seller(invalid)
        remember(path, number, expected_revision)

    with monkeypatch.context() as patch:
        patch.setattr(archive, "_remember_number", sync_before_counter_update)
        result = export_invoice(client, data=FORM)
    assert result.status_code == 409 and b"seller.json" in result.data
    assert (pending / "manifest.json").is_file()
    pdf = (pending / SOURCE).read_bytes()
    # Simulate resuming from the journal before the PDF has been published.
    (m.OUTPUT_DIR / SOURCE).unlink()
    form = {"seller_revision": m.seller_revision(SELLER)}
    result = client.post("/settings/autosave", data=form, headers={"X-Requested-With": "fetch"})
    assert result.status_code == 409 and "seller.json" in result.json["message"]
    assert not (m.OUTPUT_DIR / SOURCE).exists() and (pending / SOURCE).read_bytes() == pdf
    assert m._read_master(m.SELLER_FILE, None) == invalid
    m.save_seller(SELLER)
    assert client.post("/settings/autosave", data=form).status_code == 204
    assert (m.OUTPUT_DIR / SOURCE).read_bytes() == pdf and not pending.exists()
    assert m.load_seller()["last_invoice_number"] == FORM["number"]


def test_counter_update_cannot_adopt_another_issuer(client, fast_generation, monkeypatch):
    changed = dict(SELLER, name="Changed Company")
    remember = archive._remember_number

    def sync_before_counter_update(*args):
        m.save_seller(changed)
        remember(*args)

    with monkeypatch.context() as patch:
        patch.setattr(archive, "_remember_number", sync_before_counter_update)
        assert export_invoice(client, data=FORM).status_code == 409
    assert m.load_seller() == changed and archive.archive_documents(m.OUTPUT_DIR) == []
    assert (m.OUTPUT_DIR / ".archive-pending" / SOURCE).is_file()
    m.save_seller(SELLER)
    assert export_invoice(client, data=FORM).status_code == 200
    assert m.load_seller()["last_invoice_number"] == FORM["number"]
    assert archive.archive_documents(m.OUTPUT_DIR) == [m.OUTPUT_DIR / SOURCE]


def test_committed_invoice_still_shows_success(client, fast_generation, monkeypatch):
    remember = m.document_validation.remember_validation

    def sync_after_commit(*args, **kwargs):
        result = remember(*args, **kwargs)
        m.save_seller(dict(m.load_seller(), iban=123, name="Another seller"))
        return result

    monkeypatch.setattr(m.document_validation, "remember_validation", sync_after_commit)
    response = export_invoice(client, data=FORM)
    assert (m.OUTPUT_DIR / SOURCE).is_file()
    assert m._read_master(m.SELLER_FILE, None)["last_invoice_number"] == FORM["number"]
    assert response.status_code == 200 and FORM["number"].encode() in response.data
    assert SELLER["name"].encode() in response.data and b"Another seller" not in response.data


@pytest.mark.parametrize("event", ["language", "pending", "duplicate"])
def test_move_rechecks_target_after_copy(client, fast_generation, monkeypatch, event):
    assert export_invoice(client, data=FORM).status_code == 200
    source = m.OUTPUT_DIR / SOURCE
    target = m.BASE / "output"
    copy = data_move.copy_new_file

    def copy_and_sync(src, dest, checksum):
        copy(src, dest, checksum)
        if src != source:
            return
        if event == "pending":
            (target / ".archive-pending").mkdir()
        else:
            name = SOURCE.replace("Invoice_", "Rechnung_") if event == "language" else "Other.pdf"
            shutil.copyfile(src, target / name)
            shutil.copyfile(src.with_suffix(".json"), (target / name).with_suffix(".json"))

    monkeypatch.setattr(data_move, "copy_new_file", copy_and_sync)
    assert not m.set_data_dir("")[0]
    assert m.OUTPUT_DIR == source.parent and source.exists()


@pytest.mark.parametrize("sidecar", [False, True])
def test_retry_demands_one_unique_record(client, fast_generation, sidecar):
    assert export_invoice(client, data=FORM).status_code == 200
    original = m.OUTPUT_DIR / SOURCE
    other = original.with_name(original.stem + " (2).pdf")
    shutil.copyfile(original, other)
    if sidecar:
        shutil.copyfile(original.with_suffix(".json"), other.with_suffix(".json"))
    assert export_invoice(client, data=FORM).status_code == 409
    assert other.read_bytes() == original.read_bytes()


def test_revision_rejects_unrelated_sibling(client, fast_generation):
    assert export_invoice(client, data=FORM).status_code == 200
    other = (m.OUTPUT_DIR / SOURCE).with_suffix(".xml")
    other.write_bytes(b"<Other/>")
    response = client.post("/archive/revise", data={"filename": SOURCE}, headers={"X-Requested-With": "fetch"})
    assert response.status_code == 409 and other.read_bytes() == b"<Other/>"


@pytest.mark.parametrize("fields", [
    {"doc_type": "385"}, {"profile": "unknown"}, {"tax_treatment": "other"},
    {"doc_type": ""}, {"profile": ""}, {"tax_treatment": ""},
    {"doc_type": "381", "ref_number": " " + FORM["number"]},
    {"doc_type": "384", "ref_number": FORM["number"] + " "},
])
def test_invalid_options_and_self_references_block_export(client, fast_generation, fields):
    assert export_invoice(client, data={**FORM, **fields}).status_code == 422
    assert not list(m.OUTPUT_DIR.glob("*")) and not m.CUSTOMERS_FILE.exists()


@pytest.mark.parametrize("kind", ["381", "384"])
def test_archived_invoice_cannot_reference_itself(client, fast_generation, kind):
    assert export_invoice(client, data=FORM).status_code == 200
    before = {p.name: p.read_bytes() for p in m.OUTPUT_DIR.iterdir() if p.is_file()}
    response = export_invoice(client, data=dict(FORM, doc_type=kind, correction_source=SOURCE))
    assert response.status_code == 422
    assert {p.name: p.read_bytes() for p in m.OUTPUT_DIR.iterdir() if p.is_file()} == before


def test_old_form_without_options_still_exports(client, fast_generation):
    assert export_invoice(client, data={k: v for k, v in FORM.items() if k != "tax_treatment"}).status_code == 200


@pytest.mark.parametrize("kind", ["issuer", "customer", "invoice", "items"])
def test_malformed_data_offers_recovery_without_rewrite(client, fast_generation, kind):
    if kind == "issuer":
        path, data = m.SELLER_FILE, dict(SELLER, last_invoice_number=123)
    elif kind == "customer":
        path, data = m.CUSTOMERS_FILE, [{"email": "nobody@example.org"}]
    else:
        assert export_invoice(client, data=FORM).status_code == 200
        path = (m.OUTPUT_DIR / SOURCE).with_suffix(".json")
        data = {"invoice": None} if kind == "invoice" else {"items": [None]}
    m._write_json(path, data)
    if kind == "customer":
        response = client.post("/customers/save", data={"buyer_name": "Example"}, headers={"X-Requested-With": "fetch"})
    else:
        response = client.get("/", query_string={"from": SOURCE})
    assert response.status_code == 409 and path.name in response.get_data(as_text=True)
    assert m._read_master(path, None) == data


@pytest.mark.parametrize("fields", [
    {"discount": "10", "discount_type": "absolute"},
    {"item_discount": "10", "item_discount_type": "absolute"},
])
def test_unsupported_discount_mode_cannot_change_total(client, fast_generation, fields):
    response = export_invoice(client, data={**FORM, "unit_price": "500", **fields})
    assert response.status_code == 422
    assert not list(m.OUTPUT_DIR.glob("*"))


@pytest.mark.parametrize("fields, gross", [
    ({"discount": "10"}, "535.50"),
    ({"item_discount": "10", "item_discount_type": ""}, "535.50"),
    ({"discount": "10", "discount_type": "abs"}, "583.10"),
    ({"item_discount": "10", "item_discount_type": "pct"}, "535.50"),
    ({"discount": "0", "discount_type": "unused", "item_discount_type": "unused"}, "595.00"),
])
def test_legacy_or_unused_discount_mode_keeps_existing_total(client, fast_generation, fields, gross):
    response = export_invoice(client, data={**FORM, "unit_price": "500", **fields})
    assert response.status_code == 200
    data = m._read_master((m.OUTPUT_DIR / SOURCE).with_suffix(".json"), None)
    assert str(m._journal_record(data)["gross"]) == gross


@pytest.mark.parametrize("fields", [
    {"name": 123}, {"address_line": 123}, {"bank_name": 123}, {"register_number": ["HRB"]},
    {"accounts": [{"iban": 123}]}, {"accounts": [{"kind": "intl", "account_number": 123}]},
])
def test_nontext_seller_details_require_recovery_before_export(client, fast_generation, fields):
    m.save_seller({**SELLER, **fields})
    original = m.SELLER_FILE.read_bytes()
    for response in (client.get("/"), client.post("/generate", data=FORM)):
        assert response.status_code == 409 and b"seller.json" in response.data
    assert m.SELLER_FILE.read_bytes() == original
    assert not list(m.OUTPUT_DIR.glob("*"))


def test_nullable_legacy_fields_do_not_prevent_using_a_saved_account(client, fast_generation):
    legacy = dict(SELLER, iban=None, subtitle=None, show_tax_number=False,
                  accounts=[{"kind": "intl", "account_number": None}, {"iban": SELLER["iban"]}])
    m.save_seller(legacy)
    assert client.get("/").status_code == 200
    assert export_invoice(client, data=FORM).status_code == 200
    assert m.load_seller()["accounts"] == legacy["accounts"]
