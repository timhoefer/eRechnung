"""The archive selection and a full journal cover different sets of files."""
import csv
import io
import json

import pytest
from helpers import write_invoice_pdf
from lxml import html
from test_archive_selection import COMPANY, FILE, RETIRED, YEAR
from test_archive_selection import archive as archive


def _selection(client):
    page = html.fromstring(client.get(f"/settings/panel?issuer=all&year={YEAR}").data)
    candidates = json.loads(page.xpath("//script[@data-archive-candidates]/text()")[0])
    return page.get_element_by_id("archive-selection").get("action"), [
        [issuer, filename, revision] for issuer, filename, _, revision in candidates
    ]


def _rows(response):
    assert response.status_code == 200
    return list(csv.DictReader(io.StringIO(response.data.decode("utf-8-sig")), delimiter=";"))


@pytest.mark.parametrize("language,delimiter,column", [("de", ";", "Aussteller"), ("en", ",", "Issuer")])
@pytest.mark.parametrize("selection", [False, True])
def test_issuer_names_stay_distinct_after_csv_escaping(archive, language, delimiter, column, selection):
    client, folders = archive
    client.set_cookie("lang", language)
    # The second issuer's label is "=Company". Spreadsheet escaping adds
    # precisely the apostrophe that is already part of the first label.
    seller = folders["default"].parent / "seller.json"
    profile = json.loads(seller.read_bytes())
    seller.write_text(json.dumps({**profile, "profile_label": "'=Company"}))
    if selection:
        action, entries = _selection(client)
        response = client.post(action, json={"entries": entries})
    else:
        response = client.get("/export/csv?issuer=all")
    assert response.status_code == 200
    rows = list(csv.DictReader(io.StringIO(response.data.decode("utf-8-sig")), delimiter=delimiter))
    assert len(rows) == (3 if selection else 4)  # The full export includes OLD.
    customer = "Kunde" if language == "de" else "Customer"
    expected = {
        "Studio customer": "'=Company [default]",
        "'=Company customer": f"'=Company [{COMPANY}]",
        "Retired customer": f"Retired [{RETIRED}]",
    }
    if not selection:
        expected["Test Customer"] = "'=Company [default]"
    assert {row[customer]: row[column] for row in rows} == expected


def test_damaged_prior_year_blocks_date_range_but_not_explicit_selection(archive):
    client, folders = archive
    old = folders["default"] / "Rechnung_OLD.pdf"
    original = old.read_bytes()
    old.write_bytes(b"incomplete PDF")
    page = html.fromstring(client.get(f"/settings/panel?issuer=all&year={YEAR-1}").data)
    assert page.xpath("//p[@data-archive-csv-incomplete]/code/text()") == [old.name]
    assert page.xpath("//input[@data-archive-entry and @disabled]")
    assert json.loads(page.xpath("//script[@data-archive-candidates]/text()")[0]) == []

    action, entries = _selection(client)
    assert {(issuer, name) for issuer, name, _ in entries} == {
        ("default", FILE), (COMPANY, FILE), (RETIRED, FILE),
    }
    selected = _rows(client.post(action, json={"entries": entries}))
    assert len(selected) == 3
    assert {row["Aussteller"] for row in selected} == {"Studio", "'=Company", "Retired"}

    # A range export must verify the dates of excluded documents as well.
    params = {"issuer": "all", "from": f"{YEAR}-01-01", "to": f"{YEAR}-12-31"}
    blocked = client.get("/export/csv", query_string=params, headers={"X-Requested-With": "fetch"})
    assert blocked.status_code == 409
    assert old.name in blocked.json["message"]
    assert "Content-Disposition" not in blocked.headers
    old.write_bytes(original)
    restored = _rows(client.get("/export/csv", query_string=params))
    assert sorted(restored, key=lambda r: r["Aussteller"]) == sorted(selected, key=lambda r: r["Aussteller"])


def test_stale_duplicate_cannot_hide_behind_current_selection(archive):
    client, folders = archive
    action, entries = _selection(client)
    stale = next(entry for entry in entries if entry[0] == COMPANY)
    pdf = folders[COMPANY] / FILE
    sidecar = pdf.with_suffix(".json")
    data = json.loads(sidecar.read_bytes())
    data["buyer"]["name"] = "Updated buyer"
    sidecar.write_text(json.dumps(data))
    write_invoice_pdf(pdf)

    # The direct API can request current files by name. A subsequent UI
    # revision for the same file must still be checked before deduplication.
    current = [["default", FILE], [COMPANY, FILE]]
    blocked = client.post(action, json={"entries": [*current, stale]})
    assert blocked.status_code == 409
    assert FILE in blocked.json["message"]
    assert "Content-Disposition" not in blocked.headers

    _, refreshed = _selection(client)
    fresh = next(entry for entry in refreshed if entry[0] == COMPANY)
    assert stale[2] != fresh[2]
    rows = _rows(client.post(action, json={"entries": [*current, fresh]}))
    assert [(row["Aussteller"], row["Kunde"]) for row in rows] == [
        ("Studio", "Studio customer"), ("'=Company", "Updated buyer"),
    ]
