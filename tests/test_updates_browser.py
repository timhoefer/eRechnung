"""Exercise update consent, persistence and notices without contacting GitHub."""
import json
import re
from threading import Event
from unittest.mock import Mock

import pytest
from test_browser_workflows import browser as browser
from test_browser_workflows import browser_session, fill_invoice, open_language_option
from test_issuer_profiles import client as client

import app
import app_updates
from scripts.windows_ui_test import dismiss_news

MESSAGES = {"de": "Bitte <b>prüfen</b>", "en": "Please <b>check</b>"}


def release(severity):
    data = {"tag_name": "v9.9.9"}
    if severity != "normal":
        notice = {"from": "1.0.0", "before": "9.9.9", "severity": severity, **MESSAGES}
        data["body"] = f"<!-- erechnung-updates-v1\n{json.dumps([notice])}\n-->"
    return data


@pytest.fixture
def update_page(client, browser, monkeypatch):
    app.BASE.mkdir(exist_ok=True)
    monkeypatch.setattr(app, "ANNOUNCEMENT", {
        "id": "test", "auto_open": False,
        "items": [{"icon": "invoice", "title": {"de": "Test"}, "text": {"de": "Test"}}],
    })
    fetch = Mock(return_value=release("normal"))
    monkeypatch.setattr(app_updates, "fetch_release", fetch)
    external = []

    def block_external(route):
        external.append(route.request.url)
        route.abort()

    with browser_session(browser, monkeypatch) as (page, base):
        page.route(re.compile(r"^https?://(?!127\.0\.0\.1:)"), block_external)
        yield page, base, fetch
    assert external == []


def test_onboarding_then_news_then_offline_choice_in_windows_harness(update_page, monkeypatch):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    app.SELLER_FILE.unlink()  # Simulate first run in the temporary pytest store.
    monkeypatch.setitem(app.ANNOUNCEMENT, "auto_open", True)
    page.goto(base)
    expect(page.locator("#onboard-modal")).to_be_visible()
    expect(page.locator("dialog[open]")).to_have_count(0)
    page.locator("#onboard-dir-input").fill(str(app.DATA_DIR))
    page.locator('#onboard-modal button[type="submit"]').click()
    expect(page.locator("#whats-new-dialog")).to_be_visible()
    expect(page.locator("#update-consent")).to_be_hidden()
    dismiss_news(page)
    page.reload()
    expect(page.locator("dialog[open]")).to_have_count(0)
    page.locator("#settings-toggle").click()
    expect(page.locator("#auto-update-checks")).not_to_be_checked()
    fetch.assert_not_called()


def test_escape_keeps_manual_check_available_and_settings_can_change_choice(update_page):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    archived = {"invoice": {"number": "OLD"}, "buyer": {"name": "Former customer"}, "items": []}
    (app.OUTPUT_DIR / "Rechnung_OLD.json").write_text(json.dumps(archived), encoding="utf-8")
    page.goto(base + "/?from=Rechnung_OLD.pdf")
    expect(page.locator("#update-consent")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("#update-consent")).to_be_hidden()
    expect(page.locator('#invoice-form [name="buyer_name"]')).to_have_value("Former customer")
    page.reload()
    expect(page.locator("#update-consent")).to_be_hidden()
    page.locator("#settings-toggle").click()
    preference = page.locator("#auto-update-checks")
    expect(preference).not_to_be_checked()
    fetch.assert_not_called()
    page.locator("#check-updates-btn").click()
    expect(page.locator("#update-result")).to_contain_text("9.9.9")
    expect(preference).not_to_be_checked()
    fetch.assert_called_once()

    with page.expect_response("**/updates/startup*"):
        preference.check()
    assert fetch.call_count == 2
    page.goto(base + "/validate")
    expect(preference).to_be_checked()
    with page.expect_response("**/updates/preference*") as saved:
        preference.uncheck()
    assert saved.value.json()["enabled"] is False
    page.goto(base)
    expect(page.locator("#update-consent")).to_be_hidden()
    page.locator("#settings-toggle").click()
    expect(preference).not_to_be_checked()
    assert fetch.call_count == 2


def test_language_options_fit_when_update_badge_wraps(update_page):
    from playwright.sync_api import expect

    page, base, _ = update_page
    page.set_viewport_size({"width": 375, "height": 800})
    page.goto(base)
    page.locator("#update-enable").click()
    expect(page.locator("#update-badge")).to_be_visible()
    page.locator("#language-toggle").click()
    expect(page.locator("#language-options")).to_be_in_viewport(ratio=1)


