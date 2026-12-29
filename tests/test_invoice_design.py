"""Design editing, issuer isolation, conflict handling and actual PDF/XML exports."""
import base64
import io
import json
from itertools import product
from pathlib import Path

import pytest
from helpers import export_invoice
from PIL import Image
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
    (other / "output").mkdir(parents=True)
    m._write_json(other / "seller.json", SELLER | {"name": "Other GmbH"})
    return m.app.test_client()


def save(client, *, issuer="default", action="create", **fields):
    state = client.get("/designs", query_string={"issuer": issuer}).json
    payload = {"action": action, "name": "Editorial", "settings": design.DEFAULT | {"font": "serif", "accent": "#315c85", "table": "band"}, "revision": state["revision"], "scope": state["scope"]} | fields
    return client.post("/designs/save", query_string={"issuer": issuer}, json=payload)


def editor_preview(client, fields, *, issuer="default"):
    query = {"issuer": issuer}
    revision = client.get("/designs", query_string=query).json["assigned_revision"]
    response = client.post("/preview-html", query_string=query, data=fields | {"design_revision": revision})
    assert response.status_code == 200
    return response


@pytest.mark.parametrize("value", [None, [], {"font": "url(https://example.com)"}, {"accent": "red;display:none"}, {"accent": "#fff"}, {"css": "body{display:none}"}, {"table": None}, {"details_line": True}, {"details_line_width": "200"}, {"details_line_weight": "1px;display:none"}, {"return_address": "invalid"}, {"page_footer_align": "justify"}])
def test_rejects_arbitrary_style_input(value):
    with pytest.raises(design.DesignError):
        design.validate_settings(value)


@pytest.mark.parametrize("settings", [
    {"footer_version": "3"}, {"footer_version": "1", "page_footer_style": "four_columns"},
    {"page_footer_bank_labels": True},
])
def test_rejects_unknown_footer_options(settings):
    with pytest.raises(design.DesignError):
        design.validate_settings(settings)


@pytest.mark.parametrize('previous,successor', design.UPGRADED_PRESETS.items())
def test_previous_preset_is_only_offered_to_its_issuer(client, previous, successor):
    path = m.SELLER_FILE.parent / design.FILE_NAME
    m._write_json(path, {'version': 1, 'assignments': {'default': previous}, 'templates': {}})
    before = path.read_bytes()
    state = client.get('/designs').json
    templates = {t['id']: t for t in state['templates']}
    assert state['assigned'] == previous
    assert set(templates) == set(design.BUNDLED) | {previous, successor}
    assert templates[previous]['successor'] == successor
    assert templates[previous]['settings']['footer_version'] == '1'
    assert templates[successor]['settings'] == templates[previous]['settings'] | {'footer_version': '2'}
    assert 'successor' not in templates[successor]
    other = client.get('/designs', query_string={'issuer': OTHER}).json
    assert {t['id'] for t in other['templates']} == set(design.BUNDLED)
    assert path.read_bytes() == before


def test_klar_date_labels_require_explicit_selection_for_existing_issuers(client):
    identity = 'c' * 32
    settings = dict(design.LEGACY_BUNDLED['clear-v2'])
    del settings['date_labels']
    path = m.SELLER_FILE.parent / design.FILE_NAME
    m._write_json(path, {'version': 1, 'assignments': {'default': 'clear-v2', OTHER: identity},
                         'templates': {identity: {'name': 'Studio', 'settings': settings}}})
    before = path.read_bytes()
    state = client.get('/designs').json
    templates = {t['id']: t for t in state['templates']}
    assert state['assigned'] == 'clear-v2'
    assert set(templates) == set(design.BUNDLED) | {'clear-v2', identity}
    assert templates['clear-v2']['name'].endswith(' · 1.6.0')
    assert 'successor' not in templates['clear-v2']
    assert templates['clear-v2']['settings'] == templates[identity]['settings'] == settings | {'date_labels': 'off'}
    assert templates['clear-v3']['settings'] == settings | {'date_labels': 'on'}
    assert [t['id'] for t in templates.values() if t['settings']['date_labels'] == 'on'] == ['clear-v3']
    assert path.read_bytes() == before
    updated = save(client, action='assign', id='clear-v3').json
    assert updated['assigned'] == 'clear-v3'
    assert {t['id'] for t in updated['templates']} == set(design.BUNDLED) | {identity}
    saved = design.read(path.parent)
    assert saved['templates'][identity]['settings'] == settings
    assert design.assigned_settings(saved, OTHER)['date_labels'] == 'off'
    assert design.assigned_settings(saved, 'default')['date_labels'] == 'on'


def test_old_shared_footer_is_preserved_when_upgrading_a_copy(client):
    identity = 'c' * 32
    settings = design.DEFAULT | {'footer_position': 'page', 'page_footer_style': 'two_columns'}
    for key in ('footer_version', 'page_footer_bank_align', 'page_footer_bank_labels'):
        settings.pop(key)
    template = {'name': 'Studio', 'settings': settings}
    path = m.SELLER_FILE.parent / design.FILE_NAME
    m._write_json(path, {'version': 1, 'assignments': {'default': identity, OTHER: identity},
                         'templates': {identity: template}})
    before = path.read_bytes()
    state = client.get('/designs').json
    restored = next(t['settings'] for t in state['templates'] if t['id'] == identity)
    assert restored == design.DEFAULT | settings | {'footer_version': '1'}
    updated = restored | {'footer_version': '2', 'page_footer_bank_align': 'left', 'page_footer_bank_labels': 'on'}
    assert save(client, action='update', id=identity, settings=updated).status_code == 400
    assert path.read_bytes() == before
    copy = save(client, name='Studio neu', settings=updated).json['assigned']
    saved = design.read(path.parent)
    assert saved['templates'][identity] == template
    assert saved['assignments'] == {'default': copy, OTHER: identity}
    assert design.assigned_settings(saved, OTHER) == restored
    assert design.assigned_settings(saved, 'default') == updated


def test_legacy_striped_table_keeps_its_appearance_without_rewriting_storage(client):
    identity = 'c' * 32
    settings = design.DEFAULT | {'table': 'zebra', 'accent': '#315c85'}
    settings.pop('table_stripes')
    path = m.SELLER_FILE.parent / design.FILE_NAME
    m._write_json(path, {'version': 1, 'templates': {
        identity: {'name': 'Legacy stripes', 'settings': settings}},
        'assignments': {'default': identity}})
    before = path.read_bytes()
    state = client.get('/designs').json
    restored = next(t['settings'] for t in state['templates'] if t['id'] == identity)
    assert restored == design.DEFAULT | {'table': 'plain', 'table_stripes': 'on', 'accent': '#315c85'}
    inv = {'number': 'STRIPES-1', 'issue_date': '2026-12-07', 'language': 'en',
           'currency': 'EUR', 'tax_treatment': 'de_19'}
    items = [{'description': 'Design', 'quantity': '1', 'unit': 'HUR', 'unit_price': '100'}] * 3
    old_html, _ = render_invoice_preview(SELLER, BUYER, inv | {'design': settings}, items)
    new_html, _ = render_invoice_preview(SELLER, BUYER, inv | {'design': restored}, items)
    assert old_html == new_html
    assert path.read_bytes() == before
    assert save(client, action='update', id=identity, settings=restored).status_code == 200
    assert json.loads(path.read_text(encoding='utf-8'))['templates'][identity]['settings'] == restored


@pytest.mark.parametrize('block', design.LINE_BLOCKS)
@pytest.mark.parametrize('key,value', [('style', 'url(https://example.com)'), ('style', 'double'), ('weight', '8'), ('gap', '100')])
def test_rejects_unoffered_line_appearances(block, key, value):
    with pytest.raises(design.DesignError):
        design.validate_settings({f'{block}_line_{key}': value})


@pytest.mark.parametrize("previous", ["hidden", "shown"])
def test_retired_return_address_remains_readable_without_rewriting_templates(client, previous):
    identity = "c" * 32
    path = m.SELLER_FILE.parent / design.FILE_NAME
    settings = design.DEFAULT | {"header": "line", "return_address": previous}
    m._write_json(path, {"version": 1, "templates": {identity: {"name": "Legacy", "settings": settings}},
                        "assignments": {"default": identity}})
    before = path.read_bytes()
    response = client.get("/designs")
    assert response.status_code == 200 and response.json["assigned"] == identity
    template = next(t for t in response.json["templates"] if t["id"] == identity)
    assert template["settings"] == design.DEFAULT | {"header": "line"}
    preview = editor_preview(client, FORM)
    assert preview.status_code == 200
    assert b'class="return-address"' not in preview.data
    assert path.read_bytes() == before
    assert save(client, action="update", id=identity, settings=template["settings"]).status_code == 200
    assert "return_address" not in json.loads(path.read_text(encoding="utf-8"))["templates"][identity]["settings"]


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
    assert len(client.get("/designs").json["templates"]) == len(design.BUNDLED) + 2


@pytest.mark.parametrize('identity', design.BUNDLED)
def test_bundled_templates_assign_without_mutation_and_copy_independently(client, identity):
    settings = dict(design.BUNDLED[identity])
    assert design.validate_settings(settings) == settings
    offered = next(t for t in client.get('/designs').json['templates'] if t['id'] == identity)
    assert offered['bundled'] and offered['description']
    assert save(client, action='assign', id=identity).status_code == 200
    state = design.read(m.SELLER_FILE.parent)
    assert state['templates'] == {}
    assert design.assigned_settings(state, 'default') == settings
    assert design.assigned_settings(state, OTHER) == design.DEFAULT
    before = (m.SELLER_FILE.parent / design.FILE_NAME).read_bytes()
    assert save(client, action='update', id=identity).status_code == 400
    assert (m.SELLER_FILE.parent / design.FILE_NAME).read_bytes() == before
    changed = settings | {'signoff': 'Kind regards from our studio'}
    result = save(client, id=identity, settings=changed)
    assert result.status_code == 200 and result.json['assigned'] not in design.BUNDLED
    assert design.BUNDLED[identity] == settings
    assert design.assigned_settings(design.read(m.SELLER_FILE.parent), 'default') == changed
    html = editor_preview(client, FORM).get_data(as_text=True)
    assert 'Kind regards from our studio' in html


def test_stale_editor_and_moved_data_folder_cannot_overwrite(client):
    stale = client.get("/designs").json
    assert save(client).status_code == 200
    before = (m.SELLER_FILE.parent / design.FILE_NAME).read_bytes()
    assert save(client, revision=stale["revision"]).status_code == 409
    assert save(client, scope="wrong-data-folder").status_code == 409
    assert (m.SELLER_FILE.parent / design.FILE_NAME).read_bytes() == before


