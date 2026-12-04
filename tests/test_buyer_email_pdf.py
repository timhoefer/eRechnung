"""Optional recipient email must be visible in the invoice, not just its XML."""
import io
import os

import pytest
from lxml import etree, html
from pypdf import PdfReader
from test_xml import make_data

from invoice_core import render_invoice_preview
from zugferd import build_xml, render_html_pdf


@pytest.mark.parametrize("language,label", [("de", "E-Mail"), ("en", "Email")])
@pytest.mark.parametrize("email", [None, "", "accounts@example.com", "<b>accounts</b>@example.com"])
def test_preview_only_shows_provided_buyer_email_as_text(language, label, email):
    data = make_data()
    data["invoice"]["language"] = language
    data["buyer"]["email"] = email
    markup, _ = render_invoice_preview(data["seller"], data["buyer"], data["invoice"], data["items"])
    recipient = html.fromstring(markup).xpath('//div[@class="recipient"]')[0]
    emails = recipient.xpath('./div[@class="email"]')
    assert [element.text_content() for element in emails] == ([f"{label}: {email}"] if email else [])
    assert not recipient.xpath('.//b')
    assert data["seller"]["email"] not in recipient.text_content()


@pytest.mark.parametrize("language", ["de", "en"])
@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_exported_pdf_and_xml_contain_the_same_buyer_email(language, profile):
    try:
        import weasyprint  # noqa: F401
    except (ImportError, OSError) as exc:
        if os.environ.get("ERECHNUNG_REQUIRE_INTEGRATION") == "1":
            pytest.fail(f"PDF dependency unavailable: {exc}")
        pytest.skip(f"PDF dependency unavailable: {exc}")
    data = make_data()
    email = "accounts-payable@example.com"
    data["buyer"].update(email=email, reference="04011000-12345-67")
    data["invoice"].update(language=language, profile=profile)
    markup, _ = render_invoice_preview(data["seller"], data["buyer"], data["invoice"], data["items"])
    reader = PdfReader(io.BytesIO(render_html_pdf(markup)))
    text = "\n".join(page.extract_text() for page in reader.pages)
    label = "E-Mail" if language == "de" else "Email"
    assert f"{label}: {email}" in text
    root = etree.fromstring(build_xml(data))
    assert root.xpath('//*[local-name()="BuyerTradeParty"]'
                      '/*[local-name()="URIUniversalCommunication"]'
                      '/*[local-name()="URIID"][@schemeID="EM"]/text()') == [email]
