"""Keep PDF payment totals and XML BT-113/BT-115 identical at rounding boundaries."""
from decimal import Decimal

import pytest
from lxml import etree, html
from test_xml import make_data

from invoice_core import render_invoice_preview
from zugferd import build_xml, fmt_money, payment_amounts


@pytest.mark.parametrize('entered,prepaid,due', [
    (None, '0', '238'), ('', '0', '238'), ('invalid', '0', '238'),
    ('NaN', '0', '238'), ('-20', '0', '238'), ('0', '0', '238'),
    ('100', '100', '138'), ('100.004', '100', '138'),
    ('100.005', '100.01', '137.99'), ('238', '238', '0'), ('999', '238', '0'),
])
@pytest.mark.parametrize('language', ['de', 'en'])
def test_payment_totals_match_in_pdf_template_and_xml(entered, prepaid, due, language):
    expected_prepaid, expected_due = Decimal(prepaid), Decimal(due)
    data = make_data()
    data['invoice'].update(prepaid=entered, language=language)
    markup, totals = render_invoice_preview(data['seller'], data['buyer'], data['invoice'], data['items'])
    assert totals[4] == Decimal('238')
    assert payment_amounts(totals[4], entered) == (expected_prepaid, expected_due)
    page = html.fromstring(markup)
    assert page.xpath('//div[@class="grand"]/span[@class="amt"]/text()') == [
        'EUR ' + fmt_money(expected_due, language)]
    root = etree.fromstring(build_xml(data))
    amount = root.xpath('//*[local-name()="DuePayableAmount"]/text()')
    assert len(amount) == 1 and Decimal(amount[0]) == expected_due
    advance = root.xpath('//*[local-name()="TotalPrepaidAmount"]/text()')
    assert [Decimal(value) for value in advance] == ([expected_prepaid] if expected_prepaid else [])


def test_zero_invoice_never_acquires_a_negative_balance():
    assert payment_amounts(Decimal('0.00'), '100') == (Decimal('0'), Decimal('0'))
