"""Black-box tests of the installed Windows app, using only fictional data.

Packaged separately from eRechnung. CDP drives the real WebView2; Win32 automation
drives the native folder picker and checks the real Explorer selection.
The caller supplies a fresh temporary profile, not ERECHNUNG_TEST_MODE: these
automated lifecycle checks deliberately exercise persistence across processes.
"""
import argparse
import ctypes
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath
from urllib.request import ProxyHandler, build_opener
from zipfile import ZipFile

SELLER = {
    "name": "Windows Test Studio", "address_line": "Teststr. 1",
    "postcode": "10115", "city": "Berlin", "vat_id": "DE123456789",
    "email": "seller@example.com", "phone": "+4930123456",
    "iban": "DE02120300000000202051", "bic": "BYLADEM1001",
    "bank_name": "Testbank", "account_name": "Windows Test Studio",
}
BUYER = {
    "buyer_name": "Windows Test Customer", "buyer_address_line": "Teststr. 2",
    "buyer_postcode": "10115", "buyer_city": "Berlin",
    "buyer_email": "buyer@example.com", "buyer_reference": "04011000-12345-67",
}


def wait_for(check, seconds=60):
    deadline = time.monotonic() + seconds
    last = None
    while time.monotonic() < deadline:
        try:
            value = check()
            if value:
                return value
        except Exception as exc:
            last = exc
        time.sleep(0.25)
    raise AssertionError(f"Timed out waiting for {check}: {last}")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dismiss_news(page):
    # The editor and onboarding transition can precede the deferred news script.
    page.wait_for_load_state("domcontentloaded")
    dialog = page.locator("#whats-new-dialog")
    if (dialog.count() and dialog.get_attribute("data-auto-open") == "true"
            and dialog.get_attribute("data-seen") != "true"):
        dialog.wait_for(state="visible")
    if dialog.is_visible():
        dialog.locator('button[type="submit"]').click()
        dialog.wait_for(state="hidden")
    # Present only after onboarding and before the first choice, including
    # upgrades from an older installer. Keep these profiles fully offline.
    consent = page.locator("#update-consent")
    if consent.count():
        with page.expect_response("**/updates/preference*") as saved:
            consent.locator("#update-manual").click()
        assert saved.value.ok and saved.value.json()["enabled"] is False
        consent.wait_for(state="hidden")


def snapshot(root):
    # Exclude only runtime caches/locks; all saved business files are checked.
    base = root / "Profile/eRechnung Beta"
    files = [base / "config.json"]
    files.extend((base / "Backups").glob("*.zip"))
    if (base / ".erechnung-installation.json").is_file():
        files.append(base / ".erechnung-installation.json")
    files += [p for p in (root / "Rechnungen ä").rglob("*") if p.is_file()
              and p.suffix != ".lock"]
    return {str(p.relative_to(root)): digest(p) for p in files}


def verify_upgrade_backup(root, original, version):
    """Compare the pre-upgrade ZIP with the independent hashes from the old UI."""
    base = root / "Profile/eRechnung Beta"
    installation = json.loads((base / ".erechnung-installation.json").read_bytes())
    identity = (root / "Rechnungen ä/output/.erechnung-archive-id").read_text("ascii")
    assert re.fullmatch(r"[a-f0-9]{32}", identity) and installation["id"] == identity
    assert installation["version"] == version
    backups = list((base / "Backups").glob("*.zip"))
    assert len(backups) == 1, "Expected exactly one pre-upgrade ZIP"
    expected = {}
    for relative, sha in original.items():
        name = PureWindowsPath(relative)
        if name == PureWindowsPath("Profile/eRechnung Beta/config.json"):
            expected["config.json"] = sha
        elif name == PureWindowsPath("Profile/eRechnung Beta/.erechnung-installation.json"):
            # Since 1.7.0 this machine-local state is updated in place and checked above.
            continue
        else:
            expected["data/" + name.relative_to("Rechnungen ä").as_posix()] = sha
    with ZipFile(backups[0]) as backup:
        manifest = json.loads(backup.read("manifest.json"))
        assert manifest["format"] == 1 and manifest["version"] == version
        assert manifest["archive_id"] == identity
        files = manifest["files"]
        assert files.keys() == expected.keys(), "Backup inventory differs from previous beta"
        assert sorted(backup.namelist()) == sorted(["manifest.json", *expected, *manifest["directories"]])
        for name, sha in expected.items():
            contents = backup.read(name)
            assert files[name]["size"] == len(contents)
            assert files[name]["sha256"] == hashlib.sha256(contents).hexdigest() == sha, name
    return backups[0].name, digest(backups[0])


def verify_snapshot(root, manifest):
    for relative, expected in manifest.items():
        path = root / relative
        assert path.is_file(), f"Lost user file: {relative}"
        assert digest(path) == expected, f"Changed user file: {relative}"


