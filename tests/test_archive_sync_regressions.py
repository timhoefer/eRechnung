"""End-to-end archive consistency, form restoration and cache regressions."""
import errno
import os
from collections import OrderedDict
from pathlib import Path

import pytest
from helpers import export_invoice
from test_archive_action_revisions import FETCH, archive_row, replacement
from test_browser_workflows import browser as browser
from test_browser_workflows import live_page as live_page
from test_browser_workflows import open_editor
from test_csv_completeness import csv, issue
from test_invoice_revisions import SOURCE, begin, save
from test_issuer_profiles import FORM, SELLER, YEAR, add_issuer
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation
from test_review_regressions import seed_archive

import app
import archive_management
import invoice_revisions


@pytest.fixture(autouse=True)
def isolated(client, tmp_path):
    assert os.environ.get("ERECHNUNG_TEST_MODE") == "1"
    assert app.OUTPUT_DIR.resolve().is_relative_to(tmp_path.resolve())
    assert app.BASE.resolve().is_relative_to(tmp_path.resolve())


def second_issuer(client):
    issuer, directory = add_issuer(client)
    app._write_json(directory / "seller.json", dict(SELLER, name="Seller B"))
    return issuer, directory


def sync_on_rename(monkeypatch, sync):
    rename = Path.rename

    def replace_before_publication(path, target):
        result = rename(path, target)
        if target == app.OUTPUT_DIR / ".archive-pending":
            sync(target)
        return result

    monkeypatch.setattr(Path, "rename", replace_before_publication)


def test_pdf_changed_at_journal_commit(client, fast_generation, monkeypatch):
    sync_on_rename(monkeypatch, lambda pending: (pending / SOURCE).write_bytes(b"other document"))
    response = export_invoice(client, data=FORM)
    assert response.status_code == 409
    final = app.OUTPUT_DIR / SOURCE
    assert not final.exists(), final.read_bytes()
    assert not final.with_suffix(".json").exists()


def test_profile_change_does_not_block_fresh_invoices(client, fast_generation, monkeypatch):
    with monkeypatch.context() as patch:
        sync_on_rename(patch, lambda pending: app.save_seller(dict(SELLER, city="München")))
        result = export_invoice(client, data=FORM)
    fresh = export_invoice(client, data=dict(FORM, number=f"{YEAR}-012"))
    assert (result.status_code, fresh.status_code) == (409, 200)


def test_owned_partial_write_cleaned(client, fast_generation, monkeypatch):
    open_file = Path.open
    attempted = []

    def disk_full(path, mode="r", *args, **kwargs):
        stream = open_file(path, mode, *args, **kwargs)
        if mode == "xb" and path.suffix == ".json" and path.parent.name.startswith(".archive-stage-"):
            write = stream.write

            def partial(raw):
                attempted.append(path)
                write(raw[:-7])
                raise OSError(errno.ENOSPC, "No space left")

            stream.write = partial
        return stream

    monkeypatch.setattr(Path, "open", disk_full)
    response = export_invoice(client, data=FORM)
    assert attempted and response.status_code == 409
    assert not list(app.OUTPUT_DIR.glob(".archive-stage-*"))


def test_identical_retry_uppercase_sidecar(client, fast_generation):
    sidecar = issue(client).with_suffix(".json")
    sidecar.rename(sidecar.with_suffix(".JSON"))
    if not sidecar.exists():
        pytest.skip("Case-sensitive filesystem")
    assert csv(client).status_code == 200
    assert export_invoice(client, data=FORM).status_code == 200


def test_uppercase_sidecar_still_reserves_number(client, fast_generation):
    original = issue(client, buyer_name="Beta", unit_price="777")
    original.rename(app.OUTPUT_DIR / "Legacy.pdf")
    original.with_suffix(".json").rename(app.OUTPUT_DIR / "Legacy.JSON")
    if (app.OUTPUT_DIR / "Legacy.json").exists():
        assert b"Beta" in csv(client).data
    app.save_seller(SELLER)
    result = export_invoice(client, data=dict(FORM, buyer_name="Alpha"))
    assert result.status_code == 409


def test_no_stale_cancellation_after_sync(client, monkeypatch):
    import invoice_generation

    # Exercise the real PDF generator, XML validator and invoice revision flow.
    pdf = issue(client)
    original = {p: p.read_bytes() for p in (pdf, pdf.with_suffix(".json"))}
    assert save(client, begin(client), issue_date=f"{YEAR}-10-07", unit_price="999").status_code == 200
    revised = {p: p.read_bytes() for p in original}
    for path, data in original.items():
        path.write_bytes(data)
    render = invoice_generation.build_pdf

    def sync_after_render(markup, xml):
        result = render(markup, xml)
        for path, raw in revised.items():
            path.write_bytes(raw)
        return result

    monkeypatch.setattr(invoice_generation, "build_pdf", sync_after_render)
    form = dict(FORM, number=f"{YEAR}-012", doc_type="381", correction_source=SOURCE)
    response = export_invoice(client, data=form)
    assert response.status_code == 409
    assert list(app.OUTPUT_DIR.glob("*.pdf")) == [pdf]
    assert all(path.read_bytes() == raw for path, raw in revised.items())
    assert not (app.OUTPUT_DIR / ".archive-pending").exists()


