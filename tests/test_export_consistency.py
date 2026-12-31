"""Editable drafts, saved items and their matching invoice documents."""
import codecs
import io
import json
import subprocess
from decimal import Decimal

import pytest
from helpers import confirmed_post, export_invoice
from lxml import etree, html
from pypdf import PdfReader
from test_invoice_inputs import preserved
from test_invoice_revisions import begin, save
from test_issuer_profiles import FORM, YEAR
from test_issuer_profiles import client as client
from test_xml import make_data

import app
from invoice_validation import normalize_number
from zugferd import build_xml, compute_totals, payment_amounts


def exported_files(profile, path=None):
    if path is None:
        path = next(app.OUTPUT_DIR.glob("*.pdf"))
    pdf = PdfReader(path)
    text = " ".join(pdf.pages[0].extract_text().split())
    raw = path.with_suffix(".xml").read_bytes() if profile == "xrechnung" else pdf.attachments["factur-x.xml"][0]
    return text, etree.fromstring(raw)


@pytest.mark.parametrize("kind", ["380", "386"])
def test_hidden_reference_is_ignored_in_preview_and_new_documents(client, kind):
    fields = dict(FORM, doc_type=kind, ref_number="STALE", ref_date=f"{YEAR}-03-15")
    assert b"STALE" not in client.post("/preview-html", data=fields).data
    assert export_invoice(client, data=fields).status_code == 200
    text, xml = exported_files("en16931")
    assert "STALE" not in text and not xml.xpath("//*[local-name()='InvoiceReferencedDocument']")
    inv = json.loads(next(app.OUTPUT_DIR.glob("*.json")).read_bytes())["invoice"]
    assert inv["ref_number"] is None and inv["ref_date"] is None