def native_diagnostics(root, phase, port):
    from PIL import ImageGrab
    from pywinauto import Desktop

    network = subprocess.run(["netstat", "-ano"], capture_output=True, text=True, timeout=15)
    listeners = "\n".join(line for line in network.stdout.splitlines() if f":{port} " in line)
    (root / f"{phase}-network.log").write_text(listeners, encoding="utf-8")
    print(f"CDP connections: {listeners}", flush=True)
    processes = subprocess.run([
        str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"),
        "-NoProfile", "-Command",
        "Get-CimInstance Win32_Process | Where-Object { $_.Name -in 'eRechnung.exe','msedgewebview2.exe' } | "
        "Select-Object ProcessId,ParentProcessId,CommandLine | ConvertTo-Json -Depth 3"
    ], capture_output=True, text=True, timeout=20)
    (root / f"{phase}-processes.log").write_text(processes.stdout, encoding="utf-8")
    try:
        ImageGrab.grab(all_screens=True).save(root / f"{phase}-desktop.png")
        windows = Desktop(backend="win32").windows(visible_only=True)
        lines = [f"pid={w.process_id()} class={w.class_name()} title={w.window_text()}" for w in windows]
        (root / f"{phase}-windows.log").write_text("\n".join(lines), encoding="utf-8")
        print("\n".join(lines), flush=True)
    except Exception as exc:
        print(f"Desktop diagnostics failed: {exc}", flush=True)


@contextmanager
def elevated_debug_policy(exe, arguments):
    # WebView2 150+ intentionally ignores env/HKCU overrides for elevated hosts.
    # GitHub's hosted runners are elevated; the client VMs use standard accounts.
    # Use Microsoft's supported per-executable policy only on disposable CI hosts.
    if not ctypes.windll.shell32.IsUserAnAdmin():
        yield
        return
    assert os.environ.get("GITHUB_ACTIONS") == "true", "Refusing machine policy outside hosted CI"
    import winreg
    path = r"SOFTWARE\Policies\Microsoft\Edge\WebView2\AdditionalBrowserArguments"
    with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, path, 0,
                            winreg.KEY_READ | winreg.KEY_WRITE | winreg.KEY_WOW64_64KEY) as key:
        try:
            previous = winreg.QueryValueEx(key, exe.name)
        except FileNotFoundError:
            previous = None
        winreg.SetValueEx(key, exe.name, 0, winreg.REG_SZ, arguments)
        try:
            yield
        finally:
            if previous is None:
                winreg.DeleteValue(key, exe.name)
            else:
                winreg.SetValueEx(key, exe.name, 0, previous[1], previous[0])


@contextmanager
def installed_app(exe, root, phase):
    from playwright.sync_api import sync_playwright
    from pywinauto import Application

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = dict(os.environ)
    env.pop("ERECHNUNG_TEST_MODE", None)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = f"--remote-debugging-port={port} --remote-debugging-address=127.0.0.1"
    env["WEBVIEW2_USER_DATA_FOLDER"] = str(root / "WebView2")
    with elevated_debug_policy(exe, env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"]):
        # The independent application must not inherit the frozen test tool's DLLs.
        ctypes.windll.kernel32.SetDllDirectoryW(None)
        try:
            process = subprocess.Popen([str(exe)], env=env)
        finally:
            if getattr(sys, "frozen", False):
                ctypes.windll.kernel32.SetDllDirectoryW(sys._MEIPASS)
        print(f"Started installed app pid={process.pid}, CDP port={port}", flush=True)
        # Local CDP must never pass through a runner's HTTP proxy configuration.
        opener = build_opener(ProxyHandler({}))
        try:
            def ready():
                assert process.poll() is None, "Installed app exited before opening WebView2"
                with opener.open(f"http://127.0.0.1:{port}/json/version", timeout=2) as response:
                    return response.status == 200
            wait_for(ready, 90)
            with sync_playwright() as pw:
                browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
                context = browser.contexts[0]
                # Playwright's sync event loop must run while a new target opens.
                page = context.pages[0] if context.pages else context.wait_for_event("page", timeout=60000)
                page.wait_for_url(re.compile(r"^http://127\.0\.0\.1:\d+/"), timeout=60000)
                page.set_default_timeout(30000)
                page.on("console", lambda message: print(f"WebView2 console: {message.type}: {message.text}", flush=True))
                page.on("pageerror", lambda error: print(f"WebView2 error: {error}", flush=True))
                page.on("response", lambda response: print(f"Folder dialog response: {response.text()}", flush=True)
                        if "/data-dir/browse" in response.url else None)
                app = Application(backend="win32").connect(process=process.pid, timeout=30)
                try:
                    if phase == "upgrade":
                        page.locator("#invoice-form, #confirm-existing-archive").first.wait_for()
                        confirm = page.locator("#confirm-existing-archive")
                        if confirm.is_visible():
                            review = page.locator("main").inner_text()
                            assert SELLER["name"] in review and str(root / "Rechnungen ä") in review
                            confirm.click()
                    page.locator("#invoice-form").wait_for()
                    dismiss_news(page)
                    yield page, app
                    app.window(title="eRechnung Beta").close()
                    code = process.wait(timeout=30)
                    if phase == "legacy" and code == 99:
                        # The immutable old beta has the SaxonC shutdown bug.
                        # Current-version upgrade/restart must exit cleanly.
                        print("BASELINE: known SaxonC shutdown exit 99; checking saved files before upgrade", flush=True)
                    else:
                        assert code == 0, f"Installed app exited abnormally: {code}"
                except Exception:
                    try:
                        if not page.is_closed():
                            page.screenshot(path=str(root / f"{phase}-failure.png"), full_page=True)
                            (root / f"{phase}-failure.html").write_text(page.content(), encoding="utf-8")
                    except Exception as diagnostic_error:
                        print(f"Page diagnostics failed: {diagnostic_error}", flush=True)
                    raise
        except Exception:
            try:
                native_diagnostics(root, phase, port)
            except Exception as diagnostic_error:
                print(f"Native diagnostics failed: {diagnostic_error}", flush=True)
            raise
        finally:
            if process.poll() is None:
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], check=False)


