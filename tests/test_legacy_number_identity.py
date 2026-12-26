"""A differently cased receipt must not free a legacy invoice number."""
import errno
from pathlib import Path

import pytest
from helpers import export_invoice
from test_csv_completeness import issue
from test_issuer_profiles import FORM
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app
import invoice_archive as archive


def distinct_extension(monkeypatch, upper):
    """Model the missing lowercase sibling on a case-insensitive test volume."""
    lower = upper.with_suffix(".json")
    if lower.exists():
        stat = Path.stat

        def exact(path, *args, **kwargs):
            if path.parent == lower.parent and path.name == lower.name:
                raise FileNotFoundError(errno.ENOENT, "No such file", path)
            return stat(path, *args, **kwargs)

        monkeypatch.setattr(Path, "stat", exact)
    assert upper.is_file() and not lower.exists()


def test_unrelated_uppercase_receipt_cannot_free_legacy_number(client, fast_generation, monkeypatch):
    source = issue(client, buyer_name="Alpha")
    legacy = source.rename(source.with_stem(source.stem + " (2)"))
    source.with_suffix(".json").unlink()
    upper = legacy.with_suffix(".JSON")
    upper.write_bytes(archive.canonical({"invoice": {"number": "OTHER"}}))
    distinct_extension(monkeypatch, upper)

    assert archive.archived_number_files(app.OUTPUT_DIR, strict=True) == {
        FORM["number"]: [legacy.name], "OTHER": [upper.name],
    }
    assert export_invoice(client, data=dict(FORM, buyer_name="Beta")).status_code == 409
    assert archive.archive_documents(app.OUTPUT_DIR) == [legacy]


@pytest.mark.parametrize("stem", ["Rechnung_2026-001 (3)", "Invoice_2026-001", "Legacy"])
def test_matching_uppercase_receipt_counts_once(tmp_path, monkeypatch, stem):
    (tmp_path / (stem + ".xml")).write_bytes(b"legacy")
    upper = tmp_path / (stem + ".JsOn")
    upper.write_bytes(archive.canonical({"invoice": {"number": "2026-001"}}))
    distinct_extension(monkeypatch, upper)
    assert archive.archived_number_files(tmp_path, strict=True) == {"2026-001": [upper.name]}


def test_lowercase_receipt_still_identifies_renamed_document(tmp_path):
    doc = tmp_path / "Invoice_OLDER (2).pdf"
    doc.write_bytes(b"legacy")
    meta = doc.with_suffix(".json")
    meta.write_bytes(archive.canonical({"invoice": {"number": "ACTUAL"}}))
    assert archive.archived_number_files(tmp_path, strict=True) == {"ACTUAL": [meta.name]}
