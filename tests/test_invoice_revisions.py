"""Explicit unsent confirmation, immutable versions and interrupted replacement."""
import json
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from helpers import confirmed_post, export_invoice, set_archived_bank_reference
from lxml import html
from test_issuer_profiles import FORM, SELLER, YEAR, add_issuer
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app as appmod
import invoice_archive as archive
import invoice_design as design
import invoice_revisions as revisions
from invoice_core import account_key, seller_accounts

SOURCE = f"Invoice_{FORM['number']}.pdf"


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
    for name in ("issuer", "seller_revision", "design_revision", "revision_ticket"):
        fields[name] = page.xpath(f'//*[@id="invoice-form"]/input[@name="{name}"]/@value')[0]
    output_scope = page.xpath('//*[@id="invoice-form"]/input[@name="output_scope"]/@value')
    if output_scope:
        fields["output_scope"] = output_scope[0]
    return confirmed_post(client, "/generate", data=fields)


def files(directory):
    return {p.relative_to(directory): p.read_bytes() for p in directory.rglob("*") if p.is_file()}


def export_legacy_bank(client, seller, selected, legacy):
    appmod.save_seller(seller)
    assert export_invoice(client, data=dict(FORM, bank_account=selected)).status_code == 200
    set_archived_bank_reference(appmod.OUTPUT_DIR / SOURCE, legacy)


@pytest.mark.parametrize("legacy", ["1", 1, "de89 3704 0044 0532 0130 00"], ids=["index", "integer", "iban"])
def test_legacy_bank_retry_and_unchanged_revision_reuse_original_files(client, fast_generation, legacy):
    seller = dict(SELLER, accounts=[dict(iban="DE89370400440532013000", bank_name="Second")])
    selected = account_key(seller_accounts(seller)[1])
    export_legacy_bank(client, seller, selected, legacy)
    before = files(appmod.OUTPUT_DIR)
    assert export_invoice(client, data=dict(FORM, bank_account=selected)).status_code == 200
    assert save(client, begin(client), bank_account=selected).status_code == 200
    assert not revisions.versions(appmod.OUTPUT_DIR, SOURCE)
    assert files(appmod.OUTPUT_DIR) == before


def test_legacy_bank_zero_without_accounts_still_means_no_bank(client, fast_generation):
    seller = dict(SELLER, iban="", bic="", bank_name="", account_name="")
    export_legacy_bank(client, seller, "", 0)
    before = files(appmod.OUTPUT_DIR)
    assert save(client, begin(client), bank_account="").status_code == 200
    assert files(appmod.OUTPUT_DIR) == before


def test_legacy_bank_retry_still_requires_exact_receipt(client, fast_generation):
    selected = account_key(seller_accounts(SELLER)[0])
    export_legacy_bank(client, SELLER, selected, "0")
    path = (appmod.OUTPUT_DIR / SOURCE).with_suffix(".json")
    record = json.loads(path.read_bytes())
    record["invoice"]["bank_account"] = 0  # Same bank, but the original receipt covers a string.
    path.write_bytes(archive.canonical(record))
    before = files(appmod.OUTPUT_DIR)
    assert export_invoice(client, data=dict(FORM, bank_account=selected)).status_code == 409
    assert files(appmod.OUTPUT_DIR) == before


@pytest.mark.parametrize("legacy", ["1", "0123 4567", "00000001", ""])
def test_changed_or_ambiguous_legacy_bank_requires_real_revision(client, fast_generation, legacy):
    first = dict(kind="intl", account_number="01234567", routing="000000001", swift="AAAAUS01")
    second = dict(first, routing="000000002", swift="BBBBUS02")
    seller = dict(SELLER, iban="", bic="", accounts=[first, second])
    new_key, old_key = map(account_key, seller_accounts(seller))
    export_legacy_bank(client, seller, old_key, legacy)
    before = files(appmod.OUTPUT_DIR)
    assert export_invoice(client, data=dict(FORM, bank_account=new_key)).status_code == 409
    assert files(appmod.OUTPUT_DIR) == before
    assert save(client, begin(client), bank_account=new_key).status_code == 200
    assert len(revisions.versions(appmod.OUTPUT_DIR, SOURCE)) == 1
    record = json.loads((appmod.OUTPUT_DIR / SOURCE).with_suffix(".json").read_bytes())
    assert record["invoice"]["bank_account"] == new_key


