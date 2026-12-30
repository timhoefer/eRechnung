"""Archive and journal services work without a Flask request or an installed app."""
import csv
import io
import json

import pytest
from helpers import write_invoice_pdf

import archive_view
from invoice_documents import DisplaySummary
from invoice_journal import JournalConflict
from journal_export import InvalidSelection, JournalExport, Period

PROFILE = {"id": "default", "available": True, "deleted": False, "label": "Studio"}


def _entry(directory, number):
    document = directory / f"Rechnung_{number}.pdf"
    sidecar = document.with_suffix(".json")
    sidecar.write_text(json.dumps({
        "invoice": {"number": number, "issue_date": "2026-03-31"},
        "items": [{"quantity": "1", "unit_price": "100"}],
    }))
    write_invoice_pdf(document)
    summary = DisplaySummary(json.loads(sidecar.read_bytes()), _document_hashes=None)
    return archive_view.ArchiveEntry(document, PROFILE, summary, {"archive_revision": "displayed"})


def _page(entries, directory):
    return archive_view.page_context(
        entries, output_dir=lambda _: directory, ruleset=None, csv_problem="",
        year="2026", sort="number", page=1,
    )


def test_damaged_number_cannot_break_sorting_or_hide_other_invoices(tmp_path):
    entries = [_entry(tmp_path, number) for number in ("INV-002", "INV-10", "BAD")]
    entries[-1].summary["invoice"]["number"] = "INV-" + "9" * 5000
    page = _page(entries, tmp_path)
    damaged, large, small = page["archive"]
    assert damaged["document_conflict"] and not damaged["can_export"]
    assert page["archive_csv_problem"] == "Rechnung_BAD.pdf"
    assert [large["number"], small["number"]] == ["INV-10", "INV-002"]
    assert [c[1] for c in page["archive_candidates"]] == [large["filename"], small["filename"]]


def test_export_rechecks_the_file_even_when_a_display_amount_is_cached(tmp_path):
    directory = tmp_path / "output"
    directory.mkdir()
    (tmp_path / "seller.json").write_text('{"name": "Test Seller"}')
    entry = _entry(directory, "A")
    shown = _page([entry], directory)["archive"][0]
    assert shown["amount"] == 119
    journal = JournalExport(tmp_path, "default", lambda: [PROFILE], lambda _: directory)
    period = Period("2026-03-31", "2026-03-31")
    filename, content = journal.render(lang="en", period=period)
    assert filename == "invoices_2026-03-31_to_2026-03-31.csv"
    header, row = csv.reader(io.StringIO(content.decode("utf-8-sig")))
    assert row[header.index("Gross")] == "119.00"

    sidecar = entry.document.with_suffix(".json")
    changed = json.loads(sidecar.read_bytes())
    changed["items"][0]["unit_price"] = "11"
    sidecar.write_text(json.dumps(changed))
    with pytest.raises(JournalConflict) as exc:
        journal.render(lang="en", period=period)
    assert exc.value.filename == entry.document.name
    assert exc.value.reason == "mismatch"


def test_single_filename_requires_one_issuer(tmp_path):
    journal = JournalExport(tmp_path, None, lambda: [PROFILE], lambda _: tmp_path)
    with pytest.raises(InvalidSelection):
        journal.render(lang="de", period=Period(), only="Rechnung_A.pdf")
