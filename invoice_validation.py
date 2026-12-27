"""Validate editable invoice inputs before rendering or publishing an export."""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from zugferd import PROFILE_GUIDELINES, TAX_TREATMENTS

PROFILES = tuple(PROFILE_GUIDELINES)
DOCUMENT_TYPES = ("380", "381", "384", "386")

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


def invoice_input_errors(form, *, items_only=False) -> list[dict]:
    """Return field/index/message-key triples; keep the original form untouched."""
    errors = []

    def error(field, key, index=0):
        errors.append({"field": field, "index": index, "key": key})

    def number(field, value, index=0, required=False):
        parsed = input_number(value)
        if (required and not str(value).strip()) or parsed is None or parsed < 0:
            error(field, "input_number_invalid", index)
        return parsed

    def check_discount(amount, mode, field, index=0):
        # Older forms omit the mode or leave it empty (percentage). A mode
        # cannot change the amount when no discount was entered.
        if amount and mode and mode not in ("pct", "abs"):
            error(field, "input_option_invalid", index)

    def checked_date(field, value, index=0):
        try:
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
                raise ValueError("Invalid ISO date")
            return date.fromisoformat(value)
        except ValueError:
            error(field, "input_date_invalid", index)
            return None

    def period(start_field, end_field, start, end, index=0):
        if not start and not end:
            return
        if not start or not end:
            error(start_field if not start else end_field, "input_period_incomplete", index)
            return
        first = checked_date(start_field, start, index)
        last = checked_date(end_field, end, index)
        if first and last and first > last:
            error(end_field, "input_period_order", index)

    if not items_only:
        # Legacy forms may omit these options. Never silently change an
        # explicitly selected tax rate, file format or document type.
        for field, allowed in (("tax_treatment", TAX_TREATMENTS), ("profile", PROFILES), ("doc_type", DOCUMENT_TYPES)):
            if field in form and form[field] not in allowed:
                error(field, "input_option_invalid")
        if not re.fullmatch(r"[A-Za-z]{3}", form.get("currency", "EUR").strip()):
            error("currency", "input_currency_invalid")
        note = form.get("closing_note", "").replace("\r\n", "\n").replace("\r", "\n").strip()
        if len(note) > 500 or len(note.splitlines()) > 6 or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", note):
            error("closing_note", "input_closing_note_invalid")

        discount = number("discount", form.get("discount", "0"))
        check_discount(discount, form.get("discount_type"), "discount_type")
        number("prepaid", form.get("prepaid", "0"))
        period("service_start", "service_end", form.get("service_start"), form.get("service_end"))
        checked_date("issue_date", form.get("issue_date", ""))
        if form.get("due_date") and form.get("doc_type") != "381":
            checked_date("due_date", form["due_date"])
        if form.get("ref_date") and form.get("doc_type") in ("381", "384"):
            checked_date("ref_date", form["ref_date"])

    required = ("description", "quantity", "unit", "unit_price")
    optional = () if items_only else (
        "item_discount", "item_discount_type", "item_discount_reason", "item_start", "item_end",
    )
    fields = {name: form.getlist(name) for name in required + optional}
    row_count = max(len(fields[name]) for name in required)
    for name in required:
        if len(fields[name]) != row_count:
            error(name, "input_item_incomplete", len(fields[name]))
    # Older clients omit whole optional columns, or stop at the last nonempty
    # row. Never guess which of two filled rows a partial column belongs to.
    used = max((i + 1 for i, desc in enumerate(fields["description"]) if desc.strip()), default=0)
    for name in optional:
        count = len(fields[name])
        if 0 < count < used or count > row_count:
            error(name, "input_item_incomplete", min(count, row_count))
    for index in range(row_count):
        def value(name, default="", index=index):
            values = fields.get(name, ())
            return values[index] if index < len(values) else default

        description = value("description").strip()
        if description and not value("unit").strip() and index < len(fields["unit"]):
            error("unit", "input_required", index)
        quantity = number("quantity", value("quantity", "1"), index, required=bool(description))
        price = number("unit_price", value("unit_price", "0"), index, required=bool(description))
        discount = number("item_discount", value("item_discount", "0"), index)
        check_discount(discount, value("item_discount_type"), "item_discount_type", index)
        start, end = value("item_start"), value("item_end")
        period("item_start", "item_end", start, end, index)
        # A fresh empty row has quantity 1 and price/discount 0. Never discard a
        # line on which the user already entered an amount or other line details.
        if not description and ((value("quantity", "1").strip() and quantity != 1) or price != 0
                                or discount != 0 or start or end or value("item_discount_reason").strip()):
            error("description", "input_description_required", index)
    return errors
