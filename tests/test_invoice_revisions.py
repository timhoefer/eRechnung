"""Explicit unsent confirmation, immutable versions and interrupted replacement."""
import json
from urllib.parse import parse_qs, urlparse

import pytest
from helpers import confirmed_post, export_invoice
from lxml import html
from test_issuer_profiles import FORM, SELLER, YEAR, add_issuer
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app as appmod
import invoice_archive as archive
import invoice_revisions as revisions

SOURCE = f"Rechnung_{FORM['number']}.pdf"


def begin(client, *, acknowledged=True, issuer="default", source=SOURCE):
    fields = {"issuer": issuer, "filename": source}
    response = client.post("/archive/revise", data=fields, headers={"X-Requested-With": "fetch"})
    assert response.status_code == 428
    challenge = response.json["confirmation"]
    assert challenge["acknowledgement"]
    response = client.post("/archive/revise", data=fields, headers={
        "X-Requested-With": "fetch", "X-Change-Confirmation": challenge["token"],
        "X-Change-Acknowledged": "1" if acknowledged else "0",
    })
    assert response.status_code == 200
    return response.json["url"]


def save(client, editor_url, **updates):
    editor = client.get(editor_url)
    assert editor.status_code == 200
    page = html.fromstring(editor.data)
    fields = dict(FORM, **updates)
    for name in ("issuer", "seller_revision", "revision_ticket"):
        fields[name] = page.xpath(f'//*[@id="invoice-form"]/input[@name="{name}"]/@value')[0]
    return confirmed_post(client, "/generate", data=fields)


def files(directory):
    return {p.relative_to(directory): p.read_bytes() for p in directory.rglob("*") if p.is_file()}


def test_unchecked_confirmation_starts_correction_and_never_grants_revision(client, fast_generation):
    assert export_invoice(client, data=FORM).status_code == 200
    before = files(appmod.DATA_DIR)
    destination = begin(client, acknowledged=False)
    query = parse_qs(urlparse(destination).query)
    assert query == {"issuer": ["default"], "correction_source": [SOURCE], "doc_type": ["384"]}
    page = html.fromstring(client.get(destination).data)
    assert page.xpath('//input[@name="number"]/@value') == [f"{YEAR}-012"]
    assert files(appmod.DATA_DIR) == before


def test_checked_confirmation_preserves_number_dates_original_issuer_and_reference(client, fast_generation):
    export_invoice(client, data=FORM)
    # A later issuer address must not silently change the previous invoice.
    seller = dict(SELLER, address_line="Current studio address", last_invoice_number=f"{YEAR}-020")
    appmod.SELLER_FILE.write_text(json.dumps(seller))
    before = files(appmod.DATA_DIR)
    url = begin(client)
    page = html.fromstring(client.get(url).data)
    assert page.xpath('//input[@name="number" and @readonly]/@value') == [FORM["number"]]
    assert page.xpath('//input[@name="issue_date"]/@value') == [FORM["issue_date"]]
    assert page.xpath('//input[@name="due_date"]/@value') == [FORM["due_date"]]
    assert page.xpath('//*[@id="settings-form"]/fieldset[@disabled]')
    assert page.xpath('//*[@id="settings-form"]//input[@name="address_line"]/@value') == [SELLER["address_line"]]
    assert page.xpath('//*[@id="doc_type"]/option/@value') == ["380"]
    assert files(appmod.DATA_DIR) == before
    assert save(client, url, description="Updated while later numbers exist").status_code == 200
    assert json.loads(appmod.SELLER_FILE.read_bytes())["last_invoice_number"] == f"{YEAR}-020"


@pytest.mark.parametrize("checked", [False, True])
def test_full_page_confirmation_obeys_checkbox_without_javascript(client, fast_generation, checked):
    export_invoice(client, data=FORM)
    response = client.post("/archive/revise", data={"filename": SOURCE})
    page = html.fromstring(response.data)
    assert response.status_code == 428
    assert not page.xpath('//*[@id="change-acknowledged"]/@checked')
    # Without JavaScript the label stays neutral; JS selects the checkbox's action.
    assert "Weiter" in page.get_element_by_id("change-submit-button").text_content()
    assert page.get_element_by_id("change-submit-button").get("data-default") == "Korrektur erstellen"
    fields = {"filename": SOURCE, "_change_confirmation": page.xpath('//input[@name="_change_confirmation"]/@value')[0]}
    if checked:
        fields["_change_acknowledged"] = "1"
    result = client.post("/archive/revise", data=fields)
    assert result.status_code == 303
    assert ("revision_ticket=" if checked else "correction_source=") in result.location