@pytest.mark.parametrize(("severity", "lang", "label"), [
    ("normal", "de", ""), ("normal", "en", ""),
    ("important", "de", "Wichtig"), ("important", "en", "Important"),
    ("critical", "de", "Kritisch"), ("critical", "en", "Critical"),
])
def test_startup_notices_use_actual_consent_and_cached_release(update_page, severity, lang, label):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    fetch.return_value = release(severity)
    page.context.add_cookies([{"name": "lang", "value": lang, "url": base}])
    page.goto(base)
    consent = page.locator("#update-consent")
    expect(consent).to_be_visible()
    expect(consent).to_contain_text("GitHub")
    expect(consent).to_contain_text("IP-Adresse" if lang == "de" else "IP address")
    expect(consent).to_contain_text("Installation entscheidest du" if lang == "de" else "decide when to install")
    expect(consent).to_contain_text("einmal in 24 Stunden" if lang == "de" else "once every 24 hours")
    expect(consent).to_contain_text("Namen der App" if lang == "de" else "app’s name")
    expect(consent).to_contain_text("keine Rechnungs-, Kunden- oder Unternehmensdaten" if lang == "de"
                                    else "no invoices, customer details or company data")
    fetch.assert_not_called()
    page.locator("#update-enable").click()
    expect(consent).to_be_hidden()

    badge = page.locator("#update-badge")
    details = page.locator("#update-details")
    title = "Update verfügbar" if lang == "de" else "Update available"
    expect(badge).to_be_visible()
    expect(badge).to_have_attribute("data-severity", severity)
    expect(badge).to_have_text(f"{title} · 9.9.9")
    expect(badge).to_have_accessible_name(f"{title} · 9.9.9" + (f" · {label}" if label else ""))
    if severity == "critical":
        expect(details).to_be_visible()
        expect(page.locator("dialog[open]")).to_have_count(1)
        page.locator("#update-continue").click()
    expect(details).to_be_hidden()
    badge.click()
    expect(details).to_be_visible()
    expect(details.locator("a")).to_have_attribute("href", "https://github.com/timhoefer/eRechnung/releases/tag/v9.9.9")
    expect(details.locator("h2")).to_contain_text(title)
    expect(details.locator(".update-tag")).to_have_text(label)
    if severity != "normal":
        expect(details).to_contain_text(MESSAGES[lang])  # Plain text, never release HTML.
    # aria-describedby also reads hidden referenced elements. Only the visible
    # message (and the recommendation for critical releases) should be spoken.
    description = page.locator("#update-normal").inner_text() if severity == "normal" else MESSAGES[lang]
    if severity == "critical":
        description += " " + page.locator("#update-recommendation").inner_text()
    expect(details).to_have_accessible_description(description)
    page.keyboard.press("Escape")
    expect(badge).to_be_visible()
    page.reload()
    expect(consent).to_be_hidden()
    expect(badge).to_be_visible()
    expect(details).to_be_hidden()
    fetch.assert_called_once()

    page.locator("#settings-toggle").click()
    page.locator("#check-updates-btn").click()
    result = page.locator("#update-result")
    expect(result).to_contain_text(title)
    expect(result.locator(".update-tag")).to_have_text(label)
    expect(details).to_be_hidden()


def test_existing_opt_in_defers_critical_dialog_until_news_is_closed(update_page, client, monkeypatch):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    assert client.post("/updates/preference", json={"enabled": True}).status_code == 200
    monkeypatch.setitem(app.ANNOUNCEMENT, "auto_open", True)
    fetch.return_value = release("critical")
    page.goto(base)
    expect(page.locator("#whats-new-dialog")).to_be_visible()
    expect(page.locator("#update-badge")).to_be_visible()
    expect(page.locator("#update-details")).to_be_hidden()
    page.keyboard.press("Escape")
    expect(page.locator("#update-details")).to_be_visible()
    expect(page.locator("dialog[open]")).to_have_count(1)
    fetch.assert_called_once()


def test_offline_startup_is_quiet_but_manual_check_explains_failure(update_page):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    fetch.side_effect = OSError("offline")
    page.goto(base)
    with page.expect_response("**/updates/startup*"):
        page.locator("#update-enable").click()
    expect(page.locator("#update-consent")).to_be_hidden()
    expect(page.locator("#update-badge, #update-details").filter(visible=True)).to_have_count(0)
    page.locator("#settings-toggle").click()
    expect(page.locator("#auto-update-checks")).to_be_checked()
    fetch.assert_called_once()
    page.locator("#check-updates-btn").click()
    result = page.locator("#update-result")
    expect(result.locator("[data-status]")).to_have_text(result.get_attribute("data-offline"))
    expect(result.locator("a")).to_be_hidden()
    assert fetch.call_count == 2


def test_failed_opt_in_never_starts_a_check(update_page):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    page.route("**/updates/preference*", lambda route: route.fulfill(status=503, json={}))
    page.goto(base)
    page.locator("#update-enable").click()
    expect(page.locator("#update-consent-error")).to_be_visible()
    # Even on a read-only profile the editor must remain usable.
    page.keyboard.press("Escape")
    page.locator("#settings-toggle").click()
    checkbox = page.locator("#auto-update-checks")
    checkbox.click()
    expect(page.locator("#update-preference-error")).to_be_visible()
    expect(checkbox).not_to_be_checked()
    page.reload()
    expect(page.locator("#update-consent")).to_be_visible()
    fetch.assert_not_called()


def hold_first_request(page, pattern):
    delayed = []
    page.route(pattern, lambda route: delayed.append(route), times=1)
    return delayed


