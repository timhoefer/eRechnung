"""Regression checks for the invoice form, including its non-export POSTs."""

import json
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs

import pytest
from helpers import export_invoice
from test_archive_action_revisions import archive_row
from test_browser_workflows import browser as browser
from test_browser_workflows import (
    choose_currency,
    fill_invoice,
    inject_currency,
    open_editor,
    open_language_option,
    submit_invoice,
)
from test_browser_workflows import live_page as live_page
from test_export_consistency import exported_files
from test_invoice_revisions import SOURCE
from test_issuer_profiles import FORM, SELLER, add_issuer
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation
from test_review_regressions import seed_archive

import app as m


def test_price_enter_never_saves_a_customer_or_exports_implicitly(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    fill_invoice(page)
    calls = []
    page.on("request", lambda r: calls.append(r.url) if "/customers/save" in r.url or "/generate" in r.url else None)
    price = page.locator("[name=unit_price]")
    price.press("Enter")
    page.wait_for_load_state("networkidle")
    assert not calls and not m.load_customers() and not list(m.OUTPUT_DIR.glob("*.pdf"))
    expect(price).to_have_value(FORM["unit_price"])

    # Keyboard activation of an explicit button must still work.
    with page.expect_response("**/customers/save*") as saved:
        page.locator("#cust-save-btn").press("Enter")
    assert saved.value.ok
    assert [customer["name"] for customer in m.load_customers()] == [FORM["buyer_name"]]


def block_session_storage(page):
    page.add_init_script("""Object.defineProperty(window, 'sessionStorage', {
        get() { throw new DOMException('Session storage denied', 'SecurityError'); }
    });""")


def test_blocked_session_storage_preserves_editor_draft_and_export(live_page, fast_generation):
    from playwright.sync_api import expect

    page, _ = live_page
    block_session_storage(page)
    open_editor(live_page)
    expect(page.frame_locator("#preview-frame").locator(".grand .amt")).to_be_visible()
    fill_invoice(page, unit_price="invalid")

    # A language switch needs a saved draft. Stay in the editor when it fails.
    open_language_option(page).click()
    expect(page.locator("#toast")).to_have_text(page.evaluate("window.MSG_ACTION_FAILED"))
    assert submit_invoice(page) == 422
    price = page.locator("[name=unit_price]")
    expect(price).to_have_value("invalid")
    expect(page.locator("[name=buyer_name]")).to_have_value(FORM["buyer_name"])
    price.fill("100")
    assert submit_invoice(page) == 200
    assert (m.OUTPUT_DIR / SOURCE).is_file()


def test_designer_inputs_do_not_recalculate_the_invoice(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    page.evaluate("""() => {
        const recalculate = window.recalc;
        window.recalcCalls = 0;
        window.recalc = () => { window.recalcCalls++; return recalculate(); };
    }""")
    page.locator("[name=unit_price]").fill("100")
    assert page.evaluate("window.recalcCalls") > 0
    page.locator("#design-open").click()
    expect(page.locator("#design-save")).to_be_enabled()
    before = page.evaluate("window.recalcCalls")
    color = page.locator("#design-color-text")
    color.fill("#123456")
    color.blur()
    expect(color).to_have_value("#123456")
    assert page.evaluate("window.recalcCalls") == before


@pytest.mark.parametrize("field,invalid", [("item_discount", "-5"), ("quantity", "1e13")])
def test_item_amount_out_of_range_warns_and_recovers(live_page, field, invalid):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    fill_invoice(page, language="de")
    page.locator("#items .add-extras").click()
    control = page.locator(f"[name={field}]")
    control.fill(invalid)
    hint = page.locator("#totals-provisional")
    expect(hint).to_be_visible()
    control.fill("1")
    expect(hint).to_be_hidden()


def test_country_change_updates_totals_and_clears_previous_vat_error(live_page, fast_generation):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    fill_invoice(page)
    country, vat = page.locator('#buyer_country'), page.locator('[name=buyer_vat_id]')
    treatment, grand = page.locator('#tax_treatment'), page.locator('#t-grand')
    expect(grand).to_have_text(page.evaluate('fmt(119)'))
    country.select_option('AT')
    expect(treatment).to_have_value('eu_reverse')
    expect(grand).to_have_text(page.evaluate('fmt(100)'))
    page.locator('#generate-btn').click()
    assert vat.evaluate('el => el.validity.customError')
    country.select_option('US')
    page.locator('#generate-btn').click()
    assert vat.evaluate('el => el.validity.customError')
    treatment.select_option('non_eu_g')
    assert vat.evaluate('el => el.validity.valid')
    country.select_option('AT')
    page.locator('#generate-btn').click()
    country.select_option('DE')
    expect(treatment).to_have_value('de_19')
    expect(grand).to_have_text(page.evaluate('fmt(119)'))
    assert vat.evaluate('el => el.validity.valid')
    assert submit_invoice(page) == 200


@pytest.mark.parametrize('width,height', [(960, 640), (1280, 1000)])
def test_missing_vat_is_visible_before_focus_can_move_again(live_page, width, height):
    page = open_editor(live_page)
    fill_invoice(page)
    page.locator('#buyer_country').select_option('AT')
    page.set_viewport_size({'width': width, 'height': height})
    vat = page.locator('[name=buyer_vat_id]')
    # Set up and check both positions within the same event turn. Moving focus
    # or resizing between calls can trigger WebKit's own deferred scroll.
    assert vat.evaluate("""el => {
        window.scrollTo({top: document.documentElement.scrollHeight, behavior: 'instant'});
        if (el.getBoundingClientRect().bottom >= 0) throw new Error("VAT field already visible");
        document.getElementById('generate-btn').click();
        const rect = el.closest('label').getBoundingClientRect();
        return document.activeElement === el && el.validity.customError
            && Math.round(rect.top) >= 0 && Math.round(rect.bottom) <= window.innerHeight;
    }""")


def test_picking_saved_customer_revalidates_vat_and_price(live_page):
    from playwright.sync_api import expect

    m._write_json(m.CUSTOMERS_FILE, [{'name': 'Inland', 'country': 'DE'}])
    page = open_editor(live_page)
    fill_invoice(page)
    page.locator('#buyer_country').select_option('AT')
    page.locator('#generate-btn').click()
    vat = page.locator('[name=buyer_vat_id]')
    assert vat.evaluate('el => el.validity.customError')
    page.locator('[name=buyer_name]').fill('Inl')
    page.locator('.combo-menu:visible .combo-opt').click()
    page.locator('#customer-switch-dialog [value=discard]').click()
    expect(page.locator('#buyer_country')).to_have_value('DE')
    expect(page.locator('#t-grand')).to_have_text(page.evaluate('fmt(119)'))
    assert vat.evaluate('el => el.validity.valid')


@pytest.mark.parametrize('switch_language', [False, True])
def test_cancel_reference_and_due_date_are_only_submitted_when_applicable(live_page, switch_language):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    kind = page.locator('#doc_type')
    due = page.locator('[name=due_date]')
    initial_due_date = due.input_value()
    kind.select_option('381')
    expect(due).to_be_disabled()
    expect(due).to_be_hidden()
    page.locator('[name=ref_number]').fill('EXTERNAL-STALE')
    page.locator('[name=ref_date]').fill('2026-03-01')
    for doc_type in ('380', '386'):
        kind.select_option(doc_type)
        if switch_language and doc_type == '380':
            with page.expect_navigation():
                open_language_option(page).click()
            expect(kind).to_have_value(doc_type)
        values = page.evaluate('Object.fromEntries(new FormData(document.getElementById("invoice-form")))')
        assert not {'ref_number', 'ref_date', '_auto_ref_number'} & values.keys()
        assert values['due_date'] == initial_due_date
    kind.select_option('384')
    expect(page.locator('[name=ref_number]')).to_have_value('EXTERNAL-STALE')
    expect(page.locator('[name=ref_date]')).to_be_enabled()
    expect(page.locator('[name=ref_date]')).to_have_value('2026-03-01')


@pytest.mark.parametrize('manual', [False, True])
def test_language_switch_during_cancellation_preserves_invoice_deadline(live_page, manual):
    page = open_editor(live_page)
    issue = date.today()
    fill_invoice(page, issue_date=issue.isoformat(), buyer_payment_term_days='47')
    due = page.locator('[name=due_date]')
    expected = issue + timedelta(days=47)
    assert due.input_value() == expected.isoformat()
    if manual:
        expected += timedelta(days=3)
        due.fill(expected.isoformat())
    kind = page.locator('#doc_type')
    kind.select_option('381')
    with page.expect_navigation():
        open_language_option(page).click()
    assert kind.input_value() == '381'
    assert due.is_disabled() and due.is_hidden()
    assert not page.locator('#invoice-form').evaluate('form => new FormData(form).has("due_date")')
    kind.select_option('380')
    assert page.locator('[name=buyer_payment_term_days]').input_value() == '47'
    assert due.input_value() == expected.isoformat()
    assert submit_invoice(page) == 200
    pdf, xml = exported_files('en16931')
    assert expected.strftime('%d.%m.%Y') in pdf
    assert xml.findtext('.//{*}DueDateDateTime/{*}DateTimeString') == expected.strftime('%Y%m%d')
    archived = json.loads((m.OUTPUT_DIR / SOURCE).with_suffix('.json').read_bytes())
    assert archived['invoice']['due_date'] == expected.isoformat()


@pytest.mark.parametrize('kind', ['381', '380'])
def test_rejected_export_preserves_inactive_dates_only_in_the_editor(live_page, fast_generation, kind):
    page = open_editor(live_page)
    issue = date.today()
    fill_invoice(page, issue_date=issue.isoformat(), buyer_payment_term_days='47')
    due = (issue + timedelta(days=51)).isoformat()
    reference = (issue - timedelta(days=7)).isoformat()
    page.locator('[name=due_date]').fill(due)
    doc_type = page.locator('#doc_type')
    doc_type.select_option('381')
    page.locator('[name=ref_number]').fill('EXTERNAL-FOO')
    page.locator('[name=ref_date]').fill(reference)
    doc_type.select_option(kind)
    inject_currency(page, '1X2')
    assert submit_invoice(page) == 422
    inactive = {'due_date'} if kind == '381' else {'ref_number', 'ref_date', '_auto_ref_number'}
    assert not inactive.intersection(page.evaluate('Object.keys(window.SUBMITTED_FORM)'))
    assert page.locator('[name=due_date]').input_value() == due
    with page.expect_navigation():
        open_language_option(page).click()
    doc_type.select_option('384')
    assert page.locator('[name=buyer_payment_term_days]').input_value() == '47'
    assert page.locator('[name=due_date]').input_value() == due
    assert page.locator('[name=ref_number]').input_value() == 'EXTERNAL-FOO'
    assert page.locator('[name=ref_date]').input_value() == reference
    doc_type.select_option(kind)
    choose_currency(page, 'EUR', confirm=True)
    assert submit_invoice(page) == 200
    archived = json.loads((m.OUTPUT_DIR / SOURCE).with_suffix('.json').read_bytes())['invoice']
    assert archived['due_date'] == (None if kind == '381' else due)
    assert archived['ref_number'] == ('EXTERNAL-FOO' if kind == '381' else None)
    assert archived['ref_date'] == (reference if kind == '381' else None)
    assert not any(key.startswith('_draft_') for key in archived)


@pytest.mark.parametrize('language,edit', [('de', True), ('en', True), ('en', False)])
def test_export_rechecks_invoice_after_pending_seller_save(live_page, fast_generation, language, edit):
    from playwright.sync_api import expect

    page, base = live_page
    page.context.add_cookies([{'name': 'lang', 'value': language, 'url': base}])
    page = open_editor(live_page)
    fill_invoice(page)
    button = page.locator('#generate-btn')
    held = []
    page.route('**/settings/autosave*', lambda route: held.append(route), times=1)
    with page.expect_request('**/settings/autosave*'):
        button.click()
    expect(button).to_be_disabled()
    if edit:
        price = page.locator('#invoice-form [name=unit_price]')
        price.fill('123')
        held.pop().continue_()
        expect(page.locator('#toast')).to_have_text(m.translate(language)['export_draft_changed'])
        expect(button).to_be_enabled()
        expect(price).to_have_value('123')
        assert not list(m.OUTPUT_DIR.glob('*.json'))
        assert not list(m.OUTPUT_DIR.glob('*.pdf'))
        assert submit_invoice(page) == 200
    else:
        with page.expect_navigation() as response:
            held.pop().continue_()
        assert response.value.status == 200
    archived = json.loads((m.OUTPUT_DIR / SOURCE).with_suffix('.json').read_bytes())
    assert Decimal(archived['items'][0]['unit_price']) == (123 if edit else 100)


def test_export_requires_new_click_after_confirming_changed_default_bank(live_page, fast_generation):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    fill_invoice(page)
    page.locator('#master-data > summary').click()
    bank = page.locator('#bank-account-select')
    original = bank.input_value()
    held = []
    page.route('**/settings/autosave*', lambda route: held.append(route), times=1)
    with page.expect_request('**/settings/autosave*'):
        page.locator('#generate-btn').click()
    page.locator('#settings-form [name=iban]').fill('DE89370400440532013000')
    changed = bank.input_value()
    assert changed != original
    held.pop().continue_()
    page.locator('#change-confirm-button').click()
    expect(page.locator('#toast')).to_have_text(m.translate('de')['export_draft_changed'])
    expect(page.locator('#generate-btn')).to_be_enabled()
    assert not list(m.OUTPUT_DIR.glob('*.json'))
    assert submit_invoice(page) == 200
    archived = json.loads((m.OUTPUT_DIR / SOURCE).with_suffix('.json').read_bytes())
    assert archived['invoice']['bank_account'] == changed


@pytest.mark.parametrize('export_first', [True, False])
def test_export_and_language_switch_do_not_start_competing_saves(live_page, fast_generation, export_first):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    fill_invoice(page)
    export = page.locator('#generate-btn')
    held = []
    # Also intercept any spurious retry so a regression cannot flood the test server.
    page.route('**/settings/autosave*', lambda route: held.append(route))
    with page.expect_request('**/settings/autosave*'):
        (export if export_first else open_language_option(page)).click()
    price = page.locator('[name=unit_price]')
    price.fill('123')
    (open_language_option(page) if export_first else export).click()
    if export_first:
        held[0].continue_()
        expect(page.locator('#toast')).to_have_text(m.translate('de')['export_draft_changed'])
    else:
        with page.expect_navigation():
            held[0].continue_()
        expect(page.locator('html')).to_have_attribute('lang', 'en')
    assert len(held) == 1
    expect(price).to_have_value('123')
    expect(export).to_be_enabled()
    assert not list(m.OUTPUT_DIR.glob('*.json'))


@pytest.mark.parametrize("stop", ["request", "browser", "no-navigation-api", "after-save"])
def test_interrupted_export_leaves_navigation_available_without_a_retry(live_page, fast_generation, client, stop):
    from playwright.sync_api import expect

    issuer, _ = add_issuer(client)
    if stop == "no-navigation-api":
        live_page[0].add_init_script("Object.defineProperty(window, 'navigation', {value: undefined})")
    page = open_editor(live_page)
    fill_invoice(page, unit_price="123")
    attempts = []
    page.on("request", lambda req: attempts.append(req) if "/generate" in req.url else None)
    if stop == "browser" and page.context.browser.browser_type.name != "chromium":
        pytest.skip("Page.stopLoading is a Chromium DevTools command")
    devtools = page.context.new_cdp_session(page) if stop == "browser" else None

    def interrupt(route):
        if devtools:
            # Stop the native navigation after handoff but before the POST reaches Flask.
            devtools.send("Page.stopLoading")
        else:
            if stop == "after-save":
                # The server committed the invoice, but the result page never arrived.
                assert route.fetch().status == 200
            route.abort("aborted")

    page.route("**/generate*", interrupt)
    with page.expect_event("requestfailed", predicate=lambda req: "/generate" in req.url):
        page.locator("#generate-btn").click(no_wait_after=True)
    expect(page.locator("#invoice-form")).to_be_visible()
    if stop == "browser":
        expect(page.locator("#generate-btn")).to_be_enabled()
    page.locator("#issuer-select").select_option(issuer)
    dialog = page.locator("#issuer-switch-dialog")
    expect(dialog).to_be_visible()
    dialog.press("Escape")
    expect(page.locator("#issuer-select")).to_have_value("default")
    with page.expect_navigation():
        open_language_option(page).click()
    expect(page.locator("html")).to_have_attribute("lang", "en")
    expect(page.locator("[name=unit_price]")).to_have_value("123")
    expect(page.locator("#generate-btn")).to_be_enabled()
    assert len(attempts) == 1
    if stop == "after-save":
        expect(page.locator("#number-warning")).to_be_visible()
        assert len(list(m.OUTPUT_DIR.glob("*.json"))) == 1
    else:
        assert not list(m.OUTPUT_DIR.glob("*.json"))


@pytest.mark.parametrize("destination", ["export", "fresh"])
def test_superseded_language_switch_cannot_repopulate_a_new_invoice(live_page, fast_generation, destination):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    price = page.locator("[name=unit_price]")
    default_price = price.input_value()
    fill_invoice(page, unit_price="123")
    page.locator("#doc_type").select_option("381")
    page.locator("[name=ref_number]").fill("TEMP-OTHER-INVOICE")
    page.locator("#doc_type").select_option("380")
    english = open_language_option(page)
    english.scroll_into_view_if_needed()
    button = page.locator("#generate-btn").bounding_box()
    held = []
    page.route("**/setlang/**", lambda route: held.append(route), times=1)
    with page.expect_request("**/setlang/**"):
        english.click(no_wait_after=True)
    if destination == "export":
        # A locator would wait for the pending redirect, unlike a real click.
        exports = []
        page.on("request", lambda req: exports.append(req) if req.method == "POST" and "/generate" in req.url else None)
        with page.expect_request("**/generate*"):
            page.mouse.click(button["x"] + 6, button["y"] + 6)
        page.wait_for_url("**/generate*")
        assert len(list(m.OUTPUT_DIR.glob("*.json"))) == 1
        with page.expect_navigation():
            page.locator(".actions a.link").click()
        expect(page.locator("#invoice-number")).not_to_have_value(FORM["number"])
        assert len(exports) == 1
    else:
        page.goto(live_page[1] + "/?issuer=default")
    expect(page.locator("[name=buyer_name]")).to_have_value("")
    expect(price).to_have_value(default_price)
    expect(page.locator("[name=ref_number]")).to_have_value("")
    assert not page.evaluate("Object.keys(sessionStorage).some(k => k.startsWith(window.EditorDrafts.key()))")
    assert not page.evaluate("location.hash")


@pytest.mark.parametrize("path,stop", [("/", False), ("/?issuer=default", False), ("/", True)])
def test_master_reload_restores_the_draft_only_at_its_destination(live_page, fast_generation, client, path, stop):
    from playwright.sync_api import expect

    template = dict(FORM, number=FORM["number"] + "-OLD", buyer_name="Archive Customer", unit_price="494")
    assert export_invoice(client, data=template).status_code == 200
    link = archive_row(client).xpath('.//a[@data-load-invoice and contains(@href, "from=")]/@href')[0]
    page = open_editor(live_page, path)
    fill_invoice(page)
    page.locator("#doc_type").select_option("381")
    reference = page.locator("[name=ref_number]")
    reference.fill("TEMP-OTHER-INVOICE")
    page.locator("#doc_type").select_option("380")
    m.save_seller(dict(SELLER, name="Updated issuer"))
    with page.expect_response("**/settings/autosave*") as response:
        page.locator("#generate-btn").click()
    assert response.value.status == 409
    reload = page.locator("#master-reload")
    if stop:
        page.route("**/?issuer=default*", lambda route: route.abort("aborted"), times=1)
        with page.expect_event("requestfailed", predicate=lambda req: req.is_navigation_request()):
            reload.click(no_wait_after=True)
        page.goto(live_page[1] + link)
        expected = template
    else:
        with page.expect_navigation():
            reload.click()
        expected = FORM
    expect(page.locator("#settings-form [name=name]")).to_have_value("Updated issuer")
    expect(page.locator("[name=buyer_name]")).to_have_value(expected["buyer_name"])
    expect(page.locator("[name=unit_price]")).to_have_value(expected["unit_price"])
    expect(reference).to_have_value("" if stop else "TEMP-OTHER-INVOICE")
    assert not page.evaluate("Object.keys(sessionStorage).some(k => k.startsWith(window.EditorDrafts.key()))")
    assert not page.evaluate("location.hash")


@pytest.mark.parametrize("handoff", ["session", "interrupted", "blocked", "missing_helper"])
def test_cancelled_customer_confirmation_restores_only_the_intended_invoice(live_page, fast_generation, handoff):
    from playwright.sync_api import expect

    m._write_json(m.CUSTOMERS_FILE, [{"name": FORM["buyer_name"], "city": "Nürnberg", "country": "DE"}])
    if handoff == "blocked":
        block_session_storage(live_page[0])
    if handoff == "missing_helper":
        live_page[0].route("**/static/invoice_draft.js*", lambda route: route.abort())
    page = open_editor(live_page)
    fill_invoice(page)
    page.locator("#doc_type").select_option("381")
    page.locator("[name=ref_number]").fill("TEMP-OTHER-INVOICE")
    page.locator("#doc_type").select_option("380")
    assert submit_invoice(page) == 428
    cancel = page.locator("[form=change-cancel-form]")
    stop = handoff == "interrupted"
    if stop:
        page.route("**/?issuer=default*", lambda route: route.abort("aborted"), times=1)
        with page.expect_event("requestfailed", predicate=lambda req: req.is_navigation_request()):
            cancel.click(no_wait_after=True)
        page.goto(live_page[1] + "/")
    else:
        if handoff == "blocked":
            # Never post the draft if revocation failed. A retry must still work.
            page.route("**/changes/cancel*", lambda route: route.fulfill(status=503), times=1)
            cancel.click()
            expect(page.locator("#change-cancel-error")).to_be_visible()
        with page.expect_navigation() as restored:
            cancel.click()
        if handoff in ("blocked", "missing_helper"):
            request = restored.value.request
            assert request.method == "POST" and "/generate" in request.url
            fields = parse_qs(request.post_data, keep_blank_values=True)
            assert fields["_restore_draft"] == ["1"] and "_change_confirmation" not in fields
    assert page.locator("[name=buyer_name]").input_value() == ("" if stop else FORM["buyer_name"])
    assert page.locator("[name=ref_number]").input_value() == ("" if stop else "TEMP-OTHER-INVOICE")
    if handoff != "blocked":
        assert not page.evaluate("Object.keys(sessionStorage).some(k => k.startsWith(window.EditorDrafts.key()))")
    assert m.load_customers()[0]["city"] == "Nürnberg"
    assert not list(m.OUTPUT_DIR.glob("*.json"))


def test_issuer_switch_protects_partial_drafts_without_prompting_on_defaults(live_page, client):
    from playwright.sync_api import expect

    issuer, _ = add_issuer(client)
    page = open_editor(live_page)
    assert not page.evaluate('invoiceHasContent()')
    page.locator('#add-order-reference').click()
    page.locator('[name=order_reference]').fill('PO-FICTIONAL')
    page.locator('#issuer-select').select_option(issuer)
    dialog = page.locator('#issuer-switch-dialog')
    expect(dialog).to_be_visible()
    dialog.press('Escape')
    expect(page.locator('#issuer-select')).to_have_value('default')
    expect(page.locator('[name=order_reference]')).to_have_value('PO-FICTIONAL')
    page.locator('#del-order-reference').click()
    assert not page.evaluate('invoiceHasContent()')
    # Editing the only account changes its generated key, not the invoice selection.
    page.locator('#settings-form [name=bank_name]').evaluate("""field => {
        field.value = 'Updated bank';
        field.dispatchEvent(new Event('input', {bubbles: true}));
    }""")
    assert not page.evaluate('invoiceHasContent()')
    for name in ('note', 'buyer_contact', 'unit_price'):
        field = page.locator(f'#invoice-form [name={name}]')
        before = field.input_value()
        field.fill('12')
        assert page.evaluate('invoiceHasContent()')
        field.fill(before)
        assert not page.evaluate('invoiceHasContent()')
    page.locator('#doc_type').select_option('384')
    assert not page.evaluate('invoiceHasContent(true)')
    assert page.evaluate('invoiceHasContent()')


def test_live_preview_fits_the_viewport_and_resizes_with_height(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    column = page.locator('.preview-col')
    frame = page.locator('#preview-frame')
    expect(page.frame_locator('#preview-frame').locator('[data-design-module="header"]')).to_be_visible()

    def check_desktop():
        spacing = page.locator('.preview-actions').evaluate("""el => {
            const style = getComputedStyle(el);
            return [style.padding, style.rowGap];
        }""")
        assert spacing == ['16px', '12px']
        # Intersection checks also catch clipping inside the preview's overflow wrapper.
        for element in (frame, page.locator('#generate-btn'), page.locator('#settings-toggle'),
                        page.locator('.preview-note')):
            expect(element).to_be_in_viewport(ratio=0.995)
        left, right = page.locator('.form-pane').bounding_box(), column.bounding_box()
        assert right['x'] >= left['x'] + left['width']
        assert right['width'] >= 420
        sheet = frame.bounding_box()
        assert abs(sheet['height'] - sheet['width'] * 297 / 210) < 1
        return right['width'], sheet['width']

    page.set_viewport_size({'width': 1728, 'height': 1084})
    page.wait_for_function("document.querySelector('#preview-frame').getBoundingClientRect().width > 420")
    large_column, large_sheet = check_desktop()
    page.set_viewport_size({'width': 1728, 'height': 800})
    small_column, small_sheet = check_desktop()
    assert small_column < large_column and small_sheet < large_sheet
    page.evaluate('window.scrollTo(0, 400)')
    assert check_desktop() == (small_column, small_sheet)
    page.locator('.disclaimer > summary').click()
    page.evaluate('window.scrollTo(0, document.body.scrollHeight)')
    expect(column).to_be_in_viewport(ratio=1)

    page.evaluate('window.scrollTo(0, 0)')
    page.set_viewport_size({'width': 1101, 'height': 900})
    check_desktop()
    page.set_viewport_size({'width': 1100, 'height': 900})
    form = page.locator('.form-pane').bounding_box()
    assert column.bounding_box()['y'] >= form['y'] + form['height']


def test_short_window_fits_archive_pdf_but_keeps_xml_full_width(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    page.set_viewport_size({'width': 1280, 'height': 720})
    page.locator('#settings-toggle').click()
    frame = page.locator('#preview-frame')
    wrap = page.locator('.preview-frame-wrap')
    # Check the viewer's geometry independently of native PDF plugin support.
    def select_document(kind):
        page.locator('#settings-pane').evaluate("""(pane, kind) => {
            const row = document.createElement('div');
            row.className = 'arch-row';
            row.dataset.previewUrl = 'about:blank?' + kind;
            row.dataset.previewType = kind;
            pane.append(row);
            row.dispatchEvent(new MouseEvent('mouseover', {bubbles: true}));
        }""", kind)

    select_document('pdf')
    expect(frame).to_be_in_viewport(ratio=0.995)
    sheet, area = frame.bounding_box(), wrap.bounding_box()
    assert sheet['width'] < area['width']
    assert abs(sheet['height'] - sheet['width'] * 297 / 210) < 1
    assert abs(2 * (sheet['x'] - area['x']) + sheet['width'] - area['width']) < 1
    select_document('xml')
    assert frame.bounding_box()['width'] == wrap.bounding_box()['width']


def test_long_invoice_previews_preserve_repeated_and_hidden_fields(live_page, fast_generation):
    page = open_editor(live_page)
    with page.expect_response(lambda r: '/preview-html' in r.url and 'Stra%C3%9Fe' in (r.request.post_data or '')) as mini:
        page.locator('#items').evaluate("""items => {
            for (let i = 1; i < 110; i++) items.append(items.firstElementChild.cloneNode(true));
            items.querySelectorAll('[name=description]').forEach((el, i) => el.value = 'Straße & ' + i);
            updatePreview(true);
        }""")
    with page.expect_response('**/preview-pdf*') as full:
        page.locator('#preview-expand').click()
    for result in (mini.value, full.value):
        assert result.ok
        assert result.request.headers['content-type'].startswith('application/x-www-form-urlencoded')
        fields = parse_qs(result.request.post_data, keep_blank_values=True)
        assert fields['description'] == [f'Straße & {i}' for i in range(110)]
        assert len(fields['item_discount_reason']) == 110


def test_missing_field_names_do_not_interrupt_preview_or_shift_following_prices(live_page):
    page = open_editor(live_page)
    fill_invoice(page)
    page.locator('#add-row').click()
    page.locator('[name=description]').last.fill('Editing')
    page.locator('[name=unit_price]').last.fill('50')
    # The controls still exist, but FormData omits inputs without a name.
    first = page.locator('#items .item').first
    first.locator('.qty, .unit, .price').evaluate_all("els => els.forEach(el => el.removeAttribute('name'))")
    first.locator('.price').fill('200')
    assert first.locator('.line-sum').inner_text() == '200,00'
    assert page.locator('#t-grand').inner_text() == '297,50'
    assert submit_invoice(page) == 422
    assert not list(m.OUTPUT_DIR.iterdir())
    assert first.locator('.price').input_value() == ''
    assert page.locator('[name=unit_price]').last.input_value() == '50'


def test_missing_control_keeps_later_sums_aligned_and_blocks_partial_customer_save(live_page):
    page = open_editor(live_page)
    fill_invoice(page)
    page.locator('#add-row').click()
    page.locator('[name=description]').last.fill('Editing')
    page.locator('#items .unit').first.evaluate('el => el.remove()')
    page.locator('[name=unit_price]').last.fill('50')
    assert page.locator('#items .line-sum').all_inner_texts() == ['—', '50,00']
    assert page.locator('#totals-provisional').is_visible()
    assert page.locator('#t-grand').inner_text() == '59,50'
    page.evaluate('saveCustomerItems()')
    assert page.locator('#toast').inner_text() == page.evaluate('window.MSG_ACTION_FAILED')
    assert not page.evaluate('savedItemsPool().length')


def test_currency_preview_and_discount_labels_recover_after_invalid_input(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    fill_invoice(page, language='de')
    currency = page.locator('[name=currency]')
    hint = page.locator('#totals-invalid-currency')
    preview = page.frame_locator('#preview-frame').locator('.grand .amt')
    discounts = page.locator('.disc-type option[value=abs]')
    for value in ('', 'ZZZ', 'uſd'):
        inject_currency(page, value)
        expect(discounts).to_have_text(['?', '?'])
        expect(hint).to_be_visible()
        expect(preview).to_have_text('? 119,00')
    assert submit_invoice(page) == 422
    expect(currency).to_have_value('uſd')
    expect(currency).to_have_attribute('aria-invalid', 'true')
    expect(page.locator('#currency-trigger')).to_have_attribute('aria-invalid', 'true')
    assert not list(m.OUTPUT_DIR.iterdir())

    choose_currency(page, 'usd', confirm=True)
    expect(page.locator('#currency-trigger')).not_to_have_attribute('aria-invalid', 'true')
    expect(hint).to_be_hidden()
    expect(discounts).to_have_text(['$', '$'])
    expect(preview).to_have_text('USD 119,00')
    assert submit_invoice(page) == 200
    _, xml = exported_files('en16931')
    assert xml.findtext('.//{*}InvoiceCurrencyCode') == 'USD'


def test_invalid_second_price_is_not_a_free_line(live_page, fast_generation):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    fill_invoice(page, language='de')
    page.locator('#add-row').click()
    row = page.locator('#items .item').nth(1)
    row.locator('[name=description]').fill('Editing')
    row.locator('[name=quantity]').fill('2')
    price = row.locator('[name=unit_price]')
    provisional = page.locator('#totals-provisional')
    preview = page.frame_locator('#preview-frame')
    amounts = preview.locator('table.items tbody tr').nth(1).locator('td:nth-last-child(-n+2)')

    # The initial zero is a valid free line, even with a nonzero quantity.
    assert provisional.is_hidden()
    expect(row.locator('.line-sum')).to_have_text('0,00')
    expect(amounts).to_have_text(['EUR 0,00', 'EUR 0,00'])

    price.fill('50 EUR')
    assert provisional.is_visible()
    expect(row.locator('.line-sum')).to_have_text('—')
    expect(page.locator('#t-grand')).to_have_text('119,00')
    expect(amounts).to_have_text(['—', '—'])
    expect(preview.locator('.grand .amt')).to_have_text('EUR 119,00')
    assert submit_invoice(page) == 422
    assert not list(m.OUTPUT_DIR.iterdir())
    expect(price).to_have_value('50 EUR')
    expect(price).to_have_attribute('aria-invalid', 'true')

    price.fill('50')
    assert provisional.is_hidden()
    expect(row.locator('.line-sum')).to_have_text('100,00')
    expect(page.locator('#t-grand')).to_have_text('238,00')
    expect(amounts).to_have_text(['EUR 50,00', 'EUR 100,00'])
    expect(preview.locator('.grand .amt')).to_have_text('EUR 238,00')
    assert submit_invoice(page) == 200


@pytest.mark.parametrize('field,invalid,label,total_selector,preview_total', [
    ('discount', '12 EUR', 'Gesamtrabatt', '#t-due', '227,99'),
    ('prepaid', '10 EUR', 'Anzahlung', '#t-grand', '208,25'),
])
def test_invalid_adjustment_warns_before_export_and_recovers(live_page, field, invalid, label,
                                                             total_selector, preview_total):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    fill_invoice(page, language='de', unit_price='200')
    valid = {'discount': '12,50', 'prepaid': '10,005'}
    for name, value in valid.items():
        page.locator('#add-' + name).click()
        page.locator('#' + name).fill(value)
    page.locator('[name=discount_reason]').fill(' Loyalty ')
    page.locator('[name=prepaid_ref]').fill(' ADV-4 ')
    hint = page.locator('#totals-provisional')
    preview = page.frame_locator('#preview-frame').locator('.grand .amt')
    amount = page.locator('#' + field)
    assert hint.is_hidden()
    amount.fill(invalid)
    assert hint.is_visible()
    assert label in hint.inner_text()
    # The other, valid deduction still applies.
    expect(page.locator(total_selector)).to_have_text(preview_total)
    expect(preview).to_have_text('EUR ' + preview_total)
    assert submit_invoice(page) == 422
    assert not list(m.OUTPUT_DIR.iterdir())
    assert hint.is_visible()
    expect(amount).to_have_value(invalid)
    expect(amount).to_have_attribute('aria-invalid', 'true')

    amount.fill(valid[field])
    assert hint.is_hidden()
    expect(page.locator('#t-due')).to_have_text('198,24')
    expect(preview).to_have_text('EUR 198,24')
    assert submit_invoice(page) == 200
    text, xml = exported_files('en16931')
    assert 'EUR 198,24' in text
    assert xml.findtext('.//{*}DuePayableAmount') == '198.24'
    invoice = json.loads(next(m.OUTPUT_DIR.glob('*.json')).read_bytes())['invoice']
    assert (invoice['discount'], invoice['discount_type'], invoice['prepaid']) == ('12.50', 'pct', '10.005')
    assert (invoice['discount_reason'], invoice['prepaid_ref']) == ('Loyalty', 'ADV-4')


def test_adjustment_hint_tracks_remaining_errors_after_language_switch_and_removal(live_page):
    page = open_editor(live_page)
    fill_invoice(page)
    hint = page.locator('#totals-provisional')
    for field in ('discount', 'prepaid'):
        page.locator('#add-' + field).click()
        amount = page.locator('#' + field)
        for value in ('', ' ', '-0', '1e-12', '1.234,56'):
            amount.fill(value)
            assert hint.is_hidden(), (field, value)
        for value in ('-1', '1e-13', '\ufeff0', '12 %'):
            amount.fill(value)
            assert hint.is_visible(), (field, value)
        amount.fill('0')
    page.locator('#discount').fill('-1')
    page.locator('#prepaid').fill('1e13')
    with page.expect_navigation():
        open_language_option(page).click()
    assert hint.is_visible()
    warnings = hint.inner_text().lower()
    assert 'discount' in warnings and 'prepayment' in warnings
    page.locator('#del-discount').click()
    assert hint.is_visible()
    assert 'discount' not in hint.inner_text().lower()
    page.locator('[name=unit_price]').fill('invalid')
    page.locator('#del-prepaid').click()
    assert hint.is_visible()
    assert 'prepayment' not in hint.inner_text().lower()
    page.locator('[name=unit_price]').fill('100')
    assert hint.is_hidden()


def test_customer_items_keep_row_order_and_omit_invoice_only_fields(live_page):
    page = open_editor(live_page)
    fill_invoice(page)
    page.locator('#items .add-extras').click()
    page.locator('[name=item_discount]').fill('5')
    page.locator('[name=item_discount_reason]').fill('Project discount')
    page.locator('#add-row').click()  # leave an empty middle row
    page.locator('#add-row').click()
    page.locator('[name=description]').last.fill('Free review')

    with page.expect_response('**/customers/items/save*') as response:
        page.locator('#save-items').click()
    assert response.value.ok
    fields = parse_qs(response.value.request.post_data, keep_blank_values=True)
    assert fields['description'] == ['Design', '', 'Free review']
    assert fields['unit_price'] == ['100', '0', '0']
    assert not any(key.startswith('item_') for key in fields)
    assert response.value.json()['items'] == [
        dict(description='Design', quantity='1', unit='C62', unit_price='100'),
        dict(description='Free review', quantity='1', unit='HUR', unit_price='0'),
    ]


def test_saved_items_refresh_customer_and_invalid_edit_preserves_saved_items(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    fill_invoice(page)
    page.locator('#save-items').click()
    expect(page.locator('#items-status')).to_contain_text('(1)')
    assert page.evaluate('selectedSavedCustomer().name') == 'Example Client'
    assert page.evaluate('savedItemsPool()[0].description') == 'Design'
    before = m.CUSTOMERS_FILE.read_bytes()
    page.evaluate('addRow()')
    page.locator('[name=description]').last.fill('Another line')
    price = page.locator('[name=unit_price]').last
    price.fill('47 EUR')
    with page.expect_response('**/customers/items/save*') as invalid:
        page.locator('#save-items').click()
    assert invalid.value.status == 422
    expect(price).to_have_attribute('aria-invalid', 'true')
    expect(price).to_be_focused()
    expect(page.locator('#items-status')).to_have_text(invalid.value.json()['message'])
    assert m.CUSTOMERS_FILE.read_bytes() == before
    assert len(page.evaluate('savedItemsPool()')) == 1
    price.fill('47')
    expect(price).not_to_have_attribute('aria-invalid', 'true')


def test_locked_archive_file_shows_server_error_and_keeps_row(live_page, client, fast_generation, monkeypatch):
    from playwright.sync_api import expect

    import invoice_archive

    assert export_invoice(client, data=dict(FORM, profile='xrechnung')).status_code == 200
    xml = (m.OUTPUT_DIR / SOURCE).with_suffix('.xml')
    before = xml.read_bytes()
    rename = invoice_archive._rename_exclusive

    def deny_xml(source: Path, target: Path):
        if source == xml:
            raise PermissionError('XML locked')
        return rename(source, target)

    monkeypatch.setattr(invoice_archive, '_rename_exclusive', deny_xml)
    page = open_editor(live_page)
    page.locator('#settings-toggle').click()
    page.locator('.row-menu summary').click()
    delete = page.locator('.js-delete')
    delete.click()
    expect(page.locator('#change-confirmation')).to_be_visible()
    with page.expect_response('**/archive/delete*') as response:
        page.locator('#change-confirm-button').click()
    assert response.value.status == 409
    expect(page.locator('#toast')).to_have_text(response.value.json()['message'])
    expect(delete).to_be_enabled()
    expect(page.locator('.arch-row')).to_have_count(1)
    assert xml.read_bytes() == before
    assert not (m.OUTPUT_DIR / '.archive-pending').exists()


@pytest.mark.parametrize('kind', ['381', '384'])
def test_typing_past_known_reference_clears_only_the_suggested_date(live_page, kind):
    seed_archive(1)
    page = open_editor(live_page)
    fill_invoice(page)
    page.locator('#doc_type').select_option(kind)
    ref = page.locator('[name=ref_number]')
    ref_date = page.locator('[name=ref_date]')
    ref.fill('TEST-0000')
    assert ref_date.input_value().endswith('-01-01')
    ref.press('End')
    ref.press('2')
    ref.press('Tab')
    assert ref.input_value() == 'TEST-00002'
    assert ref_date.input_value() == ''
    assert page.locator('[name=_auto_ref_number]').input_value() == ''
    # WebKit can report validity.valid while still blocking the form submission.
    assert ref_date.evaluate('el => el.checkValidity()')
    assert submit_invoice(page) == 200
    path, = [p for p in m.OUTPUT_DIR.glob('*.json') if p.stem != 'Rechnung_TEST-0000']
    saved = json.loads(path.read_text(encoding='utf-8'))['invoice']
    assert saved['ref_number'] == 'TEST-00002'
    assert not saved['ref_date']
    text, xml = exported_files('en16931', path.with_suffix('.pdf'))
    assert 'TEST-00002' in text
    reference = xml.find('.//{*}InvoiceReferencedDocument')
    assert reference.findtext('{*}IssuerAssignedID') == 'TEST-00002'
    assert reference.find('{*}FormattedIssueDateTime') is None


def test_clearing_suggested_date_keeps_an_existing_validation_error(live_page):
    seed_archive(1)
    page = open_editor(live_page)
    page.locator('#doc_type').select_option('384')
    ref = page.locator('[name=ref_number]')
    ref_date = page.locator('[name=ref_date]')
    ref.fill('TEST-0000')
    assert ref_date.input_value()
    ref_date.evaluate("el => el.setCustomValidity('Existing error')")
    ref.fill('TEST-00002')
    assert ref_date.input_value() == ''
    assert ref_date.evaluate('el => el.validationMessage') == 'Existing error'
    assert not ref_date.evaluate('el => el.checkValidity()')


def test_cleared_deadline_remains_valid_after_language_switch(live_page, fast_generation):
    page = open_editor(live_page)
    fill_invoice(page)
    due = page.locator('[name=due_date]')
    due.fill('')
    assert due.evaluate('el => el.checkValidity()')
    with page.expect_navigation():
        open_language_option(page).click()
    assert due.input_value() == ''
    assert due.evaluate('el => el.checkValidity()')
    assert submit_invoice(page) == 200


def test_removing_item_period_does_not_block_export(live_page, fast_generation):
    page = open_editor(live_page)
    fill_invoice(page)
    page.locator('#items .add-extras').click()
    page.locator('[name=item_start]').fill('2025-03-01')
    page.locator('[name=item_end]').fill('2025-03-04')
    page.locator('#items .del-extras').click()
    for name in ('item_start', 'item_end'):
        field = page.locator(f'[name={name}]')
        assert field.input_value() == ''
        assert field.evaluate('el => el.checkValidity()')
    assert submit_invoice(page) == 200


def test_manually_edited_reference_date_survives_typing(live_page):
    seed_archive(1)
    page = open_editor(live_page)
    fill_invoice(page)
    page.locator('#doc_type').select_option('384')
    ref = page.locator('[name=ref_number]')
    ref_date = page.locator('[name=ref_date]')
    ref.fill('TEST-0000')
    ref.press('Tab')
    page.locator('#reference-load-dialog').press('Escape')
    ref_date.fill('2025-03-04')
    ref.fill('TEST-00002')
    assert ref_date.input_value() == '2025-03-04'


def test_payment_term_uses_whole_number_for_input_and_saved_customer(live_page):
    page = open_editor(live_page)
    fill_invoice(page)
    term = page.locator('[name=buyer_payment_term_days]')
    term.fill('1e2')
    assert term.evaluate('e => e.checkValidity() && e.valueAsNumber === 100')
    issue = date.fromisoformat(page.locator('[name=issue_date]').input_value())
    due = page.locator('[name=due_date]')
    assert (date.fromisoformat(due.input_value()) - issue).days == 100
    term.fill('14')
    page.evaluate("""() => {
        window.CUSTOMERS = [{name: "Example", payment_term_days: "1e2"}];
        fillCustomer(0);
    }""")
    assert term.input_value() == '100'
    assert (date.fromisoformat(due.input_value()) - issue).days == 100


def test_whitespace_only_buyer_name_rejected_at_export(live_page):
    page = open_editor(live_page)
    fill_invoice(page)
    page.locator('[name=buyer_name]').fill('   ')
    assert submit_invoice(page) == 422
    assert not list(m.OUTPUT_DIR.glob('*.json'))
