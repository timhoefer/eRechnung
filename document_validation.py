"""Document checks shared by invoice export and archive/upload revalidation."""
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import validation_status
from zugferd import (
    PROFILE_GUIDELINES,
    extract_xml_from_pdf,
    validate_schematron,
    validate_xml_bytes,
    validation_ruleset,
)

logger = logging.getLogger("erechnung")

ValidationState = Literal["valid", "invalid", "unavailable"]


@dataclass(frozen=True, kw_only=True)
class DocumentValidation:
    state: ValidationState
    expected_profile: str | None
    xsd_ok: bool
    xsd_messages: list[str]
    sch: dict | None
    profile_mismatch: bool = False
    missing_xml: bool = False

    @property
    def ok(self) -> bool:
        return self.state == "valid"


def check_xml(xml: bytes | None, *, expected_profile: str | None) -> DocumentValidation:
    """Decide once for export, display and saved receipts.

    Pass None explicitly for uploads and legacy files without a known profile.
    Callers decide which document to check and whether to save the result.
    """
    if not xml:
        return DocumentValidation(state="invalid", expected_profile=expected_profile, xsd_ok=False,
                                  xsd_messages=[], sch=None, missing_xml=True)

    xsd_ok, messages = validate_xml_bytes(xml)
    sch = validate_schematron(xml)
    profile_mismatch = False
    state: ValidationState
    if not xsd_ok:
        state = "invalid"
    elif not sch or not sch["available"] or sch.get("error"):
        state = "unavailable"
    else:
        if expected_profile is not None:
            profile_mismatch = sch.get("guideline") != PROFILE_GUIDELINES[expected_profile]
        state = "valid" if sch["ok"] and not profile_mismatch else "invalid"

    return DocumentValidation(
        state=state,
        expected_profile=expected_profile,
        xsd_ok=xsd_ok,
        xsd_messages=messages,
        sch=sch,
        profile_mismatch=profile_mismatch,
    )


def document_xml(raw: bytes, *, is_xml: bool, label: str) -> bytes | None:
    if is_xml:
        return raw
    try:
        return extract_xml_from_pdf(raw)
    except Exception:  # A damaged PDF must fail validation without crashing the request.
        logger.warning("extract_xml_from_pdf failed for %s", label, exc_info=True)
        return None


def remember_validation(path: Path, raw: bytes, ruleset: str | None,
                         checked: DocumentValidation) -> bool:
    if not ruleset or ruleset != validation_ruleset():
        return False  # Rules changed during the check, or their version is unavailable.
    try:
        return validation_status.save(path, raw, ruleset, checked.state, checked.expected_profile)
    except OSError:
        # A disposable receipt must not turn a successful invoice into a failure.
        validation_status.remember_unsaved(path, raw, ruleset, checked.state, checked.expected_profile)
        logger.warning("Could not save validation status for %s", path.name, exc_info=True)
        return False
