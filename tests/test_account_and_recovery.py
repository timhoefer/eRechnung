"""Payment identity, malformed data and bounded archive work with isolated files."""
import json
from unittest.mock import Mock

import pytest
from helpers import confirmed_post, export_invoice
from lxml import html
from pypdf import PdfReader
from test_browser_workflows import browser as browser
from test_browser_workflows import fill_invoice, open_editor, submit_invoice
from test_browser_workflows import live_page as live_page
from test_export_consistency import exported_files
from test_issuer_profiles import FORM, SELLER, revision
from test_issuer_profiles import client as client
from test_review_regressions import seed_archive

import app as m
import invoice_journal
from invoice_core import BankSelectionError, account_key, select_account, seller_accounts

BANKS = dict(SELLER, iban="", bic="", bank_kind="intl", account_number="01234567",
             routing="000000001", swift="AAAAUS01", bank_name="Alpha Bank",
             accounts=[dict(kind="intl", account_number="01234567", routing="000000002",
                            swift="BBBBUS02", bank_name="Béta Bank", account_name="Design Studio")])


def test_ambiguous_legacy_key_requires_choice(client):
    m.save_seller(BANKS)
    first, second = seller_accounts(BANKS)
    assert account_key(first) != account_key(second)
    assert select_account(BANKS, account_key(second)) == second
    for value in ("01234567", "0123 4567", "00000001", "99999999", "bank:v1:unresolved"):
        fields = dict(FORM, bank_account=value)
        assert client.post("/preview-html", data=fields).status_code == 422
        result = export_invoice(client, data=fields)
        assert result.status_code == 422
        assert FORM["buyer_name"] in result.get_data(as_text=True)
        assert not list(m.OUTPUT_DIR.glob("*.pdf"))


def test_legacy_account_whitespace_matches_browser_resolution():
    seller = dict(SELLER, accounts=[dict(iban="DE2222")])
    second = seller_accounts(seller)[1]
    key = account_key(second)
    for bad in ("\ufeff1", "\ufeff", "1\ufeff", "DE\ufeff2222", "\ufeff" + key, "00001"):
        with pytest.raises(BankSelectionError):
            select_account(seller, bad, strict=True)
    for valid in ("\u001c1\u0085", "de\u00852222", key):
        assert select_account(seller, valid, strict=True) == second


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_colliding_proprietary_ids_never_export_the_first_match(client, profile):
    base = dict(kind="intl", routing="123456789", swift="CHASUS33",
                bank_name="Example Bank", account_name="Example")
    extras = [dict(base, account_number=value) for value in ("ACb123", "ACB123")]
    seller = dict(SELLER, accounts=extras)
    m.save_seller(seller)
    _, first, selected = seller_accounts(seller)
    key = account_key(selected)
    assert key == account_key(first)
    with pytest.raises(BankSelectionError):
        select_account(seller, key, strict=True)
    fields = dict(FORM, profile=profile, bank_account=key)
    assert client.post("/preview-html", data=fields).status_code == 422
    assert export_invoice(client, data=fields).status_code == 422
    assert not list(m.OUTPUT_DIR.iterdir())
    # Distinguishing the two banks makes the selected key unambiguous again.
    extras[0]["bank_name"] = "Another Bank"
    m.save_seller(seller)
    assert export_invoice(client, data=fields).status_code == 200
    pdf, xml = exported_files(profile)
    assert selected["account_number"] in pdf and first["account_number"] not in pdf
    assert xml.findtext(".//{*}PayeePartyCreditorFinancialAccount/{*}ProprietaryID") == selected["account_number"]


