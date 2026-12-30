"""The export screen must explain the same payable amount as the invoice XML."""
from decimal import Decimal

import pytest
from helpers import configure_test_store, export_invoice, pdf_with_xml
from lxml import etree, html
from test_xml import make_data

import app as appmod
import invoice_generation
import zugferd
from zugferd import extract_xml_from_pdf, fmt_money


@pytest.fixture
def client(tmp_path, monkeypatch):
    configure_test_store(monkeypatch, tmp_path)
    appmod.save_seller(make_data()["seller"])
    # Keep the route matrix fast; the integration suite covers real PDF output.
    monkeypatch.setattr(invoice_generation, "build_pdf", lambda markup, xml: pdf_with_xml(xml))
    monkeypatch.setattr(zugferd, "_run_schematron", lambda path, xml: ([], []))
    return appmod.app.test_client()


@pytest.mark.parametrize("language", ["de", "en"])
@pytest.mark.parametrize("changes,amounts", [
    pytest.param({}, (250, 0, 250, "47.50", "297.50", 0, "297.50"), id="plain"),
    pytest.param({"discount": "10", "discount_type": "pct"},
                 (250, 25, 225, "42.75", "267.75", 0, "267.75"), id="percent-discount"),
    pytest.param({"discount": "25", "discount_type": "abs"},
                 (250, 25, 225, "42.75", "267.75", 0, "267.75"), id="absolute-discount"),
    pytest.param({"prepaid": "50"}, (250, 0, 250, "47.50", "297.50", 50, "247.50"), id="prepaid"),
    pytest.param({"discount": "10", "discount_type": "pct", "prepaid": "50"},
                 (250, 25, 225, "42.75", "267.75", 50, "217.75"), id="reported-case"),
    pytest.param({"prepaid": "297.50"}, (250, 0, 250, "47.50", "297.50", "297.50", 0), id="fully-paid"),
    pytest.param({"prepaid": "999"}, (250, 0, 250, "47.50", "297.50", "297.50", 0), id="capped-prepaid"),
    pytest.param({"prepaid": "50.005"},
                 (250, 0, 250, "47.50", "297.50", "50.01", "247.49"), id="rounded-prepaid"),
    pytest.param({"discount": "100", "discount_type": "pct", "prepaid": "50"},
                 (250, 250, 0, 0, 0, 0, 0), id="fully-discounted"),
    pytest.param({"item_discount": ["10", "0"], "discount": "10", "discount_type": "pct", "prepaid": "50"},
                 (230, 23, 207, "39.33", "246.33", 50, "196.33"), id="line-and-overall-discount"),
])
def test_result_amounts_match_exported_xml(client, language, changes, amounts):
    client.set_cookie("lang", language)
    form = {
        "number": "SUMMARY-1", "issue_date": "2026-12-04", "currency": "EUR",
        "buyer_name": "Testkunde Alpha", "buyer_country": "DE", "buyer_city": "Berlin",
        "buyer_address_line": "Teststr. 2", "buyer_postcode": "10115",
        "description": ["Test", "Anfahrt"], "quantity": ["2", "1"],
        "unit": ["HUR", "C62"], "unit_price": ["100", "50"],
        "tax_treatment": "de_19", "language": "en" if language == "de" else "de",
        "discount_reason": "Treue <b>&</b>", "prepaid_ref": "ADV-1 <b>&</b>",
        **changes,
    }
    response = export_invoice(client, data=form)
    assert response.status_code == 200
    page = html.fromstring(response.data)
    summary = page.xpath('//table[@class="summary"]')[0]
    rows = [(row[0].text_content(), row[1].text_content()) for row in summary.xpath('.//tr')]
    t = appmod.translate(language)
    line, discount, net, vat, gross, prepaid, due = map(lambda value: Decimal(str(value)), amounts)

    def money(amount):
        return fmt_money(amount, language) + " EUR"

    expected = [(t["treatment_label"], rows[0][1])]
    if discount:
        expected += [(t["pdf_subtotal"], money(line)),
                     (t["pdf_discount"] + " (Treue <b>&</b>)", "− " + money(discount))]
    expected += [(t["net"], money(net)), (t["vat"], money(vat))]
    if prepaid:
        expected += [(t["pdf_gross_total"], money(gross)),
                     (t["pdf_prepaid"] + " (ADV-1 <b>&</b>)", "− " + money(prepaid)),
                     (t["pdf_due_amount"], money(due))]
    else:
        expected += [(t["total"], money(due))]
    assert rows == expected
    assert summary.xpath('.//tr[@class="grand"]/td[2]/text()') == [money(due)]
    assert not summary.xpath('.//b')  # Optional reasons and references remain text.

    prefix = "Invoice" if form["language"] == "en" else "Rechnung"
    xml = extract_xml_from_pdf((appmod.OUTPUT_DIR / f"{prefix}_SUMMARY-1.pdf").read_bytes())
    root = etree.fromstring(xml)
    for tag, amount in [("LineTotalAmount", line), ("AllowanceTotalAmount", discount),
                        ("TaxBasisTotalAmount", net), ("TaxTotalAmount", vat),
                        ("GrandTotalAmount", gross), ("TotalPrepaidAmount", prepaid),
                        ("DuePayableAmount", due)]:
        values = root.xpath('//*[local-name()="SpecifiedTradeSettlementHeaderMonetarySummation"]'
                            f'/*[local-name()="{tag}"]/text()')
        assert [Decimal(value) for value in values] == ([] if tag == "TotalPrepaidAmount" and not prepaid else [amount])
