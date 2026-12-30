"""Public archive rows and their journal exports describe the same documents."""
import csv
import io
import json

import pytest
from helpers import export_invoice
from lxml import html
from test_issuer_profiles import FORM
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_archive_gross_and_signed_journal_preserve_adjustments(client, fast_generation, profile):
    # 2 x 100, less 10% on the line and 10 on the invoice, plus 19% VAT.
    original = dict(FORM, profile=profile, number="ORIG", quantity="2",
                    item_discount="10", item_discount_type="pct",
                    discount="10", discount_type="abs", prepaid="52.30")
    cancellation = dict(original, number="CANCEL", doc_type="381", correction_source="Invoice_ORIG.pdf")
    corrected = dict(original, number="FIX", doc_type="384", correction_source="Invoice_ORIG.pdf",
                     quantity="3", tax_treatment="de_7")
    foreign = dict(FORM, profile=profile, number="INTL", unit_price="1234.56", currency="GBP",
                   buyer_name="Overseas Studio", buyer_country="GB", buyer_vat_id="GB123456789",
                   tax_treatment="non_eu")
    for fields in (original, cancellation, corrected, foreign):
        assert export_invoice(client, data=fields).status_code == 200

    # Archive amounts are gross face values. Only the journal reverses a
    # cancellation, and its payable column accounts for the prepayment.
    expected = {
        "ORIG": ("380", "", "170.00", "32.30", "202.30", "52.30", "150.00"),
        "CANCEL": ("381", "ORIG", "-170.00", "-32.30", "-202.30", "-52.30", "-150.00"),
        "FIX": ("384", "ORIG", "260.00", "18.20", "278.20", "52.30", "225.90"),
        "INTL": ("380", "", "1234.56", "0.00", "1234.56", "0.00", "1234.56"),
    }
    for language, delimiter in [("de", ";"), ("en", ",")]:
        client.set_cookie("lang", language)
        page = html.fromstring(client.get("/settings/panel?year=all&sort=customer").data)
        rows = page.xpath('//tr[@class="arch-row"]')
        numbers = [row.xpath('.//span[@class="arch-id"]/text()')[0] for row in rows]
        assert sorted(numbers) == sorted(expected)
        entries = [json.loads(row.xpath('.//input[@data-archive-entry and not(@disabled)]/@value')[0])
                   for row in rows]
        selection = page.get_element_by_id("archive-selection")
        exported = client.post(selection.get("action"), json={"entries": entries})
        assert exported.status_code == 200
        assert exported.data == client.get("/export/csv").data
        _, *records = csv.reader(io.StringIO(exported.data.decode("utf-8-sig")), delimiter=delimiter)
        assert [r[0] for r in records] == sorted(expected)
        by_number = {r[0]: r for r in records}
        for number, row in zip(numbers, rows, strict=True):
            record = by_number[number]
            assert record[2] == row.xpath('.//span[@class="arch-name"]/text()')[0]
            assert record[12] == ("GBP" if number == "INTL" else "EUR")
            doc_type, reference, *amounts = expected[number]
            assert record[13:15] == [doc_type, reference]
            if language == "de":
                amounts = [value.replace(".", ",") for value in amounts]
            assert record[7:12] == amounts
            gross = record[9].removeprefix("-")
            if number == "INTL":
                gross = "1.234,56" if language == "de" else "1,234.56"
            assert row.xpath('.//span[@class="arch-amt"]/text()') == [f"{record[12]} {gross}"]
