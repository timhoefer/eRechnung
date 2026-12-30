"""Complete journals must account for records absent from the archive picker."""
import errno
import json
from types import SimpleNamespace

import pytest
from helpers import export_invoice
from test_issuer_profiles import FORM, SELLER, add_issuer
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app as m
import invoice_archive
import invoice_journal
from zugferd import extract_xml_from_pdf

pytestmark = pytest.mark.usefixtures("fast_generation")


def issue(client, **changes):
    form = dict(FORM, **changes)
    assert export_invoice(client, data=form).status_code == 200
    return m.issuer_output_dir(form.get("issuer", "default")) / f"Invoice_{form['number']}.pdf"


def csv(client, **filters):
    return client.get("/export/csv", query_string=filters, headers={"X-Requested-With": "fetch"})


def warning(client, **filters):
    result = client.get("/settings/panel", query_string=filters)
    assert result.status_code == 200
    return b"data-archive-csv-incomplete" in result.data


@pytest.mark.parametrize("legacy", [False, True])
def test_orphan_blocks_complete_journal_but_allows_explicit_selection(client, legacy):
    removed = issue(client)
    kept = issue(client, number="INV-SECOND")
    assert not warning(client)
    removed.unlink()
    if legacy:
        removed.with_suffix(".json").rename(removed.parent / "legacy.json")
    assert warning(client)
    for filters in ({}, {"from": "2099-01-01"}, {"issuer": "all"}):
        result = csv(client, **filters)
        assert result.status_code == 409 and ".json" in result.json["message"]
    assert csv(client, file=kept.name).status_code == 200
    assert client.post("/export/csv", json={"entries": [["default", kept.name]]}).status_code == 200


@pytest.mark.parametrize("missing", [False, True])
def test_unavailable_issuer_only_blocks_affected_journal(client, missing):
    issue(client)
    other, directory = add_issuer(client)
    profile = directory / "seller.json"
    profile.write_text(json.dumps(dict(SELLER, name="Second Example")))
    issue(client, issuer=other, number="INV-SECOND")
    assert csv(client, issuer="all").status_code == 200
    if missing:
        profile.unlink()
    else:
        profile.write_text("{")
    result = csv(client, issuer="all")
    assert result.status_code == 409 and other in result.json["message"]
    assert warning(client, issuer="all")
    assert other.encode() in client.get("/settings/panel?issuer=all").data
    assert not warning(client, issuer="default")
    assert csv(client, issuer="default").status_code == 200


def test_missing_additional_output_warns_only_for_affected_issuer(client):
    other, directory = add_issuer(client)
    assert csv(client, issuer="all").status_code == 200 and not warning(client, issuer=other)
    (directory / "output").rmdir()
    for issuer in ("all", other):
        assert warning(client, issuer=issuer)
        assert csv(client, issuer=issuer, **{"from": "2000-01-01"}).status_code == 409
    assert not warning(client, issuer="default")
    assert csv(client, issuer="default").status_code == 200
    (directory / "output").mkdir()
    assert not warning(client, issuer="all")
    assert csv(client, issuer=other).status_code == 200


def test_failed_new_issuer_does_not_break_csv_for_existing_issuers(client, monkeypatch):
    issue(client)
    add_issuer(client)
    before = csv(client, issuer="all")
    assert before.status_code == 200
    existing = set((m.DATA_DIR / "issuers").iterdir())

    def full(*args):
        raise OSError(errno.ENOSPC, "disk full")

    with monkeypatch.context() as patch:
        patch.setattr(m, "_write_json", full)
        with pytest.raises(OSError, match="disk full"):
            m._create_issuer({"country": "DE", "profile_label": "Failed"})
    assert set((m.DATA_DIR / "issuers").iterdir()) == existing
    response = csv(client, issuer="all")
    assert response.status_code == 200 and response.data == before.data
    assert not warning(client, issuer="all")


