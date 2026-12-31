"""Regression cases for container checks, cache migration and failed writes."""
import io
import json
import shutil

import pytest
from helpers import accept_existing_archive
from lxml import html
from test_archive_selection import FILE
from test_archive_selection import archive as archive
from test_validation_status import validator as validator
from test_xml import make_data

import app as m
import validation_status as status


@pytest.mark.parametrize('changed_file', [None, 'pdf', 'json', 'csv'])
def test_identical_invoice_copy_remains_a_valid_move_target_after_recheck(archive, validator, tmp_path, changed_file):
    client, folders = archive
    old_document = folders['default'] / FILE
    old_document.with_suffix('.csv').write_bytes(b'original csv')
    client.post('/settings/panel', data={'filename': FILE})
    target = tmp_path / 'previous-copy'
    shutil.copytree(m.DATA_DIR, target)
    old_receipt = status.receipt_path(old_document).read_bytes()
    client.post('/settings/panel', data={'filename': FILE})
    assert status.receipt_path(old_document).read_bytes() != old_receipt
    assert old_document.read_bytes() == (target / 'output' / FILE).read_bytes()
    latest_receipt = status.receipt_path(old_document).read_bytes()
    original_folder = m.DATA_DIR
    if changed_file:
        (target / 'output' / FILE).with_suffix('.' + changed_file).write_bytes(b'conflicting invoice data')
    result = m.set_data_dir(str(target))
    if changed_file:
        assert result == (False, 'issuer_move_conflict')
        assert m.DATA_DIR == original_folder and old_document.is_file()
        assert status.receipt_path(target / 'output' / FILE).read_bytes() == old_receipt
        return
    assert result == (True, 'data_dir_ok'), result
    assert status.receipt_path(target / 'output' / FILE).read_bytes() == latest_receipt
    assert not old_document.exists() and not status.receipt_path(old_document).exists()
    assert not (original_folder / 'seller.json').exists()


@pytest.mark.parametrize('document_kind', ['pdf', 'xml'])
def test_manual_validation_never_marks_wrong_container_valid(archive, document_kind):
    client, folders = archive
    pdf = folders['default'] / FILE
    data = make_data()
    if document_kind == 'xml':
        sidecar = json.loads(pdf.with_suffix('.json').read_text())
        sidecar['invoice']['profile'] = 'xrechnung'
        pdf.with_suffix('.json').write_text(json.dumps(sidecar))
        data['invoice']['profile'] = 'xrechnung'
        data['buyer']['reference'] = 'TEST'
    xml = m.build_xml(data)
    assert m.document_validation.validate_xml_bytes(xml)[0]
    assert m.document_validation.validate_schematron(xml)['ok']
    path = pdf if document_kind == 'pdf' else pdf.with_suffix('.xml')
    # Simulate an accidental replacement with the wrong export format.
    path.write_bytes(xml if document_kind == 'pdf' else m.build_pdf('<p>Test invoice</p>', xml))
    response = client.post('/settings/panel', data={'filename': path.name})
    assert response.status_code == 200
    state = status.read(path, m.document_validation.validation_ruleset())
    assert state['state'] == 'invalid', state


