"""Scan archives for display and prepare actions against fresh files under the caller's lock."""
from __future__ import annotations

import json
import logging
import stat
import threading
from collections import Counter, OrderedDict
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

import invoice_archive
import invoice_documents
import invoice_revisions
from invoice_archive import ArchiveError, archive_row_revision, is_sync_conflict, lower_suffix_alias
from invoice_currencies import normalize_currency_code
from invoice_journal import csv_source

logger = logging.getLogger("erechnung")


def _summary_key(path: Path) -> tuple[int, ...] | None:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        return None
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


_SUMMARY_LIMIT = 2048
_summary_lock = threading.Lock()
_Summary = invoice_documents.DisplaySummary | None
_SummaryEntry = tuple[tuple[int, ...], _Summary]
_summary_cache: OrderedDict[Path, _SummaryEntry] = OrderedDict()

CUSTOMER_CURRENCY_FIELDS = ("name", "country", "vat_id", "address_line", "postcode", "city")


def _currency_customer_key(customer: dict | None) -> str | None:
    """Keep addresses and VAT IDs out of the display cache. Names alone can be reused."""
    if not isinstance(customer, dict):
        return None
    fields = [customer.get(field, "") for field in CUSTOMER_CURRENCY_FIELDS]
    if not all(isinstance(value, str) for value in fields):
        return None
    key = [value.strip().lower() for value in fields]
    return invoice_archive.digest(json.dumps(key).encode()) if key[0] and key[1] else None


