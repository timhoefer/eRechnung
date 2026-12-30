"""Old UI links must not resolve another invoice with the same filename."""
import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from helpers import configure_test_store, confirmed_post, export_invoice
from lxml import html
from test_invoice_inputs import injected
from test_invoice_revisions import SOURCE, begin, save
from test_issuer_profiles import FORM, SELLER
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app
import invoice_archive
import invoice_journal
import invoice_revisions

FETCH = {"X-Requested-With": "fetch"}


def issue(client, **changes):
    response = export_invoice(client, data=dict(FORM, **changes))
    assert response.status_code == 200
    return html.fromstring(response.data)


def archive_row(client, url="/settings/panel"):
    return html.fromstring(client.get(url).data).xpath('//tr[@class="arch-row"]')[0]


@pytest.mark.parametrize("switch_store", [False, True])
@pytest.mark.parametrize("url", ["/settings/panel", "/validate"])
def test_row_actions_reject_a_reused_filename(client, fast_generation, monkeypatch, tmp_path, switch_store, url):
    result = issue(client)
    row = archive_row(client, url)
    delete = row.xpath('.//button[contains(@class, "js-delete")]/@data-url')[0]
    fields = {"filename": SOURCE}
    links = row.xpath('./@data-view-url | ./@data-preview-url | .//a/@href')
    links.extend(result.xpath('//a[starts-with(@href, "/view/") or starts-with(@href, "/download/")]/@href'))
    assert any("from=" in link for link in links)
    assert any("correction_source=" in link for link in links)
    assert all(client.get(link).status_code == 200 for link in links)
    forms = row.xpath('.//form/@action')
    assert len(forms) == 2  # validation and revision
    for target in [delete, *forms, *links]:
        args = parse_qs(urlparse(target).query)
        assert args["scope"] and args["archive_revision"]

    if switch_store:
        other = configure_test_store(monkeypatch, tmp_path / "other", base=tmp_path / "app",
                                     config=tmp_path / "config.json")
        (other / "seller.json").write_text(json.dumps(SELLER))
    else:
        assert confirmed_post(client, delete, data=fields).status_code == 302
        assert not (app.OUTPUT_DIR / SOURCE).exists()
    # Create the replacement in a fresh editor, then exercise the old tab's links.
    issue(app.app.test_client(), buyer_name="Replacement", unit_price="1500")
    document = app.OUTPUT_DIR / SOURCE
    before = document.read_bytes()
    for link in links:
        assert client.get(link).status_code == 409, link
    for target in [delete, *forms]:
        response = confirmed_post(client, target, data=fields, headers=FETCH)
        assert response.status_code == 409 and response.json["message"], target
    assert document.read_bytes() == before
    assert client.get(archive_row(client).get("data-view-url")).data == before


def test_delete_identifies_invoice_and_rechecks_after_confirmation(client, fast_generation):
    issue(client)
    delete = archive_row(client).xpath('.//button[contains(@class, "js-delete")]/@data-url')[0]
    fields = {"filename": SOURCE}
    challenge = client.post(delete, data=fields, headers=FETCH).json["confirmation"]
    for part in (FORM["number"], FORM["buyer_name"], SELLER["name"], "EUR 119,00"):
        assert part in challenge["message"]
    document = app.OUTPUT_DIR / SOURCE
    document.with_suffix(".json").write_text("{}")
    headers = {**FETCH, "X-Change-Confirmation": challenge["token"]}
    assert client.post(delete, data=fields, headers=headers).status_code == 409
    assert document.exists()


def test_scope_and_revision_are_independent(client, fast_generation):
    issue(client)
    link = archive_row(client).get("data-view-url")
    assert client.get(link.replace("scope=", "scope=other-")).status_code == 409
    assert client.get(link.replace("archive_revision=", "archive_revision=other-")).status_code == 409
    assert client.get(link).status_code == 200