@pytest.mark.parametrize('endpoint', ['/settings/panel', '/validate'])
@pytest.mark.parametrize('outcome', ['valid', 'invalid', 'unavailable'])
@pytest.mark.parametrize('lang', ['de', 'en'])
def test_unwritable_cache_cannot_leave_green_after_recheck(archive, validator, monkeypatch, endpoint, outcome, lang):
    client, folders = archive
    client.set_cookie('lang', lang)
    path = folders['default'] / FILE
    client.post('/settings/panel', data={'filename': FILE})
    assert status.read(path, 'rules-1')['state'] == 'valid'
    original = {p: p.read_bytes() for p in folders['default'].iterdir() if p.suffix != '.validation'}
    monkeypatch.setattr(m.document_validation, 'validate_schematron', lambda raw: {
        'available': outcome != 'unavailable', 'ok': outcome == 'valid',
        'errors': ['Invalid invoice'] if outcome == 'invalid' else [], 'warnings': [],
        'error': 'Validator could not complete' if outcome == 'unavailable' else None,
    })
    original_replace = status.os.replace
    def unavailable(source, target):
        if target == status.receipt_path(path):
            raise OSError('read-only cache')
        return original_replace(source, target)
    monkeypatch.setattr(status.os, 'replace', unavailable)
    response = client.post(endpoint, data={'filename': FILE})
    assert response.status_code == 200
    warning = m.translate(lang)['validation_save_failed']
    for page in (html.fromstring(response.text), html.fromstring(client.get(endpoint).text)):
        assert not page.xpath('//span[@class="arch-validation valid"]')
        assert warning in page.xpath('//*[@role="alert"]/text()')
    assert status.read(path, 'rules-1')['state'] == ('unsaved' if outcome == 'valid' else outcome)
    assert not status.receipt_path(path).exists()  # Cannot resurrect the old green check on restart.
    assert not list(path.parent.glob('.validation-*'))
    assert all(p.read_bytes() == raw for p, raw in original.items())
    monkeypatch.setattr(status.os, 'replace', original_replace)
    monkeypatch.setattr(m.document_validation, 'validate_schematron', lambda raw: {
        'available': True, 'ok': True, 'errors': [], 'warnings': [], 'error': None,
    })
    page = html.fromstring(client.post(endpoint, data={'filename': FILE}).text)
    assert page.xpath('//span[@class="arch-validation valid"]')
    assert warning not in page.text_content()
    assert status.read(path, 'rules-1')['saved']


@pytest.mark.parametrize('target_kind', ['link', 'directory'])
def test_status_migration_never_follows_or_replaces_non_file_targets(archive, validator, tmp_path, target_kind):
    client, folders = archive
    client.post('/settings/panel', data={'filename': FILE})
    old = m.DATA_DIR
    target = tmp_path / 'target'
    shutil.copytree(old, target)
    cache = status.receipt_path(target / 'output' / FILE)
    cache.unlink()
    outside = tmp_path / 'outside'
    outside.write_bytes(b'preserve')
    if target_kind == 'link':
        cache.symlink_to(outside)
    else:
        cache.mkdir()
    assert not m.set_data_dir(str(target))[0]
    assert m.DATA_DIR == old and (folders['default'] / FILE).is_file()
    assert outside.read_bytes() == b'preserve'
    assert cache.is_symlink() if target_kind == 'link' else cache.is_dir()


def test_status_copy_failure_keeps_both_copies_and_active_folder(archive, validator, tmp_path, monkeypatch):
    client, folders = archive
    path = folders['default'] / FILE
    client.post('/settings/panel', data={'filename': FILE})
    old = m.DATA_DIR
    target = tmp_path / 'target'
    shutil.copytree(old, target)
    previous = status.receipt_path(target / 'output' / FILE).read_bytes()
    client.post('/settings/panel', data={'filename': FILE})
    original_replace = status.os.replace
    def fail_copy(source, destination):
        if destination == status.receipt_path(target / 'output' / FILE):
            raise OSError('Disk full')
        return original_replace(source, destination)
    monkeypatch.setattr(status.os, 'replace', fail_copy)
    assert m.set_data_dir(str(target)) == (False, 'data_dir_err_write')
    assert m.DATA_DIR == old and path.is_file()
    assert status.receipt_path(target / 'output' / FILE).read_bytes() == previous
    assert not list((target / 'output').glob('.validation-*'))


def test_unsaved_status_survives_folder_move_without_inheriting_old_green(archive, validator, tmp_path, monkeypatch):
    client, _ = archive
    client.post('/settings/panel', data={'filename': FILE})
    target = tmp_path / 'target'
    shutil.copytree(m.DATA_DIR, target)
    def fail_save(*args):
        raise OSError('Disk full')
    monkeypatch.setattr(status, 'save', fail_save)
    client.post('/settings/panel', data={'filename': FILE})
    assert m.set_data_dir(str(target)) == (True, 'data_dir_ok')
    current = status.read(target / 'output' / FILE, 'rules-1')
    assert current['state'] == 'unsaved' and not current['saved']
    assert not status.receipt_path(target / 'output' / FILE).exists()