def test_unconfirmed_cancelled_foreign_and_forged_revision_requests_cannot_overwrite(client, fast_generation):
    export_invoice(client, data=FORM)
    before = files(appmod.OUTPUT_DIR)
    fields = {"filename": SOURCE, "_change_acknowledged": "1"}
    first = client.post("/archive/revise", data=fields, headers={"X-Requested-With": "fetch"})
    assert first.status_code == 428
    token = first.json["confirmation"]["token"]
    client.post("/changes/cancel", data={"token": token})
    retry = client.post("/archive/revise", data=fields, headers={"X-Requested-With": "fetch", "X-Change-Confirmation": token})
    assert retry.status_code == 428
    url = begin(client)
    assert appmod.app.test_client().get(url).status_code == 409
    other, _ = add_issuer(client)
    assert client.get(url.replace("issuer=default", f"issuer={other}")).status_code == 409
    query = parse_qs(urlparse(url).query)
    assert client.get("/", query_string={"revision_ticket": query["revision_ticket"][0] + "forged"}).status_code == 409
    assert files(appmod.OUTPUT_DIR) == before


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_regeneration_preserves_old_files_in_history_and_does_not_consume_number(client, profile):
    assert export_invoice(client, data=dict(FORM, profile=profile)).status_code == 200
    before = files(appmod.OUTPUT_DIR)
    seller_before = appmod.SELLER_FILE.read_bytes()
    url = begin(client)
    response = save(client, url, profile=profile, description="Design, typo fixed")
    assert response.status_code == 200 and "Validierung bestanden" in response.get_data(as_text=True)
    assert appmod.SELLER_FILE.read_bytes() == seller_before
    history = revisions.versions(appmod.OUTPUT_DIR, SOURCE)
    assert len(history) == 1 and history[0]["declaration"] == "not_sent_or_booked"
    folder = appmod.OUTPUT_DIR / ".versions" / SOURCE.removesuffix(".pdf") / history[0]["id"]
    for name, old in before.items():
        if not str(name).endswith(".validation"):
            assert (folder / name).read_bytes() == old
    new = json.loads((appmod.OUTPUT_DIR / SOURCE).with_suffix(".json").read_bytes())
    assert new["items"][0]["description"] == "Design, typo fixed"
    assert new["invoice"]["number"] == FORM["number"]
    assert new["invoice"]["issue_date"] == FORM["issue_date"]
    assert len(archive.archive_documents(appmod.OUTPUT_DIR)) == 1
    page = html.fromstring(client.get("/settings/panel").data)
    assert len(page.xpath('//a[contains(@href, "/archive/versions/")]')) == 1
    assert not page.xpath('//button[@data-filename and contains(@class, "js-delete")]')
    history_url = page.xpath('//a[contains(@href, "/archive/versions/")]/@href')[0]
    history_page = html.fromstring(client.get(history_url).data)
    download = history_page.xpath('//a[contains(@href, "/pdf?")]/@href')[0]
    assert client.get(download).data == before[next(p for p in before if str(p) == SOURCE)]
    assert client.post("/archive/delete", data={"filename": SOURCE}).status_code == 409
    snapshot = files(appmod.OUTPUT_DIR)
    again = save(client, url, profile=profile, description="Design, typo fixed")
    assert again.status_code == 200 and "bereits unverändert" in again.get_data(as_text=True)
    assert files(appmod.OUTPUT_DIR) == snapshot
    new_url = begin(client)
    assert save(client, new_url, profile=profile, description="Design, second revision").status_code == 200
    assert len(revisions.versions(appmod.OUTPUT_DIR, SOURCE)) == 2
    assert (folder / SOURCE).read_bytes() == before[next(p for p in before if str(p) == SOURCE)]


def test_changed_original_requires_a_new_confirmation(client, fast_generation):
    export_invoice(client, data=FORM)
    url = begin(client)
    original = appmod.OUTPUT_DIR / SOURCE
    original.write_bytes(original.read_bytes() + b"external change")
    before = files(appmod.OUTPUT_DIR)
    assert client.get(url).status_code == 409
    assert files(appmod.OUTPUT_DIR) == before


