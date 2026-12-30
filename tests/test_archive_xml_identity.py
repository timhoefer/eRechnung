"""Archive rows, XML downloads and moves must agree on document identity."""
import json
from pathlib import Path

import pytest
from test_archive_action_revisions import archive_row
from test_csv_completeness import csv, issue
from test_issuer_profiles import SELLER, add_issuer
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app
import move_conflicts
from zugferd import extract_xml_from_pdf


@pytest.mark.parametrize("sidecar", ["foreign", "missing", "unreadable"])
def test_pdf_row_does_not_inherit_the_check_of_a_loose_xml(client, fast_generation, monkeypatch, sidecar):
    monkeypatch.setattr(app.document_validation, "validation_ruleset", lambda: "rules-1")
    other, folder = add_issuer(client)
    app._write_json(folder / "seller.json", dict(SELLER, name="Second Example"))
    foreign = issue(client, issuer=other, profile="en16931", buyer_name="Alpha")
    pdf = issue(client, issuer="default", profile="en16931", buyer_name="Beta")
    xml = pdf.with_suffix(".xml")
    xml.write_bytes(extract_xml_from_pdf(foreign.read_bytes()))
    pdf.write_bytes(b"broken")
    metadata = pdf.with_suffix(".json")
    if sidecar == "foreign":
        metadata.write_bytes(foreign.with_suffix(".json").read_bytes())
    elif sidecar == "missing":
        metadata.unlink()
    else:
        metadata.write_text("{")

    panel = "/settings/panel?issuer=default&year=all"
    assert client.post(panel, data={"filename": xml.name}).status_code == 200
    assert app.validation_status.read(xml, "rules-1")["state"] == "valid"
    row = archive_row(client, panel)
    assert pdf.name in row.get("data-view-url")
    assert not row.xpath('.//span[@class="arch-validation valid"]')
    assert row.xpath('.//form[@class="check-file-form"]/input/@value') == [pdf.name]
    assert client.get("/download/" + xml.name).status_code == 404


def uppercase_alias(xml, monkeypatch):
    upper = xml.rename(xml.with_suffix(".XML"))
    if not xml.exists():
        # Model a case-insensitive volume in Linux CI: both paths open the
        # same inode, but a directory listing contains only the uppercase name.
        xml.hardlink_to(upper)
        iterdir = Path.iterdir
        monkeypatch.setattr(Path, "iterdir", lambda path: (p for p in iterdir(path) if p != xml))
    assert xml.samefile(upper)
    return upper


@pytest.mark.parametrize("legacy", [True, False])
def test_xrechnung_xml_alias_keeps_verified_preview_and_download(client, fast_generation, monkeypatch, legacy):
    pdf = issue(client, profile="xrechnung")
    if legacy:
        metadata = pdf.with_suffix(".json")
        data = json.loads(metadata.read_bytes())
        data.pop("_archive")
        metadata.write_text(json.dumps(data))
    pdf.unlink()
    xml = pdf.with_suffix(".xml")
    upper = uppercase_alias(xml, monkeypatch)
    preview = archive_row(client, "/settings/panel?year=all").get("data-preview-url")
    assert upper.name in preview and client.get(preview).status_code == 200
    for path in (xml, upper):
        assert client.get("/download/" + path.name).data == xml.read_bytes()
    upper.write_bytes(b"not the original")
    assert client.get("/download/" + upper.name).status_code == 409


@pytest.mark.parametrize("changed", [True, False])
def test_move_checks_the_receipt_of_a_split_xrechnung_with_xml_alias(client, fast_generation, monkeypatch, changed):
    pdf = issue(client, profile="xrechnung")
    target = app.BASE / "output"
    target.mkdir(parents=True)
    xml = pdf.with_suffix(".xml")
    upper = uppercase_alias(xml.rename(target / xml.name), monkeypatch)
    if changed:
        upper.write_bytes(b"another invoice")
        assert app.set_data_dir("") == (False, "issuer_move_conflict")
        assert pdf.is_file() and upper.read_bytes() == b"another invoice"
    else:
        assert app.set_data_dir("") == (True, "data_dir_ok")
        assert csv(client).status_code == 200
        assert client.get("/download/" + upper.name).data == upper.read_bytes()


@pytest.mark.parametrize("language", ["de", "en"])
@pytest.mark.parametrize("incoming", [".json", ".pdf"])
def test_move_rejects_mixed_stem_aliases_before_copy(client, fast_generation, monkeypatch, language, incoming):
    def create(buyer):
        pdf = issue(client, buyer_name=buyer, language=language)
        return pdf if language == "en" else pdf.with_name(pdf.name.replace("Invoice_", "Rechnung_"))

    first = create("Beta")
    target = app.BASE / "output"
    target.mkdir(parents=True)
    outgoing = ".pdf" if incoming == ".json" else ".json"
    original = first.with_suffix(outgoing)
    renamed = original.rename(target / original.name.lower())
    first.with_suffix(incoming).unlink()
    app.save_seller(SELLER)
    second = create("Alpha")
    second.with_suffix(outgoing).unlink()
    kept = second.with_suffix(incoming)
    # Simulate the case-insensitive lookup on Linux with a single directory entry.
    alias = target / original.name
    if not alias.exists():
        alias.hardlink_to(renamed)
        iterdir = Path.iterdir
        monkeypatch.setattr(Path, "iterdir", lambda path: (p for p in iterdir(path) if p != alias))
    before = kept.read_bytes(), renamed.read_bytes()
    assert app.set_data_dir("") == (False, "issuer_move_conflict")
    assert (kept.read_bytes(), renamed.read_bytes()) == before
    assert not (target / kept.name).exists()


def test_move_stem_check_respects_actual_volume_and_issuer(tmp_path, monkeypatch):
    source = Path("output/Invoice_A.json")
    saved = Path("output/Invoice_a.pdf")
    (tmp_path / saved.parent).mkdir()
    (tmp_path / saved).write_bytes(b"one")
    alias = tmp_path / source.with_suffix(".pdf")
    if alias.exists():
        # Model a case-sensitive target even on the default macOS volume.
        original = Path.samefile

        def case_sensitive(path, other):
            if str(other) == str(alias):
                raise FileNotFoundError
            return original(path, other)

        monkeypatch.setattr(Path, "samefile", case_sensitive)
    assert not move_conflicts.stem_alias_conflict(tmp_path, {source}, {saved})
    assert not move_conflicts.stem_alias_conflict(tmp_path, {Path("issuers/other") / source}, {saved})


def test_move_stem_check_includes_history(tmp_path):
    history = Path("output/.versions/Invoice_A")
    document = Path("output/Invoice_a.pdf")
    (tmp_path / document.parent).mkdir()
    (tmp_path / document).write_bytes(b"one")
    alias = tmp_path / document.with_name("Invoice_A.pdf")
    if not alias.exists():
        alias.hardlink_to(tmp_path / document)
    assert move_conflicts.stem_alias_conflict(tmp_path, {history}, {document})


def test_distinct_uppercase_xml_is_not_an_alias(client, fast_generation, monkeypatch):
    pdf = issue(client, profile="xrechnung")
    xml = pdf.with_suffix(".xml")
    upper = xml.with_suffix(".XML")
    if upper.exists():
        # Exercise the separate-file case on case-insensitive hosts.
        samefile = Path.samefile
        monkeypatch.setattr(Path, "samefile", lambda p, q: False if p == xml and q == upper else samefile(p, q))
    else:
        upper.write_bytes(xml.read_bytes())
    assert client.get("/download/" + xml.name).status_code == 200
    assert client.get("/download/" + upper.name).status_code == 404
