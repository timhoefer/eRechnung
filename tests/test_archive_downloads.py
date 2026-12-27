"""Archive links must never expose an interrupted or concurrent replacement."""
import io
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Event

import pytest
from helpers import export_invoice
from test_invoice_revisions import SOURCE, begin, files, save
from test_issuer_profiles import FORM, YEAR, add_issuer
from test_issuer_profiles import client as client

import app as appmod
import invoice_archive as archive
import invoice_revisions as revisions

READS = [
    ("GET", "download", "pdf"), ("HEAD", "download", "pdf"),
    ("GET", "download", "xml"), ("GET", "download-zip", "pdf"),
    ("HEAD", "download-zip", "pdf"),
    ("GET", "view", "pdf"), ("GET", "view", "xml"),
    ("GET", "archive/preview", "pdf"), ("GET", "archive/preview", "xml"),
    ("POST", "reveal", "pdf"), ("POST", "reveal", "xml"),
]


def record_pair(pdf):
    """Keep the test writer's receipt in sync with its two synthetic files."""
    data = {"issuer_id": "default", "seller": {"name": "Studio"}, "buyer": {},
            "invoice": {"number": FORM["number"], "profile": "xrechnung"}, "items": []}
    data["_archive"] = {
        "fingerprint": archive.digest(archive.canonical(data)),
        "sha256": {p.name: archive.digest(p.read_bytes()) for p in (pdf, pdf.with_suffix(".xml"))},
    }
    pdf.with_suffix(".json").write_bytes(archive.canonical(data))


def read_invoice(client, method, route, extension, *, filename=SOURCE, issuer="default"):
    name = Path(filename).with_suffix("." + extension).name
    return client.open(f"/{route}/{name}", method=method, query_string={"issuer": issuer})


@pytest.mark.parametrize("lang", ["de", "en"])
def test_interrupted_revision_blocks_existing_links_without_recovery(client, monkeypatch, lang):
    # Real PDF/XML generation reproduces the reported old-PDF/new-XML ZIP.
    assert export_invoice(client, data=dict(FORM, profile="xrechnung")).status_code == 200
    original = files(appmod.OUTPUT_DIR)
    other = f"Invoice_{YEAR}-012.pdf"
    assert export_invoice(client, data=dict(FORM, profile="xrechnung", number=f"{YEAR}-012")).status_code == 200
    other_issuer, directory = add_issuer(client)
    (directory / "output" / SOURCE).write_bytes(b"Another issuer's invoice")
    url = begin(client)
    displace = revisions._displace

    def interrupt(target, checksum):
        if Path(target) == appmod.OUTPUT_DIR / SOURCE:
            raise OSError("Interrupted before replacing PDF")
        return displace(target, checksum)

    with monkeypatch.context() as patch:
        patch.setattr(revisions, "_displace", interrupt)
        assert save(client, url, profile="xrechnung", description="Corrected description").status_code == 409
    pdf = appmod.OUTPUT_DIR / SOURCE
    xml = pdf.with_suffix(".xml")
    assert pdf.read_bytes() == original[Path(SOURCE)]
    assert xml.read_bytes() != original[Path(xml.name)]
    assert [p.name for p in archive.archive_documents(appmod.OUTPUT_DIR)] == [other]
    before = files(appmod.DATA_DIR)
    revealed = []
    monkeypatch.setattr(appmod, "reveal_in_finder", lambda path: revealed.append(path) or True)
    client.set_cookie("lang", lang)
    for method, route, extension in READS:
        response = read_invoice(client, method, route, extension)
        assert response.status_code == 409, (method, route, extension)
        if method != "HEAD":
            message = response.json["message"] if route == "reveal" else response.get_data(as_text=True)
            assert message == appmod.translate(lang)["archive_incomplete"]
    assert revealed == []
    # Unrelated invoices and immutable previous versions remain available.
    for method, route, extension in READS:
        assert read_invoice(client, method, route, extension, filename=other).status_code == 200
    assert client.get(f"/download/{SOURCE}?issuer={other_issuer}").data == b"Another issuer's invoice"
    history = revisions.versions(appmod.OUTPUT_DIR, SOURCE)[0]
    for extension in ("pdf", "xml"):
        history_url = f"/archive/versions/{SOURCE}/{history['id']}/{extension}"
        assert client.get(history_url).data == original[Path(SOURCE).with_suffix("." + extension)]
        assert client.post(history_url + "/reveal").json == {"ok": True}
    assert files(appmod.DATA_DIR) == before
    # Only an explicit retry/recovery publishes the new, consistent download.
    with archive.data_lock(appmod.DATA_DIR):
        archive.recover_archive(appmod.OUTPUT_DIR, appmod.SELLER_FILE)
    response = client.get(f"/download-zip/{SOURCE}")
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.data)) as bundle:
        assert bundle.read(SOURCE) == pdf.read_bytes() != original[Path(SOURCE)]
        assert bundle.read(xml.name) == xml.read_bytes()
    for method, route, extension in READS:
        assert read_invoice(client, method, route, extension).status_code == 200