def click_native_button(button):
    from pywinauto import Desktop

    # Invoke the actual native button through its accessibility provider. Mouse
    # coordinates are unreliable when the first-login Start menu covers a VM or
    # the hosted desktop is not foreground. No application callback is bypassed.
    control = Desktop(backend="uia").window(handle=button.handle)
    control.wait("enabled visible", timeout=30)
    print(f"Invoking native button: {button.window_text()}", flush=True)
    control.invoke()


def choose_folder(page, app, folder, settings=False):
    from playwright.sync_api import expect

    field = page.locator("#data-dir-input" if settings else "#onboard-dir-input")
    browse = page.locator("#dd-browse" if settings else "#onboard-browse")
    initial = field.input_value()
    browse.click()
    dialog = app.window(class_name="#32770")
    dialog.wait("visible", timeout=30)
    click_native_button(dialog.child_window(control_id=2, class_name="Button"))
    expect(browse).to_be_enabled(timeout=30000)
    assert field.input_value() == initial, "Cancel changed the selected folder"
    browse.click()
    dialog.wait("visible", timeout=30)
    # Set the native Folder field directly. Hosted runner desktops can reject
    # SetForegroundWindow, so address-bar keyboard input is not reliable there.
    # The folder field is the bottom editable control; the search box is above it.
    edits = [control for control in dialog.descendants(class_name="Edit")
             if control.is_visible() and control.is_enabled()]
    assert edits, "Native folder input is missing"
    folder_input = max(edits, key=lambda control: control.rectangle().top)
    folder_input.set_edit_text(str(folder))
    assert folder_input.window_text() == str(folder)
    click_native_button(dialog.child_window(control_id=1, class_name="Button"))
    dialog.wait_not("visible", timeout=30)
    expect(browse).to_be_enabled(timeout=30000)
    expect(field).to_have_value(str(folder), timeout=30000)
    if not settings:
        page.locator('#onboard-modal button[type="submit"]').click()
        expect(page.locator("#onboard-modal")).to_have_count(0)
        dismiss_news(page)
    print("PASS: native folder picker cancellation and Unicode folder selection", flush=True)


def fill_fields(form, values):
    for name, value in values.items():
        form.locator(f'[name="{name}"]').fill(value)


def save_seller(page, root):
    fill_fields(page.locator("#settings-form"), SELLER)
    page.locator('#settings-form button[type="submit"]').click()
    target = root / "Rechnungen ä/seller.json"
    def saved():
        confirm_fixture_change(page)
        return target.exists() and all(json.loads(target.read_text("utf-8")).get(k) == v
                                       for k, v in SELLER.items())
    wait_for(saved)


def confirm_fixture_change(page):
    # Slow machines may autosave a partial new record while fields are filled.
    # Accept only the explicit save/export of this test's known fictional data.
    dialog = page.locator("#change-confirmation[open]")
    if dialog.count():
        assert "Windows Test" in dialog.inner_text(), "Unexpected confirmation"
        page.locator("#change-confirm-button").click()
    form = page.locator("#change-submit-form")
    if form.count():
        assert "Windows Test" in page.locator(".change-page").inner_text(), "Unexpected confirmation"
        form.locator("button.danger").click()


def verify_explorer_selection(target):
    import win32com.client
    shell = win32com.client.Dispatch("Shell.Application")
    observations = set()

    def selected_file():
        for window in shell.Windows():
            try:
                selected = window.Document.SelectedItems()
                paths = [selected.Item(i).Path for i in range(selected.Count)]
                observation = f"Explorer {window.LocationURL}: selected={paths}"
                if observation not in observations:
                    observations.add(observation)
                    print(observation, flush=True)
                if any(Path(path) == target for path in paths):
                    window.Quit()
                    return True
            except Exception as exc:
                message = f"Explorer inspection: {exc}"
                if message not in observations:
                    observations.add(message)
                    print(message, flush=True)
                continue
        return False
    wait_for(selected_file)


