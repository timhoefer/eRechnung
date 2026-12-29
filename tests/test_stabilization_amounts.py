"""Compare both calculators and exported amounts against exact rational arithmetic."""

import json
import subprocess
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from random import Random

import pytest
from lxml import etree
from test_issuer_profiles import FORM
from test_xml import make_data
from werkzeug.datastructures import MultiDict

from invoice_validation import validate_invoice_inputs
from zugferd import build_xml, compute_totals, payment_amounts


def _cents(amount):
    # All inputs to this step are nonnegative. No decimal context or float rounding.
    return int(amount * 100 + Fraction(1, 2))


def _allowance(base_cents, value, mode):
    amount = max(Fraction(value), 0)
    if mode == "pct":
        amount *= Fraction(base_cents, 10_000)  # cents × percent -> currency units
    return min(base_cents, _cents(amount))


def _reference(items, rate, discount, discount_type, prepaid):
    """Round each position before its allowance, then tax the discounted subtotal."""
    lines = []
    for row in items:
        qty = max(Fraction(row["quantity"]), 0)
        price = max(Fraction(row["unit_price"]), 0)
        gross = _cents(qty * price)
        lines.append(gross - _allowance(gross, row["item_discount"], row["item_discount_type"]))
    net = sum(lines)
    reduction = _allowance(net, discount, discount_type)
    basis = net - reduction
    tax = _cents(Fraction(basis * rate, 10_000))
    grand = basis + tax
    paid = _allowance(grand, prepaid, "abs")
    return dict(lines=lines, net=net, discount=reduction, basis=basis, tax=tax,
                grand=grand, prepaid=paid, due=grand - paid)


def _server(items, rate, discount, discount_type, prepaid):
    rows, net, reduction, basis, tax, gross = compute_totals(items, Decimal(rate), discount, discount_type)
    paid, due = payment_amounts(gross, prepaid)
    return dict(lines=[row["net"] * 100 for row in rows], net=net * 100, discount=reduction * 100,
                basis=basis * 100, tax=tax * 100, grand=gross * 100, prepaid=paid * 100, due=due * 100)


def _editor(cases):
    # One Node invocation per batch. Do not lose large integer cents through JS Number.
    script = """
        const {totalsCents} = require('./static/calc.js');
        const cases = JSON.parse(require('fs').readFileSync(0, 'utf8'));
        const results = cases.map(c => totalsCents({
            ...c, discountType: c.discount_type,
            items: c.items.map(i => ({
                qty: i.quantity, price: i.unit_price,
                discVal: i.item_discount, discType: i.item_discount_type
            }))
        }));
        process.stdout.write(JSON.stringify(results, (_, v) => typeof v === 'bigint' ? String(v) : v));
    """
    result = subprocess.check_output(["node", "-e", script], input=json.dumps(cases),
                                     cwd=Path(__file__).resolve().parents[1], text=True)
    for totals in json.loads(result):
        yield {key: list(map(int, value)) if key == "lines" else int(value) for key, value in totals.items()}


def _cases(rate):
    rng = Random(1700 + rate)
    edges = ("0", "1e-12", "0.00499999999999999999999999999999999", "0.005",
             "0.0050000000000000000001", "1.005", "2.675", "99.999", "100", "100.01", "1e12")

    def amount():
        if rng.randrange(2):
            return rng.choice(edges)
        return f"{rng.randrange(500)}.{rng.randrange(100_000):05d}"

    for _ in range(2048):
        items = [dict(quantity=amount(), unit_price=amount(), item_discount=amount(),
                      item_discount_type=rng.choice(("pct", "abs")))
                 for _ in range(rng.randint(1, 6))]
        yield dict(items=items, rate=rate, discount=amount(), discount_type=rng.choice(("pct", "abs")),
                   prepaid=amount())


@pytest.mark.parametrize("rate", [0, 7, 19])
def test_generated_totals_match_independent_cent_calculation(rate):
    cases = list(_cases(rate))
    for index, (case, editor) in enumerate(zip(cases, _editor(cases), strict=True)):
        expected = _reference(**case)
        assert _server(**case) == expected, (index, case)
        assert editor == expected, (index, case)


@pytest.mark.parametrize("field", ["quantity", "unit_price", "item_discount", "discount", "prepaid"])
def test_negative_subcent_input_is_rejected_before_it_can_round_to_zero(field):
    # Even though the negative value would round away, the export must flag its actual field.
    form = MultiDict(FORM | {field: "-0.000000000001"})
    result = validate_invoice_inputs(form)
    assert not result.items
    assert [error["field"] for error in result.errors] == [field]


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
@pytest.mark.parametrize("treatment,rate,category,currency,country,vat_id", [
    ("de_19", 19, "S", "EUR", "DE", ""),
    ("de_7", 7, "S", "EUR", "DE", ""),
    ("kleinunternehmer", 0, "E", "EUR", "DE", ""),
    ("eu_reverse", 0, "AE", "SEK", "SE", "SE123456789001"),
    ("non_eu", 0, "AE", "GBP", "GB", "GB123456789"),
    ("non_eu_g", 0, "G", "USD", "US", ""),
])
def test_exported_totals_match_reference(profile, treatment, rate, category, currency, country, vat_id):
    data = make_data()
    data["buyer"].update(reference="TEST-170", country=country, vat_id=vat_id)
    data["invoice"].update(profile=profile, tax_treatment=treatment, currency=currency,
                           discount="7.5", discount_type="pct", prepaid="5.005")
    item = data["items"][0]
    data["items"] = [
        dict(item, quantity="3", unit_price="15.045", item_discount="2.5"),
        dict(item, quantity="1.25", unit_price="2.676", item_discount="0.105", item_discount_type="abs"),
    ]
    expected = _reference(data["items"], rate, "7.5", "pct", "5.005")
    root = etree.fromstring(build_xml(data))
    lines = root.findall(".//{*}SpecifiedTradeSettlementLineMonetarySummation/{*}LineTotalAmount")
    assert [Fraction(line.text) * 100 for line in lines] == expected["lines"]
    header = root.find(".//{*}ApplicableHeaderTradeSettlement")
    assert header.findtext("{*}InvoiceCurrencyCode") == currency
    tax = header.find("{*}ApplicableTradeTax")
    assert tax.findtext("{*}CategoryCode") == category
    assert Fraction(tax.findtext("{*}RateApplicablePercent")) == rate
    assert Fraction(tax.findtext("{*}CalculatedAmount")) * 100 == expected["tax"]
    totals = header.find("{*}SpecifiedTradeSettlementHeaderMonetarySummation")
    assert totals.find("{*}TaxTotalAmount").get("currencyID") == currency
    for tag, key in [
        ("LineTotalAmount", "net"), ("AllowanceTotalAmount", "discount"),
        ("TaxBasisTotalAmount", "basis"), ("TaxTotalAmount", "tax"), ("GrandTotalAmount", "grand"),
        ("TotalPrepaidAmount", "prepaid"), ("DuePayableAmount", "due"),
    ]:
        assert Fraction(totals.findtext("{*}" + tag)) * 100 == expected[key], tag