def test_manual_offline_cannot_suppress_successful_critical_start(client, update_page):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    fetch.side_effect = [release("critical"), OSError("offline")]
    client.post("/updates/preference", json={"enabled": True})
    delayed = hold_first_request(page, "**/updates/startup*")
    with page.expect_request("**/updates/startup*"):
        page.goto(base)
    page.locator("#settings-toggle").click()
    # The server has already saved the critical result. Deliver it to the UI
    # only after the manual check fails, regardless of runner/network speed.
    startup = delayed.pop()
    response = startup.fetch()
    assert response.json()["severity"] == "critical"
    page.locator("#check-updates-btn").click()
    result = page.locator("#update-result")
    expect(result.locator("[data-status]")).to_have_text(result.get_attribute("data-offline"))
    assert fetch.call_count == 2
    startup.fulfill(response=response)
    expect(page.locator("#update-badge")).to_be_visible()
    expect(page.locator("#update-details")).to_be_visible()


@pytest.mark.parametrize("enabled", [True, False])
def test_panel_rerender_matches_actual_preference(client, update_page, enabled):
    from playwright.sync_api import expect

    page, base, _ = update_page
    client.post("/updates/preference", json={"enabled": not enabled})
    delayed = hold_first_request(page, "**/updates/preference")
    page.goto(base)
    settings = page.locator("#settings-toggle")
    settings.click()
    box = page.locator("#auto-update-checks")
    with page.expect_request("**/updates/preference"):
        box.set_checked(enabled)
    settings.click()
    settings.click()
    expect(box).to_be_visible()
    expect(box).to_be_disabled()
    with page.expect_response("**/updates/preference"):
        delayed.pop().continue_()
    expect(box).to_be_enabled()
    assert app._update_preference() is enabled
    expect(box).to_be_checked(checked=enabled)


def test_escape_allows_work_during_delayed_preference(update_page):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    delayed = hold_first_request(page, "**/updates/preference")
    page.goto(base)
    with page.expect_request("**/updates/preference"):
        page.locator("#update-manual").click()
    page.keyboard.press("Escape")
    expect(page.locator("#update-consent")).to_be_hidden(timeout=2500)
    page.locator('#invoice-form [name="buyer_name"]').fill("Example Client")
    delayed.pop().abort()
    fetch.assert_not_called()


@pytest.mark.parametrize("already_saved", [True, False])
def test_cancel_pending_opt_in_before_or_after_server_save(update_page, already_saved):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    delayed = hold_first_request(page, "**/updates/preference")
    page.goto(base)
    with page.expect_request("**/updates/preference"):
        page.locator("#update-enable").click()
    # Hold the confirmation in one case and the entire request in the other.
    # Both orders must leave the app offline, even if a stale success arrives.
    if already_saved:
        expect(page.locator("#update-skip")).to_be_visible()
        response = delayed[0].fetch()
        assert response.json()["enabled"] is True
    with page.expect_response("**/updates/preference") as cancelled:
        if already_saved:
            page.locator("#update-skip").click()
        else:
            page.keyboard.press("Escape")
    expect(page.locator("#update-consent")).to_be_hidden()
    assert cancelled.value.json()["enabled"] is False
    if not already_saved:
        response = delayed[0].fetch()
        assert response.json()["enabled"] is False
    delayed.pop().fulfill(response=response)
    assert app._update_preference() is False
    page.locator("#settings-toggle").click()
    expect(page.locator("#auto-update-checks")).not_to_be_checked()
    fetch.assert_not_called()


def disable_session_writes(page):
    page.add_init_script("""Storage.prototype.setItem = function() {
        if (this === sessionStorage) throw new DOMException('full', 'QuotaExceededError');
    }""")


def test_no_repeat_when_session_storage_unavailable(update_page):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    fetch.return_value = release("critical")
    disable_session_writes(page)
    page.goto(base)
    page.locator("#update-enable").click()
    page.locator("#update-continue").click()
    page.locator("#settings-toggle").click()
    page.locator("#check-updates-btn").click()
    expect(page.locator("#update-result")).to_contain_text("9.9.9")
    expect(page.locator("#update-details")).to_be_hidden()
    page.locator("#update-badge").click()
    expect(page.locator("#update-details")).to_be_visible()


def saved_but_lost(route):
    # The real Flask endpoint has saved the first choice, then the response is lost.
    assert route.fetch().json()["enabled"] is True
    route.abort("connectionreset")


@pytest.mark.parametrize("readable", [True, False])
def test_settings_dropped_opt_in_response(client, update_page, monkeypatch, readable):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    client.post("/updates/preference", json={"enabled": False})
    page.goto(base)
    page.locator("#settings-toggle").click()
    box = page.locator("#auto-update-checks")
    page.route("**/updates/preference", saved_but_lost, times=1)
    if not readable:
        page.route("**/updates/state", lambda route: route.fulfill(status=503, json={}), times=1)
    with page.expect_response("**/updates/state"):
        box.click()
    expect(box).to_be_enabled()
    assert app._update_preference() is True
    fetch.assert_not_called()
    error = page.locator("#update-preference-error")
    if readable:
        expect(box).to_be_checked()
        expect(error).to_be_hidden()
        page.reload()
        expect(page.locator("#update-badge")).to_be_visible()
        fetch.assert_called_once()
    else:
        expect(box).to_be_checked(indeterminate=True)
        expect(error).to_contain_text(error.get_attribute("data-unknown"))
        with monkeypatch.context() as settings:
            settings.setattr(app_updates, "read_state", lambda path, **kwargs: {})
            page.locator("#settings-toggle").click()
            page.locator("#settings-toggle").click()
            expect(box).to_have_attribute("data-no-consent-state", "")
            expect(box).to_be_checked(indeterminate=True)
        with page.expect_response("**/updates/preference") as saved:
            box.click()
        assert saved.value.request.post_data_json["enabled"] is False
        expect(box).not_to_be_checked()
        expect(error).to_be_hidden()
        assert app._update_preference() is False
        fetch.assert_not_called()


