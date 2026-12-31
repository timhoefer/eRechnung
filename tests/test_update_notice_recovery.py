"""Known critical notices must reach the editor before export, even after interruptions."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

import pytest
from test_browser_workflows import browser as browser
from test_browser_workflows import browser_session, fill_invoice, open_language_option
from test_issuer_profiles import FORM
from test_issuer_profiles import client as client
from test_updates import START, set_pref
from test_updates import second_instance as second_instance
from test_updates_browser import release
from test_updates_browser import update_page as update_page

import app
import app_updates


@contextmanager
def slow_refresh(client, monkeypatch):
    """Seed yesterday's result and keep the new request pending throughout the export."""
    set_pref(client, True)
    monkeypatch.setattr(app_updates, "fetch_release", lambda: release("critical"))
    assert client.post(START).json["severity"] == "critical"
    path = app.BASE / "update-check.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    state["last_attempt"] -= app_updates.INTERVAL_NS
    path.write_text(json.dumps(state), encoding="utf-8")
    started, finish = Event(), Event()

    def offline():
        started.set()
        assert finish.wait(timeout=45), "The editor waited for the external service"
        raise OSError("offline")

    fetch = Mock(side_effect=offline)
    monkeypatch.setattr(app_updates, "fetch_release", fetch)
    try:
        yield started
        fetch.assert_called_once()
    finally:
        finish.set()


def attempt_export(extension):
    # Populate the real form and click in one task so a late modal cannot
    # intercept a field halfway through the test. Never dismiss the notice.
    script = """((extension, data) => {
        if (document.querySelector('#update-details').open) return false;
        const form = document.querySelector('#invoice-form');
        if (extension === 'xml') {
            document.querySelector('#format-trigger').click();
            document.querySelector('[data-profile=xrechnung]').click();
        }
        for (const [name, value] of Object.entries(data)) {
            const field = form.querySelector('[name="' + name + '"]');
            field.value = value;
            for (const type of ['input', 'change']) {
                field.dispatchEvent(new Event(type, {bubbles: true}));
            }
        }
        if (!form.checkValidity()) throw new Error('Invalid invoice fixture');
        document.querySelector('#generate-btn').click();
        return true;
    })"""
    return f"{script}({json.dumps(extension)}, {json.dumps(FORM)})"


def assert_export_warned(page, extension="pdf"):
    from playwright.sync_api import expect

    clicked = page.evaluate(attempt_export(extension))
    page.wait_for_selector("#update-details[open], .actions a", timeout=15000)
    assert not list(app.OUTPUT_DIR.glob("*." + extension)), "Invoice saved before warning"
    expect(page.locator("#update-details")).to_be_visible()
    expect(page.locator("#update-badge")).to_have_attribute("data-severity", "critical")
    return clicked


@pytest.mark.parametrize("extension", ["pdf", "xml"])
def test_cached_critical_while_refreshing(client, update_page, monkeypatch, extension):
    page, base, _ = update_page
    with slow_refresh(client, monkeypatch) as started:
        page.goto(base)
        assert started.wait(timeout=5)
        clicked = assert_export_warned(page, extension)
        # Acknowledging a notice shown at startup only closes the dialog.
        # A notice shown at export time continues the original click.
        page.locator("#update-continue").click()
        if not clicked:
            assert page.evaluate(attempt_export(extension))
        page.locator(".actions a").first.wait_for(timeout=15000)
        assert len(list(app.OUTPUT_DIR.glob("*." + extension))) == 1


def test_manual_result_stored_but_not_delivered(update_page, client):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    set_pref(client, False)
    fetch.return_value = release("critical")
    page.goto(base)
    page.locator("#settings-toggle").click()

    def drop_after_server_success(route):
        assert route.fetch().json()["severity"] == "critical"
        route.abort("connectionreset")

    page.route("**/check-updates", drop_after_server_success, times=1)
    with page.expect_event("requestfailed", predicate=lambda req: "/check-updates" in req.url):
        page.locator("#check-updates-btn").click()
    expect(page.locator("#check-updates-btn")).to_be_enabled()
    assert client.post(START + "?cached=1").json["severity"] == "critical"
    if not page.locator("#update-details").is_visible():
        page.locator("#settings-toggle").click()
    assert_export_warned(page)
    fetch.assert_called_once()


def test_back_language_critical(client, browser, monkeypatch):
    """A real back/forward-cache restore skips load. Use regular Chromium, not the shell."""
    from playwright.sync_api import Error

    if browser.browser_type.name != "chromium":
        pytest.skip("This reproduction uses Chromium with its normal browser cache settings")
    app.BASE.mkdir(exist_ok=True)
    monkeypatch.setattr(
        app,
        "ANNOUNCEMENT",
        {
            "id": "test",
            "auto_open": False,
            "items": [{"icon": "invoice", "title": {"de": "Test"}, "text": {"de": "Test"}}],
        },
    )
    fetch = Mock(return_value=release("critical"))
    monkeypatch.setattr(app_updates, "fetch_release", fetch)
    set_pref(client, False)
    try:
        instance = browser.browser_type.launch(
            channel=os.environ.get("ERECHNUNG_BROWSER_CHANNEL") or "chromium",
            ignore_default_args=["--disable-back-forward-cache"],
        )
    except Error as exc:
        if os.environ.get("ERECHNUNG_REQUIRE_BROWSER") == "1":
            raise
        pytest.skip(f"Full Chromium browser unavailable: {exc}")
    try:
        with browser_session(instance, monkeypatch) as (page, base):
            page.add_init_script(
                'window.addEventListener("pageshow",e=>window.__persisted = e.persisted)'
            )
            page.goto(base)
            fill_invoice(page)
            page.wait_for_load_state("networkidle")
            open_language_option(page).click()
            page.wait_for_selector('html[lang="en"]', state="attached")
            page.locator("#settings-toggle").click()
            delayed = []
            page.route("**/check-updates*", lambda route: delayed.append(route))
            with page.expect_request("**/check-updates*"):
                page.locator("#check-updates-btn").click()
            assert delayed.pop().fetch().json()["severity"] == "critical"
            page.go_back(timeout=10000, wait_until="commit")
            page.wait_for_selector('html[lang="de"]', state="attached")
            page.wait_for_function("() => typeof window.__persisted === 'boolean'")
            if not page.evaluate("window.__persisted"):
                pytest.skip("Browser reloaded the page instead of restoring it from cache")
            assert client.post(START + "?cached=1").json["severity"] == "critical"
            assert_export_warned(page)
            fetch.assert_called_once()
    finally:
        instance.close()