def export_previous_design(client, monkeypatch, old, profile):
    with monkeypatch.context() as patch:
        patch.setattr(design, "assigned_settings", lambda state, issuer: dict(old))
        assert export_invoice(client, data=dict(FORM, profile=profile)).status_code == 200
    assert json.loads((appmod.OUTPUT_DIR / SOURCE).with_suffix(".json").read_bytes())["invoice"]["design"] == old
    return old


def export_151(client, monkeypatch, settings, profile):
    # 1.5.1 predates the new footer options and date labels.
    old = {key: value for key, value in settings.items()
           if key not in {"footer_version", "page_footer_bank_align", "page_footer_bank_labels", "date_labels"}}
    return export_previous_design(client, monkeypatch, old, profile)


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_160_klar_reuses_original_until_date_labels_are_selected(client, fast_generation, monkeypatch, profile):
    old = dict(design.LEGACY_BUNDLED["clear-v2"])
    del old["date_labels"]
    path = appmod.DATA_DIR / design.FILE_NAME
    state = {"version": 1, "templates": {}, "assignments": {"default": "clear-v2"}}
    appmod._write_json(path, state)
    export_previous_design(client, monkeypatch, old, profile)
    before = files(appmod.OUTPUT_DIR)
    assert export_invoice(client, data=dict(FORM, profile=profile)).status_code == 200
    assert save(client, begin(client), profile=profile).status_code == 200
    assert files(appmod.OUTPUT_DIR) == before
    assert not revisions.versions(appmod.OUTPUT_DIR, SOURCE)
    state["assignments"]["default"] = "clear-v3"
    appmod._write_json(path, state)
    assert export_invoice(client, data=dict(FORM, profile=profile)).status_code == 409
    assert files(appmod.OUTPUT_DIR) == before
    assert save(client, begin(client), profile=profile).status_code == 200
    assert len(revisions.versions(appmod.OUTPUT_DIR, SOURCE)) == 1
    record = json.loads((appmod.OUTPUT_DIR / SOURCE).with_suffix(".json").read_bytes())
    assert record["invoice"]["design"] == old | {"date_labels": "on"}


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
@pytest.mark.parametrize("preset", ["clear-v1", "editorial-v1", "compact-v1", "custom", "compact-closing"])
def test_151_design_retry_and_unchanged_revision_reuse_original_files(client, fast_generation, monkeypatch, preset, profile):
    settings = design.LEGACY_BUNDLED.get(preset, design.DEFAULT | {"accent": "#423393"})
    if preset == "compact-closing":
        settings = settings | {"footer": "compact"}
    old = export_151(client, monkeypatch, settings, profile)
    if preset in design.LEGACY_BUNDLED:
        templates, assigned = {}, preset
    else:
        assigned = "c" * 32
        templates = {assigned: {"name": "Custom", "settings": old}}
    appmod._write_json(appmod.DATA_DIR / design.FILE_NAME, {
        "version": 1, "templates": templates, "assignments": {"default": assigned},
    })
    before = files(appmod.OUTPUT_DIR)
    assert export_invoice(client, data=dict(FORM, profile=profile)).status_code == 200
    assert save(client, begin(client), profile=profile).status_code == 200
    assert files(appmod.OUTPUT_DIR) == before
    assert not revisions.versions(appmod.OUTPUT_DIR, SOURCE)


@pytest.mark.parametrize("change", [{"footer_version": "2"}, {"page_footer_bank_align": "left"},
                                    {"page_footer_bank_labels": "on"}, {"date_labels": "on"}, {"accent": "#abcd01"}])
