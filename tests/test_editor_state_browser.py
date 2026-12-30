"""Form and designer regressions across customer, language and issuer changes."""

import json
from datetime import date, timedelta
from decimal import Decimal

import pytest
from helpers import confirmed_post, export_invoice, write_receipted_sidecar
from lxml import etree, html
from test_browser_workflows import browser as browser
from test_browser_workflows import fill_invoice, open_editor, submit_invoice
from test_browser_workflows import live_page as live_page
from test_invoice_revisions import SOURCE, begin, save
from test_issuer_profiles import FORM, YEAR, add_issuer
from test_issuer_profiles import client as client

import app
from zugferd import extract_xml_from_pdf


@pytest.mark.parametrize("field,invalid,valid", [("tax_treatment", "other", "de_7"), ("doc_type", "385", "380")])
def test_stale_option_cannot_default_after_retry(live_page, client, field, invalid, valid):
    page = open_editor(live_page)
    fill_invoice(page)
    select = page.locator("#" + field)
    # Only the initial POST comes from a client with the obsolete option.
    select.evaluate("(el, value) => { el.add(new Option('Other', value)); el.value = value; }", invalid)
    assert submit_invoice(page) == 422
    form = page.locator("#invoice-form")
    assert form.evaluate("(form, key) => new FormData(form).get(key)", field) == ""
    assert not select.evaluate("el => el.checkValidity()")
    assert client.post("/preview-html", data=FORM | {field: ""}).status_code == 422
    page.locator("#generate-btn").click()
    assert not list(app.OUTPUT_DIR.glob("*.pdf"))
    select.select_option(valid)
    assert form.evaluate("el => el.checkValidity()")
    assert submit_invoice(page) == 200
    exported = json.loads((app.OUTPUT_DIR / SOURCE).with_suffix(".json").read_bytes())
    assert exported["invoice"][field] == valid


@pytest.mark.parametrize("legacy,choice", [("legacy-mode", "en16931"), ("", "xrechnung")])
def test_unknown_profile_gets_actionable_visible_feedback(client, live_page, legacy, choice):
    assert export_invoice(client, data=FORM).status_code == 200
    path = (app.OUTPUT_DIR / SOURCE).with_suffix(".json")
    draft = json.loads(path.read_bytes())
    draft.pop("_archive")  # Legacy profile, verified against the PDF's XML.
    draft["invoice"]["profile"] = legacy
    app._write_json(path, draft)
    page = open_editor(live_page, f"/?from={SOURCE}")
    number = f"{YEAR}-022"
    page.locator('[name="number"]').fill(number)
    trigger = page.locator("#format-trigger")
    error = page.locator("#format-error")
    assert trigger.inner_text() == app.translate("de")["fmt_choose"]
    assert error.is_visible() and error.inner_text() == app.translate("de")["fmt_unknown"]
    assert submit_invoice(page) == 422
    assert page.locator("#profile").input_value() == legacy
    assert trigger.get_attribute("aria-invalid") == "true"
    assert trigger.get_attribute("aria-describedby") == "format-error"
    assert page.locator("#generate-btn").inner_text() == app.translate("de")["check"]
    assert page.locator(".preview-note").inner_text() == ""
    assert error.is_visible()
    assert list(app.OUTPUT_DIR.glob("*.pdf")) == [app.OUTPUT_DIR / SOURCE]
    with page.expect_navigation():
        page.locator(".langswitch a").filter(has_text="EN").click()
    assert trigger.inner_text() == app.translate("en")["fmt_choose"]
    assert error.inner_text() == app.translate("en")["fmt_unknown"]
    trigger.click()
    trigger.press("ArrowUp" if choice == "xrechnung" else "ArrowDown")
    assert page.locator("#format-menu .active").get_attribute("data-profile") == choice
    assert page.locator("#profile").input_value() == legacy
    page.locator(f'#format-menu [data-profile="{choice}"]').click()
    assert error.is_hidden() and trigger.get_attribute("aria-invalid") is None
    assert trigger.get_attribute("aria-describedby") is None
    note = "app_sub_xr" if choice == "xrechnung" else "app_sub"
    assert page.locator(".preview-note").inner_text() == app.translate("en")[note]
    assert submit_invoice(page) == 200
    exported = json.loads((app.OUTPUT_DIR / f"Invoice_{number}.json").read_bytes())
    assert exported["invoice"]["profile"] == choice
    assert json.loads(path.read_bytes()) == draft


