"""ZUGFeRD-Erzeugung: EN-16931-XML bauen und als Factur-X/ZUGFeRD ins PDF einbetten."""
from __future__ import annotations

import atexit
import threading
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Any, cast

from i18n import t as translate
from invoice_identity import is_prepayment_related
from issuer_store import clean_account_identifier
from seller_legal import legal_information

TWO = Decimal("0.01")

# BT-24 identifiers written by this app and expected when checking its documents.
PROFILE_GUIDELINES = {
    "en16931": "urn:cen.eu:en16931:2017",
    "xrechnung": "urn:cen.eu:en16931:2017#compliant#urn:xeinkauf.de:kosit:xrechnung_3.0",
}


def q(value) -> Decimal:
    """Auf 2 Nachkommastellen kaufmännisch runden."""
    return Decimal(str(value)).quantize(TWO, rounding=ROUND_HALF_UP)


def _rounded_product(a: Decimal, b: Decimal, *, percent=False) -> Decimal:
    """Keep all input digits until cent rounding, like InvoiceCalc's integer math."""
    with localcontext() as context:
        context.prec = max(context.prec, len(a.as_tuple().digits) + len(b.as_tuple().digits))
        value = a * b
        if percent:
            value /= 100
    return q(value)


def fmt_money(value, lang: str = "de") -> str:
    """Zahl mit Tausender-/Dezimaltrennung je Sprache: de=1.234,56 · en=1,234.56."""
    s = f"{q(value):,.2f}"  # englischer Stil: 1,234.56
    if lang != "en":
        s = s.translate(str.maketrans(",.", ".,"))
    return s


# Steuerliche Behandlungen. category = EN-16931 VAT-Kategoriecode.
# label/note/reason sind je Sprache (de/en) hinterlegt:
#   note   = Pflichthinweis auf der Rechnung (Freitext)
#   reason = ExemptionReason im XML (BT-120) bei steuerfrei/nicht steuerbar
TAX_TREATMENTS = {
    "de_19": {
        "category": "S",
        "rate": Decimal("19"),
        "label": {"de": "Inland 19 % USt", "en": "Domestic 19% VAT"},
        "note": {"de": None, "en": None},
        "reason": {"de": None, "en": None},
        "explain": {
            "de": "Kunde in Deutschland → steuerbare Inlandsleistung mit 19 % USt.",
            "en": "Customer in Germany → domestic supply with 19% VAT.",
        },
    },
    "de_7": {
        "category": "S",
        "rate": Decimal("7"),
        "label": {"de": "Inland 7 % USt (ermäßigt)", "en": "Domestic 7% VAT (reduced)"},
        "note": {"de": None, "en": None},
        "reason": {"de": None, "en": None},
        "explain": {
            "de": "Ermäßigter Inlandssatz (7 %) – nur für bestimmte Leistungen; manuell zu wählen.",
            "en": "Reduced domestic rate (7%) – only for certain supplies; choose manually.",
        },
    },
    "non_eu": {
        # Kategorie AE (Reverse Charge) für Drittland-B2B (z. B. UK): der
        # Leistungsempfänger schuldet die Steuer. Setzt – wie EU-Reverse-Charge –
        # die USt-IdNr des Kunden voraus (BR-AE-02). NICHT O (verbietet USt-IdNr
        # + Steuersatz, BR-O-02/05) und nicht G (Ausfuhr-Semantik passt für eine
        # Dienstleistung schlechter).
        "category": "AE",
        "rate": Decimal("0"),
        "label": {
            "de": "Reverse Charge – Drittland (z. B. UK)",
            "en": "Reverse charge – third country (e.g. UK)",
        },
        "note": {
            "de": (
                "Nicht im Inland steuerbare sonstige Leistung (§ 3a Abs. 2 UStG). "
                "Die Steuer schuldet der Leistungsempfänger im Wege des "
                "Reverse-Charge-Verfahrens nach den Vorschriften seines Landes."
            ),
            "en": (
                "Not subject to German VAT — place of supply is where the customer "
                "belongs (Sec. 3a(2) German VAT Act). VAT to be accounted for by the "
                "recipient under the reverse-charge rules of the recipient's country."
            ),
        },
        "reason": {
            "de": "Nicht steuerbare sonstige Leistung (§ 3a Abs. 2 UStG)",
            "en": "Non-taxable other service (Section 3a (2) UStG)",
        },
        "explain": {
            "de": (
                "Kunde im Drittland (z. B. UK), B2B → nicht im Inland steuerbar "
                "(§ 3a Abs. 2 UStG); Reverse Charge nach dem Recht des Kundenlandes. "
                "Voraussetzung: Kunde ist Unternehmer (Nachweis aufbewahren, z. B. UK: "
                "Certificate of Residence) und dessen USt-IdNr liegt vor."
            ),
            "en": (
                "Customer in a third country (e.g. UK), B2B → not subject to German VAT "
                "(Sec. 3a(2) UStG); reverse charge under the customer's rules. "
                "Requires: customer is a business (keep proof, e.g. UK Certificate of "
                "Residence) and their VAT ID is available."
            ),
        },
    },
    "non_eu_g": {
        # Fallback für Drittland-Kunden OHNE USt-IdNr: Kategorie G (steuerfreie
        # Ausfuhr, "VAT not charged") verlangt nur die USt-IdNr des Verkäufers
        # (BR-G-02), nicht die des Kunden – anders als AE. Reverse Charge gilt
        # weiterhin; der Nachweis der Unternehmereigenschaft (z. B. UK: Certificate
        # of Residence) wird separat aufbewahrt, nicht in der Rechnung.
        "category": "G",
        "rate": Decimal("0"),
        "label": {
            "de": "Nicht steuerbar – Drittland (ohne USt-IdNr)",
            "en": "Not taxable – third country (no VAT ID)",
        },
        "note": {
            "de": (
                "Nicht im Inland steuerbare sonstige Leistung (§ 3a Abs. 2 UStG). "
                "Die Steuer schuldet der Leistungsempfänger nach den Vorschriften "
                "seines Landes."
            ),
            "en": (
                "Not subject to German VAT — place of supply is where the customer "
                "belongs (Sec. 3a(2) German VAT Act). VAT to be accounted for by the "
                "recipient under the rules of the recipient's country."
            ),
        },
        "reason": {
            "de": "Nicht steuerbare sonstige Leistung (§ 3a Abs. 2 UStG)",
            "en": "Non-taxable other service (Section 3a (2) UStG)",
        },
        "explain": {
            "de": (
                "Drittland-Kunde ohne USt-IdNr → als nicht steuerbare Leistung "
                "behandelt; es genügt deine eigene USt-IdNr (keine Kunden-USt-IdNr nötig)."
            ),
            "en": (
                "Third-country customer without VAT ID → treated as a non-taxable "
                "supply; only your own VAT ID is required (no customer VAT ID needed)."
            ),
        },
    },
    "eu_reverse": {
        "category": "AE",
        "rate": Decimal("0"),
        "label": {"de": "Reverse Charge – EU B2B", "en": "Reverse charge – EU B2B"},
        "note": {
            "de": (
                "Steuerschuldnerschaft des Leistungsempfängers / Reverse Charge "
                "(Art. 196 MwStSystRL, § 13b UStG)."
            ),
            "en": (
                "Reverse charge – the recipient is liable for VAT "
                "(Art. 196 EU VAT Directive, Section 13b UStG)."
            ),
        },
        "reason": {"de": "Reverse charge", "en": "Reverse charge"},
        "explain": {
            "de": (
                "Kunde im EU-Ausland, B2B → Reverse Charge: der Kunde schuldet die USt "
                "in seinem Land (Art. 196 MwStSystRL, § 13b UStG). Voraussetzung: "
                "gültige USt-IdNr des Kunden."
            ),
            "en": (
                "Customer in another EU country, B2B → reverse charge: the customer owes "
                "VAT in their country (Art. 196 EU VAT Directive, Sec. 13b UStG). "
                "Requires the customer's valid VAT ID."
            ),
        },
    },
    "kleinunternehmer": {
        "category": "E",
        "rate": Decimal("0"),
        "label": {
            "de": "Kleinunternehmer (§ 19 UStG)",
            "en": "Small business (Section 19 UStG)",
        },
        "note": {
            "de": (
                "Gemäß § 19 UStG wird keine Umsatzsteuer berechnet "
                "(Kleinunternehmerregelung)."
            ),
            "en": (
                "In accordance with Section 19 German VAT Act (UStG), no VAT is "
                "charged (small business scheme)."
            ),
        },
        "reason": {
            "de": "Steuerbefreiung gemäß § 19 UStG",
            "en": "VAT exemption pursuant to Section 19 UStG",
        },
        "explain": {
            "de": (
                "Du als Kleinunternehmer (§ 19 UStG) → es wird keine USt ausgewiesen, "
                "unabhängig vom Kundenland."
            ),
            "en": (
                "You as a small business (Sec. 19 UStG) → no VAT is charged, regardless "
                "of the customer's country."
            ),
        },
    },
}


