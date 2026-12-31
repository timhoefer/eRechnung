"""Shared, side-effect-free invoice rendering without application state."""
from __future__ import annotations

import json
import math
import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import cast

from jinja2 import Environment, FileSystemLoader, select_autoescape

from countries import COUNTRIES
from i18n import t as translate
from invoice_design import compact_header_layout, logo_dimensions, render_style, text_width
from invoice_identity import is_prepayment_related
from issuer_store import clean_account_identifier, valid_seller
from seller_legal import company_fields, legal_information
from zugferd import TAX_TREATMENTS, _dec, compute_totals, fmt_money, loc, payment_amounts


def css_string(value: str) -> str:
    """Escape dynamic text in a quoted CSS string inside a style element."""
    return re.sub(r"""[\\'"&<>\x00-\x1f\x7f]""", lambda m: f"\\{ord(m[0]):x} ", str(value))


def price_filter(value, lang="de"):
    amount = _dec(value)
    # Decimal.normalize() rounds to the active context. Trim only insignificant
    # zeroes from the exact representation so PDF and XML keep the same price.
    whole, _, fraction = (format(amount, ",f") if amount else "0").partition(".")
    text = whole + "." + fraction.rstrip("0").ljust(2, "0")
    return text if lang == "en" else text.translate(str.maketrans(",.", ".,"))


def money_filter(value, lang="de"):
    return fmt_money(value, lang)


def datefmt_filter(value):
    """ISO-Datum (YYYY-MM-DD) -> DD.MM.YYYY; unbekanntes Format unverändert."""
    if not value:
        return ""
    try:
        return datetime.strptime(str(value), "%Y-%m-%d").strftime("%d.%m.%Y")
    except (ValueError, TypeError):
        return str(value)


def qtyfmt_filter(value, lang="de"):
    """Menge ohne überflüssige Nachkommastellen, lokalisiertes Dezimaltrennzeichen."""
    d = Decimal(str(value))
    s = format(d, "f") if d else "0"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    if lang != "en" and "." in s:
        s = s.replace(".", ",")
    return s


def _norm_account(a: dict) -> dict:
    """Ein Konto-Dict auf einheitliche Form bringen: alle Felder gesetzt (leer, falls
    unbenutzt), 'kind' abgeleitet ("intl", wenn eine Kontonummer da ist, sonst "iban").
    So können Templates und XML jedes Konto gleich behandeln."""
    kind = a.get("kind") or ("intl" if (a.get("account_number") or "").strip() else "iban")
    return {
        "kind": kind,
        "account_name": a.get("account_name", ""),
        "bank_name": a.get("bank_name", ""),
        "iban": clean_account_identifier("iban", a.get("iban") or ""), "bic": a.get("bic", ""),
        "account_number": clean_account_identifier("account_number", a.get("account_number") or ""),
        "routing": a.get("routing", ""), "swift": a.get("swift", ""),
    }


def _acct_id(a: dict) -> str:
    """Account number or IBAN used by legacy documents."""
    return a["account_number"] if a["kind"] == "intl" else a["iban"]


def seller_accounts(seller: dict) -> list:
    """Alle Zahlungskonten: Hauptkonto (flache Felder) zuerst, danach die weiteren
    aus seller['accounts']. Konten ohne IBAN bzw. Kontonummer werden ausgelassen."""
    out = []
    primary = _norm_account({
        "kind": seller.get("bank_kind"),
        "account_name": seller.get("account_name", ""),
        "bank_name": seller.get("bank_name", ""),
        "iban": seller.get("iban", ""), "bic": seller.get("bic", ""),
        "account_number": seller.get("account_number", ""),
        "routing": seller.get("routing", ""), "swift": seller.get("swift", ""),
    })
    if _acct_id(primary).strip():
        out.append(primary)
    for a in (seller.get("accounts") or []):
        na = _norm_account(a)
        if _acct_id(na).strip():
            out.append(na)
    return out


def _norm_iban(s) -> str:
    return "".join(str(s or "").split()).upper()


