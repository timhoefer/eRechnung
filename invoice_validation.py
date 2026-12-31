"""Validate editable invoice inputs before rendering or publishing an export."""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import NamedTuple, TypedDict

from invoice_dates import InvoiceDates, period_errors, read_invoice_dates
from invoice_identity import InvoiceIdentity, read_invoice_identity
from invoice_text import read_closing_note
from zugferd import PROFILE_GUIDELINES, TAX_TREATMENTS

PROFILES = tuple(PROFILE_GUIDELINES)

# Keep entered values inside the calculation/rendering range. In particular,
# finite exponents can still overflow Decimal quantization or expand huge text.
MAX_INPUT_NUMBER = Decimal("1e12")
MIN_INPUT_NUMBER = Decimal("1e-12")


def valid_seller_email(value: str | None) -> bool:
    """Match the optional, single-address HTML email control, including local domains."""
    if not value:
        return True
    local, _, domain = value.partition("@")
    return bool(re.fullmatch(r"[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+", local)) and all(
        re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
        for label in domain.split(".")
    )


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


class _ParsedNumber(NamedTuple):
    """Keep the original precision for storage and the exact value for validation."""
    text: str
    value: Decimal | None

    @property
    def nonnegative(self) -> bool:
        return self.value is not None and self.value >= 0


# A partial input contributes zero in a preview, but never passes validation.
_INVALID_NUMBER = _ParsedNumber("0", None)


def _parse_number(value) -> _ParsedNumber:
    if len(str(value or "").strip()) > 128:
        return _INVALID_NUMBER
    text = normalize_number(value)
    if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", text):
        return _INVALID_NUMBER
    try:
        number = Decimal(text)
        if not number.is_finite():
            return _INVALID_NUMBER
        magnitude = number.copy_abs()
        if magnitude and not MIN_INPUT_NUMBER <= magnitude <= MAX_INPUT_NUMBER:
            return _INVALID_NUMBER
        return _ParsedNumber(text, number)
    except (ValueError, ArithmeticError):
        return _INVALID_NUMBER


def input_number(value) -> Decimal | None:
    """Reject partial parses, non-finite numbers and unsupported notation."""
    return _parse_number(value).value


def preview_number(value: str) -> str:
    """Allow a preview while the user is still editing an incomplete number."""
    return _parse_number(value).text


def _preview_price(value: str | None) -> str | None:
    """A described line needs an explicit price, including when it is free."""
    if not value or not value.strip():
        return None
    price = _parse_number(value)
    return price.text if price.nonnegative else None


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
            "description": self.description,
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
    # A pasted BOM surrounded only by whitespace is not a description.
    # Match InvoiceItems.hasDescription without changing meaningful text.
    columns["description"] = [
        value.strip() if value.replace("\ufeff", "").strip() else "" for value in columns["description"]
    ]
    count = max(len(columns[name]) for name in _BASE_FIELDS)
    errors = []
    for name in _BASE_FIELDS:
        if len(columns[name]) != count:
            errors.append({"field": name, "index": len(columns[name]), "key": "input_item_incomplete"})
    # Older clients omit optional columns, or stop at the last nonempty row.
    used = max((i + 1 for i, desc in enumerate(columns["description"]) if desc), default=0)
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
    return [row.normalized(preview=True, items_only=False) for row in rows if row.description]


class InvoiceAdjustments(TypedDict):
    discount: str
    discount_type: str
    discount_reason: str | None
    prepaid: str
    prepaid_ref: str | None


def read_adjustments(form) -> tuple[InvoiceAdjustments, list[dict]]:
    """Return preview values and any errors that prevent using them for export."""
    discount = _parse_number(form.get("discount", "0"))
    # Compare effective modes so an empty legacy selection agrees with percent.
    modes = [value or "pct" for value in form.getlist("discount_type")]
    mode = modes[0] if modes else "pct"
    prepaid = _parse_number(form.get("prepaid", "0"))
    errors = []
    if not discount.nonnegative:
        errors.append({"field": "discount", "index": 0, "key": "input_number_invalid"})
    if _invalid_discount_mode(discount.value, mode) or (discount.value and len(set(modes)) > 1):
        errors.append({"field": "discount_type", "index": 0, "key": "input_option_invalid"})
    if not prepaid.nonnegative:
        errors.append({"field": "prepaid", "index": 0, "key": "input_number_invalid"})

    # Missing modes in the editor mean percent. Existing archive records have
    # their own defaults and must not be passed through this form reader.
    return InvoiceAdjustments(
        discount=discount.text,
        discount_type="abs" if mode == "abs" else "pct",
        discount_reason=form.get("discount_reason", "").strip() or None,
        prepaid=prepaid.text,
        prepaid_ref=form.get("prepaid_ref", "").strip() or None,
    ), errors


