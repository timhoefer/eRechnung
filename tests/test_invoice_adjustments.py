"""Invoice adjustments retain the entered precision while documents show applied amounts."""
import json
import re

import pytest
from helpers import export_invoice
from lxml import html
from test_export_consistency import exported_files
from test_invoice_integration import native_dependencies as native_dependencies
from test_issuer_profiles import FORM, YEAR
from test_issuer_profiles import client as client

import app


@pytest.mark.parametrize("profile,changes,normalized,totals", [
    pytest.param("en16931", dict(discount_type="abs", discount=" 13,005 ", prepaid=" 22,005 "),
                 ("abs", "13.005", "22.005"),
                 ("13.01", "186.99", "35.53", "222.52", "22.01", "200.51"), id="absolute-half-cent"),
    pytest.param("xrechnung", dict(discount_type="pct", discount="12,5025", prepaid="7,005",
                                   doc_type="381", ref_number="ORIG-1", ref_date=f"{YEAR}-09-11"),
                 ("pct", "12.5025", "7.005"),
                 ("25.01", "174.99", "33.25", "208.24", "7.01", "201.23"), id="percent-cancellation"),
    pytest.param("xrechnung", dict(discount="12,50", prepaid="1.234,56"),
                 ("pct", "12.50", "1234.56"),
                 ("25.00", "175.00", "33.25", "208.25", "208.25", "0.00"), id="legacy-percent-capped-prepaid"),
    pytest.param("en16931", dict(discount_type="abs", discount="1.234,56", prepaid="5,00"),
                 ("abs", "1234.56", "5.00"),
                 ("200.00", "0.00", "0.00", "0.00", None, "0.00"), id="capped-discount-no-prepaid"),
])
def test_adjustments_in_preview_and_archive(client, profile, changes, normalized, totals):
    fields = dict(FORM, profile=profile, unit_price="200", discount_reason=" Loyalty ",
                  prepaid_ref=" ADV-1 ", **changes)
    preview = client.post("/preview-html", data=fields)
    assert preview.status_code == 200
    page = html.fromstring(preview.data)
    assert export_invoice(client, data=fields).status_code == 200
    text, xml = exported_files(profile)
    invoice = json.loads(next(app.OUTPUT_DIR.glob("*.json")).read_bytes())["invoice"]
    assert (invoice["discount_type"], invoice["discount"], invoice["prepaid"]) == normalized
    assert (invoice["discount_reason"], invoice["prepaid_ref"]) == ("Loyalty", "ADV-1")

    summary = xml.find(".//{*}SpecifiedTradeSettlementHeaderMonetarySummation")
    tags = ("AllowanceTotalAmount", "TaxBasisTotalAmount", "TaxTotalAmount",
            "GrandTotalAmount", "TotalPrepaidAmount", "DuePayableAmount")
    assert tuple(summary.findtext("{*}" + tag) for tag in tags) == totals

    discount, net, vat, gross, prepaid, due = totals
    expected = ["EUR 200.00", f"− EUR {discount}", f"EUR {net}", f"EUR {vat}"]
    if prepaid:
        expected.extend([f"EUR {gross}", f"− EUR {prepaid}"])
    expected.append(f"EUR {due}")
    assert page.xpath('//div[@class="totals"]//span[@class="amt"]/text()') == expected
    assert re.findall(r"(?:− )?EUR \d+\.\d{2}", text)[-len(expected):] == expected
