import json
from pathlib import Path

import pytest
from helpers import export_invoice
from test_archive_action_revisions import archive_row
from test_invoice_revisions import SOURCE, begin, files, save
from test_issuer_profiles import FORM
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app
import invoice_revisions as revisions


@pytest.mark.parametrize("operation", ["retry", "edit"])
@pytest.mark.parametrize("matching", [False, True])
def test_revised_invoice_and_history(client, fast_generation, tmp_path, matching, operation):
    out = app.OUTPUT_DIR
    pdf = out / SOURCE
    sidecar = pdf.with_suffix(".json")
    history = out / ".versions"
    beta = dict(FORM, buyer_name="Beta")
    assert export_invoice(client, data=beta).status_code == 200
    assert save(client, begin(client), buyer_name="Beta", description="Beta 2").status_code == 200
    if not matching:
        # Two separate copies of the archive have revised different invoices
        # under the same number. Only Beta's active files arrive in Alpha's copy.
        for path in (pdf, sidecar, history):
            path.rename(tmp_path / path.name)
        assert export_invoice(client, data=dict(FORM, buyer_name="Alpha")).status_code == 200
        assert save(client, begin(client), buyer_name="Alpha", description="Alpha 2").status_code == 200
        for path in (pdf, sidecar):
            (tmp_path / path.name).replace(path)
    before = files(out)
    row = archive_row(client)
    assert bool(row.xpath(".//a[@data-archive-history]")) == matching
    assert bool(row.xpath(".//form[@class='archive-revise-form']")) == matching
    if operation == "retry":
        response = export_invoice(client, data=dict(beta, description="Beta 2"))
    elif matching:
        response = save(client, begin(client), buyer_name="Beta", description="Beta 3")
    else:
        response = client.post(
            "/archive/revise", data={"filename": SOURCE}, headers={"X-Requested-With": "fetch"}
        )
    assert response.status_code == (200 if matching else 409)
    if not matching:
        assert files(out) == before


@pytest.mark.parametrize("language", ["en", "de"])
def test_available_predecessor(client, fast_generation, tmp_path, language):
    client.set_cookie("lang", language)
    assert export_invoice(client, data=FORM).status_code == 200
    assert save(client, begin(client), description="Second").status_code == 200
    oldest, = revisions.versions(app.OUTPUT_DIR, SOURCE)
    expected = (app.OUTPUT_DIR / SOURCE).read_bytes()
    assert save(client, begin(client), description="Third").status_code == 200
    recent, = [r for r in revisions.versions(app.OUTPUT_DIR, SOURCE) if r != oldest]
    versions = f"/archive/versions/{SOURCE}"
    url = f"{versions}/{recent['id']}/pdf"
    assert client.get(url).data == expected
    folder = app.OUTPUT_DIR / ".versions" / Path(SOURCE).stem
    (folder / oldest["id"]).rename(tmp_path / "offline")
    assert client.get(f"{versions}/{oldest['id']}/pdf").status_code == 404
    response = client.get(url)
    assert response.status_code == 200 and response.data == expected
    page = client.get(versions)
    warning = app.translate(language)["revision_history_incomplete"]
    assert page.status_code == 200 and warning in page.text
    assert recent["id"] in page.text and oldest["id"] not in page.text
    (tmp_path / "offline").rename(folder / oldest["id"])
    restored = client.get(versions)
    assert oldest["id"] in restored.text and warning not in restored.text


@pytest.mark.parametrize("damage", ["profile", "missing_pdf", "alternate"])
def test_unusable_backup_disables_edit_without_breaking_archive(client, fast_generation, tmp_path, damage):
    assert export_invoice(client, data=FORM).status_code == 200
    assert save(client, begin(client), description="Second").status_code == 200
    output = app.OUTPUT_DIR
    record, = revisions.versions(output, SOURCE)
    directory = output / ".versions" / Path(SOURCE).stem / record["id"]
    if damage == "profile":
        sidecar = directory / Path(SOURCE).with_suffix(".json")
        previous = json.loads(sidecar.read_bytes())
        previous["invoice"]["profile"] = []
        sidecar.write_text(json.dumps(previous), encoding="utf-8")
    elif damage == "missing_pdf":
        (directory / SOURCE).rename(tmp_path / "offline.pdf")
    else:
        (output / ".versions" / ("Rechnung_" + FORM["number"])).mkdir()
    row = archive_row(client)
    assert not row.xpath(".//form[@class='archive-revise-form']")
    assert bool(row.xpath(".//a[@data-archive-history]")) == (damage == "alternate")
    assert client.post("/archive/revise", data={"filename": SOURCE},
                       headers={"X-Requested-With": "fetch"}).status_code == 409