def invoice_result_ready(page, pdf_name):
    # Settings also contain .status.ok (dependency/file validation). They remain
    # in the hidden pane while /generate is still rendering and archiving.
    return bool(page.locator("body > .card.status.ok").count()
                and page.locator(f'.actions a[href="/view/{pdf_name}"], '
                                 f'.actions a[href^="/view/{pdf_name}?"]').count())


def wait_for_invoice_result(page, pdf_name):
    def generated():
        confirm_fixture_change(page)
        return invoice_result_ready(page, pdf_name)
    wait_for(generated, 90)


def generate(page, root, profile, language, expected_number=None, reveal=True, order_reference=None,
             *, legacy=False):
    from playwright.sync_api import expect

    form = page.locator("#invoice-form")
    number = form.locator('[name="number"]').input_value()
    if expected_number:
        assert number == expected_number, (number, expected_number)
    page.locator("#format-trigger").click()
    page.locator(f'#format-menu [data-profile="{profile}"]').click()
    form.locator('[name="language"]').select_option(language)
    fill_fields(form, {**BUYER, "description": "Windows UI Testleistung", "unit_price": "100"})
    if order_reference:
        expect(page.locator("#order-reference-row")).to_be_hidden()
        page.locator("#add-order-reference").click()
        expect(page.locator("#order-reference")).to_be_focused()
        page.locator("#order-reference").fill(order_reference)
    # Version 1.3.0 used Rechnung_ even for English invoices.
    prefix = "Invoice" if language == "en" and not legacy else "Rechnung"
    pdf = root / "Rechnungen ä/output" / f"{prefix}_{number}.pdf"
    page.locator("#generate-btn").click()
    wait_for_invoice_result(page, pdf.name)
    expect(page.locator(".status.err")).to_have_count(0)
    from pypdf import PdfReader
    reader = PdfReader(pdf)
    text = "\n".join(p.extract_text() for p in reader.pages)
    assert number in text and "Windows UI Testleistung" in text
    assert ("119,00" if language == "de" else "119.00") in text
    data = json.loads(pdf.with_suffix(".json").read_text("utf-8"))
    assert data["invoice"]["language"] == language
    if order_reference:
        assert order_reference in text
        assert data["invoice"]["order_reference"] == order_reference
    if profile == "xrechnung":
        target = pdf.with_suffix(".xml")
        assert b"xrechnung_3.0" in target.read_bytes()
    else:
        target = pdf
        assert any(b">119.00<" in xml for values in reader.attachments.values() for xml in values)
    if reveal:
        # Verify both the backend response and a real Explorer window/selection.
        with page.expect_response(lambda r: "/reveal/" in r.url) as revealed:
            page.locator(".reveal-btn").click()
        assert revealed.value.ok
        assert revealed.value.json().get("ok") is True, revealed.value.text()
        verify_explorer_selection(target)
    page.screenshot(path=str(root / f"invoice-{number}-{profile}-{language}.png"), full_page=True)
    print(f"PASS: UI export {number} {profile}/{language}, valid XML, PDF text; Explorer checked={reveal}", flush=True)
    page.locator(".actions a.link").click()
    page.locator("#invoice-form").wait_for()
    dismiss_news(page)
    return number, pdf


def verify_saved_ui(page, root, next_number, numbers):
    from playwright.sync_api import expect

    expect(page.locator("#onboard-modal")).to_have_count(0)
    expect(page.locator('#settings-form [name="name"]')).to_have_value(SELLER["name"])
    expect(page.locator("#invoice-number")).to_have_value(next_number)
    customer = page.locator('[name="buyer_name"]')
    customer.scroll_into_view_if_needed()
    customer.click()
    customer.fill("Windows Test")
    expect(page.locator("body > .combo-menu:visible")).to_contain_text(BUYER["buyer_name"])
    customer.press("ArrowDown")
    customer.press("Enter")
    expect(customer).to_have_value(BUYER["buyer_name"])
    page.locator("#settings-toggle").click()
    page.locator(".archive-card").wait_for()
    for number in numbers:
        expect(page.locator(".archive-card")).to_contain_text(number)
    expect(page.locator("#data-dir-input")).to_have_value(str(root / "Rechnungen ä"))
    page.locator("#settings-toggle").click()


def verify_currency_picker(page):
    """Exercise the packaged editor and the installed WebView2 currency data."""
    from playwright.sync_api import expect

    trigger = page.locator("#currency-trigger")
    search = page.locator("#currency-search")
    currency = page.locator('#invoice-form [name="currency"]')
    expect(currency).to_have_value("EUR")
    trigger.click()
    search.fill("$")
    expect(page.locator("#currency-CAD")).to_be_visible()
    expect(page.locator("#currency-USD")).to_be_visible()
    search.press("Enter")
    expect(search).to_be_visible()
    expect(currency).to_have_value("EUR")
    search.fill("Canadian Dollar")
    search.press("Enter")
    expect(currency).to_have_value("CAD")
    trigger.click()
    search.fill("€")
    search.press("Enter")
    expect(currency).to_have_value("EUR")
    print("PASS: WebView2 currency search, ambiguous symbols and keyboard selection", flush=True)