def test_second_start_uses_first_start_result(client, second_instance, update_page):
    """Two servers share one settings file. Only the first may contact the service."""
    page, base, fetch = update_page
    set_pref(client, True)
    started, finish = Event(), Event()

    def delayed():
        started.set()
        assert finish.wait(timeout=30)
        return release("critical")

    fetch.side_effect = delayed
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(second_instance.post, START)
        try:
            assert started.wait(timeout=5)
            with page.expect_response("**/updates/startup*", timeout=10000):
                page.goto(base)
        finally:
            finish.set()
        assert first.result(timeout=5).json["severity"] == "critical"
    page.wait_for_selector("#update-badge[data-severity=critical]")
    assert_export_warned(page)
    assert client.post(START + "?cached=1").json["severity"] == "critical"
    fetch.assert_called_once()


def test_auto_read_failure_after_response(client, update_page):
    """A brief local read outage just after a successful check must not lose the notice."""
    page, base, fetch = update_page
    set_pref(client, True)
    original = Path.read_text
    fetch.return_value = release("critical")
    failures = []

    def transient(self, *args, **kwargs):
        if self == app.BASE / "update-check.json" and fetch.called and len(failures) < 2:
            failures.append(self)
            raise OSError("Temporary storage error")
        return original(self, *args, **kwargs)

    with patch.object(Path, "read_text", transient):
        with page.expect_response("**/updates/startup*"):
            page.goto(base)
    assert failures
    page.wait_for_selector("#update-badge[data-severity=critical]")
    assert_export_warned(page)
    assert client.post(START + "?cached=1").json["severity"] == "critical"
    fetch.assert_called_once()


def test_export_reads_new_warning_from_other_window(client, second_instance, update_page):
    page, base, fetch = update_page
    set_pref(client, False)
    page.goto(base)
    set_pref(second_instance, True)
    fetch.return_value = release("critical")
    assert second_instance.post(START).json["severity"] == "critical"
    assert_export_warned(page)
    fetch.assert_called_once()


def test_local_read_cannot_turn_failed_manual_check_into_success(client, update_page):
    from playwright.sync_api import expect

    page, base, fetch = update_page
    set_pref(client, True)
    fetch.return_value = {"tag_name": "v1.0.0"}
    with page.expect_response("**/updates/startup"):
        page.goto(base)
    page.locator("#settings-toggle").click()
    page.route("**/check-updates", lambda route: route.abort(), times=1)
    with page.expect_response("**/updates/notice*"):
        page.locator("#check-updates-btn").click()
    result = page.locator("#update-result")
    expect(result.locator("[data-status]")).to_have_text(result.get_attribute("data-offline"))
    fetch.assert_called_once()


def test_notice_read_is_localized_and_read_only(client, monkeypatch):
    app.BASE.mkdir(exist_ok=True)
    fetch = Mock(return_value=release("critical"))
    monkeypatch.setattr(app_updates, "fetch_release", fetch)
    assert set_pref(client, True) == {"enabled": True}
    assert client.post(START).json["severity"] == "critical"
    path = app.BASE / "update-check.json"
    saved = path.read_bytes()
    with patch.object(app, "data_lock", side_effect=AssertionError("Must not block on dispatch")):
        response = client.get("/updates/notice?lang=en")
        assert response.headers["Cache-Control"] == "no-store"
        assert response.json["message"] == "Please <b>check</b>"
        assert client.get("/updates/notice?lang=de").json["message"] == "Bitte <b>prüfen</b>"
    assert path.read_bytes() == saved
    set_pref(client, False)
    assert client.get("/updates/notice").json["latest"] is None
    fetch.assert_called_once()


def test_aborted_check_defers_local_retry_until_restored_page(client, update_page):
    """WebKit aborts a pending fetch before firing pagehide on navigation."""
    page, base, fetch = update_page
    set_pref(client, False)
    page.goto(base)
    page.locator("#settings-toggle").click()
    page.locator("#check-updates-btn").wait_for()
    # Trigger the abort and leave in the same event-loop turn, as a webview
    # does. The departing document must never start another network request.
    departing = page.evaluate("""async () => {
        const original = window.fetch;
        window.noticeReads = 0;
        window.fetch = (url, options) => {
            if (url === "/check-updates") return Promise.reject(new TypeError("navigation"));
            if (String(url).startsWith("/updates/notice")) ++window.noticeReads;
            return original(url, options);
        };
        document.getElementById("check-updates-btn").click();
        await Promise.resolve();
        window.dispatchEvent(new PageTransitionEvent("pagehide", {persisted:true}));
        return window.noticeReads;
    }""")
    assert departing == 0
    with page.expect_response("**/updates/notice*"):
        page.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true}))")
    assert page.evaluate("window.noticeReads") == 1
    fetch.assert_not_called()
