"""An open draft belongs to its original issuer archive across browser actions."""

import json

import pytest
from helpers import export_invoice
from test_browser_workflows import browser as browser
from test_browser_workflows import fill_invoice, open_editor, submit_invoice
from test_browser_workflows import live_page as live_page
from test_issuer_profiles import FORM, SELLER, add_issuer
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app


def _secondary_draft(live_page, client):
    issuer, root = add_issuer(client)
    app._write_json(root / "seller.json", SELLER)
    page = open_editor(live_page, "/?issuer=" + issuer)
    fill_invoice(page, unit_price="789", buyer_name="New Client")
    return page, issuer, root


def _save_directory(page, target):
    from playwright.sync_api import expect

    page.locator("#settings-toggle").click()
    # The archive filter is independent of the invoice being edited.
    archive = page.locator("#archive-issuer-select")
    archive.select_option("default")
    expect(archive).to_have_value("default")
    page.locator("#settings-pane #data-dir-input").fill(str(target))
    with page.expect_response("**/data-dir*") as reply:
        page.locator('#settings-pane .datadir-form button[type="submit"]').click()
    expect(page.locator("#toast")).to_have_text(reply.value.json()["message"])
    page.locator("#settings-toggle").click()
    return reply.value


@pytest.mark.parametrize("action", ["language", "same_path", "move"])
def test_replaced_secondary_archive_cannot_take_over_draft(live_page, client, tmp_path, fast_generation, action):
    page, issuer, root = _secondary_draft(live_page, client)
    scope = page.locator('#invoice-form [name="output_scope"]')
    original = scope.input_value()
    assert export_invoice(client, data=dict(FORM, issuer=issuer)).status_code == 200
    output = root / "output"
    saved = {p.name: p.read_bytes() for p in output.iterdir()}
    offline = tmp_path / "offline"
    output.rename(offline)
    output.mkdir()

    if action == "language":
        with page.expect_navigation():
            page.locator(".langswitch a").filter(has_text="EN").click()
        page.keyboard.press("Escape")
    else:
        target = tmp_path / "new" if action == "move" else app.DATA_DIR
        reply = _save_directory(page, target)
        assert reply.status == 409 and not reply.json()["ok"]
        assert not (tmp_path / "new").exists()
    assert scope.input_value() == original
    assert page.locator("#invoice-number").input_value() == FORM["number"]
    assert page.locator('[name="unit_price"]').input_value() == "789"
    assert submit_invoice(page) == 409
    assert not list(output.iterdir())
    assert {p.name: p.read_bytes() for p in offline.iterdir()} == saved


def test_verified_move_updates_open_draft_even_with_another_archive_selected(live_page, client, tmp_path, fast_generation):
    page, issuer, _ = _secondary_draft(live_page, client)
    scope = page.locator('#invoice-form [name="output_scope"]')
    original = scope.input_value()
    target = tmp_path / "new"
    reply = _save_directory(page, target)
    assert reply.ok and reply.json()["ok"]
    assert scope.input_value() == reply.json()["output_scope"] != original
    assert submit_invoice(page) == 200
    sidecar, = (target / "issuers" / issuer / "output").glob("*.json")
    assert json.loads(sidecar.read_bytes())["items"][0]["unit_price"] == "789"
    assert not list((target / "output").iterdir())