@pytest.mark.parametrize("endpoint", ["/settings", "/settings/autosave"])
@pytest.mark.parametrize("partial", [
    dict(acct_kind="iban", acct_iban=" \ufeff ", acct_bank_name="New Bank"),
    dict(acct_kind="intl", acct_account_number=" ", acct_routing="123456789"),
    dict(acct_kind="intl", acct_account_number="\ufeff \ufeff", acct_bank_name="New Bank"),
    dict(acct_kind="intl", acct_iban="DE1234"),
    dict(acct_bic="BYLADEM1001"),
    dict(acct_account_name=["First", "Second"], acct_iban=["DE1234"]),
])
def test_partial_account_cannot_replace_saved_bank_details(client, endpoint, partial):
    m.save_seller(BANKS)
    previous = m.SELLER_FILE.read_bytes()
    fields = dict(has_accounts_section="1", seller_revision=revision(client), **partial)
    response = client.post(endpoint, data=fields)
    assert response.status_code == 422
    assert response.json == {"ok": False, "message": m.translate("de")["acct_incomplete"]}
    assert m.SELLER_FILE.read_bytes() == previous


def test_empty_extra_row_is_optional_and_pasted_iban_is_cleaned(client):
    fields = dict(has_accounts_section="1", seller_revision=revision(client),
                  iban="\ufeff" + SELLER["iban"], acct_kind=["intl", "iban"],
                  acct_bank_name=[" ", "Example"], acct_iban=["", " \ufeffDE1234 "])
    assert confirmed_post(client, "/settings/autosave", data=fields).status_code == 204
    seller = m.load_seller()
    assert seller["iban"] == SELLER["iban"]
    assert seller["accounts"] == [dict(kind="iban", bank_name="Example", account_name="", iban="DE1234", bic="")]


@pytest.mark.parametrize("kind,field", [("iban", "iban"), ("intl", "account_number")])
def test_no_payment_block_for_invisible_legacy_primary_identifier(client, kind, field):
    seller = dict(SELLER, bank_kind=kind, **{field: " \ufeff \ufeff "})
    m.save_seller(seller)
    assert not seller_accounts(seller)
    assert export_invoice(client, data=FORM).status_code == 200
    pdf, xml = exported_files("en16931")
    assert "Payable to" not in pdf and SELLER["bank_name"] not in pdf
    assert xml.find(".//{*}PayeePartyCreditorFinancialAccount") is None


@pytest.mark.parametrize("index", [0, 1])
def test_reordered_international_accounts_keep_their_keys(client, index):
    accounts = seller_accounts(BANKS)
    selected, other = accounts[index], accounts[1 - index]
    key = account_key(selected)
    reordered = dict(SELLER, iban="", accounts=list(reversed(accounts)))
    m.save_seller(reordered)
    assert select_account(reordered, key) == selected
    assert export_invoice(client, data=dict(FORM, bank_account=key)).status_code == 200
    pdf = PdfReader(next(m.OUTPUT_DIR.glob("*.pdf")))
    text = pdf.pages[0].extract_text()
    xml = pdf.attachments["factur-x.xml"][0]
    assert selected["routing"] in text and other["routing"] not in text
    assert selected["swift"].encode() in xml and other["swift"].encode() not in xml


@pytest.mark.parametrize("old_key", ["01234567", "99999999", "00000001"])
def test_opening_old_invoice_requires_new_choice_if_account_is_ambiguous_or_gone(live_page, old_key):
    m.save_seller(BANKS)
    archived = {"invoice": {"number": "OLD", "bank_account": old_key},
                "buyer": {"name": "Former customer"}, "items": []}
    (m.OUTPUT_DIR / "Rechnung_OLD.json").write_text(json.dumps(archived), encoding="utf-8")
    page = open_editor(live_page, "/?from=Rechnung_OLD.pdf")
    select = page.locator("#bank-account-select")
    assert select.input_value() == "bank:v1:unresolved"
    page.locator("#bank-select-wrap .unitsel-btn").click()
    page.locator(".combo-menu:visible .combo-opt").get_by_text("Béta Bank", exact=False).click()
    assert select.input_value() == account_key(seller_accounts(BANKS)[1])