@pytest.mark.parametrize("change", ["document", "linked", "replaced"])
def test_failed_new_issuer_preserves_synchronized_data(client, tmp_path, monkeypatch, change):
    outside = tmp_path / "elsewhere"
    output = outside / "output"
    output.mkdir(parents=True)

    def sync_then_fail(path, data):
        directory = path.parent
        if change != "document":
            directory.rename(tmp_path / "moved")
            if change == "linked":
                directory.symlink_to(outside, target_is_directory=True)
            else:
                (directory / "output").mkdir(parents=True)
        else:
            (directory / "output" / "Invoice_1.pdf").write_bytes(b"synced")
        raise OSError(errno.ENOSPC, "disk full")

    with monkeypatch.context() as patch:
        patch.setattr(m, "_write_json", sync_then_fail)
        with pytest.raises(OSError, match="disk full"):
            m._create_issuer({"country": "DE", "profile_label": "Failed"})
    profile, = (m.DATA_DIR / "issuers").iterdir()
    if change == "linked":
        assert profile.is_symlink() and output.is_dir()
    elif change == "replaced":
        assert (profile / "output").is_dir()
    else:
        assert (profile / "output" / "Invoice_1.pdf").read_bytes() == b"synced"
    assert csv(client, issuer="all").status_code == 409


@pytest.mark.parametrize("language", ["de", "en"])
def test_csv_browser_error_must_not_reread_damaged_profile(client, language):
    issue(client)
    client.set_cookie("lang", language)
    m.SELLER_FILE.write_text("{")
    result = csv(client, issuer="all")
    assert result.status_code == 409 and "seller.json" in result.json["message"]
    page = client.get("/export/csv?issuer=all")
    assert page.status_code == 409 and page.mimetype == "text/html"
    assert result.json["message"] in page.text
    assert m.SELLER_FILE.read_text() == "{"


def test_csv_rejects_malformed_issuer_label(client):
    issue(client)
    other, directory = add_issuer(client)
    profile = directory / "seller.json"
    m._write_json(profile, dict(SELLER, name="Example Issuer B"))
    issue(client, issuer=other)
    m._write_json(profile, dict(SELLER, name="Example Issuer B", profile_label=["Invalid label"]))
    assert client.get("/", query_string={"issuer": other}).status_code == 409
    result = csv(client, issuer="all")
    assert result.status_code == 409 and other in result.json["message"]
    assert warning(client, issuer="all")
    assert not warning(client, issuer="default")
    assert csv(client, issuer="default").status_code == 200


def test_foreign_files_skipped_and_pending_archive_retained(client):
    issue(client)
    (m.OUTPUT_DIR / "foreign.pdf").write_bytes(b"other document")
    (m.OUTPUT_DIR / "settings.json").write_text('{"label":"other"}')
    assert csv(client).status_code == 200 and not warning(client)
    pending = m.OUTPUT_DIR / ".archive-pending"
    pending.mkdir()
    staged = pending / "Invoice_1.pdf"
    staged.write_bytes(b"pending")
    assert csv(client).status_code == 409 and warning(client)
    assert staged.read_bytes() == b"pending"


@pytest.mark.parametrize("legacy", [False, True])
def test_standalone_xml_cannot_replace_missing_zugferd_pdf(client, legacy):
    pdf = issue(client)
    xml = pdf.with_suffix(".xml")
    xml.write_bytes(extract_xml_from_pdf(pdf.read_bytes()))
    if legacy:
        sidecar = pdf.with_suffix(".json")
        data = json.loads(sidecar.read_bytes())
        data.pop("_archive")
        sidecar.write_text(json.dumps(data))
    assert csv(client).status_code == 200
    pdf.unlink()
    assert warning(client)
    assert csv(client).status_code == 409
    assert csv(client, file=xml.name).status_code == 409
    assert client.post("/export/csv", json={"entries": [["default", xml.name]]}).status_code == 409


@pytest.mark.parametrize("filters", [
    {"from": "2026-2-01"}, {"to": "2026-04-31"}, {"from": "2026-03-01", "to": "2026-02-01"},
    {"from": "20260101"}, {"to": "2026-W01-1"}, {"from": ["2026-01-01", "2026-01-02"]},
])
def test_invalid_ranges_rejected_before_inventory(client, monkeypatch, filters):
    monkeypatch.setattr(invoice_archive, "archive_documents", lambda _: pytest.fail("archive should not be read"))
    result = csv(client, **filters)
    assert result.status_code == 400 and result.json["message"] and "Content-Disposition" not in result.headers