@pytest.mark.parametrize("profile,language,prepaid", [
    ("en16931", "de", "0"), ("xrechnung", "en", "15"),
    ("en16931", "de", "15"), ("xrechnung", "en", "0"),
])
def test_cancellation_keeps_reference_and_positive_amount_without_requesting_payment(client, profile, language, prepaid):
    ui_lang = "en" if language == "de" else "de"
    client.set_cookie("lang", ui_lang)
    fields = dict(FORM, doc_type="381", profile=profile, language=language, prepaid=prepaid,
                  ref_number="EXTERNAL-18", ref_date=f"{YEAR}-09-11")
    response = export_invoice(client, data=fields)
    assert response.status_code == 200
    label = html.fromstring(response.data).xpath('string(//tr[@class="grand"]/td[1])')
    assert label == app.translate(ui_lang)["pdf_cancellation_balance" if prepaid != "0" else "pdf_cancellation_amount"]
    text, xml = exported_files(profile)
    strings = app.translate(language)
    assert strings["cancellation_intro"] in text and strings["cancellation_terms"] in text
    assert strings["pdf_cancellation_balance" if prepaid != "0" else "pdf_cancellation_amount"] in text
    for key in ("letter_intro", "pdf_payable_to", "pdf_amount_due", "pdf_due_amount"):
        assert strings[key] not in text
    assert "EXTERNAL-18" in text
    assert not xml.xpath("//*[local-name()='DueDateDateTime']")
    assert strings["cancellation_terms"] in xml.xpath("//*[local-name()='SpecifiedTradePaymentTerms']/*/text()")
    assert xml.xpath("string(//*[local-name()='GrandTotalAmount'])") == "119.00"
    assert xml.xpath("string(//*[local-name()='DuePayableAmount'])") == str(Decimal("119.00") - Decimal(prepaid))
    # Revision derives the final kind and reference from its source, even if
    # a caller omits the kind or supplies a different reference.
    prefix = "Invoice" if language == "en" else "Rechnung"
    editor = begin(client, source=f"{prefix}_{fields['number']}.pdf")
    assert save(client, editor, profile=profile, language=language, note="Custom note", ref_number="OTHER").status_code == 200
    revised, _ = exported_files(profile)
    assert "Custom note" in revised and "EXTERNAL-18" in revised and "OTHER" not in revised
    assert strings["letter_intro"] not in revised and strings["cancellation_terms"] in revised


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
@pytest.mark.parametrize("buyer,order", [("ROUTE  4", "PO 17"), ("ROUTE 4", "PO  17")])
def test_internal_spaces_in_buyer_and_order_references_survive_printing(client, profile, buyer, order):
    fields = dict(FORM, profile=profile, buyer_reference=buyer, order_reference=order)
    assert export_invoice(client, data=fields).status_code == 200
    path, = app.OUTPUT_DIR.glob("*.pdf")
    pdf = PdfReader(path)
    text = pdf.pages[0].extract_text()
    assert buyer in text and order in text
    raw = path.with_suffix(".xml").read_bytes() if profile == "xrechnung" else pdf.attachments["factur-x.xml"][0]
    root = etree.fromstring(raw)
    assert root.findtext(".//{*}BuyerReference") == buyer
    assert root.findtext(".//{*}BuyerOrderReferencedDocument/{*}IssuerAssignedID") == order


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
@pytest.mark.parametrize("preset", ["standard", "editorial-v2"])
def test_internal_spaces_in_invoice_number_survive_printing(client, profile, preset):
    state = {"version": 1, "templates": {}, "assignments": {"default": preset}}
    (app.DATA_DIR / app.invoice_design.FILE_NAME).write_text(json.dumps(state), encoding="utf-8")
    for number in ("A 12", "A  12"):
        fields = dict(FORM, number=number, profile=profile, doc_type="384", ref_number="B  34")
        response = export_invoice(client, data=fields)
        assert response.status_code == 200
        path = app.OUTPUT_DIR / f"Invoice_{number.replace(' ', '_')}.pdf"
        pdf = PdfReader(path)
        text = pdf.pages[0].extract_text()
        assert number in text and "B  34" in text
        raw = path.with_suffix(".xml").read_bytes() if profile == "xrechnung" else pdf.attachments["factur-x.xml"][0]
        assert etree.fromstring(raw).findtext(".//{*}ExchangedDocument/{*}ID") == number


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_null_seller_street_is_not_printed_as_text(client, profile):
    app.save_seller(dict(app.load_seller(), address_line=None))
    fields = dict(FORM, profile=profile)
    preview = client.post("/preview-html", data=fields)
    assert preview.status_code == 200
    assert "None" not in html.fromstring(preview.data).xpath("//body")[0].text_content()
    assert export_invoice(client, data=fields).status_code == 200
    text, xml = exported_files(profile)
    assert "None" not in text and "None" not in "".join(xml.itertext())
    assert app.load_seller()["address_line"] is None


@pytest.mark.parametrize("field", ["description", "unit", "quantity", "unit_price", "item_discount",
                                   "item_discount_type", "item_discount_reason", "item_start", "item_end"])
def test_partial_columns_are_rejected_without_publishing_a_shorter_invoice(client, field):
    fields = dict(FORM, description=["Design", "Layout"], quantity=["1", "1"],
                  unit=["C62", "HUR"], unit_price=["10", "500"])
    fields[field] = fields.get(field, [""])[0]
    errors = preserved(export_invoice(client, data=fields), fields)
    assert any(err["field"] == field and err["index"] == 1 for err in errors)
    assert not list(app.OUTPUT_DIR.glob("*.pdf"))


@pytest.mark.parametrize("field,bad", [("unit_price", "47 EUR"), ("quantity", ""), ("unit_price", "-1"),
                                         ("unit", ""), ("description", "")])