class BankSelectionError(ValueError):
    """The selected payment account cannot be uniquely identified."""


class DuplicateBankAccount(BankSelectionError):
    """Multiple rows share the same versioned key, even after an explicit choice."""


UNRESOLVED_ACCOUNT_KEY = "bank:v1:unresolved"


def account_key(account: dict) -> str:
    """Versioned form key shared with EditorAccounts. Independent of list order."""
    intl = account["kind"] == "intl"
    fields = [account["kind"], _norm_iban(_acct_id(account)),
              _norm_iban(account["routing"]) if intl else "",
              _norm_iban(account["swift" if intl else "bic"]),
              (account["bank_name"] or "").strip(), (account["account_name"] or "").strip()]
    return "bank:v1:" + json.dumps(fields, ensure_ascii=False, separators=(",", ":"))


def _legacy_account(accounts: list, key: str) -> dict | None:
    """Distinguish a missing legacy reference from an ambiguous one."""
    # Historical invoices used the number alone. Never guess between banks.
    legacy = _norm_iban(key)
    matches = [a for a in accounts if _norm_iban(_acct_id(a)) == legacy]
    if len(matches) > 1:
        raise BankSelectionError
    if matches:
        return matches[0]
    # Legacy indices were canonical integers. Never treat a missing account
    # such as 00000001 as an instruction to select the second bank.
    if re.fullmatch(r"0|[1-9][0-9]{0,8}", key) and int(key) < len(accounts):
        return accounts[int(key)]
    return None


def select_account(seller: dict, key, *, strict=False) -> dict | None:
    """Resolve a saved key, including unambiguous legacy numbers and indices."""
    accounts = seller_accounts(seller)
    k = str(key if key is not None else "").strip()
    if not k:
        return accounts[0] if accounts else None
    if k.startswith("bank:v1:"):
        # A proprietary ID is printed verbatim. Two different spellings can
        # have the same normalized v1 key and must never select the first row.
        matches = [account for account in accounts if account_key(account) == k]
        if len(matches) > 1:
            raise DuplicateBankAccount
        if matches:
            return matches[0]
        raise BankSelectionError
    match = _legacy_account(accounts, k)
    if match is not None:
        return match
    if strict and not (k == "0" and not accounts):
        raise BankSelectionError
    return accounts[0] if accounts else None


def archived_account_key(draft: dict, current_seller: dict) -> str:
    """Resolve legacy indices and numbers only in the issuer snapshot they came from."""
    stored = draft.get("invoice", {}).get("bank_account")
    key = str(stored if stored is not None else "").strip()
    if key.startswith("bank:v1:"):
        return key

    original = draft.get("seller")
    if not isinstance(original, dict) or not valid_seller(original):
        # Standalone templates without a payment choice have no account to restore.
        return UNRESOLVED_ACCOUNT_KEY if key else ""
    try:
        account = select_account(original, key, strict=True)
    except BankSelectionError:
        return UNRESOLVED_ACCOUNT_KEY
    if account:
        return account_key(account)
    # Older versions also wrote index 0 when there was no bank at all.
    # Don't silently attach a newly added account to that choice.
    return UNRESOLVED_ACCOUNT_KEY if seller_accounts(current_seller) else ""


def submitted_account_key(submitted: str | None, seller: dict, original: dict | None) -> str:
    """Resolve the same payment choice for previews, exports and restored submissions."""
    key = (submitted or "").strip()
    if original is None or key.startswith("bank:v1:"):
        return key
    if not key and submitted is not None and not seller_accounts(seller):
        return ""  # Explicit "No bank account", distinct from an omitted selector.

    if not valid_seller(original.get("seller")):
        return UNRESOLVED_ACCOUNT_KEY
    previous = archived_account_key(original, seller)
    if not key or previous == UNRESOLVED_ACCOUNT_KEY:
        return previous

    # A legacy number or index can refer to different banks after a change of
    # routing code or list order. This applies to secondary accounts too.
    try:
        historical = _legacy_account(seller_accounts(original["seller"]), key)
        accounts = seller_accounts(seller)
        if historical is None:
            # A new account can be requested by its explicit number. An index
            # outside the original list cannot identify a later addition.
            if any(_norm_iban(_acct_id(a)) == _norm_iban(key) for a in accounts):
                return key  # select_account still checks uniqueness.
            return UNRESOLVED_ACCOUNT_KEY
        expected = account_key(historical)
        if not any(account_key(a) == expected for a in accounts):
            return expected  # Keep the missing key so the editor can request a replacement.
        current = _legacy_account(accounts, key)
    except BankSelectionError:
        return UNRESOLVED_ACCOUNT_KEY
    return expected if current and account_key(current) == expected else UNRESOLVED_ACCOUNT_KEY