def test_older_inflight_settings_opt_in_cannot_restore_revoked_permission(client, update_page):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    client.post("/updates/preference", json={"enabled": False})
    page.goto(base)
    page.locator("#settings-toggle").click()
    delayed = hold_first_request(page, "**/updates/preference")
    box = page.locator("#auto-update-checks")
    with page.expect_request("**/updates/preference"):
        box.check()
    second = page.context.new_page()
    second.goto(base + "/validate")
    other = second.locator("#auto-update-checks")
    with second.expect_response("**/updates/startup*"):
        other.check()
    with second.expect_response("**/updates/preference"):
        other.uncheck()
    expect(other).to_be_enabled()
    assert app._update_preference() is False
    with page.expect_response("**/updates/preference") as stale:
        delayed.pop().continue_()
    assert stale.value.status == 409
    expect(box).to_be_enabled()
    expect(box).not_to_be_checked()
    assert app._update_preference() is False
    fetch.assert_called_once()
    # A new, deliberate activation after reconciliation is still possible.
    with page.expect_response("**/updates/startup*"):
        box.check()
    assert app._update_preference() is True
    fetch.assert_called_once()


@pytest.mark.parametrize("quit_by", ["skip", "escape", "manual"])
def test_failed_response_then_cancel_keeps_startup_off(update_page, quit_by):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    page.route("**/updates/preference", saved_but_lost, times=1)
    # Neither the original reply nor the follow-up read can confirm the choice.
    page.route("**/updates/state", lambda route: route.fulfill(status=503, json={}), times=1)
    page.goto(base)
    page.locator("#update-enable").click()
    expect(page.locator("#update-consent-error")).to_be_visible()
    expect(page.locator("#update-consent-error")).to_contain_text("nicht bestätigt")
    with page.expect_response("**/updates/preference") as response:
        if quit_by == "manual":
            page.locator("#update-manual").click()
        elif quit_by == "skip":
            page.locator("#update-skip").click()
        else:
            page.keyboard.press("Escape")
    assert response.value.json()["enabled"] is False
    expect(page.locator("#update-consent")).to_be_hidden()
    page.locator("#settings-toggle").click()
    expect(page.locator("#auto-update-checks")).not_to_be_checked()
    assert app._update_preference() is False
    page.reload()
    expect(page.locator("#update-consent")).to_be_hidden()
    fetch.assert_not_called()


def test_failed_revocation_is_visible_and_can_be_retried(update_page):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    page.route("**/updates/preference", saved_but_lost, times=1)
    page.route("**/updates/state", lambda route: route.fulfill(status=503, json={}), times=1)
    page.goto(base)
    page.locator("#update-enable").click()
    expect(page.locator("#update-consent-error")).to_be_visible()
    page.route("**/updates/preference", lambda route: route.fulfill(status=503, json={}), times=1)
    page.keyboard.press("Escape")
    expect(page.locator("#toast")).to_be_visible()
    page.locator("#settings-toggle").click()
    expect(page.locator("#update-preference-error")).to_be_visible()
    box = page.locator("#auto-update-checks")
    expect(box).to_be_checked()
    box.uncheck()
    expect(page.locator("#update-preference-error")).to_be_hidden()
    expect(box).to_be_enabled()
    assert app._update_preference() is False
    fetch.assert_not_called()


@pytest.mark.parametrize("new_state", [True, False])
def test_reload_settings_honours_consent_from_another_window(client, update_page, new_state):
    from playwright.sync_api import expect

    page, base, _ = update_page
    client.post("/updates/preference", json={"enabled": not new_state})
    page.goto(base)
    if not new_state:
        expect(page.locator("#update-badge")).to_be_visible()
    second = page.context.new_page()
    second.goto(base + "/validate")
    with second.expect_response("**/updates/preference"):
        second.locator("#auto-update-checks").set_checked(new_state)
    expect(second.locator("#auto-update-checks")).to_be_enabled()
    assert app._update_preference() == new_state
    page.locator("#settings-toggle").click()
    box = page.locator("#auto-update-checks")
    expect(box).to_be_enabled()
    assert box.evaluate("e => e.defaultChecked") == new_state
    expect(box).to_be_checked(checked=new_state)


def test_delayed_settings_response_cannot_revert_completed_choice(client, update_page):
    from playwright.sync_api import expect

    page, base, _ = update_page
    client.post("/updates/preference", json={"enabled": False})
    page.goto(base)
    settings = page.locator("#settings-toggle")
    settings.click()
    box = page.locator("#auto-update-checks")
    save = hold_first_request(page, "**/updates/preference")
    with page.expect_request("**/updates/preference"):
        box.check()
    settings.click()
    panel = hold_first_request(page, "**/settings/panel*")
    with page.expect_request("**/settings/panel*"):
        settings.click()
    stale = panel.pop()
    response = stale.fetch()
    with page.expect_response("**/updates/startup*"):
        save.pop().continue_()
    stale.fulfill(response=response)
    expect(box).to_be_enabled()
    assert not box.evaluate("e => e.defaultChecked")
    expect(box).to_be_checked()
    assert app._update_preference() is True


