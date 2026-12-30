"""Export and archive rechecks must agree on the profile of the actual XML."""
import pytest
from helpers import export_invoice, pdf_with_xml
from lxml import etree, html
from pypdf import PdfReader
from test_invoice_inputs import preserved
from test_invoice_integration import native_dependencies as native_dependencies
from test_issuer_profiles import FORM, YEAR
from test_issuer_profiles import client as client
from test_xml import make_data

import app
import invoice_generation
import validation_status
import zugferd

NBSP = "\u00a0".encode()


@pytest.mark.parametrize("requested,actual,label", [
    ("xrechnung", "en16931", "XRechnung"),
    ("en16931", "xrechnung", "ZUGFeRD (EN 16931)"),
])
@pytest.mark.parametrize("lang", ["de", "en"])
def test_export_rejects_valid_xml_for_another_profile(client, monkeypatch, requested, actual, label, lang):
    client.set_cookie("lang", lang)
    original = invoice_generation.build_xml

    def wrong_profile(data):
        return original({**data, "invoice": {**data["invoice"], "profile": actual}})

    monkeypatch.setattr(invoice_generation, "build_xml", wrong_profile)
    seller = app.SELLER_FILE.read_bytes()
    fields = dict(FORM, profile=requested, note="Keep this draft")
    response = export_invoice(client, data=fields)

    preserved(response, fields)
    message = app.translate(lang)["export_profile_mismatch"].format(profile=label)
    assert message in html.fromstring(response.data).xpath('//*[@id="export-validation-errors"]//li/text()')
    assert app.SELLER_FILE.read_bytes() == seller
    assert not app.CUSTOMERS_FILE.exists()
    assert not list(app.OUTPUT_DIR.iterdir())  # Includes hidden validation receipts.


@pytest.mark.parametrize("profile,label,replacement", [
    ("en16931", "ZUGFeRD (EN 16931)", b"urn:example:unrelated"),
    ("en16931", "ZUGFeRD (EN 16931)", zugferd.PROFILE_GUIDELINES["en16931"].encode() + NBSP),
    ("xrechnung", "XRechnung", zugferd.PROFILE_GUIDELINES["xrechnung"].encode() + NBSP),
])
def test_export_rejects_wrong_guideline(client, monkeypatch, profile, label, replacement):
    build_xml = invoice_generation.build_xml
    guideline = zugferd.PROFILE_GUIDELINES[profile].encode()

    def unsupported(data):
        return build_xml(data).replace(guideline, replacement, 1)

    monkeypatch.setattr(invoice_generation, "build_xml", unsupported)
    fields = dict(FORM, profile=profile, note="Keep this draft")
    response = export_invoice(client, data=fields)
    preserved(response, fields)
    assert app.translate("de")["export_profile_mismatch"].format(profile=label) in response.text
    assert not list(app.OUTPUT_DIR.iterdir())


@pytest.mark.parametrize("profile,original,replacement", [
    ("en16931", b"urn:cen.eu:en16931:2017", b"urn:factur-x.eu:1p0:basic"),
    ("en16931", b"urn:cen.eu:en16931:2017", b" urn:cen.eu:en16931:2017"),
    ("en16931", b"urn:cen.eu:en16931:2017", b"urn:cen.eu:en16931:2017<!--note-->#alternate"),
    ("xrechnung", b"xrechnung_3.0", b"not_xrechnung"),
])
def test_profile_requires_the_actual_guideline_id(profile, original, replacement):
    data = make_data()
    data["buyer"]["reference"] = "TEST"
    data["invoice"]["profile"] = profile
    xml = zugferd.build_xml(data)
    assert original in xml
    changed = xml.replace(original, replacement, 1)
    # Generic rules alone do not ensure BT-24 matches the chosen profile.
    checked = app.document_validation.check_xml(changed, expected_profile=profile)
    assert checked.xsd_ok and checked.sch["ok"]
    assert checked.profile_mismatch and not checked.ok


