"""Old bank indices belong to the archived issuer, even after changing banks."""
import json

import pytest
from helpers import export_invoice, write_receipted_sidecar
from pypdf import PdfReader
from test_browser_workflows import browser as browser
from test_browser_workflows import live_page as live_page
from test_browser_workflows import open_editor, submit_invoice
from test_invoice_inputs import injected
from test_invoice_revisions import SOURCE, begin
from test_issuer_profiles import FORM, SELLER, YEAR
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app
from invoice_core import account_key, archived_account_key, seller_accounts


def switch_bank_after_legacy_export(client, *, receipted):
    assert export_invoice(client, data=FORM).status_code == 200
    pdf = app.OUTPUT_DIR / SOURCE
    sidecar = pdf.with_suffix(".json")
    record = json.loads(sidecar.read_bytes())
    old_key = account_key(seller_accounts(record["seller"])[0])
    record["invoice"]["bank_account"] = "0"
    if receipted:
        write_receipted_sidecar(pdf, record)
    else:
        del record["_archive"]  # Early exports predate archive receipts.
        sidecar.write_text(json.dumps(record), encoding="utf-8")
    original = {p: p.read_bytes() for p in (pdf, sidecar)}
    current = dict(app.load_seller(), iban="DE89370400440532013000", bank_name="New Bank")
    app.save_seller(current)
    return original, old_key, current


@pytest.mark.parametrize("kind", [None, "384", "381"], ids=["template", "correction", "cancellation"])
def test_archived_bank_index_requires_reselection_after_bank_change(client, fast_generation, kind):
    original, old_key, current = switch_bank_after_legacy_export(client, receipted=kind is not None)
    context = {"correction_source": SOURCE, "doc_type": kind} if kind else {}
    editor = client.get("/", query_string=context or {"from": SOURCE})
    assert editor.status_code == 200
    assert injected(editor, "DRAFT")["invoice"]["bank_account"] == old_key
    fields = dict(FORM, number=f"{YEAR}-012", **context)
    # Older correction forms can still post the original bank index directly.
    stale = dict(fields, bank_account="0" if kind else old_key)
    assert client.post("/preview-html", data=stale).status_code == 422
    rejected = export_invoice(client, data=stale)
    assert rejected.status_code == 422
    assert injected(rejected, "SUBMITTED_FORM")["bank_account"] == [old_key]
    if kind:
        # Older forms also omitted the selector when only one bank was available.
        missing = export_invoice(client, data=fields)
        assert missing.status_code == 422
        assert injected(missing, "SUBMITTED_FORM")["bank_account"] == [old_key]
    assert list(app.OUTPUT_DIR.glob("*.pdf")) == [app.OUTPUT_DIR / SOURCE]

    selected = account_key(seller_accounts(current)[0])
    assert export_invoice(client, data=dict(fields, bank_account=selected)).status_code == 200
    new_pdf, = set(app.OUTPUT_DIR.glob("*.pdf")) - {app.OUTPUT_DIR / SOURCE}
    xml = PdfReader(new_pdf).attachments["factur-x.xml"][0]
    assert current["iban"].encode() in xml and SELLER["iban"].encode() not in xml
    assert all(p.read_bytes() == content for p, content in original.items())


def test_revision_resolves_legacy_index_against_original_issuer(client, fast_generation):
    original, old_key, _ = switch_bank_after_legacy_export(client, receipted=True)
    editor = client.get(begin(client))
    assert editor.status_code == 200
    assert injected(editor, "DRAFT")["invoice"]["bank_account"] == old_key
    assert all(p.read_bytes() == content for p, content in original.items())


@pytest.mark.parametrize("reference", [0, "0", "DE02 1203 0000 0000 2020 51"])
def test_original_account_moves_to_second_position(reference):
    old = seller_accounts(SELLER)[0]
    current = dict(SELLER, iban="DE89370400440532013000", accounts=[old])
    draft = {"seller": SELLER, "invoice": {"bank_account": reference}}
    assert archived_account_key(draft, current) == account_key(old)
    assert draft["invoice"]["bank_account"] == reference


