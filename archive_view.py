"""Build the archive list, filters and selectable rows from one request snapshot."""
from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import invoice_documents
import invoice_revisions
import validation_status
from i18n import text_sort_key
from invoice_archive import ArchiveError, archive_created_at, belongs_to_issuer, number_from_stem
from invoice_journal import csv_source

logger = logging.getLogger("erechnung")
PAGE_SIZE = 100
SORTS = frozenset({"created", "number", "customer"})


@dataclass(frozen=True)
class ArchiveEntry:
    document: Path
    profile: dict
    summary: invoice_documents.DisplaySummary | None
    action: dict[str, str]


def _dates(created_at: datetime | None, issue_date: date | None) -> dict:
    # Old files never acquired a reliable archive time. Their invoice date is
    # an explicitly labelled fallback; filesystem mtime is not a creation date.
    sort_date = created_at or (datetime.combine(issue_date, datetime.min.time(), tzinfo=UTC) if issue_date else None)
    display_date = sort_date.date().isoformat() if sort_date else ""
    period_date = issue_date or (created_at.date() if created_at else None)
    return {
        "created": display_date,
        "created_time": created_at.strftime("%Y-%m-%d %H:%M") if created_at else "",
        "created_source": "archived" if created_at else "invoice" if issue_date else "unknown",
        "created_sort": sort_date.timestamp() if sort_date else float("-inf"),
        "year": period_date.year if period_date else None,
        "quarter": (period_date.month - 1) // 3 + 1 if period_date else None,
    }


def _metadata(entry: ArchiveEntry) -> dict:
    """Read only summary fields needed before filtering, never trust them for export."""
    document, profile, summary = entry.document, entry.profile, entry.summary
    identity = profile["id"]
    number, buyer_name, currency = None, None, "EUR"
    sidecar = document.with_suffix(".json")
    issue_date = None
    exportable = False
    # A conflicting sidecar must not label a document as another buyer's
    # invoice or make it selectable for export or editing.
    # An invalid receipt may be a copy from another issuer with its ID
    # removed. Reject it before deriving dates, filters or pagination.
    metadata_conflict = summary is not None and (
        not belongs_to_issuer(summary, identity) or summary.get("_invalid_receipt", False))
    can_correct = not metadata_conflict and invoice_documents.correction_record(summary, identity)
    if metadata_conflict or (document.suffix.lower() == ".xml" and not can_correct):
        summary = None
    created_at = archive_created_at(summary) if summary is not None else None
    problem = summary is None and (sidecar.exists() or sidecar.is_symlink())
    profile_kind = None
    has_receipt = False
    if summary is not None:
        try:
            has_receipt = isinstance(summary.get("_archive"), dict) and bool(summary["_archive"].get("fingerprint"))
            inv = summary["invoice"]
            profile_kind = inv.get("profile")
            number = invoice_documents.record_number(summary)
            buyer_name = (summary.get("buyer") or {}).get("name")
            currency = inv.get("currency") or "EUR"
            if inv.get("issue_date"):
                issue_date = date.fromisoformat(inv["issue_date"])
            # Check the row shape before filtering. Every filtered candidate
            # is verified below, and exports independently reread their sources.
            exportable = isinstance(summary.get("items"), list) and all(
                isinstance(item, dict) and "quantity" in item and "unit_price" in item
                for item in summary["items"])
            problem = not exportable
        except (ValueError, KeyError, AttributeError, TypeError):
            problem = True
            logger.warning("Cannot display archive metadata: %s", sidecar.name)
    if not number:
        # Ohne Sidecar: Nummer aus dem Tool-Namensschema ableiten (wie
        # used_invoice_numbers); fremde Dateien zeigen den Dateinamen.
        number = number_from_stem(document.stem)
    # Only a known XRechnung maps a PDF row to its XML. With missing or
    # conflicting metadata, check the displayed file itself.
    check_xml = profile_kind == "xrechnung" and document.suffix.lower() == ".pdf"
    checked_file = document.with_suffix(".xml") if check_xml else document
    if exportable and summary is not None:
        journal_file = csv_source(document, summary)
        exportable = journal_file is not None and (
            journal_file == document or (not journal_file.is_symlink() and journal_file.is_file()))
    return {
        "filename": document.name,
        "action": entry.action,
        **_dates(created_at, issue_date),
        "has_draft": not problem and sidecar.is_file() and not sidecar.is_symlink(),
        "data_error": problem,
        "document_conflict": metadata_conflict,
        "amount_source": summary if not problem else None,
        "can_export": exportable,
        "validation": None,
        "profile_kind": profile_kind,
        "validation_file": checked_file.name,
        "unverified_view": check_xml and summary is not None and "_archive" not in summary,
        "issuer_id": identity,
        "issuer_label": profile["label"],
        "issuer_deleted": profile["deleted"],
        "can_correct": not problem and can_correct,
        "is_cancellation": invoice_documents.is_cancellation(summary),
        "can_revise": not problem and has_receipt and not profile["deleted"],
        "has_versions": (document.parent / ".versions" / document.stem).is_dir(),
        "revised": bool(summary and "revision_id" in (summary.get("_archive") or {})),
        "xml_filename": (checked_file.name if profile_kind == "xrechnung"
                         and checked_file.is_file() and not checked_file.is_symlink() else None),
        "number": number,
        "buyer": buyer_name,
        "amount": None,
        "currency": currency,
    }