@pytest.mark.parametrize("replace", [False, True])
def test_unknown_unit_never_shifts_subsequent_lump_sum(client, live_page, replace):
    data = dict(FORM, description=["First", "Second"], quantity=["5", "1"],
                unit=["KGM", "LS"], unit_price=["100", "50"])
    assert export_invoice(client, data=data).status_code == 200
    preview = confirmed_post(client, "/preview-html", data=data)
    assert "5 KGM" in html.fromstring(preview.data).text_content()
    page = open_editor(live_page, f"/?from={SOURCE}")
    number = f"{YEAR}-022"
    page.locator('[name="number"]').fill(number)
    form = page.locator("#invoice-form")
    unit = page.locator('[name="unit"] + button').first
    quantity = page.locator('[name="quantity"]')
    assert page.locator("#t-grand").inner_text() == "654,50"
    # A rejected export must keep both row identities through restoration.
    price = page.locator('[name="unit_price"]').first
    price.fill("invalid")
    assert submit_invoice(page) == 422
    price.fill("100")
    for language, total in (("de", "654,50"), ("en", "654.50")):
        if language == "en":
            with page.expect_navigation():
                page.locator(".langswitch a").filter(has_text="EN").click()
        assert form.evaluate("el => new FormData(el).getAll('unit')") == ["KGM", "LS"]
        assert unit.inner_text() == "KGM"
        assert quantity.first.input_value() == "5" and quantity.first.is_editable()
        assert quantity.last.input_value() == "1" and not quantity.last.is_editable()
        assert page.locator("#t-grand").inner_text() == total
    if replace:
        unit.click()
        page.locator(".combo-menu:visible .combo-opt").get_by_text("Day", exact=True).click()
        assert unit.inner_text() == "Days"
    assert submit_invoice(page) == 200
    exported = json.loads((app.OUTPUT_DIR / f"Invoice_{number}.json").read_bytes())
    assert [(it["unit"], Decimal(it["quantity"])) for it in exported["items"]] == [
        ("DAY" if replace else "KGM", 5), ("LS", 1)]
    xml = etree.fromstring(extract_xml_from_pdf((app.OUTPUT_DIR / f"Invoice_{number}.pdf").read_bytes()))
    assert xml.xpath('//*[local-name()="GrandTotalAmount"]/text()') == ["654.50"]


@pytest.mark.parametrize("also_bad_discount", [False, True])
def test_unknown_tax_in_template_blocks_export(client, live_page, also_bad_discount):
    assert export_invoice(client, data=dict(FORM, unit_price="500", discount="10", discount_type="abs")).status_code == 200
    source = app.OUTPUT_DIR / SOURCE
    sidecar = source.with_suffix(".json")
    draft = json.loads(sidecar.read_bytes())
    draft["invoice"]["tax_treatment"] = "unexpected"
    if also_bad_discount:
        draft["invoice"]["discount_type"] = "unknown"
    # The obsolete codes were already present when this invoice was archived.
    write_receipted_sidecar(source, draft)
    panel = html.fromstring(client.get("/settings/panel").data)
    assert not panel.xpath('//tr[@class="arch-row"]//span[@class="arch-amt"]')
    assert not json.loads(panel.xpath("//script[@data-archive-candidates]/text()")[0])
    url = panel.xpath('//a[contains(@href,"from=")]/@href')[0]
    page = open_editor(live_page, url)
    field = page.locator("#tax_treatment")
    assert not field.evaluate("el => el.checkValidity()")
    assert page.locator("#totals-provisional").is_visible()
    page.locator("#generate-btn").click()
    assert list(app.OUTPUT_DIR.glob("*.pdf")) == [source]
    with page.expect_navigation():
        page.locator(".langswitch a").filter(has_text="EN").click()
    page.locator("#buyer_country").select_option("AT")
    page.locator("#buyer_country").select_option("DE")
    assert not field.evaluate("el => el.checkValidity()")
    field.select_option("de_19")
    form = page.locator("#invoice-form")
    if also_bad_discount:
        assert not form.evaluate("el => el.checkValidity()")
        page.locator('[name="discount_type"] + button').click()
        page.locator(".combo-menu:visible .combo-opt").get_by_text("€", exact=True).click()
    assert form.evaluate("el => el.checkValidity()")
    assert page.locator("#t-grand").inner_text() == "583.10"
    assert submit_invoice(page) == 200
    new_pdf, = set(app.OUTPUT_DIR.glob("*.pdf")) - {source}
    xml = etree.fromstring(extract_xml_from_pdf(new_pdf.read_bytes()))
    assert xml.xpath('//*[local-name()="GrandTotalAmount"]/text()') == ["583.10"]
    assert json.loads(sidecar.read_bytes()) == draft


