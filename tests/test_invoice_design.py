"""Design editing, issuer isolation, conflict handling and actual PDF/XML exports."""
import io
import json
from itertools import product
from pathlib import Path

import pytest
from helpers import export_invoice
from pypdf import PdfReader
from weasyprint import HTML

import app as m
import invoice_design as design
from invoice_core import render_invoice_preview
from zugferd import build_xml, extract_xml_from_pdf, render_html_pdf, validate_xml_bytes

SELLER = {"name": "Design Test GmbH", "address_line": "Musterstraße 1", "postcode": "10115", "city": "Berlin", "country": "DE", "email": "test@example.com", "phone": "+4930123456", "vat_id": "DE123456789", "iban": "DE02120300000000202051", "bank_name": "Beispielbank"}
BUYER = {"name": "Example Studio", "address_line": "Example Street 2", "postcode": "SW1A 1AA", "city": "London", "country": "GB"}
OTHER = "b" * 32
FORM = {"number": "DESIGN-1", "issue_date": "2026-11-29", "due_date": "2026-12-13", "language": "de", "tax_treatment": "de_19", "buyer_name": "Example Studio", "buyer_country": "DE", "buyer_address_line": "Musterstraße 2", "buyer_city": "Berlin", "buyer_postcode": "10115", "buyer_email": "buyer@example.com", "buyer_reference": "TEST", "description": "Designarbeit", "quantity": "2", "unit": "HUR", "unit_price": "100"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "SELLER_FILE", tmp_path / "seller.json")
    monkeypatch.setattr(m, "CUSTOMERS_FILE", tmp_path / "customers.json")
    monkeypatch.setattr(m, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(m, "DATA_DIR", tmp_path)
    (tmp_path / "output").mkdir()
    m._write_json(m.SELLER_FILE, SELLER)
    other = tmp_path / "issuers" / OTHER
    other.mkdir(parents=True)
    m._write_json(other / "seller.json", SELLER | {"name": "Other GmbH"})
    return m.app.test_client()


def save(client, *, issuer="default", action="create", **fields):
    state = client.get("/designs", query_string={"issuer": issuer}).json
    payload = {"action": action, "name": "Editorial", "settings": design.DEFAULT | {"font": "serif", "accent": "#315c85", "table": "band"}, "revision": state["revision"], "scope": state["scope"]} | fields
    return client.post("/designs/save", query_string={"issuer": issuer}, json=payload)


@pytest.mark.parametrize("value", [None, [], {"font": "url(https://example.com)"}, {"accent": "red;display:none"}, {"accent": "#fff"}, {"css": "body{display:none}"}, {"table": None}])
def test_rejects_arbitrary_style_input(value):
    with pytest.raises(design.DesignError):
        design.validate_settings(value)


def test_preview_does_not_persist_and_assignment_is_per_issuer(client):
    state = client.get("/designs").json
    response = client.post("/designs/preview", data=FORM | {"design_scope": state["scope"], "design": json.dumps({"font": "serif"}), "design_sample": "short"})
    assert response.status_code == 200 and b'data-design-font="serif"' in response.data
    assert not (m.SELLER_FILE.parent / design.FILE_NAME).exists()
    result = save(client)
    assert result.status_code == 200
    identity = result.json["assigned"]
    assert client.get("/designs", query_string={"issuer": OTHER}).json["assigned"] == "standard"
    assert save(client, issuer=OTHER, action="assign", id=identity).status_code == 200
    state = client.get("/designs").json
    template = next(t for t in state["templates"] if t["id"] == identity)
    assert {p["id"] for p in template["used_by"]} == {"default", OTHER}
    assert save(client, action="update", id=identity, name="New").status_code == 400
    assert save(client, action="update", id=identity, name="New", confirm_shared=True).status_code == 200
    copy = save(client, action="create", id=identity, name="Independent").json["assigned"]
    assert copy != identity
    assert client.get("/designs", query_string={"issuer": OTHER}).json["assigned"] == identity
    assert save(client, action="assign", id="standard").status_code == 200
    assert len(client.get("/designs").json["templates"]) == 3


def test_stale_editor_and_moved_data_folder_cannot_overwrite(client):
    stale = client.get("/designs").json
    assert save(client).status_code == 200
    before = (m.SELLER_FILE.parent / design.FILE_NAME).read_bytes()
    assert save(client, revision=stale["revision"]).status_code == 409
    assert save(client, scope="wrong-data-folder").status_code == 409
    assert (m.SELLER_FILE.parent / design.FILE_NAME).read_bytes() == before


def test_original_cannot_be_overwritten_and_restores_initial_rendering(client):
    original_html = client.post("/preview-html", data=FORM).data
    created = save(client, settings=design.DEFAULT | {"recipient_align": "bottom", "table": "band"}).json
    identity = created["assigned"]
    assert save(client, issuer=OTHER, action="assign", id=identity).status_code == 200
    path = m.SELLER_FILE.parent / design.FILE_NAME
    saved_bytes = path.read_bytes()
    assert save(client, action="update", id="standard").status_code == 400
    assert path.read_bytes() == saved_bytes
    assert client.post("/preview-html", data=FORM).data != original_html
    restored = save(client, action="assign", id="standard").json
    assert restored["assigned"] == "standard"
    assert restored["templates"][0]["settings"] == design.DEFAULT
    assert client.post("/preview-html", data=FORM).data == original_html
    # Switching back only removes this issuer's assignment, never a saved template.
    before, after = json.loads(saved_bytes), json.loads(path.read_bytes())
    assert before["templates"] == after["templates"]
    assert after["assignments"] == {OTHER: identity}
    assert save(client, action="assign", id=identity).status_code == 200
    assert client.post("/preview-html", data=FORM).data != original_html


def test_older_templates_get_top_alignment_without_rewriting_storage(client):
    state = {"version": 1, "templates": {OTHER: {"name": "Older design", "settings": {"font": "serif"}}}, "assignments": {"default": OTHER}}
    path = m.SELLER_FILE.parent / design.FILE_NAME
    path.write_text(json.dumps(state))
    before = path.read_bytes()
    response = client.get("/designs").json
    template = next(t for t in response["templates"] if t["id"] == OTHER)
    assert template["settings"] == design.DEFAULT | {"font": "serif"}
    assert response["revision"] == design.revision(state)
    assert path.read_bytes() == before
    assert save(client, action="update", id=OTHER, settings=template["settings"] | {"recipient_align": "bottom"}).status_code == 200


@pytest.mark.parametrize("header,alignment", [("right", value) for value in ("top", "middle", "bottom")] + [(header, "bottom") for header in ("center", "line")])
def test_address_alignment_in_pdf_layout(header, alignment):
    inv = {"number": "ALIGN-1", "issue_date": "2026-11-29", "currency": "EUR", "language": "de", "tax_treatment": "de_19", "design": design.DEFAULT | {"header": header, "recipient_align": alignment}}
    items = [{"description": "Designarbeit", "quantity": "1", "unit": "HUR", "unit_price": "100"}]
    html, _ = render_invoice_preview(SELLER, BUYER, inv, items)
    document = HTML(string=html, base_url=str(Path(m.__file__).parent)).render()
    # Inspect the actual print layout, including font metrics and flex alignment.
    boxes = {}
    for box in document.pages[0]._page_box.descendants():
        if box.element is not None:
            boxes.setdefault(box.element.get("class"), box)
    recipient, sender, details = (boxes[key] for key in ("recipient", "sender", "invoice-line"))
    if header == "right":
        fraction = {"top": 0, "middle": .5, "bottom": 1}[alignment]
        assert sender.height > recipient.height + 10
        assert recipient.position_y + recipient.height * fraction == pytest.approx(sender.position_y + sender.height * fraction, abs=.1)
        assert recipient.position_x + recipient.width < sender.position_x
    else:
        assert recipient.position_y >= sender.position_y + sender.height
    assert details.border_box_y() > max(recipient.position_y + recipient.height, sender.position_y + sender.height)
    pdf = PdfReader(io.BytesIO(document.write_pdf()))
    assert len(pdf.pages) == 1
    text = pdf.pages[0].extract_text()
    assert BUYER["name"] in text and SELLER["name"] in text and "Designarbeit" in text


def test_unreadable_store_is_not_silently_replaced(client):
    path = m.SELLER_FILE.parent / design.FILE_NAME
    path.write_text('{"version": 999}')
    assert client.get("/designs").status_code == 409
    assert client.post("/designs/save", json={"scope": m.issuer_scope()}).status_code == 409
    assert path.read_text() == '{"version": 999}'


def test_linked_store_rejected(client, tmp_path):
    target = tmp_path / "unrelated.json"
    target.write_text("{}")
    (m.SELLER_FILE.parent / design.FILE_NAME).symlink_to(target)
    assert client.get("/designs").status_code == 409
    assert target.read_text() == "{}"


@pytest.mark.parametrize("action", [None, [], {}, "unknown"])
def test_malformed_action_does_not_write(client, action):
    assert save(client, action=action).status_code == 400
    assert not (m.SELLER_FILE.parent / design.FILE_NAME).exists()


def test_retired_issuer_cannot_change_design(client):
    assert save(client).status_code == 200
    before = (m.SELLER_FILE.parent / design.FILE_NAME).read_bytes()
    state = client.get("/designs").json
    m._write_json(m.SELLER_FILE, SELLER | {"_deleted": True})
    response = client.post("/designs/save?issuer=default", json={"scope": state["scope"], "revision": state["revision"], "action": "assign", "id": "standard"})
    assert response.status_code == 410
    assert (m.SELLER_FILE.parent / design.FILE_NAME).read_bytes() == before


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_saved_style_reaches_export_with_snapshot_and_unchanged_xml(client, profile):
    assert save(client).status_code == 200
    response = export_invoice(client, data=FORM | {"profile": profile})
    assert response.status_code == 200
    pdf_path = m.OUTPUT_DIR / "Rechnung_DESIGN-1.pdf"
    pdf = pdf_path.read_bytes()
    archived = json.loads(pdf_path.with_suffix(".json").read_text())
    assert archived["invoice"]["design"]["font"] == "serif"
    xml = pdf_path.with_suffix(".xml").read_bytes() if profile == "xrechnung" else extract_xml_from_pdf(pdf)
    assert validate_xml_bytes(xml)[0]
    no_design = json.loads(json.dumps(archived))
    no_design["invoice"].pop("design")
    assert build_xml(no_design) == xml
    text = "".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)
    assert "238,00" in text and "Designarbeit" in text
    fonts = [font.get_object()["/BaseFont"] for font in PdfReader(io.BytesIO(pdf)).pages[0]["/Resources"]["/Font"].get_object().values()]
    # The archived design is immutable even when a shared template is edited later.
    assert any("IBM-Plex-Serif" in font for font in fonts)
    identity = client.get("/designs").json["assigned"]
    assert save(client, action="update", id=identity, settings=design.DEFAULT | {"font": "mono"}).status_code == 200
    assert pdf_path.read_bytes() == pdf
    assert json.loads(pdf_path.with_suffix(".json").read_text())["invoice"]["design"]["font"] == "serif"


