"""Generate and publish an invoice from the reviewed editor snapshot."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import document_validation
import invoice_archive
from document_validation import DocumentValidation
from invoice_archive import ArchiveError
from invoice_core import xrechnung_missing
from invoice_identity import InvoiceIdentity
from invoice_validation import valid_seller_email
from zugferd import build_pdf, build_xml, render_html_pdf

logger = logging.getLogger("erechnung")


@dataclass
class InvalidInvoice(Exception):
    key: str
    field: str | None = None
    missing: tuple[str, ...] = ()


@dataclass
class ValidationFailed(Exception):
    checked: DocumentValidation
    archived_file: str | None = None


class EmbeddedXMLMismatch(Exception):
    """The PDF does not contain the exact XML that passed validation."""


class ReusedDocumentChanged(Exception):
    """The archived invoice changed before its check could be completed."""


@dataclass(frozen=True, kw_only=True)
class ArchiveTarget:
    """The issuer and publication guards bound under the editor's write lock."""
    issuer: str
    output: Path
    seller_file: Path
    lock_directory: Path
    expected_seller: dict | None
    expected_output_scope: str
    allow_inactive: bool = False
    correction_files: dict[str, str] | None = None
    revision: dict | None = None

    def publish(self, data: dict, pdf: bytes, xml: bytes, *, reuse_only: bool) -> dict:
        try:
            return invoice_archive.archive_invoice(
                dict(data, issuer_id=self.issuer), pdf, xml, self.output, self.seller_file,
                lock_directory=self.lock_directory, expected_seller=self.expected_seller,
                expected_output_scope=self.expected_output_scope, allow_inactive=self.allow_inactive,
                correction_files=self.correction_files, revision=self.revision, reuse_only=reuse_only,
            )
        except ArchiveError as exc:
            if exc.code == "cancel_cancellation":
                raise InvalidInvoice(exc.code, "ref_number") from exc
            raise
        except (OSError, ValueError) as exc:
            logger.exception("Invoice could not be archived")
            raise ArchiveError("archive_io", str(exc)) from exc


@dataclass(frozen=True, kw_only=True)
class ExportReceipt:
    filename: str
    xml_filename: str | None
    archive_revision: str
    reused: bool
    warnings: tuple[str, ...]
    validation_save_failed: bool


def check_requirements(data: dict, identity: InvoiceIdentity) -> None:
    """Check the assembled invoice before asking to change customer data."""
    if not data["items"]:
        raise InvalidInvoice("need_item", "description")
    invoice = data["invoice"]
    if invoice["tax_treatment"] in ("eu_reverse", "non_eu") and not data["buyer"].get("vat_id"):
        raise InvalidInvoice("need_buyer_vat", "buyer_vat_id")
    if reference_error := identity.reference_error():
        field, key = reference_error
        raise InvalidInvoice(key, field)
    # Revisions and adjustments for a retired issuer have read-only details.
    # A legacy contact cannot be corrected in either of those editors.
    editable = not identity.is_revision and data["seller"].get("_deleted") is not True
    if editable and not valid_seller_email(data["seller"].get("email", "")):
        raise InvalidInvoice("input_seller_email_invalid", "email")
    if invoice["profile"] == "xrechnung":
        missing = xrechnung_missing(data["seller"], data["buyer"])
        if missing:
            raise InvalidInvoice("need_xrechnung", missing=tuple(missing))


def _check_reused_document(path: Path, issuer: str, revision: str, generated_xml: bytes,
                           checked: DocumentValidation) -> DocumentValidation:
    """Only reuse the check if the original invoice contains the very same XML."""
    if (not revision or path.parent.is_symlink() or path.is_symlink() or not path.is_file()
            or invoice_archive.archive_row_revision(path, issuer) != revision):
        raise OSError("Archived invoice changed before validation")
    xml = document_validation.document_xml(path.read_bytes(), is_xml=path.suffix.lower() == ".xml", label=path.name)
    if xml != generated_xml:
        checked = document_validation.check_xml(xml, expected_profile=checked.expected_profile)
    if invoice_archive.archive_row_revision(path, issuer) != revision:
        raise OSError("Archived invoice changed during validation")
    return checked


def invoice_xml(data: dict) -> bytes:
    """Build the same XML for preview and export, with a localized input error."""
    from lxml.etree import XMLSyntaxError

    try:
        return build_xml(data)
    except (ValueError, XMLSyntaxError) as exc:
        # Keep library diagnostics and personal data out of the editor error.
        raise InvalidInvoice("input_xml_invalid") from exc


def export_invoice(data: dict, html: str, target: ArchiveTarget, *, reuse_only: bool) -> ExportReceipt:
    """Publish only after customer review, while the caller still holds the write lock."""
    profile = data["invoice"]["profile"]
    xml = invoice_xml(data)
    ruleset = document_validation.validation_ruleset()
    checked = document_validation.check_xml(xml, expected_profile=profile)
    if not checked.ok:
        raise ValidationFailed(checked)

    if profile == "xrechnung":
        # The standalone XML is the invoice. The PDF is a viewing copy.
        pdf = render_html_pdf(html)
    else:
        pdf = build_pdf(html, xml)
        if document_validation.document_xml(pdf, is_xml=False, label="export") != xml:
            raise EmbeddedXMLMismatch

    archived = target.publish(data, pdf, xml, reuse_only=reuse_only)
    filename = archived["filename"]
    xml_filename = str(Path(filename).with_suffix(".xml")) if profile == "xrechnung" else None
    document = target.output / (xml_filename or filename)
    validation_save_failed = False
    if archived["reused"]:
        try:
            checked = _check_reused_document(document, target.issuer, archived["archive_revision"], xml, checked)
        except OSError as exc:
            raise ReusedDocumentChanged from exc
        if not checked.ok:
            raise ValidationFailed(checked, document.name)
    else:
        raw = xml if xml_filename else pdf
        validation_save_failed = not document_validation.remember_validation(document, raw, ruleset, checked)

    return ExportReceipt(
        filename=filename, xml_filename=xml_filename, archive_revision=archived["archive_revision"],
        reused=archived["reused"], warnings=tuple((checked.sch or {}).get("warnings", [])),
        validation_save_failed=validation_save_failed,
    )