@dataclass(frozen=True, slots=True)
class InvoiceHeader:
    """Values shared by the preview and the checked export, apart from line items."""
    identity: InvoiceIdentity
    dates: InvoiceDates
    adjustments: InvoiceAdjustments
    tax_treatment: str
    profile: str
    currency: str | None
    closing_note: str | None

    def invoice_fields(self, language: str) -> dict:
        due_date, terms = self.dates.payment_terms(self.identity.doc_type, language)
        return {
            **self.identity.invoice_fields(),
            "issue_date": self.dates.issue_date,
            "due_date": due_date,
            "payment_terms": terms,
            "service_start": self.dates.service_start,
            "service_end": self.dates.service_end,
            "currency": self.currency,
            "tax_treatment": self.tax_treatment,
            "profile": self.profile,
            "closing_note": self.closing_note,
            **self.adjustments,
        }


def read_invoice_header(form, identity: InvoiceIdentity) -> tuple[InvoiceHeader | None, list[dict]]:
    """Allow unfinished text in previews, but never substitute an invalid selection."""
    tax = form.get("tax_treatment", "de_19")
    profile = form.get("profile", "en16931")
    currency = form.get("currency", "EUR").strip()
    note, valid_note = read_closing_note(form.get("closing_note", ""))

    selections = (
        ("tax_treatment", tax in TAX_TREATMENTS),
        ("profile", profile in PROFILES),
        ("doc_type", identity.valid_type),
    )
    selection_errors = [{"field": field, "index": 0, "key": "input_option_invalid"}
                        for field, valid in selections if not valid]

    # Uppercasing Unicode text can turn invalid currency codes into ASCII.
    errors = []
    currency_code = currency.upper() if re.fullmatch(r"[A-Za-z]{3}", currency) else None
    if currency_code is None:
        errors.append({"field": "currency", "index": 0, "key": "input_currency_invalid"})
    if not valid_note:
        errors.append({"field": "closing_note", "index": 0, "key": "input_closing_note_invalid"})

    adjustments, adjustment_errors = read_adjustments(form)
    dates, date_errors = read_invoice_dates(form, identity)
    errors.extend(adjustment_errors)
    errors.extend(date_errors)
    if selection_errors:
        return None, selection_errors + errors
    return InvoiceHeader(
        identity=identity, dates=dates, adjustments=adjustments, tax_treatment=tax,
        profile=profile, currency=currency_code, closing_note=note or None,
    ), errors


@dataclass(frozen=True)
class ValidatedInputs:
    items: list[dict]
    errors: list[dict]
    header: InvoiceHeader | None = None


def validate_invoice_inputs(form, *, items_only: bool = False, identity: InvoiceIdentity | None = None) -> ValidatedInputs:
    """Return usable items only after all checks on the original input have passed."""
    errors = []

    def error(field, key, index=0):
        errors.append({"field": field, "index": index, "key": key})

    def number(field, value, index=0, required=False):
        parsed = _parse_number(value)
        if (required and not str(value).strip()) or not parsed.nonnegative:
            error(field, "input_number_invalid", index)
        return parsed.value

    header = None
    if not items_only:
        header, header_errors = read_invoice_header(form, identity or read_invoice_identity(form))
        errors.extend(header_errors)

    if "_review_items" in form:
        error("_review_items", "item_review_hint")
    rows, column_errors = _read_rows(form, items_only=items_only)
    errors.extend(column_errors)
    for index, row in enumerate(rows):
        description = row.description
        if description and row.unit is not None and not row.unit.strip():
            error("unit", "input_required", index)
        quantity = number("quantity", row.quantity, index, required=bool(description))
        # A missing cell already has a column error. A cleared price needs its own error.
        price = number("unit_price", row.unit_price, index, required=bool(description) and row.unit_price is not None)
        discount = number("item_discount", row.item_discount, index)
        if _invalid_discount_mode(discount, row.item_discount_type):
            error("item_discount_type", "input_option_invalid", index)
        start, end = row.item_start, row.item_end
        errors.extend(period_errors("item", start, end, index))
        # A fresh empty row has quantity 1 and price/discount 0. Never discard a
        # line on which the user already entered an amount or other line details.
        if not description and ((row.quantity.strip() and quantity != 1) or price != 0
                                or discount != 0 or start or end or row.item_discount_reason.strip()):
            error("description", "input_description_required", index)
    if errors:
        return ValidatedInputs(items=[], errors=errors)
    items = [row.normalized(preview=False, items_only=items_only) for row in rows if row.description]
    return ValidatedInputs(items=items, errors=[], header=header)
