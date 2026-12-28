"""Preview and export rules for invoice options and the closing note."""
import pytest
from helpers import export_invoice
from test_invoice_inputs import preserved
from test_issuer_profiles import FORM
from test_issuer_profiles import client as client
from werkzeug.datastructures import MultiDict

import app
import invoice_design
from invoice_validation import validate_invoice_inputs


@pytest.mark.parametrize("changes,expected", [
    ({}, ("de_19", "en16931", "EUR", None)),
    (dict(tax_treatment="de_7", profile="xrechnung", currency=" chf ", closing_note=" \r\n "),
     ("de_7", "xrechnung", "CHF", None)),
    (dict(closing_note="  A\r\nB\rC\nD\rE\rF  "), ("de_19", "en16931", "EUR", "A\nB\nC\nD\nE\nF")),
    (dict(closing_note=" " + "x" * 500 + " "), ("de_19", "en16931", "EUR", "x" * 500)),
])
def test_missing_options_and_note_boundaries_match_in_preview_and_export(client, changes, expected):
    form = MultiDict({k: v for k, v in FORM.items() if k != "tax_treatment"} | changes)
    with app.app.test_request_context("/preview-html"):
        preview = app._assemble(form)[0]["invoice"]
        checked = validate_invoice_inputs(form)
        assert not checked.errors
        assert app._assemble(form, inputs=checked)[0]["invoice"] == preview
    assert tuple(preview[k] for k in ("tax_treatment", "profile", "currency", "closing_note")) == expected


@pytest.mark.parametrize("field,value", [
    ("tax_treatment", ""), ("tax_treatment", "de_20"), ("profile", ""), ("profile", "other"),
])
def test_invalid_selections_cannot_produce_a_misleading_preview(client, field, value):
    fields = FORM | {field: value}
    assert client.post("/preview-html", data=fields).status_code == 422
    assert validate_invoice_inputs(MultiDict(fields)).errors == [
        {"field": field, "index": 0, "key": "input_option_invalid"},
    ]


@pytest.mark.parametrize("field,value", [
    ("currency", ""), ("currency", "eu"), ("currency", "uſd"), ("currency", "aß"),
    ("closing_note", "x" * 501), ("closing_note", "1\r2\r3\r4\r5\r6\r7"), ("closing_note", "a\x01b"),
])
def test_incomplete_text_is_previewable_but_not_exported(client, field, value):
    fields = FORM | {field: value}
    assert client.post("/preview-html", data=fields).status_code == 200
    errors = preserved(export_invoice(client, data=fields), fields)
    assert [(e["field"], e["key"]) for e in errors] == [(field, f"input_{field}_invalid")]
    assert not list(app.OUTPUT_DIR.iterdir())


def test_option_errors_keep_their_order_and_are_ignored_for_customer_items():
    form = MultiDict(dict(FORM, tax_treatment="", profile="", doc_type="99", currency=" aß ",
                          closing_note="x" * 501, discount="?", issue_date="invalid"))
    assert [e["field"] for e in validate_invoice_inputs(form).errors] == [
        "tax_treatment", "profile", "doc_type", "currency", "closing_note", "discount", "issue_date",
    ]
    items = validate_invoice_inputs(form, items_only=True)
    assert items.items and not items.errors


@pytest.mark.parametrize("text,normalized", [
    ("  A\r\nB\rC  ", "A\nB\nC"), (" ", ""), ("x" * 500, "x" * 500),
    ("x" * 501, None), ("a\r" * 7, None), ("a\ufffeb", None),
])
def test_legacy_template_and_invoice_apply_the_same_closing_note_rules(text, normalized):
    checked = validate_invoice_inputs(MultiDict(FORM | {"closing_note": text}))
    if normalized is None:
        with pytest.raises(invoice_design.DesignError, match="design_closing_note_invalid"):
            invoice_design.validate_settings({"closing_note": text})
        assert checked.errors == [{"field": "closing_note", "index": 0, "key": "input_closing_note_invalid"}]
        assert checked.header is None
    else:
        assert invoice_design.validate_settings({"closing_note": text})["closing_note"] == normalized
        assert not checked.errors and checked.header.closing_note == (normalized or None)


@pytest.mark.parametrize("preview", [True, False])
def test_assembly_reads_options_once_and_preserves_checked_values(client, preview):
    fields = dict(tax_treatment="de_7", profile="xrechnung", currency=" gbp ", closing_note=" A\r\nB ")
    seen = set()

    class SingleReadForm(MultiDict):
        def __getitem__(self, key):
            if key in fields:
                assert key not in seen, key
                seen.add(key)
            return super().__getitem__(key)

    form = SingleReadForm(FORM | fields)
    checked = None
    if not preview:
        checked = validate_invoice_inputs(form)
        assert not checked.errors
        for field in fields:
            form[field] = "changed"
    with app.app.test_request_context("/preview-html"):
        data, _, totals = app._assemble(form, inputs=checked)
    assert seen == fields.keys()
    assert {key: data["invoice"][key] for key in fields} == fields | {"currency": "GBP", "closing_note": "A\nB"}
    assert totals["grand_total"] == 107
