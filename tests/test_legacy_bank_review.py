"""Payment choices and unchanged documents must survive legacy archive workflows."""
from urllib.parse import parse_qs, urlparse

import pytest
from helpers import export_invoice, set_archived_bank_reference
from pypdf import PdfReader
from test_account_and_recovery import BANKS
from test_browser_workflows import browser as browser
from test_browser_workflows import fill_invoice, open_editor, submit_invoice
from test_browser_workflows import live_page as live_page
from test_invoice_inputs import injected
from test_invoice_revisions import SOURCE, begin, files, save
from test_issuer_profiles import FORM, SELLER, YEAR
from test_issuer_profiles import client as client

import app
import invoice_revisions
from invoice_core import UNRESOLVED_ACCOUNT_KEY, account_key, seller_accounts, submitted_account_key

ALT = "DE89370400440532013000"


def attached_xml(pdf):
    return PdfReader(pdf).attachments["factur-x.xml"][0]


@pytest.mark.parametrize("kind", ["381", "384"])
@pytest.mark.parametrize("stored", ["0123 4567", "0"])
def test_same_number_different_bank_needs_confirmation(client, kind, stored):
    old = dict(SELLER, iban="", bic="", bank_kind="intl", account_number="01234567",
               routing="000000001", swift="AAAAUS01", bank_name="Alpha")
    app.save_seller(old)
    assert export_invoice(client, data=FORM).status_code == 200
    pdf = app.OUTPUT_DIR / SOURCE
    assert b"AAAAUS01" in attached_xml(pdf)
    set_archived_bank_reference(pdf, stored)
    app.save_seller(dict(app.load_seller(), routing="000000002", swift="BBBBUS02", bank_name="Beta"))
    fields = dict(FORM, doc_type=kind, correction_source=SOURCE, number=f"{YEAR}-012")
    # Omitting spaces cannot, by itself, constitute consent to a different bank.
    for number in ("0123 4567", "01234567"):
        assert client.post("/preview-html", data=dict(fields, bank_account=number)).status_code == 422
    response = export_invoice(client, data=dict(fields, bank_account="01234567"))
    assert response.status_code == 422
    assert injected(response, "SUBMITTED_FORM")["bank_account"] == [account_key(seller_accounts(old)[0])]
    assert list(app.OUTPUT_DIR.glob("*.pdf")) == [pdf]
    choice = account_key(seller_accounts(app.load_seller())[0])
    assert export_invoice(client, data=dict(fields, bank_account=choice)).status_code == 200
    new, = set(app.OUTPUT_DIR.glob("*.pdf")) - {pdf}
    assert b"BBBBUS02" in attached_xml(new)


@pytest.mark.parametrize("posted", ["0123 4567", "0"])
def test_legacy_choice_must_agree_with_current_and_archived_accounts(client, posted):
    first, second = seller_accounts(BANKS)
    app.save_seller(dict(BANKS, accounts=[]))
    assert export_invoice(client, data=FORM).status_code == 200
    app.save_seller(dict(app.load_seller(), account_number="", accounts=[second, first]))
    fields = dict(FORM, doc_type="384", correction_source=SOURCE, number=f"{YEAR}-012", bank_account=posted)
    assert client.post("/preview-html", data=fields).status_code == 422
    response = export_invoice(client, data=fields)
    assert response.status_code == 422
    assert injected(response, "SUBMITTED_FORM")["bank_account"] == [UNRESOLVED_ACCOUNT_KEY]
    assert [p.name for p in app.OUTPUT_DIR.glob("*.pdf")] == [SOURCE]
    # Omission still means the original, an explicit key can change the bank.
    fields.pop("bank_account")
    assert client.post("/preview-html", data=fields).status_code == 200
    assert export_invoice(client, data=dict(fields, bank_account=account_key(second))).status_code == 200
    new, = (p for p in app.OUTPUT_DIR.glob("*.pdf") if p.name != SOURCE)
    assert b"BBBBUS02" in attached_xml(new)


def test_malformed_snapshot_cannot_resolve_a_legacy_submission():
    original = {"invoice": {"bank_account": "0"}, "seller": {"accounts": [None]}}
    assert submitted_account_key(SELLER["iban"], SELLER, original) == UNRESOLVED_ACCOUNT_KEY


@pytest.mark.parametrize("posted", ["1", "0123 4567"])
def test_legacy_alternative_must_not_change_banks_when_its_routing_changes(posted):
    alternative = seller_accounts(BANKS)[0]
    original = {"invoice": {"bank_account": "0"}, "seller": dict(SELLER, accounts=[alternative])}
    current = dict(SELLER, accounts=[dict(alternative, routing="000000002")])
    assert submitted_account_key(posted, current, original) == account_key(alternative)


