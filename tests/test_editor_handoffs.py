"""Protect editor input on export, profile writes, archive actions and navigation."""
import json
from urllib.parse import parse_qs, urlparse

import pytest
from helpers import confirmed_post, export_invoice
from lxml import etree, html
from test_browser_workflows import browser as browser
from test_browser_workflows import fill_invoice, open_editor, open_language_option, submit_invoice
from test_browser_workflows import live_page as live_page
from test_editor_scope_browser import _save_directory
from test_editor_state_browser import saved_clients as saved_clients
from test_invoice_inputs import injected
from test_invoice_revisions import SOURCE, begin, files, save
from test_issuer_profiles import FORM, SELLER, add_issuer
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app
import invoice_generation
import invoice_revisions
from zugferd import extract_xml_from_pdf


def _duplicates():
    customers = [
        dict(app.buyer_from_form(dict(FORM, buyer_name="Atelier", buyer_city=city, buyer_payment_term_days="14")),
             items=[{"description": city, "quantity": "1", "unit_price": "10", "unit": "C62"}])
        for city in ("Berlin", "Bremen")
    ]
    app.save_customers(customers)
    return customers


def test_duplicate_customer_choice_survives_reordering_save_language_and_export(live_page, fast_generation):
    from playwright.sync_api import expect

    first, second = _duplicates()
    page = open_editor(live_page)
    page.locator("[name=buyer_name]").fill("Atelier")
    choice = page.locator(".combo-menu:visible .combo-opt").filter(has_text="Bremen")
    expect(choice).to_have_count(1)
    expect(choice).to_contain_text(FORM["buyer_postcode"])
    expect(choice).to_contain_text(FORM["buyer_reference"])
    page.evaluate("window.CUSTOMERS = structuredClone(window.CUSTOMERS).reverse()")
    choice.click()
    expect(page.locator("[name=buyer_city]")).to_have_value("Bremen")
    assert page.evaluate("savedItemsPool()[0].description") == "Bremen"
    page.locator("[name=buyer_contact]").fill("Review contact")
    page.locator("#cust-save-btn").click()
    expect(page.locator("#change-rows td")).to_have_text(["—", "Review contact"])
    with page.expect_response("**/customers/save*") as saved:
        page.locator("#change-confirm-button").click()
    assert saved.value.ok
    assert app.load_customers() == [first, dict(second, contact="Review contact")]
    with page.expect_navigation():
        open_language_option(page).click()
    assert page.evaluate("savedItemsPool()[0].description") == "Bremen"
    page.locator("[name=description]").fill("Invoice")
    page.locator("[name=unit_price]").fill("100")
    assert submit_invoice(page) == 200
    archived, = app.OUTPUT_DIR.glob("*.json")
    assert json.loads(archived.read_bytes())["buyer"]["city"] == "Bremen"
    assert app.load_customers() == [first, dict(second, contact="Review contact")]


@pytest.mark.parametrize("endpoint", ["save", "autosave", "items/save", "delete"])
def test_name_only_and_stale_duplicate_customer_edits_do_not_modify_the_first_match(client, endpoint):
    first, second = _duplicates()
    fields = dict(FORM, buyer_name="Atelier", prev_name="Atelier")
    headers = {"X-Requested-With": "fetch"}
    url = "/customers/" + endpoint
    assert client.post(url, data=fields, headers=headers).status_code == 409
    assert app.load_customers() == [first, second]
    selection = app._customer_revision(second)
    app.save_customers([first])
    assert client.post(url, data=dict(fields, _customer_revision=selection), headers=headers).status_code == 409
    assert app.load_customers() == [first]


def test_duplicate_customer_item_change_and_deletion_use_the_confirmed_record(client):
    first, second = _duplicates()
    headers = {"X-Requested-With": "fetch"}
    fields = dict(FORM, buyer_name="Atelier", prev_name="Atelier",
                  _customer_revision=app._customer_revision(second))
    saved = confirmed_post(client, "/customers/items/save", data=fields, headers=headers)
    assert saved.status_code == 200 and saved.json["selection"] != fields["_customer_revision"]
    assert app.load_customers() == [first, dict(second, items=saved.json["items"])]
    fields["_customer_revision"] = saved.json["selection"]
    deleted = confirmed_post(client, "/customers/delete", data=fields, headers=headers)
    assert deleted.status_code == 200 and deleted.json["customers"] == [first]
    assert app.load_customers() == [first]


