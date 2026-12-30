"""Routen-/Integrationstests. Nutzen einen isolierten Temp-Datenordner – die
echten seller/customers/output-Dateien werden NICHT angefasst.

Der volle /generate-Roundtrip ruft build_pdf (WeasyPrint/Pango) auf und wird
übersprungen, wenn WeasyPrint nicht verfügbar ist (z. B. in der CI)."""
import json
import mimetypes
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from helpers import (
    configure_test_store,
    confirmed_post,
    editor_client,
    export_invoice,
    write_invoice_pdf,
)

import app as appmod
import invoice_generation
from invoice_validation import normalize_number
from zugferd import _dec

try:  # WeasyPrint lädt native Libs beim Import -> ohne Pango nicht verfügbar
    import weasyprint  # noqa: F401
    HAS_WEASYPRINT = True
except Exception:
    HAS_WEASYPRINT = False


@pytest.fixture
def client(tmp_path, monkeypatch):
    configure_test_store(monkeypatch, tmp_path)
    (tmp_path / "seller.json").write_text(json.dumps({
        "name": "Selftest GmbH", "country": "DE", "city": "Berlin",
        "postcode": "10829", "address_line": "Teststr. 1",
        "vat_id": "DE123456789", "email": "a@b.de", "phone": "+490",
        "iban": "DE02120300000000202051", "bic": "BYLADEM1001",
        "bank_name": "Testbank", "account_name": "Selftest GmbH",
        "show_tax_number": False,
    }), encoding="utf-8")
    return editor_client()


def test_index_ok(client):
    assert client.get("/").status_code == 200


@pytest.mark.parametrize("filename", [
    "invoice_designer.js", "vendor/pdfjs/pdf.mjs", "vendor/pdfjs/pdf.worker.mjs",
])
def test_static_javascript_ignores_os_mime_registry(client, monkeypatch, filename):
    # Windows registry entries can override Python's JavaScript MIME defaults.
    mimetypes.init()
    monkeypatch.setitem(mimetypes.types_map, ".js", "text/plain")
    monkeypatch.setitem(mimetypes.types_map, ".mjs", "text/plain")
    response = client.get("/static/" + filename)
    assert response.status_code == 200
    assert response.mimetype == "text/javascript"
    assert response.headers.get("ETag")
    missing = client.get("/static/missing-module.mjs")
    assert missing.status_code == 404
    assert missing.mimetype == "text/html"


def test_preview_html_renders(client):
    r = confirmed_post(client, "/preview-html", data={
        "description": "Test", "quantity": "1", "unit_price": "100",
        "tax_treatment": "de_19",
    })
    assert r.status_code == 200
    assert b"<" in r.data  # HTML-Fragment


@pytest.mark.parametrize("mode", ["mini", "1"])
@pytest.mark.parametrize("seller_country,buyer_country,language,expected", [
    ("DE", "DE", "de", ""),
    ("DE", "GB", "en", "Germany"),
    ("DE", "GB", "de", "Deutschland"),
    ("AT", "DE", "de", "Österreich"),
    ("GB", "GB", "en", ""),
    (" de ", "de", "en", ""),
    ("", "DE", "en", ""),
])
def test_preview_sender_country(client, monkeypatch, mode, seller_country,
                                buyer_country, language, expected):
    from lxml import html

    seller = appmod.load_seller()
    seller["country"] = seller_country
    monkeypatch.setattr(appmod, "load_seller", lambda: seller)
    response = confirmed_post(client, "/preview-html", data={
        "description": "Test", "quantity": "1", "unit_price": "100",
        "buyer_country": buyer_country, "language": language, "_full": mode,
    })
    assert response.status_code == 200
    document = html.fromstring(response.data)
    rows = document.xpath('//div[@class="sender"]//td[contains(@class, "block-end")]')
    assert len(rows) == 1
    assert rows[0].text_content().strip() == (expected or "10829 Berlin")


def test_settings_panel_renders(client):
    r = client.get("/settings/panel")
    assert r.status_code == 200
    assert b"check-file-form" in r.data and b"datadir-form" in r.data


def test_export_csv(client):
    out = appmod.OUTPUT_DIR
    (out / "Rechnung_2026-001.pdf").write_bytes(b"%PDF-1.4")
    (out / "Rechnung_2026-001.json").write_text(json.dumps({
        "invoice": {"number": "2026-001", "issue_date": "2026-03-15",
                    "currency": "EUR", "tax_treatment": "de_19"},
        "buyer": {"name": "Muster GmbH", "country": "DE"},
        "items": [{"description": "Leistung", "quantity": "2",
                   "unit": "C62", "unit_price": "100"}],
    }), encoding="utf-8")
    write_invoice_pdf(out / "Rechnung_2026-001.pdf")
    r = client.get("/export/csv?from=2026-01-01&to=2026-12-31")
    assert r.status_code == 200
    assert "text/csv" in r.headers["Content-Type"]
    body = r.get_data(as_text=True)
    assert "2026-001" in body and "Muster GmbH" in body
    # 2 × 100 = 200 netto, 19 % = 38 USt, 238 brutto (locale-tolerant)
    assert ("200,00" in body or "200.00" in body)
    assert ("238,00" in body or "238.00" in body)
    # Datumsfilter: außerhalb -> Rechnung nicht enthalten
    r2 = client.get("/export/csv?from=2025-01-01&to=2025-12-31")
    assert "2026-001" not in r2.get_data(as_text=True)
    # Datumsbereich steht im Dateinamen (DE-Default: rechnungen_<from>_bis_<to>.csv)
    assert 'filename="rechnungen_2026-01-01_bis_2026-12-31.csv"' in r.headers["Content-Disposition"]
    r3 = client.get("/export/csv?from=2026-01-01")
    assert 'filename="rechnungen_ab_2026-01-01.csv"' in r3.headers["Content-Disposition"]
    # Ungültigen Bereich vor der Archivprüfung ablehnen.
    r4 = client.get("/export/csv?from=..%2Fevil")
    assert r4.status_code == 400 and "Content-Disposition" not in r4.headers


