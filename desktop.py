"""Desktop-Wrapper für die eRechnung-App.

Startet den Flask-Server lokal in einem Hintergrund-Thread und zeigt die
Oberfläche in einem nativen Fenster (pywebview) – kein Browser, kein Terminal.
Wird als Einstiegspunkt für den gebündelten macOS- und Windows-App-Build (PyInstaller)
verwendet. Der klassische Start über run.sh / start.command bleibt unberührt.
"""
import os
import sys
import threading
from collections.abc import Callable

from werkzeug.serving import WSGIRequestHandler, make_server

# Windowed Windows executables have no console. Keep diagnostics from packaged
# self-tests (including import failures) in the CI log directory.
if (sys.platform == "win32" and getattr(sys, "frozen", False)
        and any(flag in sys.argv for flag in ("--selftest", "--gui-selftest"))
        and os.environ.get("ERECHNUNG_SELFTEST_LOG")):
    sys.stdout = sys.stderr = open(os.environ["ERECHNUNG_SELFTEST_LOG"], "w", encoding="utf-8", buffering=1)

import app_updates  # noqa: E402 -- diagnostic stream must be ready before app imports
from app import app  # noqa: E402


def _selftest() -> int:
    """Native Libs ohne GUI prüfen: erzeugt eine Test-Rechnung (WeasyPrint/Pango)
    und validiert sie (lxml + saxonche). Nutzt eigene Testdaten und fasst die
    echten Nutzerdaten nicht an. Exit 0 = ok. Für den Build-Check."""
    import app as appmod
    import update_packages

    if update_packages.PUBLIC_KEY:
        update_packages.verifier()  # Ensure the enabled build includes the verifier and the pinned key.
    if sys.platform == "darwin" and getattr(sys, "frozen", False):
        import macos_update

        macos_update.selftest_identity(developer_id="--require-developer-id" in sys.argv)
    # Check the packaged trust store offline, without contacting GitHub.
    if sys.platform in {"darwin", "win32"} and not app_updates.tls_context().cert_store_stats()["x509_ca"]:
        print("[selftest] No trusted root certificates available")
        return 1

    # Verkäufer für den Test fest vorgeben (statt aus seller.json zu lesen),
    # damit der Test datenunabhängig und reproduzierbar ist.
    appmod.load_seller = lambda: {
        "name": "Selftest GmbH", "country": "DE", "city": "Berlin",
        "postcode": "10829", "address_line": "Teststr. 1",
        "vat_id": "DE123456789", "email": "test@example.com", "phone": "+490",
        "iban": "DE02120300000000202051", "bic": "BYLADEM1001",
        "bank_name": "Testbank", "account_name": "Selftest GmbH",
        "payment_term_days": "14", "show_tax_number": True,
    }

    client = app.test_client()
    form = {
        "number": "SELFTEST-1", "issue_date": "2026-01-01",
        "description": "Tëst-Leistung", "quantity": "1", "unit": "C62",
        "unit_price": "100", "tax_treatment": "de_19", "language": "de",
        "buyer_name": "Muster GmbH", "buyer_country": "DE",
        "buyer_address_line": "Teststr. 2", "buyer_postcode": "10115",
        "buyer_city": "Berlin",
    }
    results = []
    for language in ("de", "en"):
        for profile in ("en16931", "xrechnung"):
            data = {**form, "language": language, "profile": profile,
                    "buyer_email": "buyer@example.com", "buyer_reference": "04011000-12345-67"}
            resp = client.post("/preview", data=data)
            results.append(_check_preview(resp, language, profile))
    return 0 if all(results) else 1


def _check_preview(resp, language, profile) -> bool:
    import io

    from pypdf import PdfReader

    from zugferd import extract_xml_from_pdf, validate_schematron, validate_xml_bytes

    pdf = resp.get_data()
    pdf_ok = resp.status_code == 200 and pdf[:4] == b"%PDF"          # WeasyPrint/Pango
    emb = extract_xml_from_pdf(pdf) if pdf_ok else None              # pypdf
    xsd_ok = validate_xml_bytes(emb)[0] if emb else False            # lxml + XSD
    sch = validate_schematron(emb) if emb else {"available": False}  # saxonche
    text_ok = pdf_ok and "Tëst-Leistung" in "".join(
        page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)
    print(f"[selftest] {language}/{profile} text={text_ok} PDF={pdf_ok} ({len(pdf)} bytes)  XSD={xsd_ok}  "
          f"Schematron available={sch.get('available')} ok={sch.get('ok')}")
    # saxonche ist optional fürs Erzeugen, aber wir wollen wissen, ob es im Bundle
    # läuft -> als Teil des Build-Checks verlangen wir 'available'.
    return bool(text_ok and emb and xsd_ok and sch.get("available") and sch.get("ok")
                and sch.get("xrechnung") == (profile == "xrechnung"))


def _warm_form_templates() -> None:
    """Compile the two largest templates while the webview starts its first request."""
    for template in ("form.html", "_invoice_designer.html"):
        app.jinja_env.get_template(template)


