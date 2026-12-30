"""Check journal values against the archived document, without changing invoices."""
from __future__ import annotations

import json
import re
from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import cast

from invoice_archive import (
    digest,
    is_sync_conflict,
    lower_suffix_alias,
    matches_issuer_identity,
    number_from_stem,
)
from zugferd import (
    TAX_TREATMENTS,
    _dec,
    _safe_parser,
    compute_totals,
    extract_xml_from_pdf,
    has_doctype,
    payment_amounts,
)

NS = {"rsm": "urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100",
      "ram": "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100",
      "udt": "urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100"}


class JournalConflict(Exception):
    def __init__(self, filename: str, reason: str = "mismatch"):
        self.filename, self.reason = filename, reason
        super().__init__(filename)


def _read(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError("Missing or linked document")
    return path.read_bytes()


def _invoice_file(path: Path) -> bool:
    if number_from_stem(path.stem) is not None:
        return True
    # Legacy invoices may not follow the current filename convention.
    if path.suffix.lower() == ".json" and not path.is_symlink() and path.is_file():
        try:
            data = json.loads(path.read_bytes())
        except ValueError:
            return False
        return isinstance(data, dict) and ("invoice" in data or "_archive" in data)
    return False


def verify_csv_inventory(root: Path, available: set[str], documents: Iterable[tuple[str, Path]],
                         issuer: str | None, *, previous: set[Path] | None = None) -> set[Path]:
    """Check for omissions and changes across a full journal. None means all issuers."""
    known = {(identity, path.stem) for identity, path in documents}
    inventory: set[Path] = set()
    additional = root / "issuers"
    try:
        # A profile with a missing seller.json is absent even from issuer_profiles.
        if issuer != "default" and additional.is_symlink():
            raise JournalConflict("issuers", "issuer")
        identities = [issuer] if issuer is not None else ["default"]
        if issuer is None and additional.exists():
            identities.extend(p.name for p in additional.iterdir()
                              if re.fullmatch(r"[a-f0-9]{32}", p.name) and (p.is_symlink() or p.is_dir()))
        for identity in identities:
            directory = root if identity == "default" else additional / identity
            output = directory / "output"
            seller = directory / "seller.json"
            if (identity != "default" and directory.is_symlink()) or output.is_symlink() or seller.is_symlink() or (
                identity in available and not seller.is_file()
            ) or (
                identity not in available and (identity != "default" or seller.exists())
            ):
                raise JournalConflict(str(seller.relative_to(root)), "issuer")
            if not output.exists():
                # Creating an additional issuer always creates its output folder.
                # A partially synced profile cannot stand in for an empty archive.
                if identity != "default":
                    raise JournalConflict(str(output.relative_to(root)), "issuer")
                continue
            pending = output / ".archive-pending"
            if pending.is_symlink() or (pending.exists() and any(pending.iterdir())):
                raise JournalConflict(identity, "pending")
            # A surviving revision history is evidence of a missing active
            # invoice, never a substitute for one in the journal.
            history = output / ".versions"
            if history.is_symlink() or history.is_junction():
                raise JournalConflict(history.name, "unreadable")
            if history.exists():
                for stem in history.iterdir():
                    if number_from_stem(stem.name) and (identity, stem.name) not in known:
                        raise JournalConflict(stem.name, "unreadable")
            for path in output.iterdir():
                if path.suffix.lower() not in {".pdf", ".xml", ".json"} or is_sync_conflict(path):
                    continue
                if identity not in available:
                    # An empty default profile is normal during initial setup.
                    if _invoice_file(path):
                        raise JournalConflict(str(seller.relative_to(root)), "issuer")
                elif (identity, path.stem) in known:
                    # The journal reads <stem>.json. A distinct .JSON can be
                    # another invoice, even if a legacy PDF shares its stem.
                    if path.suffix.lower() == ".json" and path.suffix != ".json" and lower_suffix_alias(path) is None:
                        raise JournalConflict(path.name, "unreadable")
                    # A sidecar can also appear for a previously skipped legacy PDF.
                    inventory.add(path)
                elif _invoice_file(path):
                    raise JournalConflict(path.name, "changed" if previous is not None else "unreadable")
    except OSError as exc:
        raise JournalConflict(Path(exc.filename or "output").name, "unreadable") from exc
    if previous is not None and inventory != previous:
        raise JournalConflict(next(iter(inventory ^ previous)).name, "changed")
    return inventory


def journal_record(data: dict) -> dict:
    """Accounting values shared by CSV verification and older correction sources."""
    inv = data["invoice"]
    treatment_id = inv.get("tax_treatment") or "de_19"
    treatment = TAX_TREATMENTS[treatment_id]
    *_, net, vat, gross = compute_totals(
        data.get("items") or [], cast(Decimal, treatment["rate"]),
        _dec(inv.get("discount") or "0"), inv.get("discount_type") or "abs",
    )
    prepaid, due = payment_amounts(gross, inv.get("prepaid"))
    buyer = data.get("buyer") or {}
    return {
        "number": inv.get("number", ""), "date": inv.get("issue_date") or "",
        "buyer": buyer.get("name", ""), "country": buyer.get("country", ""),
        "seller": (data.get("seller") or {}).get("name", ""),
        "currency": inv.get("currency", "EUR"), "type": inv.get("doc_type") or "380",
        "reference": inv.get("ref_number") or "", "category": treatment["category"],
        "tax_treatment": treatment_id,
        "rate": treatment["rate"], "net": net, "vat": vat, "gross": gross,
        "prepaid": prepaid, "due": due, "tax_basis": net, "tax_amount": vat,
    }


@lru_cache(maxsize=32)
def _field_xpath(path: str):
    """Compile the fixed journal queries once. No XML or results are cached here."""
    from lxml import etree

    return etree.XPath(path, namespaces=NS, smart_strings=False)


def _record(xml: bytes) -> dict:
    from lxml import etree

    if has_doctype(xml):
        raise ValueError("DTD is not supported")
    root = etree.fromstring(xml, _safe_parser())
    if root.tag != "{" + NS["rsm"] + "}CrossIndustryInvoice" or root.getroottree().docinfo.doctype:
        raise ValueError("Not a CII invoice")

    def value(path, *, optional=False):
        nodes = _field_xpath(path)(root)
        if optional and not nodes:
            return ""
        if len(nodes) != 1 or len(nodes[0]):
            raise ValueError("Missing or ambiguous journal field")
        return nodes[0].text or ""

    def number(path, *, optional=False):
        if optional and not _field_xpath(path)(root):
            return Decimal("0")
        result = Decimal(value(path))
        if not result.is_finite():
            raise ValueError("Non-finite journal amount")
        return result

    header = "rsm:ExchangedDocument/ram:"
    trade = "rsm:SupplyChainTradeTransaction/ram:"
    buyer = trade + "ApplicableHeaderTradeAgreement/ram:BuyerTradeParty/ram:"
    settlement = trade + "ApplicableHeaderTradeSettlement/ram:"
    tax = settlement + "ApplicableTradeTax/ram:"
    totals = settlement + "SpecifiedTradeSettlementHeaderMonetarySummation/ram:"
    date_path = header + "IssueDateTime/udt:DateTimeString"
    if _field_xpath(date_path + "/@format")(root) != ["102"]:
        raise ValueError("Unsupported invoice date")
    currency = value(settlement + "InvoiceCurrencyCode")
    if _field_xpath(totals + "TaxTotalAmount/@currencyID")(root) != [currency]:
        raise ValueError("Ambiguous tax currency")
    if value(tax + "TypeCode") != "VAT":
        raise ValueError("Unsupported tax")
    category, rate = value(tax + "CategoryCode"), number(tax + "RateApplicablePercent")
    treatments = [key for key, entry in TAX_TREATMENTS.items()
                  if entry["category"] == category and entry["rate"] == rate]
    if len(treatments) > 1:
        # Both forms of reverse charge use AE at 0%. BT-120 distinguishes
        # them even in older documents without a stored language or receipt.
        reason = value(tax + "ExemptionReason")
        treatments = [key for key in treatments if reason in cast(dict, TAX_TREATMENTS[key]["reason"]).values()]
    if len(treatments) != 1:
        raise ValueError("Unknown or ambiguous tax treatment")
    return {
        "number": value(header + "ID"),
        "date": datetime.strptime(value(date_path), "%Y%m%d").date().isoformat(),
        "buyer": value(buyer + "Name"), "country": value(buyer + "PostalTradeAddress/ram:CountryID"),
        "seller": value(trade + "ApplicableHeaderTradeAgreement/ram:SellerTradeParty/ram:Name"),
        "currency": currency, "type": value(header + "TypeCode"),
        "reference": value(settlement + "InvoiceReferencedDocument/ram:IssuerAssignedID", optional=True),
        "category": category, "rate": rate, "tax_treatment": treatments[0],
        "net": number(totals + "TaxBasisTotalAmount"), "vat": number(totals + "TaxTotalAmount"),
        "gross": number(totals + "GrandTotalAmount"),
        "prepaid": number(totals + "TotalPrepaidAmount", optional=True),
        "due": number(totals + "DuePayableAmount"),
        "tax_basis": number(tax + "BasisAmount"), "tax_amount": number(tax + "CalculatedAmount"),
    }


def document_record(document: Path, raw: bytes) -> dict:
    """Extract the actual journal fields from the supplied PDF or XML bytes."""
    try:
        xml = raw if document.suffix.lower() == ".xml" else extract_xml_from_pdf(raw)
        if not xml:
            raise ValueError("No embedded XML")
        return _record(xml)
    except Exception as exc:
        # A corrupt external PDF can raise different parser exceptions.
        raise JournalConflict(document.name, "unreadable") from exc


def verify_document(document: Path, raw: bytes, expected: dict) -> None:
    """Compare the supplied bytes with the accounting record, including legacy invoices."""
    if document_record(document, raw) != expected:
        raise JournalConflict(document.name)


def csv_source(document: Path, data: dict) -> Path | None:
    """A loose XML may represent XRechnung or legacy data, never a known ZUGFeRD invoice."""
    profile = data["invoice"].get("profile")
    if profile == "xrechnung":
        return document.with_suffix(".xml")
    if document.suffix.lower() == ".pdf" or (profile is None and data.get("_archive") is None):
        return document
    return None


def verify_csv_source(document: Path, data: dict, sidecar_bytes: bytes,
                      expected: dict, issuer: str) -> dict[Path, str]:
    """Return snapshots for a final recheck, or refuse the entire export.

    Always compare the actual XML, including for unchanged modern invoices:
    a newer calculation engine must not silently change old journal amounts.
    This is a journal consistency check, not a new XSD/Schematron validation.
    """
    try:
        # The receipt binds the JSON to the issuer even when issuer_id is
        # missing. Cosmetic PDF changes are still allowed if the XML agrees.
        if not matches_issuer_identity(data, issuer):
            raise ValueError("Wrong issuer or inconsistent archive receipt")
        source = csv_source(document, data)
        if source is None:
            raise ValueError("Missing ZUGFeRD PDF")
        contents = {document: _read(document)}
        if source not in contents:
            contents[source] = _read(source)
        snapshots = {p: digest(raw) for p, raw in contents.items()}
        snapshots[document.with_suffix(".json")] = digest(sidecar_bytes)
        verify_document(source, contents[source], expected)
    except JournalConflict as exc:
        raise JournalConflict(document.name, exc.reason) from exc
    except Exception as exc:
        raise JournalConflict(document.name, "unreadable") from exc
    return snapshots


def verify_csv_snapshots(snapshots: dict[Path, str]) -> None:
    for path, checksum in snapshots.items():
        try:
            if digest(_read(path)) != checksum:
                raise ValueError("Changed during export")
        except (OSError, ValueError) as exc:
            raise JournalConflict(path.name, "changed") from exc
