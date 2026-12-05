"""Validate editable invoice inputs before rendering or publishing an export."""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

# Keep entered values inside the calculation/rendering range. In particular,
# finite exponents can still overflow Decimal quantization or expand huge text.
MAX_INPUT_NUMBER = Decimal("1e12")
MIN_INPUT_NUMBER = Decimal("1e-12")


def normalize_number(value) -> str:
    """Match InvoiceCalc's decimal/comma and German thousands notation."""
    text = str(value or "").strip()
    if "," in text:
        if not re.fullmatch(r"[+-]?(?:[0-9]*|[0-9]{1,3}(?:\.[0-9]{3})+),[0-9]*(?:[eE][+-]?[0-9]+)?", text):
            return text
        text = text.replace(".", "").replace(",", ".")
    elif text.count(".") >= 2:
        if not re.fullmatch(r"[+-]?[0-9]{1,3}(?:\.[0-9]{3})+(?:[eE][+-]?[0-9]+)?", text):
            return text
        text = text.replace(".", "")
    return text or "0"


def input_number(value) -> Decimal | None:
    """Reject partial parses, non-finite numbers and unsupported notation."""
    if len(str(value or "").strip()) > 128:
        return None
    text = normalize_number(value)
    if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", text):
        return None
    try:
        number = Decimal(text)
        if not number.is_finite():
            return None
        magnitude = number.copy_abs()
        return number if magnitude == 0 or MIN_INPUT_NUMBER <= magnitude <= MAX_INPUT_NUMBER else None
    except (ValueError, ArithmeticError):
        return None


def invoice_input_errors(form) -> list[dict]:
    """Return field/index/message-key triples; keep the original form untouched."""
    errors = []

    def error(field, key, index=0):
        errors.append({"field": field, "index": index, "key": key})

    def number(field, value, index=0, required=False):
        parsed = input_number(value)
        if (required and not str(value).strip()) or parsed is None or parsed < 0:
            error(field, "input_number_invalid", index)
        return parsed

    def period(start_field, end_field, start, end, index=0):
        if not start and not end:
            return
        if not start or not end:
            error(start_field if not start else end_field, "input_period_incomplete", index)
            return
        try:
            if not all(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value) for value in (start, end)):
                raise ValueError("Invalid ISO date")
            first, last = date.fromisoformat(start), date.fromisoformat(end)
        except ValueError:
            error(start_field, "input_date_invalid", index)
            return
        if first > last:
            error(end_field, "input_period_order", index)

    note = form.get("closing_note", "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(note) > 500 or len(note.splitlines()) > 6 or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", note):
        error("closing_note", "input_closing_note_invalid")

    for field in ("discount", "prepaid"):
        number(field, form.get(field, "0"))
    period("service_start", "service_end", form.get("service_start"), form.get("service_end"))

    fields = {name: form.getlist(name) for name in (
        "description", "quantity", "unit_price", "item_discount", "item_discount_reason",
        "item_start", "item_end",
    )}
    for index in range(max((len(values) for values in fields.values()), default=0)):
        def value(name, default="", index=index):
            values = fields[name]
            return values[index] if index < len(values) else default

        description = value("description").strip()
        quantity = number("quantity", value("quantity", "1"), index, required=bool(description))
        price = number("unit_price", value("unit_price", "0"), index, required=bool(description))
        discount = number("item_discount", value("item_discount", "0"), index)
        start, end = value("item_start"), value("item_end")
        period("item_start", "item_end", start, end, index)
        # A fresh empty row has quantity 1 and price/discount 0. Never discard a
        # line on which the user already entered an amount or other line details.
        if not description and ((value("quantity", "1").strip() and quantity != 1) or price != 0
                                or discount != 0 or start or end or value("item_discount_reason").strip()):
            error("description", "input_description_required", index)
    return errors
