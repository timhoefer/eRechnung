"""The invoice editor and both export profiles use the same local currency list."""
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from helpers import export_invoice
from lxml import html
from test_invoice_inputs import preserved
from test_issuer_profiles import FORM
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app
from invoice_currencies import CURRENCY_CODES, is_currency_code, normalize_currency_code


def test_currency_codes_match_the_bundled_invoice_currency_rule():
    path = Path(__file__).resolve().parents[1] / "schematron" / "EN16931-CII-validation.xslt"
    ns = {"xsl": "http://www.w3.org/1999/XSL/Transform"}
    rule = ET.parse(path).find(".//xsl:template[@match='ram:InvoiceCurrencyCode']/xsl:choose", ns)
    assert rule is not None
    assert rule.findtext(".//xsl:attribute[@name='id']", namespaces=ns) == "BR-CL-04"
    check = rule.find("xsl:when", ns)
    assert check is not None
    codes = re.findall(r"\b[A-Z]{3}\b", check.attrib["test"])
    assert CURRENCY_CODES == tuple(sorted(set(codes)))


def test_currency_normalization_accepts_only_listed_ascii_codes():
    for code in CURRENCY_CODES:
        assert is_currency_code(code)
        assert normalize_currency_code(f" {code.lower()} ") == code
    for value in ("", "ZZZ", "€", "$", "uſd", "USＤ", "USDx", None, ["EUR"]):
        assert not is_currency_code(value)
        assert normalize_currency_code(value) is None


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_unknown_code_is_rejected_even_without_xml_validation(client, fast_generation, profile):
    fields = dict(FORM, profile=profile, currency="ZZZ")
    preview = client.post("/preview-html", data=fields)
    assert preview.status_code == 200
    text = " ".join(" ".join(html.fromstring(preview.data).itertext()).split())
    assert "Total due ? 119.00" in text and "ZZZ" not in text
    assert client.post("/preview", data=fields).status_code == 422
    errors = preserved(export_invoice(client, data=fields), fields)
    assert [(error["field"], error["key"]) for error in errors] == [
        ("currency", "input_currency_invalid"),
    ]
    assert not list(app.OUTPUT_DIR.iterdir())