def test_xrechnung_links_include_siblings_and_version_history(client, fast_generation, monkeypatch):
    result = issue(client, profile="xrechnung")
    bundle = result.xpath('//a[starts-with(@href, "/download-zip/")]/@href')[0]
    xml = archive_row(client).xpath('.//a[text()="XML"]/@href')[0]
    assert client.get(bundle).status_code == client.get(xml).status_code == 200
    assert save(client, begin(client), profile="xrechnung", description="Updated").status_code == 200
    assert client.get(bundle).status_code == client.get(xml).status_code == 409
    history = archive_row(client).xpath('.//a[starts-with(@href, "/archive/versions/")]/@href')[0]
    page = html.fromstring(client.get(history).data)
    links = page.xpath('//a[starts-with(@href, "/archive/versions/")]/@href')
    assert len(links) == 2 and all(client.get(link).status_code == 200 for link in links)

    monkeypatch.setitem(app.app.config, "DESKTOP", True)
    revealed = []
    monkeypatch.setattr(app, "reveal_in_finder", lambda path: revealed.append(path) or True)
    reveal = archive_row(client).xpath('.//button[contains(@class, "reveal-btn")]/@data-url')[0]
    document = app.OUTPUT_DIR / SOURCE
    document.with_suffix(".xml").write_bytes(b"XML changed independently")
    assert client.post(reveal).status_code == 409 and not revealed
    assert all(client.get(link).status_code == 409 for link in [history, *links])


def test_sync_during_inventory_cannot_rebind_displayed_archive_actions(client, fast_generation, monkeypatch):
    issue(client)
    with app.app.test_request_context("/"):
        reference = app.archived_invoices()[0]["384"]
    archive_row(client)  # Also exercise a warmed summary cache.
    verify = invoice_journal.verify_csv_inventory

    def replace_before_pagination(*args):
        path = (app.OUTPUT_DIR / SOURCE).with_suffix(".json")
        data = json.loads(path.read_bytes())
        data["buyer"]["name"] = "New customer from sync"
        app._write_json(path, data)
        return verify(*args)

    with monkeypatch.context() as patch:
        patch.setattr(invoice_journal, "verify_csv_inventory", replace_before_pagination)
        row = archive_row(client)
    assert FORM["buyer_name"] in row.text_content()
    assert client.get(reference).status_code == 409
    assert client.get(row.get("data-view-url")).status_code == 409
    refreshed = archive_row(client, "/settings/panel?year=unknown")
    assert "New customer from sync" not in refreshed.text_content()
    assert client.get(refreshed.get("data-view-url")).status_code == 200


@pytest.mark.parametrize("as_json", [True, False])
def test_csv_selection_rejects_replaced_invoice_and_keeps_direct_api(client, fast_generation, as_json):
    issue(client)
    issue(client, number="INV-SECOND")
    page = html.fromstring(client.get("/settings/panel").data)
    action = page.get_element_by_id("archive-selection").get("action")
    entries = [json.loads(value) for value in page.xpath("//input[@data-archive-entry]/@value")]
    assert len(entries) == 2 and all(len(entry) == 3 and entry[2] for entry in entries)
    candidates = json.loads(page.xpath("//script[@data-archive-candidates]/text()")[0])
    assert entries == [[issuer, filename, revision] for issuer, filename, _, revision in candidates]

    def submit():
        if as_json:
            return client.post(action, json={"entries": entries})
        return client.post(action, data={"entry": [json.dumps(entry) for entry in entries]}, headers=FETCH)

    assert submit().status_code == 200
    row = page.xpath('//tr[@class="arch-row" and .//span[@class="arch-id" and text()=$number]]',
                     number=FORM["number"])[0]
    delete = row.xpath('.//button[contains(@class, "js-delete")]/@data-url')[0]
    assert confirmed_post(client, delete, data={"filename": SOURCE}).status_code == 302
    issue(client, buyer_name="Replacement", unit_price="1500")
    result = submit()
    assert result.status_code == 409 and SOURCE in result.json["message"]
    assert "Content-Disposition" not in result.headers
    current = client.post("/export/csv", json={"entries": [entry[:2] for entry in entries]})
    assert current.status_code == 200 and b"Replacement" in current.data