@pytest.mark.parametrize("edit", ["rename", "city", "unchanged"])
def test_duplicate_customer_export_retry_can_only_reuse_the_exact_receipt(client, fast_generation, edit):
    first, second = _duplicates()
    fields = dict(FORM, buyer_name="Atelier Nord" if edit == "rename" else "Atelier",
                  buyer_city="Leipzig" if edit == "city" else "Bremen", buyer_payment_term_days="14",
                  _customer_revision=app._customer_revision(second), _customer_identity="Atelier")
    assert export_invoice(client, data=fields).status_code == 200
    expected = dict(second, name=fields["buyer_name"], city=fields["buyer_city"])
    assert app.load_customers() == [first, expected]
    before = files(app.DATA_DIR)
    repeat = export_invoice(client, data=fields)
    assert repeat.status_code == 200 and app.translate("de")["archive_reused"] in repeat.text
    assert files(app.DATA_DIR) == before
    if edit == "unchanged":
        return  # The original selection is still current.
    for changed in ({"number": "OTHER"}, {"unit_price": "125"}, {"buyer_contact": "Changed"}):
        assert export_invoice(client, data=fields | changed).status_code == 409
        assert files(app.DATA_DIR) == before
    # Even an identical archive receipt cannot resolve two matching customer records.
    app.save_customers([first, expected, dict(expected)])
    ambiguous = files(app.DATA_DIR)
    assert export_invoice(client, data=fields).status_code == 409
    assert files(app.DATA_DIR) == ambiguous


def test_reselecting_customer_keeps_due_override_until_customer_changes(saved_clients):
    from playwright.sync_api import expect

    page, (first, second), choose = saved_clients
    due = page.locator("[name=due_date]")
    original = due.input_value()
    due.fill("2032-11-25")
    choose(first)
    expect(due).to_have_value("2032-11-25")
    choose(second)
    expect(due).to_have_value(original)


@pytest.mark.parametrize("edit,deadline", [
    ("automatic", "2027-03-15"), ("manual_before", "2027-03-28"),
    ("manual_after", "2027-03-28"), ("issue_date", "2027-03-16"),
    ("blank_term", "2027-03-16"), ("language_retry", "2027-03-15"),
    ("different_customer", "2027-03-15"), ("typing", "2027-03-28"),
])
def test_discarding_customer_term_restores_only_automatic_deadlines(saved_clients, edit, deadline):
    from playwright.sync_api import expect

    page, (first, second), choose = saved_clients
    issue = page.locator("[name=issue_date]")
    due = page.locator("[name=due_date]")
    term = page.locator("[name=buyer_payment_term_days]")
    issue.fill("2027-03-01")
    if edit in {"manual_before", "typing"}:
        due.fill(deadline)
    if edit == "typing":
        term.fill("")
        term.press_sequentially("140")
        expect(due).to_have_value("2027-07-19")
    else:
        term.fill("37")
        expect(due).to_have_value("2027-04-07")
    if edit == "manual_after":
        due.fill(deadline)
    if edit == "blank_term":
        term.fill("")
    if edit in {"issue_date", "blank_term"}:
        issue.fill("2027-03-02")
    if edit == "language_retry":
        with page.expect_navigation():
            open_language_option(page).click()
        price = page.locator("[name=unit_price]")
        price.fill("invalid")
        assert submit_invoice(page) == 422
        price.fill("100")
    previous = due.input_value()
    previous_term = term.input_value()
    choose(first)
    page.locator("#customer-switch-dialog [value=cancel]").click()
    expect(term).to_have_value(previous_term)
    expect(due).to_have_value(previous)
    choose(second if edit == "different_customer" else first)
    page.locator("#customer-switch-dialog [value=discard]").click()
    expect(term).to_have_value("14")
    expect(due).to_have_value(deadline)
    assert submit_invoice(page) == 200
    pdf, = app.OUTPUT_DIR.glob("*.pdf")
    xml = etree.fromstring(extract_xml_from_pdf(pdf.read_bytes()))
    assert xml.findtext(".//{*}DueDateDateTime/{*}DateTimeString") == deadline.replace("-", "")
    assert app.load_customers() == [first, second]