def test_desktop_failed_write_cleans_own_temporary_file(client, monkeypatch):
    issue(client)
    monkeypatch.setitem(m.app.config, "DESKTOP", True)
    monkeypatch.setattr(m, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(m, "reveal_in_finder", lambda _: pytest.fail("must not reveal a failed export"))
    earlier = m.OUTPUT_DIR / "rechnungen.csv"
    earlier.write_bytes(b"existing")
    before = set(m.OUTPUT_DIR.iterdir())

    def disk_full(path, data):
        path.write_bytes(data[:12])
        raise OSError("disk full")

    monkeypatch.setattr(invoice_archive, "_write", disk_full)
    result = csv(client)
    assert result.status_code == 500 and not result.json["ok"]
    assert set(m.OUTPUT_DIR.iterdir()) == before and earlier.read_bytes() == b"existing"


def staged_invoice(client, **changes):
    """Keep a valid PDF and matching sidecar outside the live archive until sync."""
    pdf = issue(client, **changes)
    bundle = {p: p.read_bytes() for p in (pdf, pdf.with_suffix(".json"))}
    for path in bundle:
        path.unlink()
    return bundle


def sync(bundle):
    for path, data in bundle.items():
        temporary = path.with_suffix(".sync")
        temporary.write_bytes(data)
        temporary.replace(path)


def sync_after_read(monkeypatch, trigger, change):
    verify = invoice_journal.verify_csv_source
    checked = []

    def after_read(document, *args):
        result = verify(document, *args)
        checked.append(document)
        if document == trigger:
            change()
        return result

    monkeypatch.setattr(invoice_journal, "verify_csv_source", after_read)
    return checked


@pytest.mark.parametrize("change", ["new", "orphan", "pending", "missing_issuer", "renamed_issuer", "legacy"])
def test_full_csv_inventory_changes(client, monkeypatch, change):
    extra = staged_invoice(client, number="INV-ADDED")
    first = issue(client, buyer_name="Alpha")
    if change == "legacy":
        # A legacy document without metadata is ignored until its sidecar arrives.
        (m.OUTPUT_DIR / "legacy.pdf").write_bytes(next(raw for p, raw in extra.items() if p.suffix == ".pdf"))

    def synchronize():
        if change == "new":
            sync(extra)
        elif change == "orphan":
            sync({p: raw for p, raw in extra.items() if p.suffix == ".json"})
        elif change == "pending":
            pending = m.OUTPUT_DIR / ".archive-pending"
            pending.mkdir()
            (pending / "Invoice_PENDING.pdf").write_bytes(b"pending")
        elif change == "missing_issuer":
            m.SELLER_FILE.unlink()
        elif change == "renamed_issuer":
            m._write_json(m.SELLER_FILE, dict(SELLER, profile_label="New label"))
        else:
            sync({p.with_name("legacy.json"): raw for p, raw in extra.items() if p.suffix == ".json"})

    checked = sync_after_read(monkeypatch, first, synchronize)
    response = csv(client, issuer="all")
    assert first in checked
    assert response.status_code == 409 and "Content-Disposition" not in response.headers


@pytest.mark.parametrize("filters", [{}, {"from": "2000-01-01"}])
def test_csv_never_combines_incompatible_snapshots(client, monkeypatch, filters):
    added = staged_invoice(client, number="INV-C")
    replacement = staged_invoice(client, number="INV-B", buyer_name="New B")
    issue(client, number="INV-B", buyer_name="Old B")
    first = issue(client, number="INV-A")

    def synchronize():
        sync(added)
        sync(replacement)  # There was never an archive containing the new B without C.

    checked = sync_after_read(monkeypatch, first, synchronize)
    response = csv(client, issuer="all", **filters)
    assert checked[0] == first
    assert response.status_code == 409 and "Content-Disposition" not in response.headers


@pytest.mark.parametrize("scope", ["file", "selection", "one_issuer"])
def test_unrelated_sync_does_not_block_partial_csv(client, monkeypatch, scope):
    extra = staged_invoice(client, number="INV-ADDED")
    first = issue(client)
    if scope == "one_issuer":
        _, directory = add_issuer(client)

    def synchronize():
        if scope == "one_issuer":
            (directory / "seller.json").unlink()
        else:
            sync(extra)

    checked = sync_after_read(monkeypatch, first, synchronize)
    if scope == "selection":
        response = client.post("/export/csv?issuer=all", json={"entries": [["default", first.name]]})
    elif scope == "file":
        response = csv(client, file=first.name)
    else:
        response = csv(client, issuer="default")
    assert checked == [first]
    assert response.status_code == 200 and FORM["number"] in response.text and "INV-ADDED" not in response.text
