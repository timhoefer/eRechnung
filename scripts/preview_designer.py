"""Run the designer with fictional issuers in a fresh temporary folder.

Add --multi-issuer to compare three issuers with their own named templates.
"""
import os
import sys
import threading
from pathlib import Path

os.environ["ERECHNUNG_TEST_MODE"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from werkzeug.serving import make_server  # noqa: E402

import app as m  # noqa: E402
import invoice_design as design  # noqa: E402


def main():
    assert m.TEST_MODE and m.DATA_DIR == m.BASE
    multi_issuer = "--multi-issuer" in sys.argv
    profiles = [("default", "Designstudio · Beispiel", "Berlin"),
                ("b" * 32, "Digital GmbH · Beispiel", "Hamburg")]
    if multi_issuer:
        profiles.append(("c" * 32, "Atelier · Beispiel", "Leipzig"))
    for identity, name, city in profiles:
        directory = m.BASE if identity == "default" else m.BASE / "issuers" / identity
        directory.mkdir(parents=True, exist_ok=True)
        m._write_json(directory / "seller.json", {
            "name": name, "profile_label": name, "country": "DE", "city": city,
            "postcode": "10115", "address_line": "Musterstraße 12",
            "vat_id": "DE123456789", "email": "studio@example.com", "phone": "+4930123456",
            "iban": "DE02120300000000202051", "bic": "BYLADEM1001", "bank_name": "Beispielbank",
            "account_name": name, "payment_term_days": "14",
        })
    if multi_issuer:
        examples = [
            ("default", "1" * 32, "Designstudio · Klar", design.BUNDLED["clear-v1"]),
            ("b" * 32, "2" * 32, "Digital · Kompakt", design.BUNDLED["compact-v1"] | {"font": "geist_mono"}),
            ("c" * 32, "3" * 32, "Atelier · Editorial", design.BUNDLED["editorial-v1"] | {"accent": "#815b80"}),
        ]
        m._write_json(m.BASE / design.FILE_NAME, {
            "version": 1,
            "templates": {identity: {"name": name, "settings": design.validate_settings(settings)}
                          for _, identity, name, settings in examples},
            "assignments": {issuer: identity for issuer, identity, _, _ in examples},
        })
    m._write_json(m.CUSTOMERS_FILE, [{"name": "Nordlicht Studio · Beispiel", "country": "DE", "address_line": "Beispielweg 7", "postcode": "10115", "city": "Berlin"}])
    server = make_server("127.0.0.1", 0, m.app, threaded=True)
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"DESIGNER TEST APP: {url}\nTemporary test data: {m.BASE}", flush=True)
    if multi_issuer:
        for issuer, name, _ in profiles:
            print(f"{name}: {url}?issuer={issuer}", flush=True)
    if "--browser" in sys.argv:
        server.serve_forever()
    else:
        import webview
        m.app.config["DESKTOP"] = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        webview.create_window("eRechnung · Rechnungsdesigner · TESTDATEN", url, width=1440, height=980, min_size=(960, 640))
        webview.start()
        server.shutdown()


if __name__ == "__main__":
    main()
