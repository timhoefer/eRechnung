"""Desktop paths and native integration must work without touching real user data."""
import sys
from types import SimpleNamespace

import pytest

import app as appmod
import desktop_platform


def test_windows_beta_data_is_outside_installation_and_stable_data(tmp_path):
    local = tmp_path / 'Local App Data'
    assert desktop_platform.frozen_data_dir('win32', tmp_path, {'LOCALAPPDATA': str(local)}) == local / 'eRechnung Beta'
    assert desktop_platform.frozen_data_dir('win32', tmp_path, {}) == tmp_path / 'AppData/Local/eRechnung Beta'
    assert desktop_platform.frozen_data_dir('darwin', tmp_path, {}) == tmp_path / 'Library/Application Support/eRechnung'


def test_windows_libraries_and_font_cache_use_bundle_and_data_dir(tmp_path, monkeypatch):
    from lxml import etree

    calls = []
    handle = object()
    monkeypatch.setattr(desktop_platform.os, 'add_dll_directory', lambda path: calls.append(path) or handle, raising=False)
    monkeypatch.setenv('WINDIR', str(tmp_path / 'Windows & Fonts'))
    monkeypatch.setattr(desktop_platform, '_dll_directories', [])
    for name in ('WEASYPRINT_DLL_DIRECTORIES', 'FONTCONFIG_FILE'):
        monkeypatch.setenv(name, 'unused')
    desktop_platform.configure_windows_runtime(tmp_path / 'resources', tmp_path / 'data')
    assert calls == [str(tmp_path / 'resources/native')]
    assert desktop_platform._dll_directories == [handle]
    assert desktop_platform.os.environ['WEASYPRINT_DLL_DIRECTORIES'] == calls[0]
    config = etree.parse(desktop_platform.os.environ['FONTCONFIG_FILE'])
    assert config.findtext('dir') == (tmp_path / 'Windows & Fonts/Fonts').as_posix()
    assert config.findtext('cachedir') == (tmp_path / 'data/cache/fontconfig').as_posix()


@pytest.mark.parametrize('selection', [None, 'C:\\Users\\Example\\Documents\\Rechnungen'])
def test_native_folder_selection_and_cancel(monkeypatch, selection):
    monkeypatch.setitem(appmod.app.config, 'BROWSE_FOLDER', lambda: selection)
    response = appmod.app.test_client().post('/data-dir/browse')
    assert response.json == {'ok': True, 'path': selection}
    assert desktop_platform.can_browse_folder(appmod.app.config)


def test_folder_dialog_failure_is_reported(monkeypatch):
    def fail():
        raise RuntimeError('Dialog failed')
    monkeypatch.setitem(appmod.app.config, 'BROWSE_FOLDER', fail)
    assert appmod.app.test_client().post('/data-dir/browse').json == {'ok': False, 'error': 'failed'}


def test_windows_reveal_passes_a_literal_path_to_explorer(tmp_path, monkeypatch):
    calls = []
    # Override only app's reference, not global sys.platform (which changes pathlib).
    monkeypatch.setattr(appmod, 'sys', SimpleNamespace(platform='win32'))
    monkeypatch.setattr(desktop_platform, 'reveal_windows_file', calls.append)
    path = tmp_path / 'Rechnung ä & 1.pdf'
    assert appmod.reveal_in_finder(path)
    assert calls == [path]


def test_windows_reveal_reports_shell_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(appmod, 'sys', SimpleNamespace(platform='win32'))
    def fail(path):
        raise OSError('Shell selection failed')
    monkeypatch.setattr(desktop_platform, 'reveal_windows_file', fail)
    assert appmod.reveal_in_finder(tmp_path / 'invoice.pdf') is False


def test_windows_desktop_labels_are_localized(monkeypatch):
    monkeypatch.setattr(appmod, 'sys', SimpleNamespace(platform='win32'))
    for language, label in [('de', 'Im Explorer zeigen'), ('en', 'Show in Explorer')]:
        with appmod.app.test_request_context('/', headers={'Cookie': f'ui_lang={language}'}):
            monkeypatch.setattr(appmod, 'get_ui_lang', lambda request, lang=language: lang)
            assert appmod.inject_i18n()['t']['reveal_finder'] == label


@pytest.mark.parametrize('flag', ['--selftest', '--gui-selftest'])
def test_desktop_checks_isolate_data_without_test_mode(flag):
    import os
    import subprocess

    env = {k: v for k, v in os.environ.items() if k != 'ERECHNUNG_TEST_MODE'}
    result = subprocess.run([sys.executable, '-c', '''
import sys
sys.argv.append(sys.argv[1])
import app
assert app.BASE != app.RESOURCE_BASE
assert app.DATA_DIR == app.BASE
assert not app.SELLER_FILE.exists()
''', flag], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
