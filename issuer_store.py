"""Shared issuer identities and paths; no Flask import or filesystem writes."""
import hashlib
import json
import re
from itertools import pairwise
from pathlib import Path, PurePath

from seller_legal import LEGAL_FIELDS

_ISSUER_ID = re.compile(r"[a-f0-9]{32}")
ACCOUNT_FIELDS = ("iban", "bic", "bank_name", "account_name", "account_number", "routing", "swift")
SELLER_FIELDS = (
    "profile_label", "name", "subtitle", "address_line", "postcode", "city", "country", "vat_id",
    *LEGAL_FIELDS,
    "tax_number", "email", "phone", "web", "bank_kind", *ACCOUNT_FIELDS,
)


def clean_account_identifier(field: str, value: str) -> str:
    """Drop pasted BOMs from IBANs. Preserve nonblank proprietary IDs verbatim."""
    visible = value.replace("\ufeff", "").strip()
    if field == "account_number" and visible:
        return value
    return visible


def valid_seller(seller: object) -> bool:
    """Check the stored profile and counter before displaying or updating them."""
    def valid_text(record, fields):
        # Older profiles may omit optional fields or store null. Never coerce
        # numeric account identifiers that may already have lost leading zeros.
        return all(record.get(key) is None or isinstance(record[key], str) for key in fields)

    return (isinstance(seller, dict) and valid_text(seller, (*SELLER_FIELDS, "logo"))
            and isinstance(seller.get("last_invoice_number", ""), str)
            and isinstance(seller.get("accounts", []), list)
            and all(isinstance(a, dict) and valid_text(a, ("kind", *ACCOUNT_FIELDS))
                    for a in seller.get("accounts", [])))


class IssuerError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def is_issuer_subfolder(resolved: PurePath) -> bool:
    """Reserve the profile tree even on case-insensitive or partially synced volumes."""
    parts = resolved.parts
    # pathlib folds the server and share into one anchor for both UNC forms.
    # Only the share can be a profile's parent, never a server or device prefix.
    server, _, share = resolved.drive.rpartition("\\")
    if server.startswith("\\\\") and server not in (r"\\?", r"\\."):
        parts = (share, *parts[1:])
    return any(parent.casefold() == "issuers" and _ISSUER_ID.fullmatch(child.casefold())
               for parent, child in pairwise(parts))


def issuer_directory(root: Path, issuer: str) -> Path:
    if issuer != "default" and not _ISSUER_ID.fullmatch(issuer):
        raise IssuerError("invalid_issuer", "Select an existing issuer profile.")
    directory = root if issuer == "default" else root / "issuers" / issuer
    if ((issuer != "default" and ((root / "issuers").is_symlink() or directory.is_symlink()))
            or (directory / "seller.json").is_symlink() or (directory / "output").is_symlink()):
        raise IssuerError("linked_issuer", "Linked issuer data is not supported.")
    # The root profile may be empty during the app's initial setup.
    if issuer != "default" and not (directory / "seller.json").is_file():
        raise IssuerError("unknown_issuer", "This issuer no longer exists; select an existing profile.")
    return directory


def issuer_profiles(root: Path) -> list[dict]:
    ids = ["default"]
    additional = root / "issuers"
    if additional.is_dir() and not additional.is_symlink():
        ids += sorted(p.name for p in additional.iterdir()
                      if _ISSUER_ID.fullmatch(p.name) and p.is_dir() and not p.is_symlink()
                      and (p / "seller.json").exists())
    profiles = []
    for issuer in ids:
        path = (root if issuer == "default" else additional / issuer) / "seller.json"
        if path.is_symlink():
            continue
        try:
            issuer_directory(root, issuer)
            seller = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
            if not valid_seller(seller):
                raise ValueError("Invalid issuer data")
            profiles.append({"id": issuer, "label": seller.get("profile_label") or seller.get("name") or "",
                             "name": seller.get("name") or "", "deleted": seller.get("_deleted") is True,
                             "available": path.is_file()})
        except (OSError, ValueError):
            profiles.append({"id": issuer, "label": "", "name": "", "deleted": False, "available": False})
    return profiles


def archive_profiles(profiles: list[dict], issuer: str | None) -> dict[str, dict]:
    """Available archives in scope, including retired issuers. None selects all."""
    return {p["id"]: p for p in profiles if p["available"] and (issuer is None or issuer == p["id"])}


def default_issuer(root: Path, profiles: list[dict]) -> str:
    try:
        preference = json.loads((root / "issuer_preferences.json").read_text(encoding="utf-8"))
        preferred = preference.get("default_issuer") if isinstance(preference, dict) else None
    except (OSError, ValueError):
        preferred = None
    return next((p["id"] for p in profiles if p["id"] == preferred), profiles[0]["id"] if profiles else "default")


class ScopeUnavailable(OSError):
    """The selected folder disappeared or became unreadable during a request."""


def issuer_scope(root: Path) -> str:
    """Keep edits bound to the same directories even if a mount path is reused."""
    try:
        digest = hashlib.sha256(str(root.resolve()).encode())
        for directory in (root, root / "output"):
            info = directory.stat()
            digest.update(f"\0{info.st_dev}:{info.st_ino}".encode())
    except OSError as exc:
        raise ScopeUnavailable("Cannot identify the selected archive") from exc
    return digest.hexdigest()[:16]


def seller_revision(seller: dict) -> str:
    fields = {key: value for key, value in seller.items() if key != "last_invoice_number"}
    return hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
