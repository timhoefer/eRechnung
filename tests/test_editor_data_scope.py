"""Edits belong to the folder where the form was opened, even in a second tab."""
import json

import pytest
from helpers import confirmed_post, export_invoice
from lxml import html
from test_browser_workflows import browser as browser
from test_browser_workflows import live_page as live_page
from test_browser_workflows import open_editor
from test_issuer_profiles import FORM, SELLER, add_issuer
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app
import data_directory
import invoice_archive
import invoice_generation


def _invoice_form(tab, issuer="default"):
    page = html.fromstring(tab.get("/", query_string={"issuer": issuer}).data)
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


@pytest.mark.parametrize("secondary", [False, True])
@pytest.mark.parametrize("when", ["before_submit", "render", "archive"])
def test_replaced_output_cannot_reuse_a_number(client, fast_generation, tmp_path, monkeypatch, secondary, when):
    issuer, root = add_issuer(client) if secondary else ("default", app.DATA_DIR)
    app._write_json(root / "seller.json", SELLER)
    tab = app.app.test_client()
    url, draft = _invoice_form(tab, issuer)
    fields = {**draft, **FORM}
    assert confirmed_post(tab, url, data=fields).status_code == 200
    output = root / "output"
    original = {p.name: p.read_bytes() for p in output.iterdir()}
    offline = tmp_path / "offline"
    seller = (root / "seller.json").read_bytes()

    def replace_output():
        output.rename(offline)
        output.mkdir()

    if when == "before_submit":
        replace_output()
    else:
        module, name = (invoice_generation, "build_pdf") if when == "render" else (invoice_archive, "archive_invoice")
        original_call = getattr(module, name)

        def swap(*args, **kwargs):
            replace_output()
            return original_call(*args, **kwargs)

        monkeypatch.setattr(module, name, swap)

    assert confirmed_post(tab, url, data=dict(fields, unit_price="789")).status_code == 409
    assert not list(output.iterdir())
    assert {p.name: p.read_bytes() for p in offline.iterdir()} == original
    assert (root / "seller.json").read_bytes() == seller


@pytest.mark.parametrize("committed", [False, True])
def test_disconnect_reports_actual_publication_state(client, fast_generation, tmp_path, monkeypatch, committed):
    module, name = (app, "_save_reviewed_customer") if committed else (invoice_archive, "archive_invoice")
    original = getattr(module, name)
    offline = tmp_path / "offline"
    scope = app.issuer_scope()

    def disconnect(*args, **kwargs):
        app.OUTPUT_DIR.rename(offline)
        return original(*args, **kwargs)

    monkeypatch.setattr(module, name, disconnect)
    response = export_invoice(client, data=FORM)
    assert not app.OUTPUT_DIR.exists()
    assert scope in response.text
    counter = json.loads(app.SELLER_FILE.read_bytes())["last_invoice_number"]
    if committed:
        assert response.status_code == 200
        assert (offline / f"Invoice_{FORM['number']}.pdf").is_file()
        assert counter == FORM["number"]
    else:
        assert response.status_code == 409
        assert not list(offline.iterdir())
        assert counter == SELLER["last_invoice_number"]
        assert "window.SUBMITTED_FORM" in response.text and FORM["number"] in response.text


def test_secondary_output_scope_is_required_and_refreshed_after_move(client, tmp_path, fast_generation):
    issuer, root = add_issuer(client)
    app._write_json(root / "seller.json", SELLER)
    tab = app.app.test_client()
    url, draft = _invoice_form(tab, issuer)
    old = draft.pop("output_scope")
    assert tab.post(url, data={**draft, **FORM}).status_code == 409
    move = tab.post("/data-dir", query_string={"issuer": issuer},
                    data={"data_scope": draft["data_scope"], "output_scope": old, "data_dir": str(tmp_path / "new")},
                    headers={"X-Requested-With": "fetch"})
    assert move.json["ok"] and move.json["output_scope"] != old
    draft.update(data_scope=move.json["issuer_scope"], output_scope=move.json["output_scope"])
    assert confirmed_post(tab, url, data={**draft, **FORM}).status_code == 200


