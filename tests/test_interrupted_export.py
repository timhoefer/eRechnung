"""A profile changed after one file was linked. Only the exact reviewed job may resume."""
import json
from urllib.parse import parse_qs, urlparse

import pytest
from helpers import confirmed_post, export_invoice
from lxml import html
from test_browser_workflows import browser as browser
from test_browser_workflows import live_page as live_page
from test_browser_workflows import open_editor
from test_invoice_revisions import begin
from test_issuer_profiles import FORM, SELLER, YEAR, add_issuer
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app
import invoice_archive as archive


def interrupt(client, monkeypatch, profile="en16931", after=".json"):
    link = archive._link_or_copy_checked

    def change_profile(src, dst, checksum, **kwargs):
        link(src, dst, checksum, **kwargs)
        if dst.suffix == after:
            app.save_seller(dict(SELLER, city="Bonn"))

    with monkeypatch.context() as patch:
        patch.setattr(archive, "_link_or_copy_checked", change_profile)
        result = export_invoice(client, data=dict(FORM, profile=profile))
    assert result.status_code == 409
    assert html.fromstring(result.data).get_element_by_id("export-recovery") is not None
    pending = app.OUTPUT_DIR / ".archive-pending"
    assert pending.is_dir()
    return pending


def review(client, fields):
    response = client.post("/generate", data=fields)
    assert response.status_code == 428
    page = html.fromstring(response.data)
    assert FORM["number"] in page.text_content() and "Bonn" in page.text_content()
    return page.xpath('//input[@name="_change_confirmation"]/@value')[0]


@pytest.mark.parametrize("profile,after", [
    ("en16931", ".json"), ("xrechnung", ".json"), ("xrechnung", ".xml"), ("en16931", ".pdf"),
])
def test_changed_profile_requires_review_and_preserves_receipt(client, monkeypatch, fast_generation, profile, after):
    pending = interrupt(client, monkeypatch, profile, after)
    originals = {p.name: p.read_bytes() for p in pending.iterdir() if p.name != "manifest.json"}
    if after == ".json":
        assert not list(app.OUTPUT_DIR.glob("*.pdf")) and not list(app.OUTPUT_DIR.glob("*.xml"))
    assert app.load_seller()["city"] == "Bonn"
    assert client.get("/").status_code == 200 and pending.exists()
    fields = dict(FORM, number=f"{YEAR}-013", buyer_name="New Customer")
    token = review(client, fields)
    assert pending.exists()
    # A second profile change must invalidate the previous approval.
    app.save_seller(dict(SELLER, city="Bonn", postcode="53111", last_invoice_number=f"{YEAR}-012"))
    token = review(client, dict(fields, _change_confirmation=token))
    assert pending.exists()
    retry = dict(fields, _change_confirmation=token)
    result = client.post("/generate", data=retry)
    assert result.status_code == 409
    assert "export-recovered" in result.text and "New Customer" in result.text
    assert not pending.exists()
    assert app.load_seller() == dict(SELLER, city="Bonn", postcode="53111", last_invoice_number=f"{YEAR}-012")
    assert not app.load_customers()
    assert {p.name: p.read_bytes() for p in app.OUTPUT_DIR.iterdir() if p.is_file()} == originals
    assert client.post("/generate", data=retry).status_code == 409
    assert len(list(app.OUTPUT_DIR.glob("*.pdf"))) == 1
    assert export_invoice(client, data=fields).status_code == 200
    assert len(list(app.OUTPUT_DIR.glob("*.pdf"))) == 2
    assert app.load_seller()["city"] == "Bonn"


def test_profile_approval_does_not_authorize_another_invoice(client, monkeypatch, fast_generation):
    pending = interrupt(client, monkeypatch)
    fields = dict(FORM, number="OTHER", _review_pending="1")
    token = review(client, fields)
    path = next(pending.glob("*.pdf"))
    path.write_bytes(b"Changed after review")
    response = client.post("/generate", data=dict(fields, _change_confirmation=token))
    assert response.status_code == 409
    assert pending.exists() and not list(app.OUTPUT_DIR.glob("*.pdf"))
    assert app.load_seller() == dict(SELLER, city="Bonn")


