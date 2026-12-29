"""Editor recovery when a customer file or an invoice counter cannot be replaced."""
import errno
import os
from pathlib import Path

import pytest
from helpers import confirmed_post, editor_client, export_invoice
from test_invoice_inputs import injected
from test_invoice_revisions import files
from test_issuer_profiles import FORM, SELLER, YEAR, add_issuer, number_on_page
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app


def fail_replace(monkeypatch, destination):
    replaced = []
    original = os.replace

    def full_disk(source, target):
        if Path(target) == destination:
            replaced.append(Path(source))
            raise OSError(errno.ENOSPC, "Simulated full disk", str(destination))
        return original(source, target)

    monkeypatch.setattr(os, "replace", full_disk)
    return replaced


@pytest.mark.parametrize("language", ["de", "en"])
def test_fresh_editor_reserves_pending_number_without_publishing(client, fast_generation, monkeypatch, language):
    other, folder = add_issuer(client)
    app._write_json(folder / "seller.json", SELLER)
    form = dict(FORM, language=language, issuer="default")
    seller = app.SELLER_FILE.read_bytes()
    with monkeypatch.context() as patch:
        temporary = fail_replace(patch, app.SELLER_FILE)
        rejected = export_invoice(client, data=form)
    assert rejected.status_code == 409
    assert injected(rejected, "SUBMITTED_FORM")["number"] == [FORM["number"]]
    assert len(temporary) == 1 and not temporary[0].exists()
    pending = app.OUTPUT_DIR / ".archive-pending"
    assert (pending / "manifest.json").is_file()
    pdf, = app.OUTPUT_DIR.glob("*.pdf")
    receipt = pdf.with_suffix(".json")
    original = pdf.read_bytes(), receipt.read_bytes()
    before = files(app.OUTPUT_DIR)

    fresh = editor_client()
    page = fresh.get("/?issuer=default")
    assert injected(page, "USED_NUMBERS") == [FORM["number"]]
    assert injected(page, "REF_INVOICES") == []
    assert number_on_page(fresh) == f"{YEAR}-012"
    assert number_on_page(fresh, other) == FORM["number"]
    assert files(app.OUTPUT_DIR) == before and app.SELLER_FILE.read_bytes() == seller

    assert export_invoice(fresh, data=dict(form, buyer_name="Different buyer")).status_code == 409
    assert not pending.exists() and list(app.OUTPUT_DIR.glob("*.pdf")) == [pdf]
    assert (pdf.read_bytes(), receipt.read_bytes()) == original
    assert number_on_page(fresh) == f"{YEAR}-012"


@pytest.mark.parametrize("language", ["de", "en"])
@pytest.mark.parametrize("endpoint", [
    "/customers/save", "/customers/autosave", "/customers/items/save", "/customers/delete",
])
def test_customer_write_failure_returns_localized_json(client, monkeypatch, endpoint, language):
    client.set_cookie("lang", language)
    app._write_json(app.CUSTOMERS_FILE, [{"name": FORM["buyer_name"], "city": "Bremen"}])
    original = app.CUSTOMERS_FILE.read_bytes()
    temporary = fail_replace(monkeypatch, app.CUSTOMERS_FILE)
    response = confirmed_post(client, endpoint, data=FORM, headers={"X-Requested-With": "fetch"})
    assert len(temporary) == 1 and not temporary[0].exists()
    assert app.CUSTOMERS_FILE.read_bytes() == original
    assert response.status_code == 503
    assert response.json == {"ok": False, "message": app.translate(language)["customer_write_failed"]}


def test_customer_write_failure_preserves_submitted_form_for_editor_reload(client, monkeypatch):
    fail_replace(monkeypatch, app.CUSTOMERS_FILE)
    response = client.post("/customers/save", data=FORM)
    assert response.status_code == 503
    assert ["err", app.translate("de")["customer_write_failed"]] in injected(response, "FLASHES")
    restored = injected(response, "SUBMITTED_FORM")
    assert all(restored[key] == [value] for key, value in FORM.items())
    assert not app.CUSTOMERS_FILE.exists()