@pytest.mark.parametrize("during_save", [False, True])
def test_customer_term_save_replaces_the_original_deadline(saved_clients, during_save):
    from playwright.sync_api import expect

    page, (first, _), choose = saved_clients
    page.locator("[name=issue_date]").fill("2027-03-01")
    term = page.locator("[name=buyer_payment_term_days]")
    due = page.locator("[name=due_date]")
    term.fill("37")
    page.locator("#cust-save-btn").click()
    held = []
    confirm = page.locator("#change-confirm-button")
    expect(confirm).to_be_visible()
    page.route("**/customers/save*", lambda route: held.append(route), times=1)
    with page.expect_request("**/customers/save*"):
        confirm.click()
    expect(page.locator("#cust-new-btn")).to_be_disabled()
    if during_save:
        term.fill("0")
    held.pop().continue_()
    expect(page.locator("#cust-new-btn")).to_be_enabled()
    if not during_save:
        term.fill("0")
    choose(first)
    page.locator("#customer-switch-dialog [value=discard]").click()
    expect(term).to_have_value("37")
    expect(due).to_have_value("2027-04-07")
    due.fill("")
    term.fill("3")
    choose(first)
    page.locator("#customer-switch-dialog [value=discard]").click()
    expect(due).to_have_value("")


@pytest.mark.parametrize("revision", [False, True])
@pytest.mark.parametrize("switch", ["existing", "new", "deleted"])
def test_discarding_term_on_buyer_change_preserves_archived_deadline(client, live_page, revision, switch):
    from playwright.sync_api import expect

    fields = dict(FORM, buyer_payment_term_days="14", due_date="2027-12-10", buyer_name="First Studio")
    other = app.buyer_from_form(dict(FORM, buyer_name="Other Studio", buyer_payment_term_days="30"))
    assert export_invoice(client, data=fields).status_code == 200
    app.save_customers([other] if switch == "deleted" else [*app.load_customers(), other])
    if revision:
        page = open_editor(live_page)
        page.locator("#settings-toggle").click()
        page.locator(".row-menu summary").click()
        page.locator(".archive-revise-form button").click()
        page.locator("#change-acknowledged").check()
        with page.expect_navigation():
            page.locator("#change-confirm-button").click()
        assert "revision_ticket=" in page.url
    else:
        page = open_editor(live_page, f"/?correction_source={SOURCE}&doc_type=384")
    due = page.locator("[name=due_date]")
    term = page.locator("[name=buyer_payment_term_days]")
    expect(due).to_have_value(fields["due_date"])
    term.fill("37")
    expect(due).not_to_have_value(fields["due_date"])
    if switch == "new":
        page.locator("#cust-new-btn").click()
    else:
        page.locator("[name=buyer_name]").fill(other["name"])
        page.locator(".combo-menu:visible .combo-opt").get_by_text(other["name"], exact=True).click()
    page.locator("#customer-switch-dialog [value=discard]").click()
    expect(term).to_have_value("14" if switch == "new" else "30")
    expect(due).to_have_value(fields["due_date"])
    if switch != "new" and not revision:
        assert submit_invoice(page) == 200
        pdf, = set(app.OUTPUT_DIR.glob("*.pdf")) - {app.OUTPUT_DIR / SOURCE}
        xml = etree.fromstring(extract_xml_from_pdf(pdf.read_bytes()))
        assert xml.findtext(".//{*}DueDateDateTime/{*}DateTimeString") == "20271210"