def loc(value, lang: str):
    """Lokalisierten Wert holen (dict je Sprache) mit Fallback auf Deutsch."""
    if isinstance(value, dict):
        return value.get(lang) or value.get("de")
    return value


def _parse_date(value) -> date:
    if isinstance(value, date):
        return value
    return datetime.strptime(value, "%Y-%m-%d").date()


def _dec(value, default="0") -> Decimal:
    """Robuste Decimal-Konvertierung: ungültige/leere/NaN/Inf-Eingaben -> default.
    Verhindert, dass nicht-numerische Formulareingaben eine Exception auslösen."""
    try:
        d = Decimal(str(value).strip())
    except (ArithmeticError, ValueError, TypeError):
        return Decimal(default)
    return d if d.is_finite() else Decimal(default)


def compute_totals(items, rate: Decimal, discount=Decimal("0"), discount_type="abs"):
    """Zeilensummen, Zwischensumme, Rabatt, Steuerbasis, Steuer und Brutto berechnen.

    Rückgabe: (computed, line_total, discount, tax_basis, tax_total, grand_total)
      line_total  – Summe der Positionen (BT-106)
      discount    – Gesamt-Nachlass (BT-107) als Betrag, auf [0, line_total] begrenzt
      tax_basis   – Steuerbasis = line_total − discount (BT-109)
    discount_type: "abs" (fester Betrag) oder "pct" (Prozent der Positionssumme).
    """
    line_total = Decimal("0")
    computed = []
    for it in items:
        qty = max(Decimal("0"), _dec(it["quantity"]))
        unit_price = max(Decimal("0"), _dec(it["unit_price"]))
        gross = _rounded_product(qty, unit_price)
        # Positions-Rabatt (BG-27): Prozent oder fester Betrag, auf [0, gross] begrenzt.
        d_type = it.get("item_discount_type") or "pct"
        d_val = _dec(it.get("item_discount") or "0")
        if d_val < Decimal("0"):
            d_val = Decimal("0")
        if d_type == "abs":
            line_disc = q(d_val)
            if line_disc > gross:
                line_disc = gross
        else:  # pct
            if d_val > Decimal("100"):
                d_val = Decimal("100")
            line_disc = _rounded_product(gross, d_val, percent=True)
        net = q(gross - line_disc)
        line_total += net
        computed.append({
            **it, "qty": qty, "gross": gross,
            # Keep an unresolved preview price distinct from a free item.
            "unit_price": unit_price if it["unit_price"] is not None else None,
            "line_disc": line_disc, "disc_type": d_type, "disc_val": d_val,
            "net": net,
        })
    line_total = q(line_total)
    # Gesamt-Nachlass (BT-107): Prozent der Positionssumme oder fester Betrag.
    dval = _dec(discount)
    if dval < Decimal("0"):
        dval = Decimal("0")
    if discount_type == "pct":
        if dval > Decimal("100"):
            dval = Decimal("100")
        discount = _rounded_product(line_total, dval, percent=True)
    else:
        discount = q(dval)
        if discount > line_total:
            discount = line_total
    tax_basis = q(line_total - discount)
    tax_total = _rounded_product(tax_basis, Decimal(rate), percent=True)
    grand_total = q(tax_basis + tax_total)
    return computed, line_total, discount, tax_basis, tax_total, grand_total


def payment_amounts(grand_total: Decimal, prepaid_value) -> tuple[Decimal, Decimal]:
    """BT-113 prepayment and BT-115 amount due, shared by PDF and XML."""
    prepaid = min(grand_total, max(Decimal("0"), q(_dec(prepaid_value or "0"))))
    return prepaid, q(grand_total - prepaid)


def _xml_decimal(value: Decimal) -> str:
    """CII decimal fields require fixed-point notation, even for tiny values."""
    # Avoid expanding a zero with an arbitrarily large fractional exponent.
    return format(value, "f") if value else "0"


