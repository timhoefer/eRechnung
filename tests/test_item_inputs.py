"""Form row contracts, independent of PDF rendering and archive state."""
import pytest
from werkzeug.datastructures import MultiDict

from app import parse_items
from invoice_validation import invoice_input_errors


def form_rows(**changes):
    fields = dict(issue_date="2026-07-14", description=["First", "", "Third"],
                  quantity=["1", "1", "2"], unit=["HUR", "C62", "HUR"],
                  unit_price=["10", "0", "10"])
    return MultiDict({**fields, **changes})


@pytest.mark.parametrize("quantities,expected,error", [
    (["1", "1"], "1", "input_item_incomplete"),
    (["1", "1", ""], "0", "input_number_invalid"),
    (["1", "1", "0"], "0", None),
])
def test_missing_cleared_and_zero_quantities_remain_distinct(quantities, expected, error):
    form = form_rows(quantity=quantities)
    assert parse_items(form)[1]["quantity"] == expected
    assert invoice_input_errors(form) == (
        [{"field": "quantity", "index": 2, "key": error}] if error else [])


@pytest.mark.parametrize("units,error", [
    (["HUR", "C62"], "input_item_incomplete"),
    (["HUR", "C62", ""], "input_required"),
])
def test_unit_fallback_only_for_display(units, error):
    form = form_rows(unit=units)
    assert parse_items(form)[1]["unit"] == "C62"
    assert invoice_input_errors(form) == [{"field": "unit", "index": 2, "key": error}]


@pytest.mark.parametrize("mode", [False, True])
def test_invalid_raw_lump_sum_quantity_is_checked_before_normalization(mode):
    form = form_rows(unit=["HUR", "C62", "LS"], quantity=["1", "1", "bad"])
    assert parse_items(form)[1]["quantity"] == "1"
    assert invoice_input_errors(form, items_only=mode) == [
        {"field": "quantity", "index": 2, "key": "input_number_invalid"}]


@pytest.mark.parametrize("column,index", [
    ([], None), (["10"], 1), (["10", ""], 2),
    (["10", "", "5"], None), (["10", "", "5", ""], 3),
])
def test_optional_columns_must_cover_all_used_rows_without_extra_values(column, index):
    form = form_rows(item_discount=column)
    assert invoice_input_errors(form) == (
        [{"field": "item_discount", "index": index, "key": "input_item_incomplete"}]
        if index is not None else [])
    assert not invoice_input_errors(form, items_only=True)


def test_legacy_columns_can_stop_after_last_used_row():
    form = form_rows(description=["First", "Second", " "], quantity=["1", "2", "1"],
                     unit_price=["5", "10", ""], item_start=["", "2026-07-10"],
                     item_end=["", "2026-07-12"], item_discount=["", "2,50"])
    assert not invoice_input_errors(form)
    first, second = parse_items(form)
    assert first["item_start"] is None and first["item_end"] is None
    assert (second["item_start"], second["item_end"]) == ("2026-07-10", "2026-07-12")
    assert (second["item_discount"], second["item_discount_type"]) == ("2.50", "pct")
