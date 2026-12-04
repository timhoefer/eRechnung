"""Run the designer with a fresh temporary folder and two fictional issuers."""
import os
import sys
import threading
from pathlib import Path

os.environ["ERECHNUNG_TEST_MODE"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from werkzeug.serving import make_server  # noqa: E402

import app as m  # noqa: E402


def main():
    assert m.TEST_MODE and m.DATA_DIR == m.BASE
    for identity, name, city in [("default", "Designstudio · Beispiel", "Berlin"), ("b" * 32, "Digital GmbH · Beispiel", "Hamburg")]:
        directory = m.BASE if identity == "default" else m.BASE / "issuers" / identity
        directory.mkdir(parents=True, exist_ok=True)
        m._write_json(directory / "seller.json", {
            "name": name, "profile_label": name, "country": "DE", "city": city,
            "postcode": "10115", "address_line": "Musterstraße 12",
            "vat_id": "DE123456789", "email": "studio@example.com", "phone": "+4930123456",
            "iban": "DE02120300000000202051", "bic": "BYLADEM1001", "bank_name": "Beispielbank",
            "account_name": name, "payment_term_days": "14",
        })
    m._write_json(m.CUSTOMERS_FILE, [{"name": "Nordlicht Studio · Beispiel", "country": "DE", "address_line": "Beispielweg 7", "postcode": "10115", "city": "Berlin"}])
    server = make_server("127.0.0.1", 0, m.app, threaded=True)
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"DESIGNER TEST APP: {url}\nTemporary test data: {m.BASE}", flush=True)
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
