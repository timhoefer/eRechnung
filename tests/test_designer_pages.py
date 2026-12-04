"""The interactive preview displays the actual PDF, with per-page hit areas."""
import base64
import io
import json

import pytest
from lxml import html as lhtml
from pypdf import PdfReader
from test_designer_layout_matrix import CASES, invoice_data
from test_invoice_design import FORM
from test_invoice_design import client as client

import designer_preview
import invoice_design
from invoice_core import render_invoice_preview


@pytest.mark.parametrize('footer', ['flow', 'page'])
@pytest.mark.parametrize('font', ['sans', 'serif', 'mono'])
def test_preview_pages_match_pdf_and_repeat_table_and_footer(footer, font):
    case = CASES[0] | {'font': font, 'footer_position': footer, 'logo': 'none'}
    html, _ = render_invoice_preview(*invoice_data(case, count=32))
    result = designer_preview.paginated_preview(html)
    pdf = PdfReader(io.BytesIO(base64.b64decode(result['pdf'])))
    assert len(result['pages']) == len(pdf.pages) >= 2
    all_text = ''.join(page['text'] for page in result['pages'])
    for index in range(32):
        assert all_text.count(f'POSITION-{index:02}') == 1
    for index, page in enumerate(result['pages']):
        modules = {r['module'] for r in page['regions']}
        if 'POSITION-' in page['text']:
            assert 'table' in modules
            assert 'Beschreibung' in page['text'] or 'Description' in page['text']
        if footer == 'page':
            assert 'page_footer' in modules
        if index:
            assert 'header' not in modules
        for region in page['regions']:
            assert 0 <= region['x'] < region['x'] + region['width'] <= page['width']
            assert 0 <= region['y'] < region['y'] + region['height'] <= page['height']
        assert float(pdf.pages[index].mediabox.width) == pytest.approx(page['width'] * .75, abs=.01)
        assert float(pdf.pages[index].mediabox.height) == pytest.approx(page['height'] * .75, abs=.01)
    assert {'total', 'footer'} <= {r['module'] for r in result['pages'][-1]['regions']}


def test_paginated_route_is_local_read_only_and_escapes_invoice_text(client):
    scope = client.get('/designs').json['scope']
    payload = FORM | {'design_scope': scope, 'design': json.dumps(invoice_design.DEFAULT | {'closing_note': '</script><script>alert(1)</script>'}),
                      'design_pages': '1', 'design_sample': 'long'}
    response = client.post('/designs/preview', data=payload)
    assert response.status_code == 200
    assert response.headers['Cache-Control'] == 'no-store'
    tree = lhtml.fromstring(response.data)
    pages = tree.xpath('//section[@class="designer-page"]')
    assert len(pages) >= 2
    pdf_data = json.loads(tree.get_element_by_id('designer-page-data').text)['pdf']
    assert len(PdfReader(io.BytesIO(base64.b64decode(pdf_data))).pages) == len(pages)
    assert not tree.xpath('//script[not(@src) and not(@type="application/json")]')
    assert tree.xpath('//script[@src]/@src') == ['/static/designer_pages.js']
    assert client.get('/designs').json['assigned'] == 'standard'
    import app
    assert not (app.SELLER_FILE.parent / invoice_design.FILE_NAME).exists()
    assert not list(app.OUTPUT_DIR.iterdir())
    assert client.post('/designs/preview', data=payload | {'design_scope':'wrong'}).status_code == 409