@pytest.mark.parametrize('assigned', [False, True])
def test_delete_custom_template_removes_only_its_assignments(client, assigned):
    identity = save(client).json['assigned']
    if assigned:
        assert save(client, issuer=OTHER, action='assign', id=identity).status_code == 200
    kept = save(client, name='Keep me').json['assigned']
    before = design.read(m.SELLER_FILE.parent)
    result = save(client, action='delete', id=identity, confirm_delete=True)
    assert result.status_code == 200
    assert result.json['assigned'] == kept
    after = design.read(m.SELLER_FILE.parent)
    assert after['templates'] == {kept: before['templates'][kept]}
    assert after['assignments'] == {'default': kept}
    assert design.assigned_settings(after, OTHER) == design.DEFAULT
    assert all(t['id'] != identity for t in result.json['templates'])
    # Deleting the active issuer's assigned template also restores the original.
    result = save(client, action='delete', id=kept, confirm_delete=True)
    assert result.status_code == 200 and result.json['assigned'] == 'standard'
    assert design.read(m.SELLER_FILE.parent) == {'version': 1, 'templates': {}, 'assignments': {}}


@pytest.mark.parametrize('identity', [*design.BUNDLED, 'f' * 32, None, [], {}])
def test_delete_rejects_bundled_missing_and_malformed_templates(client, identity):
    assert save(client).status_code == 200
    path = m.SELLER_FILE.parent / design.FILE_NAME
    before = path.read_bytes()
    assert save(client, action='delete', id=identity, confirm_delete=True).status_code == 400
    assert path.read_bytes() == before


@pytest.mark.parametrize('confirmation', [None, False, 'true', 1])
def test_delete_requires_explicit_confirmation(client, confirmation):
    identity = save(client).json['assigned']
    path = m.SELLER_FILE.parent / design.FILE_NAME
    before = path.read_bytes()
    assert save(client, action='delete', id=identity, confirm_delete=confirmation).status_code == 400
    assert path.read_bytes() == before


def test_delete_rechecks_revision_and_data_folder_and_preserves_store_on_write_failure(client, monkeypatch):
    created = save(client).json
    identity = created['assigned']
    assert save(client, issuer=OTHER, action='assign', id=identity).status_code == 200
    path = m.SELLER_FILE.parent / design.FILE_NAME
    before = path.read_bytes()
    assert save(client, action='delete', id=identity, confirm_delete=True, revision=created['revision']).status_code == 409
    assert save(client, action='delete', id=identity, confirm_delete=True, scope='old-folder').status_code == 409
    assert path.read_bytes() == before

    def fail_write(*args):
        raise OSError('disk full')

    monkeypatch.setattr(m, '_write_json', fail_write)
    result = save(client, action='delete', id=identity, confirm_delete=True)
    assert result.status_code == 500
    assert 'gelöscht' in result.json['error']
    assert path.read_bytes() == before


def test_original_cannot_be_overwritten_and_restores_initial_rendering(client):
    original_html = editor_preview(client, FORM).data
    created = save(client, settings=design.DEFAULT | {"recipient_align": "bottom", "table": "band"}).json
    identity = created["assigned"]
    assert save(client, issuer=OTHER, action="assign", id=identity).status_code == 200
    path = m.SELLER_FILE.parent / design.FILE_NAME
    saved_bytes = path.read_bytes()
    assert save(client, action="update", id="standard").status_code == 400
    assert path.read_bytes() == saved_bytes
    assert editor_preview(client, FORM).data != original_html
    restored = save(client, action="assign", id="standard").json
    assert restored["assigned"] == "standard"
    assert restored["templates"][0]["settings"] == design.DEFAULT
    assert editor_preview(client, FORM).data == original_html
    # Switching back only removes this issuer's assignment, never a saved template.
    before, after = json.loads(saved_bytes), json.loads(path.read_bytes())
    assert before["templates"] == after["templates"]
    assert after["assignments"] == {OTHER: identity}
    assert save(client, action="assign", id=identity).status_code == 200
    assert editor_preview(client, FORM).data != original_html


def test_older_templates_keep_their_line_and_get_top_alignment_without_rewriting_storage(client):
    state = {"version": 1, "templates": {OTHER: {"name": "Older design", "settings": {"font": "serif"}}}, "assignments": {"default": OTHER}}
    path = m.SELLER_FILE.parent / design.FILE_NAME
    path.write_text(json.dumps(state))
    before = path.read_bytes()
    response = client.get("/designs").json
    template = next(t for t in response["templates"] if t["id"] == OTHER)
    assert template["settings"] == design.DEFAULT | {"font": "serif", "details_line": "top"}
    assert response["revision"] == design.revision(state)
    assert path.read_bytes() == before
    assert save(client, action="update", id=OTHER, settings=template["settings"] | {"recipient_align": "bottom"}).status_code == 200


def test_original_and_legacy_default_settings_keep_the_line_hidden():
    legacy_default = {key: value for key, value in design.DEFAULT.items() if not key.startswith('details_line')}
    assert design.validate_settings(legacy_default) == design.DEFAULT
    assert design.render_style()['details_line'] == 'none'
    assert not design.render_style()['enabled']
    # New decoration alone must not trigger the legacy separator migration.
    assert design.validate_settings({'header_line_style': 'dashed', 'page_footer_line_weight': '2'})['details_line'] == 'none'
    assert design.validate_settings({'page_footer_align': 'right'})['details_line'] == 'none'
    assert design.validate_settings({'page_footer_bank_align': 'left'})['details_line'] == 'none'
    assert design.validate_settings({'footer_version': '1', 'page_footer_bank_labels': 'off'})['details_line'] == 'none'
    assert design.validate_settings({'date_labels': 'on'})['details_line'] == 'none'
    with pytest.raises(design.DesignError):
        design.validate_settings({'date_labels': True})
    previous_bank = {key: value for key, value in design.ALL_PRESETS['clear-v2'].items() if key != 'page_footer_bank_align'}
    previous_bank['page_footer_style'] = 'two_columns'
    assert design.validate_settings(previous_bank) == previous_bank | {'page_footer_bank_align': 'right'}
    with pytest.raises(design.DesignError):
        design.validate_settings({'page_footer_bank_align': 'center'})
    assert design.validate_settings({'page_footer_vertical_align': 'bottom'})['details_line'] == 'none'
    previous_columns = {key: value for key, value in design.DEFAULT.items() if key != 'page_footer_vertical_align'}
    previous_columns.update(footer_position='page', page_footer_style='two_columns')
    assert design.validate_settings(previous_columns) == previous_columns | {'page_footer_vertical_align': 'top'}
    assert design.validate_settings({'details_line_gap': 'far', 'recipient_position': 'right'})['details_line'] == 'none'
    assert design.validate_settings({'details': 'right', 'details_line': 'top'})['details_line_align'] == 'right'
    previous_footer = {key: value for key, value in design.DEFAULT.items() if key != 'page_footer_align'}
    previous_footer.update(footer_position='page', page_footer_style='compact')
    assert design.validate_settings(previous_footer) == previous_footer | {'page_footer_align': 'center'}
    previous = {key: value for key, value in design.DEFAULT.items() if key not in design.LINE_APPEARANCE}
    assert design.validate_settings(previous) == design.DEFAULT


@pytest.mark.parametrize('layout', ['left', 'right', 'row'])
@pytest.mark.parametrize('alignment', ['left', 'center', 'right'])
@pytest.mark.parametrize('position,width,weight', [('none', '50', '2'), ('top', '100', '1'), ('bottom', '25', '0.5'), ('both', '50', '2')])
def test_details_line_pdf_geometry_is_independent_of_alignment(layout, alignment, position, width, weight):
    settings = design.DEFAULT | {'details': layout, 'details_line': position, 'details_line_width': width, 'details_line_weight': weight,
                                 'details_line_align': alignment}
    inv = {'number': 'LINE-1', 'issue_date': '2026-12-04', 'language': 'de', 'tax_treatment': 'de_19', 'design': settings}
    html, _ = render_invoice_preview(SELLER, BUYER, inv, [])
    document = HTML(string=html, base_url=str(Path(m.__file__).parent)).render()
    boxes = list(document.pages[0]._page_box.descendants())
    details = next(box for box in boxes if box.element is not None and box.element.get('class') == 'invoice-line')
    lines = [box for box in boxes if box.element_tag in ('div::before', 'div::after') and box.element.get('class') == 'invoice-line']
    assert len(lines) == {'none': 0, 'top': 1, 'bottom': 1, 'both': 2}[position]
    for line in lines:
        assert line.border_top_width == float(weight)
        assert line.width == pytest.approx(details.width * int(width) / 100, abs=.1)
        expected = details.position_x + (details.width - line.width) * {'left': 0, 'center': .5, 'right': 1}[alignment]
        assert line.position_x == pytest.approx(expected, abs=.1)
        content = [box for box in details.descendants() if getattr(box, 'text', '')]
        if line.element_tag.endswith('::before'):
            assert position in ('top', 'both')
            assert line.position_y + line.border_top_width < min(box.position_y for box in content)
        else:
            assert position in ('bottom', 'both')
            assert line.position_y > max(box.position_y + box.height for box in content)


@pytest.mark.parametrize('old,header,other', [('shown', 'bottom', 'top'), ('hidden', 'none', 'none')])
def test_older_line_switches_keep_positions_without_rewriting_storage(client, old, header, other):
    settings = design.DEFAULT | {'font': 'mono', 'header_line': old, 'details_line': old, 'page_footer_line': old}
    state = {'version': 1, 'templates': {OTHER: {'name': 'Legacy', 'settings': settings}}, 'assignments': {'default': OTHER}}
    path = m.SELLER_FILE.parent / design.FILE_NAME
    path.write_text(json.dumps(state))
    before = path.read_bytes()
    response = client.get('/designs').json
    template = next(t for t in response['templates'] if t['id'] == OTHER)
    expected = settings | {'header_line': header, 'details_line': other, 'page_footer_line': other}
    assert template['settings'] == expected
    assert path.read_bytes() == before
    inv = {'number': 'OLD-1', 'issue_date': '2026-12-04', 'language': 'de', 'tax_treatment': 'de_19'}
    assert render_invoice_preview(SELLER, BUYER, inv | {'design': settings}, [])[0] == render_invoice_preview(SELLER, BUYER, inv | {'design': expected}, [])[0]