def xrechnung_missing(seller: dict, buyer: dict) -> list:
    """Pflichtfelder, die XRechnung über EN16931 hinaus verlangt (BR-DE-*)."""
    missing = []
    if not seller.get("phone"):
        missing.append("xr_seller_phone")
    if not seller.get("email"):
        missing.append("xr_seller_email")
    if not buyer.get("email"):
        missing.append("xr_buyer_email")
    if not buyer.get("reference"):
        missing.append("xr_buyer_ref")
    return missing


UNITS = [
    ("HUR", {"de": "Stunde", "en": "Hour"}, {"de": "Stunden", "en": "Hours"}),
    ("DAY", {"de": "Tag", "en": "Day"}, {"de": "Tage", "en": "Days"}),
    ("WEE", {"de": "Woche", "en": "Week"}, {"de": "Wochen", "en": "Weeks"}),
    ("MON", {"de": "Monat", "en": "Month"}, {"de": "Monate", "en": "Months"}),
    ("ANN", {"de": "Jahr", "en": "Year"}, {"de": "Jahre", "en": "Years"}),
    ("C62", {"de": "Stück", "en": "Piece"}, {"de": "Stück", "en": "Pieces"}),
    ("LS", {"de": "Pauschal", "en": "Lump sum"}, {"de": "Pauschal", "en": "Lump sum"}),
]


COUNTRY_NAME = dict(COUNTRIES)


ADDRESS_STATE_COUNTRIES = {"US", "CA", "AU"}


def _clean(line: str) -> str:
    """Mehrfach-Leerzeichen reduzieren, Ränder und verwaiste Kommata entfernen."""
    line = re.sub(r"\s+", " ", line).strip()
    line = re.sub(r"\s+,", ",", line)
    return line.strip(" ,")


def format_buyer_address(buyer: dict, lang: str, seller_country: str = "DE") -> list[str]:
    """Adresszeilen des Kunden landesüblich anordnen (rein für die PDF-Optik).

    Das XML bleibt unberührt – dort sind alle Adressteile strukturiert.
    """
    lines: list[str] = []
    if buyer.get("address_line"):
        lines.append(buyer["address_line"].strip())

    country = (buyer.get("country") or "DE").upper()
    city = (buyer.get("city") or "").strip()
    postcode = (buyer.get("postcode") or "").strip()
    state = (buyer.get("state") or "").strip()

    if country in ADDRESS_STATE_COUNTRIES and state:
        if country == "US":
            locality = [f"{city}, {state} {postcode}"]
        else:  # CA, AU: "Stadt ST PLZ"
            locality = [f"{city} {state} {postcode}"]
    elif country == "GB":
        locality = [city, postcode]  # UK: Stadt und Postcode auf eigenen Zeilen
    else:
        locality = [f"{postcode} {city}"]  # DE/EU-Standard: "PLZ Stadt"

    for raw in locality:
        cleaned = _clean(raw)
        if cleaned:
            lines.append(cleaned)

    if country != seller_country.upper():
        lines.append(loc(COUNTRY_NAME.get(country, {"de": country, "en": country}), lang))

    return lines


