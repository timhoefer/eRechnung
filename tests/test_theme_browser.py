"""Theme switch on the editor and validation page, with isolated browser storage."""

import json
import threading

import pytest
from test_browser_workflows import browser as browser
from test_browser_workflows import browser_session, open_editor, open_language_option
from test_browser_workflows import live_page as live_page
from test_issuer_profiles import client as client

import app as m


def expect_theme(page, theme):
    from playwright.sync_api import expect

    switch = page.locator("button#theme-toggle")
    expect(page.locator("html")).to_have_attribute("data-theme", theme)
    expect(switch).to_have_role("switch")
    expect(switch).to_have_attribute("aria-checked", "true" if theme == "dark" else "false")
    sun, moon = switch.locator(".icon-sun"), switch.locator(".icon-moon")
    expect(sun).to_be_visible()
    expect(moon).to_be_visible()
    for shape in (sun.locator("circle"), moon.locator("path")):
        expect(shape).to_have_css("fill", "none")

    def center_x(icon):
        box = icon.bounding_box()
        return box["x"] + box["width"] / 2

    assert center_x(sun) < center_x(switch) < center_x(moon)


@pytest.mark.parametrize("path", ["/", "/validate"])
def test_theme_follows_system_until_keyboard_selection(live_page, path):
    page, _ = live_page
    page.emulate_media(color_scheme="light")
    open_editor(live_page, path)
    expect_theme(page, "light")
    page.emulate_media(color_scheme="dark")
    expect_theme(page, "dark")
    assert page.evaluate("localStorage.getItem('erechnung-theme')") is None
    switch = page.locator("#theme-toggle")
    switch.press("Space")
    expect_theme(page, "light")
    switch.press("Enter")
    expect_theme(page, "dark")
    page.emulate_media(color_scheme="light")
    expect_theme(page, "dark")


@pytest.mark.parametrize("path", ["/", "/validate"])
def test_theme_halves_select_and_persist_even_when_already_active(live_page, path):
    page, _ = live_page
    page.emulate_media(color_scheme="light")
    open_editor(live_page, path)
    switch = page.locator("#theme-toggle")
    for theme, fraction, system in [("dark", 0.75, "light"), ("light", 0.25, "dark")]:
        box = switch.bounding_box()
        for _ in range(2):
            switch.click(position={"x": box["width"] * fraction, "y": box["height"] / 2})
            expect_theme(page, theme)
        assert page.evaluate("localStorage.getItem('erechnung-theme')") == theme
        page.emulate_media(color_scheme=system)
        page.reload()
        expect_theme(page, theme)


def test_choice_syncs_between_open_pages(live_page):
    page, base = live_page
    page.emulate_media(color_scheme="light")
    open_editor(live_page)
    other = page.context.new_page()
    try:
        other.emulate_media(color_scheme="light")
        other.goto(base + "/validate")
        page.locator("#theme-toggle .icon-moon").click()
        expect_theme(other, "dark")
        other.locator("#theme-toggle .icon-sun").click()
        expect_theme(page, "light")
    finally:
        other.close()


def test_theme_without_storage(live_page):
    page, _ = live_page
    page.add_init_script("""Object.defineProperty(window, 'localStorage', {
      get() { throw new DOMException('unavailable', 'SecurityError'); }
    });""")
    page.emulate_media(color_scheme="dark")
    open_editor(live_page)
    expect_theme(page, "dark")
    page.locator("#theme-toggle .icon-sun").click()
    expect_theme(page, "light")


