"""Edits belong to the folder where the form was opened, even in a second tab."""
import pytest
from lxml import html
from test_browser_workflows import browser as browser
from test_browser_workflows import live_page as live_page
from test_browser_workflows import open_editor
from test_issuer_profiles import FORM, SELLER
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app


def _invoice_form(tab):
    page = html.fromstring(tab.get("/").data)
    form = page.get_element_by_id("invoice-form")
    return form.action, {
        field.name: field.value for field in form.xpath('./input[@type="hidden"][@name]')
    }


def _reconnect(tab, tmp_path, seller):
    app.DATA_DIR.rename(tmp_path / "offline")
    target = tmp_path / "other"
    (target / "output").mkdir(parents=True)
    app._write_json(target / "seller.json", seller)
    assert tab.post("/data-dir/reconnect", data={"data_dir": str(target)}).status_code == 303
    return target


def test_stale_invoice_with_identical_seller_cannot_publish(client, tmp_path, fast_generation):
    tab = app.app.test_client()
    url, draft = _invoice_form(tab)
    target = _reconnect(client, tmp_path, SELLER)
    # Reloading in a different tab sharing the browser session must not rebind the old form.
    current_url, current = _invoice_form(tab)
    response = tab.post(url, data={**draft, **FORM})
    assert response.status_code == 409
    assert not list((target / "output").iterdir())
    assert not (target / "customers.json").exists()
    assert app.load_seller() == SELLER
    assert tab.post(current_url, data={**current, **FORM}).status_code == 200


@pytest.mark.parametrize("endpoint", [
    "/customers/autosave", "/customers/save", "/customers/items/save", "/customers/delete",
    "/settings", "/settings/autosave", "/issuers/create", "/issuers/default",
    "/issuers/delete", "/issuers/restore", "/data-dir",
])
def test_stale_writes_rejected_before_changes_or_confirmation(client, tmp_path, endpoint):
    tab = app.app.test_client()
    _, draft = _invoice_form(tab)
    seller = dict(SELLER, name="Other Studio")
    target = _reconnect(client, tmp_path, seller)
    fields = {k: v for k, v in FORM.items() if k.startswith("buyer_")}
    fields.update(prev_name=FORM["buyer_name"], issuer="default")
    for form in (fields, dict(fields, data_scope=draft["data_scope"])):
        response = tab.post(endpoint, data=form, headers={"X-Requested-With": "fetch"})
        assert response.status_code == 409
        assert not response.json["ok"] and response.json["message"]
    assert not (target / "customers.json").exists()
    assert app.load_seller() == seller
    assert app.DATA_DIR == target


def test_refreshed_panel_cannot_rebind_an_unrelated_editor(client, tmp_path):
    target = _reconnect(client, tmp_path, SELLER)
    page = html.fromstring(client.get("/settings/panel").data)
    form = page.xpath('//form[@class="datadir-form"]')[0]
    fields = dict(form.form_values())
    assert fields["data_scope"] == app.issuer_scope()
    # The settings pane has new HTML, but the surrounding editor still has the old scope.
    assert client.post(form.action, data=fields).status_code == 409
    assert app.DATA_DIR == target


@pytest.mark.parametrize("endpoint", ["/preview-html", "/preview-pdf", "/preview"])
def test_stale_preview_cannot_mix_issuer_and_draft(client, tmp_path, endpoint):
    tab = app.app.test_client()
    _, draft = _invoice_form(tab)
    _reconnect(client, tmp_path, dict(SELLER, name="Unrelated Studio"))
    response = tab.post(endpoint, data={**draft, **FORM})
    assert response.status_code == 409
    assert "Unrelated Studio" not in response.text


@pytest.mark.parametrize("replace_root", [True, False])
def test_stale_writes_rejected_if_another_archive_takes_the_same_path(client, tmp_path, replace_root):
    tab = app.app.test_client()
    _, draft = _invoice_form(tab)
    if replace_root:
        app.DATA_DIR.rename(tmp_path / "offline")
        app.DATA_DIR.mkdir()
        app._write_json(app.SELLER_FILE, SELLER)
    else:
        app.OUTPUT_DIR.rename(tmp_path / "offline")
    app.OUTPUT_DIR.mkdir()
    fields = {"buyer_name": "Studio Alpha", "data_scope": draft["data_scope"]}
    assert tab.post("/customers/save", data=fields).status_code == 409
    assert not app.CUSTOMERS_FILE.exists()


def test_browser_retains_unsaved_customer_after_reconnect(live_page, client, tmp_path):
    from playwright.sync_api import expect

    app._write_json(app.CUSTOMERS_FILE, [{"name": "Studio Alpha", "country": "DE"}])
    page = open_editor(live_page)
    page.locator('[name="buyer_name"]').fill("Studio Alpha")
    page.locator(".combo-menu:visible .combo-opt").get_by_text("Studio Alpha", exact=True).click()
    expect(page.locator('[name="_customer_identity"]')).to_have_value("Studio Alpha")
    old_scope = app.issuer_scope()
    target = _reconnect(client, tmp_path, SELLER)
    city = page.locator('[name="buyer_city"]')
    with page.expect_response("**/customers/autosave*") as saved:
        city.fill("Berlin")
    assert saved.value.status == 409
    assert saved.value.request.post_data and old_scope in saved.value.request.post_data
    expect(page.locator("#toast")).to_have_text(app.translate("de")["data_dir_changed"])
    expect(city).to_have_value("Berlin")
    assert not (target / "customers.json").exists()