def test_recover_from_editor_without_exporting_unsaved_changes(client, live_page, monkeypatch, fast_generation):
    from playwright.sync_api import expect

    pending = interrupt(client, monkeypatch)
    page = open_editor(live_page)
    review_button = page.locator("#export-recovery button")
    expect(review_button).to_be_visible()
    page.locator("#invoice-number").fill("DRAFT-ONLY")
    page.locator('[name="due_date"]').fill("2031-04-04")
    page.locator("#doc_type").select_option("381")
    page.locator("#master-data").evaluate("(el) => {el.open = true;}")
    city = page.locator('#settings-form [name="city"]')
    with page.expect_response("**/settings/autosave*") as autosave:
        city.fill("Köln")
    assert autosave.value.status == 409
    expect(page.locator("#master-conflict")).to_be_hidden()
    # This many lines would exceed the multipart limit on /generate.
    page.locator("#items").evaluate("""items => {
        for (let i = 1; i < 120; i++) items.append(items.firstElementChild.cloneNode(true));
    }""")
    review_button.click()
    page.locator('#change-confirmation [value="cancel"]').click()
    expect(review_button).to_be_enabled()
    expect(city).to_have_value("Köln")
    assert pending.exists()
    review_button.click()
    expect(page.locator("#change-confirm-button")).to_be_visible()
    assert pending.exists()
    page.locator("#change-confirm-button").click()
    expect(page.locator("#export-recovered")).to_contain_text(FORM["number"])
    assert page.evaluate("number => referencesByNumber.has(number)", FORM["number"])
    expect(page.locator("#invoice-number")).to_have_value("DRAFT-ONLY")
    page.locator("#doc_type").select_option("380")
    expect(page.locator('[name="due_date"]')).to_have_value("2031-04-04")
    expect(city).to_have_value("Köln")
    assert not pending.exists()
    assert app.load_seller()["city"] == "Bonn"
    assert app.load_seller()["last_invoice_number"] == FORM["number"]
    metadata, = app.OUTPUT_DIR.glob("*.json")
    assert json.loads(metadata.read_bytes())["seller"]["city"] == SELLER["city"]
    page.locator('#settings-form [type="submit"]').click()
    with page.expect_response(lambda r: "/settings/autosave" in r.url and r.ok):
        page.locator("#change-confirm-button").click()
    assert app.load_seller()["city"] == "Köln"
    assert app.load_seller()["last_invoice_number"] == FORM["number"]


def test_restore_profile_before_reviewing_interrupted_export(client, monkeypatch, fast_generation):
    add_issuer(client)
    pending = interrupt(client, monkeypatch)
    app.save_seller(dict(app.load_seller(), _deleted=True))
    response = confirmed_post(client, "/issuers/restore", data={"issuer": "default", "confirm": "restore"})
    assert response.status_code == 302 and pending.exists()
    assert not app.load_seller().get("_deleted") and not list(app.OUTPUT_DIR.glob("*.pdf"))
    fields = dict(FORM, issuer="default", _review_pending="1")
    token = review(client, fields)
    assert client.post("/generate", data=dict(fields, _change_confirmation=token)).status_code == 200
    assert not pending.exists() and app.load_seller()["city"] == "Bonn"


def test_review_does_not_report_success_if_link_fails(client, monkeypatch, fast_generation):
    pending = interrupt(client, monkeypatch)
    fields = dict(FORM, _review_pending="1")
    token = review(client, fields)

    def fail_link(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(archive, "_link_or_copy_checked", fail_link)
    result = client.post("/generate", data=dict(fields, _change_confirmation=token))
    assert result.status_code == 409 and "export-recovered" not in result.text
    assert "export-recovery" in result.text and pending.exists()
    assert not list(app.OUTPUT_DIR.glob("*.pdf"))


@pytest.mark.parametrize("revision", [False, True])
def test_review_preserves_original_context_when_cancelled(client, monkeypatch, fast_generation, revision):
    number = f"{YEAR}-009"
    source = f"Invoice_{number}.pdf"
    assert export_invoice(client, data=dict(FORM, number=number)).status_code == 200
    if revision:
        context = {"revision_ticket": parse_qs(urlparse(begin(client, source=source)).query)["revision_ticket"][0]}
    else:
        context = {"correction_source": source, "doc_type": "384"}
    pending = interrupt(client, monkeypatch)
    fields = dict(FORM, _review_pending="1", **context)
    response = client.post("/generate", data=fields)
    assert response.status_code == 428
    page = html.fromstring(response.data)
    back = page.xpath('//input[@name="back"]/@value')[0]
    query = parse_qs(urlparse(back).query)
    assert all(query[key] == [value] for key, value in context.items())
    assert page.get_element_by_id("change-cancel-form").get("data-draft-key").endswith(next(iter(context.values())))
    result = client.post("/generate", data=dict(fields, _restore_draft="1"))
    assert result.status_code == 200 and pending.exists()
    assert len(list(app.OUTPUT_DIR.glob("*.pdf"))) == 1
