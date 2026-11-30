"""Desktop-Wrapper für die eRechnung-App.

Startet den Flask-Server lokal in einem Hintergrund-Thread und zeigt die
Oberfläche in einem nativen Fenster (pywebview) – kein Browser, kein Terminal.
Wird als Einstiegspunkt für den gebündelten macOS- und Windows-App-Build (PyInstaller)
verwendet. Der klassische Start über run.sh / start.command bleibt unberührt.
"""
import os
import socket
import sys
import threading

from werkzeug.serving import make_server

# Windowed Windows executables have no console. Keep diagnostics from packaged
# self-tests (including import failures) in the CI log directory.
if (sys.platform == "win32" and getattr(sys, "frozen", False)
        and any(flag in sys.argv for flag in ("--selftest", "--gui-selftest"))
        and os.environ.get("ERECHNUNG_SELFTEST_LOG")):
    sys.stdout = sys.stderr = open(os.environ["ERECHNUNG_SELFTEST_LOG"], "w", encoding="utf-8", buffering=1)

from app import app  # noqa: E402 -- diagnostic stream must be ready before app imports


def _selftest() -> int:
    """Native Libs ohne GUI prüfen: erzeugt eine Test-Rechnung (WeasyPrint/Pango)
    und validiert sie (lxml + saxonche). Nutzt eigene Testdaten und fasst die
    echten Nutzerdaten nicht an. Exit 0 = ok. Für den Build-Check."""
    import app as appmod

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


def _free_port() -> int:
    """Einen freien lokalen Port auswählen (vermeidet Konflikte mit 5000/5055)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def main() -> None:
    if "--selftest" in sys.argv:
        sys.exit(_selftest())

    import webview

    # Läuft im nativen Fenster (kein Browser): Downloads via WKWebView greifen
    # nicht, daher zeigen die Templates stattdessen „Im Finder zeigen".
    app.config["DESKTOP"] = True

    port = _free_port()
    server = make_server("127.0.0.1", port, app, threaded=True)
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
    try:
        webview.start(gui="edgechromium" if sys.platform == "win32" else None)
    finally:
        if timer:
            timer.cancel()
        server.shutdown()
        app.config.pop("BROWSE_FOLDER", None)
    if gui_test:
        sys.exit(gui_result[0])


if __name__ == "__main__":
    main()
