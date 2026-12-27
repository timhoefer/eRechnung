"""A check must never report success with missing or failed validators."""
import pytest

import document_validation as validation


@pytest.mark.parametrize('actual,expected,mismatch', [
    ('en16931', None, False),
    ('xrechnung', None, False),
    ('xrechnung', 'xrechnung', False),
    ('en16931', 'en16931', False),
    ('xrechnung', 'en16931', True),
    ('en16931', 'xrechnung', True),
    (None, 'en16931', True),
    (None, 'xrechnung', True),
])
def test_check_compares_guideline_only_for_a_requested_profile(monkeypatch, actual, expected, mismatch):
    sch = {'available': True, 'ok': True, 'guideline': validation.PROFILE_GUIDELINES.get(actual)}
    monkeypatch.setattr(validation, 'validate_xml_bytes', lambda raw: (True, []))
    monkeypatch.setattr(validation, 'validate_schematron', lambda raw: sch)
    result = validation.check_xml(b'<test/>', expected_profile=expected)
    assert result.expected_profile == expected
    assert result.profile_mismatch is mismatch
    assert result.state == ('invalid' if mismatch else 'valid')
    assert result.ok is not mismatch


@pytest.mark.parametrize('xsd,available,rules_ok,error,state', [
    (False, True, True, None, 'invalid'),
    (False, False, None, None, 'invalid'),
    (True, False, None, None, 'unavailable'),
    (True, True, False, None, 'invalid'),
    (True, True, True, 'processor failed', 'unavailable'),
])
def test_failed_checks_preserve_diagnostics(monkeypatch, xsd, available, rules_ok, error, state):
    calls = []
    messages = [] if xsd else ['schema details']

    def schema(raw):
        calls.append(raw)
        return xsd, messages

    sch = {'available': available, 'ok': rules_ok, 'error': error,
           'guideline': validation.PROFILE_GUIDELINES['xrechnung'] if rules_ok is False else None}
    monkeypatch.setattr(validation, 'validate_xml_bytes', schema)
    monkeypatch.setattr(validation, 'validate_schematron', lambda raw: sch)
    result = validation.check_xml(b'<test/>', expected_profile='xrechnung')
    assert calls == [b'<test/>']
    assert result.xsd_messages == messages
    assert result.sch == sch
    assert result.state == state
    assert not result.ok and not result.profile_mismatch


@pytest.mark.parametrize('raw', [None, b''])
def test_missing_xml_is_invalid_without_invoking_validators(monkeypatch, raw):
    def unexpected(_):
        pytest.fail('A missing XML must not invoke a validator')
    monkeypatch.setattr(validation, 'validate_xml_bytes', unexpected)
    monkeypatch.setattr(validation, 'validate_schematron', unexpected)
    result = validation.check_xml(raw, expected_profile='en16931')
    assert result.state == 'invalid' and result.expected_profile == 'en16931'
    assert not result.ok and result.sch is None and result.missing_xml
    assert not result.xsd_ok and not result.xsd_messages