@pytest.mark.parametrize("method,route,extension", READS)
def test_archive_reads_wait_for_other_writer_before_checking_files(client, monkeypatch, method, route, extension):
    pdf = appmod.OUTPUT_DIR / SOURCE
    pdf.write_bytes(b"Old PDF")
    pdf.with_suffix(".xml").write_bytes(b"<invoice>Old XML</invoice>")
    attempted, finished = Event(), Event()
    revealed = []
    monkeypatch.setattr(appmod, "reveal_in_finder", lambda path: revealed.append(path.read_bytes()) or True)

    @contextmanager
    def observed_lock(directory):
        attempted.set()
        with archive.data_lock(directory):
            yield

    monkeypatch.setattr(appmod, "data_lock", observed_lock)

    def read():
        try:
            return read_invoice(appmod.app.test_client(), method, route, extension)
        finally:
            finished.set()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with archive.data_lock(appmod.DATA_DIR):
            # A second app process may already have published part of a revision.
            pdf.with_suffix(".xml").write_bytes(b"<invoice>New XML</invoice>")
            future = pool.submit(read)
            assert attempted.wait(5)
            assert not finished.wait(0.1)
            pdf.write_bytes(b"New PDF")
            record_pair(pdf)
        response = future.result(timeout=5)
    assert response.status_code == 200
    if route == "reveal":
        assert revealed == [(pdf if extension == "pdf" else pdf.with_suffix(".xml")).read_bytes()]
    elif method != "HEAD":
        if route == "download-zip":
            with zipfile.ZipFile(io.BytesIO(response.data)) as bundle:
                assert bundle.read(SOURCE) == b"New PDF"
                assert bundle.read(pdf.with_suffix(".xml").name) == b"<invoice>New XML</invoice>"
        else:
            assert (b"New PDF" if extension == "pdf" else b"New XML") in response.data


def test_zip_keeps_writer_locked_until_both_files_have_been_read(client, monkeypatch):
    pdf = appmod.OUTPUT_DIR / SOURCE
    xml = pdf.with_suffix(".xml")
    pdf.write_bytes(b"Old PDF")
    xml.write_bytes(b"Old XML")
    record_pair(pdf)
    pdf_read, continue_read, writer_started, writer_finished = Event(), Event(), Event(), Event()
    read = Path.read_bytes

    def pause_after_pdf(filename):
        result = read(filename)
        if filename == pdf and not pdf_read.is_set():
            pdf_read.set()
            assert continue_read.wait(5)
        return result

    monkeypatch.setattr(Path, "read_bytes", pause_after_pdf)

    def replace_files():
        writer_started.set()
        with archive.data_lock(appmod.DATA_DIR):
            xml.write_bytes(b"New XML")
            pdf.write_bytes(b"New PDF")
            record_pair(pdf)
        writer_finished.set()

    with ThreadPoolExecutor(max_workers=2) as pool:
        reader = pool.submit(lambda: appmod.app.test_client().get(f"/download-zip/{SOURCE}"))
        try:
            assert pdf_read.wait(5)
            writer = pool.submit(replace_files)
            assert writer_started.wait(5)
            assert not writer_finished.wait(0.1)
        finally:
            continue_read.set()
        response = reader.result(timeout=5)
        writer.result(timeout=5)
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.data)) as bundle:
        assert bundle.read(SOURCE) == b"Old PDF"
        assert bundle.read(xml.name) == b"Old XML"
    assert pdf.read_bytes() == b"New PDF" and xml.read_bytes() == b"New XML"
