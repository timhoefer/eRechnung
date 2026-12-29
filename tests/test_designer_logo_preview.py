"""The split letterhead can demonstrate a logo without saving one."""
import json

from helpers import export_invoice
from lxml import html
from test_designer_revisions import preview_form
from test_invoice_design import save
from test_issuer_profiles import FORM
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app as m
import invoice_design as design


def test_split_placeholder_is_automatic_and_stays_in_designer(client, fast_generation):
    settings = design.DEFAULT | {'header': 'split'}
    state = save(client, settings=settings).json
    before = m.SELLER_FILE.read_bytes()
    fields = FORM | {'design_scope': state['scope'], 'design': json.dumps(settings), 'design_sample': 'short'}
    for choice, expected in [('issuer', 'wide'), ('none', None), ('tall', 'tall')]:
        response = client.post('/designs/preview', data=fields | {'design_logo': choice})
        assert response.status_code == 200
        logos = html.fromstring(response.data).xpath('//div[@class="brand-mark"]/img/@src')
        assert logos == ([design.preview_logo(expected)] if expected else [])
    assert m.SELLER_FILE.read_bytes() == before
    preview = client.post('/preview-html', data=fields | {'design_revision': state['assigned_revision']})
    assert preview.status_code == 200 and 'data-design-header="split"' in preview.text
    assert not html.fromstring(preview.data).xpath('//div[@class="brand-mark"]')
    assert export_invoice(client, data=fields).status_code == 200
    archived = json.loads((m.OUTPUT_DIR / f"Invoice_{FORM['number']}.json").read_bytes())
    assert not archived['seller'].get('logo')
    assert archived['invoice']['design'] == settings


def test_split_placeholder_respects_archived_logo(client, fast_generation):
    fields = preview_form(client) | {'design': json.dumps({'header': 'split'})}
    m._write_json(m.SELLER_FILE, m.load_seller() | {'logo': ''})
    for sample, shape in [('current', 'square'), ('short', 'wide')]:
        response = client.post('/designs/preview', data=fields | {'design_sample': sample})
        assert response.status_code == 200
        assert html.fromstring(response.data).xpath('//div[@class="brand-mark"]/img/@src') == [design.preview_logo(shape)]