@pytest.mark.parametrize("line", [False, True])
def test_unknown_archived_discount_requires_choice_before_export(live_page, client, line):
    fields = ({"item_discount": "10", "item_discount_type": "pct"} if line else
              {"discount": "10", "discount_type": "abs"})
    assert export_invoice(client, data=dict(FORM, unit_price="500", **fields)).status_code == 200
    sidecar = (app.OUTPUT_DIR / SOURCE).with_suffix(".json")
    draft = json.loads(sidecar.read_bytes())
    # Both legacy spellings must still yield the amounts in the original PDF.
    draft.pop("_archive")
    if line:
        draft["items"][0]["item_discount_type"] = "percent"
        path = f"/?issuer=default&correction_source={SOURCE}&doc_type=384"
    else:
        draft["invoice"]["discount_type"] = "absolute"
        path = f"/?from={SOURCE}"
    app._write_json(sidecar, draft)
    page = open_editor(live_page, path)
    number = f"{YEAR}-022"
    page.locator('[name="number"]').fill(number)
    field = "item_discount_type" if line else "discount_type"
    form = page.locator("#invoice-form")
    assert not form.evaluate("el => el.checkValidity()")
    assert page.locator("#totals-provisional").is_visible()
    assert page.locator(".input-error-message").inner_text() == app.translate("de")["discount_type_required"]
    with page.expect_navigation():
        page.locator(".langswitch a").filter(has_text="EN").click()
    assert not form.evaluate("el => el.checkValidity()")
    assert page.locator(".input-error-message").inner_text() == app.translate("en")["discount_type_required"]
    page.locator(f'[name="{field}"] + button').click()
    page.locator(".combo-menu:visible .combo-opt").get_by_text("€", exact=True).click()
    assert form.evaluate("el => el.checkValidity()")
    assert page.locator(".input-error-message").count() == 0
    shown = page.locator("#t-grand").inner_text()
    assert shown == "583.10"
    assert submit_invoice(page) == 200
    xml = extract_xml_from_pdf((app.OUTPUT_DIR / f"Invoice_{number}.pdf").read_bytes())
    gross = etree.fromstring(xml).xpath('//*[local-name()="GrandTotalAmount"]/text()')
    assert [Decimal(amount) for amount in gross] == [Decimal(shown)]
    assert json.loads(sidecar.read_bytes()) == draft


def test_discount_modes_preserve_row_alignment_and_legacy_defaults(live_page, client):
    data = dict(FORM, description=["First", "Second", "Third"], quantity=["1"] * 3, unit=["C62"] * 3,
                unit_price=["500"] * 3, item_discount=["5"] * 3, item_discount_type=["pct", "abs", "pct"],
                discount="10", discount_type="abs")
    assert export_invoice(client, data=data).status_code == 200
    sidecar = (app.OUTPUT_DIR / SOURCE).with_suffix(".json")
    draft = json.loads(sidecar.read_bytes())
    draft.pop("_archive")
    del draft["invoice"]["discount_type"]
    draft["items"][0]["item_discount_type"] = "unknown"
    draft["items"][2]["item_discount_type"] = ""
    app._write_json(sidecar, draft)
    page = open_editor(live_page, f"/?from={SOURCE}")
    form = page.locator("#invoice-form")
    assert page.locator('[name="discount_type"]').input_value() == "abs"
    modes = "el => new FormData(el).getAll('item_discount_type')"
    assert form.evaluate(modes) == ["invalid", "abs", "pct"]
    assert not form.evaluate("el => el.checkValidity()")
    page.locator('[name="item_discount"]').first.fill("0")
    assert form.evaluate(modes) == ["pct", "abs", "pct"]
    assert form.evaluate("el => el.checkValidity()")
    assert page.locator("#t-grand").inner_text() == "1.737,40"