def format_seller_country(seller: dict, buyer: dict, lang: str) -> str:
    """Absenderland in Rechnungssprache, wenn der Kunde im Ausland sitzt."""
    seller_country = (seller.get("country") or "DE").strip().upper() or "DE"
    buyer_country = (buyer.get("country") or "DE").strip().upper() or "DE"
    if seller_country == buyer_country:
        return ""
    return loc(COUNTRY_NAME.get(seller_country, {"de": seller_country, "en": seller_country}), lang)


def invoice_sequence(number: str) -> tuple[int, Decimal] | None:
    """Compare even oversized legacy counters without converting long strings to int."""
    match = re.fullmatch(r"(\d{4})-(\d+)", number or "")
    return (int(match[1]), Decimal(match[2])) if match else None


def suggest_invoice_number(seller: dict, used_numbers=()) -> str:
    year = date.today().year
    highest = 0
    # Leave room for the longer of the two localized sidecar filenames.
    limit = 10 ** (255 - len(f"Rechnung_{year}-.json")) - 1
    for number in [seller.get("last_invoice_number", ""), *used_numbers]:
        sequence = invoice_sequence(number)
        if sequence and sequence[0] == year:
            # Warn instead of generating an unusable filename or starting over.
            if sequence[1] >= limit:
                return ""
            highest = max(highest, int(sequence[1]))
    return f"{year}-{highest + 1:03d}"


def safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", text)


_TABLE_WIDTH_MM = 174  # A4 with 18 mm margins
_NUMERIC_PADDING_MM = 2
_STANDARD_ITEM_WIDTHS = (46, 22, 16, 16)
_LONG_IBAN_LENGTH = 25  # Layout threshold, excluding spaces.
_MAX_IBAN_WIDTH_MM = 63  # Fits 34 grouped characters at 7 pt in the bundled mono fonts.


def _item_column_widths(items, currency: str, lang: str, font: str) -> tuple[int, int, int, int]:
    """Reserve space for both formatted amounts while retaining the usual table layouts."""
    table_pt = _TABLE_WIDTH_MM * 72 / 25.4
    padding_pt = 2 * _NUMERIC_PADDING_MM * 72 / 25.4 + 2  # Allow for text shaping.

    def percent(value: str) -> int:
        width = text_width(f"{currency} {value}", font, 10)
        return math.ceil(100 * (width + padding_pt) / table_pt)

    price = total = 0
    for item in items:
        price = max(price, percent(price_filter(item["unit_price"], lang)))
        total = max(total, percent(money_filter(item["net"], lang)))
    if price <= _STANDARD_ITEM_WIDTHS[2] and total <= _STANDARD_ITEM_WIDTHS[3]:
        return _STANDARD_ITEM_WIDTHS
    # Keep at least 26% for descriptions and 18% for quantity. Prefer fitting
    # the line total on one line. Very long prices can wrap inside their cell.
    total = min(34, max(22, total))
    price = min(56 - total, max(22, price))
    return 82 - price - total, 18, price, total


def _quantity_bank_width_mm(column_widths: tuple[int, ...], heading: str, design: dict) -> float | None:
    """Measure from the right margin back to the start of the quantity heading."""
    if (design["footer_position"] != "page" or design["footer_version"] != "2"
            or design["page_footer_style"] != "columns" or column_widths != _STANDARD_ITEM_WIDTHS):
        # Widened amount columns would crowd the other two footer columns.
        return None
    heading_pt = text_width(heading, design["font"], 8, bold=design["table"] == "band")
    amounts_mm = _TABLE_WIDTH_MM * sum(column_widths[2:]) / 100
    return amounts_mm + _NUMERIC_PADDING_MM + heading_pt * 25.4 / 72