def build_xml(data) -> bytes:
    """EN-16931-konformes CII-XML aus dem Rechnungs-Dict erzeugen."""
    from drafthorse.models.accounting import (
        ApplicableTradeTax,
        CategoryTradeTax,
        TradeAllowanceCharge,
    )
    from drafthorse.models.document import Document
    from drafthorse.models.note import IncludedNote
    from drafthorse.models.party import TaxRegistration
    from drafthorse.models.payment import PaymentMeans, PaymentTerms
    from drafthorse.models.tradelines import LineItem

    seller = data["seller"]
    buyer = data["buyer"]
    inv = data["invoice"]
    treatment = TAX_TREATMENTS[inv["tax_treatment"]]
    rate = cast(Decimal, treatment["rate"])
    lang = inv.get("language", "de")
    note_text = loc(treatment["note"], lang)
    reason_text = loc(treatment["reason"], lang)

    discount_in = _dec(inv.get("discount") or "0")
    computed, line_total, discount, tax_basis, tax_total, grand_total = compute_totals(
        data["items"], rate, discount_in, inv.get("discount_type") or "abs"
    )
    currency = inv.get("currency", "EUR")
    profile = inv.get("profile", "en16931")

    doc = Document()
    doc.context.guideline_parameter.id = PROFILE_GUIDELINES[profile]
    if profile == "xrechnung":
        # XRechnung 3.0 CIUS: Geschäftsprozess (BT-23)
        doc.context.business_parameter.id = (
            "urn:fdc:peppol.eu:2017:poacc:billing:01:1.0"
        )
    doc.header.id = inv["number"]
    # BT-3 Belegart: 380 Rechnung, 381 Gutschrift/Storno, 384 Korrekturrechnung
    doc.header.type_code = inv.get("doc_type") or "380"
    doc.header.issue_date_time = _parse_date(inv["issue_date"])

    # BT-25/BT-26 Bezug auf vorausgegangene Rechnung (bei Storno/Korrektur Pflicht).
    ref_number = inv.get("ref_number")
    if ref_number:
        ird = doc.trade.settlement.invoice_referenced_document
        ird.issuer_assigned_id = ref_number  # BT-25
        if inv.get("ref_date"):
            ird.issue_date_time = _parse_date(inv["ref_date"])  # BT-26

    # Pflichthinweis (Steuerbefreiung / Reverse Charge) + optionaler Freitext
    if note_text:
        n = IncludedNote()
        n.content = note_text
        doc.header.notes.add(n)
    for key in ("note", "closing_note"):
        if inv.get(key):
            n2 = IncludedNote()
            n2.content = inv[key]
            doc.header.notes.add(n2)

    # Verkäufer (du)
    s = doc.trade.agreement.seller
    s.name = seller.get("name", "")
    if register_number := (seller.get("register_number") or "").strip():
        s.legal_organization.id = register_number  # BT-30
    if legal_details := legal_information(seller, lang):
        s.description = legal_details  # BT-33
    s.address.line_one = seller.get("address_line", "")
    s.address.postcode = seller.get("postcode", "")
    s.address.city_name = seller.get("city", "")
    s.address.country_id = seller.get("country", "DE")
    if seller.get("vat_id"):
        tr = TaxRegistration()
        tr.id = ("VA", seller["vat_id"])  # USt-IdNr.
        s.tax_registrations.add(tr)
    # Steuernummer (FC) nur, wenn vorhanden und in den Stammdaten aktiviert.
    # Rechtlich genügt USt-IdNr ODER Steuernummer (§ 14 Abs. 4 Nr. 2 UStG).
    if seller.get("tax_number") and seller.get("show_tax_number", True):
        tr2 = TaxRegistration()
        tr2.id = ("FC", seller["tax_number"])  # Steuernummer
        s.tax_registrations.add(tr2)
    if seller.get("email"):
        s.electronic_address.uri_ID = ("EM", seller["email"])
    if profile == "xrechnung":
        # BG-6 Verkäufer-Kontakt: Name + Telefon + E-Mail (BR-DE-2/5/6/7)
        s.contact.person_name = seller.get("contact_name") or seller.get("name", "")
        if seller.get("phone"):
            s.contact.telephone.number = seller["phone"]
        if seller.get("email"):
            s.contact.email.address = seller["email"]

    # Käufer (Kunde)
    b = doc.trade.agreement.buyer
    b.name = buyer["name"]
    if buyer.get("contact"):
        b.contact.person_name = buyer["contact"]  # z.Hd. / c/o (BT-56)
    b.address.line_one = buyer.get("address_line", "")
    b.address.postcode = buyer.get("postcode", "")
    b.address.city_name = buyer.get("city", "")
    if buyer.get("state"):
        b.address.country_subdivision = buyer["state"]  # BT-54 Region/Bundesland
    b.address.country_id = buyer.get("country", "DE")
    if buyer.get("vat_id"):
        btr = TaxRegistration()
        btr.id = ("VA", buyer["vat_id"])  # USt-IdNr. des Kunden (BT-48)
        b.tax_registrations.add(btr)
    if buyer.get("email"):
        b.electronic_address.uri_ID = ("EM", buyer["email"])
    # BT-10 Buyer reference: Pflicht-Geschäftsregel; Kundenreferenz oder Platzhalter
    doc.trade.agreement.buyer_reference = buyer.get("reference") or "N/A"
    # BT-13 identifies the buyer's purchase order, separately from routing (BT-10).
    if inv.get("order_reference"):
        doc.trade.agreement.buyer_order.issuer_assigned_id = inv["order_reference"]

    # BT-73/BT-74 Abrechnungs-/Leistungszeitraum (optional): nur wenn beide Daten gesetzt.
    svc_start = inv.get("service_start")
    svc_end = inv.get("service_end")
    if svc_start and svc_end:
        doc.trade.settlement.period.start = _parse_date(svc_start)
        doc.trade.settlement.period.end = _parse_date(svc_end)

    # BT-72 Liefer-/Leistungsdatum. Normalfall: Zeitraum-Ende, sonst spätestes
    # Positions-Ende, sonst Rechnungsdatum. Bei Vorausrechnungen und ihren
    # Folgebelegen entfällt BT-72 ohne ausdrücklich angegebenes Datum.
    line_ends = [it["item_end"] for it in computed if it.get("item_end")]
    delivery_date = svc_end or inv.get("service_date") or (max(line_ends) if line_ends else None)
    if not delivery_date and not is_prepayment_related(inv):
        delivery_date = inv["issue_date"]
    if delivery_date:
        doc.trade.delivery.event.occurrence = _parse_date(delivery_date)

    # Rechnungspositionen
    for idx, it in enumerate(computed, start=1):
        li = LineItem()
        li.document.line_id = str(idx)
        li.product.name = it["description"]
        li.agreement.net.amount = _xml_decimal(it["unit_price"])
        li.delivery.billed_quantity = (_xml_decimal(it["qty"]), it.get("unit", "C62"))
        li.settlement.trade_tax.type_code = "VAT"
        li.settlement.trade_tax.category_code = treatment["category"]
        li.settlement.trade_tax.rate_applicable_percent = rate
        # BT-134/BT-135 Positions-Leistungszeitraum (optional): nur wenn beide Daten gesetzt.
        if it.get("item_start") and it.get("item_end"):
            li.settlement.period.start = _parse_date(it["item_start"])
            li.settlement.period.end = _parse_date(it["item_end"])
        # BG-27 Positions-Nachlass (Rabatt): mindert das Positions-Netto (BT-131).
        if it.get("line_disc", 0) > 0:
            lac = TradeAllowanceCharge()
            lac.indicator = False  # Abschlag
            lac.actual_amount = it["line_disc"]  # BT-136
            if it.get("disc_type") == "pct" and it.get("disc_val"):
                lac.calculation_percent = _xml_decimal(it["disc_val"])  # BT-138
                lac.basis_amount = it["gross"]  # BT-137
            lac.reason = it.get("item_discount_reason") or (  # BT-139
                "Rabatt" if lang != "en" else "Discount"
            )
            li.settlement.allowance_charge.add(lac)
        li.settlement.monetary_summation.total_amount = it["net"]
        doc.trade.items.add(li)

    # BG-20 Beleg-Nachlass (Rabatt). Mindert die Steuerbasis der Kategorie.
    if discount > 0:
        ac = TradeAllowanceCharge()
        ac.indicator = False  # False = Abschlag/Allowance (kein Zuschlag)
        ac.actual_amount = discount  # BT-92
        # BR-33: ein Beleg-Nachlass braucht einen Grund -> Default, falls leer.
        ac.reason = inv.get("discount_reason") or (
            "Rabatt" if lang != "en" else "Discount"
        )
        cat = CategoryTradeTax()  # BT-95/96: gleiche Kategorie/Satz wie die Positionen
        cat.type_code = "VAT"
        cat.category_code = treatment["category"]
        cat.rate_applicable_percent = rate
        ac.trade_tax.add(cat)
        doc.trade.settlement.allowance_charge.add(ac)

    # Steueraufstellung (eine Gruppe je Behandlung)
    tax = ApplicableTradeTax()
    tax.calculated_amount = tax_total
    tax.basis_amount = tax_basis
    tax.type_code = "VAT"
    tax.category_code = treatment["category"]
    tax.rate_applicable_percent = rate
    if reason_text:
        tax.exemption_reason = reason_text
    doc.trade.settlement.trade_tax.add(tax)

    doc.trade.settlement.currency_code = currency

    # Zahlungsweg – gewähltes Konto (data["bank"]), sonst Hauptkonto (flache Felder).
    acct = data.get("bank") or {
        "kind": seller.get("bank_kind")
        or ("intl" if (seller.get("account_number") or "").strip() else "iban"),
        "iban": seller.get("iban", ""), "bic": seller.get("bic", ""),
        "account_name": seller.get("account_name", ""),
        "account_number": seller.get("account_number", ""),
        "swift": seller.get("swift", ""),
    }
    kind = acct.get("kind") or ("intl" if acct.get("account_number") else "iban")
    field = "account_number" if kind == "intl" else "iban"
    identifier = clean_account_identifier(field, acct.get(field) or "")
    if kind == "intl":
        # International (kein SEPA): Kontonummer als ProprietaryID, SWIFT als BIC.
        # Routing/ABA hat in EN16931 kein eigenes Feld -> nur im PDF-Zahlblock.
        if identifier:
            pm = PaymentMeans()
            pm.type_code = "30"  # Credit transfer (non-SEPA / international)
            pm.payee_account.proprietary_id = identifier
            if acct.get("account_name"):
                pm.payee_account.account_name = acct["account_name"]
            if acct.get("swift"):
                pm.payee_institution.bic = acct["swift"]
            doc.trade.settlement.payment_means.add(pm)
    elif identifier:
        pm = PaymentMeans()
        pm.type_code = "58"  # SEPA credit transfer
        pm.payee_account.iban = identifier
        if acct.get("account_name"):
            pm.payee_account.account_name = acct["account_name"]
        if acct.get("bic"):
            pm.payee_institution.bic = acct["bic"]
        doc.trade.settlement.payment_means.add(pm)

    # Zahlungsbedingungen / Fälligkeit
    pt = PaymentTerms()
    if inv.get("due_date"):
        pt.due = _parse_date(inv["due_date"])
    if inv.get("payment_terms"):
        pt.description = inv["payment_terms"]
    doc.trade.settlement.terms.add(pt)

    # Gesamtsummen
    ms = doc.trade.settlement.monetary_summation
    ms.line_total = line_total
    ms.charge_total = Decimal("0.00")
    ms.allowance_total = discount  # BT-107: Summe der Abschläge
    ms.tax_basis_total = tax_basis  # BT-109: line_total − discount (ohne currencyID)
    ms.tax_total = (tax_total, currency)  # BT-110: currencyID Pflicht
    ms.grand_total = grand_total
    # Anzahlung (BT-113): bereits berechnete/erhaltene Vorauszahlung; mindert den
    # Zahlbetrag (BT-115 = Brutto − Anzahlung). Schlussrechnung über Anzahlungen.
    prepaid, due_amount = payment_amounts(grand_total, inv.get("prepaid"))
    if prepaid > 0:
        ms.prepaid_total = prepaid
        if reference := inv.get("prepaid_ref"):
            # Preserve the free-text reference without treating it as the
            # document being corrected or changing the payment reference.
            label = translate(lang)["prepaid_ref"]
            payment_note = IncludedNote()
            payment_note.content = f"{label}: {reference}"
            doc.header.notes.add(payment_note)
    ms.due_amount = due_amount

    return doc.serialize(schema="FACTUR-X_EN16931")