def open_invoice_archive(page, number):
    from playwright.sync_api import expect

    # A click that navigates back only waits for navigation to commit. The new
    # editor's button can be visible before app.js has attached its listener.
    page.locator("#invoice-form").wait_for(state="attached")
    page.wait_for_load_state("load")
    toggle = page.locator("#settings-toggle")
    if toggle.get_attribute("aria-expanded") != "true":
        toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    row = page.locator("#settings-pane .arch-row").filter(has_text=number)
    row.wait_for(state="visible", timeout=30000)
    return row


def verify_revision_history(page, pdf, number, screenshot):
    from playwright.sync_api import expect

    editor_url = page.url
    output, stem = pdf.parent, pdf.stem
    original = {ext: (output / f"{stem}.{ext}").read_bytes() for ext in ("pdf", "xml", "json")}
    seller_before = (output.parent / "seller.json").read_bytes()
    row = open_invoice_archive(page, number)
    row.locator(".row-menu summary").click()
    row.locator(".archive-revise-form button").click()
    expect(page.locator("#change-confirmation[open]")).to_be_visible()
    expect(page.locator("#change-acknowledged")).not_to_be_checked()
    page.locator("#change-acknowledged").check()
    page.locator("#change-confirm-button").click()
    expect(page.locator("#revision-notice")).to_be_visible()
    expect(page.locator("#invoice-number")).to_have_value(number)
    archived = json.loads(original["json"])
    order_reference = archived["invoice"].get("order_reference")
    if order_reference:
        expect(page.locator("#order-reference-row")).to_be_visible()
        expect(page.locator("#order-reference")).to_have_value(order_reference)
    # The notice and order reference are server-rendered, the items are not.
    description = page.locator('#invoice-form [name="description"]')
    expect(description).to_have_value(archived["items"][0]["description"])
    corrected = "Windows UI Testleistung corrected"
    description.fill(corrected)
    page.locator("#generate-btn").click()
    wait_for_invoice_result(page, pdf.name)
    expect(page.locator(".status.err")).to_have_count(0)
    assert (output.parent / "seller.json").read_bytes() == seller_before
    current = json.loads((output / f"{stem}.json").read_text("utf-8"))
    assert current["invoice"].get("order_reference") == order_reference
    assert current["items"][0]["description"] == corrected
    previous = output / ".versions" / stem / current["_archive"]["revision_id"]
    for extension, content in original.items():
        assert (previous / f"{stem}.{extension}").read_bytes() == content
    page.locator(".actions a.link").click()
    row = open_invoice_archive(page, number)
    row.locator(".row-menu summary").click()
    row.locator('a[href*="/archive/versions/"]').click()
    expect(page.locator(".reveal-btn")).to_have_count(2)
    for extension in ("pdf", "xml"):
        button = page.locator(f'.reveal-btn[data-url*="/{extension}/reveal"]')
        expect(button).to_contain_text("Im Explorer zeigen")
        with page.expect_response(lambda r, ext=extension: f"/{ext}/reveal" in r.url) as revealed:
            button.click()
        assert revealed.value.ok and revealed.value.json().get("ok") is True
        verify_explorer_selection(previous / f"{stem}.{extension}")
        expect(page.locator("#reveal-error")).to_be_hidden()
    page.screenshot(path=str(screenshot), full_page=True)
    page.goto(editor_url)
    page.locator("#invoice-form").wait_for()
    print("PASS: same-number revision, original PDF/XML/JSON retained, historical PDF/XML selected in Explorer", flush=True)


def switch_ui_language(page, code):
    from playwright.sync_api import expect

    page.locator("#language-toggle").click()
    page.locator(f'.langswitch a[lang="{code}"]').click()
    expect(page.locator("#language-toggle")).to_have_text(code.upper())


def verify_order_reference_forms(page, number, order_reference):
    from playwright.sync_api import expect

    editor_url = page.url
    row = open_invoice_archive(page, number)
    row.locator(".row-menu summary").click()
    row.locator('a[href*="doc_type=384"]').click()
    expect(page.locator("#doc_type")).to_have_value("384")
    # The server renders the order before app.js restores the draft and binds Remove.
    page.wait_for_load_state("domcontentloaded")
    expect(page.locator("#order-reference-row")).to_be_visible()
    expect(page.locator("#order-reference")).to_have_value(order_reference)
    expect(page.locator("#add-order-reference")).to_be_hidden()
    switch_ui_language(page, "en")
    page.wait_for_load_state("domcontentloaded")
    expect(page.locator("#order-reference-row")).to_be_visible()
    expect(page.locator("#order-reference")).to_have_value(order_reference)
    page.locator("#del-order-reference").click()
    expect(page.locator("#order-reference-row")).to_be_hidden()
    expect(page.locator("#order-reference")).to_have_value("")
    expect(page.locator("#add-order-reference")).to_be_focused()
    switch_ui_language(page, "de")
    page.wait_for_load_state("domcontentloaded")
    expect(page.locator("#order-reference-row")).to_be_hidden()
    expect(page.locator("#order-reference")).to_have_value("")
    page.goto(editor_url)
    page.locator("#invoice-form").wait_for()
    expect(page.locator("#order-reference-row")).to_be_hidden()
    print("PASS: purchase order retained and expanded in correction, DE/EN restoration and removal", flush=True)