_FORM = {
    "number": "2026-001", "issue_date": "2026-01-01", "due_date": "2026-01-15",
    "description": "Leistung", "quantity": "1", "unit": "C62", "unit_price": "100",
    "tax_treatment": "de_19", "language": "de",
    "buyer_name": "Muster GmbH", "buyer_country": "DE",
    "buyer_city": "Berlin", "buyer_postcode": "10115", "buyer_address_line": "Teststr. 2",
}


def test_storno_requires_reference(client):
    # 381 ohne Bezug -> abgelehnt, Entwurf bleibt zur Korrektur im Formular.
    r = export_invoice(client, data=dict(_FORM, doc_type="381"))
    assert r.status_code == 422
    assert b'window.SUBMITTED_FORM = {' in r.data
    assert not list(appmod.OUTPUT_DIR.glob("*.pdf"))


# Die Rechnungssprache bestimmt den Dateinamen, auch bei anderssprachiger Oberfläche.
_EXPORT_NAMES = [("en", "de", "Invoice_2026-001"), ("de", "en", "Rechnung_2026-001")]


@pytest.mark.skipif(not HAS_WEASYPRINT, reason="braucht WeasyPrint/Pango (Rendering)")
@pytest.mark.parametrize("language,ui_language,stem", _EXPORT_NAMES)
def test_generate_creates_pdf_and_sidecar(client, language, ui_language, stem):
    client.set_cookie("lang", ui_language)
    r = export_invoice(client, data=dict(_FORM, language=language))
    assert r.status_code == 200
    pdf = appmod.OUTPUT_DIR / f"{stem}.pdf"
    assert list(appmod.OUTPUT_DIR.glob("*.pdf")) == [pdf]
    assert pdf.with_suffix(".json").exists()
    assert appmod.validation_status.read(pdf, appmod.document_validation.validation_ruleset())["state"] == "valid"
    assert f"/download/{pdf.name}" in r.text
    download = client.get(f"/download/{pdf.name}")
    assert download.headers["Content-Disposition"] == f'attachment; filename="{pdf.name}"'
    csv = client.get(f"/export/csv?file={pdf.name}")
    assert csv.headers["Content-Disposition"] == f'attachment; filename="{stem}.csv"'


@pytest.mark.skipif(not HAS_WEASYPRINT, reason="braucht WeasyPrint/Pango (Rendering)")
@pytest.mark.parametrize("language,ui_language,stem", _EXPORT_NAMES)
def test_xrechnung_writes_standalone_xml(client, language, ui_language, stem):
    # XRechnung-Modus: einreichbare .xml + PDF-Sichtexemplar; .xml herunterladbar.
    client.set_cookie("lang", ui_language)
    r = export_invoice(client, data=dict(
        _FORM, profile="xrechnung", language=language,
        buyer_city="Köln", buyer_postcode="50667", buyer_address_line="Domkloster 4",
        buyer_email="k@muster.de", buyer_reference="04011000-12345-67",
    ))
    assert r.status_code == 200
    pdf = appmod.OUTPUT_DIR / f"{stem}.pdf"
    assert pdf.exists()  # Sichtexemplar
    xml = pdf.with_suffix(".xml")
    assert xml.exists()  # einreichbare XRechnung
    assert b"xrechnung_3.0" in xml.read_bytes()  # korrekte CIUS-Spec-ID
    assert appmod.validation_status.read(xml, appmod.document_validation.validation_ruleset())["state"] == "valid"
    assert appmod.validation_status.read(pdf, appmod.document_validation.validation_ruleset()) is None
    d = client.get(f"/download/{xml.name}")
    assert d.status_code == 200 and "xml" in d.headers["Content-Type"]
    assert d.headers["Content-Disposition"] == f'attachment; filename="{xml.name}"'
    assert "PDF + XML" in r.get_data(as_text=True)  # kombinierter Download angeboten
    # ZIP-Bundle enthält PDF + XML
    import io
    import zipfile
    assert f"/download-zip/{pdf.name}" in r.text
    z = client.get(f"/download-zip/{pdf.name}")
    assert z.status_code == 200 and "zip" in z.headers["Content-Type"]
    assert z.headers["Content-Disposition"] == f'attachment; filename="{stem}.zip"'
    names = sorted(zipfile.ZipFile(io.BytesIO(z.data)).namelist())
    assert names == [pdf.name, xml.name]


@pytest.mark.skipif(not HAS_WEASYPRINT, reason="braucht WeasyPrint/Pango (Rendering)")
def test_generate_retry_reuses_original_and_conflict_is_rejected(client):
    export_invoice(client, data=dict(_FORM))
    path = appmod.OUTPUT_DIR / "Rechnung_2026-001.pdf"
    original = path.read_bytes()
    receipt = appmod.validation_status.receipt_path(path)
    record = json.loads(receipt.read_text())
    record["ruleset"] = "old-rules"
    receipt.write_text(json.dumps(record))
    retry = export_invoice(client, data=dict(_FORM))
    assert retry.status_code == 200
    assert len(list(appmod.OUTPUT_DIR.glob("*.pdf"))) == 1
    assert "bereits unverändert" in retry.get_data(as_text=True)
    # Reuse returns the original file, not the newly rendered/checked bytes.
    assert appmod.validation_status.read(path, appmod.document_validation.validation_ruleset())["state"] == "rules_changed"
    conflict = export_invoice(client, data=dict(_FORM, unit_price="200"), follow_redirects=True)
    import re
    flashes = json.loads(re.search(r"window.FLASHES = (.*);", conflict.get_data(as_text=True)).group(1))
    assert any("bestehende Rechnung wurde nicht verändert" in message for _, message in flashes)
    assert (appmod.OUTPUT_DIR / "Rechnung_2026-001.pdf").read_bytes() == original
    assert len(list(appmod.OUTPUT_DIR.glob("*.pdf"))) == 1