def _pdf_url_fetcher():
    """Only embedded logo data and bundled invoice fonts may reach the renderer.

    This policy also applies recursively to SVG images, CSS imports and fonts.
    Block external URLs before opening them, rather than relying on timeouts or
    on browser restrictions (WeasyPrint does not run inside the browser).
    """
    from pathlib import Path
    from urllib.parse import urlsplit
    from urllib.request import url2pathname

    from weasyprint.urls import URLFetcher

    from invoice_design import FONT_FILES

    fonts = Path(__file__).resolve().parent / "static" / "fonts"
    allowed_files = {(fonts / name).resolve() for faces in FONT_FILES.values() for name in faces}

    class InvoiceURLFetcher(URLFetcher):
        def fetch(self, url, headers=None):
            parts = urlsplit(url)
            if parts.scheme == "data":
                return super().fetch(url, headers)
            if (parts.scheme == "file" and not parts.netloc
                    and Path(url2pathname(parts.path)).resolve() in allowed_files):
                return super().fetch(url, headers)
            raise ValueError("Invoice resources must be embedded data or bundled fonts")

    return InvoiceURLFetcher(allowed_protocols={"data", "file"}, allow_redirects=False)


def _render_pdf_document(html: str, *, pdf_a: bool = False):
    """HTML zu PDF rendern (WeasyPrint) – eine Stelle für beide Renderpfade, damit
    Seitenumbrüche/Fonts/base_url garantiert identisch sind.
    base_url = Projektordner, damit relative Schrift-/Asset-URLs (static/fonts/…)
    laden. pdf_a=True -> PDF/A-3b (für die ZUGFeRD-Einbettung), sonst normale PDF
    (visuelle Vorschau)."""
    from pathlib import Path

    import weasyprint
    from weasyprint.text.fonts import FontConfiguration

    base_url = str(Path(__file__).resolve().parent)
    # Reuse the loaded faces across layout passes, scoped to this invoice.
    kwargs: dict[str, Any] = {"font_config": FontConfiguration()}
    if pdf_a:
        kwargs["pdf_variant"] = "pdf/a-3b"
    source = weasyprint.HTML(string=html, base_url=base_url, url_fetcher=_pdf_url_fetcher())
    document = source.render(**kwargs)
    stylesheets = []
    has_footer = '<footer id="invoice-page-footer"' in html
    if has_footer:
        no_counter = weasyprint.CSS(string=".page-footer::after { content: none !important; }")
        # Running footers do not reserve their own height. Measure the rendered
        # footer (including wrapped bank details) before choosing the page margin.
        margin = max(page._page_box.margin_bottom for page in document.pages)
        needed = 24 * 96 / 25.4
        for page in document.pages:
            for box in page._page_box.descendants():
                if box.element is not None and box.element.get("id") == "invoice-page-footer":
                    needed = max(needed, page.height - box.border_box_y() + 6 * 96 / 25.4)
        if abs(needed - margin) > .5:
            stylesheets.append(weasyprint.CSS(string=f"@page {{ margin-bottom: {needed:.2f}px !important; }}"))
            if len(document.pages) == 1:
                # Combine the margin correction and counter removal. A tall
                # footer can still force a page break, so verify before returning.
                fitted = source.render(stylesheets=[*stylesheets, no_counter], **kwargs)
                if len(fitted.pages) == 1:
                    return fitted
            document = source.render(stylesheets=stylesheets, **kwargs)

    def item_rows(page):
        return {
            row.element
            for box in page._page_box.descendants()
            if box.element is not None and box.element.get("class") == "items"
            for row in box.descendants()
            if row.element_tag == "tr" and row.children
            and row.children[0].element_tag == "td"
            and any(getattr(text, "text", "").strip() for text in row.children[0].descendants())
        }

    rows = [item_rows(page) for page in document.pages]
    short_overflow = len(rows) == 2 and 0 < len(set.union(*rows)) <= 3
    if short_overflow and has_footer and 'data-footer-version="1"' not in html:
        # A single page has no counter. Try reclaiming its actual line and
        # margin before tightening any of the designer's spacing settings.
        counter = next((box for box in document.pages[0]._page_box.descendants()
                        if box.element_tag == "footer::after"), None)
        if counter is not None:
            single_margin = max(24 * 96 / 25.4, needed - counter.margin_height())
            single_page = weasyprint.CSS(string=f"@page {{ margin-bottom: {single_margin:.2f}px !important; }}")
            fitted = source.render(stylesheets=[single_page, no_counter], **kwargs)
            if len(fitted.pages) == 1:
                return fitted
    if len(rows) > 1 and (short_overflow or (not rows[0] and any(rows[1:]))):
        # Long addresses/references can otherwise push even the start of the
        # first item off the cover page. Tighter spacing avoids unnecessary
        # pages while preserving the chosen logo size and the four type sizes.
        stylesheets.append(weasyprint.CSS(string="""
            .invoice-line { margin-top: 4mm !important; }
            .intro { margin-top: 4mm !important; line-height: 1.35 !important; }
            body:not([data-design-header="split"]) .sender { margin-bottom: 2mm !important; }
            .sender .contact .gap, .sender .contact .taxgap { padding-top: 1mm !important; }
            .sender .contact .block-end { padding-bottom: 1mm !important; }
            .brand-mark { margin-bottom: 3mm !important; }
            .recipient { line-height: 1.35 !important; }
            .invoice-line .date, .invoice-line .ref { line-height: 1.35 !important; }
            table.items { margin-top: 3mm !important; }
        """))
        document = source.render(stylesheets=stylesheets, **kwargs)
        fitted_rows = [item_rows(page) for page in document.pages]
        if len(fitted_rows) > 1 and (short_overflow or (not fitted_rows[0] and any(fitted_rows[1:]))):
            regular_stylesheets = list(stylesheets)
            # Stacked letterheads, long references and dividers can still leave
            # too little room for the first row. Keep the table consistent and
            # readable while avoiding an otherwise empty cover page.
            short_summary = """
                [data-design-density="airy"] .invoice-end { line-height: 1.35 !important; }
                [data-design-density="airy"] .payment-end { margin-top: 4mm !important; }
                [data-design-density="airy"]:not([data-design-footer="compact"]) .pay { line-height: 1.3 !important; }
                [data-design-density="airy"]:not([data-design-footer="compact"]) .signoff { margin-top: 3mm !important; }
            """ if short_overflow else ""
            # Several totals plus a stacked closing can be the last few lines
            # pushing a short invoice onto another page. Keep readable type and
            # use bounded closing spacing only after the regular fit fails.
            # Long sender details and invoice numbers also need tighter leading
            # here; keep their type sizes unchanged.
            compact_table = weasyprint.CSS(string="""
                .sender { line-height: 1.3 !important; }
                .invoice-line .no { line-height: 1.3 !important; }
                table.items td { line-height: 1.35 !important;
                                 padding-top: 2mm !important; padding-bottom: 2mm !important; }
                table.items th { padding-top: 1.5mm !important; padding-bottom: 1.5mm !important; }
            """ + short_summary)
            stylesheets.append(compact_table)
            document = source.render(stylesheets=stylesheets, **kwargs)
            if ((short_overflow and len(document.pages) > 1)
                    or (not item_rows(document.pages[0]) and any(item_rows(page) for page in document.pages[1:]))):
                # Large divider insets can consume the last space on a dense
                # cover. Try bounded spacing reductions before splitting a
                # position. Keep the footer and ordinary layouts unchanged.
                insets: dict[str, Any] = {}
                for page in document.pages:
                    for box in page._page_box.descendants():
                        if box.element is not None and box.element.get('data-design-module') in ('header', 'details'):
                            insets.setdefault(box.element.get('data-design-module'), box)
                rules = []
                for module, box in insets.items():
                    for edge in ('top', 'bottom'):
                        if getattr(box, f'padding_{edge}') > 2 * 96 / 25.4:
                            rules.append(f'[data-design-module="{module}"] {{ padding-{edge}: 2mm !important; }}')
                if rules:
                    inset_style = weasyprint.CSS(string='\n'.join(rules))
                    stylesheets.append(inset_style)
                    regular_stylesheets.append(inset_style)
                    document = source.render(stylesheets=stylesheets, **kwargs)
            if ((short_overflow and len(document.pages) > 1)
                    or (not item_rows(document.pages[0]) and any(item_rows(page) for page in document.pages[1:]))):
                # Fixed type sizes can leave just too little room for the first
                # row below long, narrow metadata. Tighten only these three
                # section gaps as a final fit; keep fonts and the footer intact.
                gap_style = weasyprint.CSS(string="""
                    .invoice-line, .intro { margin-top: 2mm !important; }
                    table.items { margin-top: 1.5mm !important; }
                """)
                stylesheets.append(gap_style)
                regular_stylesheets.append(gap_style)
                document = source.render(stylesheets=stylesheets, **kwargs)
            if not item_rows(document.pages[0]) and any(item_rows(page) for page in document.pages[1:]):
                # Dense addresses and narrow references may still occupy the
                # cover. Give a standalone number the full column width in
                # addition to any labels before fragmenting the first item.
                leading_style = weasyprint.CSS(string="""
                    [data-design-details="right"][data-design-details-align="left"] .invoice-details-block {
                        min-width: var(--dense-details-width, 83mm);
                    }
                    .sender, .recipient, .invoice-line .no,
                    .invoice-line .date, .invoice-line .date-row, .invoice-line .ref { line-height: 1.2 !important; }
                """)
                stylesheets.append(leading_style)
                regular_stylesheets.append(leading_style)
                document = source.render(stylesheets=stylesheets, **kwargs)
            if not item_rows(document.pages[0]) and any(item_rows(page) for page in document.pages[1:]):
                # Only after the spacing reductions fail, let the first
                # position continue instead of leaving the cover empty.
                # Restore normal row type/spacing for readable continuation.
                stylesheets = [*regular_stylesheets, weasyprint.CSS(string="""
                    table.items tbody tr:first-child { break-inside: auto !important; }
                    table.items tbody tr:first-child td {
                        break-inside: auto !important; orphans: 1 !important; widows: 1 !important;
                    }
                """)]
                document = source.render(stylesheets=stylesheets, **kwargs)
                if not item_rows(document.pages[0]) and any(item_rows(page) for page in document.pages[1:]):
                    # Restoring ordinary leading may use up the gained space
                    # again on an extreme cover. Retain the compact fit then.
                    stylesheets.append(compact_table)
                    document = source.render(stylesheets=stylesheets, **kwargs)
    if len(document.pages) == 1 and has_footer:
        # Business details remain on a single page; only omit its page counter.
        document = source.render(stylesheets=[*stylesheets, no_counter], **kwargs)
    elif len(document.pages) == 1:
        # Erst nach der Paginierung steht fest, ob ein Seitenfuß nötig ist.
        # Nur den Inhalt der Randbox ausblenden, die Druckränder bleiben gleich.
        # WeasyPrint 70 exposes no public margin-box editing API. Isolate this
        # small adapter and fall back to the supported render API if it changes.
        # Removing a margin box cannot change pagination or the content area.
        from weasyprint.formatting_structure.boxes import MarginBox
        page_box = getattr(document.pages[0], "_page_box", None)
        if page_box is not None and hasattr(page_box, "children"):
            page_box.children = tuple(box for box in page_box.children
                                      if not (isinstance(box, MarginBox) and box.at_keyword == "@bottom-center"))
        else:
            no_footer = weasyprint.CSS(string="@page { @bottom-center { content: none !important; } }")
            document = source.render(stylesheets=[*stylesheets, no_footer], **kwargs)
    return document