@pytest.mark.parametrize("new_location", [False, True])
@pytest.mark.parametrize("include_token", [False, True])
def test_stale_secondary_editor_cannot_refresh_its_token(client, tmp_path, new_location, include_token):
    issuer, root = add_issuer(client)
    _, draft = _invoice_form(client, issuer)
    (root / "output").rename(tmp_path / "offline")
    (root / "output").mkdir()
    old_dir = app.DATA_DIR
    fields = {"data_dir": str(tmp_path / "target" if new_location else old_dir)}
    if include_token:
        fields["output_scope"] = draft["output_scope"]
    response = client.post("/data-dir", query_string={"issuer": issuer}, data=fields,
                           headers={"X-Requested-With": "fetch"})
    assert response.status_code == 409 and not response.json["ok"]
    assert "output_scope" not in response.json and app.DATA_DIR == old_dir


def test_offline_secondary_draft_keeps_original_identity(client, fast_generation, tmp_path):
    issuer, root = add_issuer(client)
    app._write_json(root / "seller.json", SELLER)
    url, draft = _invoice_form(client, issuer)
    output = root / "output"
    output.rename(tmp_path / "offline")
    response = confirmed_post(client, url, data={**draft, **FORM})
    assert response.status_code == 409
    assert "window.SUBMITTED_FORM" in response.text and FORM["number"] in response.text
    page = html.fromstring(response.data)
    assert page.get_element_by_id("generate-btn").get("disabled") is not None
    assert page.xpath('//input[@name="output_scope"]/@value') == [draft["output_scope"]]
    output.mkdir()
    assert confirmed_post(client, url, data={**draft, **FORM}).status_code == 409
    assert not list(output.iterdir())


@pytest.mark.parametrize("change", ["offline", "other_root", "other_profile"])
def test_read_interrupted_during_number_lookup_does_not_render_mixed_editor(client, tmp_path, monkeypatch, change):
    issuer, root = add_issuer(client) if change == "other_profile" else ("default", app.DATA_DIR)
    lookup = app.used_invoice_numbers
    if change == "other_root":
        # Windows won't rename the parent of an open lock file.
        request_lock = app.data_lock
        monkeypatch.setattr(app, "data_lock", lambda directory: request_lock(tmp_path))

    def interrupt():
        numbers = lookup()
        if change == "other_root":
            root.rename(tmp_path / "offline")
            (root / "output").mkdir(parents=True)
            app._write_json(root / "seller.json", SELLER)
            (root / "customers.json").write_text(json.dumps([{"name": "Unrelated Customer"}]))
        else:
            (root / "output").rename(tmp_path / "offline")
            if change == "other_profile":
                (root / "output").mkdir()
        return numbers

    monkeypatch.setattr(app, "used_invoice_numbers", interrupt)
    response = client.get("/", query_string={"issuer": issuer})
    assert response.status_code == (503 if change == "offline" else 409)
    assert 'id="invoice-form"' not in response.text and "Unrelated Customer" not in response.text


@pytest.mark.parametrize("stage", ["_save_reviewed_customer", "_write_json"])
def test_customer_save_refuses_replaced_root_after_publication(client, fast_generation, tmp_path, monkeypatch, stage):
    save = getattr(app, stage)
    offline = tmp_path / "offline"
    # Windows refuses to rename a folder containing the open request lock.
    # Hold the real lock next to the fixture so we can actually swap its root.
    request_lock = app.data_lock
    monkeypatch.setattr(app, "data_lock", lambda directory: request_lock(tmp_path))

    def replace_before_customer_write(*args, **kwargs):
        if stage == "_save_reviewed_customer" or args[0] == app.CUSTOMERS_FILE:
            app.DATA_DIR.rename(offline)
            (app.DATA_DIR / "output").mkdir(parents=True)
            app.SELLER_FILE.write_text(json.dumps(dict(SELLER, name="Unrelated Seller")))
        return save(*args, **kwargs)

    monkeypatch.setattr(app, stage, replace_before_customer_write)
    receipt = export_invoice(client, data=FORM)
    assert receipt.status_code == 200 and FORM["number"] in receipt.text
    assert app.translate("de")["customer_save_after_export_failed"] in receipt.text
    assert list((offline / "output").glob("*.pdf"))
    assert json.loads(app.SELLER_FILE.read_bytes())["name"] == "Unrelated Seller"
    assert not list((app.DATA_DIR / "output").iterdir())
    assert not app.CUSTOMERS_FILE.exists()


