"""A retry returns the original archive bytes, never the freshly rendered copy."""
import json
from unittest.mock import Mock

import pytest
from helpers import export_invoice, write_receipted_sidecar
from lxml import html
from test_invoice_inputs import injected, preserved
from test_invoice_integration import native_dependencies as native_dependencies
from test_invoice_revisions import SOURCE, begin, files, save
from test_issuer_profiles import FORM
from test_issuer_profiles import client as client

import app
import validation_status


def historical_document(client, profile, *, other_profile):
    """Model an unchanged archive produced by an older XML generator."""
    assert export_invoice(client, data=dict(FORM, profile=profile)).status_code == 200
    pdf = app.OUTPUT_DIR / SOURCE
    data = json.loads(pdf.with_suffix(".json").read_bytes())
    document = pdf.with_suffix(".xml") if profile == "xrechnung" else pdf
    if other_profile:
        other = "en16931" if profile == "xrechnung" else "xrechnung"
        xml = app.build_xml({**data, "invoice": {**data["invoice"], "profile": other}})
    else:
        xml = app.build_xml(data) + b"\n"  # Different serialization, same valid invoice.
    document.write_bytes(xml if document.suffix == ".xml" else app.build_pdf("<p>Test</p>", xml))
    write_receipted_sidecar(pdf, data)
    assert validation_status.save(document, document.read_bytes(), "old-rules", "valid", profile)
    return document


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
@pytest.mark.parametrize("lang,recheck", [("de", True), ("en", False)])
def test_retry_rejects_wrong_archived_profile_and_preserves_draft(client, profile, lang, recheck):
    client.set_cookie("lang", lang)
    document = historical_document(client, profile, other_profile=True)
    if recheck:
        assert client.post("/validate", data={"filename": document.name}).status_code == 200
    state = validation_status.read(document, app.document_validation.validation_ruleset(), profile)["state"]
    assert state == ("invalid" if recheck else "rules_changed")

    before = files(app.DATA_DIR)
    fields = dict(FORM, profile=profile)
    response = export_invoice(client, data=fields)
    preserved(response, fields)
    page = html.fromstring(response.data)
    notice = page.get_element_by_id("export-validation-errors").text_content()
    assert document.name in notice
    assert app.translate(lang)["archive_not_saved"] not in notice
    assert app.translate(lang)["valid_ok"] not in response.text
    assert not page.xpath('//a[contains(@href, "/download")] | //*[@class="reveal-btn"]')
    assert files(app.DATA_DIR) == before


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_retry_only_shows_warnings_for_the_archived_xml(client, monkeypatch, profile):
    document = historical_document(client, profile, other_profile=False)
    archived = document.read_bytes() if profile == "xrechnung" else app.document_validation.extract_xml_from_pdf(document.read_bytes())
    validate = app.document_validation.validate_schematron

    def with_warning(xml):
        warning = "[TEST] Original <XML> (×2)" if xml == archived else "[TEST] Generated copy"
        return {**validate(xml), "warnings": [warning]}

    monkeypatch.setattr(app.document_validation, "validate_schematron", with_warning)
    response = export_invoice(client, data=dict(FORM, profile=profile))
    assert response.status_code == 200
    assert app.translate("de")["archive_reused"] in response.text
    assert html.fromstring(response.data).xpath("//ul/li/text()") == ["[TEST] Original <XML> (×2)"]


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_retry_accepts_valid_historical_xml_without_replacing_files(client, profile):
    historical_document(client, profile, other_profile=False)
    before = files(app.DATA_DIR)
    response = export_invoice(client, data=dict(FORM, profile=profile))
    assert response.status_code == 200
    assert app.translate("de")["archive_reused"] in response.text
    assert app.translate("de")["valid_ok"] in response.text
    assert files(app.DATA_DIR) == before


@pytest.mark.parametrize("profile,lang", [("en16931", "de"), ("xrechnung", "en")])
def test_missing_original_xml_has_same_message_on_retry_and_recheck(client, profile, lang):
    client.set_cookie("lang", lang)
    fields = dict(FORM, profile=profile)
    assert export_invoice(client, data=fields).status_code == 200
    pdf = app.OUTPUT_DIR / SOURCE
    document = pdf.with_suffix(".xml") if profile == "xrechnung" else pdf
    document.write_bytes(b"" if profile == "xrechnung" else app.render_html_pdf("<p>Test</p>"))
    write_receipted_sidecar(pdf, json.loads(pdf.with_suffix(".json").read_bytes()))
    before = files(app.DATA_DIR)
    response = export_invoice(client, data=fields)
    preserved(response, fields)
    assert files(app.DATA_DIR) == before
    expected = app.translate(lang)["validation_missing_xml"]
    assert expected in response.text
    assert expected in client.post("/validate", data={"filename": document.name}).text


def test_retry_requires_available_rules_for_different_original_xml(client, monkeypatch):
    document = historical_document(client, "xrechnung", other_profile=False)
    archived = document.read_bytes()
    validate = app.document_validation.validate_schematron

    def unavailable_for_original(xml):
        return {"available": False} if xml == archived else validate(xml)

    monkeypatch.setattr(app.document_validation, "validate_schematron", unavailable_for_original)
    before = files(app.DATA_DIR)
    fields = dict(FORM, profile="xrechnung")
    response = export_invoice(client, data=fields)
    preserved(response, fields)
    assert app.translate("de")["val_sch_unavailable"] in response.text
    assert files(app.DATA_DIR) == before


def test_unchanged_revision_also_checks_the_reused_document(client):
    document = historical_document(client, "xrechnung", other_profile=True)
    editor = begin(client)
    before = files(app.DATA_DIR)
    response = save(client, editor, profile="xrechnung")
    assert response.status_code == 422
    assert document.name in html.fromstring(response.data).get_element_by_id("export-validation-errors").text_content()
    assert files(app.DATA_DIR) == before


@pytest.mark.parametrize("profile", ["en16931", "xrechnung"])
def test_retry_checks_identical_xml_only_once(client, monkeypatch, profile):
    fields = dict(FORM, profile=profile)
    assert export_invoice(client, data=fields).status_code == 200
    check = Mock(wraps=app.document_validation.check_xml)
    monkeypatch.setattr(app.document_validation, "check_xml", check)
    response = export_invoice(client, data=fields)
    assert response.status_code == 200
    assert app.translate("de")["archive_reused"] in response.text
    check.assert_called_once()


def test_archive_sync_during_recheck_cannot_report_success(client, monkeypatch):
    document = historical_document(client, "xrechnung", other_profile=False)
    archived = document.read_bytes()
    check = app.document_validation.check_xml

    def sync_during_check(xml, *, expected_profile):
        if xml == archived:
            document.write_bytes(archived + b"\n")
        return check(xml, expected_profile=expected_profile)

    monkeypatch.setattr(app.document_validation, "check_xml", sync_during_check)
    response = export_invoice(client, data=dict(FORM, profile="xrechnung"))
    assert response.status_code == 409
    assert ["err", app.translate("de")["archive_changed"]] in injected(response, "FLASHES")
    assert injected(response, "SUBMITTED_FORM")["number"] == [FORM["number"]]
    assert app.translate("de")["valid_ok"] not in response.text