def test_151_design_change_still_conflicts_and_creates_a_real_revision(client, fast_generation, monkeypatch, change):
    settings = design.LEGACY_BUNDLED["clear-v1"]
    export_151(client, monkeypatch, settings, "en16931")
    updated = settings | change
    monkeypatch.setattr(design, "assigned_settings", lambda state, issuer: dict(updated))
    before = files(appmod.OUTPUT_DIR)
    assert export_invoice(client, data=FORM).status_code == 409
    assert files(appmod.OUTPUT_DIR) == before
    assert save(client, begin(client)).status_code == 200
    assert len(revisions.versions(appmod.OUTPUT_DIR, SOURCE)) == 1
    record = json.loads((appmod.OUTPUT_DIR / SOURCE).with_suffix(".json").read_bytes())
    assert record["invoice"]["design"] == updated
    assert export_invoice(client, data=FORM).status_code == 200


@pytest.mark.parametrize("suffix", [".pdf", ".xml", ".json"])
def test_151_design_retry_still_verifies_archive_files(client, fast_generation, monkeypatch, suffix):
    export_151(client, monkeypatch, design.LEGACY_BUNDLED["clear-v1"], "xrechnung")
    appmod._write_json(appmod.DATA_DIR / design.FILE_NAME, {
        "version": 1, "templates": {}, "assignments": {"default": "clear-v1"},
    })
    path = (appmod.OUTPUT_DIR / SOURCE).with_suffix(suffix)
    if suffix == ".json":
        record = json.loads(path.read_bytes())
        record["invoice"]["design"]["accent"] = "#000000"
        path.write_bytes(archive.canonical(record))
    else:
        path.write_bytes(path.read_bytes() + b"changed")
    before = files(appmod.OUTPUT_DIR)
    assert export_invoice(client, data=dict(FORM, profile="xrechnung")).status_code == 409
    assert files(appmod.OUTPUT_DIR) == before


@pytest.mark.parametrize("first,second,prefix", [("de", "en", "Rechnung"), ("en", "de", "Invoice")])
def test_revision_and_retry_keep_original_filename_after_language_change(
        client, fast_generation, first, second, prefix):
    source = f"{prefix}_{FORM['number']}.pdf"
    assert export_invoice(client, data=dict(FORM, language=first)).status_code == 200
    assert save(client, begin(client, source=source), language=second).status_code == 200
    # Older English invoices also have a German filename. A retry must reuse it.
    before = files(appmod.OUTPUT_DIR)
    response = export_invoice(client, data=dict(FORM, language=second))
    assert response.status_code == 200 and f"/download/{source}" in response.text
    assert files(appmod.OUTPUT_DIR) == before
    assert len(revisions.versions(appmod.OUTPUT_DIR, source)) == 1
    assert save(client, begin(client, source=source), language=second, description="Revised").status_code == 200
    assert len(revisions.versions(appmod.OUTPUT_DIR, source)) == 2


def test_unchecked_confirmation_starts_correction_and_never_grants_revision(client, fast_generation):
    assert export_invoice(client, data=FORM).status_code == 200
    before = files(appmod.DATA_DIR)
    destination = begin(client, acknowledged=False)
    query = parse_qs(urlparse(destination).query)
    assert query.pop("scope") == [appmod.issuer_scope()]
    assert query.pop("archive_revision")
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
    assert page.get_element_by_id("change-submit-button").text_content() == "Bearbeiten"
    assert page.get_element_by_id("change-acknowledged").get("required") is not None
    form = page.get_element_by_id("change-submit-form" if checked else "change-alternative-form")
    fields = {field.get("name"): field.get("value") for field in form.xpath('.//input[@type="hidden"]')}
    assert fields['filename'] == SOURCE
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
    displace = revisions._displace

    def interrupt(target, checksum):
        if str(target) == str(appmod.OUTPUT_DIR / SOURCE):
            raise OSError("Simulated interruption before PDF publication")
        return displace(target, checksum)

    with monkeypatch.context() as patch:
        patch.setattr(revisions, "_displace", interrupt)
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


