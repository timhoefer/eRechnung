"""Editable dates, payment terms and archive overrides in the invoice form."""
import pytest
from flask import g
from helpers import export_invoice
from test_invoice_inputs import preserved
from test_invoice_revisions import begin, files, save
from test_issuer_profiles import FORM
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation
from werkzeug.datastructures import MultiDict

import app
from invoice_validation import validate_invoice_inputs


@pytest.mark.parametrize("issue,due,terms,invalid", [
    ("2026-01-01", "", None, []),
    ("2026-01-01", "2025-12-31", None, []),
    ("2025-12-31", "2026-01-01", "Zahlbar innerhalb von 1 Tag ohne Abzug.", []),
    ("2026-02-29", "2026-03-02", None, ["issue_date"]),
    ("", "2026-03-02", None, ["issue_date"]),
    ("2026-03-01", "2026-03-", None, ["due_date"]),
    # The preview accepts ISO basic dates while export requires YYYY-MM-DD.
    ("20260301", "20260304", "Zahlbar innerhalb von 3 Tagen ohne Abzug.", ["issue_date", "due_date"]),
])
def test_preview_preserves_entered_dates_and_export_requires_calendar_dates(client, issue, due, terms, invalid):
    fields = dict(FORM, doc_type="384", language="de", ref_number="ORIG", issue_date=issue, due_date=due)
    form = MultiDict(fields)
    with app.app.test_request_context("/preview-html"):
        preview = app._assemble(form)[0]["invoice"]
        assert (preview["issue_date"], preview["due_date"], preview["payment_terms"]) == (issue, due or None, terms)
        checked = validate_invoice_inputs(form)
        assert [e["field"] for e in checked.errors] == invalid
        if not invalid:
            assert app._assemble(form, inputs=checked)[0]["invoice"] == preview


def test_date_errors_preserve_draft_order_and_original_line_index(client):
    fields = dict(FORM, doc_type="384", ref_number="ORIG", ref_date="2026-03-32",
                  issue_date="2026-02-29", due_date="2026-3-1", service_end="2026-04-04",
                  description=["First", "", "Third"], quantity=["1"] * 3, unit=["HUR"] * 3,
                  unit_price=["10", "0", "15"], item_start=["", "", "2026-04-03"],
                  item_end=["", "", "2026-04-01"])
    errors = preserved(export_invoice(client, data=fields), fields)
    assert [(e["field"], e["index"], e["key"]) for e in errors] == [
        ("service_start", 0, "input_period_incomplete"),
        ("issue_date", 0, "input_date_invalid"),
        ("due_date", 0, "input_date_invalid"),
        ("ref_date", 0, "input_date_invalid"),
        ("item_end", 2, "input_period_order"),
    ]
    assert not list(app.OUTPUT_DIR.iterdir())


@pytest.mark.parametrize("original_type,submitted_type", [("381", "380"), ("380", "381")])
def test_revision_uses_archived_type_for_payment_and_reference(client, original_type, submitted_type):
    form = MultiDict(dict(FORM, doc_type=submitted_type, ref_number="OTHER", ref_date="2025-09-10"))
    original = {"number": "LOCKED", "doc_type": original_type}
    if original_type == "381":
        original.update(ref_number="ORIG", ref_date="2025-05-01")
    with app.app.test_request_context("/"):
        g.revision_original = {"seller": app.load_seller(), "invoice": original}
        checked = validate_invoice_inputs(form, identity=app._invoice_identity(form))
        assert not checked.errors
        for inputs in (None, checked):
            invoice = app._assemble(form, inputs=inputs)[0]["invoice"]
            assert invoice["ref_date"] == original.get("ref_date")
            if original_type == "381":
                assert invoice["due_date"] is None
                assert invoice["payment_terms"] == app.translate("en")["cancellation_terms"]
            else:
                assert invoice["due_date"] == FORM["due_date"]
                assert invoice["payment_terms"] == "Payable within 14 days net."


@pytest.mark.parametrize("preview", [True, False])
def test_invoice_identity_and_dates_are_read_once_and_export_uses_checked_values(client, preview):
    fields = dict(number="NEW", doc_type="384", ref_number="ORIG", issue_date="2026-07-14", due_date="2026-07-25",
                  service_start="2026-06-01", service_end="2026-06-30", ref_date="2026-07-01")
    seen = set()

    class SingleReadForm(MultiDict):
        def __getitem__(self, key):
            if key in fields:
                assert key not in seen, key
                seen.add(key)
            return super().__getitem__(key)

    form = SingleReadForm(FORM | fields)
    inputs = None
    if not preview:
        inputs = validate_invoice_inputs(form)
        assert not inputs.errors
        for field in fields:
            form[field] = "changed"
    with app.app.test_request_context("/"):
        invoice = app._assemble(form, inputs=inputs)[0]["invoice"]
    assert seen == fields.keys()
    assert {key: invoice[key] for key in fields} == fields
    assert invoice["payment_terms"] == "Payable within 11 days net."


def test_customer_items_and_failed_invoices_have_no_checked_dates():
    form = MultiDict(FORM | {"issue_date": "2026-02-29", "service_start": "2026-02-14"})
    customer = validate_invoice_inputs(form, items_only=True)
    invalid = validate_invoice_inputs(form)
    assert not customer.errors and customer.items and customer.dates is None
    assert invalid.errors and invalid.dates is None
    assert customer.identity is None and invalid.identity is None


def test_revision_cannot_skip_due_date_validation_by_submitting_cancellation(client, fast_generation):
    assert export_invoice(client, data=FORM).status_code == 200
    editor = begin(client)
    before = files(app.OUTPUT_DIR)
    # Non-padded dates are accepted by the XML formatter but not by the editor.
    fields = dict(doc_type="381", due_date="2026-1-2")
    errors = preserved(save(client, editor, **fields), fields)
    assert [(e["field"], e["key"]) for e in errors] == [("due_date", "input_date_invalid")]
    assert files(app.OUTPUT_DIR) == before
    assert save(client, editor, due_date="2026-11-02").status_code == 200