@pytest.mark.parametrize("dismissed", [True, False])
def test_validation_retains_badge_without_second_prompt_or_network(client, update_page, dismissed):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    client.post("/updates/preference", json={"enabled": True})
    fetch.return_value = release("critical")
    if dismissed:
        page.goto(base)
        page.locator("#update-continue").click()
        expect(page.locator("#update-badge")).to_be_visible()
    else:
        assert client.post("/updates/startup").json["severity"] == "critical"
    with page.expect_response("**/updates/startup?cached=1"):
        page.goto(base + "/validate")
    expect(page.locator("#auto-update-checks")).to_be_checked()
    expect(page.locator("#update-badge")).to_be_visible()
    expect(page.locator("#update-badge")).to_have_attribute("data-severity", "critical")
    expect(page.locator("#update-details")).to_be_hidden()
    if not dismissed:
        page.goto(base)
        expect(page.locator("#update-details")).to_be_visible()
    fetch.assert_called_once()


def test_retry_if_first_local_request_never_reached_the_app(client, update_page):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    client.post("/updates/preference", json={"enabled": True})
    fetch.return_value = release("critical")
    page.route("**/updates/startup*", lambda route: route.abort(), times=1)
    with page.expect_event("requestfailed", predicate=lambda req: "/updates/startup" in req.url):
        page.goto(base)
    fetch.assert_not_called()
    with page.expect_response("**/updates/startup*"):
        page.reload()
    fetch.assert_called_once()
    expect(page.locator("#update-details")).to_be_visible()


@pytest.mark.parametrize("dismissed", [True, False])
@pytest.mark.parametrize("initially_enabled", [False, True])
def test_manual_critical_survives_language_switch(client, update_page, dismissed, initially_enabled):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    client.post("/updates/preference", json={"enabled": initially_enabled})
    fetch.return_value = {"tag_name": "v9.9.8"}
    page.goto(base)
    if initially_enabled:
        expect(page.locator("#update-badge")).to_contain_text("9.9.8")
    fetch.return_value = release("critical")
    page.locator("#settings-toggle").click()
    delayed = hold_first_request(page, "**/check-updates")
    with page.expect_request("**/check-updates"):
        page.locator("#check-updates-btn").click()
    route = delayed.pop()
    response = route.fetch()
    assert response.json()["severity"] == "critical"
    if dismissed:
        route.fulfill(response=response)
        page.locator("#update-continue").click()
        expect(page.locator("#update-badge")).to_be_visible()
    if initially_enabled:
        # The server saved the manual result. The reply may still be in flight.
        box = page.locator("#auto-update-checks")
        with page.expect_response("**/updates/preference"):
            box.uncheck()
        expect(box).to_be_enabled()
    with page.expect_response("**/updates/startup?cached=1"):
        open_language_option(page).click()
    expect(page.locator("html")).to_have_attribute("lang", "en")
    expect(page.locator("#auto-update-checks")).not_to_be_checked()
    expect(page.locator("#update-badge")).to_be_visible()
    expect(page.locator("#update-badge")).to_have_attribute("data-severity", "critical")
    expect(page.locator("#update-details")).to_be_visible(visible=not dismissed)
    expect(page.locator("#update-details-message")).to_have_text(MESSAGES["en"])
    assert app._update_preference() is False
    assert fetch.call_count == (2 if initially_enabled else 1)


def test_manual_result_while_optout_must_not_regress_after_reenable(client, update_page):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    client.post("/updates/preference", json={"enabled": True})
    fetch.return_value = {"tag_name": "v9.9.8"}
    page.goto(base)
    badge = page.locator("#update-badge")
    expect(badge).to_contain_text("9.9.8")
    page.locator("#settings-toggle").click()
    entered, finish = Event(), Event()

    def critical():
        entered.set()
        assert finish.wait(10)
        return release("critical")

    fetch.side_effect = critical
    box = page.locator("#auto-update-checks")
    try:
        page.locator("#check-updates-btn").click()
        assert entered.wait(5)
        with page.expect_response("**/updates/preference"):
            box.uncheck()
        expect(box).to_be_enabled()
        assert app._update_preference() is False
    finally:
        finish.set()
    page.locator("#update-continue").click()
    expect(badge).to_have_attribute("data-severity", "critical")
    expect(badge).to_contain_text("9.9.9")
    with page.expect_response("**/updates/startup*") as enabled:
        box.check()
    info = enabled.value.json()
    assert (info["latest"], info["severity"]) == ("9.9.9", "critical")
    page.reload()
    expect(badge).to_have_attribute("data-severity", "critical")
    expect(badge).to_contain_text("9.9.9")
    assert fetch.call_count == 2