@pytest.mark.parametrize("endpoint", ["/settings", "/settings/autosave"])
@pytest.mark.parametrize("invalid", ["invalid.example.org", "sender@@example.org", "sender@example..org"])
def test_invalid_issuer_email_never_reaches_confirmation_or_disk(client, endpoint, invalid):
    before = app.SELLER_FILE.read_bytes()
    fields = {"seller_revision": app.seller_revision(SELLER), "email": invalid}
    response = client.post(endpoint, data=fields, headers={"X-Requested-With": "fetch"})
    assert response.status_code == 422 and response.json["message"] == app.translate("de")["input_seller_email_invalid"]
    assert app.SELLER_FILE.read_bytes() == before
    assert confirmed_post(client, endpoint, data=dict(fields, email="name+invoice@example.org")).status_code in (204, 302)
    assert app.load_seller()["email"] == "name+invoice@example.org"


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_legacy_invalid_issuer_email_stops_direct_exports_but_allows_correction(client, profile, fast_generation):
    app.save_seller(dict(SELLER, email="invalid.example.org"))
    fields = dict(FORM, profile=profile, description="Retained draft")
    response = export_invoice(client, data=fields)
    assert response.status_code == 422 and "Retained draft" in response.text
    assert injected(response, "FORM_ERRORS") == [
        {"field": "email", "index": 0, "message": app.translate("de")["input_seller_email_invalid"]},
    ]
    assert not list(app.OUTPUT_DIR.glob("*.json"))
    app.save_seller(dict(SELLER, email="" if profile == "en16931" else "name@example.org"))
    assert export_invoice(client, data=fields).status_code == 200


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_revision_keeps_frozen_legacy_email_and_current_profile_separate(
        client, profile, fast_generation, monkeypatch):
    invalid = "invalid.example.org"
    with monkeypatch.context() as legacy:
        # A previous release allowed this address when generating an invoice.
        legacy.setattr(invoice_generation, "valid_seller_email", lambda value: True)
        app.save_seller(dict(SELLER, email=invalid))
        assert export_invoice(client, data=dict(FORM, profile=profile)).status_code == 200
    app.save_seller(SELLER)
    original = (app.OUTPUT_DIR / SOURCE).with_suffix(".json")
    archived = json.loads(original.read_bytes())
    editor_url = begin(client)
    editor = html.fromstring(client.get(editor_url).data)
    assert editor.xpath('//fieldset[@disabled]//input[@name="email"]/@value') == [invalid]
    assert save(client, editor_url, profile=profile, description="Updated service").status_code == 200
    revised = json.loads(original.read_bytes())
    assert revised["seller"] == archived["seller"]
    assert revised["items"][0]["description"] == "Updated service"
    assert app.load_seller() == SELLER


def test_legacy_email_in_correction_is_checked_only_while_seller_is_editable(client, fast_generation):
    add_issuer(client)
    assert export_invoice(client, data=FORM).status_code == 200
    app.save_seller(dict(app.load_seller(), email="invalid.example.org"))
    fields = dict(FORM, issuer="default", correction_source=SOURCE, doc_type="384", number="ADJ-01")
    assert export_invoice(client, data=fields).status_code == 422
    assert confirmed_post(client, "/issuers/delete", data={"issuer": "default", "confirm": "delete"}).json["ok"]
    assert export_invoice(client, data=fields).status_code == 200


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_invalid_issuer_email_blocks_manual_save_and_export_without_losing_draft(live_page, profile, fast_generation):
    from playwright.sync_api import expect

    page = open_editor(live_page, "/?edit_issuer=1")
    fill_invoice(page)
    if profile == "xrechnung":
        page.locator("#format-trigger").click()
        page.locator('#format-menu [data-profile="xrechnung"]').click()
    email = page.locator("#settings-form [name=email]")
    email.fill("missing-at-sign.example.org")
    page.locator("#settings-form button[type=submit]").click()
    expect(email).to_be_focused()
    page.locator("#master-data > summary").click()
    page.locator("#generate-btn").click()
    expect(email).to_be_focused()
    expect(page.locator("#generate-btn")).to_be_enabled()
    expect(page.locator("#change-confirmation")).to_be_hidden()
    expect(page.locator("[name=description]")).to_have_value(FORM["description"])
    assert app.load_seller() == SELLER and not list(app.OUTPUT_DIR.glob("*.json"))
    email.fill(SELLER["email"])
    assert submit_invoice(page) == 200


