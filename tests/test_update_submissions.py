"""Regressions for draft submissions and validation during local update operations."""

import json

import pytest
from helpers import export_invoice
from test_browser_workflows import fill_invoice
from test_invoice_revisions import begin, save
from test_issuer_profiles import FORM
from test_issuer_profiles import fast_generation as fast_generation
from test_review_regressions import seed_archive
from test_updates_browser import browser as browser
from test_updates_browser import client as client
from test_updates_browser import hold_first_request, release
from test_updates_browser import update_page as update_page

import app


@pytest.mark.parametrize(("field", "value"), [
    ("#settings-form [name=address_line]", "New address 234"),
    ("#invoice-form [name=unit_price]", "123"),
])
def test_export_requires_fresh_confirmation_after_edit(update_page, client, field, value):
    """Edit during the notice read, before the seller's debounced save can run."""
    from playwright.sync_api import expect

    page, base, fetch = update_page
    client.post("/updates/preference", json={"enabled": False})
    page.goto(base)
    fill_invoice(page)
    page.locator("#master-data").evaluate("panel => panel.open = true")
    # Interleave the input synchronously so CI speed cannot race the request timeout.
    page.locator(field).evaluate("""(field, value) => {
        const original = window.fetch;
        window.fetch = (...args) => {
            const response = original(...args);
            if (String(args[0]).startsWith("/updates/notice?")) {
                window.fetch = original;
                field.value = value;
                field.dispatchEvent(new Event("input", { bubbles: true }));
            }
            return response;
        };
    }""", value)
    generate = page.locator("#generate-btn")
    generate.click()
    expect(page.locator("#toast")).to_contain_text("keine Rechnung erstellt")
    expect(generate).to_be_enabled()
    expect(page.locator(field)).to_have_value(value)
    assert not list(app.OUTPUT_DIR.glob("*.json"))
    assert not list(app.OUTPUT_DIR.glob("*.pdf"))

    generate.click()
    if "address_line" in field:
        page.locator("#change-confirm-button").click()
    expect(page.locator(".actions a").first).to_be_visible()
    saved, = app.OUTPUT_DIR.glob("*.json")
    invoice = json.loads(saved.read_text(encoding="utf-8"))
    if "address_line" in field:
        assert invoice["seller"]["address_line"] == value
    else:
        assert invoice["items"][0]["unit_price"] == value
    fetch.assert_not_called()


def test_price_change_during_first_autosave_needs_another_export_click(update_page, client):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    client.post("/updates/preference", json={"enabled": False})
    page.goto(base)
    fill_invoice(page)
    held = hold_first_request(page, "**/settings/autosave*")
    generate = page.locator("#generate-btn")
    with page.expect_request("**/settings/autosave*"):
        generate.click()
    expect(generate).to_be_disabled()
    price = page.locator("#invoice-form [name=unit_price]").first
    price.fill("123")
    held.pop().continue_()
    expect(page.locator("#toast")).to_contain_text("keine Rechnung erstellt")
    expect(generate).to_be_enabled()
    expect(price).to_have_value("123")
    assert not list(app.OUTPUT_DIR.glob("*.json"))
    assert not list(app.OUTPUT_DIR.glob("*.pdf"))
    fetch.assert_not_called()


@pytest.mark.parametrize("latest", ["normal", "critical", "unreadable"])
def test_export_refreshes_pending_critical_notice(update_page, client, latest):
    """Another window can supersede an alert deferred while editing the price."""
    from playwright.sync_api import expect

    page, base, fetch = update_page
    client.post("/updates/preference", json={"enabled": True})
    fetch.return_value = release("critical")
    held = hold_first_request(page, "**/updates/startup*")
    with page.expect_request("**/updates/startup*"):
        page.goto(base)
    fill_invoice(page)
    page.locator("#invoice-form [name=unit_price]").focus()
    held.pop().continue_()
    expect(page.locator("#update-badge")).to_be_visible()
    dialog = page.locator("#update-details")
    expect(dialog).to_be_hidden()
    if latest == "unreadable":
        page.route("**/updates/notice*", lambda route: route.fulfill(status=503))
    else:
        fetch.return_value = release(latest) | {"tag_name": "v9.9.10"}
        assert client.post("/check-updates").json["severity"] == latest
        assert client.get("/updates/notice").json["latest"] == "9.9.10"
    if latest == "critical":
        # The deferred blur handler can display a link even before the initial
        # save completes. Make that path independent of the export guard.
        save = hold_first_request(page, "**/settings/autosave*")
    with page.expect_request("**/settings/autosave*"):
        page.locator("#generate-btn").evaluate("btn => { btn.focus(); btn.click(); }")
    if latest != "normal":
        version = "9.9.10" if latest == "critical" else "9.9.9"
        expect(dialog).to_be_visible()
        expect(dialog).to_contain_text(version)
        expect(dialog.locator("a")).to_have_attribute(
            "href", f"https://github.com/timhoefer/eRechnung/releases/tag/v{version}"
        )
        assert not list(app.OUTPUT_DIR.glob("*.pdf"))
        page.locator("#update-continue").click()
        if latest == "critical":
            save.pop().continue_()
    expect(page.locator(".actions a").first).to_be_visible()
    assert len(list(app.OUTPUT_DIR.glob("*.pdf"))) == 1
    assert fetch.call_count == (1 if latest == "unreadable" else 2)


