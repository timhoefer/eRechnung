"""Dates and payment terms must agree in the editor and archived documents."""
import json

import pytest
from helpers import export_invoice
from lxml import html
from test_export_consistency import exported_files
from test_invoice_integration import native_dependencies as native_dependencies
from test_issuer_profiles import FORM
from test_issuer_profiles import client as client

import app


def invoice_documents(client, **changes):
    fields = FORM | {"issue_date": "2024-02-29", "buyer_payment_term_days": "30"} | changes
    preview = client.post("/preview-html", data=fields)
    assert preview.status_code == 200
    assert export_invoice(client, data=fields).status_code == 200
    pdf, xml = exported_files(fields["profile"])
    invoice = json.loads(next(app.OUTPUT_DIR.glob("*.json")).read_bytes())["invoice"]
    texts = (" ".join(html.fromstring(preview.data).text_content().split()), pdf)
    assert invoice["issue_date"] == "2024-02-29"
    assert xml.findtext(".//{*}ExchangedDocument/{*}IssueDateTime/{*}DateTimeString") == "20240229"
    assert xml.findtext(".//{*}SpecifiedTradePaymentTerms/{*}Description") == invoice["payment_terms"]
    for text in texts:
        assert "29.02.2024" in text
        assert invoice["payment_terms"] in text
    return texts, xml, invoice


@pytest.mark.parametrize("kind,language,due,printed_due,terms", [
    ("380", "de", "2024-02-29", "Fällig: 29.02.2024", "Zahlbar innerhalb von 0 Tagen ohne Abzug."),
    ("384", "en", "2024-03-01", "Due: 01.03.2024", "Payable within 1 day net."),
])
def test_due_date_overrides_customer_default_across_leap_day(client, kind, language, due, printed_due, terms):
    texts, xml, invoice = invoice_documents(
        client, profile="en16931", doc_type=kind, language=language, due_date=due,
        ref_number="ORIG-7", ref_date="2024-02-21", service_start="2024-02-01", service_end="2024-02-20",
    )
    assert (invoice["due_date"], invoice["payment_terms"]) == (due, terms)
    assert xml.findtext(".//{*}DueDateDateTime/{*}DateTimeString") == due.replace("-", "")
    assert (invoice["service_start"], invoice["service_end"]) == ("2024-02-01", "2024-02-20")
    period = xml.find(".//{*}ApplicableHeaderTradeSettlement/{*}BillingSpecifiedPeriod")
    assert period.findtext("{*}StartDateTime/{*}DateTimeString") == "20240201"
    assert period.findtext("{*}EndDateTime/{*}DateTimeString") == "20240220"
    assert xml.findtext(".//{*}OccurrenceDateTime/{*}DateTimeString") == "20240220"
    if kind == "384":
        assert invoice["ref_date"] == "2024-02-21"
        assert xml.findtext(".//{*}InvoiceReferencedDocument/{*}FormattedIssueDateTime/{*}DateTimeString") == "20240221"
    for text in texts:
        assert printed_due in text
        assert "01.02.2024 – 20.02.2024" in text
        assert ("21.02.2024" in text) == (kind == "384")


def test_cancellation_ignores_stale_due_date_but_keeps_service_day(client):
    texts, xml, invoice = invoice_documents(
        client, profile="xrechnung", doc_type="381", language="de", due_date="2024-02-31",
        ref_number="ORIG-8", ref_date="2024-02-21", service_start="2024-02-19", service_end="2024-02-19",
    )
    assert invoice["due_date"] is None
    assert invoice["payment_terms"] == "Für diesen Stornobeleg ist keine Zahlung erforderlich."
    assert xml.find(".//{*}DueDateDateTime") is None
    assert xml.findtext(".//{*}OccurrenceDateTime/{*}DateTimeString") == "20240219"
    for text in texts:
        assert "Fällig" not in text and "2024-02-31" not in text
        assert "19.02.2024" in text and "21.02.2024" in text