@pytest.mark.parametrize("field,value", [("buyer_name", "Be"), ("buyer_email", "changed@example.org")])
def test_autosave_after_customer_deletion_keeps_draft(client, live_page, field, value):
    from playwright.sync_api import expect

    app._write_json(app.CUSTOMERS_FILE, [{"name": "Alpha", "city": "Berlin"}])
    page = open_editor(live_page)
    page.evaluate("chooseCust(0)")
    page.locator("[name=description]").fill("Draft service")
    confirmed_post(client, "/customers/delete", data={"buyer_name": "Alpha"})
    assert not app.load_customers()
    with page.expect_response("**/customers/autosave*") as response:
        page.locator(f"[name={field}]").fill(value)
    assert response.value.status == 409
    expect(page.locator("[name=buyer_name]")).to_have_attribute("aria-invalid", "true")
    expect(page.locator("[name=_customer_identity]")).to_have_value("Alpha")
    expect(page.locator(f"[name={field}]")).to_have_value(value)
    expect(page.locator("[name=description]")).to_have_value("Draft service")
    assert not app.load_customers()


@pytest.fixture
def saved_clients(live_page):
    customers = [
        app.buyer_from_form(dict(FORM, buyer_name=name, buyer_contact=contact, buyer_payment_term_days="14"))
        for name, contact in (("Studio Alpha", "Person A"), ("Studio Beta", "Person B"))
    ]
    app.save_customers(customers)
    page = open_editor(live_page)

    def choose(customer):
        field = page.locator("[name=buyer_name]")
        field.click()
        field.fill(customer["name"])
        page.locator(".combo-menu:visible .combo-opt").get_by_text(customer["name"], exact=True).click()

    choose(customers[0])
    page.locator("[name=description]").fill("Design")
    page.locator("[name=unit_price]").fill("100")
    return page, customers, choose


def test_customer_switch_waits_for_pending_edit_and_discard_preserves_invoice(saved_clients):
    from playwright.sync_api import expect

    page, customers, choose = saved_clients
    first, second = customers
    identity = page.locator("[name=_customer_identity]")
    contact = page.locator("[name=buyer_contact]")
    dialog = page.locator("#customer-switch-dialog")
    contact.fill("Draft contact")
    page.locator("#cust-new-btn").click()
    dialog.locator("[value=cancel]").click()
    expect(contact).to_have_value("Draft contact")
    expect(identity).to_have_value(first["name"])

    # Release the pending save only once another customer has been chosen.
    held = []
    page.route("**/customers/autosave*", lambda route: held.append(route), times=1)
    with page.expect_request("**/customers/autosave*"):
        contact.fill("Unconfirmed contact")
    choose(second)
    expect(page.locator("#cust-new-btn")).to_be_disabled()
    expect(dialog).to_be_hidden()
    expect(identity).to_have_value(first["name"])
    with page.expect_response("**/customers/autosave*") as response:
        held.pop().continue_()
    assert response.value.status == 428
    dialog.locator("[value=discard]").click()
    expect(identity).to_have_value(second["name"])
    expect(contact).to_have_value(second["contact"])
    expect(page.locator("[name=description]")).to_have_value("Design")
    expect(page.frame_locator("#preview-frame").locator(".grand .amt")).to_have_text("EUR 119,00")
    assert app.load_customers() == customers
    assert not list(app.OUTPUT_DIR.glob("*.pdf"))


