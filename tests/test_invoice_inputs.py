"""Export regressions: reject ambiguous input, retain drafts, publish only reviewed data."""
import json
import re
import subprocess
from collections import Counter

import pytest
from helpers import export_invoice
from lxml import etree
from pypdf import PdfReader
from test_invoice_revisions import SOURCE, begin, files, save
from test_issuer_profiles import FORM, YEAR
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation
from werkzeug.datastructures import MultiDict

import app as appmod
from invoice_validation import input_number, validate_invoice_inputs


def injected(response, name):
    match = re.search(rf'window\.{name} = (.*?);\n', response.get_data(as_text=True))
    assert match
    return json.loads(match[1])


def preserved(response, fields):
    assert response.status_code == 422
    restored = injected(response, 'SUBMITTED_FORM')
    for key, value in fields.items():
        assert restored[key] == (value if isinstance(value, list) else [value])
    return injected(response, 'FORM_ERRORS')


@pytest.mark.parametrize("changes,expected,error_fields", [
    ({}, ("0", "pct", "0"), []),
    (dict(discount="", discount_type="unknown", prepaid=" "), ("0", "pct", "0"), []),
    (dict(discount="0,00", discount_type="abs", prepaid="1,2300e+1"), ("0.00", "abs", "1.2300e+1"), []),
    (dict(discount="10", discount_type=""), ("10", "pct", "0"), []),
    (dict(discount="10", discount_type=["abs", "abs"]), ("10", "abs", "0"), []),
    (dict(discount="10", discount_type=["", "pct"]), ("10", "pct", "0"), []),
    (dict(discount="0", discount_type=["abs", "pct"]), ("0", "abs", "0"), []),
    (dict(discount="10", discount_type="unknown"), ("10", "pct", "0"), ["discount_type"]),
    (dict(discount="10 %", discount_type="unknown", prepaid="1e309"),
     ("0", "pct", "0"), ["discount", "prepaid"]),
    (dict(discount="-1,50", discount_type="unknown", prepaid="-5"),
     ("-1.50", "pct", "-5"), ["discount", "discount_type", "prepaid"]),
])
def test_preview_keeps_editable_amounts_and_export_checks_original_values(client, changes, expected, error_fields):
    fields = dict(FORM, discount_reason="  ", prepaid_ref="  ADV-1  ", **changes)
    form = MultiDict(fields)
    with appmod.app.test_request_context("/preview-html"):
        data, _, _ = appmod._assemble(form)
    inv = data["invoice"]
    assert (inv["discount"], inv["discount_type"], inv["prepaid"]) == expected
    assert (inv["discount_reason"], inv["prepaid_ref"]) == (None, "ADV-1")

    result = validate_invoice_inputs(form)
    assert [error["field"] for error in result.errors] == error_fields
    assert form == MultiDict(fields)
    if error_fields:
        assert result.header is None
        errors = preserved(export_invoice(client, data=fields), fields)
        assert [error["field"] for error in errors] == error_fields
        assert not list(appmod.OUTPUT_DIR.iterdir())


@pytest.mark.parametrize("modes", [["abs", "pct"], ["pct", "abs"], ["", "abs"], ["pct", "unknown"]])
def test_conflicting_document_discount_modes_keep_draft_without_export(client, modes):
    fields = dict(FORM, discount="10", discount_type=modes, discount_reason="Loyalty")
    errors = preserved(export_invoice(client, data=fields), fields)
    assert [(e["field"], e["index"], e["key"]) for e in errors] == [
        ("discount_type", 0, "input_option_invalid"),
    ]
    assert not list(appmod.OUTPUT_DIR.iterdir())


@pytest.mark.parametrize("preview", [True, False])
def test_assembly_reads_each_adjustment_once_and_uses_the_checked_values(client, preview):
    fields = dict(discount=" 1,005 ", discount_type="abs", discount_reason=" Loyalty ",
                  prepaid="1,234e+1", prepaid_ref=" ADV-1 ")
    reads = Counter()

    class TrackedForm(MultiDict):
        def get(self, key, *args, **kwargs):
            if key in fields:
                reads[key] += 1
            return super().get(key, *args, **kwargs)

        def getlist(self, key, *args, **kwargs):
            if key in fields:
                reads[key] += 1
            return super().getlist(key, *args, **kwargs)

    form = TrackedForm(FORM | fields)
    inputs = None
    if not preview:
        inputs = validate_invoice_inputs(form)
        assert not inputs.errors
        # A later form read would silently substitute unchecked values.
        for field in fields:
            form[field] = "changed"
    with appmod.app.test_request_context("/"):
        data, _, _ = appmod._assemble(form, inputs=inputs)
    assert reads == {key: 1 for key in fields}
    assert {key: data["invoice"][key] for key in fields} == dict(
        discount="1.005", discount_type="abs", discount_reason="Loyalty",
        prepaid="1.234e+1", prepaid_ref="ADV-1")