def test_template_missing_last_account_requires_explicit_choice_before_export(client, live_page):
    assert export_invoice(client, data=FORM).status_code == 200
    (original,) = m.OUTPUT_DIR.glob("*.json")
    m.save_seller(dict(SELLER, iban="", bic="", bank_name="", account_name=""))
    page = open_editor(live_page, "/?from=" + original.with_suffix(".pdf").name)
    bank = page.locator("#bank-account-select")
    assert bank.input_value() == "bank:v1:unresolved"
    assert page.locator("#bank-select-wrap").is_visible()
    assert submit_invoice(page) == 422
    assert list(m.OUTPUT_DIR.glob("*.json")) == [original]
    assert list(m.OUTPUT_DIR.glob("*.pdf")) == [original.with_suffix(".pdf")]

    with page.expect_navigation():
        page.locator(".langswitch a").filter(has_text="EN").click()
    assert bank.input_value() == "bank:v1:unresolved"
    page.locator("#bank-select-wrap .unitsel-btn").click()
    page.locator(".combo-menu:visible .combo-opt").get_by_text("No bank account").click()
    assert bank.input_value() == ""
    assert submit_invoice(page) == 200
    (copy,) = set(m.OUTPUT_DIR.glob("*.json")) - {original}
    assert json.loads(copy.read_bytes())["invoice"]["bank_account"] == ""


def test_removing_last_account_and_entering_a_replacement_keeps_choice_open(live_page):
    page = open_editor(live_page)
    page.locator("#master-data > summary").click()
    iban = page.locator("#settings-form [name=iban]")
    bank = page.locator("#bank-account-select")
    iban.fill("")
    assert bank.input_value() == "bank:v1:unresolved"
    iban.fill("DE89370400440532013000")
    assert bank.input_value() == "bank:v1:unresolved"
    assert bank.locator('option[value=""]').count() == 0
    page.locator("#bank-select-wrap .unitsel-btn").click()
    page.locator(".combo-menu:visible .combo-opt").get_by_text("Testbank", exact=False).click()
    assert "DE89370400440532013000" in bank.input_value()


def test_select_second_bank_in_form_and_export(live_page):
    m.save_seller(BANKS)
    page = open_editor(live_page)
    fill_invoice(page)
    page.locator("#bank-select-wrap .unitsel-btn").click()
    page.locator(".combo-menu:visible .combo-opt").get_by_text("Béta Bank", exact=False).click()
    assert page.locator("#bank-account-select").input_value() == account_key(seller_accounts(BANKS)[1])
    assert submit_invoice(page) == 200
    pdf = PdfReader(next(m.OUTPUT_DIR.glob("*.pdf")))
    text = pdf.pages[0].extract_text()
    assert "Béta Bank" in text and "000000002" in text
    assert b"BBBBUS02" in pdf.attachments["factur-x.xml"][0]


@pytest.mark.parametrize("filename", ["seller.json", "customers.json"])
@pytest.mark.parametrize("bad_data", [b"{", b"42"])
def test_master_read_error_preserves_original(client, filename, bad_data):
    path = m.DATA_DIR / filename
    path.write_bytes(bad_data)
    response = client.get("/")
    assert response.status_code == 409
    assert filename in html.fromstring(response.data).text_content()
    endpoint = "/customers/save" if filename == "customers.json" else "/settings/autosave"
    result = client.post(endpoint, data=FORM, headers={"X-Requested-With": "fetch"})
    assert result.status_code == 409 and not result.json["ok"]
    assert path.read_bytes() == bad_data
    path.write_text(json.dumps(SELLER if filename == "seller.json" else []), encoding="utf-8")
    assert client.get("/").status_code == 200


def test_defective_metadata_only_disables_affected_rows(client):
    seed_archive(3)
    for index in (0, 1):
        path = m.OUTPUT_DIR / f"Rechnung_TEST-{index:04d}.json"
        data = json.loads(path.read_bytes())
        if index:
            data["items"] = [{"unit_price": "10"}]
        else:
            data["invoice"]["issue_date"] = 20260203
        path.write_text(json.dumps(data), encoding="utf-8")
    assert client.get("/").status_code == 200
    result = client.get("/settings/panel?year=all")
    assert result.status_code == 200
    page = html.fromstring(result.data)
    assert len(page.xpath("//input[@data-archive-entry and @disabled]")) == 2
    assert len(page.xpath("//input[@data-archive-entry and not(@disabled)]")) == 1