def test_export_requires_new_click_after_design_save_during_seller_write(live_page, fast_generation):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    fill_invoice(page)
    field = page.locator("[name=design_revision]")
    before = field.input_value()
    held = []
    page.route("**/settings/autosave*", lambda route: held.append(route), times=1)
    with page.expect_request("**/settings/autosave*"):
        page.locator("#generate-btn").click()
    page.locator("#design-open").click()
    page.locator("#design-manage").click()
    page.locator('[data-template-id="compact-v2"]').click()
    with page.expect_response("**/designs/save*") as save_design:
        page.locator("#design-save").click()
    assert save_design.value.status == 200
    expect(field).not_to_have_value(before)
    held.pop().continue_()
    expect(page.locator("#toast")).to_have_text(app.translate("de")["export_draft_changed"])
    expect(page.locator("#generate-btn")).to_be_enabled()
    assert not list(app.OUTPUT_DIR.glob("*.json"))
    page.keyboard.press("Escape")
    assert submit_invoice(page) == 200


@pytest.mark.parametrize("stale", [False, True])
def test_template_move_retains_guarded_reload_url(client, live_page, tmp_path, monkeypatch, fast_generation, stale):
    monkeypatch.setitem(app.app.config, "DESKTOP", True)
    assert export_invoice(client, data=FORM).status_code == 200
    page = open_editor(live_page)
    page.locator("#settings-toggle").click()
    page.locator(".row-menu summary").first.click()
    with page.expect_navigation():
        page.locator('a[href*="from="]').first.click()
    old = page.url
    if stale:
        assert save(client, begin(client), description="Replaced source").status_code == 200
    target = tmp_path / "moved"
    response = _save_directory(page, target, change_filter=False)
    if stale:
        assert response.status == 409 and not target.exists()
        assert page.url == old
    else:
        assert response.json()["ok"]
        assert page.request.get(old).status == 409
        query = parse_qs(urlparse(page.url).query)
        assert query["from"] == [SOURCE] and query["scope"] == [app.issuer_scope()]
        assert page.reload().status == 200
    assert page.locator("[name=description]").input_value() == FORM["description"]


@pytest.mark.parametrize("cancel", [True, False])
def test_move_waits_for_pending_seller_confirmation_and_prevents_late_edits(live_page, tmp_path, monkeypatch, cancel):
    from playwright.sync_api import expect

    monkeypatch.setitem(app.app.config, "DESKTOP", True)
    page = open_editor(live_page, "/?edit_issuer=1")
    held = []
    page.route("**/settings/autosave*", lambda route: held.append(route), times=1)
    moves = []
    page.route("**/data-dir*", lambda route: moves.append(route))
    city = page.locator("#settings-form [name=city]")
    with page.expect_request("**/settings/autosave*"):
        city.fill("Bremen")
    page.locator("#settings-toggle").click()
    target = tmp_path / "moved"
    page.locator("#settings-pane #data-dir-input").fill(str(target))
    page.locator('#settings-pane .datadir-form button[type="submit"]').click()
    expect(page.locator("#settings-pane")).to_have_attribute("inert", "")
    assert not moves
    held.pop().continue_()
    expect(page.locator("#change-confirmation")).to_be_visible()
    if cancel:
        page.locator("#change-confirmation [value=cancel]").click()
        expect(page.locator("#settings-pane")).not_to_have_attribute("inert", "")
        assert not moves and not target.exists() and app.load_seller() == SELLER
    else:
        with page.expect_request("**/data-dir*"):
            page.locator("#change-confirm-button").click()
        assert app.load_seller()["city"] == "Bremen"
        expect(page.locator("#form-content")).to_have_attribute("inert", "")
        toggle = page.locator("#settings-toggle")
        box = toggle.bounding_box()
        page.mouse.click(box["x"] + 5, box["y"] + 5)
        expect(page.locator("#settings-pane")).to_be_visible()
        with page.expect_response("**/data-dir*") as moved:
            moves.pop().continue_()
        assert moved.value.json()["ok"] and app.DATA_DIR == target
        assert app.load_seller()["city"] == "Bremen"
    page.locator("#settings-toggle").click()
    expect(page.locator("#form-content")).not_to_have_attribute("inert", "")
    expect(city).to_have_value("Bremen")
    expect(page.locator("#master-conflict")).to_be_hidden()