@pytest.mark.parametrize("language", ["de", "en"])
@pytest.mark.parametrize("doc_type,planned,rules", [
    ("380", False, []),
    ("386", False, ["BR-DE-17", "BR-DE-TMP-32"]),
    ("386", True, ["BR-DE-17"]),
])
def test_xrechnung_export_shows_same_notices_as_recheck(client, language, doc_type, planned, rules):
    client.set_cookie("lang", language)
    fields = dict(FORM, profile="xrechnung", doc_type=doc_type, language=language)
    if planned:
        fields.update(service_start=f"{YEAR}-12-01", service_end=f"{YEAR}-12-31")
    response = export_invoice(client, data=fields)
    assert response.status_code == 200
    document, = app.OUTPUT_DIR.glob("*.xml")
    ui = app.translate(language)
    if doc_type == "386":
        pdf = PdfReader(document.with_suffix(".pdf"))
        assert ui["pdf_prepayment"] in " ".join(pdf.pages[0].extract_text().split())
    xml = document.read_bytes()
    root = etree.fromstring(xml)
    assert root.findtext(".//{*}ExchangedDocument/{*}TypeCode") == doc_type
    if doc_type == "386" and not planned:
        assert root.find(".//{*}ActualDeliverySupplyChainEvent") is None
    elif planned:
        assert root.findtext(".//{*}OccurrenceDateTime/{*}DateTimeString") == f"{YEAR}1231"
    checked = app.document_validation.check_xml(xml, expected_profile="xrechnung")
    assert checked.ok and checked.sch["xrechnung"] and not checked.sch["errors"]
    assert [msg.split()[0] for msg in checked.sch["warnings"]] == [f"[{rule}]" for rule in rules]

    exported, = html.fromstring(response.data).xpath('//div[contains(@class, "card status ok")]')
    notices = exported.xpath("./ul/li/text()")
    assert notices == [app.localize_rule(msg, language) for msg in checked.sch["warnings"]]
    if rules:
        assert exported.findtext("strong") == ui["valid_with_warnings"]
        assert ui["valid_ok_text_xr"] not in exported.text_content()
        if language == "en":
            assert "recommended invoice type codes" in notices[0]
            if not planned:
                assert "date of delivery or service" in notices[1]
        else:
            assert notices == checked.sch["warnings"]
    else:
        assert exported.findtext("strong") == "✓ " + ui["valid_ok"]
        assert ui["valid_ok_text_xr"] in exported.text_content()

    response = client.post("/validate", data={"filename": document.name})
    assert response.status_code == 200
    result, = html.fromstring(response.data).xpath('//div[contains(@class, "validation-result ok")]')
    assert result.xpath("./ul/li/text()") == notices


def test_english_export_warnings_use_ui_language_for_german_invoice(client):
    client.set_cookie("lang", "en")
    app.save_seller(dict(app.load_seller(), phone="12"))
    response = export_invoice(client, data=dict(FORM, profile="xrechnung", doc_type="386", language="de"))
    assert response.status_code == 200
    notices = html.fromstring(response.data).xpath('//div[contains(@class, "status ok")]/ul/li/text()')
    assert any("[BR-DE-17]" in msg and "recommended invoice type codes" in msg for msg in notices)
    assert any("[BR-DE-27]" in msg and "at least three digits" in msg for msg in notices)
    assert any("[BR-DE-TMP-32]" in msg and "date of delivery or service" in msg for msg in notices)


@pytest.mark.parametrize("language", ["de", "en"])
def test_xrechnung_prepayment_notice_does_not_mask_missing_seller_phone(client, monkeypatch, language):
    # Omit the required phone number after form validation to exercise the real BR-DE rules.
    def missing_phone(data):
        return zugferd.build_xml({**data, "seller": {**data["seller"], "phone": ""}})

    monkeypatch.setattr(invoice_generation, "build_xml", missing_phone)
    client.set_cookie("lang", language)
    fields = dict(FORM, profile="xrechnung", doc_type="386")
    response = export_invoice(client, data=fields)
    preserved(response, fields)
    errors = html.fromstring(response.data).get_element_by_id("export-validation-errors").text_content()
    assert "BR-DE-6" in errors and "BR-DE-17" not in errors and "BR-DE-TMP-32" not in errors
    assert not list(app.OUTPUT_DIR.iterdir())