def test_customer_switch_during_export_requires_explicit_retry(saved_clients):
    from playwright.sync_api import expect

    page, customers, choose = saved_clients
    second = customers[1]
    generate = page.locator("#generate-btn")
    held = []
    page.route("**/settings/autosave*", lambda route: held.append(route), times=1)
    with page.expect_request("**/settings/autosave*"):
        generate.click()
    expect(generate).to_be_disabled()
    choose(second)
    expect(page.locator("[name=_customer_identity]")).to_have_value(second["name"])
    held.pop().continue_()
    expect(page.locator("#toast")).to_have_text(page.evaluate("window.MSG_EXPORT_CHANGED"))
    expect(generate).to_be_enabled()
    assert not list(app.OUTPUT_DIR.glob("*.pdf"))

    assert submit_invoice(page) == 200
    pdf, = app.OUTPUT_DIR.glob("*.pdf")
    xml = etree.fromstring(extract_xml_from_pdf(pdf.read_bytes()))
    assert xml.findtext(".//{*}BuyerTradeParty/{*}Name") == second["name"]
    assert json.loads(pdf.with_suffix(".json").read_bytes())["buyer"]["contact"] == second["contact"]


def test_export_rechecks_edits_after_customer_autosave(client, live_page):
    from playwright.sync_api import expect

    assert export_invoice(client, data=FORM).status_code == 200
    page = open_editor(live_page, f"/?from={SOURCE}")
    assert page.locator("[name=_customer_identity]").input_value() == FORM["buyer_name"]
    # Hold the real response until the seller save has completed. Re-entering
    # the current address schedules a save without requesting a confirmation.
    page.evaluate("""() => {
        const fetch = window.fetch;
        const gate = new Promise(resolve => { window.releaseCustomer = resolve; });
        window.fetch = async (...args) => {
            const response = await fetch(...args);
            if (args[0] === window.CUSTOMER_AUTOSAVE_URL) await gate;
            return response;
        };
    }""")
    with page.expect_response("**/customers/autosave*") as response:
        page.locator("[name=buyer_city]").dispatch_event("input")
    assert response.value.status == 200
    generate = page.locator("#generate-btn")
    with page.expect_response("**/settings/autosave*"):
        generate.click()
    page.evaluate("() => autosave.seller.pending()")
    expect(generate).to_be_disabled()
    page.locator("[name=description]").first.fill("Changed while saving")
    page.evaluate("() => window.releaseCustomer()")
    expect(generate).to_be_enabled()
    assert list(app.OUTPUT_DIR.glob("*.pdf")) == [app.OUTPUT_DIR / SOURCE]
    assert submit_invoice(page) == 200
    new_pdf, = set(app.OUTPUT_DIR.glob("*.pdf")) - {app.OUTPUT_DIR / SOURCE}
    invoice = json.loads(new_pdf.with_suffix(".json").read_bytes())
    assert invoice["items"][0]["description"] == "Changed while saving"


def test_stopped_export_without_abort_signal_still_saves_new_customer_edits(client, live_page):
    from playwright.sync_api import expect

    assert export_invoice(client, data=FORM).status_code == 200
    page, _ = live_page
    page.add_init_script("Object.defineProperty(window, 'navigation', {value: undefined})")
    open_editor(live_page, f"/?from={SOURCE}")
    page.route("**/generate*", lambda route: route.abort("aborted"))
    with page.expect_event("requestfailed", predicate=lambda req: "/generate" in req.url):
        page.locator("#generate-btn").click()
    with page.expect_response("**/customers/autosave*") as response:
        page.locator("[name=buyer_city]").fill("Köln")
    assert response.value.status == 428
    expect(page.locator("#customer-change-pending")).to_be_visible()
    assert list(app.OUTPUT_DIR.glob("*.pdf")) == [app.OUTPUT_DIR / SOURCE]


def test_archive_template_without_saved_customer_remains_an_editable_draft(client, live_page):
    assert export_invoice(client, data=FORM).status_code == 200
    confirmed_post(client, "/customers/delete", data={"buyer_name": FORM["buyer_name"]})
    page = open_editor(live_page, f"/?from={SOURCE}")
    assert page.locator("[name=_customer_identity]").input_value() == ""
    assert page.locator("[name=buyer_name]").input_value() == FORM["buyer_name"]
    assert not app.load_customers()
    page.locator("[name=buyer_name]").fill("New customer")
    with page.expect_response("**/customers/save*") as saved:
        page.locator("#cust-save-btn").click()
    assert saved.value.status == 200
    assert [customer["name"] for customer in app.load_customers()] == ["New customer"]