def replacement(client, profile="en16931"):
    """Prepare a complete, valid invoice with the same name for a simulated sync."""
    issue(client, buyer_name="Beta", unit_price="777", profile=profile)
    pdf = app.OUTPUT_DIR / SOURCE
    files = [pdf, pdf.with_suffix(".json")]
    if profile == "xrechnung":
        files.append(pdf.with_suffix(".xml"))
    bundle = {path: path.read_bytes() for path in files}
    for path in files:
        path.unlink()

    def sync():
        for path, raw in bundle.items():
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(raw)
            tmp.replace(path)

    return sync


@pytest.mark.parametrize("target", ["from=", "correction_source="])
def test_editor_rechecks_selected_document_after_loading(client, fast_generation, monkeypatch, target):
    sync = replacement(client)
    issue(client, buyer_name="Alpha")
    row = archive_row(client)
    assert "Alpha" in row.text_content()
    url = next(link for link in row.xpath(".//a/@href") if target in link)
    original = app._issuer_deleted

    def after_initial_check(path):
        sync()
        return original(path)

    monkeypatch.setattr(app, "_issuer_deleted", after_initial_check)
    response = client.get(url)
    assert response.status_code == 409 and "window.DRAFT" not in response.text


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_xml_download_never_supplies_a_different_invoice(client, fast_generation, profile):
    issue(client, number="OTHER", buyer_name="Beta", profile="xrechnung")
    foreign = (app.OUTPUT_DIR / "Invoice_OTHER.xml").read_bytes()
    issue(client, buyer_name="Alpha", profile=profile)
    xml = (app.OUTPUT_DIR / SOURCE).with_suffix(".xml")
    xml.write_bytes(foreign)
    page = html.fromstring(client.get("/settings/panel").data)
    row = page.xpath('//tr[@class="arch-row" and .//span[@class="arch-id" and text()=$number]]',
                     number=FORM["number"])[0]
    assert ("Alpha" in row.text_content()) == (profile == "en16931")
    links = row.xpath('.//a[text()="XML"]/@href')
    if profile == "en16931":
        assert not links
    for url in [*links, "/download/" + xml.name]:
        response = client.get(url)
        assert response.status_code in {404, 409} and response.data != foreign


def test_download_verified_xrechnung_with_modified_view_copy(client):
    issue(client, profile="xrechnung", buyer_name="Alpha")
    pdf = app.OUTPUT_DIR / SOURCE
    xml = pdf.with_suffix(".xml")
    original = xml.read_bytes()
    with pdf.open("ab") as stream:
        stream.write(b"\n% Test annotation\n")
    # Reload so the link covers the modified PDF. A previous link is stale.
    link = archive_row(client).xpath('.//a[text()="XML"]/@href')[0]
    response = client.get(link)
    assert response.status_code == 200 and response.data == original
    assert client.get("/download-zip/" + pdf.name).status_code == 409
    pdf.unlink()
    control = client.get("/download/" + xml.name)
    assert control.status_code == 200 and control.data == original
    assert confirmed_post(client, "/archive/delete", data={"filename": xml.name}).status_code == 302
    assert not xml.exists() and not xml.with_suffix(".json").exists()


def test_legacy_pair_without_receipt_cannot_be_deleted_together(client, fast_generation):
    issue(client, profile="xrechnung")
    pdf = app.OUTPUT_DIR / SOURCE
    sidecar = pdf.with_suffix(".json")
    data = json.loads(sidecar.read_bytes())
    del data["_archive"]
    app._write_json(sidecar, data)
    before = {p: p.read_bytes() for p in (pdf, sidecar, pdf.with_suffix(".xml"))}
    for path in (pdf, pdf.with_suffix(".xml")):
        assert client.post("/archive/delete", data={"filename": path.name}, headers=FETCH).status_code == 409
        assert all(p.read_bytes() == raw for p, raw in before.items())