def test_missing_revision_choice_cannot_switch_to_primary(client):
    seller = dict(SELLER, accounts=[dict(kind="iban", iban=ALT, bank_name="Second")])
    app.save_seller(seller)
    selected = account_key(seller_accounts(seller)[1])
    assert export_invoice(client, data=dict(FORM, bank_account=selected)).status_code == 200
    pdf = app.OUTPUT_DIR / SOURCE
    assert ALT.encode() in attached_xml(pdf)
    set_archived_bank_reference(pdf, "1")
    url = begin(client)
    assert injected(client.get(url), "DRAFT")["invoice"]["bank_account"] == selected
    token = parse_qs(urlparse(url).query)["revision_ticket"][0]
    fields = dict(FORM, revision_ticket=token, description="Edited")
    preview = client.post("/preview-html", data=fields)
    assert preview.status_code == 200
    assert ALT in preview.text and SELLER["iban"] not in preview.text
    rejected = save(client, url, unit_price="invalid")
    assert rejected.status_code == 422
    assert injected(rejected, "SUBMITTED_FORM")["bank_account"] == [selected]
    assert save(client, url, description="Edited").status_code == 200
    assert ALT.encode() in attached_xml(pdf)
    assert SELLER["iban"].encode() not in attached_xml(pdf)


@pytest.mark.parametrize("legacy", [False, True])
def test_unmodified_revision_keeps_original(live_page, legacy):
    page = open_editor(live_page)
    fill_invoice(page)
    assert submit_invoice(page) == 200
    pdf, = app.OUTPUT_DIR.glob("*.pdf")
    if legacy:
        set_archived_bank_reference(pdf, "0")
    before = files(app.OUTPUT_DIR)
    page = open_editor(live_page)
    page.locator("#settings-toggle").click()
    page.locator(".row-menu summary").click()
    page.locator(".archive-revise-form button").click()
    page.locator("#change-acknowledged").check()
    with page.expect_navigation():
        page.locator("#change-confirm-button").click()
    assert "revision_ticket=" in page.url
    assert submit_invoice(page) == 200
    assert len(invoice_revisions.versions(app.OUTPUT_DIR, pdf.name)) == 0
    assert files(app.OUTPUT_DIR) == before


def test_explicit_none_survives_undoing_bank_edit(live_page, client):
    assert export_invoice(client, data=FORM).status_code == 200
    app.save_seller(dict(app.load_seller(), iban="", bic="", bank_name="", account_name=""))
    page = open_editor(live_page, f"/?correction_source={SOURCE}&doc_type=384")
    page.locator("#bank-select-wrap .unitsel-btn").click()
    page.locator(".combo-menu:visible .combo-opt").get_by_text("Ohne Bankkonto").click()
    page.locator("#master-data > summary").click()
    field = page.locator("#settings-form [name=bank_name]")
    field.fill("Test")
    field.fill("")
    assert submit_invoice(page) == 200
    other, = set(app.OUTPUT_DIR.glob("*.pdf")) - {app.OUTPUT_DIR / SOURCE}
    assert SELLER["iban"].encode() not in attached_xml(other)


def test_accounts_with_same_tail_remain_distinguishable(live_page, client):
    assert export_invoice(client, data=FORM).status_code == 200
    seller = dict(app.load_seller(), iban=ALT, bank_name="New Bank", bic="COBADEFFXXX")
    other = dict(kind="iban", iban="DE36370400440632013000", bank_name=seller["bank_name"],
                 bic=seller["bic"], account_name=seller["account_name"])
    app.save_seller(dict(seller, accounts=[other]))
    page = open_editor(live_page, f"/?correction_source={SOURCE}&doc_type=384")
    page.locator("#bank-select-wrap .unitsel-btn").click()
    options = page.locator(".combo-menu:visible .combo-opt")
    labels = options.all_text_contents()
    assert len(labels) == 3  # Prompt followed by both accounts.
    assert len(set(labels)) == len(labels)
    options.last.click()
    assert page.locator("#bank-select-wrap .unitsel-label").inner_text() == labels[-1]
    assert submit_invoice(page) == 200
    other_pdf, = set(app.OUTPUT_DIR.glob("*.pdf")) - {app.OUTPUT_DIR / SOURCE}
    assert other["iban"].encode() in attached_xml(other_pdf)


def test_unknown_old_index_cannot_select_a_new_row_but_its_explicit_number_can():
    original = {"invoice": {"bank_account": "0"}, "seller": SELLER}
    current = dict(SELLER, accounts=[dict(kind="iban", iban=ALT, bank_name="Second")])
    assert submitted_account_key("1", current, original) == UNRESOLVED_ACCOUNT_KEY
    assert submitted_account_key(ALT, current, original) == ALT