@pytest.mark.parametrize('position', ['none', 'top', 'bottom', 'both'])
@pytest.mark.parametrize('layout', ['right', 'center', 'line'])
def test_header_lines_frame_the_complete_header(position, layout):
    from test_designer_layout_matrix import spacing_invoice

    from zugferd import _render_pdf_document

    settings = design.DEFAULT | {'header': layout, 'header_line': position}
    html, _ = render_invoice_preview(*spacing_invoice(settings))
    doc = _render_pdf_document(html)
    header = next(box for box in doc.pages[0]._page_box.descendants() if box.element is not None and box.element.get('data-design-module') == 'header')
    assert header.border_top_width == (1 if position in ('top', 'both') else 0)
    assert header.border_bottom_width == (1 if position in ('bottom', 'both') else 0)
    assert header.border_box_x() == pytest.approx(18 * 96 / 25.4, abs=.01)
    assert header.border_width() == pytest.approx(174 * 96 / 25.4, abs=.01)
    details = next(box for box in doc.pages[0]._page_box.descendants() if box.element is not None and box.element.get('data-design-module') == 'details')
    assert details.border_box_y() - header.border_box_y() - header.border_height() == pytest.approx(10 * 96 / 25.4, abs=.01)


@pytest.mark.parametrize('position', ['none', 'top', 'bottom', 'both'])
@pytest.mark.parametrize('style', design.CHOICES['page_footer_style'])
def test_page_footer_lines_repeat_with_space_for_content_and_counter(position, style):
    from test_designer_layout_matrix import spacing_invoice

    from zugferd import _render_pdf_document

    settings = design.DEFAULT | {'footer_position': 'page', 'page_footer_style': style, 'page_footer_line': position}
    seller, buyer, inv, items = spacing_invoice(settings)
    for count in (1, 32):
        html, _ = render_invoice_preview(seller, buyer, inv, items * count)
        doc = _render_pdf_document(html)
        assert (len(doc.pages) == 1) == (count == 1)
        for page in doc.pages:
            footer = next(box for box in page._page_box.descendants() if box.element is not None and box.element.get('id') == 'invoice-page-footer')
            assert footer.border_top_width == (1 if position in ('top', 'both') else 0)
            assert footer.border_bottom_width == (1 if position in ('bottom', 'both') else 0)
            assert footer.border_box_y() + footer.border_height() <= page.height - 12 * 96 / 25.4 + .1
            for box in footer.descendants():
                if getattr(box, 'text', '').strip():
                    assert footer.border_box_y() + footer.border_top_width <= box.position_y
                    assert box.position_y + box.height <= footer.border_box_y() + footer.border_height() - footer.border_bottom_width + .1
            content_bottom = page._page_box.margin_top + page._page_box.height
            assert content_bottom + 5.9 * 96 / 25.4 <= footer.border_box_y()


@pytest.mark.parametrize('font,language', list(product(('sans', 'serif', 'mono'), ('de', 'en'))))
@pytest.mark.parametrize('alignment', ['left', 'right'])
def test_side_by_side_details_keep_columns_with_long_references(font, language, alignment):
    buyer_ref, order_ref = 'BUYER-' + '1234567890' * 8, 'ORDER-' + 'ABCDEFGHIJ' * 8
    inv = {'number': 'COLUMNS-1', 'issue_date': '2026-12-04', 'due_date': '2026-12-18',
           'language': language, 'tax_treatment': 'de_19', 'order_reference': order_ref,
           'ref_number': 'ORIGINAL-1', 'ref_date': '2026-11-30',
           'design': design.DEFAULT | {'details': 'row', 'font': font, 'details_align': alignment}}
    html, _ = render_invoice_preview(SELLER, BUYER | {'reference': buyer_ref}, inv, [])
    document = HTML(string=html, base_url=str(Path(m.__file__).parent)).render()
    boxes = {}
    for box in document.pages[0]._page_box.descendants():
        if box.element is not None:
            boxes.setdefault(box.element.get('class'), box)
    columns, dates, refs = (boxes[key] for key in ('invoice-details-columns', 'invoice-dates', 'invoice-identifiers'))
    assert dates.position_y == pytest.approx(refs.position_y, abs=.1)
    assert refs.position_x + refs.width < dates.position_x
    assert dates.position_x + dates.width <= columns.position_x + columns.width + .1
    left_text = ''.join(getattr(box, 'text', '') for box in refs.descendants()).replace(' ', '')
    right_text = ''.join(getattr(box, 'text', '') for box in dates.descendants()).replace(' ', '')
    for value in (buyer_ref, order_ref, 'ORIGINAL-1', 'COLUMNS-1'):
        assert value in left_text and value not in right_text
    for value in ('04.12.2026', '18.12.2026'):
        assert value in right_text and value not in left_text
    date_content = boxes['invoice-dates-content']
    for line in (box for box in date_content.descendants() if type(box).__name__ == 'LineBox'):
        if alignment == 'right':
            assert line.position_x + line.width == pytest.approx(date_content.content_box_x() + date_content.width, abs=.1)
        else:
            assert line.position_x == pytest.approx(date_content.content_box_x(), abs=.1)
    for column in (dates, refs):
        for box in column.descendants():
            if getattr(box, 'text', None):
                assert box.position_x >= column.position_x - .1
                assert box.position_x + box.width <= column.position_x + column.width + .1
    pdf = PdfReader(io.BytesIO(document.write_pdf()))
    text = ''.join(''.join(page.extract_text().split()) for page in pdf.pages)
    for value in (buyer_ref, order_ref, 'ORIGINAL-1', '04.12.2026', '18.12.2026', '30.11.2026'):
        assert value in text


def logo_data(width, height, kind="svg"):
    if kind == "svg":
        # A viewBox without explicit pixel dimensions is common in vector logos.
        raw = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}"><path d="M0 0H{width}V{height}H0Z" fill="#315c85"/></svg>'.encode()
        mime = "svg+xml"
    else:
        stream = io.BytesIO()
        Image.new("RGB", (width, height), "#315c85").save(stream, format=kind.upper())
        raw, mime = stream.getvalue(), kind
    return f"data:image/{mime};base64," + base64.b64encode(raw).decode("ascii")


@pytest.mark.parametrize("header,alignment", list(product(design.CHOICES["header"], ("left", "center", "right"))))
@pytest.mark.parametrize("sender_alignment", ("left", "right"))
def test_logo_alignment_follows_sender_column_and_keeps_proportions(header, alignment, sender_alignment):
    inv = {"number": "ALIGN-1", "issue_date": "2026-12-04", "language": "de", "tax_treatment": "de_19",
           "design": design.DEFAULT | {"header": header, "logo_align": alignment, "sender_align": sender_alignment}}
    html, _ = render_invoice_preview(SELLER | {"logo": logo_data(480, 120)}, BUYER, inv, [])
    document = HTML(string=html, base_url=str(Path(m.__file__).parent)).render()
    boxes = list(document.pages[0]._page_box.descendants())
    brand = next(box for box in boxes if box.element is not None and box.element.get("class") == "brand-mark")
    logo = next(box for box in boxes if box.element_tag == "img")
    x = logo.position_x + logo.margin_left
    expected_x = brand.position_x + (brand.width - logo.width) * {"left": 0, "center": .5, "right": 1}[alignment]
    if header == "split":
        expected_x = brand.position_x
    if header == "right" and alignment == "right":
        name = next(box for box in boxes if type(box).__name__ == 'TableCellBox' and box.element.get('class') == 'v name')
        expected_x = name.content_box_x() + (name.width - logo.width if sender_alignment == 'right' else 0)
    assert x == pytest.approx(expected_x, abs=.1)
    assert logo.width / logo.height == pytest.approx(4)
    assert logo.width <= 45 * 96 / 25.4 + .1
    head = next(box for box in boxes if box.element is not None and box.element.get("class") == "head")
    if header == "split":
        assert head.position_y == pytest.approx(logo.position_y, abs=.1)
    else:
        assert head.position_y > logo.position_y + logo.height


@pytest.mark.parametrize("kind,shape,size", list(product(("svg", "png", "jpeg"), design.LOGO_PREVIEWS, ("small", "standard", "large"))))
def test_logo_shapes_keep_proportions_and_fit_pdf(kind, shape, size):
    width, height = design.LOGO_PREVIEWS[shape]
    inv = {"number": "LOGO-1", "issue_date": "2026-11-29", "language": "de", "tax_treatment": "de_19", "design": design.DEFAULT | {"logo_size": size}}
    html, _ = render_invoice_preview(SELLER | {"logo": logo_data(width, height, kind)}, BUYER, inv, [])
    document = HTML(string=html, base_url=str(Path(m.__file__).parent)).render()
    images = [box for box in document.pages[0]._page_box.descendants() if box.element_tag == "img"]
    assert len(images) == 1
    image = images[0]
    max_width, max_height = {"small": (30, 12), "standard": (45, 18), "large": (65, 26)}[size]
    assert 0 < image.width <= max_width * 96 / 25.4 + .1
    assert 0 < image.height <= max_height * 96 / 25.4 + .1
    assert image.width / image.height == pytest.approx(width / height, rel=.001)
    name = next(box for box in document.pages[0]._page_box.descendants()
                if type(box).__name__ == 'TableCellBox' and box.element.get('class') == 'v name')
    assert image.position_x + image.margin_left == pytest.approx(name.content_box_x(), abs=.1)
    assert image.position_x + image.margin_left + image.width <= name.content_box_x() + name.width + .1
    head = next(box for box in document.pages[0]._page_box.descendants() if box.element is not None and box.element.get("class") == "head")
    assert head.position_y >= image.position_y + image.height
    pdf = PdfReader(io.BytesIO(document.write_pdf()))
    assert len(pdf.pages) == 1
    # SVGs stay vector graphics; raster uploads remain actual PDF image objects.
    assert bool(pdf.pages[0].images) == (kind != "svg")
    if kind == "svg":
        assert b"0.192157 0.360784 0.521569 rg" in pdf.pages[0].get_contents().get_data()


@pytest.mark.parametrize('kind', ('svg', 'png', 'jpeg'))
@pytest.mark.parametrize('width,height', ((16, 16), (32, 8), (8, 32)))
def test_small_logos_grow_with_each_size_without_distortion(kind, width, height):
    from zugferd import _render_pdf_document

    sizes = []
    for size, limits in [('small', (30, 12)), ('standard', (45, 18)), ('large', (65, 26))]:
        inv = {'number': 'LOGO-SIZES', 'issue_date': '2026-12-08', 'language': 'de',
               'tax_treatment': 'de_19', 'design': design.DEFAULT | {'header': 'split', 'logo_size': size}}
        markup, _ = render_invoice_preview(SELLER | {'logo': logo_data(width, height, kind)}, BUYER, inv, [])
        document = _render_pdf_document(markup)
        image = next(b for b in document.pages[0]._page_box.descendants() if b.element_tag == 'img')
        expected_width = min(limits[0], limits[1] * width / height) * 96 / 25.4
        assert image.width == pytest.approx(expected_width, abs=.1)
        assert image.width / image.height == pytest.approx(width / height)
        sizes.append(image.width)
    assert sizes[1] > sizes[0] * 1.4 and sizes[2] > sizes[1] * 1.4


