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


def test_standard_typography_matches_preview_pdf_and_export_without_rewriting_templates(client):
    from helpers import export_invoice

    settings = design.BUNDLED['compact-v1'] | {'font': 'serif'}
    assert save(client, settings=settings).status_code == 200
    path = m.SELLER_FILE.parent / design.FILE_NAME
    stored = path.read_bytes()
    seller = m.SELLER_FILE.read_bytes()
    state = client.get('/designs').json
    form = FORM | {'design': json.dumps(settings), 'design_scope': state['scope']}
    normal = client.post('/preview-html', data=FORM)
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