@pytest.mark.parametrize("successful", [False, True])
def test_load_archived_template_waits_for_optout(update_page, client, successful):
    """Keep the editor on a failed opt-out, or open the template after saving."""
    from playwright.sync_api import expect

    page, base, fetch = update_page
    client.post("/updates/preference", json={"enabled": True})
    seed_archive(1)
    with page.expect_response("**/updates/startup*"):
        page.goto(base)
    page.locator("#settings-toggle").click()
    held = hold_first_request(page, "**/updates/preference")
    box = page.locator("#auto-update-checks")
    with page.expect_request("**/updates/preference"):
        box.uncheck()
    page.locator(".row-menu summary").first.click()
    page.locator('a[data-load-invoice][href*="from="]').first.click()
    expect(box).to_be_disabled()
    if successful:
        held.pop().continue_()
        expect(page.locator('#invoice-form [name="buyer_name"]')).to_have_value("Client 0000")
        assert app._update_preference() is False
    else:
        held.pop().fulfill(status=503, json={"error": "storage"})
        expect(page.locator("#update-preference-error")).to_be_visible()
        expect(box).to_be_checked()
        assert app._update_preference() is True
        assert "from=" not in page.url
    fetch.assert_called_once()


@pytest.mark.parametrize("successful", [False, True])
def test_archive_recheck_waits_for_optout(update_page, client, monkeypatch, successful):
    """Standalone revalidation must preserve the choice or show a failed opt-out."""
    from playwright.sync_api import expect

    page, base, fetch = update_page
    client.post("/updates/preference", json={"enabled": True})
    seed_archive(1)
    page.goto(base + "/validate")
    original = app._write_json

    def write(target, data, *args, **kwargs):
        if not successful and target.name == "update-check.json" and data.get("enabled") is False:
            raise PermissionError("Test-only opt-out write failure")
        return original(target, data, *args, **kwargs)

    monkeypatch.setattr(app, "_write_json", write)
    held = hold_first_request(page, "**/updates/preference")
    box = page.locator("#auto-update-checks")
    with page.expect_request("**/updates/preference"):
        box.uncheck()
    page.locator(".row-menu summary").first.click()
    page.locator(".check-file-form button").first.click()
    expect(box).to_be_disabled()
    if successful:
        with page.expect_response(lambda r: "/validate?" in r.url and r.request.method == "POST"):
            held.pop().continue_()
        expect(box).to_be_enabled()
        expect(box).not_to_be_checked()
        assert app._update_preference() is False
    else:
        held.pop().continue_()
        expect(page.locator("#update-preference-error")).to_be_visible()
        expect(box).to_be_checked()
        assert app._update_preference() is True
        page.locator(".back-link a").click()
        expect(page.locator("#invoice-form")).to_be_visible()
        page.wait_for_load_state("networkidle")
    fetch.assert_not_called()


@pytest.mark.parametrize("action", ["history", "delete"])
@pytest.mark.parametrize("successful", [False, True])
def test_archive_actions_wait_for_optout(update_page, client, fast_generation, action, successful):
    """The standalone archive must keep a failed opt-out visible before leaving."""
    from playwright.sync_api import expect

    page, base, fetch = update_page
    client.post("/updates/preference", json={"enabled": True})
    assert export_invoice(client, data=FORM).status_code == 200
    if action == "history":
        assert save(client, begin(client), description="Second").status_code == 200
    page.goto(base + "/validate")
    held = hold_first_request(page, "**/updates/preference")
    box = page.locator("#auto-update-checks")
    with page.expect_request("**/updates/preference"):
        box.uncheck()
    page.locator(".row-menu summary").click()
    target = page.locator("a[data-archive-history]" if action == "history" else ".js-delete")
    destination = target.evaluate("element => element.href")
    target.click()
    expect(box).to_be_disabled()
    dialog = page.locator("#change-confirmation")
    expect(dialog).to_be_hidden()
    if not successful:
        held.pop().fulfill(status=503, json={"error": "storage"})
        expect(page.locator("#update-preference-error")).to_be_visible()
        expect(box).to_be_checked()
        expect(dialog).to_be_hidden()
        assert page.url == base + "/validate"
        assert app._update_preference() is True
    else:
        held.pop().continue_()
        if action == "history":
            expect(page).to_have_url(destination)
        else:
            expect(dialog).to_be_visible()
            page.locator('#change-confirmation [value="cancel"]').click()
        assert app._update_preference() is False
    fetch.assert_not_called()