@pytest.mark.parametrize("language", ["de", "en"])
def test_save_items_requires_confirmed_customer_rename(live_page, language):
    from playwright.sync_api import expect

    customer = dict(name="Old", items=[dict(description="Old service", unit="HUR", quantity="1", unit_price="10")])
    app._write_json(app.CUSTOMERS_FILE, [customer])
    page, base = live_page
    page.context.add_cookies([{"name": "lang", "value": language, "url": base}])
    page = open_editor(live_page)
    page.evaluate("chooseCust(0)")
    name = page.locator('[name="buyer_name"]')
    name.fill("New")
    page.locator('[name="description"]').fill("New service")
    page.locator('[name="unit_price"]').fill("500")
    with page.expect_response("**/customers/items/save*") as blocked:
        page.locator("#save-items").click()
    assert blocked.value.status == 409
    expect(page.locator("#items-status")).to_have_text(app.translate(language)["customer_rename_required"])
    expect(name).to_have_attribute("aria-invalid", "true")
    expect(page.locator("#change-confirmation")).to_be_hidden()
    assert app.load_customers() == [customer]

    page.locator("#cust-save-btn").click()
    page.locator("#change-confirm-button").click()
    expect(page.locator('[name="_customer_identity"]')).to_have_value("New")
    expect(name).not_to_have_attribute("aria-invalid", "true")
    expect(page.locator("#items-status")).to_be_empty()
    assert app.load_customers()[0]["items"] == customer["items"]
    page.locator("#save-items").click()
    page.locator("#change-confirm-button").click()
    expect(page.locator("#items-status")).to_contain_text("(1)")
    saved, = app.load_customers()
    assert saved["name"] == "New" and saved["items"][0]["description"] == "New service"


@pytest.mark.parametrize("first_submit", [False, True])
def test_language_switch_preserves_correction_conflict(live_page, client, first_submit):
    assert export_invoice(client, data=FORM).status_code == 200
    page = open_editor(live_page, f"/?issuer=default&correction_source={SOURCE}&doc_type=384")
    assert save(client, begin(client), issue_date=f"{YEAR}-10-07", unit_price="999").status_code == 200
    page.locator('[name="number"]').fill(f"{YEAR}-012")
    if first_submit:
        assert submit_invoice(page) == 409
        assert not page.locator('[name="correction_revision"]').is_checked()
    with page.expect_navigation():
        page.locator(".langswitch a").filter(has_text="EN").click()
    assert page.locator('[name="unit_price"]').input_value() == "100"
    acknowledgement = page.locator('[name="correction_revision"]')
    assert acknowledgement.is_visible() and not acknowledgement.is_checked()
    assert acknowledgement.evaluate("el => el.required && !el.validity.valid")
    acknowledgement.check()
    assert submit_invoice(page) == 200


def test_items_cannot_switch_customers_on_name_collision(live_page):
    from playwright.sync_api import expect

    customers = [dict(name="Alpha", address_line="Old"), dict(name="Beta", address_line="Current")]
    app._write_json(app.CUSTOMERS_FILE, customers)
    page = open_editor(live_page)
    page.evaluate("chooseCust(0)")
    name = page.locator('[name="buyer_name"]')
    name.fill("Beta")
    page.locator('[name="description"]').fill("Alpha service")
    page.locator('[name="unit_price"]').fill("10")
    with page.expect_response("**/customers/items/save*") as request:
        page.locator("#save-items").click()
    assert request.value.status == 409
    expect(name).to_have_attribute("aria-invalid", "true")
    assert page.locator('[name="_customer_identity"]').input_value() == "Alpha"
    assert app.load_customers() == customers
    page.evaluate("chooseCust(1)")
    assert page.locator('[name="buyer_address_line"]').input_value() == "Current"