def test_invalid_saved_item_reports_row_and_keeps_previous_template(client, field, bad):
    fields = dict(FORM, description=["Design", "Layout"], quantity=["1", "1"],
                  unit=["C62", "HUR"], unit_price=["10", "500"])
    url = "/customers/items/save"
    saved = confirmed_post(client, url, data=fields)
    assert saved.json["customers"] == app.load_customers()
    before = app.CUSTOMERS_FILE.read_bytes()
    fields[field][1] = bad
    response = confirmed_post(client, url, data=fields)
    assert response.status_code == 422 and response.json["message"]
    assert any(err["field"] == field and err["index"] == 1 for err in response.json["errors"])
    assert app.CUSTOMERS_FILE.read_bytes() == before


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_xml_uses_fixed_point_for_quantities_prices_and_discounts(client, profile):
    data = dict(FORM, profile=profile, description=["A", "B"], unit=["C62", "C62"],
                quantity=["1e3", "10000000"], unit_price=["10000", "0.0000001"], item_discount=["1e-7", "0"])
    assert export_invoice(client, data=data).status_code == 200
    text, xml = exported_files(profile)
    assert "0.0000001 %" in text
    assert xml.xpath("//*[local-name()='BilledQuantity']/text()") == ["1000", "10000000"]
    assert xml.xpath("//*[local-name()='ChargeAmount']/text()") == ["10000", "0.0000001"]
    assert xml.xpath("//*[local-name()='CalculationPercent']/text()") == ["0.0000001"]


@pytest.mark.parametrize("field,value", [("description", "bad\vtext"), ("issue_date", "10000-10-10")])
def test_invalid_xml_or_date_keeps_the_draft(client, field, value):
    fields = dict(FORM, **{field: value})
    preserved(export_invoice(client, data=fields), fields)
    assert not list(app.OUTPUT_DIR.glob("*.pdf"))


def test_upload_treats_xrechnung_identically_with_and_without_bom(client):
    data = make_data()
    data["invoice"]["profile"] = "xrechnung"
    data["buyer"]["reference"] = "ORDER-18"
    xml = build_xml(data)

    def validate(raw):
        with app.app.test_request_context("/validate", method="POST", data={"file": (io.BytesIO(raw), "test.xml")}):
            return app._validate_request()

    original = validate(xml)
    assert original["ok"] and original["sch"]["xrechnung"]
    assert validate(codecs.BOM_UTF8 + xml) == original


def test_browser_matches_decimal_at_cent_boundaries_including_discounts():
    cases = []
    for value in ("1,0049999999", "1.005", "1.0050000001", "1.00499999999999999999999999999"):
        cases.extend([
            dict(items=[dict(qty="1", price=value)]),
            dict(items=[dict(qty=value, price="3")]),
            dict(items=[dict(qty="1", price="100", discVal=value, discType="pct")]),
            dict(items=[dict(qty="1", price="100")], discount=value, discountType="pct"),
            dict(items=[dict(qty="1", price="100")], prepaid=value),
        ])
    cases.append(dict(items=[dict(qty="1e3", price="1.005e-3"), dict(qty="0e-1000000000", price="1")]))
    script = """const calc = require('./static/calc.js');
        console.log(JSON.stringify(JSON.parse(process.argv[1]).map(c => calc.totals({...c, rate: 19}))));"""
    results = json.loads(subprocess.check_output(["node", "-e", script, json.dumps(cases)], text=True))
    for case, actual in zip(cases, results, strict=True):
        items = [dict(quantity=normalize_number(it["qty"]), unit_price=normalize_number(it["price"]),
                      item_discount=normalize_number(it.get("discVal"))) for it in case["items"]]
        rows, net, discount, basis, tax, gross = compute_totals(
            items, Decimal("19"), Decimal(normalize_number(case.get("discount"))), "pct")
        prepaid, due = payment_amounts(gross, normalize_number(case.get("prepaid")))
        assert actual == dict(lines=[float(row["net"]) for row in rows], net=float(net), discount=float(discount),
                              basis=float(basis), tax=float(tax), grand=float(gross), prepaid=float(prepaid), due=float(due))
    assert [results[i]["grand"] for i in (0, 5, 10)] == [1.19, 1.20, 1.20]