@pytest.mark.parametrize("endpoint", [
    "/customers/autosave", "/customers/save", "/customers/items/save", "/customers/delete",
])
def test_customer_write_rechecks_original_folder_before_replacing_file(client, tmp_path, monkeypatch, endpoint):
    # Keep the live request lock outside the simulated mount (including on Windows).
    request_lock = app.data_lock
    monkeypatch.setattr(app, "data_lock", lambda directory: request_lock(tmp_path))
    if endpoint == "/customers/delete":
        app._write_json(app.CUSTOMERS_FILE, [{"name": FORM["buyer_name"]}])
    original = app._write_json
    unrelated = b'[{"name":"Unrelated Buyer"}]'

    def replace_before_write(path, data):
        if path == app.CUSTOMERS_FILE:
            app.DATA_DIR.rename(tmp_path / "offline")
            app.OUTPUT_DIR.mkdir(parents=True)
            app.SELLER_FILE.write_text(json.dumps(dict(SELLER, name="Another seller")))
            app.CUSTOMERS_FILE.write_bytes(unrelated)
        return original(path, data)

    monkeypatch.setattr(app, "_write_json", replace_before_write)
    reply = confirmed_post(client, endpoint, data=FORM, headers={"X-Requested-With": "fetch"})
    assert reply.status_code == 409 and reply.json == {"ok": False, "message": app.translate("de")["data_dir_changed"]}
    assert app.CUSTOMERS_FILE.read_bytes() == unrelated


@pytest.mark.parametrize("endpoint", ["/settings/panel", "/designs", "/preview-html"])
@pytest.mark.parametrize("fetch", [True, False])
def test_folder_disappears_after_initial_check(client, tmp_path, monkeypatch, endpoint, fetch):
    ready = data_directory.is_ready
    scope = app.issuer_scope()

    def disconnect(path):
        result = ready(path)
        if app.OUTPUT_DIR.is_dir():
            app.OUTPUT_DIR.rename(tmp_path / "offline")
        return result

    monkeypatch.setattr(data_directory, "is_ready", disconnect)
    headers = {"X-Requested-With": "fetch"} if fetch else {}
    if endpoint == "/preview-html":
        reply = client.post(endpoint, data={**FORM, "data_scope": scope}, headers=headers)
    else:
        reply = client.get(endpoint, headers=headers)
    assert reply.status_code == 503
    message = app.translate("de")["data_dir_unavailable"]
    if fetch:
        assert reply.json == {"ok": False, "message": message}
    else:
        assert message in reply.text
    assert not app.OUTPUT_DIR.exists()


def test_customer_publication_rechecks_folder_after_flushing_temp_file(client, tmp_path, monkeypatch):
    original = b'[{"name":"Keep this customer"}]'
    app.CUSTOMERS_FILE.write_bytes(original)
    sync = app.os.fsync

    def replace_output(fd):
        sync(fd)
        app.OUTPUT_DIR.rename(tmp_path / "offline")
        app.OUTPUT_DIR.mkdir()

    monkeypatch.setattr(app.os, "fsync", replace_output)
    reply = client.post("/customers/save", data=FORM, headers={"X-Requested-With": "fetch"})
    assert reply.status_code == 409 and not reply.json["ok"]
    assert app.CUSTOMERS_FILE.read_bytes() == original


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