def verify_settings_loading(page):
    from playwright.sync_api import expect

    pending = []
    panel_url = re.compile(r"/settings/panel(?:\?|$)")
    def hold(route):
        pending.append(route)

    page.route(panel_url, hold)
    pane = page.locator("#settings-pane")
    toggle = page.locator("#settings-toggle")
    try:
        with page.expect_request(panel_url):
            toggle.click()
        expect(pane).to_be_visible()
        expect(pane).to_have_attribute("aria-busy", "true")
        expect(pane).to_contain_text("Einstellungen werden geladen")
        expect(page.locator("#form-content")).to_be_hidden()
        assert len(pending) == 1, "Settings must appear before the response"
        toggle.click()
        with page.expect_response(panel_url):
            pending.pop().continue_()
        expect(pane).to_be_hidden()
        expect(page.locator("#form-content")).to_be_visible()

        with page.expect_request(panel_url):
            toggle.click()
        expect(pane).to_have_attribute("aria-busy", "true")
        expect(pane).to_contain_text("Einstellungen werden geladen")
        assert len(pending) == 1
        pending.pop().continue_()
        expect(pane.locator(".archive-card")).to_be_visible()
        expect(pane).to_have_attribute("aria-busy", "false")
        toggle.click()
    finally:
        page.unroute(panel_url, hold)
        for route in pending:
            route.abort()
    print("PASS: immediate settings feedback, close while loading and reopen", flush=True)


def verify_customer_actions(page, root):
    from playwright.sync_api import expect

    path = root / "Rechnungen ä/customers.json"
    before = json.loads(path.read_text("utf-8"))
    form = page.locator("#invoice-form")
    name = form.locator('[name="buyer_name"]')
    city = form.locator('[name="buyer_city"]')
    save = page.locator("#cust-save-btn")
    delete = page.locator("#cust-delete-btn")
    dialog = page.locator("#change-confirmation[open]")
    expect(save).to_be_disabled()
    expect(delete).to_be_enabled()
    page.locator("#cust-new-btn svg").click()
    expect(name).to_have_value("")
    expect(name).to_be_focused()
    expect(save).to_be_disabled()
    expect(delete).to_be_disabled()
    expect(form.locator('[name="buyer_country"]')).to_have_value("DE")
    expect(form.locator('[name="buyer_payment_term_days"]')).to_have_value("14")
    new_name = "Windows Test New Customer"
    fill_fields(form, {"buyer_name": new_name, "buyer_city": "Hamburg"})
    # Allow the real debounce to fire; typing must not persist a partial record.
    page.wait_for_timeout(1200)
    assert json.loads(path.read_text("utf-8")) == before
    expect(dialog).to_have_count(0)
    with page.expect_response(lambda r: "/customers/save" in r.url) as saved:
        save.click()
    assert saved.value.status == 200 and saved.value.json()["ok"]
    expect(dialog).to_have_count(0)
    expect(save).to_be_disabled()
    expect(delete).to_be_enabled()
    after_create = json.loads(path.read_text("utf-8"))
    assert [c for c in after_create if c["name"] != new_name] == before

    city.fill("Berlin")
    expect(save).to_be_enabled()
    save.click()
    expect(dialog).to_be_visible()
    expect(dialog).to_contain_text(new_name)
    dialog.locator('button[value="cancel"]').click()
    expect(dialog).to_have_count(0)
    expect(save).to_be_enabled()
    assert json.loads(path.read_text("utf-8")) == after_create
    city.fill("Hamburg")
    expect(save).to_be_disabled()

    # An unconfirmed rename must not change deletion's target, even after DE/EN.
    name.fill(BUYER["buyer_name"])
    switch_ui_language(page, "en")
    page.locator("#invoice-form").wait_for()
    expect(delete).to_have_text("Delete customer")
    delete.click()
    expect(dialog).to_be_visible()
    expect(page.locator("#change-title")).to_have_text("Delete customer?")
    expect(page.locator("#change-message")).to_contain_text(new_name)
    expect(page.locator("#change-message")).to_contain_text("archived invoices")
    dialog.locator('button[value="cancel"]').click()
    expect(dialog).to_have_count(0)
    expect(delete).to_be_enabled()
    expect(name).to_have_value(BUYER["buyer_name"])
    assert json.loads(path.read_text("utf-8")) == after_create
    switch_ui_language(page, "de")
    page.locator("#invoice-form").wait_for()
    expect(delete).to_have_text("Kunde löschen")
    delete.click()
    expect(dialog).to_be_visible()
    expect(page.locator("#change-title")).to_have_text("Kunde löschen?")
    expect(page.locator("#change-message")).to_contain_text(new_name)
    with page.expect_response(lambda r: "/customers/delete" in r.url and r.status == 200) as deleted:
        page.locator("#change-confirm-button").click()
    assert deleted.value.json()["ok"]
    expect(name).to_have_value("")
    expect(save).to_be_disabled()
    expect(delete).to_be_disabled()
    assert json.loads(path.read_text("utf-8")) == before

    rows = page.locator("#items .position-row")
    count = rows.count()
    page.locator("#add-row svg").click()
    expect(rows).to_have_count(count + 1)
    rows.last.locator("button.del").click()
    expect(rows).to_have_count(count)
    print("PASS: new customer draft/save, dirty states, named delete/cancel, DE/EN identity and SVG add actions", flush=True)