def test_interrupted_revision_recovers_without_losing_either_version(client, fast_generation, monkeypatch):
    export_invoice(client, data=FORM)
    before = files(appmod.OUTPUT_DIR)
    url = begin(client)
    replace = revisions.os.replace

    def interrupt(source, target):
        if str(target) == str(appmod.OUTPUT_DIR / SOURCE):
            raise OSError("Simulated interruption before PDF publication")
        return replace(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(revisions.os, "replace", interrupt)
        response = save(client, url, description="Recovered revision")
        assert response.status_code == 409
    assert archive.archive_documents(appmod.OUTPUT_DIR) == []
    with archive.data_lock(appmod.DATA_DIR):
        archive.recover_archive(appmod.OUTPUT_DIR, appmod.SELLER_FILE)
    assert len(archive.archive_documents(appmod.OUTPUT_DIR)) == 1
    assert not (appmod.OUTPUT_DIR / ".archive-pending").exists()
    old = revisions.versions(appmod.OUTPUT_DIR, SOURCE)[0]
    path = revisions.version_file(appmod.OUTPUT_DIR, SOURCE, old["id"], "pdf")
    assert path.read_bytes() == before[next(p for p in before if str(p) == SOURCE)]
    assert "Recovered revision" in (appmod.OUTPUT_DIR / SOURCE).with_suffix(".json").read_text()


def test_history_moves_with_data_folder_and_does_not_become_an_extra_invoice(client, fast_generation, tmp_path):
    export_invoice(client, data=FORM)
    assert save(client, begin(client), description="Revised").status_code == 200
    before = files(appmod.OUTPUT_DIR)
    target = tmp_path / "moved"
    result = confirmed_post(client, "/data-dir", data={"data_dir": str(target)})
    assert result.status_code in {200, 302}
    assert appmod.OUTPUT_DIR == target / "output"
    assert files(appmod.OUTPUT_DIR) == before
    assert len(archive.archive_documents(appmod.OUTPUT_DIR)) == 1


def test_revision_storage_failure_keeps_original_untouched(client, fast_generation, monkeypatch):
    export_invoice(client, data=FORM)
    before = files(appmod.OUTPUT_DIR)
    url = begin(client)
    write = revisions._write

    def fail_backup(path, content):
        if path.name == "version.json":
            raise OSError("Disk full while preserving original")
        return write(path, content)

    monkeypatch.setattr(revisions, "_write", fail_backup)
    assert save(client, url, description="Cannot save").status_code == 409
    assert files(appmod.OUTPUT_DIR) == before


def test_recovery_refuses_conflicting_files_and_keeps_history(client, fast_generation, monkeypatch):
    export_invoice(client, data=FORM)
    url = begin(client)
    replace = revisions.os.replace

    def interrupt(source, target):
        if str(target) == str(appmod.OUTPUT_DIR / SOURCE):
            raise OSError("Interrupted")
        return replace(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(revisions.os, "replace", interrupt)
        assert save(client, url, description="Revised").status_code == 409
    (appmod.OUTPUT_DIR / SOURCE).write_bytes(b"External conflicting version")
    before = files(appmod.OUTPUT_DIR)
    with pytest.raises(archive.ArchiveError, match="changed"):
        archive.recover_archive(appmod.OUTPUT_DIR, appmod.SELLER_FILE)
    assert files(appmod.OUTPUT_DIR) == before


def test_symlink_history_cannot_overwrite_another_folder(client, fast_generation, tmp_path):
    export_invoice(client, data=FORM)
    target = tmp_path / "not-history"
    target.mkdir()
    sentinel = target / "important.txt"
    sentinel.write_text("unchanged")
    url = begin(client)
    try:
        (appmod.OUTPUT_DIR / ".versions").symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("Symlinks require privileges on some Windows runners")
    original = (appmod.OUTPUT_DIR / SOURCE).read_bytes()
    assert save(client, url, description="Must not write through symlink").status_code == 409
    assert sentinel.read_text() == "unchanged"
    assert list(target.iterdir()) == [sentinel]
    assert (appmod.OUTPUT_DIR / SOURCE).read_bytes() == original


def test_reference_picker_links_prefill_full_invoice_and_isolate_issuers(client, fast_generation):
    export_invoice(client, data=dict(FORM, service_start=f"{YEAR}-09-01", service_end=f"{YEAR}-09-30"))
    with appmod.app.test_request_context("/"):
        appmod.g.issuer_id = "default"
        rows = appmod.archived_invoices()
    assert len(rows) == 1
    for kind in ("381", "384"):
        destination = rows[0][kind]
        query = parse_qs(urlparse(destination).query)
        assert query == {"issuer": ["default"], "correction_source": [SOURCE], "doc_type": [kind]}
        page = html.fromstring(client.get(destination).data)
        script = "".join(page.xpath('//script/text()'))
        draft = json.loads(script.split("window.DRAFT = ", 1)[1].split(";", 1)[0])
        assert draft["buyer"]["name"] == FORM["buyer_name"]
        assert draft["items"][0]["description"] == FORM["description"]
        assert draft["invoice"]["service_start"] == f"{YEAR}-09-01"
        assert draft["invoice"]["service_end"] == f"{YEAR}-09-30"
        assert page.xpath('//input[@name="due_date"]/@value') == [FORM["due_date"]]
    other, _ = add_issuer(client)
    page = html.fromstring(client.get("/", query_string={"issuer": other}).data)
    script = "".join(page.xpath('//script/text()'))
    assert "window.REF_INVOICES = [];" in script
