"""Document types, invoice numbers and references in the editor."""
import pytest
from flask import g
from helpers import export_invoice
from test_invoice_inputs import preserved
from test_issuer_profiles import FORM
from test_issuer_profiles import client as client
from werkzeug.datastructures import MultiDict
from werkzeug.exceptions import UnprocessableEntity

import app
from invoice_validation import validate_invoice_inputs


@pytest.mark.parametrize("kind", [None, "380", "381", "384", "386"])
def test_preview_and_export_resolve_manual_references_identically(client, kind):
    form = MultiDict(dict(FORM, number="  NEW  ", ref_number="  OLD  ", ref_date="2024-02-29"))
    if kind is not None:
        form["doc_type"] = kind
    has_reference = kind in ("381", "384")
    with app.app.test_request_context("/preview-html"):
        preview = app._assemble(form)[0]["invoice"]
        checked = validate_invoice_inputs(form)
        assert not checked.errors
        assert app._assemble(form, inputs=checked)[0]["invoice"] == preview
    assert (preview["number"], preview["doc_type"]) == ("NEW", kind or "380")
    assert preview["ref_number"] == ("OLD" if has_reference else None)
    assert preview["ref_date"] == ("2024-02-29" if has_reference else None)


@pytest.mark.parametrize("fields,first", [
    (dict(ref_number="   "), "ref_number"),
    (dict(ref_number="  SAME ", number=" SAME"), "number"),
    (dict(ref_number="", tax_treatment="eu_reverse", buyer_vat_id=""), "buyer_vat_id"),
    (dict(ref_number="", description="", unit_price="0"), "description"),
])
def test_reference_errors_preserve_draft_and_precedence(client, fields, first):
    data = FORM | {"doc_type": "384"} | fields
    errors = preserved(export_invoice(client, data=data), data)
    assert [error["field"] for error in errors] == [first]
    assert not list(app.OUTPUT_DIR.iterdir())


def test_legacy_revision_falls_back_to_invoice_and_retains_archived_reference(client):
    form = MultiDict(dict(FORM, doc_type="381", ref_number="OTHER", ref_date="2024-01-03"))
    with app.app.test_request_context("/preview-html"):
        g.revision_original = {"seller": app.load_seller(), "invoice": {"number": "LOCKED", "ref_number": "OLD"}}
        invoice = app._assemble(form)[0]["invoice"]
        checked = validate_invoice_inputs(form, identity=app._invoice_identity(form))
        assert not checked.errors
        assert app._assemble(form, inputs=checked)[0]["invoice"] == invoice
    assert (invoice["number"], invoice["doc_type"]) == ("LOCKED", "380")
    assert (invoice["ref_number"], invoice["ref_date"]) == ("OLD", None)
    assert invoice["due_date"] == FORM["due_date"]


@pytest.mark.parametrize("submitted,archived", [("380", "999"), ("999", "380"), ("", "381")])
def test_revision_rejects_an_unknown_type_in_either_source(client, submitted, archived):
    form = MultiDict(dict(FORM, doc_type=submitted))
    with app.app.test_request_context("/preview-html"):
        original = {"number": "LOCKED", "doc_type": archived}
        g.revision_original = {"seller": app.load_seller(), "invoice": original}
        with pytest.raises(UnprocessableEntity):
            app._assemble(form)
        checked = validate_invoice_inputs(form, identity=app._invoice_identity(form))
        assert checked.errors == [{"field": "doc_type", "index": 0, "key": "input_option_invalid"}]
        assert checked.identity is None


def test_sample_flag_does_not_expose_hidden_references_in_regular_preview(client):
    form = dict(FORM, doc_type="380", design_sample="short", ref_number="HIDDEN", ref_date="2024-02-29")
    preview = client.post("/preview-html", data=form)
    assert preview.status_code == 200 and b"HIDDEN" not in preview.data
