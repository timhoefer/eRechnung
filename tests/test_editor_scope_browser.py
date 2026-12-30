"""An open draft belongs to its original issuer archive across browser actions."""

import json

import pytest
from helpers import editor_client, export_invoice
from test_browser_workflows import browser as browser
from test_browser_workflows import fill_invoice, open_editor, submit_invoice
from test_browser_workflows import live_page as live_page
from test_invoice_revisions import SOURCE, begin, save
from test_issuer_profiles import FORM, SELLER, add_issuer
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app
import invoice_revisions


def _secondary_draft(live_page, client):
    issuer, root = add_issuer(client)
    app._write_json(root / "seller.json", SELLER)
    page = open_editor(live_page, "/?issuer=" + issuer)
    fill_invoice(page, unit_price="789", buyer_name="New Client")
    return page, issuer, root


def _save_directory(page, target, *, change_filter=True):
    from playwright.sync_api import expect

    page.locator("#settings-toggle").click()
    # The archive filter is independent of the invoice being edited.
    if change_filter:
        archive = page.locator("#archive-issuer-select")
        archive.select_option("default")
        expect(archive).to_have_value("default")
    page.locator("#settings-pane #data-dir-input").fill(str(target))
    with page.expect_response("**/data-dir*") as reply:
        page.locator('#settings-pane .datadir-form button[type="submit"]').click()
    expect(page.locator("#toast")).to_have_text(reply.value.json()["message"])
    page.locator("#settings-toggle").click()
    return reply.value


@pytest.mark.parametrize("kind", ["381", "384"])
def test_reference_and_open_adjustment_follow_verified_moves(client, live_page, tmp_path, fast_generation, kind):
    assert export_invoice(client, data=FORM).status_code == 200
    before = (app.OUTPUT_DIR / SOURCE).read_bytes()
    page = open_editor(live_page)
    old = page.evaluate("kind => window.REF_INVOICES[0][kind]", kind)
    assert _save_directory(page, tmp_path / "first", change_filter=False).json()["ok"]
    assert client.get(old).status_code == 409
    page.locator("#doc_type").select_option(kind)
    page.locator('[name="ref_number"]').click()
    with page.expect_navigation() as opened:
        page.locator(".combo-menu:visible .combo-opt").first.click()
    assert opened.value.status == 200
    assert page.locator('[name="description"]').input_value() == FORM["description"]
    page.locator('[name="description"]').fill("Keep this edit")
    old_revision = page.locator('[name="correction_revision"]').input_value()
    assert _save_directory(page, tmp_path / "second", change_filter=False).json()["ok"]
    assert page.locator('[name="correction_revision"]').input_value() != old_revision
    assert page.request.get(page.url).ok
    with page.expect_navigation() as switched:
        page.locator(".langswitch a").filter(has_text="EN").click()
    assert switched.value.status == 200
    assert not page.locator("#correction-conflict").count()
    assert submit_invoice(page) == 200
    assert (app.OUTPUT_DIR / SOURCE).read_bytes() == before
    new, = (p for p in app.OUTPUT_DIR.glob("*.json") if p.with_suffix(".pdf").name != SOURCE)
    adjustment = json.loads(new.read_bytes())
    assert adjustment["invoice"]["doc_type"] == kind
    assert adjustment["invoice"]["ref_number"] == FORM["number"]
    assert adjustment["items"][0]["description"] == "Keep this edit"


@pytest.mark.parametrize("navigation", ["reload", "language"])
def test_original_revised_after_correction_move(client, live_page, tmp_path, fast_generation, navigation):
    assert export_invoice(client, data=FORM).status_code == 200
    page = open_editor(live_page, f"/?correction_source={SOURCE}&doc_type=384")
    page.locator('[name="description"]').fill("Keep this edit")
    assert _save_directory(page, tmp_path / "moved", change_filter=False).json()["ok"]
    second_tab = editor_client()
    assert save(second_tab, begin(second_tab), description="Replaced original").status_code == 200

    if navigation == "reload":
        # A plain reload has no draft to review. The old archive link must fail closed.
        assert page.reload().status == 409
        assert not page.locator("#invoice-form").count()
        return

    with page.expect_navigation() as switched:
        page.locator(".langswitch a").filter(has_text="EN").click()
    assert switched.value.status == 200
    assert page.locator('[name="description"]').input_value() == "Keep this edit"
    approval = page.locator('#correction-conflict [name="correction_revision"]')
    assert not approval.is_checked() and not approval.evaluate("el => el.checkValidity()")
    approval.check()
    assert submit_invoice(page) == 200