def test_unremovable_old_receipt_is_ignored_during_the_session(archive, validator, monkeypatch):
    from pathlib import Path

    client, folders = archive
    path = folders['default'] / FILE
    client.post('/settings/panel', data={'filename': FILE})
    previous = status.receipt_path(path).read_bytes()
    original_unlink = Path.unlink
    original_save = status.save
    def fail_save(*args):
        raise OSError('Folder is read-only')
    def fail_unlink(self, *args, **kwargs):
        if self == status.receipt_path(path):
            raise OSError('Folder is read-only')
        return original_unlink(self, *args, **kwargs)
    monkeypatch.setattr(status, 'save', fail_save)
    monkeypatch.setattr(Path, 'unlink', fail_unlink)
    client.post('/settings/panel', data={'filename': FILE})
    assert status.receipt_path(path).read_bytes() == previous
    page = html.fromstring(client.get('/settings/panel').text)
    assert not page.xpath('//span[@class="arch-validation valid"]')
    assert m.translate('de')['validation_save_failed'] in page.text_content()
    monkeypatch.setattr(status, 'save', original_save)
    client.post('/settings/panel', data={'filename': FILE})
    assert status.read(path, 'rules-1')['state'] == 'valid'


@pytest.mark.parametrize('endpoint', ['/settings/panel', '/validate'])
@pytest.mark.parametrize('expected', ['xrechnung', 'en16931'])
@pytest.mark.parametrize('lang', ['de', 'en'])
def test_recheck_rejects_profile_switch_and_recovers(archive, endpoint, expected, lang):
    client, folders = archive
    client.set_cookie('lang', lang)
    pdf = folders['default'] / FILE
    sidecar = pdf.with_suffix('.json')
    metadata = json.loads(sidecar.read_text())
    data = make_data()
    data['buyer']['reference'] = 'TEST'
    data['invoice'].update(profile=expected, number=metadata['invoice']['number'],
                           issue_date=metadata['invoice']['issue_date'])
    sidecar.write_text(json.dumps(data))
    document = pdf.with_suffix('.xml') if expected == 'xrechnung' else pdf

    def content():
        xml = m.build_xml(data)
        assert m.document_validation.validate_xml_bytes(xml)[0]
        assert m.document_validation.validate_schematron(xml)['ok']
        return xml if expected == 'xrechnung' else m.build_pdf('<p>Test invoice</p>', xml)

    original = content()
    document.write_bytes(original)
    assert client.post(endpoint, data={'filename': document.name}).status_code == 200
    assert status.read(document, m.document_validation.validation_ruleset(), expected)['state'] == 'valid'

    data['invoice']['profile'] = 'en16931' if expected == 'xrechnung' else 'xrechnung'
    replacement = content()
    document.write_bytes(replacement)
    assert status.read(document, m.document_validation.validation_ruleset(), expected)['state'] == 'file_changed'
    before = {p: p.read_bytes() for p in folders['default'].iterdir() if p.suffix != '.validation'}
    message = m.translate(lang)['validation_profile_mismatch'].format(
        profile='XRechnung' if expected == 'xrechnung' else 'ZUGFeRD (EN 16931)')
    response = client.post(endpoint, data={'filename': document.name})
    assert response.status_code == 200
    assert message in html.fromstring(response.text).xpath('//*[@role="alert"]/text()')
    for checked_response in (response, client.get(endpoint)):
        page = html.fromstring(checked_response.text)
        assert not page.xpath('//span[@class="arch-validation valid"]')
        assert page.xpath('//span[@class="arch-validation invalid"]')
    assert all(p.read_bytes() == raw for p, raw in before.items())

    # An upload is a separate document check, never an archive update, even if
    # its filename matches. The archive's failed profile check must remain red.
    receipt = status.receipt_path(document).read_bytes()
    response = client.post(endpoint, data={'file': (io.BytesIO(replacement), document.name)})
    assert html.fromstring(response.text).xpath('//div[contains(@class,"validation-result ok")]')
    assert status.receipt_path(document).read_bytes() == receipt

    document.write_bytes(original)
    response = client.post(endpoint, data={'filename': document.name})
    assert html.fromstring(response.text).xpath('//span[@class="arch-validation valid"]')
    assert status.read(document, m.document_validation.validation_ruleset(), expected)['state'] == 'valid'