@pytest.mark.parametrize('alignment,fraction', [('top', 0), ('middle', .5), ('bottom', 1)])
@pytest.mark.parametrize('shape', ('square', 'wide', 'tall'))
@pytest.mark.parametrize('density,gap_mm', [('compact', 4.5), ('standard', 6), ('airy', 7.5)])
def test_split_logo_vertical_alignment_matches_sender_and_keeps_customer_left(alignment, fraction, shape, density, gap_mm):
    from zugferd import _render_pdf_document

    inv = {'number': 'LOGO-ALIGN', 'issue_date': '2026-12-08', 'language': 'de', 'tax_treatment': 'de_19',
           'design': design.DEFAULT | {'header': 'split', 'logo_vertical_align': alignment,
                                       'logo_size': 'large', 'density': density}}
    markup, _ = render_invoice_preview(SELLER | {'logo': design.preview_logo(shape)}, BUYER, inv, [])
    document = _render_pdf_document(markup)
    boxes = list(document.pages[0]._page_box.descendants())
    image = next(b for b in boxes if b.element_tag == 'img')
    sender = next(b for b in boxes if b.element is not None and b.element.get('class') == 'sender')
    recipient = next(b for b in boxes if b.element is not None and b.element.get('class') == 'recipient')
    head = next(b for b in boxes if b.element is not None and b.element.get('class') == 'head')
    assert image.border_box_y() + fraction * image.border_height() == pytest.approx(
        sender.border_box_y() + fraction * sender.border_height(), abs=.2)
    assert recipient.border_box_x() == pytest.approx(head.content_box_x(), abs=.2)
    logo_bottom = image.border_box_y() + image.border_height()
    assert recipient.border_box_y() - logo_bottom == pytest.approx(gap_mm * 96 / 25.4, abs=.2)
    assert head.border_box_y() + head.border_height() >= max(
        recipient.border_box_y() + recipient.border_height(), sender.border_box_y() + sender.border_height()) - .2


def test_svg_logo_size_respects_explicit_units_and_legacy_settings():
    raw = '<svg xmlns="http://www.w3.org/2000/svg" width="1in" height="12.7mm" viewBox="0 0 16 16"/>'
    logo = 'data:image/svg+xml;base64,' + base64.b64encode(raw.encode()).decode()
    assert design.logo_dimensions(logo, design.DEFAULT) == pytest.approx((36, 18))
    assert design.validate_settings({'logo_vertical_align': 'bottom'})['details_line'] == 'none'
    old = {key: value for key, value in design.DEFAULT.items() if key != 'logo_vertical_align'}
    assert design.validate_settings(old)['logo_vertical_align'] == 'top'
    assert design.validate_settings(old | {'recipient_position': 'center'})['recipient_position'] == 'center'


@pytest.mark.parametrize("choice", ["square", "wide", "tall", "none"])
def test_logo_substitutions_are_preview_only(client, choice):
    logo = logo_data(320, 100)
    m._write_json(m.SELLER_FILE, SELLER | {"logo": logo})
    seller_before = m.SELLER_FILE.read_bytes()
    state = save(client, settings=design.DEFAULT | {"logo_size": "large"}).json
    designs_before = (m.SELLER_FILE.parent / design.FILE_NAME).read_bytes()
    form = FORM | {"design_scope": state["scope"], "design": json.dumps(design.DEFAULT), "design_sample": "short", "design_logo": choice}
    preview = client.post("/designs/preview", data=form)
    assert preview.status_code == 200
    assert logo not in preview.get_data(as_text=True)
    if choice != "none":
        assert design.preview_logo(choice) in preview.get_data(as_text=True)
    pdf = client.post("/designs/preview", data=form | {"design_pdf": "1"})
    assert pdf.status_code == 200 and pdf.data.startswith(b"%PDF")
    assert m.SELLER_FILE.read_bytes() == seller_before
    assert (m.SELLER_FILE.parent / design.FILE_NAME).read_bytes() == designs_before
    # Even submitting preview controls to a normal export cannot substitute a logo.
    assert logo in editor_preview(client, form).get_data(as_text=True)
    exported = export_invoice(client, data=form)
    assert exported.status_code == 200
    archived = json.loads((m.OUTPUT_DIR / "Rechnung_DESIGN-1.json").read_text(encoding="utf-8"))
    assert archived["seller"]["logo"] == logo
    assert archived["invoice"]["design"]["logo_size"] == "large"
    assert "design_logo" not in archived["invoice"]["design"]


@pytest.mark.parametrize('issuer', ('default', OTHER))
@pytest.mark.parametrize('kind', ('svg', 'png', 'jpeg'))
def test_designer_logo_belongs_to_issuer_not_template(client, issuer, kind):
    from helpers import confirmed_post

    template = save(client).json
    store = m.SELLER_FILE.parent / design.FILE_NAME
    designs_before = store.read_bytes()
    original = m.SELLER_FILE.read_bytes()
    state = client.get('/designs', query_string={'issuer': issuer}).json
    logo = logo_data(120, 40, kind)
    payload = {'scope': state['scope'], 'revision': state['issuer']['revision'], 'logo': logo}
    before = client.post('/designs/logo', query_string={'issuer': issuer}, json=payload, headers={'X-Requested-With': 'fetch'})
    assert before.status_code == 428
    assert not client.get('/designs', query_string={'issuer': issuer}).json['issuer']['has_logo']
    saved = confirmed_post(client, '/designs/logo', query_string={'issuer': issuer}, json=payload, headers={'X-Requested-With': 'fetch'})
    assert saved.status_code == 200 and saved.json['issuer']['logo'] == logo
    assert store.read_bytes() == designs_before
    assert logo in editor_preview(client, FORM, issuer=issuer).get_data(as_text=True)
    # Assigning a different template never replaces the issuer's logo.
    assert save(client, issuer=issuer, action='assign', id='compact-v2').status_code == 200
    assert client.get('/designs', query_string={'issuer': issuer}).json['issuer']['logo'] == logo
    removed = confirmed_post(client, '/designs/logo', query_string={'issuer': issuer}, headers={'X-Requested-With': 'fetch'},
                             json=payload | {'logo': '', 'revision': saved.json['issuer']['revision']})
    assert removed.status_code == 200 and not removed.json['issuer']['has_logo']
    assert 'class="brand-mark"' not in editor_preview(client, FORM, issuer=issuer).get_data(as_text=True)
    if issuer != 'default':
        assert m.SELLER_FILE.read_bytes() == original
        assert client.get('/designs').json['assigned'] == template['assigned']


