"""Bind a saved invoice to its documents for archive display and fresh reads."""
from __future__ import annotations

from functools import cached_property, lru_cache
from pathlib import Path

import invoice_revisions
import validation_status
from invoice_archive import ArchiveError, belongs_to_issuer, digest, lower_suffix_alias
from invoice_journal import (
    JournalConflict,
    csv_source,
    document_record,
    journal_record,
    verify_document,
)


def correction_record(draft: dict | None, identity: str) -> bool:
    """Shared eligibility check; actual correction requests always reread their source."""
    return (isinstance(draft, dict) and belongs_to_issuer(draft, identity)
            and isinstance(draft.get("invoice"), dict) and bool(draft["invoice"].get("number"))
            and isinstance(draft.get("seller"), dict) and bool(draft["seller"].get("name"))
            and isinstance(draft.get("buyer"), dict) and isinstance(draft.get("items"), list))


def record_number(data: dict | None) -> str:
    invoice = (data or {}).get("invoice")
    number = invoice.get("number") if isinstance(invoice, dict) else None
    return number.strip() if isinstance(number, str) else ""


def is_cancellation(record: dict | None) -> bool:
    invoice = (record or {}).get("invoice")
    return isinstance(invoice, dict) and invoice.get("doc_type") == "381"


class DisplaySummary(dict):
    """Read-only fields from one sidecar version in the bounded archive cache."""

    @cached_property
    def journal(self) -> dict:
        # The editor needs only references. Defer amounts until the archive
        # is opened. Never cache the outcome of checking a file against them.
        return journal_record(self)


def display_hashes(sidecar: Path, data: dict) -> dict[str, str] | None:
    """Check the complete JSON before reducing it to a cached display summary.

    Only legacy data without a receipt can use the accounting comparison.
    An invalid receipt matches no document, even if its own hashes look valid.
    """
    if "_archive" not in data:
        return None
    try:
        # Both profiles record the PDF, even if only the XRechnung XML is still present.
        return invoice_revisions.receipt_hashes(data, sidecar.with_suffix(".pdf").name,
                                                data.get("issuer_id", "default"))
    except (ArchiveError, TypeError, ValueError):
        return {}


def _documents(document: Path, data: dict, issuer: str, include_view_copy: bool) -> tuple[Path, set[Path]]:
    if document.parent.is_symlink() or not belongs_to_issuer(data, issuer):
        raise ValueError("Invalid archive location or issuer")
    if document.suffix != document.suffix.lower():
        document = lower_suffix_alias(document) or document
    primary = csv_source(document, data)
    if primary is None:
        raise ValueError("Missing invoice document")
    paths = {document, primary}
    pdf = document.with_suffix(".pdf")
    if include_view_copy and pdf not in paths and (pdf.exists() or pdf.is_symlink()):
        paths.add(pdf)
    return primary, paths


@lru_cache(maxsize=validation_status.ARCHIVE_CACHE_ROWS)
def _legacy_record(document: Path, stamp: tuple[int, ...]) -> dict:
    """Parse an unchanged legacy PDF just once for display. Never cache its bytes."""
    record = document_record(document, document.read_bytes())
    if validation_status.document_stamp(document) != stamp:
        raise OSError("Document changed during read")
    return record


def matches_summary(document: Path, summary: DisplaySummary, issuer: str, *, scan_index: int = 0) -> bool:
    """Only for archive display and selection. Actions must recheck fresh bytes."""
    try:
        primary, paths = _documents(document, summary, issuer, True)
        hashes = summary["_document_hashes"]
        # A sequential scan larger than an LRU evicts each upcoming hit.
        # Still check the overflow, but never let it displace the cached rows.
        cache = scan_index < validation_status.ARCHIVE_CACHE_ROWS
        if hashes is None:
            # There is no checksum for an optional legacy view copy.
            for path in paths - {primary}:
                validation_status.document_stamp(path)
            read = _legacy_record if cache else _legacy_record.__wrapped__
            return read(primary, validation_status.document_stamp(primary)) == summary.journal
        return all(validation_status.document_digest(path, cache=cache) == hashes.get(path.name) for path in paths)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ArithmeticError, JournalConflict):
        return False


def verified_documents(document: Path, data: dict, issuer: str, *, include_view_copy: bool = True) -> dict[str, bytes]:
    """Capture exactly the verified bytes, also for an XML-only XRechnung."""
    checking = document.with_suffix(".json")
    try:
        primary, paths = _documents(document, data, issuer, include_view_copy)
        expected = invoice_revisions.receipt_hashes(data, primary.name, issuer) if "_archive" in data else None
        contents = {}
        for checking in sorted(paths):
            # Report the exact missing file, including the XML of an XRechnung.
            if checking.is_symlink() or not checking.is_file():
                raise ValueError("Missing or linked invoice document")
            raw = checking.read_bytes()
            if expected is not None and digest(raw) != expected.get(checking.name):
                raise ValueError("Archived document changed")
            contents[checking.name] = raw
        if expected is None:
            checking = primary
            verify_document(primary, contents[primary.name], journal_record(data))
        return contents
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ArithmeticError,
            ArchiveError, JournalConflict) as exc:
        raise ArchiveError("revision_conflict", "Cannot verify the original invoice.", filename=checking.name) from exc
