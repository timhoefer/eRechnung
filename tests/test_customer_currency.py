"""Currency suggestions come from the selected issuer's archived receipts."""
import json
from pathlib import Path

import pytest
from helpers import confirmed_post, editor_client, export_invoice, write_receipted_sidecar
from test_invoice_inputs import injected
from test_invoice_revisions import SOURCE, begin, save
from test_issuer_profiles import FORM, SELLER, YEAR, add_issuer
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app
import archive_management


def issue(client, currency, **changes):
    fields = dict(FORM, currency=currency, **changes)
    assert export_invoice(client, data=fields).status_code == 200
    return fields


def suggestions(client, issuer="default"):
    response = client.get("/", query_string={"issuer": issuer})
    fields = injected(response, "CUSTOMER_CURRENCY_FIELDS")
    history = {tuple(key): value for key, value in injected(response, "CUSTOMER_CURRENCIES")}
    return [history.get(tuple(c.get(k, "") for k in fields)) for c in injected(response, "CUSTOMERS")]


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_latest_currency_uses_publication_not_invoice_date_or_retry(client, fast_generation, profile):
    first = issue(client, "CHF", profile=profile)
    issue(client, " usd ", number=f"{YEAR}-005", profile=profile, issue_date=f"{YEAR}-01-01")
    issue(client, "GBP", number=f"{YEAR}-012", buyer_name="Another client")
    assert export_invoice(client, data=first).status_code == 200
    assert save(client, begin(client), profile=profile, currency="CAD").status_code == 200
    archive_management.clear_summary_cache()
    assert suggestions(editor_client()) == ["USD", "GBP"]
    assert all("_last_currency" not in c for c in app.load_customers())


def test_edits_and_rejected_exports_never_set_suggestions(client, fast_generation):
    issue(client, "CHF")
    draft = dict(FORM, currency="USD", number=f"{YEAR}-012", buyer_contact="Buyer")
    assert confirmed_post(client, "/customers/save", data=draft).status_code == 302
    assert client.post("/preview-html", data=draft).status_code == 200
    assert export_invoice(client, data=dict(draft, unit_price="invalid")).status_code == 422
    for kind in ("381", "384"):
        issue(client, "EUR", number=f"{YEAR}-{kind}", doc_type=kind, ref_number=FORM["number"])
    assert suggestions(client) == ["CHF"]


def test_shared_customer_has_independent_history_per_issuer(client, fast_generation):
    issue(client, "CAD")
    issuer, directory = add_issuer(client)
    app._write_json(directory / "seller.json", dict(SELLER, name="Another seller"))
    assert suggestions(client, issuer) == [None]
    issue(client, "USD", issuer=issuer)
    assert suggestions(client, issuer) == ["USD"]
    assert suggestions(client) == ["CAD"]


def test_duplicate_customer_identity_is_conservative_and_revision_is_unchanged(client, fast_generation):
    issue(client, "USD")
    customer, = app.load_customers()
    similar = dict(customer, name="  EXAMPLE CLIENT ", vat_id="AT12345678")
    same = dict(customer, name="  EXAMPLE CLIENT ", city=" BERLIN ", contact="Changed contact")
    app.save_customers([similar, same])
    response = client.get("/")
    rows = injected(response, "CUSTOMERS")
    assert suggestions(client) == [None, "USD"]
    assert [row["_selection"] for row in rows] == [app._customer_revision(c) for c in (similar, same)]
    app.save_customers([similar, same, customer])
    assert suggestions(client) == [None, None, None]


@pytest.mark.parametrize("damage", ["wrong_currency", "missing_receipt", "unknown_code", "malformed_time",
                                    "same_time", "missing_xml", "wrong_issuer"])
def test_unreliable_currency_history_is_not_used(client, fast_generation, damage):
    issue(client, "GBP", profile="xrechnung")
    document = app.OUTPUT_DIR / SOURCE
    sidecar = document.with_suffix(".json")
    record = json.loads(sidecar.read_bytes())
    if damage == "wrong_currency":
        record["invoice"]["currency"] = "CHF"  # Violates the original receipt.
    elif damage == "missing_receipt":
        record.pop("_archive")
    elif damage == "malformed_time":
        record["_archive"]["created_at"] = "invalid"
    elif damage == "same_time":
        issue(client, "USD", number=f"{YEAR}-012")
        other = app.OUTPUT_DIR / f"Invoice_{YEAR}-012.json"
        record["_archive"]["created_at"] = json.loads(other.read_bytes())["_archive"]["created_at"]
    elif damage == "missing_xml":
        document.with_suffix(".xml").unlink()
    else:
        if damage == "unknown_code":
            record["invoice"]["currency"] = "ZZZ"
        else:
            record["issuer_id"] = "foreign"
        write_receipted_sidecar(document, record)
        record = json.loads(sidecar.read_bytes())
    app._write_json(sidecar, record)
    assert suggestions(client) == [None]


def test_customer_suggestion_reuses_editor_scan_and_keeps_master_data_unchanged(client, fast_generation, monkeypatch):
    issue(client, "USD")
    original = app.CUSTOMERS_FILE.read_bytes()
    archive_management.clear_summary_cache()
    read, reads = Path.open, []

    def counted(path, *args, **kwargs):
        if path.parent == app.OUTPUT_DIR:
            reads.append(path.name)
        return read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", counted)
    assert suggestions(client) == ["USD"]
    assert reads == [Path(SOURCE).with_suffix(".json").name]
    assert app.CUSTOMERS_FILE.read_bytes() == original
    archive_management.clear_summary_cache()
    reads.clear()
    response = confirmed_post(client, "/customers/save", data=FORM, headers={"X-Requested-With": "fetch"})
    assert response.status_code == 200 and not reads
    assert response.json["customers"] == app.load_customers()
