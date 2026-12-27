"""State recovery, committed exports and bounded archive work after the second review."""
import io
import json
from collections import Counter
from pathlib import Path

import pytest
from helpers import export_invoice, write_invoice_pdf
from lxml import html
from pypdf import PdfReader
from test_issuer_profiles import FORM, SELLER, YEAR
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation
from werkzeug.datastructures import MultiDict

import app as m
from invoice_validation import input_number


def test_renamed_customer_identity_survives_rejection_and_export(client, fast_generation):
    m.CUSTOMERS_FILE.write_text(json.dumps([{'name': 'Original customer', 'items': [{'description': 'Saved service'}]}]))
    fields = dict(FORM, buyer_name='Renamed customer', _customer_identity='Original customer', unit_price='100 EUR')
    rejected = export_invoice(client, data=fields)
    assert rejected.status_code == 422
    assert '"_customer_identity": ["Original customer"]' in rejected.get_data(as_text=True)
    assert export_invoice(client, data=dict(fields, unit_price='100')).status_code == 200
    customers = m.load_customers()
    assert len(customers) == 1 and customers[0]['name'] == 'Renamed customer'
    assert customers[0]['items'] == [{'description': 'Saved service'}]


@pytest.mark.parametrize('language', ['de', 'en'])
def test_customer_write_error_keeps_success_and_downloads(client, fast_generation, monkeypatch, language):
    original = m._write_json
    m.CUSTOMERS_FILE.write_text('[]')
    def fail_customer(path, data):
        if path == m.CUSTOMERS_FILE:
            raise PermissionError('simulated unavailable customer store')
        original(path, data)
    monkeypatch.setattr(m, '_write_json', fail_customer)
    for _ in range(2):  # Retrying the same invoice remains idempotent.
        response = export_invoice(client, data=FORM, query_string={'lang': language})
        assert response.status_code == 200
        page = html.fromstring(response.data)
        assert page.xpath('//a[contains(@href,"/download/")]')
        assert page.xpath('//p[@role="alert"]')
        assert 'simulated unavailable' not in response.get_data(as_text=True)
    assert len(list(m.OUTPUT_DIR.glob('*.pdf'))) == 1
    assert json.loads(m.SELLER_FILE.read_text())['last_invoice_number'] == FORM['number']
    assert m.CUSTOMERS_FILE.read_text() == '[]'


@pytest.mark.parametrize('value', ['1e100', '1e-1000000000', '1' * 129])
def test_unsupported_numbers_remain_editable_in_preview(client, value):
    assert input_number(value) is None
    response = client.post('/preview-html', data=dict(FORM, unit_price=value))
    assert response.status_code == 200 and b'Design' in response.data


def seed_archive(count, *, metadata_only=False):
    for i in range(count):
        document = m.OUTPUT_DIR / f'Rechnung_TEST-{i:04d}.pdf'
        document.with_suffix('.json').write_text(json.dumps({
            'seller': dict(SELLER, logo='data:image/png;base64,' + 'A' * 1000),
            'buyer': {'name': f'Client {i:04d}'}, 'items': [{'quantity': '1', 'unit_price': '100'}],
            'invoice': {'number': f'TEST-{i:04d}', 'issue_date': f'{YEAR}-01-01', 'profile': 'en16931'},
        }))
        if metadata_only:
            document.touch()
        else:
            write_invoice_pdf(document)


def test_editor_and_archive_reuse_only_unchanged_display_metadata(client, monkeypatch):
    seed_archive(5)
    reads = Counter()
    read = Path.read_text
    def counted(path, *args, **kwargs):
        if path.parent == m.OUTPUT_DIR and path.suffix == '.json':
            reads[path.name] += 1
        return read(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', counted)
    assert client.get('/').status_code == 200
    assert len(reads) == 5 and set(reads.values()) == {1}
    reads.clear()
    assert client.get('/settings/panel').status_code == 200
    assert not reads
    # The next request must see filesystem changes, including cloud sync.
    record = m.OUTPUT_DIR / 'Rechnung_TEST-0000.json'
    data = json.loads(record.read_text())
    data['invoice']['number'] = 'CHANGED'
    record.write_text(json.dumps(data))
    reads.clear()
    assert b'CHANGED' in client.get('/').data
    assert reads == {record.name: 1}
    # Replacements may have exactly the same length and modification time.
    import os
    old = record.stat()
    other = record.with_suffix('.tmp')
    data['invoice']['number'] = 'REVISED'
    other.write_text(json.dumps(data))
    os.utime(other, ns=(old.st_atime_ns, old.st_mtime_ns))
    other.replace(record)
    assert b'REVISED' in client.get('/').data
    assert reads == {record.name: 2}
    with m.app.test_request_context('/'):
        assert 'logo' not in m.archive_records()[0][1]['seller']


@pytest.mark.parametrize('endpoint', ['/settings/panel', '/validate'])
def test_archive_pagination_retains_filter_actions_and_all_selection_candidates(client, monkeypatch, endpoint):
    monkeypatch.setattr(m, 'drafthorse_version_info', lambda: {})
    seed_archive(205)
    pages = []
    for index, count in [(1, 100), (2, 100), (3, 5), (999, 5)]:
        response = client.get(endpoint, query_string={'page': index, 'year': 'all', 'sort': 'number'})
        page = html.fromstring(response.data)
        numbers = page.xpath('//span[@class="arch-id"]/text()')
        assert len(numbers) == count
        pages.append(numbers)
        candidates = json.loads(page.xpath('//script[@data-archive-candidates]/text()')[0])
        assert len(candidates) == 205
        assert all('year=all' in url and 'sort=number' in url for url in page.xpath('//a[@data-archive-page]/@href'))
        assert all(f'page={min(index, 3)}' in url for url in page.xpath('//form[@class="check-file-form"]/@action'))
    assert len(set(pages[0] + pages[1] + pages[2])) == 205
    assert pages[2] == pages[3]


def test_single_page_pdf_uses_one_layout_pass(client, monkeypatch):
    import weasyprint
    original = weasyprint.HTML.render
    calls = []
    def rendering(self, *args, **kwargs):
        calls.append(1)
        return original(self, *args, **kwargs)
    monkeypatch.setattr(weasyprint.HTML, 'render', rendering)
    with m.app.test_request_context('/'):
        _, markup, _ = m._assemble(MultiDict(FORM))
        pdf = m.render_html_pdf(markup)
    reader = PdfReader(io.BytesIO(pdf))
    assert len(calls) == 1 and len(reader.pages) == 1
    text = reader.pages[0].extract_text()
    assert FORM['number'] in text and 'Design' in text and 'Page 1 of 1' not in text