@pytest.mark.parametrize("offline", [False, True])
def test_open_release_dialog_tracks_later_successful_check(client, update_page, offline):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    client.post("/updates/preference", json={"enabled": True})
    page.goto(base)
    badge = page.locator("#update-badge")
    expect(badge).to_be_visible()
    page.locator("#settings-toggle").click()
    if offline:
        fetch.side_effect = OSError("offline")
    else:
        fetch.return_value = {"tag_name": "v" + app.APP_VERSION}
    delayed = hold_first_request(page, "**/check-updates")
    with page.expect_request("**/check-updates"):
        page.locator("#check-updates-btn").click()
    badge.click()
    link = page.locator('#update-details a[href$="/v9.9.9"]')
    expect(link).to_be_visible()
    delayed.pop().continue_()
    result = page.locator("#update-result")
    status = result.get_attribute("data-offline" if offline else "data-uptodate")
    expect(result.locator("[data-status]")).to_have_text(status)
    expect(badge).to_be_visible(visible=offline)
    expect(page.locator("#update-details")).to_be_visible(visible=offline)
    expect(link).to_be_visible(visible=offline)
    assert fetch.call_count == 2


@pytest.mark.parametrize("escape", [True, False])
@pytest.mark.parametrize("hold_save", [False, True])
def test_critical_notice_is_not_lost_by_export(client, update_page, escape, hold_save):
    """Reproduce focus and activation in one frame, with an isolated fictional invoice."""
    from playwright.sync_api import expect

    page, base, fetch = update_page
    client.post("/updates/preference", json={"enabled": True})
    fetch.return_value = release("critical")
    delayed = hold_first_request(page, "**/updates/startup*")
    with page.expect_request("**/updates/startup*"):
        page.goto(base)
    fill_invoice(page)
    price = page.locator("#invoice-form [name=unit_price]")
    price.focus()
    delayed.pop().continue_()
    expect(page.locator("#update-badge")).to_be_visible()
    expect(page.locator("#update-details")).to_be_hidden()
    # Blur can show the warning while the export still awaits its first save.
    if hold_save:
        held = hold_first_request(page, "**/settings/autosave*")
    with page.expect_request("**/settings/autosave*"):
        page.locator("#generate-btn").evaluate("btn => { btn.focus(); btn.click(); }")
    expect(page.locator("#update-details")).to_be_visible()
    expect(page.locator("#generate-btn")).to_be_disabled()
    assert not list(app.OUTPUT_DIR.glob("*.pdf"))
    if escape:
        page.keyboard.press("Escape")
        if hold_save:
            held.pop().continue_()
        expect(page.locator("#generate-btn")).to_be_enabled()
        expect(price).to_have_value("100")
        assert not list(app.OUTPUT_DIR.glob("*.pdf"))
        page.locator("#generate-btn").click()
    else:
        page.locator("#update-continue").click()
        if hold_save:
            held.pop().continue_()
    result = page.locator(".actions a").first
    expect(result).to_be_visible()
    assert len(list(app.OUTPUT_DIR.glob("*.pdf"))) == 1
    result.click()
    expect(page.locator("#update-badge")).to_be_visible()
    expect(page.locator("#update-details")).to_be_hidden()
    fetch.assert_called_once()


def test_newer_notice_retires_previous_manual_download_link(client, update_page):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    client.post("/updates/preference", json={"enabled": False})
    fetch.return_value = {"tag_name": "v9.9.8"}
    page.goto(base)
    page.locator("#settings-toggle").click()
    page.locator("#check-updates-btn").click()
    obsolete = page.locator('#update-result a[href$="/v9.9.8"]')
    expect(obsolete).to_be_visible()
    fetch.return_value = release("critical")
    page.locator("#auto-update-checks").check()
    expect(page.locator('#update-details a[href$="/v9.9.9"]')).to_be_visible()
    page.locator("#update-continue").click()
    expect(page.locator("#update-badge")).to_contain_text("9.9.9")
    expect(obsolete).to_be_hidden()
    expect(page.locator('#update-result a[href$="/v9.9.9"]')).to_be_visible()
    assert fetch.call_count == 2


def test_failed_optout_after_panel_close_is_visible_and_retryable(client, update_page, monkeypatch):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    client.post("/updates/preference", json={"enabled": True})
    page.goto(base)
    expect(page.locator("#update-badge")).to_be_visible()
    toggle = page.locator("#settings-toggle")
    toggle.click()
    box = page.locator("#auto-update-checks")
    delayed = hold_first_request(page, "**/updates/preference")
    with page.expect_request("**/updates/preference"):
        box.uncheck()
    toggle.click()
    expect(page.locator("#settings-pane")).to_be_hidden()
    write = app._write_json

    def reject_settings_write(path, data):
        if path.name == "update-check.json":
            raise PermissionError("Test-only write failure")
        return write(path, data)

    with monkeypatch.context() as settings:
        settings.setattr(app, "_write_json", reject_settings_write)
        with page.expect_response("**/updates/state") as sync:
            delayed.pop().continue_()
        assert sync.value.json()["enabled"] is True
    expect(page.locator("#toast")).to_be_visible()
    assert app._update_preference() is True
    toggle.click()
    expect(box).to_be_checked()
    with page.expect_response("**/updates/preference") as retry:
        box.uncheck()
    assert retry.value.json()["enabled"] is False
    expect(page.locator("#update-preference-error")).to_be_hidden()
    assert app._update_preference() is False
    fetch.assert_called_once()