def render_html_pdf_with_pages(html: str, *, pdf_a: bool = False) -> tuple[bytes, int]:
    """Return the PDF and the final page count after fitting short invoices."""
    document = _render_pdf_document(html, pdf_a=pdf_a)
    pdf = document.write_pdf(**({"pdf_variant": "pdf/a-3b"} if pdf_a else {}))
    return pdf, len(document.pages)


def render_html_pdf(html: str, *, pdf_a: bool = False) -> bytes:
    return render_html_pdf_with_pages(html, pdf_a=pdf_a)[0]


def _guideline_id(xml: bytes) -> str:
    """Read BT-24 exactly, including whitespace and text after XML comments."""
    from lxml import etree

    root = etree.fromstring(xml, _safe_parser())
    return root.xpath(
        "string(rsm:ExchangedDocumentContext/ram:GuidelineSpecifiedDocumentContextParameter/ram:ID)",
        smart_strings=False,
        namespaces={
            "rsm": "urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100",
            "ram": "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100",
        },
    )


def build_pdf(html: str, xml: bytes) -> bytes:
    """HTML zu PDF/A-3 rendern und das XML als ZUGFeRD-Anhang einbetten."""
    from drafthorse.pdf import attach_xml

    base_pdf = render_html_pdf(html, pdf_a=True)
    # Drafthorse's auto-detection reads only the text before the first comment.
    level = {
        PROFILE_GUIDELINES["en16931"]: "EN 16931",
        PROFILE_GUIDELINES["xrechnung"]: "XRECHNUNG",
    }.get(_guideline_id(xml))
    return attach_xml(base_pdf, xml, level=level)