# --- Desktop-Modus: „Im Finder zeigen" statt Download (WKWebView lädt nicht) ----

def _make_archive_entry(out, number="2026-001"):
    """PDF + Sidecar-JSON in OUTPUT_DIR anlegen -> Archiv-Eintrag mit Entwurf."""
    stem = f"Rechnung_{number}"
    (out / f"{stem}.pdf").write_bytes(b"%PDF-1.4")
    (out / f"{stem}.json").write_text(json.dumps({
        "invoice": {"number": number, "issue_date": "2026-03-15",
                    "currency": "EUR", "tax_treatment": "de_19"},
        "buyer": {"name": "Muster GmbH", "country": "DE"},
        "items": [{"description": "Leistung", "quantity": "1",
                   "unit": "C62", "unit_price": "100"}],
    }), encoding="utf-8")
    write_invoice_pdf(out / f"{stem}.pdf")
    return f"{stem}.pdf"


@pytest.mark.parametrize("sidecar", ["valid", "missing", "invalid"])
def test_archive_preview_preserves_original_pdf(client, monkeypatch, sidecar):
    filename = _make_archive_entry(appmod.OUTPUT_DIR)
    original = b"%PDF-1.4\nOriginal archived invoice layout and seller\n%%EOF"
    path = appmod.OUTPUT_DIR / filename
    path.write_bytes(original)
    if sidecar == "missing":
        path.with_suffix(".json").unlink()
    elif sidecar == "invalid":
        path.with_suffix(".json").write_text("invalid JSON", encoding="utf-8")

    def unexpected_render(*args, **kwargs):
        pytest.fail("Archive previews must not render current templates or seller data")

    monkeypatch.setattr(appmod, "render_invoice_preview", unexpected_render)
    monkeypatch.setattr(appmod, "load_seller", unexpected_render)
    response = client.get("/archive/preview/" + filename)
    assert response.status_code == 200
    assert response.mimetype == "application/pdf"
    assert response.headers["Content-Disposition"].startswith("inline;")
    assert response.data == client.get("/view/" + filename).data == original
    assert path.read_bytes() == original


@pytest.mark.parametrize("filename", ["missing.pdf", "Rechnung_2026-001.json", "../outside.pdf"])
def test_archive_preview_rejects_invalid_files(client, filename):
    _make_archive_entry(appmod.OUTPUT_DIR)
    assert client.get("/archive/preview/" + filename).status_code == 404


@pytest.mark.parametrize("has_sidecar", [False, True])
def test_archive_rows_offer_original_pdf_preview(client, has_sidecar):
    from lxml import html

    filename = _make_archive_entry(appmod.OUTPUT_DIR)
    if not has_sidecar:
        (appmod.OUTPUT_DIR / filename).with_suffix(".json").unlink()
    doc = html.fromstring(client.get("/settings/panel?year=all").data)
    rows = doc.xpath('//tr[@class="arch-row"]')
    assert len(rows) == 1
    assert rows[0].get("data-preview-url").startswith("/archive/preview/" + filename + "?issuer=default&scope=")
    assert "&archive_revision=" in rows[0].get("data-preview-url")


def test_reveal_missing_file_404(client):
    # Pfad-Prüfung greift vor dem Plattform-Check -> 404 auch auf der CI (Linux).
    assert confirmed_post(client, "/reveal/gibtsnicht.pdf").status_code == 404


def test_reveal_existing_file_opens_finder(client, monkeypatch):
    pdf = _make_archive_entry(appmod.OUTPUT_DIR)
    calls = []
    monkeypatch.setattr("subprocess.run", lambda *a, **k: calls.append(a[0]))
    monkeypatch.setattr(appmod, "sys", SimpleNamespace(platform="darwin"))
    r = confirmed_post(client, "/reveal/" + pdf)
    assert r.status_code == 200 and r.get_json()["ok"]
    assert calls and calls[0][:2] == ["open", "-R"]


def test_settings_panel_desktop_uses_reveal(client, monkeypatch):
    _make_archive_entry(appmod.OUTPUT_DIR)
    monkeypatch.setitem(appmod.app.config, "DESKTOP", True)
    body = client.get("/settings/panel").get_data(as_text=True)
    assert "reveal-btn" in body and "csv-export-btn" in body
    assert "/download/" not in body  # keine echten Download-Links im Desktop


