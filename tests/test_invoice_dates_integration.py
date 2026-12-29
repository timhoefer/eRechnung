"""Dates and payment terms must agree in the editor and archived documents."""
import json

import pytest
from helpers import export_invoice
from lxml import html
from test_export_consistency import exported_files
from test_invoice_integration import native_dependencies as native_dependencies
from test_invoice_revisions import SOURCE, begin, files, save
from test_issuer_profiles import FORM, YEAR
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


@pytest.mark.parametrize("kind", ["381", "384"])
@pytest.mark.parametrize("profile,language", [("en16931", "de"), ("xrechnung", "en")])
@pytest.mark.parametrize("period", [None, "service", "item"])
def test_prepayment_followup_uses_only_explicit_supply_dates(client, kind, profile, language, period):
    original = dict(FORM, doc_type="386", profile=profile)
    assert export_invoice(client, data=original).status_code == 200
    source = app.OUTPUT_DIR / SOURCE
    before = {p: p.read_bytes() for p in app.OUTPUT_DIR.glob(source.stem + ".*")}
    changes = dict(doc_type=kind, language=language, profile=profile, issue_date=f"{YEAR}-10-23")
    if period:
        changes.update({f"{period}_start": f"{YEAR}-11-04", f"{period}_end": f"{YEAR}-11-07"})
    fields = dict(FORM, number="FOLLOWUP", correction_source=SOURCE, **changes)
    preview = client.post("/preview-html", data=fields)
    assert preview.status_code == 200
    assert export_invoice(client, data=fields).status_code == 200
    document, = app.OUTPUT_DIR.glob("*_FOLLOWUP.pdf")
    pdf, xml = exported_files(profile, document)
    strings = app.translate(language)
    for text in (" ".join(html.fromstring(preview.data).text_content().split()), pdf):
        assert f"23.10.{YEAR}" in text and FORM["number"] in text
        assert strings["pdf_same_date"] not in text and strings["pdf_service_eq_issue"] not in text
        assert strings["pdf_prepayment_note"] not in text
        assert (f"04.11.{YEAR} – 07.11.{YEAR}" in text) == bool(period)
    assert xml.findtext(".//{*}ExchangedDocument/{*}TypeCode") == kind
    assert xml.findtext(".//{*}InvoiceReferencedDocument/{*}IssuerAssignedID") == FORM["number"]
    assert xml.findtext(".//{*}OccurrenceDateTime/{*}DateTimeString") == (f"{YEAR}1107" if period else None)
    header = xml.find(".//{*}ApplicableHeaderTradeSettlement/{*}BillingSpecifiedPeriod")
    line = xml.find(".//{*}SpecifiedLineTradeSettlement/{*}BillingSpecifiedPeriod")
    assert (header is not None) == (period == "service")
    assert (line is not None) == (period == "item")
    if profile == "xrechnung":
        checked = client.post("/validate", data={"filename": document.with_suffix(".xml").name})
        assert checked.status_code == 200
        assert ("BR-DE-TMP-32" in checked.text) == (period is None)
    if not period:
        assert xml.find(".//{*}ActualDeliverySupplyChainEvent") is None
        # A revision only sees the follow-up's archive record.
        editor = begin(client, source=document.name)
        assert save(client, editor, note="Updated note", **changes).status_code == 200
        revised, xml = exported_files(profile, document)
        assert "Updated note" in revised and strings["pdf_same_date"] not in revised
        assert xml.find(".//{*}ActualDeliverySupplyChainEvent") is None
    assert all(path.read_bytes() == contents for path, contents in before.items())


def test_manual_reference_cannot_suppress_ordinary_supply_date(client):
    fields = dict(FORM, doc_type="384", ref_number="EXTERNAL", prepayment_reference="true")
    assert export_invoice(client, data=fields).status_code == 200
    pdf, xml = exported_files("en16931")
    assert app.translate("en")["pdf_same_date"] in pdf
    assert xml.findtext(".//{*}OccurrenceDateTime/{*}DateTimeString") == FORM["issue_date"].replace("-", "")
    invoice = json.loads((app.OUTPUT_DIR / SOURCE).with_suffix(".json").read_bytes())["invoice"]
    assert "prepayment_reference" not in invoice


@pytest.mark.parametrize("kind,profile", [("381", "en16931"), ("384", "xrechnung")])
@pytest.mark.parametrize("period", [None, "service", "item"])
def test_legacy_prepayment_retry_requires_identical_supply_dates(client, kind, profile, period):
    original = dict(FORM, doc_type="386", profile=profile)
    if period:
        # Cover both an explicit single day and a period entered only on a line.
        start = "07" if period == "service" else "04"
        original.update({f"{period}_start": f"{YEAR}-11-{start}", f"{period}_end": f"{YEAR}-11-07"})
    assert export_invoice(client, data=original).status_code == 200
    fields = dict(original, number="FOLLOWUP", doc_type=kind, issue_date=f"{YEAR}-10-23")
    # A manual reference reproduces the older archive schema and issue-date fallback.
    legacy = dict(fields, ref_number=original["number"], ref_date=original["issue_date"])
    assert export_invoice(client, data=legacy).status_code == 200
    document, = app.OUTPUT_DIR.glob("*_FOLLOWUP.pdf")
    assert "prepayment_reference" not in json.loads(document.with_suffix(".json").read_bytes())["invoice"]
    _, xml = exported_files(profile, document)
    expected_date = f"{YEAR}1107" if period else f"{YEAR}1023"
    assert xml.findtext(".//{*}OccurrenceDateTime/{*}DateTimeString") == expected_date
    before = files(app.OUTPUT_DIR)

    retry = dict(fields, correction_source=SOURCE)
    assert export_invoice(client, data=retry).status_code == (200 if period else 409)
    if period:
        # A matching BT-72 alone is insufficient if the period itself changed.
        retry[f"{period}_start"] = f"{YEAR}-11-05"
        assert export_invoice(client, data=retry).status_code == 409
    assert files(app.OUTPUT_DIR) == before