def test_desktop_theme_survives_new_port(live_page, browser, monkeypatch):
    monkeypatch.setitem(m.app.config, "DESKTOP", True)
    page, base = live_page
    page.emulate_media(color_scheme="light")
    open_editor(live_page)
    expect_theme(page, "light")
    page.emulate_media(color_scheme="dark")
    expect_theme(page, "dark")
    assert not (m.BASE / "appearance.json").exists()
    page.emulate_media(color_scheme="light")
    with page.expect_response("**/settings/theme") as saved:
        page.locator("#theme-toggle .icon-moon").click()
    assert saved.value.ok
    page.reload()
    expect_theme(page, "dark")
    # Keep the original port occupied and the browser context identical.
    with browser_session(browser, monkeypatch) as (_, second_base):
        assert base != second_base
        page.goto(second_base + "/")
        assert page.evaluate("localStorage.getItem('erechnung-theme')") is None
        expect_theme(page, "dark")
        with page.expect_response("**/settings/theme") as saved:
            page.locator("#theme-toggle .icon-sun").click()
        assert saved.value.ok
        # A later launch can reuse the original port and its outdated storage.
        page.goto(base + "/")
        expect_theme(page, "light")
        page.goto("about:blank")


def test_desktop_theme_without_local_storage(live_page, monkeypatch):
    monkeypatch.setitem(m.app.config, "DESKTOP", True)
    page, _ = live_page
    page.add_init_script("""Object.defineProperty(window, 'localStorage', {
      get() { throw new DOMException('unavailable', 'SecurityError'); }
    });""")
    page.emulate_media(color_scheme="dark")
    open_editor(live_page, "/validate")
    with page.expect_response("**/settings/theme") as saved:
        page.locator("#theme-toggle .icon-sun").click()
    assert saved.value.ok
    page.reload()
    expect_theme(page, "light")


def test_desktop_theme_invalid_storage_keeps_switch_usable(live_page, monkeypatch):
    monkeypatch.setitem(m.app.config, "DESKTOP", True)
    (m.BASE / "appearance.json").mkdir(parents=True)
    page, _ = live_page
    page.emulate_media(color_scheme="light")
    open_editor(live_page)
    expect_theme(page, "light")
    with page.expect_response("**/settings/theme") as saved:
        page.locator("#theme-toggle .icon-moon").click()
    assert saved.value.status == 503
    page.reload()
    expect_theme(page, "dark")


def test_theme_is_desktop_only_validated_and_independent_of_archive(client, monkeypatch):
    path = "/settings/theme"
    assert client.post(path, json={"theme": "dark"}).status_code == 404
    monkeypatch.setitem(m.app.config, "DESKTOP", True)
    monkeypatch.setattr(m, "_archive_initialized", False)
    monkeypatch.setattr(m, "DATA_DIR", m.BASE / "disconnected")
    assert client.post(path, headers={"Origin": "https://example.org"}, json={"theme": "dark"}).status_code == 403
    assert client.post(path, data={"theme": "dark"}).status_code == 400
    for value in ("auto", None, ["dark"]):
        assert client.post(path, json={"theme": value}).status_code == 400
    for fields in ({"page": 2}, {"sequence": 1}, {"page": 1, "sequence": -1}, {"page": [], "sequence": 2}):
        assert client.post(path, json={"theme": "dark", **fields}).status_code == 400
    assert not (m.BASE / "appearance.json").exists()
    assert client.post(path, json={"theme": "dark", "other": 1}).status_code == 200
    assert json.loads((m.BASE / "appearance.json").read_text()) == {"theme": "dark"}
    assert not m.DATA_DIR.exists()


def test_desktop_fast_switch_preserves_last_selection(live_page, monkeypatch):
    monkeypatch.setitem(m.app.config, "DESKTOP", True)
    page = open_editor(live_page)
    pending = []
    page.route("**/settings/theme", lambda route: pending.append(route), times=1)
    with page.expect_request("**/settings/theme"):
        page.locator("#theme-toggle .icon-moon").click()
    with page.expect_response(lambda r: r.url.endswith("/settings/theme")
                              and r.request.post_data_json["theme"] == "light") as saved:
        page.locator("#theme-toggle .icon-sun").click()
    assert saved.value.ok
    expect_theme(page, "light")
    # Even the responses can arrive in reverse order.
    with page.expect_response("**/settings/theme") as earlier:
        pending[0].continue_()
    assert earlier.value.ok
    assert json.loads((m.BASE / "appearance.json").read_text()) == {"theme": "light"}