def test_pending_manual_status_survives_panel_rerender(client, update_page):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    client.post("/updates/preference", json={"enabled": False})
    fetch.side_effect = OSError("offline")
    page.goto(base)
    toggle = page.locator("#settings-toggle")
    toggle.click()
    button = page.locator("#check-updates-btn")
    delayed = hold_first_request(page, "**/check-updates")
    with page.expect_request("**/check-updates"):
        button.click()
    toggle.click()
    toggle.click()
    expect(button).to_be_visible()
    expect(button).to_be_disabled()
    result = page.locator("#update-result")
    status = result.locator("[data-status]")
    expect(status).to_have_text(result.get_attribute("data-checking"))
    with page.expect_response("**/check-updates") as manual:
        delayed.pop().continue_()
    assert manual.value.json()["error"] == "offline"
    expect(status).to_be_visible()
    expect(status).to_have_text(result.get_attribute("data-offline"))
    expect(button).to_be_enabled()
    fetch.assert_called_once()


def test_no_repeat_on_reload_when_session_storage_unavailable(update_page):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    fetch.return_value = release("critical")
    disable_session_writes(page)
    page.goto(base)
    page.locator("#update-enable").click()
    page.locator("#update-continue").click()
    expect(page.locator("#update-details")).to_be_hidden()
    page.reload()
    expect(page.locator("#update-badge")).to_be_visible()
    expect(page.locator("#update-badge")).to_have_attribute("data-severity", "critical")
    expect(page.locator("#update-details")).to_be_hidden()
    fetch.assert_called_once()


def test_panel_read_failure_preserves_critical_startup_reply(client, update_page, monkeypatch):
    from pathlib import Path

    from playwright.sync_api import expect

    page, base, fetch = update_page
    client.post("/updates/preference", json={"enabled": True})
    fetch.return_value = release("critical")
    delayed = hold_first_request(page, "**/updates/startup*")
    with page.expect_request("**/updates/startup*"):
        page.goto(base)
    expect(page.locator("#settings-toggle")).to_be_visible()
    route = delayed.pop()
    reply = route.fetch()
    assert reply.json()["severity"] == "critical" and reply.json()["enabled"] is True
    read = Path.read_text

    def transient(path, *args, **kwargs):
        if path == app.BASE / "update-check.json":
            raise PermissionError("Temporary read failure")
        return read(path, *args, **kwargs)

    with monkeypatch.context() as settings:
        settings.setattr(Path, "read_text", transient)
        page.locator("#settings-toggle").click()
        box = page.locator("#auto-update-checks")
        expect(box).to_have_attribute("data-no-consent-state", "")
        # A failed read must never look like a confirmed opt-out.
        assert (box.is_checked() or box.evaluate("b => b.indeterminate")
                or page.locator("#update-preference-error").is_visible())
    assert app._update_preference() is True
    route.fulfill(response=reply)
    expect(page.locator("#update-badge")).to_be_visible()
    expect(page.locator("#update-details")).to_be_visible()
    fetch.assert_called_once()


def hold_critical_manual_reply(page):
    """The local server has the notice, but navigation interrupts delivery."""
    from playwright.sync_api import expect

    delayed = hold_first_request(page, "**/check-updates")
    button = page.locator("#check-updates-btn")
    with page.expect_request("**/check-updates"):
        button.click()
    expect(button).to_be_disabled()
    assert delayed.pop().fetch().json()["severity"] == "critical"


@pytest.mark.parametrize("defer_until_export", [False, True])
def test_validation_check_survives_first_manual_choice(client, update_page, defer_until_export):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    fetch.return_value = release("critical")
    assert app._update_preference() is None
    page.goto(base + "/validate")
    hold_critical_manual_reply(page)
    if defer_until_export:
        delayed = hold_first_request(page, "**/updates/startup?cached=1")
    page.locator(".back-link a").click()
    expect(page.locator("#update-consent")).to_be_visible()
    page.locator("#update-manual").click()
    expect(page.locator("#update-consent")).to_be_hidden()
    assert app._update_preference() is False
    assert client.post("/updates/startup?cached=1").json["severity"] == "critical"
    if defer_until_export:
        fill_invoice(page)
        price = page.locator("#invoice-form [name=unit_price]")
        price.focus()
        delayed.pop().continue_()
        expect(page.locator("#update-badge")).to_be_visible()
        expect(page.locator("#update-details")).to_be_hidden()
        # A blur can also open the deferred dialog on the next animation frame.
        # Exercise the export guard by moving focus and clicking in one frame.
        page.locator("#generate-btn").evaluate("btn => { btn.focus(); btn.click(); }")
    expect(page.locator("#update-details")).to_be_visible()
    assert not list(app.OUTPUT_DIR.glob("*.pdf"))
    page.keyboard.press("Escape")
    expect(page.locator("#generate-btn")).to_be_enabled()
    assert not list(app.OUTPUT_DIR.glob("*.pdf"))
    if defer_until_export:
        page.locator("#generate-btn").click()
        expect(page.locator(".actions a").first).to_be_visible()
        expect(page.locator("#update-details")).to_be_hidden()
        assert len(list(app.OUTPUT_DIR.glob("*.pdf"))) == 1
    fetch.assert_called_once()


