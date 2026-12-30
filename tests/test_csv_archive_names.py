"""Full journals and repeated desktop exports must handle real archive filenames."""
import json
import os
from types import SimpleNamespace

import pytest
from helpers import export_invoice
from test_csv_completeness import csv, issue, warning
from test_issuer_profiles import FORM
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation
from test_legacy_number_identity import distinct_extension

import app
import invoice_archive


@pytest.mark.parametrize("suffix", [".JSON", ".JsOn"])
def test_full_journal_never_skips_a_legacy_invoice_with_mixed_case_metadata(
        client, fast_generation, monkeypatch, suffix):
    first = issue(client, buyer_name="First")
    second = issue(client, number="LEGACY", buyer_name="Second")
    legacy = second.rename(app.OUTPUT_DIR / "Legacy.pdf")
    lower = second.with_suffix(".json").rename(legacy.with_suffix(".json"))
    record = json.loads(lower.read_bytes())
    del record["_archive"]
    lower.write_bytes(invoice_archive.canonical(record))
    expected = csv(client)
    assert expected.status_code == 200 and b"First" in expected.data and b"Second" in expected.data
    assert not warning(client)
    upper = lower.rename(legacy.with_suffix(suffix))
    if lower.is_file():
        # A casing alias of the same regular file still works on macOS and Windows.
        assert csv(client).data == expected.data
        assert not warning(client)
    distinct_extension(monkeypatch, upper)
    assert "LEGACY" in invoice_archive.archived_numbers(app.OUTPUT_DIR, strict=True)
    for filters in ({}, {"issuer": "all"}, {"from": "2000-01-01"}):
        result = csv(client, **filters)
        assert result.status_code == 409 and upper.name in result.json["message"]
        assert "Content-Disposition" not in result.headers
    assert warning(client)
    assert csv(client, file=first.name).status_code == 200


@pytest.mark.parametrize("length", [239, 242])
def test_repeat_desktop_csv_for_long_number_keeps_previous_exports(client, monkeypatch, length):
    number = "Q" * length
    source = f"Invoice_{number}.pdf"
    assert export_invoice(client, data=dict(FORM, number=number)).status_code == 200
    expected = csv(client, file=source).data
    monkeypatch.setitem(app.app.config, "DESKTOP", True)
    monkeypatch.setattr(app, "sys", SimpleNamespace(platform="darwin"))
    revealed = []
    monkeypatch.setattr(app, "reveal_in_finder", lambda path: revealed.append(path) or True)
    for count in range(1, 4):
        response = csv(client, file=source)
        assert response.status_code == 200 and response.json["ok"]
        saved = app.OUTPUT_DIR / response.json["name"]
        assert saved == revealed[-1] and saved.read_bytes() == expected
        if count == 1:
            assert saved.name == f"Invoice_{number}.csv"
        elif length == 239:
            assert saved.name == f"Invoice_{number} ({count}).csv"
        assert len(os.fsencode(saved.name)) <= 255
    assert len(set(revealed)) == 3
    assert all(path.read_bytes() == expected for path in revealed)
    assert not list(app.OUTPUT_DIR.glob(".csv-stage-*"))


def test_numbered_csv_copy_respects_multibyte_name_limit(tmp_path):
    name = "名" * 83 + ".csv"
    original = invoice_archive.publish_csv(tmp_path, name, b"First")
    second = invoice_archive.publish_csv(tmp_path, name, b"Second")
    third = invoice_archive.publish_csv(tmp_path, name, b"Third")
    assert original.name == name
    assert [path.read_bytes() for path in (original, second, third)] == [b"First", b"Second", b"Third"]
    assert all(len(os.fsencode(path.name)) <= 255 for path in (second, third))