def _xsd_path() -> str:
    import os

    import drafthorse

    return os.path.join(
        os.path.dirname(drafthorse.__file__),
        "schema",
        "Factur-X_1.0.07_EN16931.xsd",
    )


def has_doctype(xml: bytes) -> bool:
    """True, wenn das XML im Prolog ein <!DOCTYPE/DTD deklariert.

    Valide EN16931-/CII-Rechnungen haben nie ein DOCTYPE. Ein DOCTYPE ist der
    Träger für (externe) Entities -> XXE. Insbesondere SaxonC löst externe
    Entities standardmäßig auf; daher lehnen wir DOCTYPE-XML grundsätzlich ab,
    bevor es an einen Parser geht."""
    s = xml.lstrip(b"\xef\xbb\xbf \t\r\n")
    if s.startswith(b"<?xml"):  # XML-Deklaration überspringen
        i = s.find(b"?>")
        s = (s[i + 2:] if i != -1 else b"").lstrip()
    while s.startswith(b"<!--") or s.startswith(b"<?"):  # Kommentare/PIs überspringen
        end = b"-->" if s.startswith(b"<!--") else b"?>"
        i = s.find(end)
        s = (s[i + len(end):] if i != -1 else b"").lstrip()
    return s.startswith(b"<!DOCTYPE")