def test_pending_manual_reload_when_session_storage_unavailable(client, update_page):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    client.post("/updates/preference", json={"enabled": False})
    fetch.return_value = release("critical")
    disable_session_writes(page)
    page.goto(base)
    page.locator("#settings-toggle").click()
    hold_critical_manual_reply(page)
    page.reload()
    assert client.post("/updates/startup?cached=1").json["severity"] == "critical"
    expect(page.locator("#update-badge")).to_be_visible()
    expect(page.locator("#update-badge")).to_have_attribute("data-severity", "critical")
    expect(page.locator("#update-details")).to_be_visible()
    fetch.assert_called_once()


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("path", ["/", "/validate"])
def test_preference_during_language_change(client, update_page, monkeypatch, enabled, path):
    from playwright.sync_api import expect

    entered, resume, done = Event(), Event(), Event()
    page, base, fetch = update_page
    client.post("/updates/preference", json={"enabled": not enabled})
    page.goto(base + path)
    if path == "/":
        if not enabled:
            expect(page.locator("#update-badge")).to_be_visible()
        page.locator("#settings-toggle").click()
    cb = page.locator("#auto-update-checks")
    expect(cb).to_be_checked(checked=not enabled)
    original = app._write_json

    def pause_write(target, data, *args, **kw):
        if target.name == "update-check.json" and data.get("enabled") is enabled:
            entered.set()
            assert resume.wait(timeout=10)
            result = original(target, data, *args, **kw)
            done.set()
            return result
        return original(target, data, *args, **kw)

    monkeypatch.setattr(app, "_write_json", pause_write)
    try:
        cb.click()
        assert entered.wait(timeout=5)
        expect(cb).to_be_disabled()
        open_language_option(page).click(no_wait_after=True)
        expect(page.locator("html")).to_have_attribute("lang", "de")
    finally:
        resume.set()
    assert done.wait(timeout=5)
    assert client.get("/updates/state").json["enabled"] is enabled
    expect(page.locator("html")).to_have_attribute("lang", "en")
    expect(cb).to_be_enabled()
    expect(cb).to_be_checked(checked=enabled)


def test_server_order_before_export(update_page, client):
    """The first click arrives last. The critical result must still guard export."""
    from playwright.sync_api import expect

    page, base, fetch = update_page
    client.post("/updates/preference", json={"enabled": False})
    fetch.return_value = {"tag_name": "v9.9.8"}
    page.goto(base)
    fill_invoice(page)
    page.locator("#settings-toggle").click()
    delayed = hold_first_request(page, "**/check-updates")
    with page.expect_request("**/check-updates"):
        page.locator("#check-updates-btn").click()
    with page.expect_response("**/updates/startup"):
        page.locator("#auto-update-checks").check()
    expect(page.locator("#update-badge")).to_contain_text("9.9.8")
    page.locator("#settings-toggle").click()
    page.locator("#invoice-form [name=unit_price]").focus()
    fetch.return_value = release("critical")
    delayed.pop().continue_()
    expect(page.locator("#check-updates-btn")).to_be_enabled()
    assert client.post("/updates/startup?cached=1").json["severity"] == "critical"
    assert fetch.call_count == 2
    expect(page.locator("#update-details")).to_be_hidden()
    page.locator("#generate-btn").evaluate("btn => { btn.focus(); btn.click(); }")
    page.locator("#update-details[open], .actions a").first.wait_for()
    assert not list(app.OUTPUT_DIR.glob("*.pdf")), "PDF generated before critical warning"
    expect(page.locator("#update-details")).to_be_visible()
    expect(page.locator("#update-badge")).to_contain_text("9.9.9")
    expect(page.locator("#update-result [data-available]")).to_contain_text("9.9.9")


def test_manual_nav_without_session_storage(update_page, client):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    client.post("/updates/preference", json={"enabled": False})
    fetch.return_value = release("critical")
    disable_session_writes(page)
    page.goto(base + "/validate")
    hold_critical_manual_reply(page)
    page.locator(".back-link a").click()
    expect(page.locator("#invoice-form")).to_be_visible()
    assert client.post("/updates/startup?cached=1").json["severity"] == "critical"
    expect(page.locator("#update-details")).to_be_visible()
    fetch.assert_called_once()


def test_critical_nav_without_session_storage(update_page, client):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    client.post("/updates/preference", json={"enabled": True})
    fetch.return_value = release("critical")
    disable_session_writes(page)
    page.goto(base)
    page.locator("#update-continue").click()
    page.goto(base + "/validate")
    page.locator(".back-link a").click()
    expect(page.locator("#invoice-form")).to_be_visible()
    expect(page.locator("#update-badge")).to_be_visible()
    expect(page.locator("#update-details")).to_be_hidden()
    fetch.assert_called_once()


def test_initial_response_lost(update_page, client):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    page.route("**/updates/preference", saved_but_lost, times=1)
    page.goto(base)
    with page.expect_response("**/updates/state"):
        page.locator("#update-enable").click()
    expect(page.locator("#update-consent")).to_be_hidden()
    expect(page.locator("#update-consent-error")).to_be_hidden()
    assert client.get("/updates/state").json["enabled"] is True
    fetch.assert_not_called()
    page.reload()
    expect(page.locator("#update-badge")).to_be_visible()
    fetch.assert_called_once()
