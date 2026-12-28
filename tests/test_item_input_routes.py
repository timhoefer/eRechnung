"""The same invoice rows across preview, export and reusable customer items."""
import json

import pytest
from helpers import confirmed_post, export_invoice
from lxml import html
from test_invoice_inputs import preserved
from test_issuer_profiles import FORM
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app


def preview_lines(client, fields):
    response = client.post("/preview-html", data=fields)
    assert response.status_code == 200
    rows = html.fromstring(response.data).xpath("//tbody/tr")
    return [(row[0].text.strip(), row[-1].text_content().strip()) for row in rows]


def test_empty_middle_row_keeps_lump_sum_and_discount_together(client, fast_generation):
    fields = dict(FORM, description=[" Design ", "", "Package"], unit=["HUR", "C62", "LS"],
                  quantity=["1,5", "1", "7"], unit_price=["12,40", "0", "125,50"],
                  item_discount=["", "", "5,50"], item_discount_type=["pct", "pct", "abs"],
                  item_discount_reason=["", "", " Loyalty "])
    assert preview_lines(client, fields) == [("Design", "EUR 18.60"), ("Package", "EUR 120.00")]
    expected = [
        dict(description="Design", unit="HUR", quantity="1.5", unit_price="12.40"),
        dict(description="Package", unit="LS", quantity="1", unit_price="125.50"),
    ]
    saved = confirmed_post(client, "/customers/items/save", data=fields)
    assert saved.json["items"] == expected
    assert export_invoice(client, data=fields).status_code == 200
    invoice = json.loads(next(app.OUTPUT_DIR.glob("*.json")).read_bytes())
    first, second = invoice["items"]
    assert [{key: item[key] for key in expected[0]} for item in (first, second)] == expected
    assert first["item_discount"] == "0"
    assert (second["item_discount"], second["item_discount_type"], second["item_discount_reason"]) == (
        "5.50", "abs", "Loyalty")


@pytest.mark.parametrize("prices", [["20"], ["20", "12 EUR"]])
def test_preview_keeps_unfinished_row_but_neither_save_accepts_it(client, prices):
    fields = dict(FORM, description=["Design", "Editing"], quantity=["2", "3"],
                  unit=["HUR", "HUR"], unit_price=prices)
    assert preview_lines(client, fields) == [("Design", "EUR 40.00"), ("Editing", "EUR 0.00")]
    saved = client.post("/customers/items/save", data=fields)
    assert saved.status_code == 422
    for errors in (saved.json["errors"], preserved(export_invoice(client, data=fields), fields)):
        assert any(e["field"] == "unit_price" and e["index"] == 1 for e in errors)
    assert not app.CUSTOMERS_FILE.exists()
    assert not list(app.OUTPUT_DIR.iterdir())


def test_incomplete_discount_column_only_blocks_invoice_export(client):
    fields = dict(FORM, description=["A", "B"], quantity=["1", "2"], unit=["C62", "HUR"],
                  unit_price=["10", "20"], item_discount=["10"])
    assert preview_lines(client, fields) == [("A", "EUR 9.00"), ("B", "EUR 40.00")]
    errors = preserved(export_invoice(client, data=fields), fields)
    assert any(e["field"] == "item_discount" and e["index"] == 1 for e in errors)
    saved = confirmed_post(client, "/customers/items/save", data=fields)
    assert [item["description"] for item in saved.json["items"]] == ["A", "B"]
    assert all("item_discount" not in item for item in saved.json["items"])


def test_unconfirmed_legacy_positions_cannot_be_submitted_directly(client):
    fields = dict(FORM, _review_items="1")
    errors = preserved(export_invoice(client, data=fields), fields)
    assert any(e["field"] == "_review_items" for e in errors)
    assert client.post("/customers/items/save", data=fields).status_code == 422
    assert not app.CUSTOMERS_FILE.exists()
    assert not list(app.OUTPUT_DIR.iterdir())