def _number_key(row: dict) -> tuple:
    parts = re.split(r"([0-9]+)", row["number"] or row["filename"])
    # Compare digit runs without int(): even corrupt, oversized numbers must
    # reach document verification. Leading zeros still compare equal.
    key = []
    for part in parts:
        if part.isascii() and part.isdigit():
            digits = part.lstrip("0")
            key.append((1, len(digits), digits))
        else:
            key.append((0, 0, part.casefold()))
    return tuple(key)


def _sort(archive: list[dict], sort: str) -> None:
    archive.sort(key=lambda row: (row["created_sort"], _number_key(row), row["issuer_id"], row["filename"]),
                 reverse=True)
    if sort == "number":
        archive.sort(key=_number_key, reverse=True)  # stable: timestamp breaks equal-number ties
    elif sort == "customer":
        archive.sort(key=lambda row: text_sort_key(str(row["buyer"] or "")))


def _verify_amount(row: dict, document: Path, source: invoice_documents.DisplaySummary, index: int) -> None:
    """Verify every filtered candidate, including selections on other pages."""
    if not invoice_documents.matches_summary(
        document, source, row["issuer_id"], scan_index=index
    ):
        row.update(document_conflict=True, number=number_from_stem(document.stem), buyer=None,
                   can_export=False, can_correct=False,
                   can_revise=False, has_draft=False)
    else:
        # For legacy rows this reuses the values just compared with the XML.
        # A matching receipt can contain obsolete inputs. Keep its verified
        # draft available for repair, but never invent a rate or CSV amount.
        try:
            row["amount"] = source.journal["gross"]
        except (ValueError, ArithmeticError, KeyError, TypeError, AttributeError):
            row.update(data_error=True, can_export=False, can_correct=False, can_revise=False)


def _visible_details(row: dict, document: Path, source: invoice_documents.DisplaySummary | None,
                     ruleset: str | None) -> None:
    row["show_history"] = False
    if row["has_versions"] and row["document_conflict"]:
        try:
            history = invoice_revisions.linked_versions(document.parent, document.name, row["issuer_id"])
            row["show_history"] = bool(history.records)
        except (OSError, ValueError, ArchiveError):
            pass
    elif source is not None and (row["can_revise"] or row["revised"]):
        row["show_history"], editable = invoice_revisions.history_actions(document, source, row["issuer_id"])
        row["can_revise"] = row["can_revise"] and editable
    checked_file = document.with_name(row["validation_file"])
    status = validation_status.read(checked_file, ruleset, row["profile_kind"])
    if row.get("document_conflict") and status and status["state"] == "valid":
        status = dict(status, state="file_changed")
    row["validation"] = status


def page_context(entries: list[ArchiveEntry], *, output_dir: Callable[[str], Path], ruleset: str | None,
                 csv_problem: str, year: str, sort: str, page: int) -> dict:
    current_year = date.today().year
    years = {current_year}
    if year not in {"all", "unknown"}:
        year = year if re.fullmatch(r"[1-9][0-9]{3}", year) else str(current_year)
        years.add(int(year))

    # Keep the year picker and completeness warning global, but retain only
    # rows needed for the current filter and its multi-page selections.
    undated = False
    filtered_rows = []
    for entry in entries:
        row = _metadata(entry)
        if not row["can_export"] and (row["data_error"] or row["number"] is not None):
            csv_problem = csv_problem or row["filename"]
        if row["year"] is None:
            undated = True
        else:
            years.add(row["year"])
        if year == "all" or year == (str(row["year"]) if row["year"] is not None else "unknown"):
            filtered_rows.append(row)

    if sort not in SORTS:
        sort = "created"
    _sort(filtered_rows, sort)
    # Quarter shortcuts select rows without changing the list's sort order.
    quarters = [{"key": f"{y}-Q{q}", "year": y, "quarter": q}
                for y, q in sorted({(row["year"], row["quarter"]) for row in filtered_rows if row["year"] is not None},
                                   key=lambda period: (-period[0], period[1]))]
    total = len(filtered_rows)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(1, min(page, pages))
    start = (page - 1) * PAGE_SIZE
    for index, row in enumerate(filtered_rows):
        source = row.pop("amount_source")
        document = output_dir(row["issuer_id"]) / row["filename"]
        if source is not None:
            _verify_amount(row, document, source, index)
            if row["document_conflict"] or row["data_error"]:
                csv_problem = csv_problem or row["filename"]
        if start <= index < start + PAGE_SIZE:
            _visible_details(row, document, source, ruleset)
    visible_rows = filtered_rows[start:start + PAGE_SIZE]
    candidates = [[row["issuer_id"], row["filename"], f'{row["year"]}-Q{row["quarter"]}',
                   row["action"]["archive_revision"]]
                  for row in filtered_rows if row["can_export"]]
    return {
        "archive": visible_rows,
        "archive_total": total,
        "archive_page": page,
        "archive_pages": pages,
        "archive_candidates": candidates,
        "archive_csv_problem": csv_problem,
        "archive_validation_unsaved": any(row["validation"] and not row["validation"]["saved"] for row in visible_rows),
        "archive_quarters": quarters,
        "archive_year": year,
        "archive_years": sorted(years, reverse=True),
        "archive_undated": undated,
        "archive_sort": sort,
    }
