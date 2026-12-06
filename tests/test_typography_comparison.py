"""A preview-only A/B comparison with fixed sizes, never an invoice setting."""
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


@pytest.mark.parametrize('font', design.CHOICES['font'])
@pytest.mark.parametrize('density,footer', [('standard', 'columns'), ('compact', 'two_columns'), ('airy', 'compact')])
def test_comparison_keeps_four_sizes_and_complete_pages(font, density, footer):
    settings = design.DEFAULT | {'font': font, 'density': density, 'header': 'line',
                                 'footer_position': 'page', 'page_footer_style': footer}
    seller, buyer, inv, _ = spacing_invoice(settings)
    seller['address_line'] = 'An der Alten Musterwerkstatt 123–125, Hinterhaus, 3. Obergeschoss'
    items = [{'description': f'POSITION-{index:02} Gestaltung und Umsetzung', 'quantity': '2', 'unit': 'HUR', 'unit_price': '95'}
             for index in range(32)]
    html, _ = render_invoice_preview(seller, buyer, inv, items, uniform_typography=True)
    document = _render_pdf_document(html)
    assert sizes(document) == {7, 8, 10, 14}
    assert len(document.pages) >= 2
    assert not (errors := inspect_document(document, 32)), errors
    boxes = list(document.pages[0]._page_box.descendants())
    header = next(b for b in boxes if b.element is not None and b.element.get('class') == 'compact-sender')
    assert header.element.get('data-inline') == 'false'
    assert header.style['font_size'] == pytest.approx(8 * 96 / 72)
    # Preview rendering does not add the comparison to invoice/template data.
    assert inv['design'] == settings


@pytest.mark.parametrize('font', design.CHOICES['font'])
@pytest.mark.parametrize('header', design.CHOICES['header'])
def test_comparison_does_not_shrink_long_references_or_large_amounts(font, header):
    case = design.DEFAULT | {'font': font, 'header': header, 'density': 'airy', 'details': 'right',
                             'details_align': 'left', 'footer_position': 'page',
                             'language': 'en', 'account': 'intl', 'logo': 'tall'}
    data = invoice_data(case, count=8)
    document = _render_pdf_document(render_invoice_preview(*data, uniform_typography=True)[0])
    assert sizes(document) <= {7, 8, 10, 14}
    assert not (errors := inspect_document(document, 8)), errors
    text = ''.join(''.join(page.extract_text().split()) for page in PdfReader(io.BytesIO(document.write_pdf())).pages)
    for value in (data[0]['name'], data[0]['email'], data[1]['reference'], data[2]['order_reference']):
        assert ''.join(value.split()) in text


def test_comparison_is_read_only_and_pdf_matches_the_selected_side(client):
    settings = design.BUNDLED['compact-v1'] | {'font': 'geist_mono'}
    assert save(client, settings=settings).status_code == 200
    path = m.SELLER_FILE.parent / design.FILE_NAME
    stored = path.read_bytes()
    seller = m.SELLER_FILE.read_bytes()
    state = client.get('/designs').json
    form = FORM | {'design': json.dumps(settings), 'design_scope': state['scope'],
                   'design_sample': 'long', 'design_sample_extra': '1'}
    original = client.post('/designs/preview', data=form).text
    assert 9 in sizes(_render_pdf_document(original))
    for side in ('after', 'before'):
        fields = form | {'design_typography_preview': side}
        markup = client.post('/designs/preview', data=fields).text
        if side == 'before':
            assert markup == original
        else:
            assert sizes(_render_pdf_document(markup)) == {7, 8, 10, 14}
        response = client.post('/designs/preview', data=fields | {'design_pages': '1'})
        assert response.status_code == 200
        tree = lhtml.fromstring(response.data)
        assert tree.xpath('//body/@data-typography-preview') == [side]
        payload = json.loads(tree.xpath('//script[@id="designer-page-data"]/text()')[0])
        pdf = PdfReader(io.BytesIO(base64.b64decode(payload['pdf'])))
        standalone = client.post('/designs/preview', data=fields | {'design_pdf': '1'})
        assert standalone.status_code == 200
        assert [p.extract_text() for p in pdf.pages] == [p.extract_text() for p in PdfReader(io.BytesIO(standalone.data)).pages]
    assert path.read_bytes() == stored
    assert m.SELLER_FILE.read_bytes() == seller
    assert client.get('/designs').json == state
    assert not list(m.OUTPUT_DIR.iterdir())
    # The experiment cannot leak into ordinary previews or saved templates.
    normal = client.post('/preview-html', data=FORM | {'design_typography_preview': 'after'})
    assert 'data-typography-preview="before"' in normal.text
    assert save(client, settings=settings | {'uniform_typography': True}).status_code == 400
    assert client.post('/designs/preview', data=form | {'design_typography_preview': 'invalid'}).status_code == 400