def _safe_parser():
    """Gehärteter lxml-Parser für nicht vertrauenswürdiges (hochgeladenes) XML:
    keine Entity-Auflösung, kein Netzwerk, keine DTD, keine huge_tree-Expansion.
    Defense-in-Depth gegen XXE/Billion-Laughs – unabhängig von Library-Defaults."""
    from lxml import etree

    return etree.XMLParser(
        resolve_entities=False, no_network=True, load_dtd=False,
        dtd_validation=False, huge_tree=False,
    )


def validate_xml_bytes(xml: bytes):
    """XML strukturell gegen die EN-16931-XSD prüfen. -> (ok, [meldungen])."""
    from lxml import etree

    if has_doctype(xml):
        return False, ["XML mit DOCTYPE/DTD wird aus Sicherheitsgründen abgelehnt."]
    try:
        doc = etree.fromstring(xml, _safe_parser())
    except etree.XMLSyntaxError as e:
        return False, [f"XML nicht wohlgeformt: {e}"]
    schema = etree.XMLSchema(file=_xsd_path())
    ok = schema.validate(doc)
    messages = [
        f"Zeile {e.line}: {e.message}" for e in schema.error_log
    ]
    return ok, messages


# --- Schematron: Geschäftsregeln (BR-*), die das XSD nicht prüft ------------
_SCH_STATE: dict = {}  # Cache: "proc" + je XSLT-Pfad das kompilierte Stylesheet
_SCH_LOCK = threading.Lock()


def _close_schematron() -> None:
    # The processor can first be created by a Flask request thread. SaxonC's
    # native destructors must run on an attached thread, including at shutdown.
    with _SCH_LOCK:
        proc = _SCH_STATE.get("proc")
        if proc is not None:
            _ = proc.attach_current_thread  # SaxonC exposes this operation as a property.
            # Keep the processor alive until all cached executables are freed.
            _SCH_STATE.clear()


atexit.register(_close_schematron)
_SCH_EN16931 = "EN16931-CII-validation.xslt"  # EN-16931-Kernregeln
_SCH_XRECHNUNG = "XRechnung-CII-validation.xsl"  # zusätzliche BR-DE-Regeln


def _schematron_dir() -> str:
    import os
    import sys

    # Gebündelt (PyInstaller): Ressourcen liegen unter sys._MEIPASS.
    base = getattr(sys, "_MEIPASS", os.path.dirname(__file__))
    return os.path.join(base, "schematron")


def schematron_available() -> bool:
    """True, wenn EN16931-XSLT vorhanden und saxonche installiert ist."""
    import os

    if not os.path.exists(os.path.join(_schematron_dir(), _SCH_EN16931)):
        return False
    try:
        import saxonche  # noqa: F401
    except ImportError:
        return False
    return True


# Bump when validation or extraction changes. Revision 8 checks page and annotation attachments.
_VALIDATION_REVISION = 8


def validation_ruleset() -> str | None:
    """Fingerprint the shipped rules and validators, independent of UI releases."""
    import hashlib
    from pathlib import Path

    try:
        import pypdf
        import saxonche
        from lxml import etree

        schema = Path(_xsd_path())
        rules = Path(_schematron_dir())
        if not all(p.is_file() for p in (schema, rules / _SCH_EN16931, rules / _SCH_XRECHNUNG)):
            return None
        engine = (_VALIDATION_REVISION, pypdf.__version__, saxonche.__version__, etree.LXML_VERSION, etree.LIBXML_VERSION)
        digest = hashlib.sha256(repr(engine).encode())
        for root, pattern in ((schema.parent, "*.xsd"), (rules, "*.xsl*")):
            for path in sorted(root.rglob(pattern)):
                digest.update(str(path.relative_to(root)).encode())
                digest.update(hashlib.sha256(path.read_bytes()).digest())
        return digest.hexdigest()
    except (OSError, ImportError):
        return None


def _run_schematron(xslt_path: str, xml: bytes):
    """Ein Stylesheet ausführen -> (errors:list[str], warnings:list[str])."""
    import hashlib
    from pathlib import Path

    from lxml import etree
    from saxonche import PySaxonProcessor

    with _SCH_LOCK:
        if "proc" not in _SCH_STATE:
            _SCH_STATE["proc"] = PySaxonProcessor(license=False)
        proc = _SCH_STATE["proc"]
        fingerprint = hashlib.sha256(Path(xslt_path).read_bytes()).hexdigest()
        cached = _SCH_STATE.get(xslt_path)
        if cached is None or cached[0] != fingerprint:
            _SCH_STATE[xslt_path] = (fingerprint, proc.new_xslt30_processor().compile_stylesheet(
                stylesheet_file=xslt_path
            ))
        node = proc.parse_xml(xml_text=xml.decode("utf-8-sig"))
        svrl = _SCH_STATE[xslt_path][1].transform_to_string(xdm_node=node)

    root = etree.fromstring(svrl.encode("utf-8"))
    ns = {"svrl": "http://purl.oclc.org/dsdl/svrl"}
    errs: list[str] = []
    warns: list[str] = []
    for fa in root.findall(".//svrl:failed-assert", ns):
        flag = (fa.get("flag") or fa.get("role") or "fatal").lower()
        text_el = fa.find("svrl:text", ns)
        msg = " ".join((text_el.text or "").split()) if text_el is not None else "(ohne Text)"
        (warns if flag in ("warning", "info", "information") else errs).append(msg)
    return errs, warns