def test_customer_items_and_failed_checks_cannot_supply_an_invoice_for_export(client):
    form = MultiDict(dict(FORM, discount="12 EUR", prepaid="invalid"))
    customer = validate_invoice_inputs(form, items_only=True)
    failed = validate_invoice_inputs(form)
    assert customer.items and not customer.errors
    assert failed.errors and not failed.items
    for inputs in (customer, failed):
        assert inputs.header is None
        with pytest.raises(ValueError, match="validated invoice inputs"):
            appmod._assemble(form, inputs=inputs)


@pytest.mark.parametrize('field', ['quantity', 'unit_price', 'item_discount', 'discount', 'prepaid'])
@pytest.mark.parametrize('value', ['100 EUR', '100 €', '1 000,00', 'NaN', 'Infinity', '1e999', '1.2.3', '1,200.00', '-10', '1e100', '1e13', '1e-1000000000'])
def test_invalid_numbers_never_publish_or_change_customer_or_counter(client, field, value):
    before = appmod.SELLER_FILE.read_bytes()
    fields = dict(FORM, **{field: value}, order_reference='PO-123', note='Keep this draft')
    errors = preserved(export_invoice(client, data=fields), fields)
    assert any(e['field'] == field and e['index'] == 0 for e in errors)
    assert appmod.SELLER_FILE.read_bytes() == before
    assert not appmod.CUSTOMERS_FILE.exists()
    assert not list(appmod.OUTPUT_DIR.iterdir())


@pytest.mark.parametrize('second', [
    {'unit_price': '200'}, {'quantity': '2'}, {'quantity': '0'},
    {'item_discount': '10'}, {'item_discount_reason': 'Discount'},
    {'item_start': '2026-09-01', 'item_end': '2026-09-30'},
])
def test_nonempty_line_without_description_is_not_discarded(client, second):
    fields = dict(FORM)
    defaults = dict(description='', quantity='1', unit_price='0', unit='HUR',
                    item_discount='0', item_discount_reason='', item_start='', item_end='')
    fields.update({key: [FORM.get(key, ''), value] for key, value in (defaults | second).items()})
    errors = preserved(export_invoice(client, data=fields), fields)
    assert any(e['field'] == 'description' and e['index'] == 1 for e in errors)
    assert not list(appmod.OUTPUT_DIR.iterdir())


@pytest.mark.parametrize('start,end', [('2026-09-01', ''), ('', '2026-09-30'),
                                      ('2026-09-30', '2026-09-01')])
@pytest.mark.parametrize('prefix', ['service', 'item'])
def test_partial_or_reversed_period_does_not_export(client, prefix, start, end):
    fields = dict(FORM, **{prefix + '_start': start, prefix + '_end': end})
    errors = preserved(export_invoice(client, data=fields), fields)
    assert any(e['field'].startswith(prefix + '_') for e in errors)
    assert not list(appmod.OUTPUT_DIR.iterdir())


@pytest.mark.parametrize('missing', ['phone', 'email'])
def test_xrechnung_missing_seller_contact_keeps_complete_draft(client, missing):
    seller = json.loads(appmod.SELLER_FILE.read_text())
    seller.pop(missing)
    appmod.SELLER_FILE.write_text(json.dumps(seller))
    fields = dict(FORM, profile='xrechnung', note='Keep me', order_reference='PO-123')
    errors = preserved(export_invoice(client, data=fields), fields)
    assert any(e['field'] == missing for e in errors)
    assert not list(appmod.OUTPUT_DIR.iterdir())


@pytest.mark.parametrize('updates', [
    {'description': ''}, {'tax_treatment': 'eu_reverse', 'buyer_vat_id': ''},
    {'doc_type': '384', 'ref_number': ''}, {'profile': 'xrechnung', 'buyer_reference': ''},
])
def test_other_export_prerequisites_keep_draft(client, updates):
    fields = dict(FORM, note='Retain all entered data', order_reference='PO-19', **updates)
    assert preserved(export_invoice(client, data=fields), fields)


@pytest.mark.parametrize('revision', [False, True])
def test_rejected_adjustment_keeps_original_and_editing_context(client, fast_generation, revision):
    assert export_invoice(client, data=FORM).status_code == 200
    before = files(appmod.DATA_DIR)
    if revision:
        url = begin(client)
        response = save(client, url, unit_price='100 EUR', order_reference='KEEP')
    else:
        response = export_invoice(client, data=dict(FORM, number=f'{YEAR}-012', doc_type='384',
            correction_source=SOURCE, unit_price='100 EUR', order_reference='KEEP'))
    assert response.status_code == 422
    draft = injected(response, 'SUBMITTED_FORM')
    assert draft['unit_price'] == ['100 EUR'] and draft['order_reference'] == ['KEEP']
    assert draft['revision_ticket' if revision else 'correction_source'][0]
    assert files(appmod.DATA_DIR) == before
    if revision:
        assert save(client, url, unit_price='101', order_reference='KEEP').status_code == 200


