"""Text rules shared by saved designs and editable invoices."""
import re


def read_closing_note(value: str) -> tuple[str, bool]:
    """Keep the normalized text for previews even when it cannot be saved."""
    note = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    valid = (
        len(note) <= 500
        and len(note.splitlines()) <= 6
        and not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", note)
    )
    return note, valid