@pytest.mark.parametrize("extension", ["json", "pdf", "xml"])
@pytest.mark.parametrize("written_bytes", [0, 10])
def test_partial_publication_recovers_and_allows_further_exports(client, fast_generation, monkeypatch,
                                                               extension, written_bytes):
    profile = "xrechnung" if extension == "xml" else "en16931"
    assert export_invoice(client, data=dict(FORM, profile=profile)).status_code == 200
    before = files(appmod.OUTPUT_DIR)
    seller_before = appmod.SELLER_FILE.read_bytes()
    url = begin(client)
    scratch = appmod.OUTPUT_DIR / ".archive-pending" / (Path(SOURCE).stem + "." + extension + ".publish")
    write = revisions._write

    def interrupt(path, content):
        if path == scratch:
            path.write_bytes(content[:written_bytes])
            raise OSError("Disk full while copying publication file")
        return write(path, content)

    with monkeypatch.context() as patch:
        patch.setattr(revisions, "_write", interrupt)
        assert save(client, url, profile=profile, description="Recovered revision").status_code == 409
    assert scratch.stat().st_size == written_bytes
    assert archive.archive_documents(appmod.OUTPUT_DIR) == []
    # Retry the same approved operation through the application, not a repair tool.
    assert save(client, url, profile=profile, description="Recovered revision").status_code == 200
    assert not scratch.parent.exists()
    assert appmod.SELLER_FILE.read_bytes() == seller_before
    history = revisions.versions(appmod.OUTPUT_DIR, SOURCE)
    assert len(history) == 1
    original = appmod.OUTPUT_DIR / ".versions" / Path(SOURCE).stem / history[0]["id"]
    for name, content in before.items():
        if not str(name).endswith(".validation"):
            assert (original / name).read_bytes() == content
    current, _ = revisions.snapshot(appmod.OUTPUT_DIR, SOURCE, "default")
    assert current["items"][0]["description"] == "Recovered revision"
    assert export_invoice(client, data=dict(FORM, number=f"{YEAR}-012")).status_code == 200
    assert len(archive.archive_documents(appmod.OUTPUT_DIR)) == 2


@pytest.mark.parametrize("conflict", ["staged", "original", "history", "scratch_symlink", "scratch_directory",
                                      "scratch_replaced"])
def test_partial_publication_never_repairs_authoritative_or_linked_files(client, fast_generation, monkeypatch,
                                                                      tmp_path, conflict):
    export_invoice(client, data=FORM)
    url = begin(client)
    scratch = appmod.OUTPUT_DIR / ".archive-pending" / (Path(SOURCE).stem + ".json.publish")
    write = revisions._write

    def interrupt(path, content):
        if path == scratch:
            path.write_bytes(content[:10])
            raise OSError("Interrupted publication")
        return write(path, content)

    with monkeypatch.context() as patch:
        patch.setattr(revisions, "_write", interrupt)
        assert save(client, url, description="Revised").status_code == 409
    if conflict == "staged":
        (scratch.parent / SOURCE).write_bytes(b"Changed staged invoice")
    elif conflict == "original":
        (appmod.OUTPUT_DIR / SOURCE).write_bytes(b"Changed current invoice")
    elif conflict == "history":
        history = revisions.versions(appmod.OUTPUT_DIR, SOURCE)[0]
        revisions.version_file(appmod.OUTPUT_DIR, SOURCE, history["id"], "pdf").write_bytes(b"Changed original")
    elif conflict == "scratch_replaced":
        scratch.write_bytes(b"Unrelated file")
    else:
        scratch.unlink()
        if conflict == "scratch_symlink":
            target = tmp_path / "outside"
            target.write_bytes(b"Unrelated file")
            try:
                scratch.symlink_to(target)
            except OSError:
                pytest.skip("Symlinks require privileges on some Windows runners")
        else:
            scratch.mkdir()
    before = files(tmp_path)
    with archive.data_lock(appmod.DATA_DIR), pytest.raises(archive.ArchiveError):
        archive.recover_archive(appmod.OUTPUT_DIR, appmod.SELLER_FILE)
    assert files(tmp_path) == before
    assert scratch.parent.exists()