def test_export_csv_desktop_writes_file(client, monkeypatch):
    pdf = _make_archive_entry(appmod.OUTPUT_DIR)
    monkeypatch.setattr("subprocess.run", lambda *a, **k: None)  # kein Finder
    monkeypatch.setattr(appmod, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setitem(appmod.app.config, "DESKTOP", True)
    r = client.get("/export/csv?file=" + pdf)
    assert r.is_json and r.get_json()["ok"]
    assert (appmod.OUTPUT_DIR / "Rechnung_2026-001.csv").exists()


def test_export_csv_browser_downloads(client):
    pdf = _make_archive_entry(appmod.OUTPUT_DIR)  # DESKTOP nicht gesetzt
    r = client.get("/export/csv?file=" + pdf)
    assert "text/csv" in r.headers["Content-Type"]


def test_settings_save_fetch_returns_json(client):
    # Stammdaten speichern per fetch -> JSON + Toast statt Redirect/Banner.
    r = confirmed_post(client, "/settings", data={"name": "Neu GmbH", "seller_revision": appmod.seller_revision(appmod.load_seller())},
                    headers={"X-Requested-With": "fetch"})
    d = r.get_json()
    assert d["ok"] and d["message"]
    assert json.loads(appmod.SELLER_FILE.read_text(encoding="utf-8"))["name"] == "Neu GmbH"
    # Ohne Header: klassischer Redirect (No-JS-Fallback)
    r2 = confirmed_post(client, "/settings", data={"name": "Neu GmbH", "seller_revision": appmod.seller_revision(appmod.load_seller())})
    assert r2.status_code in (302, 303)


def test_csv_export_escapes_formula_injection(client):
    out = appmod.OUTPUT_DIR
    (out / "Rechnung_2026-001.pdf").write_bytes(b"%PDF-1.4")
    (out / "Rechnung_2026-001.json").write_text(json.dumps({
        "invoice": {"number": "2026-001", "issue_date": "2026-03-01",
                    "currency": "EUR", "tax_treatment": "de_19"},
        "buyer": {"name": "=SUM(A1:A9)", "country": "DE"},
        "items": [{"description": "L", "quantity": "1", "unit": "C62", "unit_price": "100"}],
    }), encoding="utf-8")
    write_invoice_pdf(out / "Rechnung_2026-001.pdf")
    body = client.get("/export/csv").get_data(as_text=True)
    assert "'=SUM(A1:A9)" in body          # mit ' entschärft
    assert ";=SUM(A1:A9)" not in body      # nicht roh als Formel


def test_customers_delete_fetch_json(client):
    appmod.save_customers([{"name": "Muster GmbH", "country": "DE"}])
    hdr = {"X-Requested-With": "fetch"}
    r = confirmed_post(client, "/customers/delete", headers=hdr, data={"buyer_name": "Muster GmbH"})
    d = r.get_json()
    assert d["ok"] and "Muster GmbH" in d["message"] and d["customers"] == []
    # Unbekannter Name -> ok:False
    assert confirmed_post(client, "/customers/delete", headers=hdr,
                       data={"buyer_name": "Gibtsnicht"}).get_json()["ok"] is False


def test_normalize_number_matches_calc_js_num():
    # normalize_number() muss dieselben Werte liefern wie num() in static/calc.js
    # (Spiegel: tests/calc.test.js::"num: Parität-Fälle"). Sonst weichen Vorschau
    # (Client) und PDF/XML (Server) bei deutscher Zahlenschreibweise ab.
    cases = [
        ("1234,56", 1234.56), ("1.234,56", 1234.56), ("2.500,00", 2500.0),
        ("1234.56", 1234.56), ("1.234.567", 1234567.0), ("1.234", 1.234),
        ("1234", 1234.0), ("", 0.0), ("abc", 0.0), ("12,", 12.0), ("1e9", 1e9),
    ]
    for raw, expected in cases:
        assert float(_dec(normalize_number(raw))) == expected, raw


def test_logo_stored_only_if_valid_image_data_uri(client):
    from werkzeug.datastructures import MultiDict
    good = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUg=="
    s = appmod.apply_seller_form({"name": "S"}, MultiDict({"logo": good}))
    assert s["logo"] == good
    # Kein Bild-data-URI -> verworfen (kein beliebiger Inhalt)
    s2 = appmod.apply_seller_form({"name": "S"}, MultiDict({"logo": "javascript:alert(1)"}))
    assert s2["logo"] == ""
    # Übergroßes Logo -> verworfen
    big = "data:image/png;base64," + ("A" * 1_600_000)
    s3 = appmod.apply_seller_form({"name": "S"}, MultiDict({"logo": big}))
    assert s3["logo"] == ""


def test_logo_appears_in_preview(client):
    out = appmod.SELLER_FILE
    base = json.loads(out.read_text(encoding="utf-8"))
    base["logo"] = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    out.write_text(json.dumps(base), encoding="utf-8")
    body = confirmed_post(client, "/preview-html", data={
        "description": "L", "quantity": "1", "unit_price": "100", "tax_treatment": "de_19",
    }).get_data(as_text=True)
    assert "brand-mark" in body and base["logo"] in body


def test_customers_save_fetch_returns_json(client):
    # Per fetch (JS): JSON statt Redirect -> kein Reload, Toast im Client.
    hdr = {"X-Requested-With": "fetch"}
    r = confirmed_post(client, "/customers/save", headers=hdr,
                    data={"buyer_name": "Muster GmbH", "buyer_country": "DE"})
    d = r.get_json()
    assert d["ok"] and "Muster GmbH" in d["message"]
    assert any(c["name"] == "Muster GmbH" for c in d["customers"])
    # Fehlender Name -> ok: False mit Meldung
    assert confirmed_post(client, "/customers/save", headers=hdr, data={}).get_json()["ok"] is False
    # Ohne fetch-Header bleibt der klassische Redirect (No-JS-Fallback)
    r2 = confirmed_post(client, "/customers/save", data={"buyer_name": "X", "buyer_country": "DE"})
    assert r2.status_code in (302, 303)


def test_customer_payment_term_roundtrip(client):
    # Kundenspezifisches Zahlungsziel: Formular -> buyer -> Kundenspeicher.
    from werkzeug.datastructures import MultiDict
    md = MultiDict({"buyer_name": "Muster GmbH", "buyer_country": "DE",
                    "buyer_payment_term_days": "30"})
    buyer = appmod.buyer_from_form(md)
    assert buyer["payment_term_days"] == "30"
    appmod.upsert_customer(buyer)
    saved = appmod.load_customers()
    assert saved[0]["payment_term_days"] == "30"


# --- Erststart: nach dem Datenordner fragen ------------------------------------

def test_first_run_shows_folder_modal(client, monkeypatch, tmp_path):
    # Frisch: weder config.json noch seller.json -> Willkommens-Dialog mit Ordnerwahl.
    monkeypatch.setattr(appmod, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setattr(appmod, "SELLER_FILE", tmp_path / "kein_seller.json")
    body = client.get("/").get_data(as_text=True)
    assert "onboard-modal" in body
    assert 'name="origin" value="onboarding"' in body
    assert "Documents" in body  # vorgeschlagener Pfad


def test_no_folder_modal_when_seller_exists(client):
    # Der client-Fixture legt seller.json an -> kein Erststart, kein Dialog.
    body = client.get("/").get_data(as_text=True)
    assert "onboard-modal" not in body


# --- Mehrere Bankkonten (#26) ---------------------------------------------------

def test_seller_accounts_combines_primary_and_extras():
    flat = {"name": "S", "iban": "DE11", "bic": "B1", "bank_name": "Bank A",
            "account_name": "Inh"}
    assert len(appmod.seller_accounts(flat)) == 1
    combo = dict(flat, accounts=[{"bank_name": "Wise", "iban": "DE22"}, {"iban": ""}])
    accts = appmod.seller_accounts(combo)
    assert [a["iban"] for a in accts] == ["DE11", "DE22"]  # leeres Konto übersprungen
    assert appmod.seller_accounts({"name": "X"}) == []  # ohne IBAN keine Konten
    # Auswahl per IBAN (stabiler Schlüssel), tolerant gegen Leerzeichen/Kleinschreibung
    assert appmod.select_account(combo, "DE22")["bank_name"] == "Wise"
    assert appmod.select_account(combo, "de 22")["bank_name"] == "Wise"
    # Unbekannte IBAN / kein Schlüssel -> erstes Konto
    assert appmod.select_account(combo, "DE99")["iban"] == "DE11"
    assert appmod.select_account(combo, None)["iban"] == "DE11"
    # Alt-Sidecars: numerischer Index wird weiter unterstützt (inkl. Clamp)
    assert appmod.select_account(combo, "1")["iban"] == "DE22"
    assert appmod.select_account(combo, "99")["iban"] == "DE11"
    # Kernfix: IBAN-Auswahl übersteht das Wegfallen des Hauptkontos (Index täte das nicht)
    shifted = {"name": "S", "iban": "", "accounts": [
        {"iban": "DEAA"}, {"iban": "DE22", "bank_name": "Wise"}]}
    assert appmod.select_account(shifted, "DE22")["bank_name"] == "Wise"


def test_apply_seller_form_parses_extra_accounts():
    from werkzeug.datastructures import MultiDict
    md = MultiDict()
    md.add("has_accounts_section", "1")
    for k, v in [("acct_iban", "DE22"), ("acct_bic", "B2"),
                 ("acct_bank_name", "Wise"), ("acct_account_name", "Inh")]:
        md.add(k, v)
    for k in ("acct_iban", "acct_bic", "acct_bank_name", "acct_account_name"):
        md.add(k, "")  # leerer Block -> wird verworfen
    seller = appmod.apply_seller_form({"name": "S", "iban": "DE11"}, md)
    assert seller["accounts"] == [{"kind": "iban", "account_name": "Inh",
                                   "bank_name": "Wise", "iban": "DE22", "bic": "B2"}]


def test_apply_seller_form_parses_intl_account():
    """Kontotyp 'International' -> Kontonummer/Routing/SWIFT statt IBAN/BIC."""
    from werkzeug.datastructures import MultiDict
    md = MultiDict()
    md.add("has_accounts_section", "1")
    # Zwei Zeilen: eine International (mit Kontonummer), eine leere -> verworfen.
    for k, vals in [
        ("acct_kind", ["intl", "intl"]),
        ("acct_account_number", ["123456789", ""]),
        ("acct_routing", ["021000021", ""]),
        ("acct_swift", ["CHASUS33", ""]),
        ("acct_iban", ["", ""]), ("acct_bic", ["", ""]),
        ("acct_bank_name", ["Chase", ""]), ("acct_account_name", ["Tim", ""]),
    ]:
        for v in vals:
            md.add(k, v)
    seller = appmod.apply_seller_form({"name": "S", "iban": "DE11"}, md)
    assert seller["accounts"] == [{
        "kind": "intl", "account_name": "Tim", "bank_name": "Chase",
        "account_number": "123456789", "routing": "021000021", "swift": "CHASUS33",
    }]


def test_seller_accounts_and_select_intl():
    """seller_accounts nimmt Intl-Konten auf; Auswahl per Kontonummer als Schlüssel."""
    seller = {"name": "S", "iban": "DE11", "bic": "B1", "accounts": [
        {"kind": "intl", "account_number": "999888", "swift": "CHASUS33",
         "bank_name": "Chase"},
    ]}
    accts = appmod.seller_accounts(seller)
    assert [a["kind"] for a in accts] == ["iban", "intl"]
    # Auswahl per Kontonummer (stabiler Schlüssel), tolerant gegen Leerzeichen
    assert appmod.select_account(seller, "999888")["bank_name"] == "Chase"
    assert appmod.select_account(seller, "999 888")["swift"] == "CHASUS33"
    # Intl-Hauptkonto (flache Felder) ohne IBAN wird über die Kontonummer erkannt
    intl_primary = {"name": "S", "bank_kind": "intl", "account_number": "555",
                    "swift": "ABCDUS33"}
    accts2 = appmod.seller_accounts(intl_primary)
    assert len(accts2) == 1 and accts2[0]["kind"] == "intl"
    assert appmod.select_account(intl_primary, "555")["swift"] == "ABCDUS33"


def test_invoice_form_has_account_selector_element(client):
    # Auswähler ist immer im DOM (JS befüllt ihn aus den Konten + blendet ihn ab 2
    # Konten ein); initial ausgeblendet. Die weiteren Konten stehen in den Stammdaten.
    body = client.get("/").get_data(as_text=True)
    assert 'id="bank-select-wrap"' in body and 'name="bank_account"' in body
    assert 'id="add-account"' in body and 'id="acct-template"' in body


def test_preview_uses_selected_account(client):
    out = appmod.SELLER_FILE
    base = json.loads(out.read_text(encoding="utf-8"))
    base["accounts"] = [{"iban": "DE99USD0", "bic": "B2",
                         "bank_name": "Wise", "account_name": "Inh"}]
    out.write_text(json.dumps(base), encoding="utf-8")
    form = {"description": "L", "quantity": "1", "unit_price": "100",
            "tax_treatment": "de_19"}
    # Konto per IBAN gewählt -> erscheint im Vorschau-HTML ...
    body1 = confirmed_post(client, "/preview-html", data=dict(form, bank_account="DE99USD0")).get_data(as_text=True)
    assert "DE99USD0" in body1
    # ... Hauptkonto (per IBAN) zeigt die flache IBAN, nicht das Zweitkonto.
    body0 = confirmed_post(client, "/preview-html", data=dict(form, bank_account=base["iban"])).get_data(as_text=True)
    assert base["iban"] in body0 and "DE99USD0" not in body0
    # Alt-Sidecar-Kompatibilität: numerischer Index funktioniert weiter.
    bodyl = confirmed_post(client, "/preview-html", data=dict(form, bank_account="1")).get_data(as_text=True)
    assert "DE99USD0" in bodyl


def test_data_dir_set_onboarding_redirects_to_form(client, monkeypatch):
    # set_data_dir stubben -> keine echten Dateioperationen; nur Redirect-Ziel prüfen.
    monkeypatch.setattr(appmod, "set_data_dir", lambda raw: (True, "data_dir_saved"))
    r = confirmed_post(client, "/data-dir", data={"data_dir": "/x", "origin": "onboarding"})
    assert r.status_code in (302, 303) and "validate" not in r.headers["Location"]
    r2 = confirmed_post(client, "/data-dir", data={"data_dir": "/x"})  # ohne origin -> Einstellungen
    assert r2.status_code in (302, 303) and "validate" in r2.headers["Location"]


def test_parse_items_lump_sum_forces_quantity_one():
    """Pauschal (LS) ist ein Festbetrag: Menge wird serverseitig auf 1 normalisiert
    (Client sperrt das Feld; hier der No-JS-/Alt-Draft-Pfad)."""
    from werkzeug.datastructures import MultiDict
    form = MultiDict([
        ("description", "Projektpauschale"), ("quantity", "3"),
        ("unit", "LS"), ("unit_price", "1000"),
        ("description", "Beratung"), ("quantity", "2"),
        ("unit", "HUR"), ("unit_price", "100"),
    ])
    items = appmod.parse_items(form)
    assert items[0]["unit"] == "LS" and items[0]["quantity"] == "1"
    assert items[1]["quantity"] == "2"  # andere Einheiten bleiben unangetastet


def test_archive_check_targets_xml_for_xrechnung(client):
    """Bei XRechnung-Einträgen (standalone .xml + Sicht-PDF) muss "prüfen" die
    einreichbare XML prüfen, nicht das PDF (das PDF hat kein eingebettetes XML)."""
    out = appmod.OUTPUT_DIR
    (out / "Rechnung_2026-001.pdf").write_bytes(b"%PDF-1.4")
    (out / "Rechnung_2026-001.xml").write_bytes(b"<x/>")
    (out / "Rechnung_2026-001.json").write_text(json.dumps({
        "invoice": {"number": "2026-001", "issue_date": "2026-03-15",
                    "profile": "xrechnung"},
        "buyer": {"name": "K"}, "items": [],
    }), encoding="utf-8")
    # Hybrid-Eintrag ohne .xml daneben: prüft weiterhin das PDF.
    (out / "Rechnung_2026-002.pdf").write_bytes(b"%PDF-1.4")
    html = client.get("/settings/panel?year=all").get_data(as_text=True)
    assert 'value="Rechnung_2026-001.xml"' in html
    assert 'value="Rechnung_2026-002.pdf"' in html
    # Die Prüfung der XML läuft direkt über den XML-Pfad (kein PDF-Extrakt).
    r = confirmed_post(client, "/settings/panel", data={"filename": "Rechnung_2026-001.xml"})
    assert r.status_code == 200
    assert "Rechnung_2026-001.xml" in r.get_data(as_text=True)


def test_archive_shows_buyer_and_amount(client):
    """Archiv-Zeile zeigt Kunde (zweite Zeile) und Brutto-Betrag aus dem Sidecar."""
    out = appmod.OUTPUT_DIR
    (out / "Rechnung_2026-003.json").write_text(json.dumps({
        "invoice": {"number": "2026-003", "issue_date": "2026-03-15",
                    "currency": "EUR", "tax_treatment": "de_19"},
        "buyer": {"name": "Muster GmbH", "country": "DE"},
        "items": [{"description": "L", "quantity": "2", "unit": "C62",
                   "unit_price": "100"}],
    }), encoding="utf-8")
    write_invoice_pdf(out / "Rechnung_2026-003.pdf")
    # Eintrag ohne Sidecar: Zeile bleibt ohne Kunde/Betrag, Panel rendert trotzdem.
    (out / "Rechnung_2026-004.pdf").write_bytes(b"%PDF-1.4")
    html = client.get("/settings/panel?year=all").get_data(as_text=True)
    assert "Muster GmbH" in html
    assert "238,00" in html  # 2x100 netto + 19 %
    # Angezeigt wird die Rechnungsnummer (Datei nur als Tooltip) ...
    from lxml.html import fromstring
    page = fromstring(html)
    assert page.xpath('//td[@title="Rechnung_2026-003.pdf"]//span[@class="arch-id"]/text()') == ["2026-003"]
    # ... ohne Sidecar wird die Nummer aus dem Tool-Namensschema abgeleitet.
    assert page.xpath('//td[@title="Rechnung_2026-004.pdf"]//span[@class="arch-id"]/text()') == ["2026-004"]


def test_check_updates_compares_version(client, monkeypatch):
    """/check-updates: neueste GitHub-Tag-Version vs. App-Version, nur auf Klick."""

    class _Resp:
        def __init__(self, payload):
            self._b = json.dumps(payload).encode()
        def read(self):
            return self._b
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    # Neuere Version verfügbar -> update_available True, Tag-"v" wird gestrippt.
    monkeypatch.setattr("urllib.request.urlopen",
                        lambda *a, **k: _Resp({"tag_name": "v9.9.9", "html_url": "https://x/rel"}))
    r = confirmed_post(client, "/check-updates")
    d = r.get_json()
    assert d["update_available"] is True and d["latest"] == "9.9.9"
    assert d["current"] == appmod.APP_VERSION and d["url"] == "https://x/rel"

    # Gleiche Version -> kein Update.
    monkeypatch.setattr("urllib.request.urlopen",
                        lambda *a, **k: _Resp({"tag_name": "v" + appmod.APP_VERSION}))
    assert confirmed_post(client, "/check-updates").get_json()["update_available"] is False

    # Netzwerkfehler -> error=offline, kein Crash.
    def _boom(*a, **k):
        raise OSError("no net")
    monkeypatch.setattr("urllib.request.urlopen", _boom)
    assert confirmed_post(client, "/check-updates").get_json()["error"] == "offline"


def test_csv_storno_offsets_original(client):
    import csv
    import io
    for name, kind in (("Original", "380"), ("Storno", "381")):
        (appmod.OUTPUT_DIR / f"{name}.pdf").write_bytes(b"%PDF")
        (appmod.OUTPUT_DIR / f"{name}.json").write_text(json.dumps({
            "invoice": {"number": name, "doc_type": kind, "issue_date": "2026-01-01",
                        "ref_number": "Original" if kind == "381" else "",
                        "tax_treatment": "de_19"},
            "items": [{"quantity": "2", "unit_price": "100"}],
        }))
        write_invoice_pdf(appmod.OUTPUT_DIR / f"{name}.pdf")
    rows = list(csv.DictReader(io.StringIO(client.get('/export/csv').get_data(as_text=True).lstrip('\ufeff')), delimiter=';'))
    assert [r['Brutto'] for r in rows] == ['238,00', '-238,00']
    assert rows[1]['Belegart'] == '381'
    assert rows[1]['Originalrechnung'] == 'Original'


def _mock_generation(monkeypatch):
    monkeypatch.setattr(invoice_generation, 'build_xml', lambda data: b'<xml/>')
    monkeypatch.setattr(invoice_generation, 'build_pdf', lambda html, xml: b'%PDF-test')
    monkeypatch.setattr(appmod.document_validation, 'extract_xml_from_pdf', lambda pdf: b'<xml/>')
    monkeypatch.setattr(appmod.document_validation, 'validate_xml_bytes', lambda xml: (True, []))
    monkeypatch.setattr(appmod.document_validation, 'validate_schematron', lambda xml: {
        'available': True, 'ok': True, 'errors': [], 'error': None, 'guideline': 'urn:cen.eu:en16931:2017',
    })


def test_generation_warns_when_only_validation_receipt_cannot_be_saved(client, monkeypatch):
    _mock_generation(monkeypatch)
    def fail_save(*args):
        raise OSError('Disk full')
    monkeypatch.setattr(appmod.validation_status, 'save', fail_save)
    response = export_invoice(client, data=_FORM)
    assert response.status_code == 200
    assert appmod.translate('de')['validation_save_failed'] in response.text
    pdf = appmod.OUTPUT_DIR / 'Rechnung_2026-001.pdf'
    assert pdf.is_file() and pdf.with_suffix('.json').is_file()
    assert appmod.validation_status.read(pdf, appmod.document_validation.validation_ruleset())['state'] == 'unsaved'


@pytest.mark.parametrize('sch', [
    {'available': False, 'ok': None, 'errors': [], 'error': None},
    {'available': False, 'ok': None, 'errors': [], 'error': 'Validator failed'},
    {'available': True, 'ok': False, 'errors': ['Business rule failed'], 'error': None},
])
def test_generation_never_claims_unverified_success(client, monkeypatch, sch):
    _mock_generation(monkeypatch)
    monkeypatch.setattr(appmod.document_validation, 'validate_schematron', lambda xml: sch)
    response = export_invoice(client, data=_FORM)
    assert response.status_code == 422
    assert 'id="invoice-form"' in response.text and 'id="export-validation-errors"' in response.text
    assert 'Validierung bestanden' not in response.get_data(as_text=True)
    assert not list(appmod.OUTPUT_DIR.glob("*.pdf"))
    assert "last_invoice_number" not in appmod.load_seller()
    if sch['error']:
        assert sch['error'] in response.get_data(as_text=True)


def test_generate_preserves_updated_seller(client, monkeypatch):
    _mock_generation(monkeypatch)
    def render(html, xml):
        seller = appmod.load_seller()
        seller['name'] = 'Updated seller'
        appmod.save_seller(seller)
        return b'%PDF-test'
    with monkeypatch.context() as patch:
        patch.setattr(invoice_generation, 'build_pdf', render)
        conflict = export_invoice(client, data=_FORM)
    assert conflict.status_code == 409
    assert 'id="export-conflict"' in conflict.text
    assert appmod.load_seller()['name'] == 'Updated seller'
    assert 'last_invoice_number' not in appmod.load_seller()
    assert not list(appmod.OUTPUT_DIR.glob('*'))
    # A fresh review uses the external change and advances the number exactly once.
    assert export_invoice(client, data=_FORM).status_code == 200
    assert appmod.load_seller()['last_invoice_number'] == _FORM['number']
    archived = json.loads(next(appmod.OUTPUT_DIR.glob('*.json')).read_bytes())
    assert archived['seller']['name'] == 'Updated seller'


def test_parallel_generate_preserves_all_invoices(client, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    _mock_generation(monkeypatch)
    def generate(i):
        with appmod.app.test_client() as c:
            return export_invoice(c, data=dict(_FORM, number=f'2026-{i+1:03d}', buyer_name=f'Buyer {i}')).status_code
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(generate, range(8))) == [200] * 8
    assert len(list(appmod.OUTPUT_DIR.glob('*.pdf'))) == 8
    buyers = {json.loads(p.read_text())['buyer']['name'] for p in appmod.OUTPUT_DIR.glob('*.json')}
    assert buyers == {f'Buyer {i}' for i in range(8)}


def test_precise_price_in_invoice_preview(client):
    response = confirmed_post(client, '/preview-html', data=dict(_FORM, quantity='1000', unit_price='0.004'))
    assert response.status_code == 200
    assert '0,004' in response.get_data(as_text=True)


def test_uploaded_validation_requires_schematron(client, monkeypatch):
    import io
    _mock_generation(monkeypatch)
    monkeypatch.setattr(appmod.document_validation, 'validate_schematron', lambda xml: {
        'available': False, 'ok': None, 'errors': [], 'error': None,
    })
    with appmod.app.test_request_context('/validate', method='POST', data={
        'file': (io.BytesIO(b'<xml/>'), 'invoice.xml'),
    }):
        result = appmod._validate_request()
    assert result['xsd_ok'] is True
    assert result['ok'] is False


@pytest.mark.parametrize('endpoint', ['/settings/panel', '/validate'])
@pytest.mark.parametrize('with_sidecars', [False, True])
def test_archive_orders_by_recorded_time_or_stable_number_when_unknown(client, endpoint, with_sidecars):
    import os

    from lxml import html

    numbers = ['2026-07', '2026-008', '2026-009', '2026-010', '2026-011']
    for index, number in enumerate(numbers):
        pdf = appmod.OUTPUT_DIR / f'Rechnung_{number}.pdf'
        pdf.write_bytes(b'%PDF-1.4')
        # Same displayed minute, different seconds: sort by the actual timestamp.
        stamp = 1_780_000_000 + index
        os.utime(pdf, (stamp, stamp))
        if with_sidecars:
            pdf.with_suffix('.json').write_text(json.dumps({
                '_archive': {'created_at': datetime.fromtimestamp(stamp, UTC).isoformat()},
                'invoice': {'number': number, 'issue_date': '2026-01-01'},
                'buyer': {'name': 'Example Client'}, 'items': [],
            }))
    before = {p.name: p.read_bytes() for p in appmod.OUTPUT_DIR.iterdir()}
    page = html.fromstring(client.get(endpoint + '?year=all').data)
    ordered = page.xpath('//button[contains(@class, "js-delete")]/@data-filename')
    assert ordered == [f'Rechnung_{n}.pdf' for n in reversed(numbers)]
    assert {p.name: p.read_bytes() for p in appmod.OUTPUT_DIR.iterdir()} == before


@pytest.mark.parametrize('endpoint', ['/settings/panel', '/validate'])
def test_archive_sort_choices_use_numeric_numbers_and_customer_names(client, endpoint):
    import os

    from lxml import html

    for index, (number, customer) in enumerate([('2026-07', 'Alpha'), ('2026-008', 'Zulu'), ('2026-011', 'Beta')]):
        pdf = appmod.OUTPUT_DIR / f'Rechnung_{number}.pdf'
        pdf.write_bytes(b'%PDF-1.4')
        # Creation order deliberately differs from number and customer order.
        stamp = 1_780_000_000 - index
        os.utime(pdf, (stamp, stamp))
        pdf.with_suffix('.json').write_text(json.dumps({
            '_archive': {'created_at': datetime.fromtimestamp(stamp, UTC).isoformat()},
            'invoice': {'number': number}, 'buyer': {'name': customer},
        }))

    def numbers(url):
        page = html.fromstring(client.get(url).data)
        return page.xpath('//span[@class="arch-id"]/text()')

    assert numbers(endpoint + '?sort=number') == ['2026-011', '2026-008', '2026-07']
    assert numbers(endpoint) == ['2026-011', '2026-008', '2026-07']  # remembered preference
    assert numbers(endpoint + '?sort=customer') == ['2026-07', '2026-011', '2026-008']
    assert numbers(endpoint + '?sort=created') == ['2026-07', '2026-008', '2026-011']
    assert numbers(endpoint + '?sort=invalid') == ['2026-07', '2026-008', '2026-011']


@pytest.mark.parametrize('endpoint', ['/settings/panel', '/validate'])
def test_archive_sort_keeps_year_filter(client, endpoint):
    from lxml import html

    (appmod.OUTPUT_DIR / 'Rechnung_2026-001.pdf').write_bytes(b'%PDF-1.4')
    page = html.fromstring(client.get(endpoint, query_string={
        'sort': 'customer', 'year': 'all',
    }).data)
    assert page.get_element_by_id('archive-year-select').value == 'all'
    assert page.get_element_by_id('archive-sort-select').value == 'customer'


@pytest.mark.parametrize("failure", ["xsd", "rules", "unavailable", "missing_xml", "wrong_xml"])
def test_failed_validation_leaves_archive_customers_and_counter_unchanged(client, monkeypatch, failure):
    _mock_generation(monkeypatch)
    seller = appmod.SELLER_FILE.read_bytes()
    appmod.CUSTOMERS_FILE.write_text('[{"name": "Example Client", "city": "Original"}]')
    customers = appmod.CUSTOMERS_FILE.read_bytes()
    if failure == "xsd":
        monkeypatch.setattr(appmod.document_validation, "validate_xml_bytes", lambda _: (False, ["Invalid XML"]))
    elif failure in {"rules", "unavailable"}:
        monkeypatch.setattr(appmod.document_validation, "validate_schematron", lambda _: {
            "available": failure != "unavailable", "ok": False, "errors": ["Failed rule"],
        })
    else:
        monkeypatch.setattr(appmod.document_validation, "extract_xml_from_pdf", lambda _: None if failure == "missing_xml" else b"<other/>")
    response = export_invoice(client, data=_FORM)
    assert response.status_code == 422
    assert 'id="export-validation-errors"' in response.text
    assert 'id="invoice-form"' in response.text
    assert _FORM["description"] in response.text
    if failure in {"missing_xml", "wrong_xml"}:
        assert appmod.translate("de")["archive_xml_mismatch"] in response.text
    assert not list(appmod.OUTPUT_DIR.iterdir())
    assert appmod.SELLER_FILE.read_bytes() == seller
    assert appmod.CUSTOMERS_FILE.read_bytes() == customers
    assert '/download/' not in response.text