def test_index_is_resolved_before_comparing_international_accounts_with_same_number():
    first = dict(kind="intl", account_number="01234567", routing="000000001")
    second = dict(first, routing="000000002")
    current = {"accounts": [second, first]}
    draft = {"seller": {"accounts": [first, second]}, "invoice": {"bank_account": "1"}}
    assert archived_account_key(draft, current) == account_key(seller_accounts(current)[0])
    draft["invoice"]["bank_account"] = "01234567"
    assert archived_account_key(draft, current) == "bank:v1:unresolved"


@pytest.mark.parametrize("seller,reference", [
    (None, "0"), ({"accounts": [None]}, 0), ({"iban": 123}, "0"),
    ({}, "0"), (SELLER, "1"), (SELLER, "00000000"),
])
def test_unknown_historical_account_never_selects_current_bank(seller, reference):
    draft = {"seller": seller, "invoice": {"bank_account": reference}}
    assert archived_account_key(draft, SELLER) == "bank:v1:unresolved"


def test_no_account_then_or_now_needs_no_selection():
    assert archived_account_key({"seller": {}, "invoice": {"bank_account": "0"}}, {}) == ""


@pytest.mark.parametrize("legacy", [None, "0"])
def test_stored_correction_cannot_restore_an_old_index_against_a_new_bank(client, live_page, legacy):
    switch_bank_after_legacy_export(client, receipted=True)
    page = open_editor(live_page, f"/?correction_source={SOURCE}&doc_type=384")
    page.evaluate("""legacy => {
        const draft = window.InvoiceDraft.snapshot(document.getElementById("invoice-form"));
        if (legacy === null) delete draft.bank_account;
        else draft.bank_account = [legacy];
        draft.note = ["Retain my changes"];
        sessionStorage.setItem(window.EditorDrafts.key(), JSON.stringify(draft));
    }""", legacy)
    page.reload()
    assert page.locator("#invoice-form [name=note]").input_value() == "Retain my changes"
    assert page.locator("#bank-account-select").input_value() == "bank:v1:unresolved"
    assert submit_invoice(page) == 422
    assert [p.name for p in app.OUTPUT_DIR.glob("*.pdf")] == [SOURCE]


def test_explicit_correction_without_bank_survives_language_switch(client, live_page):
    switch_bank_after_legacy_export(client, receipted=True)
    app.save_seller(dict(app.load_seller(), iban="", bic="", bank_name="", account_name=""))
    page = open_editor(live_page, f"/?correction_source={SOURCE}&doc_type=384")
    assert page.locator("#bank-account-select").input_value() == "bank:v1:unresolved"
    page.locator("#bank-select-wrap .unitsel-btn").click()
    page.locator(".combo-menu:visible .combo-opt").get_by_text("Ohne Bankkonto").click()
    with page.expect_navigation():
        page.locator(".langswitch a").filter(has_text="EN").click()
    assert page.locator("#invoice-form").evaluate("form => new FormData(form).get('bank_account')") == ""
    assert submit_invoice(page) == 200
    copy, = set(app.OUTPUT_DIR.glob("*.json")) - {(app.OUTPUT_DIR / SOURCE).with_suffix(".json")}
    assert json.loads(copy.read_bytes())["invoice"]["bank_account"] == ""


def test_bank_change_requires_choice_even_with_one_option_after_retry_and_language_change(client, live_page):
    original, _, current = switch_bank_after_legacy_export(client, receipted=False)
    page = open_editor(live_page, "/?from=" + SOURCE)
    select = page.locator("#bank-account-select")
    assert select.input_value() == "bank:v1:unresolved"
    assert submit_invoice(page) == 422
    with page.expect_navigation():
        page.locator(".langswitch a").filter(has_text="EN").click()
    assert select.input_value() == "bank:v1:unresolved"
    page.locator("#bank-select-wrap .unitsel-btn").click()
    page.locator(".combo-menu:visible .combo-opt").get_by_text("New Bank", exact=False).click()
    assert submit_invoice(page) == 200
    new_pdf, = set(app.OUTPUT_DIR.glob("*.pdf")) - {app.OUTPUT_DIR / SOURCE}
    pdf = PdfReader(new_pdf)
    assert current["iban"] in pdf.pages[0].extract_text()
    assert current["iban"].encode() in pdf.attachments["factur-x.xml"][0]
    assert all(p.read_bytes() == content for p, content in original.items())
