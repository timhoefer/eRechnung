"""Four fixed invoice type sizes across previews, exports and legacy templates."""
import base64
import io
import json

import pytest
from lxml import html as lhtml
from pypdf import PdfReader
from test_designer_layout_matrix import inspect_document, invoice_data, spacing_invoice
from test_invoice_design import FORM, save
from test_invoice_design import client as client

import app as m
import invoice_design as design
from invoice_core import render_invoice_preview
from zugferd import _render_pdf_document


def sizes(document):
    return {round(box.style['font_size'] * 72 / 96, 3)
            for page in document.pages for box in page._page_box.descendants()
            if getattr(box, 'text', '').strip()}


@pytest.mark.parametrize("language,labels,supply", [
    ("de", ["Datum", "Fällig", "Leistungsdatum"], "wie Rechnungsdatum"),
    ("en", ["Date", "Due", "Date of supply"], "same as invoice date"),
])
@pytest.mark.parametrize("contact", ["short", "long", "logo"])
@pytest.mark.parametrize("layout", ["row", "right"])
def test_clear_dates_share_sender_axis_and_align_with_title(language, labels, supply, contact, layout):
    seller, buyer, inv, items = spacing_invoice(design.BUNDLED["clear-v3"] | {"details": layout})
    inv["language"] = language
    seller.update(name="Jonas Beispiel", email="hallo@example.org", web="www.example.org")
    if contact != "logo":
        seller.pop("logo")
    if contact == "long":
        seller["email"] = "studio@beispiel-gestaltung.example.org"
    doc = _render_pdf_document(render_invoice_preview(seller, buyer, inv, items)[0])
    boxes = list(doc.pages[0]._page_box.descendants())
    text = [b for b in boxes if getattr(b, "text", "").strip()]

    def fields(name):
        return [b for b in text if b.element.get("class") == name]

    keys, values = fields("date-label"), fields("date-value")
    assert [b.text for b in keys] == labels
    assert [b.text for b in values] == ["04.12.2026", "18.12.2026", supply]
    phone = next(b for b in text if b.text == seller["phone"])
    email = next(b for b in text if b.text == seller["email"])
    phone_label = next(b for b in text if b.text in ("Telefon", "Phone"))
    for key, value in zip(keys, values, strict=True):
        assert key.style["font_size"] == pytest.approx(8 * 96 / 72)
        assert value.style["font_size"] == pytest.approx(10 * 96 / 72)
        assert key.position_x + key.width == pytest.approx(phone_label.position_x + phone_label.width, abs=.1)
        assert value.position_x == pytest.approx(phone.position_x, abs=.1)
        assert key.position_y + key.baseline == pytest.approx(value.position_y + value.baseline, abs=.1)
    if layout == "row":
        title, = fields("no")
        assert title.position_y + title.baseline == pytest.approx(values[-1].position_y + values[-1].baseline, abs=.1)
    else:
        prefix, = fields("number-label")
        number = fields("number-value")
        assert prefix.position_x + prefix.width == pytest.approx(keys[0].position_x + keys[0].width, abs=.1)
        assert all(line.position_x == pytest.approx(values[0].position_x, abs=.1) for line in number)
        assert "".join(line.text for line in number) == inv["number"]
        assert number[-1].position_y + number[-1].height < values[0].position_y
    longest = email if contact == "long" else values[-1]
    if contact == "logo":
        logo = next(b for b in boxes if b.element_tag == "img")
        assert logo.border_box_x() == pytest.approx(phone.position_x, abs=.1)
        longest = logo
    assert 191 * 96 / 25.4 - 1 < longest.position_x + longest.width <= 192 * 96 / 25.4