def verify_designer_keyboard(page):
    """Use keyboard input from the launch button through edit/save/delete.

    Shared by browser regressions and the installed Windows WebView2 checks.
    All template data belongs to the caller's isolated fictional test profile.
    This verifies keyboard behavior and accessible names, not screen-reader
    speech; VoiceOver still requires a separate native acceptance check.
    """
    from playwright.sync_api import expect

    # WebKit on macOS follows the platform's default of tabbing through text
    # fields only. Option-Tab includes links and buttons without changing the
    # user's system-wide keyboard navigation preference.
    tab_key = 'Alt+Tab' if page.context.browser.browser_type.name == 'webkit' else 'Tab'

    def tab_to(selector):
        target = page.locator(selector)
        for _ in range(100):
            if target.evaluate('el => el === el.ownerDocument.activeElement'):
                expect(target).to_have_accessible_name(re.compile(r'\S'))
                return target
            page.keyboard.press(tab_key)
            assert page.evaluate('''() => {
                const active = document.activeElement;
                return active === document.body || !!active.closest('#invoice-designer');
            }'''), 'Keyboard focus escaped the modal into the invoice form'
        raise AssertionError(f'Cannot reach {selector} using Tab')

    launcher = page.locator('#design-open')
    launcher.focus()  # Start at the entry point; all subsequent actions use keys.
    page.keyboard.press('Enter')
    preview = page.frame_locator('#design-frame')
    expect(preview.locator('body')).to_have_attribute('data-render-state', 'ready', timeout=30000)
    expect(page.locator('#design-close')).to_be_focused()
    extra_details = page.locator('#design-sample-extra')
    expect(extra_details).to_have_accessible_name(extra_details.locator('..').inner_text().strip())
    tab_to('#design-editor-tab')
    page.keyboard.press('ArrowRight')
    expect(page.locator('#design-manage')).to_be_focused()
    expect(page.locator('#design-manage')).to_have_attribute('aria-selected', 'true')
    page.keyboard.press('ArrowLeft')
    expect(page.locator('#design-editor-tab')).to_have_attribute('aria-selected', 'true')
    tab_to('[data-module="footer"]')
    page.keyboard.press('Enter')
    expect(page.locator('#design-back')).to_be_focused()
    tab_to('#design-signoff')
    page.keyboard.type('Technical keyboard check')
    tab_to('#design-undo')
    page.keyboard.press('Enter')
    expect(page.locator('#design-signoff')).to_have_value('')
    tab_to('#design-redo')
    page.keyboard.press('Enter')
    expect(page.locator('#design-signoff')).to_have_value('Technical keyboard check')
    page.keyboard.press('Escape')
    expect(page.locator('#design-keep')).to_be_focused()
    page.keyboard.press('Space')
    expect(page.locator('#design-discard')).to_be_hidden()
    tab_to('#design-preview-back')
    page.keyboard.press('Enter')
    expect(page.locator('[data-property="font"][aria-pressed="true"]')).to_be_focused()
    # Preview regions are also keyboard-reachable, including the disabled footer.
    # Undo/redo may still be replacing the iframe on a slower runner. Wait for
    # the current generation, not an already-ready document about to be replaced.
    expect(page.locator('#design-preview-status')).to_be_empty(timeout=30000)
    expect(page.locator('#design-paper')).to_have_attribute('data-scale-state', 'ready')
    region = preview.locator('[data-design-module="page_footer"]').last
    for _ in range(100):
        if region.evaluate('el => el === el.ownerDocument.activeElement'):
            break
        page.keyboard.press(tab_key)
    expect(region).to_be_focused()
    expect(region).to_have_accessible_name(re.compile(r'\S'))
    page.keyboard.press('Enter')
    expect(page.locator('#design-back')).to_be_focused()
    expect(page.locator('[data-options="page_footer"]')).to_be_visible()
    tab_to('#design-editor-tab')
    page.keyboard.press('ArrowRight')
    tab_to('#design-name')
    page.keyboard.press('ControlOrMeta+a')
    page.keyboard.press('Backspace')
    tab_to('#design-save')
    page.keyboard.press('Enter')
    expect(page.locator('#design-name')).to_be_focused()
    expect(page.locator('#design-name')).to_have_attribute('aria-invalid', 'true')
    page.keyboard.type('Keyboard acceptance')
    tab_to('#design-save')
    page.keyboard.press('Enter')
    expect(page.locator('#invoice-designer')).not_to_be_visible()
    expect(launcher).to_be_focused()
    page.keyboard.press('Enter')
    expect(page.locator('#design-save')).to_be_enabled()
    tab_to('[data-module="footer"]')
    page.keyboard.press('Enter')
    expect(page.locator('#design-signoff')).to_have_value('Technical keyboard check')
    tab_to('#design-editor-tab')
    page.keyboard.press('ArrowRight')
    tab_to('#design-delete')
    page.keyboard.press('Enter')
    expect(page.locator('#design-delete-cancel')).to_be_focused()
    page.keyboard.press('Escape')
    expect(page.locator('#design-delete-dialog')).not_to_be_visible()
    expect(page.locator('#design-delete')).to_be_focused()
    page.keyboard.press('Enter')
    page.keyboard.press(tab_key)
    expect(page.locator('#design-delete-confirm')).to_be_focused()
    page.keyboard.press('Enter')
    expect(page.locator('#design-delete-dialog')).not_to_be_visible()
    expect(page.locator('[data-template-id="standard"]')).to_be_focused()
    page.keyboard.press('Escape')
    expect(page.locator('#invoice-designer')).not_to_be_visible()
    expect(launcher).to_be_focused()
    print('PASS: designer keyboard navigation, edit, undo/redo, save/reopen, delete/cancel, focus return', flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=["seed", "upgrade", "preserved"])
    parser.add_argument("exe", type=Path)
    parser.add_argument("root", type=Path)
    parser.add_argument("installed_version")
    args = parser.parse_args()
    version = args.installed_version.removesuffix("-beta.1")
    root = args.root.resolve()
    assert root.name.startswith("eRechnung Installer Test ") and (root / "fixture.marker").is_file()
    assert Path(os.environ["LOCALAPPDATA"]).resolve() == root / "Profile", "Refusing non-test profile"
    assert args.exe.resolve() == root / "Programme mit Umlaut ä/eRechnung.exe", "Refusing non-test installation"
    manifest_path = root / "data-manifest.json"
    if args.phase == "seed":
        folder = root / "Rechnungen ä"
        folder.mkdir()
        legacy = version == "1.3.0"
        with installed_app(args.exe, root, "legacy" if legacy else "seed") as (page, app):
            # Seed authentic persisted data using the old UI. Native integration
            # regressions are asserted against the current app after upgrade.
            page.locator("#onboard-dir-input").fill(str(folder))
            page.locator('#onboard-modal button[type="submit"]').click()
            page.locator("#onboard-modal").wait_for(state="detached")
            dismiss_news(page)
            save_seller(page, root)
            first, _ = generate(page, root, "en16931", "de", reveal=False, legacy=legacy)
            second, _ = generate(page, root, "xrechnung", "en", reveal=False, legacy=legacy)
            year, counter = second.rsplit("-", 1)
            expected = f"{year}-{int(counter) + 1:03d}"
        manifest_path.write_text(json.dumps({"files": snapshot(root), "numbers": [first, second],
                                             "next": expected}), encoding="utf-8")
    else:
        manifest = json.loads(manifest_path.read_text("utf-8"))
        verify_snapshot(root, manifest["files"])
        if args.phase == "upgrade":
            with installed_app(args.exe, root, "upgrade") as (page, app):
                backup = verify_upgrade_backup(root, manifest["files"], version)
                verify_saved_ui(page, root, manifest["next"], manifest["numbers"])
                verify_currency_picker(page)
                verify_settings_loading(page)
                verify_customer_actions(page, root)
                verify_designer_keyboard(page)
                page.locator("#settings-toggle").click()
                choose_folder(page, app, root / "Rechnungen ä", settings=True)
                page.locator("#settings-toggle").click()
                third, _ = generate(page, root, "en16931", "de", manifest["next"], order_reference="PO-WINDOWS-1")
                fourth, fourth_pdf = generate(page, root, "xrechnung", "en", order_reference="PO-WINDOWS-2")
                verify_order_reference_forms(page, fourth, "PO-WINDOWS-2")
                verify_revision_history(page, fourth_pdf, fourth,
                                        root / "invoice-version-history.png")
            # Issuer/customer metadata and number counter may legitimately update;
            # the previously archived invoice files must remain byte-identical.
            verify_snapshot(root, {k: v for k, v in manifest["files"].items() if "/output/" in k.replace("\\", "/")})
            year, counter = fourth.rsplit("-", 1)
            with installed_app(args.exe, root, "restart") as (page, app):
                verify_saved_ui(page, root, f"{year}-{int(counter) + 1:03d}", [*manifest["numbers"], third, fourth])
            assert verify_upgrade_backup(root, manifest["files"], version) == backup, "Replaced backup on restart"
            print("PASS: verified all pre-upgrade backup contents and persistence on restart", flush=True)
            manifest["files"] = snapshot(root)
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            print("PASS: real upgrade, persisted settings/customer/archive/numbering, restart", flush=True)
        else:
            print("PASS: uninstall preserved all user data byte-for-byte", flush=True)


if __name__ == "__main__":
    main()