@pytest.mark.parametrize('override', [{'scope': 'wrong'}, {'revision': 'stale'}, {'logo': None},
                                     {'logo': 'https://example.com/logo.png'}, {'logo': 'data:image/png;base64,AAAA'},
                                     {'logo': 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=='},
                                     {'logo': 'data:image/svg+xml;base64,' + base64.b64encode(b'<html/>').decode()},
                                     {'logo': 'x' * 700_001}])
def test_designer_logo_rejects_stale_or_invalid_changes(client, override):
    state = client.get('/designs').json
    before = m.SELLER_FILE.read_bytes()
    payload = {'scope': state['scope'], 'revision': state['issuer']['revision'], 'logo': logo_data(100, 50)} | override
    response = client.post('/designs/logo', json=payload)
    assert response.status_code == (409 if 'scope' in override or 'revision' in override else 400)
    assert m.SELLER_FILE.read_bytes() == before
    assert not (m.SELLER_FILE.parent / design.FILE_NAME).exists()


def test_designer_logo_size_limit_reports_size_error():
    logo = 'data:image/svg+xml;base64,' + base64.b64encode(b' ' * (512 * 1024 + 1)).decode()
    with pytest.raises(design.DesignError) as exc:
        design.validate_logo(logo)
    assert exc.value.code == 'design_logo_too_large'


def test_designer_logo_write_failure_retains_previous_data(client, monkeypatch):
    from helpers import confirmed_post

    state = client.get('/designs').json
    before = m.SELLER_FILE.read_bytes()
    def fail(_):
        raise OSError('disk full')
    monkeypatch.setattr(m, 'save_seller', fail)
    response = confirmed_post(client, '/designs/logo', headers={'X-Requested-With': 'fetch'},
                              json={'scope': state['scope'], 'revision': state['issuer']['revision'], 'logo': logo_data(100, 50)})
    assert response.status_code == 500
    assert m.SELLER_FILE.read_bytes() == before


def test_logo_preview_rejects_arbitrary_sources(client):
    state = client.get("/designs").json
    form = FORM | {"design_scope": state["scope"], "design": "{}", "design_logo": "https://example.com/logo.svg"}
    assert client.post("/designs/preview", data=form).status_code == 400
    assert not (m.SELLER_FILE.parent / design.FILE_NAME).exists()


@pytest.mark.parametrize("style,prepaid", list(product(("classic", "line", "accent"), ("0", "50"))))
def test_total_styles_preserve_amounts_and_prepayments(style, prepaid):
    inv = {"number": "TOTAL-1", "issue_date": "2026-11-29", "language": "de", "currency": "EUR", "tax_treatment": "de_19", "prepaid": prepaid, "design": design.DEFAULT | {"total": style, "accent": "#315c85"}}
    items = [{"description": "Designarbeit", "quantity": "2", "unit": "HUR", "unit_price": "100"}]
    html, _ = render_invoice_preview(SELLER, BUYER, inv, items)
    document = HTML(string=html, base_url=str(Path(m.__file__).parent)).render()
    row = next(box for box in document.pages[0]._page_box.descendants() if box.element is not None and box.element.get("class") == "grand")
    background = row.style["background_color"]
    assert background.alpha == (0 if style == "line" else 1)
    if style == "accent":
        assert background.coordinates == pytest.approx((49 / 255, 92 / 255, 133 / 255))
    pdf = PdfReader(io.BytesIO(document.write_pdf()))
    text = pdf.pages[0].extract_text()
    assert len(pdf.pages) == 1
    assert ("188,00" if prepaid == "50" else "238,00") in text
    assert ("Zahlbetrag" if prepaid == "50" else "Rechnungsbetrag") in text


@pytest.mark.parametrize('accent,foreground', [('#315c85', 1), ('#ff6b00', 0), ('#ed702d', 0), ('#ffff00', 0), ('#0000ff', 1), ('#ffffff', 0)])
def test_accent_total_keeps_label_and_amount_readable_in_print(accent, foreground):
    inv = {'number': 'CONTRAST-1', 'issue_date': '2026-12-06', 'language': 'en', 'currency': 'EUR',
           'tax_treatment': 'de_19', 'design': design.DEFAULT | {'total': 'accent', 'accent': accent}}
    items = [{'description': 'Design', 'quantity': '2', 'unit': 'HUR', 'unit_price': '100'}]
    html, _ = render_invoice_preview(SELLER, BUYER, inv, items)
    document = HTML(string=html, base_url=str(Path(m.__file__).parent)).render()
    row = next(box for box in document.pages[0]._page_box.descendants()
               if box.element is not None and box.element.get('class') == 'grand')
    text = [box for box in row.descendants() if getattr(box, 'text', '').strip()]
    assert len(text) >= 2  # Both label and amount must inherit the contrast color.
    for box in text:
        assert box.style['color'].coordinates == pytest.approx((foreground,) * 3)
    assert row.style['background_color'].coordinates == pytest.approx(tuple(int(accent[i:i + 2], 16) / 255 for i in (1, 3, 5)))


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


def _footer_blocks(footer):
    blocks = {}
    for box in footer.descendants():
        if box.element is not None:
            blocks.setdefault(box.element.get('class'), box)
    return blocks


@pytest.mark.parametrize('language', ['de', 'en'])
@pytest.mark.parametrize('font', design.CHOICES['font'])
@pytest.mark.parametrize('style,alignment', [('columns', 'center'), ('four_columns', 'center'), ('two_columns', 'center'),
                                           *[('compact', a) for a in design.CHOICES['page_footer_align']]])
def test_footer_styles_fit_long_company_and_contact_details(font, style, alignment, language):
    seller = SELLER | {"name": "Beispielgesellschaft für Gestaltung und Kommunikation GmbH",
                       "subtitle": "Strategie und Design", "address_line": "An der Alten Musterwerkstatt 123",
                       "email": "rechnungen@beispielgesellschaft-gestaltung.example",
                       "web": "www.beispielgesellschaft-gestaltung.example", "tax_number": "123/456/78910"}
    inv = {"number": "LONG-FOOTER-1", "issue_date": "2026-12-04", "language": language, "tax_treatment": "de_19",
           "design": design.DEFAULT | {"font": font, "footer_position": "page", "page_footer_style": style, 'page_footer_align': alignment}}
    html, _ = render_invoice_preview(seller, BUYER, inv, [])
    document = HTML(string=html, base_url=str(Path(m.__file__).parent)).render()
    page = document.pages[0]
    content = next(b for b in page._page_box.children if b.element_tag == "html")
    footer = next(b for b in page._page_box.children if getattr(b, "at_keyword", "") == "@bottom-center")
    for box in footer.descendants():
        if getattr(box, "text", None):
            assert box.position_y >= content.position_y + content.height
            assert box.position_y + box.height <= page.height - 6 * 96 / 25.4
            assert box.position_x >= 18 * 96 / 25.4 - .1
            assert box.position_x + box.width <= page.width - 18 * 96 / 25.4 + .1
    blocks = _footer_blocks(footer)
    company, bank = blocks['footer-company'], blocks['footer-bank']
    if style in ('compact', 'two_columns'):
        assert 'footer-contact' not in blocks
    else:
        contact = blocks['footer-contact']
    if style == "four_columns":
        taxes = blocks['footer-register']
        for cell, key in ((company, 'name'), (contact, 'email'), (taxes, 'tax_number'), (bank, 'iban')):
            texts = [b for b in cell.descendants() if getattr(b, 'text', '').strip()]
            content_text = ''.join(b.text for b in texts)
            assert ''.join(seller[key].split()) in ''.join(content_text.split())
            if cell is company:
                assert texts[0].style['font_weight'] >= 600
                assert texts[0].style['color'] == texts[-1].style['color']
            else:
                assert texts[0].element.get('class') == 'footer-heading'
                heading = texts[0].style['color'].coordinates
                assert heading[0] == heading[1] == heading[2]
                assert texts[-1].style['color'].coordinates[0] < heading[0] < 1
            for text in texts:
                assert text.position_x >= cell.content_box_x() - .1
                assert text.position_x + text.width <= cell.content_box_x() + cell.width + .1
    footer_block = next(box for box in footer.descendants()
                        if box.element is not None and box.element.get('id') == 'invoice-page-footer')
    counter = next(box for box in footer.descendants()
                   if getattr(box, 'text', '') == ('Seite 1 von 1' if language == 'de' else 'Page 1 of 1'))
    fraction = {'left': 0, 'center': .5, 'right': 1}[alignment] if style == 'compact' else 1
    assert counter.position_x + counter.width * fraction == pytest.approx(
        footer_block.content_box_x() + footer_block.width * fraction, abs=.2)
    if style == "compact":
        assert company.position_y + company.height <= bank.position_y + .1
        for group in (company, bank):
            lines_checked = 0
            for block in group.descendants():
                if type(block).__name__ != 'BlockBox':
                    continue
                for line in block.children:
                    if type(line).__name__ == 'LineBox':
                        free = block.width - line.width
                        expected = block.content_box_x() + free * {'left': 0, 'center': .5, 'right': 1}[alignment]
                        assert line.position_x == pytest.approx(expected, abs=.2)
                        texts = [b for b in line.descendants() if getattr(b, 'text', '').strip()]
                        if texts and alignment == 'left':
                            assert min(b.position_x for b in texts) == pytest.approx(block.content_box_x(), abs=.2)
                        elif texts and alignment == 'right':
                            assert max(b.position_x + b.width for b in texts) == pytest.approx(block.content_box_x() + block.width, abs=.2)
                        lines_checked += 1
            # Long company and contact details wrap within the first group.
            assert lines_checked >= (2 if group is company else 1)
    else:
        assert company.position_y == pytest.approx(bank.position_y, abs=.1)
        assert company.position_x + company.width < bank.position_x
        if style == "columns":
            assert company.position_x + company.width < contact.position_x
            assert contact.position_x + contact.width < bank.position_x
        elif style == "four_columns":
            assert company.position_x + company.width < contact.position_x
            assert contact.position_x + contact.width < taxes.position_x
            assert taxes.position_x + taxes.width < bank.position_x
        else:
            phone = next(box for box in company.descendants() if getattr(box, 'text', '').strip() == seller['phone'])
            assert phone.position_x == pytest.approx(company.content_box_x(), abs=.1)
            assert phone.position_y > company.content_box_y()
    pdf = PdfReader(io.BytesIO(document.write_pdf()))
    text = ''.join(''.join(p.extract_text().split()) for p in pdf.pages)
    for key in ("name", "email", "web", "iban", "tax_number"):
        assert ''.join(seller[key].split()) in text


@pytest.mark.parametrize('contact,taxes,bank', list(product((False, True), repeat=3)))
def test_four_column_footer_omits_empty_groups(contact, taxes, bank):
    from lxml import html as lhtml

    seller = SELLER | {'tax_number': 'HIDDEN-TAX-NUMBER', 'show_tax_number': False}
    if not contact:
        seller.update(phone='', email='')
    if not taxes:
        seller['vat_id'] = ''
    if not bank:
        seller['iban'] = ''
    expected = [seller[key] for key in ('name', 'email', 'vat_id', 'iban') if seller[key]]
    inv = {'number': 'FOUR-1', 'issue_date': '2026-12-04', 'language': 'de', 'tax_treatment': 'de_19',
           'design': design.DEFAULT | {'footer_position': 'page', 'page_footer_style': 'four_columns'}}
    html, _ = render_invoice_preview(seller, BUYER, inv, [])
    footer = lhtml.fromstring(html).get_element_by_id('invoice-page-footer')
    columns = footer.xpath('./table[@class="footer-columns"]/tr/td')
    assert not footer.xpath('.//td[@class="k"]')
    assert seller['tax_number'] not in footer.text_content()
    assert footer.text_content().count('Bankverbindung') == int(bank)
    assert footer.text_content().count('Kontakt') == int(contact)
    assert len(columns) == len(expected)
    for cell, value in zip(columns, expected, strict=True):
        assert value in cell.text_content()


def _assert_page_footer_fields(footer, seller, style, language, international):
    def joined(values):
        return ''.join(''.join(values).split())

    def texts(group):
        return [box for box in group.descendants() if getattr(box, 'text', '').strip()]

    def check_heading(lines, heading):
        assert lines[0].text == heading
        gray = lines[0].style['color'].coordinates
        assert gray[0] == gray[1] == gray[2]
        assert lines[-1].style['color'].coordinates[0] < gray[0] < 1

    groups = _footer_blocks(footer)
    bank = texts(groups['footer-bank'])
    heading = 'Bankverbindung' if language == 'de' else 'Bank details'
    if style == 'two_columns':
        assert bank[0].text == heading
        assert bank[0].style['font_weight'] == 600
        assert bank[0].style['color'] == bank[-1].style['color']
    else:
        check_heading(bank, heading)
    if international:
        number = 'Kontonummer' if language == 'de' else 'Account number'
        values = [number, seller['account_number'], seller['bank_name'], 'Routing / ABA', seller['routing'], seller['swift']]
    else:
        values = [seller['iban'], seller['bank_name'], seller['bic']]
        if style == 'two_columns':
            assert len(groups['footer-bank'].element.findall('.//span[@class="footer-separator"]')) == 1
    assert joined(b.text for b in bank[1:]).replace(':', '') == joined([seller['account_name'], *values])
    footer_text = ''.join(b.text for b in texts(footer))
    for label in ('Telefon', 'E-Mail', 'Web', 'Phone', 'Email'):
        assert label not in footer_text
    contact = joined(seller[key] for key in ('phone', 'email', 'web'))
    if style in ('columns', 'four_columns'):
        contact_group = groups['footer-contact']
        lines = texts(contact_group)
        check_heading(lines, 'Kontakt' if language == 'de' else 'Contact')
        assert joined(b.text for b in lines[1:]) == contact
    else:
        assert 'footer-contact' not in groups
        contact_group = groups['footer-company']
        lines = texts(contact_group)
        country = 'Deutschland' if language == 'de' else 'Germany'
        assert joined([seller['city'], country, contact]) in joined(b.text for b in lines)
        assert not any(b.text in ('Kontakt', 'Contact') for b in lines)
    if style != 'compact':
        for column in (contact_group, groups['footer-bank']):
            for block in column.children:
                for line in block.children:
                    if type(line).__name__ != 'LineBox':
                        continue
                    if style == 'two_columns' and column is groups['footer-bank']:
                        assert line.position_x + line.width == pytest.approx(column.content_box_x() + column.width, abs=.2)
                    else:
                        assert line.position_x == pytest.approx(column.content_box_x(), abs=.2)


@pytest.mark.parametrize('registered', [False, True])
@pytest.mark.parametrize('alignment', design.CHOICES['page_footer_align'])
def test_compact_footer_keeps_short_groups_on_distinct_lines(registered, alignment):
    seller = SELLER | {'name': 'Atelier', 'address_line': 'Weg 1', 'email': 'a@example.org'}
    if registered:
        seller.update(register_court='AG Düren', register_number='HRB 123456')
    inv = {'number': 'COMPACT-1', 'issue_date': '2026-12-04', 'language': 'de', 'tax_treatment': 'de_19',
           'design': design.DEFAULT | {'footer_position': 'page', 'page_footer_style': 'compact', 'page_footer_align': alignment}}
    html, _ = render_invoice_preview(seller, BUYER, inv, [])
    page = HTML(string=html, base_url=str(Path(m.__file__).parent)).render().pages[0]
    footer = next(b for b in page._page_box.children if getattr(b, 'at_keyword', '') == '@bottom-center')
    rows = next(box.children for box in footer.descendants() if box.element_tag == 'tr')
    expected = ['footer-company', 'footer-bank'] + (['footer-register'] if registered else [])
    assert [row.element.get('class') for row in rows] == expected
    fraction = {'left': 0, 'center': .5, 'right': 1}[alignment]
    for row in rows:
        line, = [b for b in row.children if type(b).__name__ == 'LineBox']
        assert line.position_x == pytest.approx(row.content_box_x() + (row.width - line.width) * fraction, abs=.2)
    for before, after in zip(rows[:-1], rows[1:], strict=True):
        assert before.position_y + before.height <= after.position_y + .1
    company = ''.join(rows[0].element.itertext())
    assert all(seller[key] in company for key in ('name', 'address_line', 'email', 'phone'))
    assert seller['iban'] in ''.join(rows[1].element.itertext())
    assert (seller['vat_id'] in company) == (not registered)
    if registered:
        register = ''.join(rows[2].element.itertext())
        assert seller['register_number'] in register and seller['vat_id'] in register


@pytest.mark.parametrize('language,heading,number', [('de', 'Bankverbindung', 'Kontonummer'),
                                                     ('en', 'Bank details', 'Account number')])
@pytest.mark.parametrize('account,omit', [
    ('iban', ()), ('iban', ('bank_name',)), ('iban', ('bic',)), ('iban', ('bank_name', 'bic')),
    ('intl', ()), ('intl', ('bank_name',)), ('none', ()),
])
def test_compact_payment_without_page_footer(language, heading, number, account, omit):
    from lxml import html as lhtml

    seller = SELLER | {'account_name': 'Alex Beispiel', 'bic': 'BYLADEM1001'}
    if account == 'intl':
        seller.update(bank_kind='intl', account_number='9876543210', routing='123456789', swift='TESTUS33')
    elif account == 'none':
        seller['iban'] = ''
    seller.update(dict.fromkeys(omit, ''))
    inv = {'number': 'FLOW-1', 'issue_date': '2026-12-05', 'language': language, 'tax_treatment': 'de_19',
           'design': design.DEFAULT | {'footer_position': 'flow', 'footer': 'compact'}}
    root = lhtml.fromstring(render_invoice_preview(seller, BUYER, inv, [])[0])
    assert not root.xpath('//footer')
    payments = root.xpath('//div[@class="pay"]')
    if account == 'none':
        assert not payments and heading not in root.text_content()
        return
    payment, = payments
    assert payment.xpath('./*[@class="footer-heading"]/text()') == [f'{heading}:']
    details = ([f'{number}: 9876543210', seller['bank_name'], 'Routing / ABA: 123456789', 'TESTUS33']
               if account == 'intl' else [seller['iban'], seller['bank_name'], seller['bic']])
    expected = [value for value in [seller['account_name'], *details] if value]
    assert [el.text.strip() for el in payment.xpath('./span[@class="footer-item"]')] == expected
    assert len(payment.xpath('./span[@class="bank-separator"]')) == len(expected) - 1


@pytest.mark.parametrize('position,style', [('flow', 'stacked'), ('flow', 'columns'),
                                           *[('page', style) for style in design.CHOICES['page_footer_style']]])
@pytest.mark.parametrize('language', ['de', 'en'])
@pytest.mark.parametrize('long', [False, True])
@pytest.mark.parametrize('font', ['sans', 'serif'])
def test_payment_and_footer_contact_labels_keep_section_alignment(position, style, language, long, font):
    seller = SELLER | {'web': 'www.example.com', 'bic': 'BYLADEM1001', 'account_name': 'Alex Beispiel'}
    if long:
        seller.update(account_name='Gesellschaft für internationale Gestaltung und Kommunikation GmbH',
                      bank_name='Beispielbank für Unternehmen und Selbstständige',
                      email='rechnungen@beispielgesellschaft-gestaltung.example',
                      web='www.beispielgesellschaft-gestaltung.example/kommunikation',
                      bank_kind='intl', account_number='12345678901234567890', routing='123456789', swift='EXAMPLET0')
    settings = design.DEFAULT | {'footer_position': position, 'font': font,
                                 'footer' if position == 'flow' else 'page_footer_style': style}
    inv = {'number': 'LABELS-1', 'issue_date': '2026-12-05', 'currency': 'EUR', 'language': language,
           'tax_treatment': 'de_19', 'design': settings}
    html, _ = render_invoice_preview(seller, BUYER, inv, [])
    document = HTML(string=html, base_url=str(Path(m.__file__).parent)).render()
    boxes = list(document.pages[0]._page_box.descendants())
    if position == 'flow':
        pay, = [box for box in boxes if type(box).__name__ == 'BlockBox' and box.element.get('class') == 'pay']
        cells = [box for box in pay.descendants() if type(box).__name__ == 'TableCellBox'
                 and box.element.get('class') in ('k', 'v')]
        labels = [''.join(cell.element.itertext()) for cell in cells if cell.element.get('class') == 'k']
        assert labels == (['Zahlbar an' if language == 'de' else 'Payable to', 'Bank'] +
                          (['Kontonummer' if language == 'de' else 'Account number', 'Routing / ABA', 'SWIFT/BIC']
                           if long else ['IBAN', 'BIC']))
        label_edges, value_edges = [], []
        for cell in cells:
            for line in cell.descendants():
                if type(line).__name__ == 'LineBox':
                    assert line.position_x == pytest.approx(cell.content_box_x(), abs=.2)
                    (label_edges if cell.element.get('class') == 'k' else value_edges).append(line.position_x)
        assert max(label_edges) - min(label_edges) < .2
        assert max(value_edges) - min(value_edges) < .2
        assert min(value_edges) - max(label_edges) > 4
    else:
        footer = next(box for box in boxes if box.element is not None and box.element.get('id') == 'invoice-page-footer')
        _assert_page_footer_fields(footer, seller, style, language, long)
    pdf_text = ''.join(''.join(page.extract_text().split()) for page in PdfReader(io.BytesIO(document.write_pdf())).pages)
    account_keys = ('account_number', 'routing', 'swift') if long else ('iban', 'bic')
    for key in ('phone', 'email', 'web', 'bank_name', *account_keys):
        assert ''.join(seller[key].split()) in pdf_text


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
@pytest.mark.parametrize("font", ['serif', 'geist_mono', 'dm_mono'])
def test_saved_style_reaches_export_with_snapshot_and_unchanged_xml(client, profile, font):
    settings = design.DEFAULT | {'font': font, 'header': 'line', 'compact_align': 'justify', 'details': 'row', 'details_vertical_align': 'middle',
                                'table': 'tint', 'table_stripes': 'on',
                                'details_line': 'top', 'details_line_width': '50', 'details_line_weight': '2',
                                'header_line': 'bottom', 'header_line_style': 'dashed', 'header_line_weight': '0.5',
                                'details_line_style': 'dotted', 'footer_position': 'page', 'page_footer_style': 'compact',
                                'page_footer_align': 'right', 'page_footer_vertical_align': 'bottom', 'page_footer_line_style': 'hatched', 'page_footer_line_weight': '2',
                                'page_footer_line_gap': 'far', 'details_line_align': 'center', 'signoff_position': 'right'}
    assert save(client, settings=settings).status_code == 200
    description = "Designarbeit – Grüße für Müller · €"
    response = export_invoice(client, data=FORM | {"profile": profile, "description": description})
    assert response.status_code == 200
    pdf_path = m.OUTPUT_DIR / "Rechnung_DESIGN-1.pdf"
    pdf = pdf_path.read_bytes()
    archived = json.loads(pdf_path.with_suffix(".json").read_text(encoding="utf-8"))
    assert archived["invoice"]["design"]["font"] == font
    assert archived["invoice"]["design"] == settings
    xml = pdf_path.with_suffix(".xml").read_bytes() if profile == "xrechnung" else extract_xml_from_pdf(pdf)
    assert validate_xml_bytes(xml)[0]
    no_design = json.loads(json.dumps(archived))
    no_design["invoice"].pop("design")
    assert build_xml(no_design) == xml
    text = "".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)
    assert "238,00" in text and "Musterstraße" in text
    assert ''.join(description.split()) in ''.join(text.split())
    fonts = [face.get_object() for face in PdfReader(io.BytesIO(pdf)).pages[0]["/Resources"]["/Font"].get_object().values()]
    # Regular and heading text must use embedded faces of the selected family.
    # The PDF renderer can emit separate subsets for the two heading weights.
    assert len(fonts) >= 2
    for face in fonts:
        assert design.FONT_FAMILIES[font].replace(' ', '-') in face['/BaseFont']
        descriptor = face['/DescendantFonts'][0].get_object()['/FontDescriptor']
        assert '/FontFile2' in descriptor or '/FontFile3' in descriptor
    # The archived design is immutable even when a shared template is edited later.
    identity = client.get("/designs").json["assigned"]
    assert save(client, action="update", id=identity, settings=design.DEFAULT | {"font": "mono"}).status_code == 200
    assert pdf_path.read_bytes() == pdf
    assert json.loads(pdf_path.with_suffix(".json").read_text(encoding="utf-8"))["invoice"]["design"]["font"] == font
    archive_files = {path: path.read_bytes() for path in m.OUTPUT_DIR.iterdir() if path.is_file()}
    assert save(client, action='delete', id=identity, confirm_delete=True).status_code == 200
    assert all(path.read_bytes() == content for path, content in archive_files.items())
    assert json.loads(pdf_path.with_suffix('.json').read_text(encoding='utf-8')) == archived