def legacy_document(client, profile):
    issue(client, profile=profile, buyer_name="Actual Buyer")
    document = app.OUTPUT_DIR / SOURCE
    if profile == "xrechnung":
        document.unlink()
        document = document.with_suffix(".xml")
    sidecar = document.with_suffix(".json")
    data = json.loads(sidecar.read_bytes())
    del data["_archive"]
    app._write_json(sidecar, data)
    return document, sidecar, data


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_delete_rejects_conflicting_legacy_metadata_before_confirmation(client, fast_generation, profile):
    document, sidecar, data = legacy_document(client, profile)
    data["buyer"]["name"] = "Different Buyer"
    data["items"][0]["unit_price"] = "777"
    app._write_json(sidecar, data)
    before = {p: p.read_bytes() for p in app.OUTPUT_DIR.iterdir() if p.is_file()}
    row = archive_row(client)
    assert row.xpath(".//input[@data-archive-entry and @disabled]")
    assert "Different Buyer" not in row.text_content()
    url = row.xpath('.//button[contains(@class, "js-delete")]/@data-url')[0]
    for target in (url, "/archive/delete"):
        response = client.post(target, data={"filename": document.name}, headers=FETCH)
        assert response.status_code == 409 and "confirmation" not in response.json
        assert "Different Buyer" not in response.json["message"] and "924,63" not in response.json["message"]
        assert all(p.read_bytes() == raw for p, raw in before.items())


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
@pytest.mark.parametrize("with_metadata", [False, True])
def test_delete_single_legacy_document_shows_only_verified_details(client, fast_generation, profile, with_metadata):
    document, sidecar, _ = legacy_document(client, profile)
    if not with_metadata:
        sidecar.unlink()
    fields = {"filename": document.name}
    response = client.post("/archive/delete", data=fields, headers=FETCH)
    assert response.status_code == 428 and document.exists()
    change = response.json["confirmation"]
    assert document.name in {detail["label"] for detail in change["details"]}
    for part in (FORM["number"], "Actual Buyer", SELLER["name"], "EUR 119,00"):
        assert (part in change["message"]) == with_metadata
    headers = {**FETCH, "X-Change-Confirmation": change["token"]}
    assert client.post("/archive/delete", data=fields, headers=headers).status_code == 302
    assert not document.exists() and not sidecar.exists()


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_legacy_delete_rechecks_document_after_confirmation(client, fast_generation, profile):
    document, sidecar, _ = legacy_document(client, profile)
    assert "Actual Buyer" in archive_row(client).text_content()
    fields = {"filename": document.name}
    change = client.post("/archive/delete", data=fields, headers=FETCH).json["confirmation"]
    document.write_bytes(b"partial sync")
    headers = {**FETCH, "X-Change-Confirmation": change["token"]}
    response = client.post("/archive/delete", data=fields, headers=headers)
    assert response.status_code == 409 and "confirmation" not in response.json
    assert document.read_bytes() == b"partial sync" and sidecar.is_file()


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
@pytest.mark.parametrize("in_place", [True, False])
def test_delete_preserves_external_replacement_after_last_read(client, fast_generation, profile, monkeypatch, in_place):
    document, _, _ = legacy_document(client, profile)
    original = document.read_bytes()
    url = archive_row(client).xpath('.//button[contains(@class, "js-delete")]/@data-url')[0]
    fields = {"filename": document.name}
    change = client.post(url, data=fields, headers=FETCH).json["confirmation"]
    headers = {**FETCH, "X-Change-Confirmation": change["token"]}
    pending = document.parent / ".archive-pending"
    replacement = document.parent.parent / "incoming"
    replacement.write_bytes(b"Incoming document")
    read = Path.read_bytes

    def sync_after_read(path):
        result = read(path)
        if path == document and pending.exists() and replacement.exists():
            if in_place:
                document.write_bytes(read(replacement))
                replacement.unlink()
            else:
                replacement.replace(document)
        return result

    monkeypatch.setattr(Path, "read_bytes", sync_after_read)
    assert client.post(url, data=fields, headers=headers).status_code == 409
    assert not replacement.exists()
    assert document.read_bytes() == b"Incoming document"
    assert (pending / "previous" / document.name).read_bytes() == original
    with pytest.raises(invoice_archive.ArchiveError):
        invoice_archive.recover_interrupted_deletion(document.parent)
    assert document.read_bytes() == b"Incoming document"


