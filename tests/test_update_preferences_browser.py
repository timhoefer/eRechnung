"""Exercise settings changes during navigation with isolated storage and blocked external traffic."""

from threading import Event
from unittest.mock import Mock

import pytest
from test_updates_browser import browser as browser
from test_updates_browser import client as client
from test_updates_browser import hold_first_request
from test_updates_browser import update_page as update_page

import app


def test_initial_manual_then_escape_keeps_pending_save_tracked(update_page):
    """Closing the dialog must not leave the original off request free to undo a later opt-in."""
    from playwright.sync_api import expect

    page, base, fetch = update_page
    page.goto(base)
    held = hold_first_request(page, "**/updates/preference")
    with page.expect_request("**/updates/preference"):
        page.locator("#update-manual").click()
    page.keyboard.press("Escape")
    expect(page.locator("#update-consent")).to_be_hidden()
    page.locator("#settings-toggle").click()
    box = page.locator("#auto-update-checks")
    expect(box).to_be_visible()
    if box.is_enabled():
        # If the control is already interactive, the later explicit choice must win.
        with page.expect_response("**/updates/startup*"):
            box.check()
        expect(box).to_be_enabled()
        assert app._update_preference() is True
    with page.expect_response("**/updates/preference"):
        held[0].continue_()
    expect(box).to_be_enabled()
    if not box.is_checked():
        with page.expect_response("**/updates/startup*"):
            box.check()
    expect(box).to_be_checked()
    assert app._update_preference() is True
    fetch.assert_called_once()


def test_failed_optout_during_return_to_editor(update_page, client, monkeypatch):
    """The back link must not discard a failed deactivation and trigger a new startup request."""
    from playwright.sync_api import expect

    page, base, fetch = update_page
    client.post("/updates/preference", json={"enabled": True})
    page.goto(base + "/validate")
    fetch.assert_not_called()
    held = hold_first_request(page, "**/updates/preference")
    with page.expect_request("**/updates/preference"):
        page.locator("#auto-update-checks").uncheck()
    page.locator(".back-link a").click(no_wait_after=True)
    original = app._write_json

    def reject_optout(target, data, *args, **kwargs):
        if target.name == "update-check.json" and data.get("enabled") is False:
            raise PermissionError("Test-only opt-out write failure")
        return original(target, data, *args, **kwargs)

    monkeypatch.setattr(app, "_write_json", reject_optout)
    with (
        page.expect_response("**/updates/state") as state,
        page.expect_response("**/updates/preference") as result,
    ):
        held[0].continue_()
    assert result.value.status == 503
    assert state.value.status == 200
    assert app._update_preference() is True
    # Give a queued navigation a chance to replace the document or dispatch a check.
    page.wait_for_timeout(650)
    fetch.assert_not_called()
    expect(page.locator("#update-preference-error")).to_be_visible()
    # A persistent disk error must not strand the user in the archive. An
    # explicit second click can continue offline after displaying the error.
    page.locator(".back-link a").click()
    expect(page.locator("#invoice-form")).to_be_visible()
    page.wait_for_load_state("networkidle")
    fetch.assert_not_called()


@pytest.mark.parametrize("enabled", [True, False])
def test_validate_archive_sort_during_preference_write(
    update_page, client, monkeypatch, enabled
):
    """A full page refresh from archive sorting should preserve the last user choice."""
    from playwright.sync_api import expect

    page, base, fetch = update_page
    client.post("/updates/preference", json={"enabled": not enabled})
    page.goto(base + "/validate")
    box = page.locator("#auto-update-checks")
    entered, resume, done = Event(), Event(), Event()
    original = app._write_json

    def pause_write(target, data, *args, **kwargs):
        if target.name == "update-check.json" and data.get("enabled") is enabled:
            entered.set()
            assert resume.wait(timeout=10)
            saved = original(target, data, *args, **kwargs)
            done.set()
            return saved
        return original(target, data, *args, **kwargs)

    monkeypatch.setattr(app, "_write_json", pause_write)
    try:
        box.click()
        assert entered.wait(5)
        expect(box).to_be_disabled()
        page.locator("#archive-sort-select").select_option("customer")
        page.wait_for_timeout(400)
    finally:
        resume.set()
    assert done.wait(timeout=5)
    assert app._update_preference() is enabled
    page.wait_for_url("**/validate?*sort=customer*")
    expect(box).to_be_enabled()
    expect(box).to_be_checked(checked=enabled, timeout=1200)


def test_pypi_offline_panel_replaced(update_page, client, monkeypatch):
    """The first retry in a fresh panel must reach the server after its short error cache expires."""
    from playwright.sync_api import expect

    page, base, _ = update_page
    client.post("/updates/preference", json={"enabled": False})
    fetch = Mock(
        side_effect=[
            dict(error="offline", current="1.0", latest=None, update_available=False),
            dict(error=None, current="1.0", latest="1.1", update_available=True),
        ]
    )
    monkeypatch.setattr(app, "drafthorse_version_info", fetch)
    page.goto(base)
    page.locator("#settings-toggle").click()
    pending = []
    page.route("**/settings/depinfo*", lambda route: pending.append(route))
    with page.expect_request("**/settings/depinfo*"):
        page.locator("#check-deps-btn").click()
    route = pending.pop()
    reply = route.fetch()
    assert "data-dep-error" in reply.text()
    page.locator("#settings-toggle").click()
    page.locator("#settings-toggle").click()
    expect(page.locator("#check-deps-btn")).to_be_enabled()
    with page.expect_response("**/settings/depinfo*"):
        route.fulfill(response=reply)
    page.unroute("**/settings/depinfo*")
    page.evaluate("() => { const now = Date.now(); Date.now = () => now + 31000; }")
    page.locator("#check-deps-btn").click()
    expect(page.locator("#check-deps-btn")).to_be_enabled()
    assert fetch.call_count == 2, "Old disconnected pane cached a failed check"
    expect(page.locator("#deps-card")).to_contain_text("1.1")