def test_first_seller_edit_before_debounce_follows_move_and_next_save(live_page, tmp_path, monkeypatch):
    from playwright.sync_api import expect

    monkeypatch.setitem(app.app.config, "DESKTOP", True)
    app.save_seller({"country": "DE"})
    page = open_editor(live_page)
    page.locator("#settings-toggle").click()
    target = tmp_path / "moved"
    page.locator("#settings-pane #data-dir-input").fill(str(target))
    # Dispatch edit and submit in one task, before the autosave timer can run.
    with page.expect_response("**/data-dir*") as moved:
        page.evaluate("""() => {
            const name = document.querySelector('#settings-form [name=name]');
            name.value = 'Studio Nord';
            name.dispatchEvent(new Event('input', {bubbles: true}));
            document.querySelector('#settings-pane .datadir-form').requestSubmit();
        }""")
    assert moved.value.json()["ok"] and app.DATA_DIR == target
    assert app.load_seller()["name"] == "Studio Nord"
    page.locator("#settings-toggle").click()
    name = page.locator("#settings-form [name=name]")
    expect(name).to_have_value("Studio Nord")
    name.fill("Studio West")
    page.locator("#settings-form button[type=submit]").click()
    expect(page.locator("#change-confirmation")).to_be_visible()
    with page.expect_response("**/settings/autosave*") as saved:
        page.locator("#change-confirm-button").click()
    assert saved.value.status == 204
    assert app.load_seller()["name"] == "Studio West"


@pytest.mark.parametrize("cancel", ["keyboard", "button"])
def test_cancel_language_handoff_without_navigation_api(live_page, cancel):
    from playwright.sync_api import expect

    page, _ = live_page
    page.add_init_script("Object.defineProperty(window, 'navigation', {value: undefined})")
    page = open_editor(live_page)
    fill_invoice(page)
    page.route("**/setlang/**", lambda route: route.abort("aborted"), times=1)
    with page.expect_event("requestfailed", predicate=lambda req: "/setlang/" in req.url):
        open_language_option(page).click(no_wait_after=True)
    expect(page.locator("#cancel-language")).to_be_visible()
    expect(page.locator(".langswitch")).to_have_attribute("inert", "")
    if cancel == "keyboard":
        page.keyboard.press("Escape")
    else:
        page.locator("#cancel-language").click()
    expect(page.locator("#cancel-language")).to_be_hidden()
    expect(page.locator(".langswitch")).not_to_have_attribute("inert", "")
    assert not page.evaluate("sessionStorage.getItem(window.EditorDrafts.key())")
    number = page.locator("#invoice-number")
    number.fill("8765")
    with page.expect_navigation():
        open_language_option(page).click()
    expect(number).to_have_value("8765")


@pytest.mark.parametrize("picker", ["customer", "format"])
def test_language_redirect_locks_popup_options_outside_the_form(live_page, picker):
    _duplicates()
    page = open_editor(live_page)
    if picker == "format":
        fill_invoice(page)
    saves, redirects = [], []
    page.route("**/settings/autosave*", lambda route: saves.append(route), times=1)
    page.route("**/setlang/**", lambda route: redirects.append(route), times=1)
    with page.expect_request("**/settings/autosave*"):
        open_language_option(page).click(no_wait_after=True)
    if picker == "format":
        page.locator("#format-trigger").click()
        item = page.locator("#format-menu [data-profile=xrechnung]")
        field = page.locator("#profile")
    else:
        page.locator("[name=buyer_name]").fill("Atelier")
        item = page.locator(".combo-menu:visible .combo-opt").filter(has_text="Bremen")
        field = page.locator("[name=buyer_city]")
    before = field.input_value()
    box = item.bounding_box()
    # During navigation WebKit postpones reading the DOM until the next page.
    # Record the value in the old document after the menu handles its event.
    field.evaluate("""(el, event) => document.addEventListener(event, () =>
        setTimeout(() => console.log('selected=' + el.value), 0), {capture: true, once: true})""",
                   "click" if picker == "format" else "mousedown")
    with page.expect_request("**/setlang/**"):
        saves.pop().continue_()
    with page.expect_event("console", predicate=lambda event: event.text.startswith("selected=")) as clicked:
        page.mouse.click(box["x"] + 10, box["y"] + 10)
    with page.expect_navigation():
        redirects.pop().continue_()
    assert clicked.value.text == "selected=" + before
    assert field.input_value() == before