def _company_layout(seller: dict, language: str, design: dict, quantity_bank_mm: float | None,
                    long_iban_mm: float) -> dict:
    """Keep company details together and move oversized lists out of the running footer."""
    fields = company_fields(seller)
    if not fields:
        return {}
    after_signoff = design["footer_position"] == "flow"
    style = design["page_footer_style"]
    legacy = design["footer_version"] == "1"
    if (legacy or after_signoff or style in ("compact", "two_columns")) and "managing_directors" in fields:
        names = fields["managing_directors"].splitlines()
        fields["managing_directors"] = ", ".join(name.strip() for name in names if name.strip())

    def lines(text, width_mm, size=7):
        width = width_mm * 72 / 25.4
        return sum(max(1, math.ceil(text_width(line, design["font"], size) / width))
                   for line in text.splitlines())

    def inline(values):
        return legal_information(values, language, include_register_number=True, compact=after_signoff)

    # Running footers cannot break across pages. Keep the register entries in
    # place even when a very long list of names requires a separate continuation.
    continuation = ""
    inline_size = 10 if after_signoff else 7
    if lines(inline(fields), 174, inline_size) > 8:
        rest = {}
        for key in reversed(list(fields)):
            # Keep the original line breaks between people in the continuation.
            rest[key] = seller[key].strip()
            del fields[key]
            if lines(inline(fields), 174, inline_size) <= 8:
                break
        continuation = inline(rest)
    if after_signoff:
        return {"after_signoff": inline(fields), "continuation": continuation}
    if legacy:
        # Preserve the old columns, adding only explicitly entered company data.
        return {"inline": inline(fields), "continuation": continuation}
    if style == "compact":
        # The compact page footer groups the fields into full-width lines.
        return {"rows": fields, "continuation": continuation}
    if style == "four_columns":
        # Management and registration run alongside each other under headings.
        width = 38
        management_lines = register_lines = 0
        for key, value in fields.items():
            if key in ("managing_directors", "legal_extra"):
                management_lines += lines(value, width)
            else:
                register_lines += lines(value, width)
        height = max(management_lines, register_lines)
    else:
        # Management and registration share a column, wider in the two-column layout.
        width = 104 if style == "two_columns" else 51
        if quantity_bank_mm is not None:
            # The first two cells split the remaining width, each with a right gutter.
            width = min(width, (_TABLE_WIDTH_MM - quantity_bank_mm) / 2 - 4 * design["spacing_scale"])
        if (style == "two_columns" and design["page_footer_bank_align"] == "left"
                and design["page_footer_bank_labels"] == "on" and seller_accounts(seller)):
            # Labels take space from the issuer column. At the widest spacing
            # the date grid leaves 61 mm, the inset sender grid leaves 84 mm.
            date_grid = (design["header"] in ("center", "line") and design["details_align"] == "left"
                         and (design["details"] == "row" or
                              (design["details"] == "right" and design["details_position"] == "right")))
            # Reserve 26 mm for the label, its padding and both table gaps
            # when a grouped IBAN extends beyond the usual sender column.
            available = _TABLE_WIDTH_MM - 26 - 4 * design["spacing_scale"] - long_iban_mm
            width = 61 if date_grid else min(84, available)
        height = sum(lines(value, width) for value in fields.values())
    if height > 10:
        return {"inline": inline(fields), "continuation": continuation}
    return {"rows": fields, "continuation": continuation}


def _supply_detail(inv, items, ti, labelled: bool) -> tuple[str, str] | None:
    """Keep the same supply-date precedence in both date layouts."""
    start, end = inv.get("service_start"), inv.get("service_end")
    if start and end:
        if labelled and start == end:
            return ti["pdf_service_date"], datefmt_filter(start)
        return ti["pdf_service_period"], f"{datefmt_filter(start)} – {datefmt_filter(end)}"
    if inv.get("doc_type") == "386":
        return "", ti["pdf_prepayment_note"]
    if is_prepayment_related(inv) or any(item.get("item_start") and item.get("item_end") for item in items):
        return None
    if labelled:
        return ti["pdf_service_date"], ti["pdf_same_date"]
    return "", ti["pdf_service_eq_issue"]