def _archive_summary(path: Path, key: tuple[int, ...]) -> _Summary:
    """Read-only display fields. Never use these for publishing or checking a document."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if _summary_key(path) != key:
        raise OSError("Archive metadata changed during read")
    if not isinstance(raw, dict):
        return None

    def fields(record, names):
        if not isinstance(record, dict):
            return None
        return {name: record[name] for name in names if name in record}

    # Keep neither the logo and design snapshot nor free-text line descriptions.
    items = raw.get("items")
    data: dict[str, Any] = {
        "_document_hashes": invoice_documents.display_hashes(path, raw),
        "invoice": fields(raw.get("invoice"), ("number", "issue_date", "currency", "profile",
                                              "prepaid", "doc_type", "ref_number",
                                              "tax_treatment", "discount", "discount_type")),
        "items": [fields(item, ("quantity", "unit_price", "item_discount", "item_discount_type"))
                  for item in items] if isinstance(items, list) else None,
        "seller": fields(raw.get("seller"), ("name",)),
        "buyer": fields(raw.get("buyer"), ("name", "country")),
    }
    if data["_document_hashes"]:
        data["_currency_customer"] = _currency_customer_key(raw.get("buyer"))
    if "_archive" in raw:
        receipt = raw["_archive"]
        data["_archive"] = fields(receipt, ("created_at", "fingerprint", "revision_id", "revised_at"))
        # Older metadata may only contain a timestamp. Distinguish it from
        # billing data that failed an actual receipt check.
        data["_invalid_receipt"] = (data["_document_hashes"] == {} and isinstance(receipt, dict)
                                    and ("fingerprint" in receipt or "sha256" in receipt))
    if "issuer_id" in raw:
        data["issuer_id"] = raw["issuer_id"]
    return invoice_documents.DisplaySummary(data)


def _summary_for_scan(path: Path, additions: dict[Path, _SummaryEntry]) -> _Summary:
    key = _summary_key(path)
    if key is None:
        return None
    with _summary_lock:
        cached = _summary_cache.get(path)
        if cached is not None and cached[0] == key:
            _summary_cache.move_to_end(path)
            return cached[1]
    data = _archive_summary(path, key)
    if len(additions) < _SUMMARY_LIMIT:
        additions[path] = (key, data)
    return data


def clear_summary_cache() -> None:
    with _summary_lock:
        _summary_cache.clear()


ArchiveRows = list[tuple[Path, _Summary]]


def customer_currencies(customers: list[dict], rows: ArchiveRows, references: list[dict]) -> list[tuple[list[str], str]]:
    """Return suggestions separately from the saved customer records and selection tokens.

    The receipt covers the buyer and currency. Use publication order, never a
    backdated issue date, filename, sync timestamp or correction of an older sale.
    """
    keys = [_currency_customer_key(customer) for customer in customers]
    counts = Counter(keys)
    numbers = {ref["number"] for ref in references}
    latest: dict[str, tuple[datetime, str | None]] = {}
    for document, summary in rows:
        if not summary or not (key := summary.get("_currency_customer")) or counts[key] != 1:
            continue
        if invoice_documents.record_number(summary) not in numbers:
            continue
        invoice = summary["invoice"]
        created = invoice_archive.archive_created_at(summary)
        if created is None or invoice.get("doc_type", "380") not in ("380", "386"):
            continue
        # A PDF view alone cannot establish that the XRechnung is present.
        source = csv_source(document, summary)
        try:
            if source is None or (source != document and not stat.S_ISREG(source.lstat().st_mode)):
                continue
        except OSError:
            continue
        currency = normalize_currency_code(invoice.get("currency"))
        if key not in latest or created > latest[key][0]:
            latest[key] = (created, currency)
        elif created == latest[key][0] and currency != latest[key][1]:
            latest[key] = (created, None)
    suggestions = []
    for key, customer in zip(keys, customers, strict=True):
        if key and key in latest and (currency := latest[key][1]):
            suggestions.append(([customer.get(field, "") for field in CUSTOMER_CURRENCY_FIELDS], currency))
    return suggestions


class ArchiveSnapshot:
    """Reuse one directory scan per issuer within a single locked request."""

    def __init__(self) -> None:
        self._rows: dict[tuple[str, Path], ArchiveRows] = {}
        self._revisions: dict[tuple[str, Path], str] = {}

    def revision(self, document: Path, issuer: str) -> str:
        revision = self._revisions.get((issuer, document))
        return archive_row_revision(document, issuer) if revision is None else revision

    def scan(self, directories: Iterable[tuple[str, Path]]) -> dict[str, ArchiveRows]:
        # Defer eviction until all selected issuers have used their hits. Publishing
        # each directory separately can evict the next directory on every request.
        additions: dict[Path, _SummaryEntry] = {}
        records = {issuer: self._scan(issuer, directory, additions) for issuer, directory in directories}
        with _summary_lock:
            for path, entry in additions.items():
                _summary_cache[path] = entry
                _summary_cache.move_to_end(path)
                if len(_summary_cache) > _SUMMARY_LIMIT:
                    _summary_cache.popitem(last=False)
        return records

    def _scan(self, issuer: str, directory: Path, additions: dict[Path, _SummaryEntry]) -> ArchiveRows:
        key = issuer, directory
        if key in self._rows:
            return self._rows[key]
        rows = []
        # Snapshot before reading the displayed data. External sync can
        # replace a file while we validate the inventory or paginate rows.
        for document in invoice_archive.archive_documents(directory):
            self._revisions[issuer, document] = archive_row_revision(document, issuer)
            sidecar = document.with_suffix(".json")
            data = None
            try:
                data = _summary_for_scan(sidecar, additions)
            except FileNotFoundError:
                pass
            except (ValueError, OSError, RecursionError):
                logger.warning("Cannot read archive metadata: %s", sidecar.name)
            rows.append((document, data))
        self._rows[key] = rows
        return rows


def document_file(output: Path, filename: str) -> Path | None:
    """Only regular PDF/XML files directly in the selected output directory."""
    path = output / filename
    if (path.name != filename or path.suffix.lower() not in {".pdf", ".xml"}
            or path.is_symlink() or not path.is_file()):
        return None
    return path


def is_committed(document: Path) -> bool:
    """An unfinished transaction hides all siblings, including an old view copy."""
    pending = document.parent / ".archive-pending"
    if pending.is_symlink() or (pending.exists() and not pending.is_dir()):
        return False
    return document.stem in {p.stem for p in invoice_archive.archive_documents(document.parent)}


def read_correction(document: Path, issuer: str) -> dict | None:
    sidecar = document.with_suffix(".json")
    if is_sync_conflict(document) or not document.is_file() or document.is_symlink() or sidecar.is_symlink():
        return None
    try:
        draft = json.loads(sidecar.read_text(encoding="utf-8"))
    except (ValueError, OSError, RecursionError):
        return None
    return draft if invoice_documents.correction_record(draft, issuer) else None


def read_bundle(document: Path, issuer: str) -> dict[str, bytes]:
    """Capture both members of an XRechnung download from one verified receipt."""
    data = read_correction(document, issuer)
    if not data or data["invoice"].get("profile") != "xrechnung":
        raise ArchiveError("revision_conflict", "Invalid XRechnung metadata.",
                           filename=document.with_suffix(".json").name)
    if "_archive" not in data:
        # Only the XML can be verified without a legacy PDF receipt. Never
        # bundle an unverified same-name PDF with a different buyer's XML.
        return invoice_documents.verified_documents(document.with_suffix(".xml"), data, issuer,
                                                    include_view_copy=False)
    return invoice_documents.verified_documents(document, data, issuer)


def read_document(path: Path, issuer: str) -> bytes | None:
    """Read a committed file for download or preview. Reject ambiguous XML."""
    if path.suffix.lower() != ".xml":
        return path.read_bytes()
    data = read_correction(path, issuer)
    source = csv_source(path, data) if data is not None else None
    if data is not None and source is not None:
        # Path equality can ignore case on Windows. Verify the actual
        # file before using the canonical name from an XRechnung receipt.
        if source.name != path.name and lower_suffix_alias(path) != source:
            return None
        # The XML is the invoice. An annotated PDF view copy must not
        # prevent downloading the original, independently verified XML.
        if data["invoice"].get("profile") != "xrechnung" and path.with_suffix(".pdf").exists():
            return None
        return invoice_documents.verified_documents(source, data, issuer, include_view_copy=False)[source.name]
    # Only a genuinely standalone legacy XML may lack metadata.
    # A rejected or unreadable sidecar is not evidence of its absence.
    sidecar = path.with_suffix(".json")
    if data is not None or sidecar.exists() or sidecar.is_symlink() or path.with_suffix(".pdf").exists():
        return None
    return path.read_bytes()


def deletion_snapshot(document: Path, issuer: str) -> tuple[dict, dict[str, str]] | None:
    """Return the files to confirm, or None for a protected revision history."""
    output, source = document.parent, document.name
    data, hashes = invoice_revisions.capture_bundle(output, source, issuer, for_deletion=True)
    # History can be missing on a partially synced device.
    if "revision_id" in data.get("_archive", {}) or invoice_revisions.versions(output, source):
        return None
    return data, hashes


def revision_snapshot(output: Path, source: str, issuer: str, revision: str | None) -> tuple[dict, dict, str]:
    """Bind the revision grant to the selected files throughout the ownership scan."""
    document = output / source
    # Direct requests without a row token must also bind to the initial files.
    if revision is None and Path(source).name == source and document.suffix in {".pdf", ".xml"} and "\0" not in source:
        revision = archive_row_revision(document, issuer)
    try:
        original, hashes = invoice_revisions.snapshot(output, source, issuer)
    except (ArchiveError, OSError, ValueError, KeyError) as exc:
        raise ArchiveError("revision_conflict", "Cannot revise this archive entry.") from exc
    if not revision or revision != archive_row_revision(document, issuer):
        raise ArchiveError("revision_conflict", "The selected archive entry changed.")
    return original, hashes, revision
