"""A check must never report success with missing or failed validators."""
import pytest

import document_validation as validation


@pytest.mark.parametrize('xsd,available,rules_ok,error,actual,expected,valid,mismatch', [
    (True, True, True, None, False, None, True, False),
    (True, True, True, None, True, 'xrechnung', True, False),
    (True, True, True, None, False, 'en16931', True, False),
    (True, True, True, None, True, 'en16931', False, True),
    (True, True, True, None, False, 'xrechnung', False, True),
    (False, True, True, None, False, 'xrechnung', False, False),
    (True, False, True, None, False, 'xrechnung', False, False),
    (True, True, False, None, False, None, False, False),
    (True, True, True, 'processor failed', False, 'xrechnung', False, False),
])
def test_shared_check_preserves_status_and_profile_rules(
        monkeypatch, xsd, available, rules_ok, error, actual, expected, valid, mismatch):
    calls = []
    def schema(raw):
        calls.append(raw)
        return xsd, ['schema details']
    sch = {'available': available, 'ok': rules_ok, 'error': error, 'xrechnung': actual,
           'guideline': validation.PROFILE_GUIDELINES['xrechnung' if actual else 'en16931']}
    monkeypatch.setattr(validation, 'validate_xml_bytes', schema)
    monkeypatch.setattr(validation, 'validate_schematron', lambda raw: sch)
    result = validation.check_xml(b'<test/>', expected)
    assert calls == [b'<test/>']
    assert result.xsd_messages == ['schema details']
    assert result.sch == sch
    assert result.ok is valid
    assert result.profile_mismatch is mismatch


@pytest.mark.parametrize('raw', [None, b''])
def test_missing_xml_is_invalid_without_invoking_validators(monkeypatch, raw):
    def unexpected(_):
        pytest.fail('A missing XML must not invoke a validator')
    monkeypatch.setattr(validation, 'validate_xml_bytes', unexpected)
    monkeypatch.setattr(validation, 'validate_schematron', unexpected)
    result = validation.check_xml(raw)
    assert not result.ok and result.sch is None and result.xsd_messages