def _account_widths_mm(bank: dict | None, font: str) -> tuple[float, float]:
    """Return the shared minimum and the long IBAN's footer-only minimum."""
    if not bank:
        return 0, 0
    identifier = _acct_id(bank).strip()
    printed_mm = text_width(identifier, font, 7) * 25.4 / 72 + .2
    if bank["kind"] == "intl" or len(_norm_iban(identifier)) < _LONG_IBAN_LENGTH:
        return printed_mm, 0
    # Keep the header at the width of a German IBAN with the same grouping.
    # Only the footer may grow. Bound malformed input to protect the left column.
    reference = "DE00 0000 0000 0000 0000 00"
    if len(identifier.split()) == 1:
        reference = reference.replace(" ", "")
    return text_width(reference, font, 7) * 25.4 / 72 + .2, min(_MAX_IBAN_WIDTH_MM, printed_mm)


def _value_column_mm(rows, design, seller, sender_values, logo_size, account_mm: float) -> float:
    """Measure the common value column once for HTML and PDF, excluding labels."""
    font = design["font"]
    width = max(text_width(value, font, 10) for _, value in rows)
    if design["header"] in ("right", "split") and design["sender_align"] == "left":
        width = max(width, text_width(seller.get("name") or "", font, 10, bold=True))
        for value in sender_values:
            width = max(width, text_width(value, font, 8))
    # 33 mm covers a compact German IBAN. Keep the axis stable across footer choices.
    width_mm = max(33, account_mm, width * 25.4 / 72 + .2)
    if design["header"] == "right" and design["logo_align"] == "right" and seller.get("logo"):
        width_mm = max(width_mm, logo_size[0] if logo_size else 61)
    return width_mm


