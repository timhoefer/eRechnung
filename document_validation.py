"""Document checks shared by invoice export and archive/upload revalidation."""
from dataclasses import dataclass
from typing import Literal

from zugferd import PROFILE_GUIDELINES, validate_schematron, validate_xml_bytes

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
    Callers own PDF extraction, localization and storage.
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