def test_comment_inside_guideline_does_not_change_profile_or_skip_br_de():
    data = make_data()
    data["buyer"]["reference"] = "TEST"
    data["invoice"]["profile"] = "xrechnung"
    xml = zugferd.build_xml(data).replace(b"xrechnung_3.0", b"xrech<!--note-->nung_3.0", 1)
    checked = app.document_validation.check_xml(xml, expected_profile="xrechnung")
    assert checked.sch["xrechnung"] and checked.ok


def test_comment_inside_en_guideline_survives_pdf_export_and_recheck(client, monkeypatch):
    build_xml = invoice_generation.build_xml
    xml = b""

    def commented(data):
        nonlocal xml
        xml = build_xml(data).replace(b"en16931:2017", b"en16<!--note-->931:2017", 1)
        return xml

    monkeypatch.setattr(invoice_generation, "build_xml", commented)
    assert export_invoice(client, data=dict(FORM, profile="en16931")).status_code == 200
    document, = app.OUTPUT_DIR.glob("*.pdf")
    assert b"en16<!--note-->931:2017" in xml
    assert zugferd.extract_xml_from_pdf(document.read_bytes()) == xml
    metadata = PdfReader(document).trailer["/Root"]["/Metadata"].get_data()
    assert b"<fx:ConformanceLevel>EN 16931</fx:ConformanceLevel>" in metadata
    response = client.post("/validate", data={"filename": document.name})
    assert html.fromstring(response.data).xpath('//div[contains(@class, "validation-result ok")]')
    assert validation_status.read(document, zugferd.validation_ruleset(), "en16931")["state"] == "valid"


@pytest.mark.parametrize("profile,suffix,label", [
    ("en16931", ".pdf", "ZUGFeRD (EN 16931)"),
    ("xrechnung", ".xml", "XRechnung"),
])
def test_archive_rejects_trailing_nbsp_in_guideline(client, profile, suffix, label):
    assert export_invoice(client, data=dict(FORM, profile=profile)).status_code == 200
    document, = app.OUTPUT_DIR.glob("*" + suffix)
    xml = document.read_bytes() if suffix == ".xml" else zugferd.extract_xml_from_pdf(document.read_bytes())
    guideline = zugferd.PROFILE_GUIDELINES[profile].encode()
    changed = xml.replace(guideline, guideline + NBSP, 1)
    document.write_bytes(changed if suffix == ".xml" else pdf_with_xml(changed))

    response = client.post("/validate", data={"filename": document.name})
    assert app.translate("de")["validation_profile_mismatch"].format(profile=label) in response.text
    assert validation_status.read(document, zugferd.validation_ruleset(), profile)["state"] == "invalid"


@pytest.mark.parametrize("profile,suffix", [("en16931", ".pdf"), ("xrechnung", ".xml")])
def test_export_and_recheck_agree_on_requested_profile(client, profile, suffix):
    assert export_invoice(client, data=dict(FORM, profile=profile)).status_code == 200
    document, = app.OUTPUT_DIR.glob("*" + suffix)
    assert validation_status.read(document, zugferd.validation_ruleset(), profile)["state"] == "valid"

    response = client.post("/validate", data={"filename": document.name})
    assert response.status_code == 200
    assert html.fromstring(response.data).xpath('//div[contains(@class, "validation-result ok")]')
    assert validation_status.read(document, zugferd.validation_ruleset(), profile)["state"] == "valid"


@pytest.mark.parametrize("revision", [4, 5])
def test_receipt_from_earlier_validation_requires_revalidation(client, monkeypatch, revision):
    with monkeypatch.context() as previous:
        previous.setattr(zugferd, "_VALIDATION_REVISION", revision)
        assert export_invoice(client, data=dict(FORM, profile="xrechnung")).status_code == 200
        xml, = app.OUTPUT_DIR.glob("*.xml")
        assert validation_status.read(xml, zugferd.validation_ruleset(), "xrechnung")["state"] == "valid"

    before = xml.read_bytes()
    assert validation_status.read(xml, zugferd.validation_ruleset(), "xrechnung")["state"] == "rules_changed"
    assert client.post("/validate", data={"filename": xml.name}).status_code == 200
    assert validation_status.read(xml, zugferd.validation_ruleset(), "xrechnung")["state"] == "valid"
    assert xml.read_bytes() == before