@pytest.mark.parametrize('identity', [key for key in design.ALL_PRESETS if key != 'standard'])
@pytest.mark.parametrize('profile', ('en16931', 'xrechnung'))
def test_bundled_assignment_is_snapshotted_in_export(client, identity, profile):
    assert save(client, action='assign', id=identity).status_code == 200
    assert export_invoice(client, data=FORM | {'profile': profile}).status_code == 200
    pdf_path = m.OUTPUT_DIR / 'Rechnung_DESIGN-1.pdf'
    archived = json.loads(pdf_path.with_suffix('.json').read_text(encoding="utf-8"))
    assert archived['invoice']['design'] == design.ALL_PRESETS[identity]
    xml = pdf_path.with_suffix('.xml').read_bytes() if profile == 'xrechnung' else extract_xml_from_pdf(pdf_path.read_bytes())
    assert validate_xml_bytes(xml)[0]
    archived['invoice'].pop('design')
    assert build_xml(archived) == xml


@pytest.mark.parametrize("font,language", list(product([*design.CHOICES['font'], "mono"], ["de", "en"])))
def test_variant_combinations_paginate_without_losing_content(font, language):
    index = [*design.CHOICES['font'], "mono"].index(font)
    settings = design.DEFAULT | {key: choices[index % len(choices)] for key, choices in design.CHOICES.items()} | {"font": font, "accent": "#eeeccc"}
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
    assert (destination / "issuers" / OTHER / "output").is_dir()
    assert not (old / design.FILE_NAME).exists()
    assert client.get("/designs").json["assigned"] != "standard"