@pytest.mark.parametrize("old_profile,new_profile", [("xrechnung", "en16931"), ("en16931", "xrechnung")])
def test_interrupted_format_change_hides_all_invoice_documents(client, fast_generation, monkeypatch,
                                                             old_profile, new_profile):
    assert export_invoice(client, data=dict(FORM, profile=old_profile)).status_code == 200
    original = files(appmod.OUTPUT_DIR)
    other = f"Invoice_{YEAR}-012.pdf"
    assert export_invoice(client, data=dict(FORM, number=f"{YEAR}-012")).status_code == 200
    seller_before = appmod.SELLER_FILE.read_bytes()
    url = begin(client)
    displace = revisions._displace
    blocked = (appmod.OUTPUT_DIR / SOURCE).with_suffix(".xml" if old_profile == "xrechnung" else ".pdf")

    def interrupt(target, checksum):
        if target == blocked:
            raise OSError("Interrupted format change")
        return displace(target, checksum)

    with monkeypatch.context() as patch:
        patch.setattr(revisions, "_displace", interrupt)
        assert save(client, url, profile=new_profile, unit_price="250").status_code == 409
    current = json.loads((appmod.OUTPUT_DIR / SOURCE).with_suffix(".json").read_bytes())
    assert current["invoice"]["profile"] == new_profile
    assert float(current["items"][0]["unit_price"]) == 250
    assert (appmod.OUTPUT_DIR / SOURCE).with_suffix(".xml").exists()
    assert [p.name for p in archive.archive_documents(appmod.OUTPUT_DIR)] == [other]
    page = html.fromstring(client.get("/settings/panel?year=all").data)
    assert len(page.xpath('//tr[@class="arch-row"]')) == 1
    before_reads = files(appmod.DATA_DIR)
    for extension in ("pdf", "xml"):
        filename = Path(SOURCE).with_suffix("." + extension).name
        for route in ("download", "view", "archive/preview"):
            assert client.get(f"/{route}/{filename}").status_code == 409
        assert client.post(f"/reveal/{filename}").status_code == 409
    assert client.get(f"/download-zip/{SOURCE}").status_code == 409
    assert files(appmod.DATA_DIR) == before_reads
    with archive.data_lock(appmod.DATA_DIR):
        archive.recover_archive(appmod.OUTPUT_DIR, appmod.SELLER_FILE)
    assert {p.name for p in archive.archive_documents(appmod.OUTPUT_DIR)} == {SOURCE, other}
    assert appmod.SELLER_FILE.read_bytes() == seller_before
    revisions.snapshot(appmod.OUTPUT_DIR, SOURCE, "default")
    assert (appmod.OUTPUT_DIR / SOURCE).with_suffix(".xml").exists() == (new_profile == "xrechnung")
    history = revisions.versions(appmod.OUTPUT_DIR, SOURCE)[0]
    folder = appmod.OUTPUT_DIR / ".versions" / Path(SOURCE).stem / history["id"]
    for name, content in original.items():
        if not str(name).endswith(".validation"):
            assert (folder / name).read_bytes() == content


