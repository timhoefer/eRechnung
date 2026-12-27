"""Document checks shared by invoice export and archive/upload revalidation."""
from dataclasses import dataclass

from zugferd import PROFILE_GUIDELINES, validate_schematron, validate_xml_bytes


@dataclass
class DocumentValidation:
    xsd_ok: bool
    xsd_messages: list[str]
    sch: dict | None
    profile_mismatch: bool = False

    @property
    def ok(self) -> bool:
        return bool(self.xsd_ok and self.sch and self.sch['available']
                    and self.sch['ok'] and not self.sch.get('error') and not self.profile_mismatch)


def check_xml(xml: bytes | None, expected_profile: str | None = None) -> DocumentValidation:
    """Check actual XML bytes; callers own extraction, localization and storage."""
    if not xml:
        return DocumentValidation(False, ['Kein XML im PDF gefunden.'], None)
    xsd_ok, messages = validate_xml_bytes(xml)
    sch = validate_schematron(xml)
    mismatch = bool(xsd_ok and sch['available'] and not sch.get('error')
                    and expected_profile is not None
                    and sch.get('guideline') != PROFILE_GUIDELINES[expected_profile])
    return DocumentValidation(xsd_ok, messages, sch, mismatch)