def test_desktop_exit_drains_both_received_theme_choices(live_page, monkeypatch):
    """Closing the window must not strand the last click in the old document."""
    monkeypatch.setitem(m.app.config, "DESKTOP", True)
    page = open_editor(live_page, "/validate")
    settings = m.BASE / "appearance.json"
    first, second, resume = threading.Event(), threading.Event(), threading.Event()
    original, parse = m._write_json, m.app.request_class.get_json

    def write(target, data, *args, **kwargs):
        if target == settings and data["theme"] == "dark":
            first.set()
            assert resume.wait(10)
        return original(target, data, *args, **kwargs)

    def received(request, *args, **kwargs):
        data = parse(request, *args, **kwargs)
        if request.path == "/settings/theme" and data["theme"] == "light":
            second.set()
        return data

    monkeypatch.setattr(m, "_write_json", write)
    monkeypatch.setattr(m.app.request_class, "get_json", received)
    try:
        page.locator("#theme-toggle .icon-moon").click()
        assert first.wait(5)
        page.locator("#theme-toggle .icon-sun").click()
        assert second.wait(5)
        page.close()
        assert not m.app_updates.wait_for_preferences(timeout=0)
    finally:
        resume.set()
    assert m.app_updates.wait_for_preferences(timeout=5)
    assert json.loads(settings.read_text()) == {"theme": "light"}


@pytest.mark.parametrize(("path", "fail_first"), [("/", False), ("/validate", False), ("/validate", True)])
def test_desktop_language_switch_waits_for_last_theme(live_page, monkeypatch, path, fail_first):
    """A second click must reach the desktop even if the first write is slow."""
    from playwright.sync_api import expect

    monkeypatch.setitem(m.app.config, "DESKTOP", True)
    page = open_editor(live_page, path)
    first, resume = threading.Event(), threading.Event()
    original = m._write_json
    settings = m.BASE / "appearance.json"

    def write(target, data, *args, **kwargs):
        if target == settings and data["theme"] == "dark":
            first.set()
            assert resume.wait(10)
            if fail_first:
                raise PermissionError("Temporary theme write failure")
        return original(target, data, *args, **kwargs)

    monkeypatch.setattr(m, "_write_json", write)
    try:
        page.locator("#theme-toggle .icon-moon").click()
        assert first.wait(5)
        page.locator("#theme-toggle .icon-sun").click()
        # A cancelled navigation is resumed after saving. Unlike a raw click,
        # dispatchEvent also lets us verify the native navigation was prevented.
        assert open_language_option(page).evaluate("""link => !link.dispatchEvent(
            new MouseEvent('click', { bubbles: true, cancelable: true }))""")
        # The new page must read the final value before painting.
        assert page.locator("html").get_attribute("lang") == "de"
    finally:
        resume.set()
    expect(page.locator("html")).to_have_attribute("lang", "en")
    assert json.loads(settings.read_text()) == {"theme": "light"}
    expect_theme(page, "light")


@pytest.mark.parametrize("desktop", [False, True])
def test_recovery_pages_can_render_theme_without_issuer_context(client, monkeypatch, desktop):
    monkeypatch.setitem(m.app.config, "DESKTOP", desktop)
    m.BASE.mkdir(parents=True, exist_ok=True)
    (m.BASE / "appearance.json").write_text('{"theme":"dark"}', encoding="utf-8")
    m.SELLER_FILE.write_text("{", encoding="utf-8")
    response = client.get("/")
    assert response.status_code == 409
    assert b"seller.json" in response.data
    assert (b'let choice = "dark";' in response.data) == desktop
    if not desktop:
        assert client.get("/export/csv").status_code == 409
