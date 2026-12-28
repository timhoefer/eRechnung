"""Dates entered in the invoice editor and payment terms for the final document."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from i18n import t as translate


def _parse(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def _canonical(value: str | None, parsed: date | None) -> bool:
    # fromisoformat also accepts compact dates and ISO weeks. Only the
    # YYYY-MM-DD spelling is valid for export.
    return parsed is not None and parsed.isoformat() == value


def _error(field: str, index: int = 0, key: str = "input_date_invalid") -> dict:
    return {"field": field, "index": index, "key": key}


def period_errors(prefix: str, start: str | None, end: str | None, index: int = 0) -> list[dict]:
    """The invoice and each line allow either an empty period or two ordered dates."""
    if not start and not end:
        return []
    if not start or not end:
        missing = "start" if not start else "end"
        return [_error(f"{prefix}_{missing}", index, "input_period_incomplete")]
    errors = []
    if not _canonical(start, _parse(start)):
        errors.append(_error(f"{prefix}_start", index))
    if not _canonical(end, _parse(end)):
        errors.append(_error(f"{prefix}_end", index))
    if not errors and start > end:  # Both are canonical ISO strings.
        errors.append(_error(f"{prefix}_end", index, "input_period_order"))
    return errors


@dataclass(frozen=True, slots=True)
class InvoiceDates:
    """Keep the original strings for display and storage, even in a partial draft."""
    submitted_type: str
    issue_date: str | None
    due_date: str | None
    service_start: str | None
    service_end: str | None
    ref_date: str | None
    payment_days: int | None

    def payment_terms(self, doc_type: str, lang: str) -> tuple[str | None, str | None]:
        """Return the due date and BT-20 after applying any locked archive type."""
        if doc_type == "381":
            return None, translate(lang)["cancellation_terms"]
        days = self.payment_days
        if days is None:
            return self.due_date, None
        if lang == "en":
            unit = "day" if days == 1 else "days"
            return self.due_date, f"Payable within {days} {unit} net."
        unit = "Tag" if days == 1 else "Tagen"
        return self.due_date, f"Zahlbar innerhalb von {days} {unit} ohne Abzug."


def read_invoice_dates(form, *, revision_type: str | None = None) -> tuple[InvoiceDates, list[dict]]:
    """Read each field once. Preview may use the values even while errors remain."""
    kind = form.get("doc_type", "380")
    issue = form.get("issue_date")
    due = form.get("due_date") or None
    start = form.get("service_start") or None
    end = form.get("service_end") or None
    reference = form.get("ref_date") or None

    issued, payable = _parse(issue), _parse(due)
    errors = period_errors("service", start, end)
    if not _canonical(issue, issued):
        errors.append(_error("issue_date"))
    # A submitted cancellation can hide a stale due date only if the archived
    # document type won't restore that date when assembling a revision.
    ignore_due = kind == "381" and revision_type in (None, "381")
    if due and not ignore_due and not _canonical(due, payable):
        errors.append(_error("due_date"))
    if reference and kind in ("381", "384") and not _canonical(reference, _parse(reference)):
        errors.append(_error("ref_date"))

    # A correction can retain a deadline earlier than its new issue date.
    # Keep that deadline without inventing a negative payment term.
    days = (payable - issued).days if issued and payable and payable >= issued else None
    return InvoiceDates(kind, issue, due, start, end, reference, days), errors
