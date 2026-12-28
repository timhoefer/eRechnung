"""Form row contracts, independent of PDF rendering and archive state."""
import pytest
from werkzeug.datastructures import MultiDict

from invoice_validation import parse_items, validate_invoice_inputs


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
    assert validate_invoice_inputs(form).errors == (
        [{"field": "quantity", "index": 2, "key": error}] if error else [])


@pytest.mark.parametrize("prices,expected,error", [
    (["10", "0"], None, "input_item_incomplete"),
    (["10", "0", " "], None, "input_number_invalid"),
    (["10", "0", "1.2.3"], None, "input_number_invalid"),
    (["10", "0", "-5"], None, "input_number_invalid"),
    (["10", "0", "1e-13"], None, "input_number_invalid"),
    (["10", "0", "1e309"], None, "input_number_invalid"),
    (["10", "0", "0,00"], "0.00", None),
    (["10", "0", "1.234,56"], "1234.56", None),
    (["10", "0", "0.0049999999999999999"], "0.0049999999999999999", None),
])
def test_preview_preserves_quantity_and_only_shows_valid_prices(prices, expected, error):
    form = form_rows(unit_price=prices)
    item = parse_items(form)[1]
    assert item["quantity"] == "2"
    assert item["unit_price"] == expected
    assert validate_invoice_inputs(form).errors == (
        [{"field": "unit_price", "index": 2, "key": error}] if error else [])


@pytest.mark.parametrize("units,error", [
    (["HUR", "C62"], "input_item_incomplete"),
    (["HUR", "C62", ""], "input_required"),
])
def test_missing_unit_never_previews_an_invented_piece_or_amount(units, error):
    form = form_rows(unit=units)
    incomplete = parse_items(form)[1]
    assert incomplete["unit"] == ""
    assert incomplete["quantity"] is None
    assert validate_invoice_inputs(form).errors == [{"field": "unit", "index": 2, "key": error}]


@pytest.mark.parametrize("items_only", [False, True])
def test_invalid_raw_lump_sum_quantity_is_checked_before_normalization(items_only):
    form = form_rows(unit=["HUR", "C62", "LS"], quantity=["1", "1", "bad"])
    assert parse_items(form)[1]["quantity"] == "1"
    result = validate_invoice_inputs(form, items_only=items_only)
    assert result.items == []
    assert result.errors == [
        {"field": "quantity", "index": 2, "key": "input_number_invalid"}]


@pytest.mark.parametrize("column,index", [
    ([], None), (["10"], 1), (["10", ""], 2),
    (["10", "", "5"], None), (["10", "", "5", ""], 3),
])
def test_optional_columns_must_cover_all_used_rows_without_extra_values(column, index):
    form = form_rows(item_discount=column)
    assert validate_invoice_inputs(form).errors == (
        [{"field": "item_discount", "index": index, "key": "input_item_incomplete"}]
        if index is not None else [])
    assert not validate_invoice_inputs(form, items_only=True).errors


def test_legacy_columns_can_stop_after_last_used_row():
    form = form_rows(description=["First", "Second", " "], quantity=["1", "2", "1"],
                     unit_price=["5", "10", ""], item_start=["", "2026-07-10"],
                     item_end=["", "2026-07-12"], item_discount=["", "2,50"])
    result = validate_invoice_inputs(form)
    assert not result.errors
    assert result.items == parse_items(form)
    first, second = result.items
    assert first["item_start"] is None and first["item_end"] is None
    assert (second["item_start"], second["item_end"]) == ("2026-07-10", "2026-07-12")
    assert (second["item_discount"], second["item_discount_type"]) == ("2.50", "pct")


def test_each_item_column_is_read_once_and_input_is_preserved():
    seen = set()

    class SingleReadForm(MultiDict):
        def getlist(self, key, *args, **kwargs):
            assert key not in seen
            seen.add(key)
            return super().getlist(key, *args, **kwargs)

    original = form_rows(quantity=["1,25", "1", "2"], unit_price=["1.200,50", "0", "10"])
    form = SingleReadForm(original)
    result = validate_invoice_inputs(form)
    assert not result.errors
    assert (result.items[0]["quantity"], result.items[0]["unit_price"]) == ("1.25", "1200.50")
    assert form == original