def test_move_cannot_acknowledge_changed_correction_source(client, live_page, tmp_path, fast_generation):
    assert export_invoice(client, data=FORM).status_code == 200
    page = open_editor(live_page, f"/?correction_source={SOURCE}&doc_type=384")
    assert save(client, begin(client), description="Replaced original").status_code == 200
    assert submit_invoice(page) == 409
    approval = page.locator('#correction-conflict [name="correction_revision"]')
    assert not approval.is_checked()
    assert _save_directory(page, tmp_path / "moved", change_filter=False).json()["ok"]
    assert not approval.is_checked() and not approval.evaluate("el => el.checkValidity()")
    approval.check()
    assert submit_invoice(page) == 200


@pytest.mark.parametrize("switch_language", [False, True])
def test_revision_survives_move_without_starting_another_invoice(
        client, live_page, tmp_path, fast_generation, switch_language):
    issuer, root = add_issuer(client)
    app._write_json(root / "seller.json", SELLER)
    assert export_invoice(client, data=dict(FORM, issuer=issuer)).status_code == 200
    original = (root / "output" / SOURCE).read_bytes()
    page = open_editor(live_page, "/?issuer=" + issuer)
    page.locator("#settings-toggle").click()
    page.locator(".row-menu summary").first.click()
    page.locator(".archive-revise-form button").first.click()
    page.locator("#change-acknowledged").check()
    with page.expect_navigation():
        page.locator("#change-confirm-button").click()
    old = page.url
    page.locator('[name="description"]').fill("Approved revision")
    target = tmp_path / "moved"
    assert _save_directory(page, target).json()["ok"]
    assert page.request.get(old).status == 409
    assert page.request.get(page.url).status == 200
    with page.expect_response("**/customers/save*") as saved:
        page.locator("#cust-save-btn").click()
    assert saved.value.status == 200
    if switch_language:
        with page.expect_navigation() as switched:
            page.locator(".langswitch a").filter(has_text="EN").click()
        assert switched.value.status == 200
    assert page.locator('[name="description"]').input_value() == "Approved revision"
    assert submit_invoice(page) == 200
    output = target / "issuers" / issuer / "output"
    sidecar, = output.glob("*.json")
    current = json.loads(sidecar.read_bytes())
    assert current["invoice"]["number"] == FORM["number"]
    assert current["items"][0]["description"] == "Approved revision"
    version, = invoice_revisions.versions(output, SOURCE)
    assert (output / ".versions" / sidecar.stem / version["id"] / SOURCE).read_bytes() == original
    assert not list((target / "output").iterdir())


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
    moved = reply.json()["output_scope"]
    assert scope.input_value() == moved != original
    with page.expect_navigation() as language:
        page.locator(".langswitch a").filter(has_text="EN").click()
    assert language.value.status == 200 and scope.input_value() == moved
    assert submit_invoice(page) == 200
    sidecar, = (target / "issuers" / issuer / "output").glob("*.json")
    assert json.loads(sidecar.read_bytes())["items"][0]["unit_price"] == "789"
    assert not list((target / "output").iterdir())


@pytest.mark.parametrize("replaced", [True, False])
def test_language_redirect_preserves_draft_until_original_archive_returns(live_page, client, tmp_path, replaced):
    page = open_editor(live_page)
    fill_invoice(page, buyer_name="Draft Studio", unit_price="779")
    offline = tmp_path / "offline"

    def swap_archive(route):
        app.OUTPUT_DIR.rename(offline)
        if replaced:
            app.OUTPUT_DIR.mkdir()
        route.continue_()

    page.route("**/setlang/**", swap_archive, times=1)
    with page.expect_navigation() as switch:
        page.locator(".langswitch a").filter(has_text="EN").click()
    assert switch.value.status == (409 if replaced else 503)
    assert page.locator("#retry-draft").is_visible()
    assert not page.locator("#invoice-form").count()
    if replaced:
        app.OUTPUT_DIR.rmdir()  # No draft was written to the replacement.
    offline.rename(app.OUTPUT_DIR)
    with page.expect_navigation() as restored:
        page.locator("#retry-draft").click()
    assert restored.value.status == 200 and "draft_scope" not in page.url
    assert page.locator('[name="buyer_name"]').input_value() == "Draft Studio"
    assert page.locator('[name="unit_price"]').input_value() == "779"
    assert not page.evaluate("sessionStorage.getItem(window.EditorDrafts.key())")