@pytest.mark.parametrize('endpoint', ['/settings/panel', '/validate'])
@pytest.mark.parametrize('timestamp', ['9999-12-31T23:59:59-23:59', '0001-01-01T00:00:00+23:59'])
def test_corrupt_timestamp_does_not_block_archive_or_recheck(archive, validator, endpoint, timestamp):
    client, folders = archive
    document = folders['default'] / FILE
    client.post(endpoint, data={'filename': FILE})
    receipt = status.receipt_path(document)
    record = json.loads(receipt.read_text())
    record['checked_at'] = timestamp
    receipt.write_text(json.dumps(record))
    response = client.get(endpoint)
    assert response.status_code == 200
    assert not html.fromstring(response.text).xpath('//span[@class="arch-validation valid"]')
    assert status.read(document, 'rules-1') is None
    response = client.post(endpoint, data={'filename': FILE})
    assert response.status_code == 200
    assert html.fromstring(response.text).xpath('//span[@class="arch-validation valid"]')


@pytest.mark.parametrize('pending', [False, True])
def test_receipt_cannot_be_reused_for_different_archive_profile(tmp_path, pending):
    document = tmp_path / 'invoice.xml'
    raw = m.build_xml(make_data())
    document.write_bytes(raw)
    if pending:
        status.remember_unsaved(document, raw, 'rules', 'valid', 'en16931')
    else:
        status.save(document, raw, 'rules', 'valid', 'en16931')
    assert status.read(document, 'rules', 'xrechnung')['state'] == 'file_changed'


def test_unsaved_status_aliased_default(archive, validator, tmp_path, monkeypatch):
    from pathlib import Path

    client, _ = archive
    client.post("/settings/panel", data={"filename": FILE})
    assert status.read(m.OUTPUT_DIR / FILE, "rules-1")["state"] == "valid"
    folder = shutil.copytree(m.DATA_DIR, tmp_path / "real")
    alias = tmp_path / "base-link"
    try:
        alias.symlink_to(folder, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"Symlinks unavailable: {exc}")
    # Complete the initial upgrade backup on the physical folder.
    monkeypatch.setattr(m, "BASE", folder)
    monkeypatch.setattr(m, "CONFIG_FILE", folder / "config.json")
    m.CONFIG_FILE.write_text(json.dumps({"data_dir": str(m.DATA_DIR)}))
    assert m._open_configured_archive()

    accept_existing_archive(client)
    monkeypatch.setattr(m, "BASE", alias)
    monkeypatch.setattr(m, "CONFIG_FILE", alias / "config.json")
    assert m._open_configured_archive()

    def fail_save(*args):
        raise OSError("Disk full")

    monkeypatch.setattr(status, "save", fail_save)
    monkeypatch.setattr(
        m.document_validation,
        "validate_schematron",
        lambda raw: {
            "available": True,
            "ok": False,
            "errors": ["Invalid invoice"],
            "warnings": [],
            "error": None,
        },
    )
    client.post("/settings/panel", data={"filename": FILE})
    warning = m.translate("de")["validation_save_failed"]
    assert warning in client.get("/settings/panel").text
    assert status.read(m.OUTPUT_DIR / FILE, "rules-1")["state"] == "invalid"
    original = Path.unlink

    def unavailable(self, *args, **kwargs):
        if self.resolve() == status.receipt_path(folder / "output" / FILE):
            raise OSError("No write access to old validation cache")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unavailable)
    assert m.set_data_dir("") == (True, "data_dir_ok")
    assert m.OUTPUT_DIR.samefile(folder / "output")
    assert status.receipt_path(folder / "output" / FILE).is_file()
    assert m._resolve_data_dir() == m.DATA_DIR
    assert status.read(folder / "output" / FILE, "rules-1")["state"] == "invalid"
    active = status.read(m.OUTPUT_DIR / FILE, "rules-1")
    response = client.get("/settings/panel")
    assert response.status_code == 200
    page = html.fromstring(response.text)
    assert not page.xpath('//span[@class="arch-validation valid"]')
    assert active and active["state"] == "invalid" and warning in response.text
