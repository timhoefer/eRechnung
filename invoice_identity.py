"""Resolve the number, type and original invoice reference before rendering."""
from __future__ import annotations

from dataclasses import dataclass

DOCUMENT_TYPES = ("380", "381", "384", "386")
REFERENCE_TYPES = ("381", "384")


@dataclass(frozen=True, slots=True)
class InvoiceIdentity:
    """Resolved document fields plus the submitted values needed for validation."""
    number: str | None
    doc_type: str
    ref_number: str | None
    ref_date: str | None
    submitted_type: str
    ref_date_to_check: str | None
    is_revision: bool

    def invoice_fields(self) -> dict[str, str | None]:
        """Only resolved fields belong in editor defaults and archived documents."""
        return {
            "number": self.number, "doc_type": self.doc_type,
            "ref_number": self.ref_number, "ref_date": self.ref_date,
        }

    @property
    def valid_type(self) -> bool:
        return self.submitted_type in DOCUMENT_TYPES and self.doc_type in DOCUMENT_TYPES

    @property
    def ignore_due_date(self) -> bool:
        # A stale hidden date can only be ignored if the final document also
        # cancels the invoice. An archived revision may restore another type.
        return self.submitted_type == self.doc_type == "381"

    def reference_error(self) -> tuple[str, str] | None:
        """Check BT-25 at export, after the item and buyer checks."""
        if self.doc_type in REFERENCE_TYPES:
            if not self.ref_number:
                return "ref_number", "need_ref"
            if not self.is_revision and self.number == self.ref_number:
                return "number", "self_ref"
        return None


def read_invoice_identity(form, *, revision: dict | None = None,
                          correction: tuple[str, dict] | None = None, sample: bool = False) -> InvoiceIdentity:
    """Only the caller supplies verified archive records and designer sample mode."""
    submitted_type = form.get("doc_type", "380")
    submitted_date = form.get("ref_date") or None
    if revision is not None:
        # A revision keeps all four fields, including legacy references.
        number = revision.get("number") or None
        kind = revision.get("doc_type") or "380"
        reference = revision.get("ref_number") or None
        reference_date = revision.get("ref_date") or None
    else:
        number = form.get("number", "").strip()
        if correction is not None:
            kind, original = correction
            reference = original["number"]
            reference_date = original.get("issue_date")
        else:
            kind = submitted_type
            show = kind in REFERENCE_TYPES or sample
            reference = (form.get("ref_number", "").strip() or None) if show else None
            reference_date = submitted_date if show else None
    return InvoiceIdentity(
        number=number, doc_type=kind, ref_number=reference, ref_date=reference_date,
        submitted_type=submitted_type, is_revision=revision is not None,
        ref_date_to_check=submitted_date if submitted_type in REFERENCE_TYPES else None,
    )