@pytest.mark.parametrize("style", design.CHOICES["page_footer_style"])
@pytest.mark.parametrize("language,count", list(product(("de", "en"), (1, 40))))
def test_business_footer_survives_single_page_and_repeats_on_every_page(language, count, style):
    seller = SELLER | {"tax_number": "TAX-FOOTER-123", "phone": "+4930123456"}
    inv = {"number": "FOOTER-1", "issue_date": "2026-12-04", "currency": "EUR", "language": language,
           "tax_treatment": "de_19", "payment_terms": "PAYMENT-TERMS",
           "closing_note": "CLOSING-NOTE", "design": design.DEFAULT | {"footer_position": "page", "page_footer_style": style, "return_address": "shown"}}
    items = [{"description": f"FOOTER-ITEM-{i:02}", "quantity": "1", "unit": "C62", "unit_price": "100"} for i in range(count)]
    html, _ = render_invoice_preview(seller, BUYER, inv, items)
    document = HTML(string=html, base_url=str(Path(m.__file__).parent)).render()
    for page in document.pages:
        boxes = page._page_box.children
        content = next(b for b in boxes if b.element_tag == "html")
        footer = next(b for b in boxes if getattr(b, "at_keyword", "") == "@bottom-center")
        footer_table = next(b for b in footer.descendants() if b.element is not None and b.element.get("class") == "footer-columns")
        assert content.position_y + content.height <= footer_table.position_y
        assert footer_table.position_y + footer_table.height < page.height - 6 * 96 / 25.4
        assert footer_table.position_x >= 18 * 96 / 25.4 - .1
        assert footer_table.position_x + footer_table.width <= page.width - 18 * 96 / 25.4 + .1
    pages = PdfReader(io.BytesIO(render_html_pdf(html))).pages
    assert len(pages) == 1 if count == 1 else len(pages) > 1
    texts = [p.extract_text() for p in pages]
    for index, text in enumerate(texts, 1):
        assert text.count('Bankverbindung' if language == 'de' else 'Bank details') == 1
        assert "DE02120300000000202051" in text
        assert "TAX-FOOTER-123" in text
        assert "test@example.com" in text
        if count > 1:
            counter = f"Seite {index} von {len(pages)}" if language == "de" else f"Page {index} of {len(pages)}"
            assert counter in text
    joined = "\n".join(texts)
    assert joined.count("CLOSING-NOTE") == 1
    assert joined.index("CLOSING-NOTE") < joined.index("PAYMENT-TERMS")
    for i in range(count):
        assert joined.count(f"FOOTER-ITEM-{i:02}") == 1
    if count == 1:
        assert ("Seite 1" if language == "de" else "Page 1") not in joined


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_invoice_note_is_escaped_in_pdf_saved_in_xml_and_frozen_in_archive(client, profile):
    note = 'Danke & bis bald! <script>alert("test")</script>\nIhr Team'
    assert save(client, settings={"signoff": "Kind regards", "footer_position": "page"}).status_code == 200
    form = FORM | {"closing_note": note}
    preview = editor_preview(client, form).get_data(as_text=True)
    assert "&lt;script&gt;" in preview and '<script>alert("test")</script>' not in preview
    response = export_invoice(client, data=form | {"profile": profile})
    assert response.status_code == 200
    pdf_path = m.OUTPUT_DIR / "Rechnung_DESIGN-1.pdf"
    pdf = pdf_path.read_bytes()
    archived = json.loads(pdf_path.with_suffix(".json").read_text(encoding="utf-8"))
    assert archived["invoice"]["closing_note"] == note
    xml = pdf_path.with_suffix(".xml").read_bytes() if profile == "xrechnung" else extract_xml_from_pdf(pdf)
    assert validate_xml_bytes(xml)[0]
    from lxml import etree
    tree = etree.fromstring(xml)
    assert note in tree.xpath('//*[local-name()="IncludedNote"]/*[local-name()="Content"]/text()')
    text = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf)).pages)
    assert "Danke & bis bald!" in text and 'alert("test")' in text
    assert "Kind regards" in text and "Mit freundlichen Grüßen" not in text
    assert archived["invoice"]["design"]["signoff"] == "Kind regards"
    assert not tree.xpath('//*[local-name()="IncludedNote"]/*[local-name()="Content"][text()="Kind regards"]')
    # A subsequent template edit cannot change the exported note or document.
    assert save(client, settings={"signoff": "Beste Grüße"}).status_code == 200
    assert pdf_path.read_bytes() == pdf
    assert json.loads(pdf_path.with_suffix(".json").read_text(encoding="utf-8"))["invoice"]["closing_note"] == note


@pytest.mark.parametrize("note", [None, [], "x" * 501, "a\nb\nc\nd\ne\nf\ng", "bad\x00text", "bad\ud800text"])
def test_invalid_legacy_template_note_cannot_be_saved(client, note):
    response = save(client, settings={"closing_note": note})
    assert response.status_code == 400
    assert not (m.SELLER_FILE.parent / design.FILE_NAME).exists()


@pytest.mark.parametrize("style", design.CHOICES["page_footer_style"])
def test_footer_uses_selected_payment_account_and_respects_hidden_tax_number(style):
    seller = SELLER | {"tax_number": "HIDDEN-TAX-NUMBER", "show_tax_number": False,
                       "accounts": [{"kind": "intl", "account_number": "9876543210", "bank_name": "SECOND-BANK",
                                     "account_name": "Design Test GmbH", "routing": "123456", "swift": "TESTUS33"}]}
    inv = {"number": "BANK-1", "issue_date": "2026-12-04", "currency": "EUR", "language": "en",
           "tax_treatment": "de_19", "bank_account": "9876543210", "design": design.DEFAULT | {"footer_position": "page", "page_footer_style": style}}
    html, _ = render_invoice_preview(seller, BUYER, inv, [])
    text = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(render_html_pdf(html))).pages)
    for value in ("SECOND-BANK", "9876543210", "123456", "TESTUS33"):
        assert value in text
    assert SELLER["iban"] not in text
    assert "HIDDEN-TAX-NUMBER" not in text


@pytest.mark.parametrize("signoff", [None, [], "x" * 121, "a\nb", "a\rb", "bad\x00text", "bad\ud800text", "a\u2028b"])
def test_invalid_signoff_cannot_be_saved(client, signoff):
    assert save(client, settings={"signoff": signoff}).status_code == 400
    assert not (m.SELLER_FILE.parent / design.FILE_NAME).exists()


@pytest.mark.parametrize("language, greeting", [("de", "Mit freundlichen Grüßen"), ("en", "Kind regards")])
def test_signoff_default_language_and_plain_text_override(client, language, greeting):
    from lxml import html as lhtml
    assert save(client, settings={"signoff": "  "}).status_code == 200
    form = FORM | {"language": language}
    tree = lhtml.fromstring(editor_preview(client, form).data)
    assert tree.xpath('//div[@class="signoff"]/div[1]/text()') == [greeting]
    custom = '<b>Best wishes & thanks</b>'
    assert save(client, settings={"signoff": "  " + custom + "  "}).status_code == 200
    tree = lhtml.fromstring(editor_preview(client, form).data)
    assert tree.xpath('//div[@class="signoff"]/div[1]/text()') == [custom]
    assert not tree.xpath('//div[@class="signoff"]//b')
    assert tree.xpath('//div[@class="signoff"]/div[@class="name"]/text()') == [SELLER["name"]]
    assert design.validate_settings({"signoff": custom})["details_line"] == "none"


def test_legacy_template_note_is_visible_in_form_but_never_overrides_invoice(client):
    from lxml import html as lhtml
    assert save(client, settings={"closing_note": "Legacy note"}).status_code == 200
    tree = lhtml.fromstring(client.get('/').data)
    assert tree.xpath('//textarea[@name="closing_note"]/text()') == ["Legacy note"]
    assert not tree.xpath('//*[@id="design-closing-note"]')
    assert tree.xpath('//*[@id="design-signoff"]')
    for value in ("", "Invoice-specific note"):
        form = FORM | {"closing_note": value}
        tree = lhtml.fromstring(editor_preview(client, form).data)
        assert tree.xpath('//div[@class="closing-note"]/text()') == ([value] if value else [])
    # An archived invoice's empty note must not acquire the template's old note.
    (m.OUTPUT_DIR / 'old.json').write_text(json.dumps({"invoice": {"closing_note": None}}))
    tree = lhtml.fromstring(client.get('/?from=old.pdf').data)
    assert not tree.xpath('//textarea[@name="closing_note"]/text()')


