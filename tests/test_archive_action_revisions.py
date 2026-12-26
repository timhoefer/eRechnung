"""Old UI links must not resolve another invoice with the same filename."""
import json
from urllib.parse import parse_qs, urlparse

import pytest
from helpers import configure_test_store, confirmed_post, export_invoice
from lxml import html
from test_invoice_revisions import SOURCE, begin, save
from test_issuer_profiles import FORM, SELLER
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app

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
    issue(client, buyer_name="Replacement", unit_price="1500")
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
    verify = app.verify_csv_inventory

    def replace_before_pagination(*args):
        path = (app.OUTPUT_DIR / SOURCE).with_suffix(".json")
        data = json.loads(path.read_bytes())
        data["buyer"]["name"] = "New customer from sync"
        app._write_json(path, data)
        return verify(*args)

    with monkeypatch.context() as patch:
        patch.setattr(app, "verify_csv_inventory", replace_before_pagination)
        row = archive_row(client)
    assert FORM["buyer_name"] in row.text_content()
    assert client.get(reference).status_code == 409
    assert client.get(row.get("data-view-url")).status_code == 409
    assert client.get(archive_row(client).get("data-view-url")).status_code == 200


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