@pytest.mark.parametrize("font,language", list(product(["sans", "serif", "mono"], ["de", "en"])))
def test_variant_combinations_paginate_without_losing_content(font, language):
    index = ["sans", "serif", "mono"].index(font)
    settings = design.DEFAULT | {key: choices[index] for key, choices in design.CHOICES.items()} | {"accent": "#eeeccc"}
    inv = {"number": "MULTI-1", "issue_date": "2026-11-29", "currency": "EUR", "language": language, "tax_treatment": "de_19", "design": settings, "payment_terms": "Zahlbar innerhalb von 14 Tagen."}
    items = [{"description": f"POSITION-{i:02} Long description for invoice rendering", "quantity": "1", "unit": "C62", "unit_price": "100"} for i in range(40)]
    html, _ = render_invoice_preview(SELLER, BUYER, inv, items)
    reader = PdfReader(io.BytesIO(render_html_pdf(html)))
    assert 2 <= len(reader.pages) <= 5
    texts = [page.extract_text() for page in reader.pages]
    all_text = "\n".join(texts)
    for i in range(40):
        assert all_text.count(f"POSITION-{i:02}") == 1
    assert ("4.760,00" if language == "de" else "4,760.00") in all_text
    assert "DE02120300000000202051" in all_text
    for page in texts:
        if "POSITION-" in page:
            assert ("Beschreibung" if language == "de" else "Description") in page


def test_design_storage_moves_with_data_folder(client, tmp_path, monkeypatch):
    assert save(client).status_code == 200
    old = m.SELLER_FILE.parent
    raw = (old / design.FILE_NAME).read_bytes()
    monkeypatch.setattr(m, "CONFIG_FILE", tmp_path / "config-test.json")
    monkeypatch.setattr(m, "BASE", old)
    destination = tmp_path / "new-data"
    assert m.set_data_dir(str(destination))[0]
    assert (destination / design.FILE_NAME).read_bytes() == raw
    assert not (old / design.FILE_NAME).exists()
    assert client.get("/designs").json["assigned"] != "standard"
