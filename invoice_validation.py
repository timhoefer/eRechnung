"""Validate editable invoice inputs before rendering or publishing an export."""
from __future__ import annotations

import re
from dataclasses import dataclass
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


def preview_number(value: str) -> str:
    """Allow a preview while the user is still editing an incomplete number."""
    return normalize_number(value) if input_number(value) is not None else "0"


def _preview_price(value: str | None) -> str | None:
    """A described line needs an explicit price, including when it is free."""
    if not value or not value.strip():
        return None
    price = input_number(value)
    return normalize_number(value) if price is not None and price >= 0 else None


_BASE_FIELDS = ("description", "quantity", "unit", "unit_price")
_INVOICE_FIELDS = ("item_discount", "item_discount_type", "item_discount_reason", "item_start", "item_end")


def _invalid_discount_mode(amount: Decimal | None, mode: str | None) -> bool:
    # Older forms omit the mode or leave it empty (percentage). A mode
    # cannot change the amount when no discount was entered.
    return bool(amount and mode and mode not in ("pct", "abs"))


@dataclass(frozen=True, slots=True)
class _ItemRow:
    """One submitted row. Defaults apply to missing cells only, never cleared inputs."""
    description: str = ""
    quantity: str = "1"
    unit: str | None = None
    unit_price: str | None = None
    item_discount: str = "0"
    item_discount_type: str = "pct"
    item_discount_reason: str = ""
    item_start: str = ""
    item_end: str = ""

    def normalized(self, *, preview: bool, items_only: bool) -> dict[str, str | None]:
        number = preview_number if preview else normalize_number
        unit = self.unit or ""
        item: dict[str, str | None] = {
            "description": self.description.strip(),
            "quantity": "1" if self.unit == "LS" else number(self.quantity),
            "unit": unit,
            "unit_price": _preview_price(self.unit_price) if preview else normalize_number(self.unit_price),
        }
        # None excludes the line from provisional totals. Keep the known
        # quantity visible when only the price is unresolved.
        if preview:
            discount = input_number(self.item_discount)
            if not unit.strip() or discount is None or _invalid_discount_mode(discount, self.item_discount_type):
                item["quantity"] = None
        if not items_only:
            item.update(
                item_start=self.item_start or None,
                item_end=self.item_end or None,
                item_discount=number(self.item_discount),
                item_discount_type=self.item_discount_type or "pct",
                item_discount_reason=self.item_discount_reason.strip() or None,
            )
        return item


def _read_rows(form, *, items_only: bool) -> tuple[list[_ItemRow], list[dict]]:
    """Read each column once. Keep empty rows until all field indices have been checked."""
    optional = () if items_only else _INVOICE_FIELDS
    columns = {name: form.getlist(name) for name in _BASE_FIELDS + optional}
    count = max(len(columns[name]) for name in _BASE_FIELDS)
    errors = []
    for name in _BASE_FIELDS:
        if len(columns[name]) != count:
            errors.append({"field": name, "index": len(columns[name]), "key": "input_item_incomplete"})
    # Older clients omit optional columns, or stop at the last nonempty row.
    used = max((i + 1 for i, desc in enumerate(columns["description"]) if desc.strip()), default=0)
    for name in optional:
        size = len(columns[name])
        if 0 < size < used or size > count:
            errors.append({"field": name, "index": min(size, count), "key": "input_item_incomplete"})
    rows = [
        _ItemRow(**{name: values[i] for name, values in columns.items() if i < len(values)})
        for i in range(count)
    ]
    return rows, errors


def parse_items(form) -> list[dict]:
    """Tolerant preview only. Never truncate the preview at a partial column."""
    rows, _ = _read_rows(form, items_only=False)
    return [row.normalized(preview=True, items_only=False) for row in rows if row.description.strip()]


@dataclass(frozen=True)
class ValidatedInputs:
    items: list[dict]
    errors: list[dict]


def validate_invoice_inputs(form, *, items_only: bool = False) -> ValidatedInputs:
    """Return usable items only after all checks on the original input have passed."""
    errors = []

    def error(field, key, index=0):
        errors.append({"field": field, "index": index, "key": key})

    def number(field, value, index=0, required=False):
        parsed = input_number(value)
        if (required and not str(value).strip()) or parsed is None or parsed < 0:
            error(field, "input_number_invalid", index)
        return parsed

    def check_discount(amount, mode, field, index=0):
        if _invalid_discount_mode(amount, mode):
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

    if "_review_items" in form:
        error("_review_items", "item_review_hint")
    rows, column_errors = _read_rows(form, items_only=items_only)
    errors.extend(column_errors)
    for index, row in enumerate(rows):
        description = row.description.strip()
        if description and row.unit is not None and not row.unit.strip():
            error("unit", "input_required", index)
        quantity = number("quantity", row.quantity, index, required=bool(description))
        # A missing cell already has a column error. A cleared price needs its own error.
        price = number("unit_price", row.unit_price, index, required=bool(description) and row.unit_price is not None)
        discount = number("item_discount", row.item_discount, index)
        check_discount(discount, row.item_discount_type, "item_discount_type", index)
        start, end = row.item_start, row.item_end
        period("item_start", "item_end", start, end, index)
        # A fresh empty row has quantity 1 and price/discount 0. Never discard a
        # line on which the user already entered an amount or other line details.
        if not description and ((row.quantity.strip() and quantity != 1) or price != 0
                                or discount != 0 or start or end or row.item_discount_reason.strip()):
            error("description", "input_description_required", index)
    if errors:
        return ValidatedInputs(items=[], errors=errors)
    items = [row.normalized(preview=False, items_only=items_only) for row in rows if row.description.strip()]
    return ValidatedInputs(items=items, errors=[])