def _show_startup(window) -> None:
    # before_show runs on the native UI thread. Keep the first URL and navigation
    # unchanged so error pages and the GUI self-test work just like normal launches.
    if sys.platform == "darwin":
        import macos_startup

        macos_startup.show_startup(window.native)
    elif sys.platform == "win32":
        import windows_startup

        windows_startup.show_startup(window.native)


def _configure_updates() -> None:
    import update_packages

    # Windows Beta uses the website even when a macOS update key is bundled.
    if sys.platform != "darwin":
        return
    if not getattr(sys, "frozen", False) or not update_packages.PUBLIC_KEY or os.environ.get("ERECHNUNG_TEST_MODE"):
        return
    try:
        update_packages.verifier()
        import macos_update

        if macos_update.supported():
            app.config.update(UPDATE_PLATFORM="macos", UPDATE_INSTALLER=macos_update)
            # Signature verification of an abandoned bundle must not delay the first window.
            threading.Thread(target=macos_update.recover_staging, daemon=True).start()
    except (ValueError, ImportError, OSError):
        # Keep manual updating available if the packaged trust configuration is invalid.
        app.logger.warning("Desktop update verification unavailable")


class _DesktopRequestHandler(WSGIRequestHandler):
    # Webviews can preconnect without ever sending a request. Bound idle
    # socket I/O while still allowing active form handlers to finish.
    timeout = 5


def main() -> None:
    if "--selftest" in sys.argv:
        sys.exit(_selftest())

    import webview

    # Läuft im nativen Fenster (kein Browser): Downloads via WKWebView greifen
    # nicht, daher zeigen die Templates stattdessen „Im Finder zeigen".
    app.config["DESKTOP"] = True
    if "--gui-selftest" not in sys.argv:
        _configure_updates()

    server = make_server("127.0.0.1", 0, app, threaded=True)
    stopping = threading.Event()
    if app.config.get("UPDATE_INSTALLER"):
        app.config["DESKTOP_STOPPING"] = stopping
        # Drain pending form submissions before replacing any app resources.
        server.RequestHandlerClass = _DesktopRequestHandler
        server.daemon_threads = False
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    window = webview.create_window(
        "eRechnung Beta" if sys.platform == "win32" else "eRechnung",
        f"http://127.0.0.1:{port}/",
        width=1280,
        height=900,
        min_size=(960, 640),
    )
    assert window is not None
    window.events.before_show += _show_startup
    # pywebview dispatches shown on a worker thread, unlike before_show.
    window.events.shown += _warm_form_templates
    if sys.platform == "win32":
        def browse_folder():
            selected = window.create_file_dialog(webview.FileDialog.FOLDER)
            return selected[0] if selected else None
        app.config["BROWSE_FOLDER"] = browse_folder

    gui_test = "--gui-selftest" in sys.argv
    gui_result = [1]
    timer = None
    if gui_test:
        def verify_window():
            try:
                if window.evaluate_js("Boolean(document.querySelector('#invoice-form'))"):
                    gui_result[0] = 0
            finally:
                window.destroy()
        window.events.loaded += verify_window
        timer = threading.Timer(60, window.destroy)
        timer.daemon = True
        timer.start()

    stopped = False

    def shutdown(*, handoff: bool = True) -> None:
        # AppKit can end the process without returning from webview.start().
        # Both routes run synchronously on the GUI thread.
        nonlocal stopped
        if stopped:
            return
        stopped = True
        if timer:
            timer.cancel()
        stopping.set()
        server.shutdown()
        thread.join()
        server.server_close()
        app.config.pop("DESKTOP_STOPPING", None)
        # Daemon workers can still be writing a just-received opt-out. Avoid
        # waiting for idle browser connections, previews or a GitHub response.
        preferences_saved = app_updates.wait_for_preferences()
        if not preferences_saved:
            app.logger.warning("Timed out waiting for a preference change")
        app.config.pop("BROWSE_FOLDER", None)
        if not handoff or not app.config.get("UPDATE_INSTALLER"):
            return
        from app import _current_package, _downloads

        try:
            # An unresolved opt-out must also cancel any staged handoff.
            _downloads.finish(app.config["UPDATE_INSTALLER"], _current_package if preferences_saved else lambda: None)
        except Exception:
            # No fallback to unverified files. The existing app remains installed.
            app.logger.exception("Could not complete the pending update")

    unwatch: Callable[[], None] | None = None
    if sys.platform == "darwin" and app.config.get("UPDATE_INSTALLER"):
        def observe_quit() -> None:
            nonlocal unwatch
            import macos_startup

            unwatch = macos_startup.observe_quit(shutdown)

        window.events.before_show += observe_quit

    normal_exit = False
    try:
        webview.start(gui="edgechromium" if sys.platform == "win32" else None)
        normal_exit = True
    finally:
        if unwatch is not None:
            unwatch()
        shutdown(handoff=normal_exit)
    if gui_test:
        sys.exit(gui_result[0])


if __name__ == "__main__":
    main()