def validate_schematron(xml: bytes) -> dict:
    """Geschäftsregeln per Schematron prüfen (EN 16931 + ggf. XRechnung BR-DE).

    Das XRechnung-Profil wird automatisch an der Spec-ID im XML erkannt; dann
    laufen zusätzlich die BR-DE-Regeln. Rückgabe:
    {"available", "ok", "errors", "warnings", "error", "xrechnung", "guideline"}.
    Robust: fehlt saxonche/XSLT oder wirft Saxon, bleibt die Seite heil.
    """
    import os

    from lxml import etree

    out: dict[str, Any] = {"available": False, "ok": None, "errors": [], "warnings": [],
                           "error": None, "xrechnung": False, "guideline": None}
    # XXE-Schutz: SaxonC löst externe Entities auf -> DOCTYPE-XML niemals an Saxon geben.
    if has_doctype(xml):
        out["available"] = True
        out["error"] = "XML mit DOCTYPE/DTD wird aus Sicherheitsgründen abgelehnt."
        return out
    d = _schematron_dir()
    en_path = os.path.join(d, _SCH_EN16931)
    if not os.path.exists(en_path):
        return out
    try:
        import saxonche  # noqa: F401
    except ImportError:
        return out

    # Nur BT-24 bestimmt das Profil; das Wort kann auch in Freitext, Namen oder
    # E-Mail-Adressen einer normalen EN16931-Rechnung stehen.
    try:
        guideline = _guideline_id(xml)
    except etree.XMLSyntaxError as exc:
        out["error"] = str(exc)
        return out
    out["guideline"] = guideline
    paths = [en_path]
    is_xr = "xrechnung" in guideline.lower()
    if is_xr:
        xr_path = os.path.join(d, _SCH_XRECHNUNG)
        if not os.path.exists(xr_path):
            out["error"] = "XRechnung-Schematron fehlt; BR-DE konnte nicht geprüft werden."
            return out
        paths.append(xr_path)

    err_counts: dict = {}
    warn_counts: dict = {}
    try:
        for p in paths:
            errs, warns = _run_schematron(p, xml)
            for m in errs:
                err_counts[m] = err_counts.get(m, 0) + 1
            for m in warns:
                warn_counts[m] = warn_counts.get(m, 0) + 1
    except Exception as exc:  # Saxon-/Parse-Fehler dürfen die Seite nicht killen
        out["error"] = str(exc)
        return out

    def _fmt(counts):
        return [m + (f" (×{c})" if c > 1 else "") for m, c in counts.items()]

    out["available"] = True
    out["xrechnung"] = is_xr
    out["errors"] = _fmt(err_counts)
    out["warnings"] = _fmt(warn_counts)
    out["ok"] = not err_counts
    return out


def _pdf_associated_files(owner):
    if "/AF" in owner:
        files = owner["/AF"]
        if isinstance(files, list):
            for ref in files:
                yield "", ref.get_object()


def _pdf_file_specs(reader):
    """Include document, page and annotation files, even without a name tree."""
    catalog = reader.root_object
    yield from _pdf_associated_files(catalog)
    for page in reader.pages:
        yield from _pdf_associated_files(page)
        annotations = page.annotations
        if not isinstance(annotations, list):
            continue
        for ref in annotations:
            annotation = ref.get_object()
            if not isinstance(annotation, dict):
                continue
            yield from _pdf_associated_files(annotation)
            if "/FS" in annotation:
                yield "", annotation["/FS"]
    if "/Names" not in catalog or "/EmbeddedFiles" not in catalog["/Names"]:
        return
    # pypdf 6.12's attachment_list stops after the first level of /Kids.
    pending = [catalog["/Names"]["/EmbeddedFiles"]]
    visited = set()
    while pending:
        tree = pending.pop()
        if id(tree) in visited:
            continue
        visited.add(id(tree))
        if "/Kids" in tree:
            pending.extend(ref.get_object() for ref in tree["/Kids"])
        if "/Names" in tree:
            entries = tree["/Names"]
            for i in range(0, len(entries), 2):
                yield entries[i].get_object(), entries[i + 1].get_object()


def _pdf_xml_streams(reader):
    from pypdf.generic import NullObject

    # /AF, the name tree and /UF and /F often refer to the same stream.
    # Group by resolved object, never by filename or attachment contents.
    streams: dict[int, tuple[Any, set[str]]] = {}
    for name, spec in _pdf_file_specs(reader):
        if not isinstance(spec, dict) or "/EF" not in spec:
            continue
        names = {str(name).casefold()}
        names.update(str(spec[k]).casefold() for k in ("/UF", "/F") if k in spec)
        named_xml = any(n.endswith(".xml") for n in names)
        embedded = spec["/EF"]
        # A PDF dictionary can encode an absent optional entry as null.
        if isinstance(embedded, NullObject):
            continue
        for key in ("/UF", "/F"):
            if key not in embedded:
                continue
            stream = embedded[key]
            if isinstance(stream, NullObject):
                continue
            if named_xml or stream.get("/Subtype") in ("/text/xml", "/application/xml"):
                _, aliases = streams.setdefault(id(stream), (stream, set()))
                aliases.update(names)
    return streams.values()


def _could_be_invoice(xml: bytes) -> bool:
    """Only disregard an extra XML if it is recognizably unrelated."""
    from lxml import etree

    if has_doctype(xml):
        return True
    try:
        root = etree.fromstring(xml, _safe_parser())
    except etree.XMLSyntaxError:
        return True
    return etree.QName(root).localname in {"CrossIndustryInvoice", "CrossIndustryDocument", "Invoice", "CreditNote"}


def extract_xml_from_pdf(pdf_bytes: bytes) -> bytes | None:
    """Return one unambiguous invoice XML, never the first of several candidates."""
    import io

    import pypdf

    reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
    streams = _pdf_xml_streams(reader)
    standard = {"factur-x.xml", "zugferd-invoice.xml", "xrechnung.xml"}
    invoice = None
    for stream, names in streams:
        xml = stream.get_data()
        if len(streams) > 1 and standard.isdisjoint(names) and not _could_be_invoice(xml):
            continue
        if invoice is not None:
            return None
        invoice = xml
    return invoice