@pytest.mark.parametrize("logo", [False, True])
@pytest.mark.parametrize("language", ["de", "en"])
def test_clear_sender_does_not_move_when_switching_invoice_details(logo, language):
    settings = design.BUNDLED["clear-v3"]
    seller, buyer, inv, items = spacing_invoice(settings)
    if not logo:
        seller.pop("logo")
    seller.update(name="Jonas Beispiel", email="hallo@example.org", web="www.example.org")
    inv.update(language=language, number="2026-001")
    positions = []
    for layout, align in [("row", "left"), ("right", "left"), ("left", "left"),
                          ("row", "right"), ("right", "right")]:
        inv["design"] = settings | {"details": layout, "details_align": align}
        doc = _render_pdf_document(render_invoice_preview(seller, buyer, inv, items)[0])
        boxes = list(doc.pages[0]._page_box.descendants())
        text = [b for b in boxes if getattr(b, "text", "").strip()]
        positions.append(next(b.position_x for b in text if b.text == seller["name"]))
        if logo:
            assert next(b.border_box_x() for b in boxes if b.element_tag == "img") == pytest.approx(positions[0], abs=.1)
        assert any(b.element.get("class") == "date-label" for b in text) == (layout in ("row", "right") and align == "left")
        title, = [b for b in text if b.element.get("class") in ("no", "number-value")]
        assert title.text.endswith(inv["number"])
    assert positions == pytest.approx([positions[0]] * len(positions), abs=.1)


@pytest.mark.parametrize("position", ["left", "center", "right"])
@pytest.mark.parametrize("language,doc_type", [("de", "384"), ("en", "381")])
def test_labelled_period_stays_inside_movable_details_block(position, language, doc_type):
    settings = design.BUNDLED["clear-v3"] | {"details": "right", "details_position": position}
    seller, buyer, inv, items = spacing_invoice(settings)
    seller.update(email="kontakt@internationales-designstudio.example.org")
    inv.update(service_start="2026-11-01", service_end="2026-11-30", doc_type=doc_type, language=language,
               number="2026-PROJECT-123456789012345678901234567890")
    doc = _render_pdf_document(render_invoice_preview(seller, buyer, inv, items)[0])
    boxes = list(doc.pages[0]._page_box.descendants())
    block = next(b for b in boxes if b.element is not None and b.element.get("class") == "invoice-details-block")
    text = [b for b in block.descendants() if getattr(b, "text", "").strip()]
    values = [b for b in text if b.element.get("class") in ("number-value", "date-value")]
    assert len(values) > 4
    assert "".join(b.text for b in values if b.element.get("class") == "number-value") == inv["number"]
    assert all(v.position_x == pytest.approx(values[0].position_x, abs=.1) for v in values)
    assert ("Leistungszeitraum" if language == "de" else "Service period") in [b.text for b in text]
    assert "01.11.2026 – 30.11.2026" in [b.text for b in text]
    for b in text:
        assert block.content_box_x() - .2 <= b.position_x
        assert b.position_x + b.width <= block.content_box_x() + block.width + .2


@pytest.mark.parametrize("start,end,expected", [
    ("2026-11-01", "2026-11-30", ("Leistungszeitraum", "01.11.2026 – 30.11.2026")),
    ("2026-11-01", "2026-11-01", ("Leistungsdatum", "01.11.2026")),
    (None, None, None),
])
def test_clear_supply_dates_respect_line_periods_and_missing_due_date(start, end, expected):
    seller, buyer, inv, items = spacing_invoice(design.BUNDLED["clear-v3"])
    inv.update(service_start=start, service_end=end, due_date=None)
    items[0].update(item_start="2026-11-01", item_end="2026-11-01")
    markup = render_invoice_preview(seller, buyer, inv, items)[0]
    rows = lhtml.fromstring(markup).xpath('//div[@class="date-row"]')
    assert [tuple(span.text for span in row) for row in rows] == [
        ("Datum", "04.12.2026"), *([expected] if expected else []),
    ]


def test_clear_prepayment_keeps_service_note():
    seller, buyer, inv, items = spacing_invoice(design.BUNDLED["clear-v3"])
    inv.update(doc_type="386")
    items[0].update(item_start="2026-11-01", item_end="2026-11-01")
    prepaid = render_invoice_preview(seller, buyer, inv, items)[0]
    assert "Leistung noch nicht erbracht" in prepaid
    assert "wie Rechnungsdatum" not in prepaid