@pytest.mark.parametrize("delete", [False, True])
def test_clearing_buyer_preserves_correction_deadline(client, live_page, delete):
    due = (date.today() + timedelta(days=40)).isoformat()
    data = dict(FORM, issue_date=date.today().isoformat(), due_date=due)
    assert export_invoice(client, data=data).status_code == 200
    page = open_editor(live_page, f"/?issuer=default&correction_source={SOURCE}&doc_type=384")
    assert page.locator('[name="due_date"]').input_value() == due
    if delete:
        page.locator("#cust-delete-btn").click()
        page.locator("#change-confirm-button").click()
    else:
        page.locator("#cust-new-btn").click()
        page.wait_for_function("""() => document.querySelector('#customer-switch-dialog').open
            || !document.querySelector('[name="buyer_name"]').value""")
        if page.locator("#customer-switch-dialog").is_visible():
            page.locator("#customer-switch-dialog [value=discard]").click()
    page.wait_for_function("""() => !document.querySelector('[name="buyer_name"]').value""")
    assert page.locator('[name="due_date"]').input_value() == due


def test_delete_buyer_refreshes_tax_sum(live_page):
    app._write_json(app.CUSTOMERS_FILE, [dict(name="Example", country="US")])
    page = open_editor(live_page)
    page.evaluate("chooseCust(0)")
    page.locator('[name="description"]').fill("Design")
    page.locator('[name="unit_price"]').fill("100")
    assert page.locator("#tax_treatment").input_value() == "non_eu"
    page.locator("#cust-delete-btn").click()
    page.locator("#change-confirm-button").click()
    page.wait_for_function("() => document.querySelector('#tax_treatment').value === 'de_19'")
    assert page.locator("#t-grand").inner_text() == "119,00"


@pytest.mark.parametrize(("description", "quantity", "price", "expected"), [
    ("Design", "", "100", "0,00"),
    ("   ", "1", "100", "0,00"),
    ("Design", "9999999", "9999999.99", "118.999.987.981.000,01"),
])
def test_form_and_preview_agree(client, live_page, description, quantity, price, expected):
    page = open_editor(live_page)
    page.locator('[name="description"]').fill(description)
    page.locator('[name="quantity"]').fill(quantity)
    page.locator('[name="unit_price"]').fill(price)
    assert page.locator("#t-grand").inner_text() == expected
    data = dict(FORM, language="de", description=description, quantity=quantity, unit_price=price)
    response = confirmed_post(client, "/preview-html", data=data)
    assert response.status_code == 200
    assert html.fromstring(response.data).xpath('//div[@class="grand"]/span[@class="amt"]/text()') == ["EUR " + expected]
    if not quantity or not description.strip():
        assert page.locator(".line-sum").inner_text() == "—"
        assert page.locator("#totals-provisional").is_visible()
        assert export_invoice(client, data=data).status_code == 422
    else:
        assert page.locator("#totals-provisional").is_hidden()
        with page.expect_navigation():
            page.locator(".langswitch a").filter(has_text="EN").click()
        assert page.locator("#t-grand").inner_text() == "118,999,987,981,000.01"


def test_failed_designer_issuer_switch_clears_previous_pdf(live_page, client):
    from playwright.sync_api import expect

    identity, _ = add_issuer(client)
    page = open_editor(live_page)
    page.locator("#design-open").click()
    expect(page.locator("#design-save")).to_be_enabled()
    page.locator("#design-pdf").click()
    pdf = page.locator("#design-pdf-frame")
    expect(pdf).to_be_visible()
    page.route("**/designs?*", lambda route: route.fulfill(status=503, json={}))
    page.locator("#design-issuer").select_option(identity)
    expect(page.locator("#design-reload")).to_be_visible()
    expect(pdf).to_be_hidden()
    assert pdf.get_attribute("src") is None
    assert page.locator("#design-frame").get_attribute("srcdoc") is None
    expect(page.locator(".design-controls")).to_be_hidden()
    expect(page.locator("#design-save")).to_be_disabled()
    page.unroute("**/designs?*")
    page.locator("#design-reload").click()
    expect(page.locator("#design-save")).to_be_enabled()
    expect(page.locator(".design-controls")).to_be_visible()