@pytest.mark.parametrize("missing", ["directory", "pdf"])
def test_revision_requires_the_published_backup(client, fast_generation, tmp_path, monkeypatch, missing):
    assert export_invoice(client, data=FORM).status_code == 200
    assert save(client, begin(client), description="Second").status_code == 200
    editor = begin(client)
    pdf = app.OUTPUT_DIR / SOURCE
    initial = pdf.read_bytes()
    sidecar = pdf.with_suffix(".json")
    rename = revisions._rename_exclusive

    def backup_path():
        version = json.loads(sidecar.read_bytes())["_archive"]["revision_id"]
        directory = pdf.parent / ".versions" / pdf.stem / version
        return directory if missing == "directory" else directory / SOURCE

    def sync_after_sidecar(src, dst):
        rename(src, dst)
        if dst == sidecar:
            backup_path().rename(tmp_path / "offline")

    with monkeypatch.context() as patch:
        patch.setattr(revisions, "_rename_exclusive", sync_after_sidecar)
        assert save(client, editor, description="Third").status_code == 409
    assert pdf.read_bytes() == initial and (pdf.parent / ".archive-pending").is_dir()
    assert client.get(editor).status_code == 409
    (tmp_path / "offline").rename(backup_path())
    assert save(client, editor, description="Third").status_code == 200
    assert len(revisions.versions(pdf.parent, SOURCE)) == 2


@pytest.mark.parametrize("conflict", ["version", "alternate", "xml"])
@pytest.mark.parametrize("published", [False, True])
def test_sync_while_hashing_an_older_pdf(client, fast_generation, monkeypatch, conflict, published):
    assert export_invoice(client, data=FORM).status_code == 200
    assert save(client, begin(client), description="Second").status_code == 200
    pdf = app.OUTPUT_DIR / SOURCE
    initial = pdf.read_bytes()
    folder = pdf.parent / ".versions" / pdf.stem
    first, = revisions.versions(pdf.parent, SOURCE)
    backup = folder / first["id"] / SOURCE
    new_path = {"version": folder / ("a" * 32),
                "alternate": folder.parent / ("Rechnung_" + FORM["number"]),
                "xml": pdf.with_suffix(".xml")}[conflict]
    read = Path.read_bytes

    def sync_during_read(path):
        if path == backup and not new_path.exists() and pdf.exists() == published:
            if not published or read(pdf) != initial:
                if conflict == "xml":
                    new_path.write_bytes(b"Unrelated")
                else:
                    new_path.mkdir()
        return read(path)

    editor = begin(client)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", sync_during_read)
        assert save(client, editor, description="Third").status_code == 409
    assert new_path.exists() and (pdf.parent / ".archive-pending").is_dir()
    assert (pdf.read_bytes() != initial) == published
    if conflict == "xml":
        new_path.unlink()
    else:
        new_path.rmdir()
    assert save(client, editor, description="Third").status_code == 200
    assert not (pdf.parent / ".archive-pending").exists()


@pytest.mark.parametrize("arrival", ["during_save", "before_recovery", "no_conflict"])
def test_history_during_revision(client, fast_generation, monkeypatch, arrival):
    assert export_invoice(client, data=FORM).status_code == 200
    pdf = app.OUTPUT_DIR / SOURCE
    initial = pdf.read_bytes()
    pending = pdf.parent / ".archive-pending"
    conflict = pdf.parent / ".versions" / ("Rechnung_" + FORM["number"])
    displace = revisions._displace
    rename = revisions._rename_exclusive

    def interrupt(src, checksum):
        if src == pdf:
            raise OSError("Offline")
        displace(src, checksum)

    def sync_after_sidecar(src, dst):
        rename(src, dst)
        if dst == pdf.with_suffix(".json"):
            conflict.mkdir(parents=True)

    editor = begin(client)
    if arrival == "during_save":
        with monkeypatch.context() as patch:
            patch.setattr(revisions, "_rename_exclusive", sync_after_sidecar)
            response = save(client, editor, description="Version 2")
    else:
        with monkeypatch.context() as patch:
            patch.setattr(revisions, "_displace", interrupt)
            assert save(client, editor, description="Version 2").status_code == 409
        assert pending.is_dir() and pdf.read_bytes() == initial
        if arrival == "before_recovery":
            conflict.mkdir(parents=True)
        response = save(client, editor, description="Version 2")
    if arrival != "no_conflict":
        assert response.status_code == 409 and initial == pdf.read_bytes()
        assert pending.is_dir() and conflict.is_dir()
        saved = files(pdf.parent)
        assert save(client, editor, description="Version 2").status_code == 409
        assert saved == files(pdf.parent)
        conflict.rmdir()
        response = save(client, editor, description="Version 2")
    assert response.status_code == 200 and initial != pdf.read_bytes() and not pending.exists()
    previous, = revisions.versions(pdf.parent, SOURCE)
    assert client.get(f"/archive/versions/{SOURCE}/{previous['id']}/pdf").data == initial