def test_direct_legacy_delete_rejects_sync_during_capture(client, fast_generation, monkeypatch):
    document, sidecar, _ = legacy_document(client, "en16931")
    read = Path.read_bytes

    def replace_after_read(path):
        raw = read(path)
        if path == document:
            path.write_bytes(b"partial sync")
        return raw

    monkeypatch.setattr(Path, "read_bytes", replace_after_read)
    response = client.post("/archive/delete", data={"filename": document.name}, headers=FETCH)
    assert response.status_code == 409 and "confirmation" not in response.json
    assert read(document) == b"partial sync" and sidecar.is_file()


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_deletion_does_not_remove_an_unrelated_xrechnung(client, profile):
    issue(client, profile="xrechnung", buyer_name="Beta", unit_price="777")
    pdf = app.OUTPUT_DIR / SOURCE
    xml = pdf.with_suffix(".xml")
    foreign = xml.read_bytes()
    assert b"Beta" in foreign
    for path in (pdf, xml, pdf.with_suffix(".json")):
        path.unlink()
    issue(client, buyer_name="Alpha", profile=profile)
    xml.write_bytes(foreign)
    before = {p: p.read_bytes() for p in app.OUTPUT_DIR.iterdir() if p.is_file()}
    url = archive_row(client).xpath('.//button[contains(@class,"js-delete")]/@data-url')[0]
    for source in (pdf, xml):
        response = confirmed_post(client, url, data={"filename": source.name}, headers=FETCH)
        assert response.status_code == 409 and response.json["message"]
        assert all(p.read_bytes() == raw for p, raw in before.items())


def test_revision_editor_only_loads_approved_data(client, fast_generation, monkeypatch):
    sync = replacement(client)
    issue(client, buyer_name="Alpha")
    url = begin(client)
    verify = invoice_revisions._verify_files

    def replace_after_verification(*args):
        verify(*args)
        sync()

    monkeypatch.setattr(invoice_revisions, "_verify_files", replace_after_verification)
    response = client.get(url)
    if response.status_code == 200:
        draft = injected(response, "DRAFT")
        assert draft["buyer"]["name"] == "Alpha"
        assert draft["items"][0]["unit_price"] == FORM["unit_price"]
    else:
        assert response.status_code == 409
    assert client.get(url).status_code == 409


@pytest.mark.parametrize("extension", ["pdf", "xml"])
def test_history_download_uses_verified_bytes(client, fast_generation, monkeypatch, extension):
    issue(client, profile="xrechnung")
    original = (app.OUTPUT_DIR / SOURCE).with_suffix("." + extension).read_bytes()
    assert save(client, begin(client), profile="xrechnung", description="Updated").status_code == 200
    history = archive_row(client).xpath('.//a[starts-with(@href, "/archive/versions/")]/@href')[0]
    page = html.fromstring(client.get(history).data)
    url = next(link for link in page.xpath("//a/@href") if urlparse(link).path.endswith("/" + extension))
    read = Path.read_bytes
    reads = []

    def sync_after_read(path):
        raw = read(path)
        if ".versions" in path.parts and path.suffix == "." + extension:
            reads.append(path)
            path.write_bytes(b"replaced after verification")
        return raw

    monkeypatch.setattr(Path, "read_bytes", sync_after_read)
    response = client.get(url)
    assert len(reads) == 1
    assert response.status_code == 200 and response.data == original
    assert client.get(url).status_code == 404


