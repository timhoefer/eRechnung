"""Recovery policy for writes under the caller's archive lock."""
from __future__ import annotations

from pathlib import Path

from invoice_archive import (
    RecoveryReview,
    pending_invoice_number,
    recover_archive,
)
from issuer_store import seller_revision


def pending_review(output: Path, profile: dict) -> str | None:
    """Only an interrupted export whose issuer details changed needs review."""
    return pending_invoice_number(output, changed_since=seller_revision(profile))


def before_write(output: Path, seller_file: Path, issuer: str, *, restoring: dict | None = None) -> None:
    # A profile retired by sync must first be active again before the
    # interrupted export can be reviewed. Reinstatement publishes nothing.
    if restoring is not None and pending_review(output, restoring):
        return
    recover_archive(output, seller_file, expected_issuer=issuer)


def before_export(output: Path, seller_file: Path, issuer: str, *,
                  expected_output_scope: str, confirm: RecoveryReview) -> str | None:
    """Return a reviewed invoice number only after publication succeeds."""
    approved_number: str | None = None

    def review(manifest: dict, record: dict, profile: dict) -> None:
        nonlocal approved_number
        confirm(manifest, record, profile)
        approved_number = manifest["number"]

    # Approval alone is not success. Linking a payload or updating the counter
    # can still fail, in which case the journal must stay available for retry.
    recover_archive(output, seller_file, expected_issuer=issuer, review=review,
                    expected_output_scope=expected_output_scope)
    return approved_number