@pytest.mark.parametrize("platform", ["darwin", "win32"])
@pytest.mark.parametrize("lang", ["de", "en"])
def test_desktop_history_reveals_exact_old_pdf_and_xml(client, fast_generation, monkeypatch, platform, lang):
    export_invoice(client, data=dict(FORM, profile="xrechnung"))
    before = files(appmod.OUTPUT_DIR)
    assert save(client, begin(client), profile="xrechnung", description="Revised").status_code == 200
    history = revisions.versions(appmod.OUTPUT_DIR, SOURCE)[0]
    monkeypatch.setitem(appmod.app.config, "DESKTOP", True)
    monkeypatch.setattr(appmod, "sys", SimpleNamespace(platform=platform))
    calls = []
    monkeypatch.setattr("subprocess.run", lambda args, **kwargs: calls.append(Path(args[2])))
    monkeypatch.setattr("desktop_platform.reveal_windows_file", lambda path: calls.append(path))
    client.set_cookie("lang", lang)
    page = html.fromstring(client.get(f"/archive/versions/{SOURCE}").data)
    buttons = page.xpath('//button[@class="reveal-btn"]')
    assert len(buttons) == 2
    assert not page.xpath('//a[contains(@href, "/archive/versions/")]')
    assert page.xpath('//script[contains(@src, "archive_versions.js")]')
    label = ("Im Finder zeigen" if platform == "darwin" else "Im Explorer zeigen") if lang == "de" else (
        "Show in Finder" if platform == "darwin" else "Show in Explorer")
    for button in buttons:
        assert label in button.text_content()
        url = button.get("data-url")
        assert parse_qs(urlparse(url).query)["issuer"] == ["default"]
        assert client.get(url).status_code == 405
        assert client.post(url, headers={"Origin": "https://unrelated.example"}).status_code == 403
        response = client.post(url)
        assert response.status_code == 200 and response.json == {"ok": True}
    expected = [revisions.version_file(appmod.OUTPUT_DIR, SOURCE, history["id"], ext) for ext in ("pdf", "xml")]
    assert calls == expected
    for path in calls:
        assert path.read_bytes() == before[Path(path.name)]


def test_history_reveal_reports_failure_and_supports_retired_issuers(client, fast_generation, monkeypatch):
    export_invoice(client, data=FORM)
    assert save(client, begin(client), description="Revised").status_code == 200
    history = revisions.versions(appmod.OUTPUT_DIR, SOURCE)[0]
    url = f"/archive/versions/{SOURCE}/{history['id']}/pdf/reveal?issuer=default"
    monkeypatch.setattr(appmod, "reveal_in_finder", lambda path: False)
    response = client.post(url)
    assert response.status_code == 503 and response.json == {"ok": False}
    add_issuer(client)
    seller = json.loads(appmod.SELLER_FILE.read_bytes())
    appmod.SELLER_FILE.write_text(json.dumps(dict(seller, _deleted=True)))
    monkeypatch.setattr(appmod, "reveal_in_finder", lambda path: True)
    assert client.post(url).json == {"ok": True}


@pytest.mark.parametrize("invalid", ["version", "extension", "tampered", "issuer", "symlink"])
def test_history_reveal_rejects_invalid_files_without_opening_them(client, fast_generation, monkeypatch, tmp_path, invalid):
    export_invoice(client, data=FORM)
    assert save(client, begin(client), description="Revised").status_code == 200
    history = revisions.versions(appmod.OUTPUT_DIR, SOURCE)[0]
    version, extension, issuer = history["id"], "pdf", "default"
    path = revisions.version_file(appmod.OUTPUT_DIR, SOURCE, version, extension)
    if invalid == "version":
        version = "invalid"
    elif invalid == "extension":
        extension = "json"
    elif invalid == "tampered":
        path.write_bytes(b"Changed historical invoice")
    elif invalid == "issuer":
        issuer, _ = add_issuer(client)
    else:
        target = tmp_path / "outside.pdf"
        target.write_bytes(path.read_bytes())
        path.unlink()
        try:
            path.symlink_to(target)
        except OSError:
            pytest.skip("Symlinks require privileges on some Windows runners")
    calls = []
    monkeypatch.setattr(appmod, "reveal_in_finder", lambda path: calls.append(path))
    response = client.post(f"/archive/versions/{SOURCE}/{version}/{extension}/reveal", query_string={"issuer": issuer})
    assert response.status_code == 404
    assert calls == []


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
    displace = revisions._displace

    def interrupt(target, checksum):
        if str(target) == str(appmod.OUTPUT_DIR / SOURCE):
            raise OSError("Interrupted")
        return displace(target, checksum)

    with monkeypatch.context() as patch:
        patch.setattr(revisions, "_displace", interrupt)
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
        assert query.pop("scope") == [appmod.issuer_scope()]
        assert query.pop("archive_revision")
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