@pytest.mark.parametrize('font', design.FONT_FAMILIES)
@pytest.mark.parametrize('density,footer', [('standard', 'columns'), ('compact', 'two_columns'), ('airy', 'compact')])
def test_invoice_keeps_four_sizes_and_complete_pages(font, density, footer):
    settings = design.DEFAULT | {'font': font, 'density': density, 'header': 'line',
                                 'footer_position': 'page', 'page_footer_style': footer}
    seller, buyer, inv, _ = spacing_invoice(settings)
    seller['address_line'] = 'An der Alten Musterwerkstatt 123–125, Hinterhaus, 3. Obergeschoss'
    items = [{'description': f'POSITION-{index:02} Gestaltung und Umsetzung', 'quantity': '2', 'unit': 'HUR', 'unit_price': '95'}
             for index in range(32)]
    html, _ = render_invoice_preview(seller, buyer, inv, items)
    document = _render_pdf_document(html)
    assert sizes(document) == {7, 8, 10, 14}
    assert len(document.pages) >= 2
    assert not (errors := inspect_document(document, 32)), errors
    boxes = list(document.pages[0]._page_box.descendants())
    header = next(b for b in boxes if b.element is not None and b.element.get('class') == 'compact-sender')
    assert header.element.get('data-inline') == 'false'
    assert header.style['font_size'] == pytest.approx(8 * 96 / 72)
    # Rendering does not change invoice/template data.
    assert inv['design'] == settings


@pytest.mark.parametrize('font', design.FONT_FAMILIES)
@pytest.mark.parametrize('header', design.CHOICES['header'])
def test_invoice_does_not_shrink_long_references_or_large_amounts(font, header):
    case = design.DEFAULT | {'font': font, 'header': header, 'density': 'airy', 'details': 'right',
                             'details_align': 'left', 'footer_position': 'page',
                             'language': 'en', 'account': 'intl', 'logo': 'tall'}
    data = invoice_data(case, count=8)
    document = _render_pdf_document(render_invoice_preview(*data)[0])
    assert sizes(document) <= {7, 8, 10, 14}
    assert not (errors := inspect_document(document, 8)), errors
    text = ''.join(''.join(page.extract_text().split()) for page in PdfReader(io.BytesIO(document.write_pdf())).pages)
    for value in (data[0]['name'], data[0]['email'], data[1]['reference'], data[2]['order_reference']):
        assert ''.join(value.split()) in text


@pytest.mark.parametrize("preset,details", [("compact-v2", "row"), ("clear-v3", "row"), ("clear-v3", "right")])
def test_standard_typography_matches_preview_pdf_and_export_without_rewriting_templates(client, preset, details):
    from helpers import export_invoice

    settings = design.BUNDLED[preset] | {'font': 'serif', 'details': details}
    assert save(client, settings=settings).status_code == 200
    path = m.SELLER_FILE.parent / design.FILE_NAME
    stored = path.read_bytes()
    seller = m.SELLER_FILE.read_bytes()
    state = client.get('/designs').json
    form = FORM | {'design': json.dumps(settings), 'design_scope': state['scope']}
    normal = client.post('/preview-html', data=FORM | {'design_revision': state['assigned_revision']})
    preview = client.post('/designs/preview', data=form)
    for markup in (normal.text, preview.text):
        assert sizes(_render_pdf_document(markup)) == {7, 8, 10, 14}
        assert 'data-typography-preview' not in markup
    response = client.post('/designs/preview', data=form | {'design_pages': '1'})
    assert response.status_code == 200
    tree = lhtml.fromstring(response.data)
    payload = json.loads(tree.xpath('//script[@id="designer-page-data"]/text()')[0])
    designer_pdf = PdfReader(io.BytesIO(base64.b64decode(payload['pdf'])))
    pdf = client.post('/designs/preview', data=form | {'design_pdf': '1'})
    assert pdf.status_code == 200
    expected_text = [p.extract_text() for p in designer_pdf.pages]
    assert [p.extract_text() for p in PdfReader(io.BytesIO(pdf.data)).pages] == expected_text
    assert path.read_bytes() == stored
    assert m.SELLER_FILE.read_bytes() == seller
    assert client.get('/designs').json == state
    assert not list(m.OUTPUT_DIR.iterdir())
    exported = export_invoice(client, data=FORM)
    assert exported.status_code == 200
    invoice_path = m.OUTPUT_DIR / 'Rechnung_DESIGN-1.pdf'
    assert [p.extract_text() for p in PdfReader(invoice_path).pages] == expected_text
    archived = json.loads(invoice_path.with_suffix('.json').read_text(encoding='utf-8'))
    assert archived['invoice']['design'] == settings
    assert path.read_bytes() == stored