def test_designer_opened_while_saving_stops_language_navigation(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    held = []
    page.route("**/settings/autosave*", lambda route: held.append(route), times=1)
    with page.expect_request("**/settings/autosave*"):
        open_language_option(page).click(no_wait_after=True)
    page.locator("#design-open").click()
    expect(page.locator("#invoice-designer")).to_be_visible()
    with page.expect_response("**/settings/autosave*"):
        held.pop().continue_()
    page.wait_for_function("() => !editorNavigation.pending")
    expect(page.locator("#invoice-designer")).to_be_visible()
    expect(page.locator("html")).to_have_attribute("lang", "de")
    page.keyboard.press("Escape")
    with page.expect_navigation():
        open_language_option(page).click()
    expect(page.locator("html")).to_have_attribute("lang", "en")


def test_language_redirect_blocks_late_number_and_restores_exact_draft(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    fill_invoice(page)
    number = page.locator("#invoice-number")
    language = open_language_option(page)
    language.scroll_into_view_if_needed()
    box = number.bounding_box()
    events = []
    page.on("console", lambda message: events.append(message.text))
    number.evaluate("n => n.addEventListener('input', () => console.log(n.value))")
    held = []
    page.route("**/setlang/**", lambda route: held.append(route), times=1)
    with page.expect_request("**/setlang/**"):
        language.click(no_wait_after=True)
    page.mouse.click(box["x"] + 10, box["y"] + 5)
    page.keyboard.press("ControlOrMeta+a")
    page.keyboard.type("8765")
    with page.expect_navigation():
        held.pop().continue_()
    assert "8765" not in events
    expect(number).to_have_value(FORM["number"])
    number.fill("8765")
    expect(number).to_have_value("8765")


def test_revision_retains_zero_absolute_line_discount_until_explicit_removal(live_page, fast_generation):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    fill_invoice(page)
    page.locator(".position .add-extras").click()
    page.locator(".position .discfield .unitsel-btn").click()
    page.locator(".combo-menu:visible .combo-opt").last.click()
    mode = page.locator("[name=item_discount_type]")
    expect(mode).to_have_value("abs")
    assert submit_invoice(page) == 200
    page = open_editor(live_page)
    page.locator("#settings-toggle").click()
    page.locator(".row-menu summary").first.click()
    page.locator(".archive-revise-form button").first.click()
    page.locator("#change-acknowledged").check()
    with page.expect_navigation():
        page.locator("#change-confirm-button").click()
    expect(mode).to_have_value("abs")
    with page.expect_navigation():
        open_language_option(page).click()
    expect(mode).to_have_value("abs")
    assert submit_invoice(page) == 200
    assert not invoice_revisions.versions(app.OUTPUT_DIR, SOURCE)
    page = open_editor(live_page, "/?from=" + SOURCE)
    page.locator(".position .del-extras").click()
    expect(mode).to_have_value("pct")


@pytest.mark.parametrize("other_issuer", [True, False])
def test_deletion_updates_only_open_issuer_references_and_number_warning(
        live_page, client, fast_generation, other_issuer):
    from playwright.sync_api import expect

    assert export_invoice(client, data=FORM).status_code == 200
    if other_issuer:
        other, root = add_issuer(client)
        app._write_json(root / "seller.json", SELLER)
        assert export_invoice(client, data=dict(FORM, issuer=other)).status_code == 200
    page = open_editor(live_page, "/?issuer=default")
    page.locator("#invoice-number").fill(FORM["number"])
    warning = page.locator("#number-warning")
    expect(warning).to_be_visible()
    page.locator("#settings-toggle").click()
    if other_issuer:
        page.locator("#archive-issuer-select").select_option(other)
        expect(page.locator("#archive-issuer-select")).to_have_value(other)
    page.locator(".row-menu summary").click()
    page.locator(".row-menu .js-delete").click()
    page.locator("#change-confirm-button").click()
    expect(page.locator(".arch-row")).to_have_count(0)
    page.locator("#settings-toggle").click()
    assert warning.is_visible() == other_issuer
    page.locator("#doc_type").select_option("384")
    page.locator("[name=ref_number]").click()
    choices = page.locator(".combo-menu:visible .combo-opt")
    expect(choices.filter(has_text=FORM["number"])).to_have_count(int(other_issuer))