def test_standalone_xml_does_not_ignore_conflicting_issuer(client, fast_generation):
    other, _ = second_issuer(client)
    alpha = issue(client, issuer=other, number="INV-SAME", profile="xrechnung", buyer_name="Alpha")
    beta = issue(client, issuer="default", number="INV-SAME", profile="xrechnung", buyer_name="Beta")
    beta.unlink()
    beta.with_suffix(".json").write_bytes(alpha.with_suffix(".json").read_bytes())
    raw = beta.with_suffix(".xml").read_bytes()
    assert b"Beta" in raw
    record = archive_row(client, "/settings/panel?issuer=default&year=all")
    assert "Alpha" not in record.text_content()
    assert record.xpath('.//input[@data-archive-entry and @disabled]')
    for link in (record.get("data-preview-url"), "/download/" + beta.with_suffix(".xml").name):
        response = client.get(link)
        assert response.status_code in {404, 409} and b"Beta" not in response.data


@pytest.mark.parametrize("direct", [True, False])
def test_revision_fallback_keeps_the_approved_source(client, fast_generation, monkeypatch, direct):
    sync = replacement(client)
    issue(client, buyer_name="Alpha")
    url = "/archive/revise" if direct else archive_row(client).xpath('.//form[@class="archive-revise-form"]/@action')[0]
    fields = {"filename": SOURCE}
    challenge = client.post(url, data=fields, headers=FETCH).json["confirmation"]
    scan = invoice_revisions.archived_number_files

    def sync_during_scan(*args, **kwargs):
        sync()
        return scan(*args, **kwargs)

    monkeypatch.setattr(invoice_revisions, "archived_number_files", sync_during_scan)
    headers = {**FETCH, "X-Change-Confirmation": challenge["token"], "X-Change-Acknowledged": "0"}
    response = client.post(url, data=fields, headers=headers)
    assert response.status_code == 409


def test_merge_unrelated_xml_and_pdf_with_same_stem(client, fast_generation):
    pdf = issue(client, profile="xrechnung", buyer_name="Beta", unit_price="777")
    target = app.BASE / "output"
    target.mkdir(parents=True, exist_ok=True)
    xml = target / pdf.with_suffix(".xml").name
    pdf.with_suffix(".xml").rename(xml)
    pdf.unlink()
    pdf.with_suffix(".json").unlink()
    app.save_seller(SELLER)
    issue(client, buyer_name="Alpha")
    assert b"Beta" in xml.read_bytes()
    ok, detail = app.set_data_dir("")
    assert not ok and detail == "issuer_move_conflict"
    assert (app.OUTPUT_DIR / SOURCE).is_file()
    assert not (target / SOURCE).exists() and b"Beta" in xml.read_bytes()


def test_missing_output_is_not_empty(client, fast_generation, tmp_path):
    issue(client, number="INV-MAIN")
    other, directory = second_issuer(client)
    issue(client, issuer=other, number="INV-SECOND")
    assert b"INV-SECOND" in csv(client, issuer="all").data
    (directory / "output").rename(tmp_path / "not-synced")
    assert csv(client, issuer="default").status_code == 200
    assert csv(client, issuer="all").status_code == 409
    assert csv(client, issuer="all", **{"from": "2000-01-01"}).status_code == 409
    assert csv(client, issuer=other).status_code == 409


@pytest.mark.parametrize("count", [2048, 2049])
def test_warm_list_read_count(client, monkeypatch, count):
    seed_archive(count, metadata_only=True)
    assert client.get("/").status_code == 200
    read = Path.read_text
    reads = 0

    def counted(path, *args, **kwargs):
        nonlocal reads
        if path.parent == app.OUTPUT_DIR and path.suffix == ".json":
            reads += 1
        return read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counted)
    for _ in range(3):
        reads = 0
        assert client.get("/").status_code == 200
        assert reads == count - 2048
        assert len(archive_management._summary_cache) == 2048


@pytest.mark.parametrize("quantity", ["2", "2,", "+2"])
def test_legacy_template_quantity(client, live_page, quantity):
    issue(client, quantity=quantity)
    page = open_editor(live_page, f"/?from={SOURCE}")
    displayed = page.locator(".qty").input_value()
    total = page.locator("#t-grand").inner_text()
    assert displayed and float(displayed) == 2 and total == "238,00"