@pytest.mark.parametrize("note", ["x" * 501, "a\nb\nc\nd\ne\nf\ng", "bad\x00text"])
def test_invalid_invoice_note_blocks_export_and_preserves_input(client, note):
    from lxml import html as lhtml
    response = export_invoice(client, data=FORM | {"closing_note": note})
    assert response.status_code == 422
    assert b'closing_note' in response.data
    tree = lhtml.fromstring(response.data)
    assert tree.xpath('//textarea[@name="closing_note"]')
    assert not list(m.OUTPUT_DIR.iterdir())


def test_invoice_note_normalizes_line_endings_and_does_not_inherit_design(client):
    assert save(client, settings={"closing_note": "Legacy note"}).status_code == 200
    response = export_invoice(client, data=FORM | {"closing_note": "  First\r\nSecond  "})
    assert response.status_code == 200
    record = json.loads((m.OUTPUT_DIR / 'Rechnung_DESIGN-1.json').read_text(encoding="utf-8"))
    assert record['invoice']['closing_note'] == 'First\nSecond'
    assert export_invoice(client, data=FORM | {"number": "DESIGN-2", "closing_note": ""}).status_code == 200
    record = json.loads((m.OUTPUT_DIR / 'Rechnung_DESIGN-2.json').read_text(encoding="utf-8"))
    assert record['invoice']['closing_note'] is None


@pytest.mark.parametrize('header', ['right', 'split'])
@pytest.mark.parametrize('alignment', ['left', 'right'])
@pytest.mark.parametrize('font', ['sans', 'serif'])
@pytest.mark.parametrize('long', [False, True])
@pytest.mark.parametrize('footer', [
    {},
    {'footer_position': 'page', 'page_footer_style': 'columns'},
    {'footer_position': 'page', 'page_footer_style': 'two_columns', 'page_footer_bank_align': 'left'},
], ids=['no-footer', 'three-columns', 'two-columns-left'])
def test_sender_alignment_and_right_margin(header, alignment, font, long, footer):
    seller = SELLER | ({'name': 'Gesellschaft für internationale Gestaltung und Kommunikation GmbH',
                        'email': 'rechnungseingang@internationales-designbeispiel.example'} if long else {})
    if header == 'split':
        seller['logo'] = design.preview_logo('wide')
    inv = {'number': 'ALIGN-1', 'issue_date': '2026-12-05', 'currency': 'EUR', 'language': 'en',
           'tax_treatment': 'de_19', 'design': design.DEFAULT | footer | {'header': header, 'font': font, 'sender_align': alignment}}
    html, _ = render_invoice_preview(seller, BUYER, inv, [])
    document = HTML(string=html, base_url=str(Path(m.__file__).parent)).render()
    head = next(box for box in document.pages[0]._page_box.descendants()
                if box.element is not None and box.element.get('class') == 'head')
    sender = next(box for box in head.descendants()
                  if box.element is not None and box.element.get('class') == 'sender')
    cells = [box for box in sender.descendants()
             if type(box).__name__ == 'TableCellBox' and box.element is not None
             and 'v' in (box.element.get('class') or '').split()]
    # Measure the printed content. A full-width cell can hide a large empty gap.
    right = max(line.position_x + line.width for cell in cells for line in cell.descendants()
                if type(line).__name__ == 'LineBox')
    margin = head.content_box_x() + head.width - right
    assert margin >= -.2
    if not long:
        assert margin == pytest.approx(2, abs=.2)  # outer table border-spacing
    for cell in cells:
        for line in (box for box in cell.descendants() if type(box).__name__ == 'LineBox'):
            if alignment == 'right':
                assert line.position_x + line.width == pytest.approx(cell.content_box_x() + cell.width, abs=.2)
            else:
                assert line.position_x == pytest.approx(cell.content_box_x(), abs=.2)


@pytest.mark.parametrize('font', ['sans', 'serif'])
@pytest.mark.parametrize('language', ['de', 'en'])
@pytest.mark.parametrize('long', [False, True])
def test_right_aligned_sender_keeps_labels_beside_values(font, language, long):
    seller = SELLER | {'web': 'www.example.com', 'tax_number': '123/456/78910'}
    if long:
        seller.update(name='Gesellschaft für internationale Gestaltung und Kommunikation GmbH',
                      email='rechnungseingang@internationales-designbeispiel.example',
                      web='www.internationales-designbeispiel.example/kommunikation')
    inv = {'number': 'ALIGN-2', 'issue_date': '2026-12-05', 'currency': 'EUR', 'language': language,
           'tax_treatment': 'de_19', 'design': design.DEFAULT | {'font': font, 'sender_align': 'right'}}
    html, _ = render_invoice_preview(seller, BUYER, inv, [])
    doc = HTML(string=html, base_url=str(Path(m.__file__).parent)).render()
    boxes = list(doc.pages[0]._page_box.descendants())
    facts = [box for box in boxes if type(box).__name__ == 'BlockBox'
             and box.element.get('class') == 'sender-fact']
    assert len(facts) == 5
    name = next(box for box in boxes if type(box).__name__ == 'TableCellBox'
                and box.element.get('class') == 'v name')
    for fact in facts:
        label = next(box for box in fact.descendants() if type(box).__name__ == 'TextBox'
                     and box.element.get('class') == 'sender-fact-label')
        value = next(box for box in fact.descendants() if type(box).__name__ == 'TextBox'
                     and box.element.get('class') == 'sender-fact-value')
        # Measure actual text, not its container: wrapped values must not leave
        # the label stranded across an empty value column.
        assert value.position_y == pytest.approx(label.position_y, abs=.2)
        assert value.position_x - (label.position_x + label.width) == pytest.approx(2 * 96 / 25.4, abs=.2)
        for line in (box for box in fact.descendants() if type(box).__name__ == 'LineBox'):
            assert line.position_x + line.width == pytest.approx(name.content_box_x() + name.width, abs=.2)
            assert line.position_x >= fact.content_box_x() - .2
    pdf_text = ''.join(''.join(page.extract_text().split()) for page in PdfReader(io.BytesIO(doc.write_pdf())).pages)
    for key in ('name', 'phone', 'email', 'web', 'vat_id', 'tax_number'):
        assert ''.join(seller[key].split()) in pdf_text


@pytest.mark.parametrize('font', ['sans', 'serif'])
@pytest.mark.parametrize('layout', ['right', 'row'])
@pytest.mark.parametrize('language', ['de', 'en'])
def test_right_placed_left_aligned_details_share_sender_value_edge(font, layout, language):
    inv = {'number': '2026-001', 'issue_date': '2026-12-05', 'due_date': '2026-12-19',
           'currency': 'EUR', 'language': language, 'tax_treatment': 'de_19', 'order_reference': 'ORDER-123',
           'design': design.DEFAULT | {'font': font, 'details': layout, 'details_align': 'left'}}
    html, _ = render_invoice_preview(SELLER, BUYER | {'reference': 'BUYER-123'}, inv, [])
    doc = HTML(string=html, base_url=str(Path(m.__file__).parent)).render()
    boxes = list(doc.pages[0]._page_box.descendants())
    sender_name = next(box for box in boxes if type(box).__name__ == 'TableCellBox' and box.element.get('class') == 'v name')
    content_class = 'invoice-dates-content' if layout == 'row' else 'invoice-details-content'
    details = next(box for box in boxes if box.element is not None and box.element.get('class') == content_class)
    assert details.content_box_x() == pytest.approx(sender_name.content_box_x(), abs=.1)
    lines = [box for box in details.descendants() if type(box).__name__ == 'LineBox']
    for line in lines:
        assert line.position_x == pytest.approx(sender_name.content_box_x(), abs=.1)
        assert line.position_x + line.width <= sender_name.content_box_x() + sender_name.width + .1


def test_old_templates_keep_text_alignment_defaults_without_extra_rules(client):
    for settings in ({}, {'sender_align': 'right'}, {'details_align': 'left'}, {'compact_align': 'justify'}, {'details_vertical_align': 'bottom'}):
        normalized = design.validate_settings(settings)
        assert normalized['details_line'] == 'none'
    assert design.validate_settings({})['sender_align'] == 'left'
    assert design.validate_settings({})['details_align'] == 'right'
    assert design.validate_settings({})['compact_align'] == 'left'
    assert design.validate_settings({})['details_vertical_align'] == 'top'


@pytest.mark.parametrize('sample', ['short', 'long'])
@pytest.mark.parametrize('language', ['de', 'en'])
def test_extra_preview_details_are_optional_and_do_not_change_invoice_data(client, sample, language):
    from lxml import html as lhtml

    state = client.get('/designs').json
    original_seller = m.SELLER_FILE.read_bytes()
    form = FORM | {'language': language, 'order_reference': 'MY-ORDER', 'design_scope': state['scope'],
                   'design': json.dumps(design.DEFAULT | {'header': 'line', 'details': 'row', 'details_align': 'left'}),
                   'design_sample': sample, 'design_sample_extra': '1'}
    response = client.post('/designs/preview', data=form)
    assert response.status_code == 200
    tree = lhtml.fromstring(response.data)
    left = tree.xpath('//div[@class="invoice-identifiers"]')[0].text_content()
    right = tree.xpath('//div[@class="invoice-dates"]')[0].text_content()
    for value in ('PROJECT-2026-0042', 'ORDER-2026-0187', '2026-042'):
        assert value in left and value not in right
    for value in ('01.11.2026', '30.11.2026'):
        assert value in right
    assert 'MY-ORDER' not in left
    assert tree.xpath('//div[@class="compact-sender"]/@data-inline') == ['false']
    for address in ('An der Alten Musterwerkstatt 123–125, Hinterhaus, 3. Obergeschoss',
                    'Bürgermeister-Friedrich-Wilhelm-Straße 47, Gebäude B, 2. Obergeschoss'):
        assert address in tree.text_content()
    basic = client.post('/designs/preview', data=form | {'design_sample_extra': '0'}).text
    assert 'ORDER-2026-0187' not in basic and 'MY-ORDER' not in basic
    current = client.post('/designs/preview', data=form | {'design_sample': 'current'}).text
    assert 'MY-ORDER' in current and 'ORDER-2026-0187' not in current
    for markup in (basic, current):
        assert 'Musterwerkstatt' not in markup and 'Bürgermeister-Friedrich' not in markup
        assert SELLER['address_line'] in markup
    assert FORM['buyer_address_line'] in current
    assert m.SELLER_FILE.read_bytes() == original_seller
    assert client.get('/designs').json == state
    assert not list(m.OUTPUT_DIR.iterdir())