@pytest.mark.parametrize('prefix', ['service', 'item'])
@pytest.mark.parametrize('profile', ['en16931', 'xrechnung'])
def test_corrected_input_exports_matching_pdf_and_xml_with_blank_unused_row(client, prefix, profile):
    fields = dict(FORM, profile=profile, unit_price='100 EUR', order_reference='KEEP',
                  **{prefix + '_start': f'{YEAR}-09-01', prefix + '_end': f'{YEAR}-09-30'})
    preserved(export_invoice(client, data=fields), fields)
    fields.update(description=['Design', ''], quantity=['1', '1'], unit=['C62', 'HUR'],
                  unit_price=['1.234,56', '0'])
    response = export_invoice(client, data=fields)
    assert response.status_code == 200
    path = next(appmod.OUTPUT_DIR.glob('*.pdf'))
    pdf = PdfReader(path)
    text = '\n'.join(page.extract_text() for page in pdf.pages)
    assert f'01.09.{YEAR}' in text and f'30.09.{YEAR}' in text
    xml = path.with_suffix('.xml').read_bytes() if profile == 'xrechnung' else pdf.attachments['factur-x.xml'][0]
    root = etree.fromstring(xml)
    assert root.xpath('string(//*[local-name()="GrandTotalAmount"])') == '1469.13'
    assert len(root.xpath('//*[local-name()="IncludedSupplyChainTradeLineItem"]')) == 1
    assert root.xpath('string(//*[local-name()="ActualDeliverySupplyChainEvent"]//*[local-name()="DateTimeString"])') == f'{YEAR}0930'
    assert json.loads(appmod.SELLER_FILE.read_text())['last_invoice_number'] == FORM['number']


def test_browser_and_server_accept_the_same_numeric_notation():
    values = ['100 EUR', '100 €', '1 000,00', '1_000', 'NaN', 'Infinity', '1e309', '0x10',
              '1,200.00', '1.2.3', '12,', ',5', '.5', '0', '', '1.234,56', '1.234.567', '1e9', '-2',
              '9.99999999999999999e-13', '1e-12', '-1.000e+12', '1000000000000.00001',
              '0e-1000000000', '0e9999999999999999999999999']
    # Numeric input may be pasted with Unicode spaces or invisible non-space characters.
    for char in '\t\n\r\x1c\x1d\x1e\x1f \x85\xa0\u1680\u2007\u2028\u2029\u202f\u205f\u3000\ufeff\u200b':
        values.extend([char, f'{char}0', f'12{char}', f'{char}12,50{char}', f'1{char}2'])
    js = "const c=require('./static/calc.js'); console.log(JSON.stringify(JSON.parse(process.argv[1]).map(c.parseNumber)));"
    actual = json.loads(subprocess.check_output(['node', '-e', js, json.dumps(values)], text=True))
    for value, result in zip(values, actual, strict=True):
        parsed = input_number(value)
        assert result == (float(parsed) if parsed is not None else None), repr(value)


@pytest.mark.parametrize("endpoint", ["/preview-html", "/preview", "/preview-pdf", "/designs/preview", "/generate"])
def test_totals_outside_numeric_range_never_publish_or_lose_the_draft(client, endpoint):
    fields = dict(FORM, description=["Design"] * 85, quantity=["1e12"] * 85,
                  unit_price=["1e12"] * 85, unit=["C62"] * 85)
    if endpoint == "/designs/preview":
        fields.update(design_scope=appmod.issuer_scope(), design=json.dumps(appmod.invoice_design.BUNDLED["standard"]))
    before = appmod.SELLER_FILE.read_bytes()
    assert not validate_invoice_inputs(MultiDict(fields)).errors
    message = appmod.translate("de")["input_number_range"]
    if endpoint == "/generate":
        errors = preserved(export_invoice(client, data=fields), fields)
        assert any(e["field"] == "unit_price" and e["message"] == message for e in errors)
    else:
        response = client.post(endpoint, data=fields)
        assert response.status_code in {400, 422}
        if endpoint == "/preview":
            assert response.status_code == 422 and response.text == message
    assert not list(appmod.OUTPUT_DIR.iterdir())
    assert appmod.SELLER_FILE.read_bytes() == before


def test_embedded_xml_preview_reports_a_stale_design_as_a_preview_conflict(client):
    response = client.post("/preview", data=dict(FORM, design_revision="outdated"))
    assert response.status_code == 409
    assert response.json == {"error": appmod.translate("de")["design_conflict"]}


def test_invalid_price_does_not_hide_a_concurrent_issuer_change(client):
    fields = dict(FORM, unit_price='100 EUR', seller_revision='stale')
    response = client.post('/generate', data=fields)
    assert response.status_code == 409
    assert injected(response, 'SUBMITTED_FORM')['unit_price'] == ['100 EUR']
    assert not list(appmod.OUTPUT_DIR.iterdir())