@pytest.mark.parametrize("operation", ["commit", "issue", "retry", "revise", "unchanged", "revision_retry"])
def test_receipt_must_not_link_to_replacement(client, fast_generation, monkeypatch, operation):
    sync = replacement(client)
    if operation not in {"issue", "commit"}:
        issue(client, buyer_name="Alpha")
    revision = operation in {"revise", "unchanged", "revision_retry"}
    if revision:
        editor = begin(client)
        changes = dict(buyer_name="Alpha", description="Updated" if operation != "unchanged" else FORM["description"])
        if operation == "revision_retry":
            assert save(client, editor, **changes).status_code == 200
    # Reused files skip validation status, but still save reviewed customer data.
    if operation == "commit":
        # A replacement before the journal is closed now stops publication.
        module, hook = invoice_archive, "_finish_journal"
    elif operation in {"issue", "revise"}:
        module, hook = app.document_validation, "remember_validation"
    else:
        module, hook = app, "_save_reviewed_customer"
    original = getattr(module, hook)

    def replace_before_result(*args, **kwargs):
        result = original(*args, **kwargs)
        sync()
        return result

    monkeypatch.setattr(module, hook, replace_before_result)
    if revision:
        response = save(client, editor, **changes)
        assert response.status_code == 200
        page = html.fromstring(response.data)
    else:
        page = issue(client, buyer_name="Alpha")
    assert "Alpha" in page.text_content()
    assert "Beta" in archive_row(client).text_content()
    links = page.xpath('//a[starts-with(@href, "/download/") or starts-with(@href, "/view/")]/@href')
    assert len(links) == 2
    for link in links:
        assert client.get(link).status_code == 409


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_selection_rechecks_revision_after_read(client, fast_generation, monkeypatch, profile):
    sync = replacement(client, profile)
    issue(client, buyer_name="Alpha", profile=profile)
    page = html.fromstring(client.get("/settings/panel").data)
    entries = [json.loads(v) for v in page.xpath('//*[@data-archive-entry]/@value')]
    original = invoice_archive.archive_row_revision
    swapped = False

    def replace_after_check(document, issuer):
        nonlocal swapped
        observed = original(document, issuer)
        if not swapped:
            assert observed == entries[0][2]
            swapped = True
            sync()
        return observed

    monkeypatch.setattr(invoice_archive, "archive_row_revision", replace_after_check)
    response = client.post(page.get_element_by_id("archive-selection").get("action"), json={"entries": entries})
    assert swapped
    assert response.status_code == 409
    assert "Content-Disposition" not in response.headers


@pytest.mark.parametrize("kind", ["download", "view", "preview", "single_csv", "selection", "xml", "zip", "reveal"])
def test_swap_after_first_revision_check(client, fast_generation, monkeypatch, kind):
    profile = "xrechnung" if kind in {"xml", "zip"} else "en16931"
    sync = replacement(client, profile)
    result = issue(client, buyer_name="Alpha", profile=profile)
    monkeypatch.setitem(app.app.config, "DESKTOP", kind == "reveal")
    page = html.fromstring(client.get("/settings/panel").data)
    row = page.xpath('//tr[@class="arch-row"]')[0]
    scan = invoice_archive.archive_documents
    done = False

    def replace_once(*args, **kwargs):
        nonlocal done
        if not done:
            done = True
            sync()
        return scan(*args, **kwargs)

    monkeypatch.setattr(invoice_archive, "archive_documents", replace_once)
    monkeypatch.setattr(app, "reveal_in_finder", lambda path: pytest.fail(f"Revealed {path}"))
    if kind == "selection":
        entries = [json.loads(v) for v in page.xpath('//*[@data-archive-entry]/@value')]
        response = client.post(page.get_element_by_id("archive-selection").get("action"), json={"entries": entries})
    elif kind == "reveal":
        response = client.post(row.xpath('.//button[contains(@class, "reveal-btn")]/@data-url')[0])
    elif kind == "download":
        response = client.get(row.xpath('.//a[starts-with(@href,"/download/")]/@href')[0])
    elif kind == "zip":
        response = client.get(result.xpath('//a[starts-with(@href,"/download-zip/")]/@href')[0])
    elif kind in {"view", "preview"}:
        response = client.get(row.get(f"data-{kind}-url"))
    else:
        label = "XML" if kind == "xml" else "CSV"
        response = client.get(row.xpath('.//a[text()=$label]/@href', label=label)[0])
    assert done
    assert response.status_code == 409
    assert "Content-Disposition" not in response.headers