def render_invoice_preview(seller, buyer, inv, items, mode="", *, bank_pending=False):
    """Rechnungs-HTML für Live-Vorschau und neue Exporte rendern.
    Rückgabe: (html, (line_total, discount, tax_basis, tax_total, grand_total, treatment))."""
    # Display missing legacy address fields as empty in both header and footer.
    seller = dict(seller, address_line=seller.get("address_line") or "",
                  postcode=seller.get("postcode") or "", city=seller.get("city") or "")
    inv_lang = inv.get("language") or "de"
    tt = inv.get("tax_treatment", "de_19")
    if tt not in TAX_TREATMENTS:
        tt = "de_19"
    treatment = TAX_TREATMENTS[tt]
    computed, line_total, discount, tax_basis, tax_total, grand_total = compute_totals(
        items, cast(Decimal, treatment["rate"]), _dec(inv.get("discount") or "0"),
        inv.get("discount_type") or "abs",
    )
    # Anzahlung (BT-113): vom Brutto abziehen -> Zahlbetrag (BT-115).
    prepaid, due_amount = payment_amounts(grand_total, inv.get("prepaid"))
    unit_labels = {code: loc(sg, inv_lang) for code, sg, pl in UNITS}
    unit_labels_pl = {code: loc(pl, inv_lang) for code, sg, pl in UNITS}
    body_class = "designer" if mode == "designer" else ("mini" if mode == "mini" else ("page" if mode else ""))
    bank = None if bank_pending else select_account(seller, inv.get("bank_account"))
    design = render_style(inv.get("design"))
    account_mm, long_iban_mm = _account_widths_mm(bank, design["font"])
    ti = translate(inv_lang)
    # Keep the placeholder out of the invoice data used for XML.
    if inv.get("currency", "EUR") is None:
        inv = dict(inv, currency="?")
    column_widths = _item_column_widths(computed, inv.get("currency", "EUR"), inv_lang, design["font"])
    quantity_bank_mm = _quantity_bank_width_mm(column_widths, ti["pdf_qty"], design) if bank else None
    seller_country = format_seller_country(seller, buyer, inv_lang)
    address = [str(value) for value in (seller.get("subtitle"), seller.get("address_line"),
               " ".join(str(seller.get(k) or "") for k in ("postcode", "city")).strip(), seller_country) if value]
    contacts = []
    for key, label in (("phone", ti["phone"]), ("email", ti["email"]), ("web", ti["web"].split(" ")[0])):
        if seller.get(key):
            contacts.append((label, str(seller[key])))
    if design["footer_position"] != "page":
        if seller.get("vat_id"):
            contacts.append((ti["vat_id"], str(seller["vat_id"])))
        if seller.get("tax_number") and seller.get("show_tax_number", True):
            contacts.append((ti["tax_number"], str(seller["tax_number"])))
    compact_facts = address + [f"{label}: {value}" for label, value in contacts]
    compact_header = compact_header_layout(
        str(seller.get("name") or ""), compact_facts, design["font"], gap_mm=3 * design["spacing_scale"],
    ) if design["header"] == "line" else {}
    logo_size = logo_dimensions(seller.get("logo") or "", design)
    title_key = {"381": "pdf_cancel", "384": "pdf_correction", "386": "pdf_prepayment"}.get(
        inv.get("doc_type"), "pdf_invoice",
    )
    number_label = f"{ti[title_key]} {ti['pdf_no']}"
    date_rows = [(ti["pdf_date"], datefmt_filter(inv.get("issue_date")))]
    if inv.get("due_date"):
        date_rows.append((ti["pdf_due"], datefmt_filter(inv["due_date"])))
    labelled_dates = (design["date_labels"] == "on" and design["details"] in ("row", "right")
                      and design["details_align"] == "left")
    block_label_mm = None
    value_column_mm = None
    if design["date_labels"] == "on":
        # Keep the same sender axis when switching the arrangement of the
        # invoice details. A standalone invoice number needs its full width.
        supply = _supply_detail(inv, computed, ti, labelled=True)
        labelled_rows = [*date_rows, supply] if supply else date_rows
        value_column_mm = _value_column_mm(
            labelled_rows, design, seller, address + [value for _, value in contacts], logo_size,
            account_mm=account_mm,
        )
        if labelled_dates:
            date_rows = labelled_rows
            if design["details"] == "right":
                # The movable block must contain the full title even at the left page margin.
                title_width = text_width(number_label, design["font"], 14, bold=True)
                date_width = max(text_width(label, design["font"], 8) for label, _ in date_rows)
                block_label_mm = max(title_width, date_width) * 25.4 / 72 + .2
    html = _templates.get_template("invoice_pdf.html").render(
        ti=ti,
        design=design,
        logo_dimensions=logo_size,
        number_label=number_label,
        date_rows=date_rows,
        labelled_dates=labelled_dates,
        block_label_mm=block_label_mm,
        value_column_mm=value_column_mm,
        supply_detail=None if labelled_dates else _supply_detail(inv, computed, ti, labelled=False),
        compact_facts=compact_facts,
        compact_header=compact_header,
        column_widths=column_widths,
        numeric_padding_mm=_NUMERIC_PADDING_MM,
        quantity_bank_mm=quantity_bank_mm,
        long_iban_mm=long_iban_mm,
        body_class=body_class,
        seller=seller,
        seller_country=seller_country,
        company=_company_layout(seller, inv_lang, design, quantity_bank_mm, long_iban_mm),
        bank=bank,
        bank_pending=bank_pending,
        buyer=buyer,
        buyer_address_lines=format_buyer_address(buyer, inv_lang, seller.get("country") or "DE"),
        inv=inv,
        items=computed,
        unit_labels=unit_labels,
        unit_labels_pl=unit_labels_pl,
        treatment=treatment,
        treatment_note=loc(treatment["note"], inv_lang),
        treatment_label=loc(treatment["label"], inv_lang),
        line_total=line_total,
        discount=discount,
        tax_basis=tax_basis,
        tax_total=tax_total,
        grand_total=grand_total,
        prepaid=prepaid,
        due_amount=due_amount,
        D=Decimal,
    )
    return html, (line_total, discount, tax_basis, tax_total, grand_total, treatment)

_templates = Environment(
    loader=FileSystemLoader(str(Path(__file__).resolve().parent / "templates")),
    autoescape=select_autoescape(["html"]),
)
_templates.filters.update(css_string=css_string, price=price_filter, money=money_filter, datefmt=datefmt_filter, qtyfmt=qtyfmt_filter)
