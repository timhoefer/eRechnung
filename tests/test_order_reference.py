"""Keep purchase orders distinct from buyer routing and retain them in adjustments."""
import json

import pytest
from helpers import confirmed_post, export_invoice
from lxml import etree, html
from test_invoice_revisions import begin, save
from test_issuer_profiles import FORM, YEAR
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation
from test_xml import make_data

import app as appmod
import invoice_archive
from zugferd import build_xml, validate_xml_bytes


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
@pytest.mark.parametrize("order", [None, "", "PO-2026/017 & A"])
def test_xml_keeps_buyer_and_order_references_separate(profile, order):
    data = make_data()
    data["invoice"].update(profile=profile)
    if order is not None:
        data["invoice"]["order_reference"] = order
    data["buyer"]["reference"] = "ROUTING-42"
    xml = build_xml(data)
    root = etree.fromstring(xml)
    ns = {"ram": "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"}
    agreement = root.find(".//ram:ApplicableHeaderTradeAgreement", ns)
    assert agreement.find("ram:BuyerReference", ns).text == "ROUTING-42"
    documents = agreement.findall("ram:BuyerOrderReferencedDocument", ns)
    assert len(documents) == (1 if order else 0)
    if order:
        assert documents[0].find("ram:IssuerAssignedID", ns).text == order
    ok, messages = validate_xml_bytes(xml)
    assert ok, messages


@pytest.mark.parametrize("journey", ["template", "correction", "cancellation", "revision"])
@pytest.mark.parametrize("order", ["", "PO-2026/017 & A"])
def test_saved_order_is_visible_when_opening_invoice(client, fast_generation, journey, order):
    assert export_invoice(client, data=dict(FORM, order_reference=order)).status_code == 200
    source = f"Invoice_{FORM['number']}.pdf"
    if journey == "revision":
        response = client.get(begin(client))
    elif journey == "template":
        response = client.get("/", query_string={"from": source})
    else:
        response = client.get("/", query_string={"correction_source": source,
                              "doc_type": "384" if journey == "correction" else "381"})
    assert response.status_code == 200
    page = html.fromstring(response.data)
    assert page.get_element_by_id("order-reference").get("value") == order
    assert ("hidden" not in page.get_element_by_id("order-reference-row").attrib) == bool(order)
    assert ("hidden" in page.get_element_by_id("add-order-reference").attrib) == bool(order)
    # A wholly new invoice does not inherit the previous invoice's order.
    fresh = html.fromstring(client.get("/").data)
    assert fresh.get_element_by_id("order-reference").get("value") == ""
    assert "hidden" in fresh.get_element_by_id("order-reference-row").attrib


@pytest.mark.parametrize("journey", ["correction", "cancellation", "revision"])
@pytest.mark.parametrize("order", ["PO-ORIGINAL", "PO-REVISED", ""])
def test_adjustment_can_keep_change_or_remove_order_without_changing_original(client, fast_generation, journey, order):
    assert export_invoice(client, data=dict(FORM, order_reference="PO-ORIGINAL")).status_code == 200
    original = appmod.OUTPUT_DIR / f"Invoice_{FORM['number']}.json"
    before = original.read_bytes()
    if journey == "revision":
        assert save(client, begin(client), order_reference=order).status_code == 200
        current = json.loads(original.read_bytes())
        if order != "PO-ORIGINAL":
            old = next((appmod.OUTPUT_DIR / ".versions").rglob(original.name))
            assert old.read_bytes() == before
    else:
        fields = dict(FORM, number=f"{YEAR}-012", correction_source=original.with_suffix(".pdf").name,
                      doc_type="384" if journey == "correction" else "381", order_reference=order)
        assert export_invoice(client, data=fields).status_code == 200
        current = json.loads((appmod.OUTPUT_DIR / f"Invoice_{YEAR}-012.json").read_bytes())
        assert original.read_bytes() == before
    assert current["invoice"]["order_reference"] == (order or None)
    assert current["buyer"]["reference"] == FORM["buyer_reference"]


def test_order_belongs_to_invoice_not_saved_customer(client, fast_generation):
    fields = dict(FORM, order_reference="  PO-17 & <A>  ")
    assert confirmed_post(client, "/customers/save", data=fields).status_code == 302
    customer = json.loads(appmod.CUSTOMERS_FILE.read_text())[0]
    assert customer["reference"] == FORM["buyer_reference"]
    assert "order_reference" not in customer
    assert export_invoice(client, data=fields).status_code == 200
    saved = json.loads((appmod.OUTPUT_DIR / f"Invoice_{FORM['number']}.json").read_bytes())
    assert saved["invoice"]["order_reference"] == "PO-17 & <A>"
    preview = client.post("/preview-html", data=fields).get_data(as_text=True)
    assert "PO-17 &amp; &lt;A&gt;" in preview


def test_failed_export_does_not_restore_removed_order_from_original(client, fast_generation, monkeypatch):
    assert export_invoice(client, data=dict(FORM, order_reference="PO-ORIGINAL")).status_code == 200

    def unavailable(*args, **kwargs):
        raise OSError("Archive unavailable")

    monkeypatch.setattr(invoice_archive, "archive_invoice", unavailable)
    response = export_invoice(client, data=dict(FORM, number=f"{YEAR}-012", order_reference="",
                              correction_source=f"Invoice_{FORM['number']}.pdf", doc_type="384"))
    assert response.status_code == 409
    page = html.fromstring(response.data)
    assert page.get_element_by_id("order-reference").get("value") == ""
    assert "hidden" in page.get_element_by_id("order-reference-row").attrib