def test_combined_archive_uses_hits_before_evicting_another_issuers_rows(client, monkeypatch):
    _, directory = second_issuer(client)
    limit = 4
    monkeypatch.setattr(archive_management, "_SUMMARY_LIMIT", limit)
    monkeypatch.setattr(archive_management, "_summary_cache", OrderedDict())
    seed_archive(limit)
    with monkeypatch.context() as patch:
        patch.setattr(app, "OUTPUT_DIR", directory / "output")
        seed_archive(limit)
    read = archive_management._archive_summary
    reads = []

    def counted(path, key):
        reads.append(path)
        return read(path, key)

    monkeypatch.setattr(archive_management, "_archive_summary", counted)
    for expected in [2 * limit, limit, limit]:
        reads.clear()
        assert client.get("/settings/panel?issuer=all&year=all").status_code == 200
        assert len(reads) == expected
        assert len(archive_management._summary_cache) == limit


def test_archive_preview_is_cleared_only_after_confirmed_deletion(client, live_page):
    from playwright.sync_api import expect

    document = issue(client)
    page = open_editor(live_page)
    frame = page.locator("#preview-frame")
    page.locator("#settings-toggle").click()
    row = page.locator(".arch-row")
    row.focus()
    url = row.get_attribute("data-preview-url")
    page.locator("#preview-expand").click()
    expect(page.locator("#drawer-frame")).to_have_attribute("src", url)
    page.locator("#drawer-close").click()
    row.locator("summary").click()
    row.locator(".js-delete").click()
    with page.expect_response("**/changes/cancel*"):
        page.locator('#change-confirmation [value="cancel"]').click()
    assert document.exists() and frame.get_attribute("src").startswith(url)
    row.locator("summary").click()
    row.locator(".js-delete").click()
    with page.expect_response("**/settings/panel*"):
        page.locator("#change-confirm-button").click()
    expect(row).to_have_count(0)
    assert not document.exists()
    assert frame.get_attribute("src") is None
    assert page.locator("#drawer-frame").get_attribute("src") is None
    expect(page.locator("#preview-label")).to_have_text(page.evaluate("window.MSG_LIVE_PREVIEW"))
    # Expanding the archive placeholder must not render the hidden draft.
    pdf_requests = []
    page.on("request", lambda r: pdf_requests.append(r) if "/preview-pdf" in r.url else None)
    page.locator("#preview-expand").click()
    expect(page.frame_locator("#drawer-frame").locator("body")).to_have_text(page.evaluate("window.MSG_NO_PREVIEW"))
    assert not pdf_requests


def test_deleted_invoice_leaves_selection_even_when_archive_reload_fails(client, live_page, fast_generation):
    from playwright.sync_api import expect

    removed = issue(client, number="INV-A")
    remaining = issue(client, number="INV-B")
    page = open_editor(live_page)
    page.locator("#settings-toggle").click()
    page.locator("[data-archive-select]").click()
    select_all = page.locator("[data-archive-all]")
    select_all.check()
    count = page.locator("[data-archive-count]")
    expect(count).to_contain_text("2")

    # The delete succeeds. Without a fresh panel the local selection is authoritative.
    page.route("**/settings/panel*", lambda route: route.fulfill(status=503))

    def delete(document):
        row = page.locator(".arch-row").filter(has=page.locator(f'[data-filename="{document.name}"]'))
        row.locator("summary").click()
        row.locator(".js-delete").click()
        with page.expect_response("**/settings/panel*") as reload:
            page.locator("#change-confirm-button").click()
        assert reload.value.status == 503 and not document.exists()
        expect(row).to_have_count(0)

    delete(removed)
    expect(count).to_contain_text("1")
    expect(select_all).to_be_checked()
    expect(page.locator("[data-archive-entry]")).to_be_checked()
    select_all.uncheck()
    select_all.check()
    with page.expect_response("**/export/csv*") as export:
        page.locator('#archive-selection button[type="submit"]').click()
    assert export.value.ok
    assert [entry[1] for entry in export.value.request.post_data_json["entries"]] == [remaining.name]

    delete(remaining)
    expect(page.locator("[data-archive-select]")).to_be_hidden()
    expect(page.locator("#archive-selection")).to_be_hidden()


def test_standalone_archive_reveals_exact_document_and_allows_retry(client, live_page, monkeypatch):
    from playwright.sync_api import expect

    issuer, _ = second_issuer(client)
    document = issue(client, issuer=issuer)
    monkeypatch.setitem(app.app.config, "DESKTOP", True)
    attempts = []

    def record(route):
        attempts.append((route.request.method, route.request.url))
        route.fulfill(json={"ok": len(attempts) > 1, "message": "Test failure"})

    page, base = live_page
    page.route("**/reveal/*", record)
    open_editor(live_page, "/validate?issuer=all")
    button = page.locator(".reveal-btn")
    url = button.get_attribute("data-url")
    assert document.name in url and issuer in url and "archive_revision=" in url
    error = page.locator("#reveal-error")
    button.click()
    expect(error).to_be_visible()
    expect(error).to_have_text("Test failure")
    button.click()
    expect(error).to_be_hidden()
    expect(button).to_be_enabled()
    assert attempts == [("POST", base + url)] * 2