def test_archive_reuses_totals_across_pages_but_rechecks_changed_records(client, monkeypatch):
    seed_archive(205)
    calculate = Mock(wraps=invoice_journal.compute_totals)
    monkeypatch.setattr(invoice_journal, "compute_totals", calculate)

    def panel(page):
        response = client.get(f"/settings/panel?year=all&page={page}&sort=number")
        assert response.status_code == 200
        return html.fromstring(response.data)

    assert client.get("/").status_code == 200
    calculate.assert_not_called()
    assert len(panel(3).xpath('//span[@class="arch-amt"]')) == 5
    assert calculate.call_count == 205  # Selection covers even the other pages.
    assert len(panel(1).xpath('//span[@class="arch-amt"]')) == 100
    assert calculate.call_count == 205

    sidecar = m.OUTPUT_DIR / "Rechnung_TEST-0000.json"
    data = json.loads(sidecar.read_bytes())
    data["items"][0]["unit_price"] = "200"
    m._write_json(sidecar, data)
    visible = panel(3)
    assert calculate.call_count == 206
    assert len(visible.xpath('//span[@class="arch-amt"]')) == 4
    assert len(visible.xpath('//input[@data-archive-entry and @disabled]')) == 1
    assert client.get("/export/csv").status_code == 409


def test_dep_info_is_cached_and_desktop_help_is_actionable(client, monkeypatch):
    info = {"current": "1.0", "latest": "1.1", "update_available": True, "error": None}
    fetch = Mock(return_value=info)
    monkeypatch.setattr(m, "_deps_cache", None)
    monkeypatch.setattr(m, "_fetch_drafthorse_version", fetch)
    monkeypatch.setitem(m.app.config, "DESKTOP", True)
    assert client.get("/settings/depinfo").status_code == 405
    assert client.post("/settings/depinfo", headers={"Origin": "https://example.org"}).status_code == 403
    fetch.assert_not_called()
    assert b"pip install" not in client.post("/settings/depinfo").data
    monkeypatch.setitem(m.app.config, "DESKTOP", False)
    assert b"pip install" in client.post("/settings/depinfo").data
    assert fetch.call_count == 1
    monkeypatch.setattr(m, "_deps_cache", (0, info))
    client.post("/settings/depinfo")
    assert fetch.call_count == 2


@pytest.mark.parametrize("inplace", [True, False])
def test_dependency_check_requires_explicit_click(live_page, inplace, monkeypatch):
    from playwright.sync_api import expect

    check = Mock(return_value={"current": "1.2.3", "latest": "1.2.4", "update_available": True})
    monkeypatch.setattr(m, "drafthorse_version_info", check)
    page = open_editor(live_page, "/" if inplace else "/validate")
    if inplace:
        page.locator("#settings-toggle").click()
    button = page.locator("#check-deps-btn")
    expect(button).to_contain_text("PyPI")
    check.assert_not_called()
    button.click()
    expect(page.locator("#deps-card")).to_contain_text("1.2.4")
    check.assert_called_once_with()


def test_legacy_multipart_preview_accepts_long_invoices(client):
    fields = dict(description="Design", quantity="1", unit="C62", unit_price="100",
                  item_discount="", item_discount_type="pct", item_discount_reason="",
                  item_start="", item_end="")
    data = {**FORM, **{key: [value] * 110 for key, value in fields.items()}}
    for encoding in ("application/x-www-form-urlencoded", "multipart/form-data"):
        response = client.post("/preview-html", data=data, content_type=encoding)
        assert response.status_code == 200
        assert len(html.fromstring(response.data).xpath('//table[@class="items"]/tbody/tr')) == 110
    assert client.post("/validate", data=data, content_type="multipart/form-data").status_code == 413
