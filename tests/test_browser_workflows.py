"""Real DOM/navigation regressions; only fictional data in pytest's isolated store.

CI runs the full suite with Chromium and all browser cases with WebKit on macOS.
Locally, ERECHNUNG_BROWSER_CHANNEL=chrome can use Chrome, or run
ERECHNUNG_BROWSER_ENGINE=webkit python -m pytest -m browser for WebKit.
Set ERECHNUNG_REQUIRE_BROWSER=1 to require these checks instead of skipping when
Playwright or its browser is unavailable.
"""
import json
import mimetypes
import os
import threading
from contextlib import contextmanager

import pytest
from helpers import export_invoice
from test_issuer_profiles import FORM
from test_issuer_profiles import client as client
from test_review_regressions import seed_archive
from werkzeug.serving import make_server

import app as m


@pytest.fixture(scope='module')
def browser():
    try:
        from playwright.sync_api import expect, sync_playwright
    except ImportError:
        if os.environ.get('ERECHNUNG_REQUIRE_BROWSER') == '1':
            pytest.fail('Playwright is required for browser regression tests')
        pytest.skip('Install requirements-browser.txt to run browser tests')
    with sync_playwright() as runtime:
        # A PDF-backed preview may take more than five seconds on shared CI
        # runners, especially while superseded render requests are finishing.
        expect.set_options(timeout=15000)
        try:
            engine = os.environ.get('ERECHNUNG_BROWSER_ENGINE', 'chromium')
            browser_type = getattr(runtime, engine)
            options = {'channel': os.environ['ERECHNUNG_BROWSER_CHANNEL']} if os.environ.get('ERECHNUNG_BROWSER_CHANNEL') else {}
            instance = browser_type.launch(**options)
        except Exception as exc:
            if os.environ.get('ERECHNUNG_REQUIRE_BROWSER') == '1':
                pytest.fail(f'Browser launch failed: {exc}')
            pytest.skip(f'{engine} unavailable; run python -m playwright install {engine}')
        yield instance
        instance.close()
        expect.set_options(timeout=5000)


@pytest.fixture
def live_page(client, browser, monkeypatch):
    # Keep unrelated workflows in manual mode. Update tests exercise first-run
    # consent via the same isolated server without replacing the preference.
    monkeypatch.setattr(m, '_update_settings', lambda: {'update_checks_enabled': False, 'consent_revision': '0'})
    with browser_session(browser, monkeypatch) as session:
        yield session


@contextmanager
def browser_session(browser, monkeypatch):
    monkeypatch.setattr(m, 'drafthorse_version_info', lambda: {})
    server = make_server('127.0.0.1', 0, m.app, threaded=True)
    # Aborted browser requests may still be rendering PDFs on the server.
    # Join them before the next test replaces the isolated data/monkeypatches.
    server.daemon_threads = False
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    context = browser.new_context(viewport={'width': 1280, 'height': 1000})
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    try:
        yield page, f'http://127.0.0.1:{server.server_port}'
    finally:
        context.close()
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
    assert errors == []


def open_language_option(page, code="en"):
    """Open the app language menu and return the requested language link."""
    page.locator("#language-toggle").click()
    return page.locator(f'.langswitch a[lang="{code}"]')


def open_editor(live_page, path='/'):
    page, base = live_page
    page.goto(base + path)
    page.keyboard.press('Escape')  # Dismiss release notes in the fresh test session.
    return page


@pytest.mark.parametrize('language', ('de', 'en'))
def test_designer_keyboard_only_edit_save_reopen_and_delete(live_page, language, monkeypatch):
    from scripts.windows_ui_test import verify_designer_keyboard

    # Exercise module loading with the incorrect Windows MIME registry mapping.
    mimetypes.init()
    monkeypatch.setitem(mimetypes.types_map, '.mjs', 'text/plain')
    page, base = live_page
    page.context.add_cookies([{'name': 'lang', 'value': language, 'url': base}])
    page = open_editor(live_page)
    verify_designer_keyboard(page)


@pytest.mark.parametrize('language', ('de', 'en'))
def test_designer_history_undo_redo_inputs_resets_and_template_boundary(live_page, language):
    from playwright.sync_api import expect

    page, base = live_page
    page.context.add_cookies([{'name': 'lang', 'value': language, 'url': base}])
    page = open_editor(live_page)
    page.emulate_media(reduced_motion='reduce')
    page.locator('#design-open').click()
    expect(page.locator('#design-save')).to_be_enabled()
    undo, redo = page.locator('#design-undo'), page.locator('#design-redo')
    expect(undo).to_have_accessible_name('Rückgängig' if language == 'de' else 'Undo')
    expect(redo).to_have_accessible_name('Wiederholen' if language == 'de' else 'Redo')
    expect(undo).to_be_disabled()
    expect(redo).to_be_disabled()
    clean = page.locator('#design-status').inner_text()
    serif = page.locator('[data-property="font"][data-value="serif"]')
    serif.click()
    undo.click()
    expect(page.locator('#design-status')).to_have_text(clean)
    expect(undo).to_be_disabled()
    redo.click()
    expect(serif).to_have_attribute('aria-pressed', 'true')
    accent = page.locator('#design-color-text').input_value()
    page.locator('#design-color-text').fill('#123456')
    undo.click()
    expect(page.locator('#design-color-text')).to_have_value(accent)
    expect(serif).to_have_attribute('aria-pressed', 'true')
    # Native text undo must edit the field, not undo the preceding design choice.
    page.locator('[data-module="footer"]').click()
    signoff = page.locator('#design-signoff')
    signoff.press_sequentially('Many thanks')
    signoff.press('ControlOrMeta+z')
    expect(signoff).not_to_have_value('Many thanks')
    assert 'Many thanks'.startswith(signoff.input_value())
    expect(serif).to_have_attribute('aria-pressed', 'true')
    signoff.fill('')
    signoff.press_sequentially('Warm regards')
    undo.click()
    expect(signoff).to_have_value('')
    redo.click()
    expect(signoff).to_have_value('Warm regards')
    compact = page.locator('[data-property="footer"][data-value="compact"]')
    compact.click()
    page.locator('#design-reset-section').click()
    expect(signoff).to_have_value('')
    undo.click()
    expect(signoff).to_have_value('Warm regards')
    expect(compact).to_have_attribute('aria-pressed', 'true')
    expect(page.locator('[data-options="footer"]')).to_be_visible()
    # A new edit after undo drops only the redo branch.
    page.locator('[data-property="footer"][data-value="columns"]').click()
    expect(redo).to_be_disabled()
    page.locator('#design-preview-back').click()
    page.locator('[data-module="page_footer"]').click()
    page.locator('[data-property="page_footer_style"][data-value="compact"]').click()
    undo.press('ControlOrMeta+z')
    expect(page.locator('[data-property="page_footer_style"][data-value="off"]')).to_have_attribute('aria-pressed', 'true')
    redo.press('ControlOrMeta+Shift+z')
    expect(page.locator('[data-property="page_footer_style"][data-value="compact"]')).to_have_attribute('aria-pressed', 'true')
    preview = page.frame_locator('#design-frame')
    expect(preview.locator('body')).to_have_attribute('data-design-footer-position', 'page')
    expect(preview.locator('body')).to_have_attribute('data-render-state', 'ready')
    # Shortcuts also work while the preview frame has keyboard focus.
    preview.locator('[data-design-module="page_footer"]').press('ControlOrMeta+z')
    expect(preview.locator('body')).to_have_attribute('data-design-footer-position', 'flow')
    page.locator('#design-manage').click()
    page.locator('[data-template-id="compact-v2"]').click()
    expect(page.locator('#design-discard')).to_be_visible()
    expect(undo).to_be_disabled()
    page.locator('#design-keep').click()
    expect(undo).to_be_enabled()
    page.locator('[data-template-id="compact-v2"]').click()
    page.locator('#design-discard-confirm').click()
    expect(undo).to_be_disabled()
    expect(redo).to_be_disabled()
    # The save uses the restored settings, not the most recent discarded edit.
    page.locator('#design-editor-tab').click()
    page.locator('#design-preview-back').click()
    page.locator('[data-property="font"][data-value="serif"]').click()
    undo.click()
    with page.expect_response(lambda response: '/designs/save' in response.url) as saved:
        page.locator('#design-save').click()
    assert saved.value.request.post_data_json['settings']['font'] == 'sans'
    page.locator('#design-open').click()
    expect(undo).to_be_disabled()
    expect(redo).to_be_disabled()


@pytest.mark.parametrize('sample', ('short', 'long'))
def test_designer_hover_links_sidebar_and_preview_without_selecting(live_page, sample):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    page.emulate_media(reduced_motion='reduce')
    page.locator('#design-open').click()
    page.locator('#design-sample').select_option(sample)
    preview = page.frame_locator('#design-frame')
    if sample == 'long':
        expect(preview.locator('.designer-page').nth(1)).to_be_attached()
    expect(preview.locator('body')).to_have_attribute('data-render-state', 'ready')
    expect(page.locator('#design-preview-status')).to_be_empty()
    clean = page.locator('#design-status').inner_text()
    for module in ('header', 'details', 'table', 'total', 'footer', 'page_footer'):
        button = page.locator(f'[data-module="{module}"]')
        regions = preview.locator(f'[data-design-module="{module}"]')
        button.hover()
        expect(button).to_have_attribute('data-hover', '')
        for region in regions.all():
            expect(region).to_have_attribute('data-hover', '')
            assert region.evaluate('el => getComputedStyle(el).outlineStyle') == 'dashed'
        expect(preview.locator('[data-selected]')).to_have_count(0)
        expect(page.locator('#design-preview-back')).to_be_hidden()
        regions.last.hover()
        expect(button).to_have_attribute('data-hover', '')
        page.locator('#design-editor-tab').hover()
        expect(button).not_to_have_attribute('data-hover', '')
        expect(preview.locator('[data-hover]')).to_have_count(0)
    # Keyboard focus provides the same association, including a disabled footer.
    page.keyboard.press('Tab')
    page.locator('[data-module="page_footer"]').focus()
    expect(preview.locator('[data-design-module="page_footer"]').first).to_have_attribute('data-hover', '')
    page.locator('#design-editor-tab').focus()
    expect(preview.locator('[data-hover]')).to_have_count(0)
    expect(page.locator('#design-status')).to_have_text(clean)
    expect(page.locator('#design-undo')).to_be_disabled()
    expect(page.locator('#design-preview-back')).to_be_hidden()
    # A pending render must not drop an active sidebar association.
    page.locator('[data-property="font"][data-value="serif"]').click()
    page.locator('[data-module="header"]').hover()
    expect(preview.locator('body')).to_have_attribute('data-design-font', 'serif')
    expect(page.locator('#design-preview-status')).to_be_empty()
    expect(page.locator('[data-module="header"]')).to_have_attribute('data-hover', '')
    expect(preview.locator('[data-design-module="header"]')).to_have_attribute('data-hover', '')


@pytest.mark.parametrize('language', ('de', 'en'))
@pytest.mark.parametrize('other_issuer', (False, True))
def test_designer_general_logo_upload_replace_remove_and_preview_isolation(live_page, language, other_issuer):
    import base64

    from playwright.sync_api import expect

    identity = 'b' * 32 if other_issuer else 'default'
    other = m.SELLER_FILE.parent / 'issuers' / ('b' * 32)
    other.mkdir(parents=True, exist_ok=True)
    m._write_json(other / 'seller.json', json.loads(m.SELLER_FILE.read_text(encoding='utf-8')) | {'name': 'Second Example Studio'})
    target = other / 'seller.json' if other_issuer else m.SELLER_FILE
    original = m.SELLER_FILE.read_bytes()
    page, base = live_page
    page.context.add_cookies([{'name': 'lang', 'value': language, 'url': base}])
    page = open_editor(live_page)
    expect(page.locator('#settings-form input[name="logo"], #logo-file')).to_have_count(0)
    page.locator('#design-open').click()
    if other_issuer:
        page.locator('#design-issuer').select_option(identity)
    expect(page.locator('#design-logo-empty')).to_be_visible()
    # A placeholder remains temporary even when the design itself is saved.
    page.locator('#design-logo-preview').select_option('wide')
    page.locator('[data-property="font"][data-value="serif"]').click()
    page.locator('#design-save').click()
    expect(page.locator('#invoice-designer')).not_to_be_visible()
    expect(page.frame_locator('#preview-frame').locator('.brand-mark')).to_have_count(0)
    assert not json.loads(target.read_text(encoding='utf-8')).get('logo')
    page.locator('#design-open').click()
    if other_issuer:
        page.locator('#design-issuer').select_option(identity)
    expect(page.locator('#design-logo-preview')).to_have_value('issuer')

    expect(page.locator('#design-save')).to_be_enabled()
    raw = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 40"><rect width="100" height="40" fill="#315c85"/></svg>'
    logo = 'data:image/svg+xml;base64,' + base64.b64encode(raw).decode()
    page.locator('#design-logo-file').set_input_files({'name': 'example.svg', 'mimeType': 'image/svg+xml', 'buffer': raw})
    expect(page.locator('#change-confirmation')).to_be_visible()
    page.locator('#change-confirm-button').click()
    expect(page.locator('#design-issuer-logo')).to_have_attribute('src', logo)
    expect(page.locator('#design-logo-remove')).to_be_visible()
    assert json.loads(target.read_text(encoding='utf-8'))['logo'] == logo
    # The control lives in General settings; the header retains only layout controls.
    page.locator('[data-module="header"]').click()
    expect(page.locator('#design-logo-upload')).to_be_hidden()
    expect(page.locator('[data-property="logo_size"][data-value="large"]')).to_be_visible()
    page.locator('#design-back').click()
    replacement = raw.replace(b'#315c85', b'#356859')
    page.locator('#design-logo-file').set_input_files({'name': 'replacement.svg', 'mimeType': 'image/svg+xml', 'buffer': replacement})
    expect(page.locator('#change-confirmation')).to_be_visible()
    page.keyboard.press('Escape')
    expect(page.locator('#design-save')).to_be_enabled()
    assert json.loads(target.read_text(encoding='utf-8'))['logo'] == logo
    expect(page.locator('#design-issuer-logo')).to_have_attribute('src', logo)
    page.locator('#design-logo-file').set_input_files({'name': 'replacement.svg', 'mimeType': 'image/svg+xml', 'buffer': replacement})
    page.locator('#change-confirm-button').click()
    expect(page.locator('#design-issuer-logo')).to_have_attribute('src', 'data:image/svg+xml;base64,' + base64.b64encode(replacement).decode())
    page.locator('#design-close').click()
    expect(page.frame_locator('#preview-frame').locator('.brand-mark')).to_have_count(0 if other_issuer else 1)
    page.locator('#design-open').click()
    if other_issuer:
        page.locator('#design-issuer').select_option(identity)
    page.locator('#design-logo-remove').click()
    page.locator('#change-confirm-button').click()
    expect(page.locator('#design-logo-empty')).to_be_visible()
    expect(page.locator('#design-logo-remove')).to_be_hidden()
    expect(page.locator('#design-logo-preview')).to_have_value('issuer')
    assert not json.loads(target.read_text(encoding='utf-8')).get('logo')
    page.locator('#design-close').click()
    expect(page.frame_locator('#preview-frame').locator('.brand-mark')).to_have_count(0)
    if other_issuer:
        assert m.SELLER_FILE.read_bytes() == original
    else:
        expect(page.locator('#settings-form [name="seller_revision"]')).to_have_value(m.seller_revision(json.loads(target.read_text(encoding='utf-8'))))


def test_designer_letterhead_options_preview_save_and_reload(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    page.locator('#design-open').click()
    expect(page.locator('#design-save')).to_be_enabled()
    preview = page.frame_locator('#design-frame')
    preview.locator('[data-design-module="header"]').click()
    expect(page.locator('.design-template-controls')).not_to_be_visible()
    expect(page.locator('.design-modules')).not_to_be_visible()
    expect(page.locator('#design-back')).to_be_visible()
    expect(page.locator('#design-header-line')).to_have_value('none')
    page.locator('#design-header-line').select_option('bottom')
    page.locator('[data-property="recipient_align"][data-value="bottom"]').click()
    expect(preview.locator('body')).to_have_attribute('data-design-recipient-align', 'bottom')
    page.locator('#design-back').click()
    page.locator('#design-logo-preview').select_option('wide')
    page.locator('[data-module="header"]').click()
    for alignment in ('left', 'center', 'right'):
        page.locator(f'[data-property="logo_align"][data-value="{alignment}"]').click()
        expect(preview.locator('body')).to_have_attribute('data-design-logo-align', alignment)
    page.locator('[data-property="logo_align"][data-value="center"]').click()
    preview.locator('[data-design-module="footer"]').click()
    expect(page.locator('[data-options="page_footer"]')).not_to_be_visible()
    signoff = 'Kind regards and many thanks'
    page.locator('#design-signoff').fill(signoff)
    expect(preview.locator('.page-text')).to_contain_text(signoff)
    page.locator('#design-back').click()
    page.locator('[data-module="page_footer"]').click()
    expect(page.locator('#design-preview-back')).to_be_visible()
    expect(page.locator('[data-property="page_footer_style"][data-value="off"]')).to_have_attribute('aria-pressed', 'true')
    expect(page.locator('[data-property="page_footer_style"]:disabled')).to_have_count(0)
    expect(page.locator('#design-page-footer')).to_have_count(0)
    expect(page.locator('#design-page-footer-settings')).to_be_hidden()
    page.locator('[data-property="page_footer_style"][data-value="columns"]').click()
    expect(page.locator('#design-page-footer-settings')).to_be_visible()
    page.locator('#design-page-footer-line').select_option('none')
    for style in ('four_columns', 'columns', 'two_columns', 'compact'):
        page.locator(f'[data-property="page_footer_style"][data-value="{style}"]').click()
        expect(preview.locator('body')).to_have_attribute('data-design-page-footer-style', style)
    expect(preview.locator('[data-design-module="page_footer"]')).to_be_in_viewport()
    page.locator('[data-property="page_footer_style"][data-value="off"]').click()
    expect(page.locator('#design-page-footer-settings')).to_be_hidden()
    expect(preview.locator('[data-design-module="page_footer"]')).to_have_attribute('data-placeholder', 'true')
    expect(page.locator('#design-preview-back')).to_be_visible()
    expect(preview.locator('body')).to_have_attribute('data-design-footer-position', 'flow')
    page.locator('[data-property="page_footer_style"][data-value="compact"]').click()
    expect(preview.locator('body')).to_have_attribute('data-design-page-footer-style', 'compact')
    expect(preview.locator('body')).to_have_attribute('data-design-footer-position', 'page')
    page.locator('#design-back').click()
    page.locator('[data-module="footer"]').click()
    expect(page.locator('#design-closing-layout')).to_be_hidden()
    expect(page.locator('#design-closing-layout-hint')).to_be_visible()
    expect(page.locator('#design-signoff')).to_have_value(signoff)
    expect(page.locator('#design-signoff-hint')).to_be_visible()
    page.locator('#design-manage').click()
    page.locator('#design-name').fill('Briefpapier-Test')
    page.locator('#design-editor-tab').click()
    page.locator('#design-back').click()
    page.locator('[data-module="header"]').click()
    with page.expect_response(lambda response: '/designs/save' in response.url) as saved:
        page.locator('#design-save').click()
    assert saved.value.status == 200
    expect(page.locator('#invoice-designer')).not_to_be_visible()
    page.locator('#design-open').click()
    page.locator('#design-manage').click()
    expect(page.locator('#design-name')).to_have_value('Briefpapier-Test')
    expect(preview.locator('[data-design-module="header"]')).to_be_enabled()
    preview.locator('[data-design-module="header"]').press('Enter')
    expect(page.locator('[data-property="recipient_align"][data-value="bottom"]')).to_have_attribute('aria-pressed', 'true')
    expect(page.locator('#design-header-line')).to_have_value('bottom')
    expect(page.locator('[data-property="logo_align"][data-value="center"]')).to_have_attribute('aria-pressed', 'true')
    preview.locator('[data-design-module="footer"]').press('Space')
    expect(page.locator('#design-signoff')).to_have_value(signoff)
    preview.locator('[data-design-module="page_footer"]').press('Enter')
    expect(page.locator('[data-options="page_footer"]')).to_be_visible()
    expect(page.locator('[data-property="page_footer_style"][data-value="off"]')).to_have_attribute('aria-pressed', 'false')
    expect(page.locator('#design-page-footer-line')).to_have_value('none')
    expect(page.locator('[data-property="page_footer_style"][data-value="compact"]')).to_have_attribute('aria-pressed', 'true')
    expect(page.locator('#design-signoff')).not_to_be_visible()
    # Off is a regular, persistent choice. It does not erase the selected style.
    page.locator('[data-property="page_footer_style"][data-value="off"]').click()
    with page.expect_response(lambda response: '/designs/save' in response.url) as saved:
        page.locator('#design-save').click()
    assert saved.value.status == 200
    expect(page.locator('#invoice-designer')).not_to_be_visible()
    page.locator('#design-open').click()
    page.locator('[data-module="page_footer"]').click()
    expect(page.locator('[data-property="page_footer_style"][aria-pressed="true"]')).to_have_count(1)
    expect(page.locator('[data-property="page_footer_style"][data-value="off"]')).to_have_attribute('aria-pressed', 'true')
    expect(preview.locator('body')).to_have_attribute('data-design-footer-position', 'flow')
    expect(preview.locator('body')).to_have_attribute('data-design-page-footer-style', 'compact')
    expect(page.locator('#design-page-footer-line')).to_have_value('none')
    page.locator('#design-close').click()


@pytest.mark.parametrize('theme', ['light', 'dark'])
def test_designer_live_pages_switch_samples_and_select_later_pages(live_page, theme):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    page.emulate_media(color_scheme=theme, reduced_motion='reduce')
    requests = []
    page.on('request', lambda request: requests.append(request.url))
    page.locator('#design-open').click()
    preview = page.frame_locator('#design-frame')
    expect(preview.locator('body')).to_have_attribute('data-render-state', 'ready')
    expect(preview.locator('.designer-page')).to_have_count(1)
    page.locator('[data-module="page_footer"]').click()
    page.locator('[data-property="page_footer_style"][data-value="columns"]').click()
    expect(preview.locator('body')).to_have_attribute('data-design-footer-position', 'page')
    page.locator('#design-back').click()
    page.locator('#design-sample').select_option('long')
    expect(preview.locator('.designer-page').nth(1)).to_be_attached()
    expect(page.locator('#design-preview-status')).to_be_empty()
    count = preview.locator('.designer-page').count()
    assert count >= 2
    expect(preview.locator('[data-design-module="page_footer"]')).to_have_count(count)
    dimensions = preview.locator('.designer-page').evaluate_all('''nodes => nodes.map(node => {
        const rect = node.getBoundingClientRect();
        return [rect.width, rect.height, rect.top];
    })''')
    for index, (width, height, top) in enumerate(dimensions):
        assert width / height == pytest.approx(210 / 297, abs=.001)
        if index:
            assert top - dimensions[index-1][2] - dimensions[index-1][1] == pytest.approx(24, abs=.02)
    assert page.locator('#design-frame').evaluate('el => getComputedStyle(el).colorScheme') == 'normal'

    table = preview.locator('.designer-page').nth(1).locator('[data-design-module="table"]')
    table.click()
    expect(page.locator('[data-options="table"]')).to_be_visible()
    expect(preview.locator('.designer-page').nth(1)).to_have_attribute('data-rendered', 'true')
    # Focus the clicked page's table, rather than jumping back to page one.
    expect(page.locator('#design-preview-back')).to_be_visible()
    page.wait_for_function("document.getElementById('design-canvas').scrollTop > 0")
    expect(table).to_be_in_viewport()
    page.locator('[data-property="table"][data-value="plain"]').click()
    expect(preview.locator('body')).to_have_attribute('data-design-table', 'plain')
    expect(page.locator('#design-preview-status')).to_be_empty()
    expect(table).to_be_in_viewport()
    # Last-page canvas actually paints; the hit areas are not empty HTML pages.
    preview.locator('[data-design-module="footer"]').last.click()
    expect(preview.locator('.designer-page').last).to_have_attribute('data-rendered', 'true')
    assert preview.locator('.designer-page canvas').last.evaluate('''canvas => {
        const pixels = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data;
        let ink = 0;
        for (let i = 0; i < pixels.length; i += 4) if (pixels[i+3] && pixels[i] < 180) ink++;
        return ink > 1000;
    }''')
    page.locator('#design-back').click()
    page.locator('#design-sample').select_option('short')
    expect(preview.locator('.designer-page')).to_have_count(1)
    expect(preview.locator('body')).to_have_attribute('data-render-state', 'ready')
    expect(preview.locator('body')).to_have_attribute('data-design-table', 'plain')
    expect(preview.locator('[data-design-module="page_footer"]')).to_have_count(1)
    assert not [url for url in requests if not url.startswith((live_page[1] + '/', 'blob:' + live_page[1] + '/'))]


@pytest.mark.parametrize('language,label', [('de', 'Seitenfußzeile · Aus'), ('en', 'Page footer · Off')])
@pytest.mark.parametrize('sample', ['short', 'long'])
def test_designer_off_page_footer_is_selectable_without_enabling_it(live_page, language, label, sample):
    from playwright.sync_api import expect

    page, base = live_page
    page.context.add_cookies([{'name': 'lang', 'value': language, 'url': base}])
    page = open_editor(live_page)
    page.emulate_media(reduced_motion='reduce')
    page.locator('#design-open').click()
    preview = page.frame_locator('#design-frame')
    expect(preview.locator('body')).to_have_attribute('data-render-state', 'ready')
    status = page.locator('#design-status').inner_text()
    page.locator('#design-sample').select_option(sample)
    if sample == 'long':
        expect(preview.locator('.designer-page').nth(1)).to_be_attached()
    expect(page.locator('#design-preview-status')).to_be_empty()
    count = preview.locator('.designer-page').count()
    placeholders = preview.locator('[data-design-module="page_footer"][data-placeholder="true"]')
    expect(placeholders).to_have_count(count)
    target = placeholders.last
    expect(target).to_have_accessible_name(label)
    expect(target).to_have_text('')
    expect(page.locator('#design-paper')).to_have_attribute('data-scale-state', 'ready')
    page.locator('#design-editor-tab').hover()
    expect(target).to_have_css('border-top-width', '0px')
    expect(target).to_have_css('outline-style', 'none')
    target.hover()
    expect(target).to_have_css('outline-style', 'dashed')
    target.click()
    expect(target).to_have_css('outline-style', 'solid')
    expect(page.locator('[data-options="page_footer"]')).to_be_visible()
    expect(page.locator('[data-property="page_footer_style"][data-value="off"]')).to_have_attribute('aria-pressed', 'true')
    expect(preview.locator('body')).to_have_attribute('data-design-footer-position', 'flow')
    expect(page.locator('#design-status')).to_have_text(status)
    expect(page.locator('#design-reset-section')).to_be_disabled()
    expect(page.locator('#design-preview-back')).to_be_visible()
    expect(target).to_be_in_viewport()
    page.locator('#design-back').click()
    target.press('Enter')
    expect(page.locator('[data-options="page_footer"]')).to_be_visible()
    expect(target).to_be_in_viewport()
    page.locator('[data-property="page_footer_style"][data-value="compact"]').click()
    expect(preview.locator('body')).to_have_attribute('data-design-footer-position', 'page')
    expect(placeholders).to_have_count(0)
    page.locator('[data-property="page_footer_style"][data-value="off"]').click()
    expect(preview.locator('body')).to_have_attribute('data-design-footer-position', 'flow')
    expect(placeholders).to_have_count(count)
    expect(target).to_be_in_viewport()
    assert page.locator('#design-canvas').evaluate('el => el.scrollWidth <= el.clientWidth + 1')


def test_designer_renderer_failure_keeps_native_pdf_available(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    page.route('**/vendor/pdfjs/pdf.mjs', lambda route: route.abort())
    page.locator('#design-open').click()
    preview = page.frame_locator('#design-frame')
    expect(preview.locator('body')).to_have_attribute('data-render-state', 'error')
    expect(page.locator('#design-preview-status')).not_to_be_empty()
    with page.expect_response(lambda response: '/designs/preview' in response.url) as result:
        page.locator('#design-pdf').click()
    assert result.value.headers['content-type'] == 'application/pdf'
    assert result.value.body().startswith(b'%PDF-')
    expect(page.locator('#design-pdf-frame')).to_be_visible()
    expect(page.locator('#design-preview-status')).to_be_empty()


def test_designer_long_combination_previews_stay_inside_paper(live_page):
    from test_designer_layout_matrix import CASES, invoice_data

    page, base = live_page
    page.goto(base)
    for case in CASES:
        html, _ = m.render_invoice_preview(*invoice_data(case, count=8), mode='designer')
        page.set_content(html)
        page.evaluate('document.fonts.ready')
        result = page.evaluate('''() => {
            const body = document.body.getBoundingClientRect();
            const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
            const errors = [];
            while (walker.nextNode()) {
                const node = walker.currentNode;
                if (!node.textContent.trim()) continue;
                const range = document.createRange(); range.selectNodeContents(node);
                for (const rect of range.getClientRects()) {
                    if (rect.left < body.left + 18 * 96 / 25.4 - 1 || rect.right > body.right - 18 * 96 / 25.4 + 1)
                        errors.push(node.textContent.trim().slice(0, 60));
                }
            }
            const footer = document.querySelector('.page-footer');
            if (footer && footer.getBoundingClientRect().top < document.querySelector('.payment-end').getBoundingClientRect().bottom + 10)
                errors.push('Footer overlaps the closing section');
            return errors;
        }''')
        assert not result, (case, result)


@pytest.mark.parametrize('language', ('de', 'en'))
def test_designer_table_header_and_stripes_are_independent_and_saved(live_page, language):
    from playwright.sync_api import expect

    page, base = live_page
    page.context.add_cookies([{'name': 'lang', 'value': language, 'url': base}])
    page = open_editor(live_page)
    page.emulate_media(reduced_motion='reduce')
    page.locator('#design-open').click()
    page.locator('[data-module="table"]').click()
    preview = page.frame_locator('#design-frame')
    stripes = page.get_by_role('checkbox', name='Zeilenstreifen' if language == 'de' else 'Striped rows', exact=True)
    expect(stripes).not_to_be_checked()
    stripes.focus()
    stripes.press('Space')
    expect(preview.locator('body')).to_have_attribute('data-design-table-stripes', 'on')
    for header in ('plain', 'tint', 'band', 'classic'):
        page.locator(f'[data-property="table"][data-value="{header}"]').click()
        expect(preview.locator('body')).to_have_attribute('data-design-table', header)
        expect(preview.locator('body')).to_have_attribute('data-design-table-stripes', 'on')
        expect(stripes).to_be_checked()
    page.locator('[data-property="table"][data-value="tint"]').click()
    stripes.uncheck()
    expect(preview.locator('body')).to_have_attribute('data-design-table-stripes', 'off')
    page.locator('#design-undo').click()
    expect(stripes).to_be_checked()
    expect(page.locator('[data-property="table"][data-value="tint"]')).to_have_attribute('aria-pressed', 'true')
    page.locator('#design-reset-section').click()
    expect(stripes).not_to_be_checked()
    expect(page.locator('[data-property="table"][data-value="classic"]')).to_have_attribute('aria-pressed', 'true')
    page.locator('#design-undo').click()
    expect(stripes).to_be_checked()
    page.locator('#design-save').click()
    expect(page.locator('#invoice-designer')).not_to_be_visible()
    page.locator('#design-open').click()
    page.locator('[data-module="table"]').click()
    expect(stripes).to_be_checked()
    expect(page.locator('[data-property="table"][data-value="tint"]')).to_have_attribute('aria-pressed', 'true')
    expect(preview.locator('body')).to_have_attribute('data-design-table', 'tint')
    expect(preview.locator('body')).to_have_attribute('data-design-table-stripes', 'on')


@pytest.mark.parametrize('language', ('de', 'en'))
def test_designer_split_header_keeps_alignment_choices_and_saves(live_page, language):
    from playwright.sync_api import expect

    page, base = live_page
    page.context.add_cookies([{'name': 'lang', 'value': language, 'url': base}])
    page = open_editor(live_page)
    page.emulate_media(reduced_motion='reduce')
    page.locator('#design-open').click()
    page.locator('[data-module="header"]').click()
    page.locator('[data-property="logo_align"][data-value="center"]').click()
    page.locator('[data-property="header"][data-value="split"]').click()
    expect(page.locator('#design-logo-alignment')).to_be_hidden()
    expect(page.locator('#design-sender-alignment')).to_be_visible()
    expect(page.locator('#design-recipient-alignment')).to_be_hidden()
    expect(page.locator('[data-property="recipient_position"]')).to_have_count(0)
    expect(page.locator('#design-logo-vertical-alignment')).to_be_visible()
    placeholder = page.locator('#design-logo-placeholder')
    expect(placeholder).to_be_visible()
    expect(placeholder).to_contain_text('Platzhalter' if language == 'de' else 'placeholder')
    page.locator('[data-property="header"][data-value="right"]').click()
    expect(placeholder).to_be_hidden()
    expect(page.frame_locator('#design-frame').locator('body')).to_have_attribute('data-design-header', 'right')
    page.locator('#design-undo').click()
    expect(placeholder).to_be_visible()
    for alignment in ('top', 'middle', 'bottom'):
        page.locator(f'[data-property="logo_vertical_align"][data-value="{alignment}"]').press('Space')
        expect(page.frame_locator('#design-frame').locator('body')).to_have_attribute('data-design-logo-vertical-align', alignment)
    page.locator('#design-undo').click()
    expect(page.locator('[data-property="logo_vertical_align"][data-value="middle"]')).to_have_attribute('aria-pressed', 'true')
    page.locator('#design-redo').click()
    page.locator('#design-back').click()
    page.locator('#design-logo-preview').select_option('wide')
    page.locator('[data-module="header"]').click()
    page.locator('[data-property="sender_align"][data-value="right"]').click()
    preview = page.frame_locator('#design-frame')
    expect(preview.locator('body')).to_have_attribute('data-design-header', 'split')
    expect(preview.locator('body')).to_have_attribute('data-design-sender-align', 'right')
    expect(preview.locator('body')).to_have_attribute('data-design-recipient-position', 'left')
    expect(preview.locator('body')).to_have_attribute('data-render-state', 'ready')
    expect(placeholder).to_be_hidden()
    page.locator('[data-property="header"][data-value="right"]').click()
    expect(page.locator('#design-logo-alignment')).to_be_visible()
    expect(page.locator('#design-logo-vertical-alignment')).to_be_hidden()
    expect(page.locator('[data-property="logo_vertical_align"]:disabled')).to_have_count(3)
    expect(page.locator('[data-property="logo_align"][data-value="center"]')).to_have_attribute('aria-pressed', 'true')
    page.locator('#design-undo').click()
    expect(page.locator('#design-logo-alignment')).to_be_hidden()
    page.locator('#design-save').click()
    expect(page.locator('#invoice-designer')).not_to_be_visible()
    page.locator('#design-open').click()
    page.locator('[data-module="header"]').click()
    expect(page.locator('[data-property="header"][data-value="split"]')).to_have_attribute('aria-pressed', 'true')
    expect(preview.locator('body')).to_have_attribute('data-design-header', 'split')
    expect(placeholder).to_be_visible()
    expect(page.locator('[data-property="logo_vertical_align"][data-value="bottom"]')).to_have_attribute('aria-pressed', 'true')
    expect(preview.locator('body')).to_have_attribute('data-design-logo-vertical-align', 'bottom')
    page.locator('[data-property="logo_vertical_align"][data-value="middle"]').click()
    page.locator('#design-reset-section').click()
    expect(page.locator('[data-property="logo_vertical_align"][data-value="bottom"]')).to_have_attribute('aria-pressed', 'true')


def test_designer_variant_switches_keep_gaps_and_use_full_preview_height(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    page.locator('#design-open').click()
    expect(page.locator('#design-save')).to_be_enabled()
    preview = page.frame_locator('#design-frame')
    expect(preview.locator('[data-design-module="footer"]')).to_be_visible()

    def measure():
        preview.locator('body').evaluate('el => el.ownerDocument.fonts.ready')
        return preview.locator('body').evaluate('''() => {
            const rect = module => document.querySelector(`[data-design-module="${module}"]`).getBoundingClientRect();
            const header = rect('header'), details = rect('details'), table = rect('table');
            const total = rect('total'), closing = rect('footer');
            return {header: [header.x, header.y, header.width, header.height],
                gaps: [details.top-header.bottom, total.top-table.bottom, closing.top-total.bottom],
                tableHeight: table.height, totalHeight: total.height};
        }''')

    def edit(action):
        height = page.locator('#design-canvas').bounding_box()['height']
        preview.locator('body').evaluate('el => el.ownerDocument.defaultView.spacingCheckPending = true')
        action()
        assert page.locator('#design-canvas').bounding_box()['height'] == pytest.approx(height, abs=.1)
        page.wait_for_function("document.getElementById('design-frame').contentWindow.spacingCheckPending !== true")
        expect(page.locator('#design-preview-status')).to_be_empty()
        return measure()

    def assert_gaps(boxes):
        assert boxes['gaps'] == pytest.approx([10 * 96 / 25.4, 0, 6 * 96 / 25.4], abs=.1)
        # Neither an empty status row nor loading feedback should resize the canvas.
        dimensions = page.evaluate('''() => {
            const canvas = document.querySelector('#design-canvas').getBoundingClientRect();
            const stage = document.querySelector('.design-stage').getBoundingClientRect();
            return [canvas.bottom, stage.bottom, canvas.height];
        }''')
        assert dimensions[0] == pytest.approx(dimensions[1], abs=.1)
        return dimensions

    original = measure()
    assert_gaps(original)
    changed = edit(page.locator('[data-color="#315C85"]').click)
    assert changed['header'] == pytest.approx(original['header'], abs=.1)
    assert_gaps(changed)
    for section, prop, values in [('header', 'header', ('center', 'line', 'right')),
                                  ('details', 'details', ('right', 'row', 'left')),
                                  ('table', 'table', ('band', 'tint', 'plain', 'classic')),
                                  ('total', 'total', ('line', 'accent', 'classic')),
                                  ('footer', 'footer', ('columns', 'compact', 'stacked'))]:
        preview.locator(f'[data-design-module="{section}"]').first.click()
        for value in values:
            changed = edit(page.locator(f'[data-property="{prop}"][data-value="{value}"]').click)
            assert_gaps(changed)
            if prop in ('table', 'total'):
                assert changed['tableHeight'] == pytest.approx(original['tableHeight'], abs=.1)
                assert changed['totalHeight'] == pytest.approx(original['totalHeight'], abs=.1)
    page.locator('#design-back').click()
    page.locator('[data-module="page_footer"]').click()
    assert_gaps(edit(page.locator('[data-property="page_footer_style"][data-value="columns"]').click))
    for value in ('four_columns', 'two_columns', 'compact', 'columns'):
        assert_gaps(edit(page.locator(f'[data-property="page_footer_style"][data-value="{value}"]').click))
    assert_gaps(edit(page.locator('[data-property="page_footer_style"][data-value="off"]').click))


def test_designer_section_navigation_keeps_edits_and_reveals_required_settings(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    page.set_viewport_size({'width': 1280, 'height': 720})
    page.locator('#design-open').click()
    expect(page.locator('#design-save')).to_be_enabled()
    expect(page.locator('#design-templates-panel')).not_to_be_visible()
    page.locator('[data-property="font"][data-value="serif"]').click()
    page.locator('#design-manage').click()
    page.locator('#design-name').fill('')
    page.locator('#design-editor-tab').click()
    preview = page.frame_locator('#design-frame')
    preview.locator('[data-design-module="header"]').click()
    expect(page.locator('[data-options="header"]')).to_be_visible()
    expect(page.locator('[data-options="global"]')).not_to_be_visible()
    expect(page.locator('#design-back')).to_have_text('Zurück zu allgemeinen Einstellungen')
    expect(page.locator('#design-preview-back')).to_be_visible()
    assert page.locator('.design-controls').evaluate('element => element.scrollTop') == 0
    expect(page.locator('[data-property="header"]').first).to_be_in_viewport()
    page.locator('[data-property="recipient_align"][data-value="middle"]').click()
    page.locator('#design-preview-back').click()
    expect(page.locator('#design-preview-back')).to_be_hidden()
    expect(page.locator('[data-property="font"][data-value="serif"]')).to_be_focused()
    expect(page.locator('[data-property="font"][data-value="serif"]')).to_have_attribute('aria-pressed', 'true')
    page.locator('[data-module="header"]').click()
    expect(page.locator('[data-property="recipient_align"][data-value="middle"]')).to_have_attribute('aria-pressed', 'true')
    page.locator('#design-back').click()
    expect(page.locator('[data-options="global"]')).to_be_visible()
    page.locator('[data-module="header"]').click()
    page.locator('#design-save').click()
    expect(page.locator('#design-name')).to_be_focused()
    expect(page.locator('#design-name')).to_have_attribute('aria-invalid', 'true')
    expect(page.locator('#design-manage')).to_have_attribute('aria-selected', 'true')
    expect(page.locator('#design-back')).not_to_be_visible()
    expect(page.locator('#design-preview-back')).not_to_be_visible()
    expect(page.locator('#design-error')).to_be_visible()
    expect(page.locator('#invoice-designer')).to_be_visible()
    page.locator('#design-close').click()
    discard = page.locator('#design-discard-confirm')
    delete_customer = page.locator('#cust-delete-confirm')
    for prop in ('color', 'background-color'):
        expected = delete_customer.evaluate('(el, prop) => getComputedStyle(el).getPropertyValue(prop)', prop)
        expect(discard).to_have_css(prop, expected)
    discard.click()


@pytest.mark.parametrize('language', ['de', 'en'])
def test_designer_tabs_preserve_draft_and_select_included_or_saved_templates(live_page, language):
    from playwright.sync_api import expect

    import invoice_design as design

    identity = 'd' * 32
    name = 'Eigene Vorlage · Studio <Nordlicht> mit langem Vorlagennamen'
    path = m.SELLER_FILE.parent / design.FILE_NAME
    m._write_json(path, {'version': 1, 'templates': {
        identity: {'name': name, 'settings': design.DEFAULT | {'font': 'serif'}},
    }, 'assignments': {'default': identity}})
    before = path.read_bytes()
    page, base = live_page
    page.context.add_cookies([{'name': 'lang', 'value': language, 'url': base}])
    page = open_editor(live_page)
    page.emulate_media(reduced_motion='reduce')
    page.locator('#design-open').click()
    expect(page.locator('#design-save')).to_be_enabled()
    editor_tab = page.get_by_role('tab', name='Rechnungsdesign' if language == 'de' else 'Invoice design', exact=True)
    templates_tab = page.get_by_role('tab', name='Vorlagen' if language == 'de' else 'Templates', exact=True)
    expect(editor_tab).to_have_attribute('aria-selected', 'true')
    page.locator('[data-module="footer"]').click()
    page.locator('#design-signoff').fill('Warm regards')
    templates_tab.click()
    expect(page.locator('#design-editor-panel')).not_to_be_visible()
    expect(page.locator('#design-bundled-templates button')).to_have_count(len(design.BUNDLED))
    expect(page.locator('#design-own-templates .design-template-name')).to_have_text(name)
    expect(page.locator('#design-own-templates button')).to_have_attribute('aria-pressed', 'true')
    expect(page.locator('#design-empty-templates')).not_to_be_visible()
    expect(page.locator('#design-original-hint')).to_be_hidden()
    expect(page.locator('#design-back')).not_to_be_visible()
    expect(page.locator('#design-preview-back')).to_be_hidden()
    page.locator('#design-name').fill('Mein neuer Name')
    page.locator('#design-copy').check()
    # Merely revisiting either tab (or the selected template) keeps every draft field.
    page.locator('#design-own-templates button').click()
    expect(page.locator('#design-discard')).not_to_be_visible()
    editor_tab.click()
    expect(page.locator('[data-options="footer"]')).to_be_visible()
    expect(page.locator('#design-signoff')).to_have_value('Warm regards')
    preview = page.frame_locator('#design-frame')
    expect(preview.locator('[data-design-module="footer"]')).to_be_in_viewport()
    editor_tab.press('ArrowRight')
    expect(templates_tab).to_be_focused()
    expect(templates_tab).to_have_attribute('aria-selected', 'true')
    expect(page.locator('#design-name')).to_have_value('Mein neuer Name')
    expect(page.locator('#design-copy')).to_be_checked()
    templates_tab.press('Home')
    expect(editor_tab).to_be_focused()
    editor_tab.press('End')
    expect(templates_tab).to_be_focused()
    templates_tab.press('ArrowLeft')
    expect(editor_tab).to_be_focused()
    templates_tab.click()
    # Only changing the selected template asks before replacing unsaved edits.
    page.locator('[data-template-id="standard"]').click()
    expect(page.locator('#design-discard')).to_be_visible()
    page.locator('#design-keep').click()
    expect(page.locator('#design-own-templates button')).to_have_attribute('aria-pressed', 'true')
    page.locator('[data-template-id="standard"]').click()
    page.locator('#design-discard-confirm').click()
    expect(page.locator('[data-template-id="standard"]')).to_have_attribute('aria-pressed', 'true')
    expect(preview.locator('body')).to_have_attribute('data-design-font', 'sans')
    expect(page.locator('#design-original-hint')).to_be_visible()
    page.locator('#design-own-templates button').click()
    expect(preview.locator('body')).to_have_attribute('data-design-font', 'serif')
    expect(page.locator('#design-original-hint')).to_be_hidden()
    assert path.read_bytes() == before
    # Selecting a preview section also returns from Templates to the designer.
    preview.locator('[data-design-module="header"]').click()
    expect(editor_tab).to_have_attribute('aria-selected', 'true')
    expect(page.locator('[data-options="header"]')).to_be_visible()
    templates_tab.click()
    page.locator('[data-template-id="standard"]').click()
    page.locator('#design-save').click()
    expect(page.locator('#invoice-designer')).not_to_be_visible()
    saved = json.loads(path.read_text())
    assert 'default' not in saved['assignments']
    assert saved['templates'][identity]['name'] == name


@pytest.mark.parametrize('language', ['de', 'en'])
def test_designer_deletes_only_custom_templates_after_confirmation(live_page, language):
    from playwright.sync_api import expect

    import invoice_design as design

    identity, unused, other = 'd' * 32, 'e' * 32, 'b' * 32
    name = 'Studio <Nordlicht> · Straße'
    root = m.SELLER_FILE.parent
    other_dir = root / 'issuers' / other
    other_dir.mkdir(parents=True)
    seller = json.loads(m.SELLER_FILE.read_text(encoding='utf-8'))
    m._write_json(other_dir / 'seller.json', seller | {'name': 'Second Example Studio'})
    store = root / design.FILE_NAME
    m._write_json(store, {'version': 1, 'templates': {
        identity: {'name': name, 'settings': design.DEFAULT | {'font': 'serif'}},
        unused: {'name': 'Unused design', 'settings': design.DEFAULT},
    }, 'assignments': {'default': identity, other: identity}})
    before = store.read_bytes()
    page, base = live_page
    page.context.add_cookies([{'name': 'lang', 'value': language, 'url': base}])
    page = open_editor(live_page)
    page.locator('[name="description"]').fill('Keep this unfinished invoice')
    page.locator('#design-open').click()
    page.locator('#design-manage').click()
    delete = page.locator('#design-delete')
    expect(delete).to_have_text('Vorlage löschen' if language == 'de' else 'Delete template')
    page.locator('#design-name').fill('Unsaved rename')
    delete.click()
    confirmation = page.locator('#design-delete-dialog')
    expect(confirmation).to_be_visible()
    expect(page.locator('#design-delete-name')).to_have_text(name)
    expect(page.locator('#design-delete-users li')).to_have_text([seller['name'], 'Second Example Studio'])
    expect(page.locator('#design-delete-unsaved')).to_be_visible()
    expect(page.locator('#design-delete-cancel')).to_be_focused()
    page.locator('#design-delete-cancel').click()
    expect(confirmation).to_be_hidden()
    expect(delete).to_be_focused()
    expect(page.locator('#design-name')).to_have_value('Unsaved rename')
    assert store.read_bytes() == before
    delete.click()
    page.keyboard.press('Escape')
    expect(confirmation).to_be_hidden()
    expect(page.locator('#invoice-designer')).to_be_visible()
    expect(page.locator('#design-discard')).to_be_hidden()
    assert store.read_bytes() == before
    delete.click()
    page.locator('#design-delete-confirm').click()
    expect(confirmation).to_be_hidden()
    expect(page.locator(f'[data-template-id="{identity}"]')).to_have_count(0)
    expect(page.locator('[data-template-id="standard"]')).to_be_focused()
    expect(page.locator('#design-undo')).to_be_disabled()
    expect(page.locator('#design-redo')).to_be_disabled()
    expect(page.locator('#design-status')).to_have_text('Vorlage gelöscht.' if language == 'de' else 'Template deleted.')
    after = design.read(root)
    assert set(after['templates']) == {unused}
    assert after['assignments'] == {}
    expect(delete).to_be_hidden()
    preview = page.frame_locator('#design-frame')
    expect(preview.locator('body')).to_have_attribute('data-design-font', 'sans')
    for bundled in design.BUNDLED:
        page.locator(f'[data-template-id="{bundled}"]').click()
        expect(delete).to_be_hidden()
    page.locator(f'[data-template-id="{unused}"]').click()
    delete.click()
    expect(page.locator('#design-delete-users')).to_be_hidden()
    expect(page.locator('#design-delete-unsaved')).to_be_hidden()
    expect(page.locator('#design-delete-usage')).to_have_text(
        'Diese Vorlage wird von keinem Aussteller verwendet.' if language == 'de' else 'No issuer is using this template.')
    page.locator('#design-delete-confirm').click()
    expect(page.locator('#design-empty-templates')).to_be_visible()
    expect(delete).to_be_hidden()
    page.locator('#design-close').click()
    expect(page.locator('#invoice-designer')).to_be_hidden()
    expect(page.locator('[name="description"]')).to_have_value('Keep this unfinished invoice')
    page.locator('#design-open').click()
    page.locator('#design-manage').click()
    expect(page.locator('#design-own-templates button')).to_have_count(0)
    expect(page.locator('[data-template-id="standard"]')).to_have_attribute('aria-pressed', 'true')


def test_designer_failed_delete_preserves_template_and_unsaved_edits(live_page):
    from playwright.sync_api import expect

    import invoice_design as design

    identity = 'd' * 32
    store = m.SELLER_FILE.parent / design.FILE_NAME
    m._write_json(store, {'version': 1, 'templates': {
        identity: {'name': 'Saved design', 'settings': design.DEFAULT},
    }, 'assignments': {'default': identity}})
    before = store.read_bytes()
    page = open_editor(live_page)
    page.locator('#design-open').click()
    page.locator('[data-property="font"][data-value="serif"]').click()
    page.locator('#design-manage').click()
    page.locator('#design-name').fill('Keep this rename')
    page.route('**/designs/save?*', lambda route: route.fulfill(status=500, json={'error': 'Delete failed'}))
    page.locator('#design-delete').click()
    page.locator('#design-delete-confirm').click()
    expect(page.locator('#design-delete-dialog')).to_be_hidden()
    expect(page.locator('#design-error')).to_contain_text('Delete failed')
    expect(page.locator('#design-name')).to_have_value('Keep this rename')
    expect(page.locator(f'[data-template-id="{identity}"]')).to_have_attribute('aria-pressed', 'true')
    expect(page.locator('#design-undo')).to_be_enabled()
    assert store.read_bytes() == before
    page.locator('#design-editor-tab').click()
    expect(page.locator('[data-property="font"][data-value="serif"]')).to_have_attribute('aria-pressed', 'true')


def test_designer_details_line_toggle_width_and_save(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    page.locator('#design-open').click()
    expect(page.locator('#design-save')).to_be_enabled()
    preview = page.frame_locator('#design-frame')
    preview.locator('[data-design-module="details"]').click()
    expect(page.locator('#design-details-line')).to_have_value('none')
    expect(page.locator('#design-details-line-width')).to_be_disabled()
    expect(page.locator('#design-details-line-controls')).to_be_hidden()
    for layout in ('left', 'right', 'row'):
        page.locator(f'[data-property="details"][data-value="{layout}"]').click()
        expect(preview.locator('body')).to_have_attribute('data-design-details', layout)
        expect(page.locator('#design-details-line')).to_have_value('none')
        page.locator('#design-details-line').select_option('top')
        expect(page.locator('#design-details-line-controls')).to_be_visible()
        page.locator('#design-details-line-width').select_option('50')
        page.locator('#design-details-line-weight').select_option('2')
        expect(preview.locator('body')).to_have_attribute('data-design-details-line', 'top')
        expect(preview.locator('body')).to_have_attribute('data-design-details-line-width', '50')
        expect(preview.locator('body')).to_have_attribute('data-design-details-line-weight', '2')
        expect(preview.locator('body')).to_have_attribute('data-render-state', 'ready')
        with_line = preview.locator('[data-design-module="details"]').screenshot()
        page.locator('#design-details-line').select_option('none')
        expect(preview.locator('body')).to_have_attribute('data-design-details-line', 'none')
        expect(preview.locator('body')).to_have_attribute('data-render-state', 'ready')
        assert preview.locator('[data-design-module="details"]').screenshot() != with_line
        expect(page.locator('#design-details-line-weight')).to_be_disabled()
        expect(page.locator('#design-details-line-controls')).to_be_hidden()
        expect(page.locator('#design-details-line-width')).to_have_value('50')
        expect(page.locator('#design-details-line-weight')).to_have_value('2')
    page.locator('#design-details-line').select_option('top')
    page.locator('#design-manage').click()
    page.locator('#design-name').fill('Linie-Test')
    page.locator('#design-save').click()
    expect(page.locator('#invoice-designer')).not_to_be_visible()
    page.locator('#design-open').click()
    expect(page.locator('#design-save')).to_be_enabled()
    preview.locator('[data-design-module="details"]').click()
    expect(page.locator('#design-details-line')).to_have_value('top')
    expect(page.locator('#design-details-line-width')).to_have_value('50')
    expect(page.locator('#design-details-line-weight')).to_have_value('2')
    page.locator('#design-close').click()


def test_designer_line_positions_save_for_each_block_and_fonts_offer_two_choices(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    page.locator('#design-open').click()
    expect(page.locator('[data-property="font"]')).to_have_count(2)
    expect(page.locator('[data-property="font"][data-value="mono"]')).to_have_count(0)
    preview = page.frame_locator('#design-frame')
    for block in ('header', 'details', 'page_footer'):
        page.locator(f'[data-module="{block}"]').click()
        control = page.locator('#design-' + block.replace('_', '-') + '-line')
        if block == 'page_footer':
            expect(control).to_be_disabled()
            page.locator('[data-property="page_footer_style"][data-value="columns"]').click()
        for position in ('none', 'top', 'bottom', 'both'):
            control.select_option(position)
            expect(preview.locator('body')).to_have_attribute('data-design-' + block.replace('_', '-') + '-line', position)
            expect(preview.locator('body')).to_have_attribute('data-render-state', 'ready')
        if block == 'details':
            page.locator('#design-details-line-weight').select_option('0.5')
            expect(preview.locator('body')).to_have_attribute('data-design-details-line-weight', '0.5')
            expect(preview.locator('body')).to_have_attribute('data-render-state', 'ready')
            # Both thin rules must actually paint on a non-Retina canvas too.
            ink = preview.locator('[data-design-module="details"]').evaluate('''el => {
                const canvas = el.parentElement.querySelector('canvas');
                const scale = canvas.width / parseFloat(el.parentElement.style.width);
                const x = parseFloat(el.style.left), y = parseFloat(el.style.top);
                const w = parseFloat(el.style.width), h = parseFloat(el.style.height);
                return [y, y+h-1].map(row => {
                    const pixels = canvas.getContext('2d').getImageData(x*scale, row*scale, w*scale, Math.ceil(scale)).data;
                    let ink = 0;
                    for (let i=0; i<pixels.length; i+=4) if (pixels[i]<240 && pixels[i+3]) ink++;
                    return ink;
                });
            }''')
            assert min(ink) > 100
        prefix = '#design-' + block.replace('_', '-') + '-line'
        gap = page.locator(prefix + '-gap')
        expect(gap).to_have_value('balanced')
        for distance in ('near', 'balanced', 'far'):
            gap.select_option(distance)
            expect(preview.locator('body')).to_have_attribute('data-design-' + block.replace('_', '-') + '-line-gap', distance)
            expect(preview.locator('body')).to_have_attribute('data-render-state', 'ready')
        styles = page.locator(prefix + '-style')
        expect(styles.get_by_role('button')).to_have_count(4)
        expect(styles.locator('svg.design-line-sample')).to_have_count(4)
        for style, weight in [('dotted', '0.5'), ('dashed', '1'), ('hatched', '2')]:
            styles.locator(f'[data-value="{style}"]').click()
            page.locator(prefix + '-weight').select_option(weight)
            expect(preview.locator('body')).to_have_attribute('data-design-' + block.replace('_', '-') + '-line-style', style)
            expect(preview.locator('body')).to_have_attribute('data-design-' + block.replace('_', '-') + '-line-weight', weight)
            expect(preview.locator('body')).to_have_attribute('data-render-state', 'ready')
            expect(styles.locator('[aria-pressed="true"]')).to_have_count(1)
            stroke = styles.locator(f'[data-value="{style}"] svg.design-line-sample').evaluate('''el => el.querySelector('circle')
                ? 2 * Number(el.querySelector('circle').getAttribute('r')) : parseFloat(getComputedStyle(el.querySelector('path')).strokeWidth)''')
            assert stroke == float(weight)
        # A fixed vector tile must repeat evenly across both rules, in each block.
        # Compare canvas pixels one tile apart; a scaled repeating gradient drifts.
        pattern = preview.locator(f'[data-design-module="{block}"]').first.evaluate('''el => {
            const canvas = el.parentElement.querySelector('canvas'), scale = 2;
            const x = parseFloat(el.style.left), y = parseFloat(el.style.top);
            const w = parseFloat(el.style.width), h = parseFloat(el.style.height);
            return [y, y+h-4].map(row => {
                const width = Math.floor((w-24)*scale), height = 4*scale;
                const pixels = canvas.getContext('2d').getImageData(Math.round((x+12)*scale), Math.round(row*scale), width, height).data;
                let difference = 0, ink = 0;
                for (let dy=0; dy<height; dy++) for (let dx=0; dx<width-12; dx++) {
                    const i=(dy*width+dx)*4;
                    difference += Math.abs(pixels[i]-pixels[i+12*4]);
                    ink += 255-pixels[i];
                }
                return {difference:difference/((width-12)*height),ink:ink/((width-12)*height)};
            });
        }''')
        assert all(p['ink'] > 20 and p['difference'] < 4 for p in pattern), (block, pattern)
        control.select_option('none')
        expect(page.locator(prefix + '-controls')).to_be_hidden()
        expect(styles.locator('button').first).to_be_disabled()
        control.select_option('both')
        expect(page.locator(prefix + '-controls')).to_be_visible()
        expect(styles.locator('[data-value="hatched"]')).to_have_attribute('aria-pressed', 'true')
        expect(page.locator(prefix + '-weight')).to_have_value('2')
        expect(gap).to_have_value('far')
        if block == 'details':
            line_alignment = page.locator('#design-details-line-alignment')
            expect(line_alignment).to_be_hidden()
            page.locator('#design-details-line-width').select_option('50')
            expect(line_alignment).to_be_visible()
            # The previous full-width preview also reports the default "left".
            # Wait for the new width before checking alignment changes.
            expect(preview.locator('body')).to_have_attribute('data-design-details-line-width', '50')
            for alignment in ('left', 'center', 'right'):
                page.locator('#design-details-line-align').select_option(alignment)
                expect(page.locator('#design-preview-status')).to_be_empty()
                expect(preview.locator('body')).to_have_attribute('data-design-details-line-align', alignment)
            page.locator('#design-details-line-width').select_option('100')
            expect(line_alignment).to_be_hidden()
            expect(page.locator('#design-details-line-align')).to_be_disabled()
            page.locator('#design-details-line-width').select_option('50')
            expect(page.locator('#design-details-line-align')).to_have_value('right')
        page.locator('#design-back').click()
    page.locator('#design-manage').click()
    page.locator('#design-name').fill('Linienpositionen')
    page.locator('#design-save').click()
    expect(page.locator('#invoice-designer')).not_to_be_visible()
    page.locator('#design-open').click()
    expect(page.locator('#design-save')).to_be_enabled()
    page.locator('#design-sample').select_option('long')
    expect(preview.locator('.designer-page').nth(1)).to_be_attached()
    for block in ('header', 'details', 'page_footer'):
        page.locator(f'[data-module="{block}"]').click()
        expect(page.locator('#design-' + block.replace('_', '-') + '-line')).to_have_value('both')
        expect(page.locator(f'[data-property="{block}_line_style"][data-value="hatched"]')).to_have_attribute('aria-pressed', 'true')
        expect(page.locator('#design-' + block.replace('_', '-') + '-line-weight')).to_have_value('2')
        expect(page.locator('#design-' + block.replace('_', '-') + '-line-gap')).to_have_value('far')
        page.locator('#design-back').click()
    expect(preview.locator('[data-design-module="page_footer"]')).to_have_count(preview.locator('.designer-page').count())


def test_designer_typeface_preview_undo_and_save(live_page):
    from playwright.sync_api import expect

    import invoice_design as design

    font, family = 'serif', 'IBM Plex Serif'
    page = open_editor(live_page)
    page.locator('#design-open').click()
    choice = page.locator(f'[data-property="font"][data-value="{font}"]')
    expect(choice).to_contain_text('Serif')
    choice.click()
    preview = page.frame_locator('#design-frame')
    expect(preview.locator('body')).to_have_attribute('data-design-font', font)
    expect(preview.locator('body')).to_have_attribute('data-render-state', 'ready')
    # The choice sample loads the bundled face as well, even without network fonts.
    sample = choice.locator('.design-font-sample')
    assert sample.evaluate('async el => { const s = getComputedStyle(el); const faces = await document.fonts.load(s.font, "Aa"); return faces.map(f => f.family); }') == [family]
    page.locator('#design-undo').click()
    expect(preview.locator('body')).to_have_attribute('data-design-font', 'sans')
    page.locator('#design-redo').click()
    expect(preview.locator('body')).to_have_attribute('data-design-font', font)
    page.locator('#design-save').click()
    expect(page.locator('#invoice-designer')).not_to_be_visible()
    path = m.SELLER_FILE.parent / design.FILE_NAME
    state = json.loads(path.read_text(encoding='utf-8'))
    assert state['templates'][state['assignments']['default']]['settings']['font'] == font
    page.locator('#design-open').click()
    expect(choice).to_have_attribute('aria-pressed', 'true')
    expect(preview.locator('body')).to_have_attribute('data-design-font', font)


@pytest.mark.parametrize('language', ('de', 'en'))
def test_designer_switches_issuers_without_changing_invoice_and_saves_to_selected_issuer(live_page, language):
    import base64
    import io

    from lxml import html as lhtml
    from playwright.sync_api import expect
    from pypdf import PdfReader

    import invoice_design as design

    other, first_template, second_template = 'b' * 32, '1' * 32, '2' * 32
    other_dir = m.SELLER_FILE.parent / 'issuers' / other
    other_dir.mkdir(parents=True)
    seller = json.loads(m.SELLER_FILE.read_text(encoding='utf-8'))
    m._write_json(other_dir / 'seller.json', seller | {
        'name': 'Second Example Studio', 'account_name': 'Second Account',
        'logo': design.preview_logo('square'),
    })
    store = m.SELLER_FILE.parent / design.FILE_NAME
    original = {'version': 1, 'templates': {
        first_template: {'name': 'First design', 'settings': design.DEFAULT},
        second_template: {'name': 'Second design', 'settings': design.BUNDLED['compact-v2'] | {'font': 'geist_mono'}},
    }, 'assignments': {'default': first_template, other: second_template}}
    m._write_json(store, original)
    page, base = live_page
    page.context.add_cookies([{'name': 'lang', 'value': language, 'url': base}])
    page = open_editor(live_page)
    page.locator('[name="description"]').fill('Keep this unfinished invoice')
    page.locator('#design-open').click()
    switcher = page.locator('#design-issuer')
    expect(switcher.locator('option')).to_have_count(2)
    expect(switcher).to_have_value('default')
    page.locator('[data-property="font"][data-value="serif"]').click()
    switcher.select_option(other)
    expect(page.locator('#design-discard')).to_be_visible()
    expect(switcher).to_have_value('default')
    expect(switcher).to_be_disabled()
    page.locator('#design-keep').click()
    expect(page.locator('[data-property="font"][data-value="serif"]')).to_have_attribute('aria-pressed', 'true')
    switcher.select_option(other)
    page.locator('#design-discard-confirm').click()
    expect(switcher).to_have_value(other)
    preview = page.frame_locator('#design-frame')
    expect(preview.locator('body')).to_have_attribute('data-design-font', 'geist_mono')
    expect(preview.locator('body')).to_have_attribute('data-render-state', 'ready')
    expect(page.locator('#design-undo')).to_be_disabled()
    expect(page.locator('#design-sample option[value="current"]')).to_be_disabled()
    expect(page.locator('#design-logo-preview option[value="issuer"]')).to_have_text('Logo des Ausstellers' if language == 'de' else 'Issuer logo')
    markup = lhtml.fromstring(page.locator('#design-frame').get_attribute('srcdoc'))
    payload = json.loads(markup.xpath('//script[@id="designer-page-data"]/text()')[0])
    content = ''.join(p.extract_text() for p in PdfReader(io.BytesIO(base64.b64decode(payload['pdf']))).pages)
    assert 'Second Example Studio' in content and 'Second Account' in content
    assert 'Keep this unfinished invoice' not in content
    expect(page.locator('#issuer-select')).to_have_value('default')
    expect(page.locator('#invoice-form input[name="issuer"]')).to_have_value('default')
    assert json.loads(store.read_text(encoding='utf-8')) == original
    page.locator('[data-property="font"][data-value="serif"]').click()
    with page.expect_response(lambda response: '/designs/save' in response.url) as saved:
        page.locator('#design-save').click()
    assert saved.value.status == 200 and ('issuer=' + other) in saved.value.url
    expect(page.locator('#invoice-designer')).not_to_be_visible()
    expect(page.locator('[name="description"]')).to_have_value('Keep this unfinished invoice')
    state = json.loads(store.read_text(encoding='utf-8'))
    assert state['templates'][first_template] == original['templates'][first_template]
    assert state['templates'][second_template]['settings']['font'] == 'serif'
    assert state['assignments'] == original['assignments']
    page.locator('#design-open').click()
    expect(switcher).to_have_value('default')
    expect(preview.locator('body')).to_have_attribute('data-design-font', 'sans')
    expect(page.locator('#design-sample option[value="current"]')).to_be_enabled()
    switcher.select_option(other)
    expect(preview.locator('body')).to_have_attribute('data-design-font', 'serif')
    page.locator('#design-manage').click()
    page.locator(f'[data-template-id="{first_template}"]').click()
    with page.expect_response(lambda response: '/designs/save' in response.url):
        page.locator('#design-save').click()
    expect(page.locator('#invoice-designer')).not_to_be_visible()
    # Shared-template protection must compare against the designer's issuer,
    # even when the background invoice belongs to the other user of the template.
    page.locator('#design-open').click()
    expect(switcher).to_be_enabled()
    switcher.select_option(other)
    expect(page.locator(f'[data-template-id="{first_template}"]')).to_have_attribute('aria-pressed', 'true')
    page.locator('#design-editor-tab').click()
    page.locator('[data-property="font"][data-value="serif"]').click()
    before_shared = store.read_bytes()
    page.locator('#design-save').click()
    expect(page.locator('#design-shared-row')).to_be_visible()
    expect(page.locator('#design-error')).to_be_visible()
    assert store.read_bytes() == before_shared
    page.locator('#design-shared').check()
    with page.expect_response(lambda response: '/designs/save' in response.url) as saved_shared:
        page.locator('#design-save').click()
    assert saved_shared.value.status == 200
    state = json.loads(store.read_text(encoding='utf-8'))
    assert state['templates'][first_template]['settings']['font'] == 'serif'
    assert state['assignments'] == {'default': first_template, other: first_template}
    expect(page.locator('[name="description"]')).to_have_value('Keep this unfinished invoice')
    revision = page.locator('#invoice-form [name="design_revision"]')
    shared = design.revision(design.assigned_settings(state, 'default'))
    expect(revision).to_have_value(shared)
    mini = page.frame_locator('#preview-frame').locator('body')
    expect(mini).to_have_attribute('data-design-font', 'serif')

    # Switch only the second issuer away, then delete the first issuer's
    # template from there. The current invoice must return to the default.
    page.locator('#design-open').click()
    switcher.select_option(other)
    page.locator('#design-manage').click()
    page.locator(f'[data-template-id="{second_template}"]').click()
    page.locator('#design-save').click()
    expect(page.locator('#invoice-designer')).to_be_hidden()
    expect(revision).to_have_value(shared)
    page.locator('#design-open').click()
    switcher.select_option(other)
    page.locator('#design-manage').click()
    page.locator(f'[data-template-id="{first_template}"]').click()
    page.locator('#design-delete').click()
    page.locator('#design-delete-confirm').click()
    expect(revision).to_have_value(design.revision(design.DEFAULT))
    expect(mini).to_have_attribute('data-design-font', 'sans')
    assert design.read(store.parent)['assignments'] == {other: second_template}


@pytest.mark.parametrize('language', ('de', 'en'))
def test_designer_standard_type_sizes_allow_saving_and_keep_preview_cache(live_page, language):
    from playwright.sync_api import expect

    page, base = live_page
    page.context.add_cookies([{'name': 'lang', 'value': language, 'url': base}])
    page = open_editor(live_page)
    page.emulate_media(reduced_motion='reduce')
    requests = []
    page.on('request', lambda request: requests.append(request.url) if '/designs/preview' in request.url else None)
    page.locator('#design-open').click()
    body = page.frame_locator('#design-frame').locator('body')
    expect(body).to_have_attribute('data-render-state', 'ready')
    expect(page.locator('[data-typography-preview]')).to_have_count(0)
    expect(page.locator('#design-save')).to_be_enabled()
    expect(page.locator('#design-undo')).to_be_disabled()
    page.locator('[data-property="font"][data-value="serif"]').click()
    expect(body).to_have_attribute('data-design-font', 'serif')
    expect(body).to_have_attribute('data-render-state', 'ready')
    page.locator('[data-module="total"]').click()
    expect(page.locator('[data-options="total"]')).to_be_visible()
    count = len(requests)
    page.locator('#design-undo').click()
    expect(body).to_have_attribute('data-design-font', 'sans')
    expect(body).to_have_attribute('data-render-state', 'ready')
    page.locator('#design-redo').click()
    expect(body).to_have_attribute('data-design-font', 'serif')
    expect(body).to_have_attribute('data-render-state', 'ready')
    assert len(requests) == count  # Undo and redo can reuse the two recent previews.
    expect(page.locator('[data-options="total"]')).to_be_visible()
    page.locator('#design-save').click()
    expect(page.locator('#invoice-designer')).not_to_be_visible()
    page.locator('#design-open').click()
    expect(body).to_have_attribute('data-design-font', 'serif')
    expect(page.locator('#design-undo')).to_be_disabled()
    expect(page.locator('#design-save')).to_be_enabled()


@pytest.mark.parametrize('font', ('mono', 'geist_mono', 'dm_mono'))
def test_designer_legacy_mono_template_can_navigate_and_switch_fonts(live_page, font):
    from playwright.sync_api import expect

    import invoice_design as design

    identity = 'c' * 32
    stored = {'version': 1, 'templates': {identity: {'name': 'Bisherige Vorlage', 'settings': design.DEFAULT | {'font': font}}}, 'assignments': {'default': identity}}
    path = m.SELLER_FILE.parent / design.FILE_NAME
    m._write_json(path, stored)
    before = path.read_bytes()
    page = open_editor(live_page)
    page.locator('#design-open').click()
    expect(page.locator('#design-legacy-font')).to_be_visible()
    preview = page.frame_locator('#design-frame')
    expect(preview.locator('body')).to_have_attribute('data-design-font', font)
    page.locator('[data-module="details"]').click()
    page.locator('#design-back').click()
    expect(page.locator('[data-property="font"][data-value="sans"]')).to_be_focused()
    assert path.read_bytes() == before
    page.locator('[data-property="font"][data-value="serif"]').click()
    expect(page.locator('#design-legacy-font')).not_to_be_visible()
    expect(preview.locator('body')).to_have_attribute('data-design-font', 'serif')
    page.locator('#design-save').click()
    expect(page.locator('#invoice-designer')).not_to_be_visible()
    assert json.loads(path.read_text(encoding='utf-8'))['templates'][identity]['settings']['font'] == 'serif'


def inject_currency(page, value):
    """Simulate an invalid old draft that the current picker cannot create."""
    page.locator('[name=currency]').evaluate("""(input, value) => {
        input.value = value;
        input.dispatchEvent(new Event('input', {bubbles: true}));
    }""", value)


def choose_currency(page, value, *, confirm=False):
    page.locator('#currency-trigger').click()
    page.locator('#currency-search').fill(value)
    page.locator(f'#currency-options [data-code="{value.upper()}"]').click()
    if confirm:
        page.locator('#currency-change [value=apply]').click()


def fill_invoice(page, **updates):
    for key, value in (FORM | updates).items():
        control = page.locator(f'#invoice-form [name="{key}"]')
        if control.evaluate('element => element.tagName') == 'SELECT':
            if control.is_visible():
                control.select_option(value)
            else:
                label = control.locator(f'option[value="{value}"]').inner_text()
                button = control.locator('..').locator('.unitsel-btn')
                button.evaluate('element => element.scrollIntoView({block: "center"})')
                button.click()
                page.locator('.combo-menu:visible .combo-opt').get_by_text(label, exact=True).click()
        else:
            control.fill(value)


def submit_invoice(page):
    with page.expect_navigation() as response:
        page.locator('#generate-btn').click()
    return response.value.status


def hold_editor_script(page, monkeypatch, *, missing=False):
    requested, release = threading.Event(), threading.Event()
    send_static = m.app.send_static_file

    def delayed_script(filename):
        if filename == 'app.js':
            requested.set()
            if not release.wait(15):
                raise TimeoutError('Test did not release editor script')
            if missing:
                return '', 404
        return send_static(filename)

    # Routing disables the HTTP cache. Do not intercept app.js itself, as
    # waiting on the server event would also block Playwright's route handler.
    page.route('**/__disable_cache__', lambda route: route.continue_())
    monkeypatch.setattr(m.app, 'send_static_file', delayed_script)
    return requested, release


def test_revision_accepts_edits_only_after_restoring_the_archived_invoice(client, live_page, monkeypatch):
    from playwright.sync_api import expect
    from test_invoice_revisions import SOURCE

    assert export_invoice(client, data=FORM | {'order_reference': 'PO-123'}).status_code == 200
    page = open_editor(live_page)
    page.locator('#settings-toggle').click()
    page.locator('.row-menu summary').click()
    page.locator('.archive-revise-form button').click()
    page.locator('#change-acknowledged').check()
    # Server-rendered values are visible before app.js fills the line items.
    requested, release = hold_editor_script(page, monkeypatch)
    try:
        with page.expect_navigation(wait_until='commit'):
            page.locator('#change-confirm-button').evaluate('button => button.click()')
        assert page.locator('#order-reference').input_value() == 'PO-123'
        assert requested.wait(5)
        description = page.locator('#invoice-form [name=description]')
        assert description.input_value() == ''
        description.focus()
        page.keyboard.type('Premature edit')
        assert description.input_value() == ''
        generate = page.locator('#generate-btn')
        generate.focus()
        assert not generate.evaluate('button => document.activeElement === button')
    finally:
        release.set()
    page.wait_for_load_state('domcontentloaded')
    expect(description).to_have_value(FORM['description'])
    description.fill('Corrected service')
    assert submit_invoice(page) == 200
    current = json.loads((m.OUTPUT_DIR / SOURCE).with_suffix('.json').read_bytes())
    assert current['items'][0]['description'] == 'Corrected service'
    assert current['_archive']['revision_id']


def test_windows_harness_waits_for_export_despite_hidden_settings_success(browser):
    from scripts.windows_ui_test import wait_for_invoice_result

    context = browser.new_context()
    try:
        page = context.new_page()
        page.set_content('''<html><body><form id="invoice-form"></form>
            <div id="settings-pane" hidden><div class="card status ok">Up to date</div></div>
            </body></html>''')
        page.evaluate('''() => setTimeout(() => {
            document.body.innerHTML = '<div class="card status ok">Valid</div>' +
                '<div class="actions"><a href="/view/Rechnung_TEST-0000.pdf?issuer=default">PDF</a></div>';
        }, 350)''')
        wait_for_invoice_result(page, 'Rechnung_TEST-0000.pdf')
        assert page.locator('#invoice-form').count() == 0
        assert page.locator('.actions a').count() == 1
    finally:
        context.close()


def test_windows_harness_waits_for_editor_handlers_before_opening_archive(live_page, monkeypatch):
    from playwright.sync_api import expect

    from scripts.windows_ui_test import open_invoice_archive

    seed_archive(1)
    m.CONFIG_FILE.write_text(json.dumps({'seen_announcements': [m.ANNOUNCEMENT['id']]}))
    page, base = live_page
    requested, release = hold_editor_script(page, monkeypatch)
    timer = None
    try:
        page.goto(base, wait_until='commit')
        toggle = page.locator('#settings-toggle')
        toggle.wait_for()
        assert requested.wait(5)
        assert page.evaluate('typeof openSettings') == 'undefined'
        # Reproduce the original missed click while the button is already visible.
        toggle.click()
        expect(page.locator('#settings-pane')).to_be_hidden()
        timer = threading.Timer(1, release.set)
        timer.start()
        row = open_invoice_archive(page, 'TEST-0000')
        expect(row).to_be_visible()
        expect(toggle).to_have_attribute('aria-expanded', 'true')
        # Calling the helper again must not close an already open archive.
        expect(open_invoice_archive(page, 'TEST-0000')).to_be_visible()
    finally:
        release.set()
        if timer:
            timer.cancel()
            timer.join(timeout=5)


def test_windows_harness_waits_for_order_reference_after_language_switch(live_page, client, monkeypatch):
    from time import sleep

    from scripts.windows_ui_test import verify_order_reference_forms

    order = 'PO-WINDOWS-2'
    assert export_invoice(client, data=dict(FORM, order_reference=order)).status_code == 200
    m.CONFIG_FILE.write_text(json.dumps({'seen_announcements': [m.ANNOUNCEMENT['id']]}))
    page = open_editor(live_page)
    # Disable the browser cache so the editor script is fetched on every navigation.
    page.route('**/static/app.js*', lambda route: route.continue_())
    send_static = m.app.send_static_file

    def delayed_script(filename):
        if filename == 'app.js':
            # Serve the form first, as on a slow WebView2 startup. The correction
            # already contains the order number before the remove handler exists.
            sleep(0.6)
        return send_static(filename)

    monkeypatch.setattr(m.app, 'send_static_file', delayed_script)
    verify_order_reference_forms(page, FORM['number'], order)


def test_description_typo_correction_preserves_original_amounts(client, live_page):
    from playwright.sync_api import expect
    assert export_invoice(client, data=dict(FORM, description='Desgin', quantity='5', unit_price='200')).status_code == 200
    customers = m.load_customers()
    customers[0]['items'] = [{'description': 'Design', 'quantity': '1', 'unit': 'C62', 'unit_price': '100'}]
    m._write_json(m.CUSTOMERS_FILE, customers)
    page = open_editor(live_page, f'/?correction_source=Invoice_{FORM["number"]}.pdf&doc_type=384')
    page.locator('[name="description"]').fill('Design')
    page.locator('[name="description"]').press('Tab')
    expect(page.locator('[name="quantity"]')).to_have_value('5')
    expect(page.locator('[name="unit_price"]')).to_have_value('200')
    assert submit_invoice(page) == 200
    corrected = [json.loads(p.read_text()) for p in m.OUTPUT_DIR.glob('*.json')
                 if json.loads(p.read_text())['invoice']['doc_type'] == '384']
    assert len(corrected) == 1
    assert corrected[0]['items'][0]['quantity'] == '5'
    assert corrected[0]['items'][0]['unit_price'] == '200'


def test_saved_position_requires_explicit_selection(live_page):
    from playwright.sync_api import expect
    m._write_json(m.CUSTOMERS_FILE, [{'name': 'Client', 'items': [
        {'description': 'Design', 'quantity': '2', 'unit': 'DAY', 'unit_price': '300'}]}])
    page = open_editor(live_page)
    page.locator('[name="description"]').fill('Design')
    page.locator('[name="description"]').press('Tab')
    expect(page.locator('[name="unit_price"]')).to_have_value('0')
    page.locator('[name="description"]').click()
    page.locator('.combo-menu:visible .combo-opt').filter(has_text='Design').click()
    expect(page.locator('[name="quantity"]')).to_have_value('2')
    expect(page.locator('[name="unit_price"]')).to_have_value('300')


def test_error_row_can_be_reset_or_followed_by_a_clean_row(live_page):
    from playwright.sync_api import expect
    page = open_editor(live_page)
    fill_invoice(page, unit_price='100 EUR')
    assert submit_invoice(page) == 422
    expect(page.locator('[name="unit_price"]')).to_have_attribute('aria-invalid', 'true')
    page.locator('#add-row').click()
    expect(page.locator('.position-row').nth(1).locator('.input-error-message')).to_have_count(0)
    expect(page.locator('.position-row').nth(1).locator('[aria-invalid]')).to_have_count(0)
    page.locator('.position-row').nth(1).locator('.del').click()
    page.locator('.position-row').first.locator('.del').click()
    expect(page.locator('.input-error-message')).to_have_count(0)
    expect(page.locator('[name="unit_price"]')).to_have_value('0')
    fill_invoice(page, unit_price='200')
    assert submit_invoice(page) == 200



def test_line_service_period_error_appears_below_its_date_fields(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    fill_invoice(page)
    page.locator('.position .add-extras').click()
    page.locator('[name="item_start"]').fill('2027-02-11')
    page.locator('[name="item_end"]').fill('2026-12-17')
    assert submit_invoice(page) == 422
    label = page.locator('.period-label')
    hint = label.locator('.input-error-message')
    expect(hint).to_be_visible()
    expect(hint).to_contain_text('nicht vor dem Anfang')
    dates = label.locator('.daterange').bounding_box()
    assert hint.bounding_box()['y'] >= dates['y'] + dates['height']
    expect(page.locator('.position-head + .input-error-message')).to_have_count(0)
    expect(page.locator('[name="item_start"]')).to_have_value('2027-02-11')
    page.locator('[name="item_end"]').fill('2027-02-12')
    expect(hint).to_have_count(0)
    assert submit_invoice(page) == 200


def test_invalid_optional_amounts_survive_rejection_and_clear_when_removed(live_page):
    from playwright.sync_api import expect
    page = open_editor(live_page)
    fill_invoice(page)
    page.locator('.position-row .add-extras').click()
    page.locator('[name="item_discount"]').fill('invalid')
    page.locator('#add-discount').click()
    page.locator('[name="discount"]').fill('invalid')
    page.locator('#add-prepaid').click()
    page.locator('[name="prepaid"]').fill('invalid')
    assert submit_invoice(page) == 422
    for name in ['item_discount', 'discount', 'prepaid']:
        expect(page.locator(f'[name="{name}"]')).to_be_visible()
        expect(page.locator(f'[name="{name}"]')).to_have_value('invalid')
    page.locator('.position-row .del-extras').click()
    page.locator('#del-discount').click()
    page.locator('#del-prepaid').click()
    expect(page.locator('.input-error-message')).to_have_count(0)
    expect(page.locator('[aria-invalid]')).to_have_count(0)
    assert submit_invoice(page) == 200


def test_customer_rename_survives_failed_export_and_confirmation(live_page):
    from playwright.sync_api import expect
    m._write_json(m.CUSTOMERS_FILE, [{'name': 'Original customer', 'country': 'DE', 'city': 'Berlin',
                                    'postcode': '10115', 'address_line': 'Teststr. 2', 'payment_term_days': 14}])
    page = open_editor(live_page)
    page.locator('[name="buyer_name"]').fill('Original')
    page.locator('.combo-menu:visible .combo-opt').filter(has_text='Original customer').click()
    page.locator('[name="buyer_name"]').fill('Renamed customer')
    page.locator('[name="description"]').fill('Work')
    page.locator('[name="unit_price"]').fill('100 EUR')
    assert submit_invoice(page) == 422
    expect(page.locator('[name="_customer_identity"]')).to_have_value('Original customer')
    page.locator('#cust-save-btn').click()
    expect(page.locator('#change-confirmation')).to_be_visible()
    with page.expect_response(lambda response: '/customers/save?' in response.url and response.status == 200):
        page.locator('#change-confirm-button').click()
    expect(page.locator('[name="_customer_identity"]')).to_have_value('Renamed customer')
    expect(page.locator('#cust-save-btn')).to_be_disabled()
    assert [customer['name'] for customer in m.load_customers()] == ['Renamed customer']


@pytest.mark.parametrize('language', ['de', 'en'])
@pytest.mark.parametrize('action', ['export', 'save', 'autosave'])
def test_customer_name_collision_keeps_editor_and_allows_corrected_export(live_page, language, action):
    from playwright.sync_api import expect

    m._write_json(m.CUSTOMERS_FILE, [
        {'name': 'Customer Alpha', 'country': 'DE'},
        {'name': 'Customer Beta', 'country': 'DE'},
    ])
    page, base = live_page
    page.context.add_cookies([{'name': 'lang', 'value': language, 'url': base}])
    page = open_editor(live_page)
    page.locator('[name="buyer_name"]').fill('Customer Alpha')
    page.locator('.combo-menu:visible .combo-opt').get_by_text('Customer Alpha', exact=True).click()
    fill_invoice(page, buyer_name='Customer Beta', note='Keep this invoice draft')
    if action == 'export':
        assert submit_invoice(page) == 409
    elif action == 'save':
        # Repeated attempts must replace, not duplicate, the field hint.
        for _ in range(2):
            with page.expect_response(lambda response: '/customers/save?' in response.url and response.status == 409):
                page.locator('#cust-save-btn').click()
    else:
        page.locator('[name="note"]').focus()
    expect(page.locator('#invoice-form')).to_be_visible()
    expect(page.locator('[name="_customer_identity"]')).to_have_value('Customer Alpha')
    expect(page.locator('[name="buyer_name"]')).to_have_value('Customer Beta')
    expect(page.locator('[name="buyer_name"]')).to_have_attribute('aria-invalid', 'true')
    hint = page.locator('[name="buyer_name"]').locator('xpath=ancestor::label').locator('.input-error-message')
    expect(hint).to_have_count(1)
    expect(hint).to_have_text(m.translate(language)['customer_name_conflict'])
    expect(hint).to_be_visible()
    if action == 'autosave':
        expect(page.locator('[name="note"]')).to_be_focused()
    else:
        expect(page.locator('[name="buyer_name"]')).to_be_focused()
    for field in ('number', 'description', 'unit_price', 'due_date'):
        expect(page.locator(f'[name="{field}"]')).to_have_value(FORM[field])
    expect(page.locator('[name="note"]')).to_have_value('Keep this invoice draft')
    assert [customer['name'] for customer in m.load_customers()] == ['Customer Alpha', 'Customer Beta']
    assert not list(m.OUTPUT_DIR.glob('*.pdf'))

    page.locator('[name="buyer_name"]').fill('Customer Gamma')
    expect(page.locator('.input-error-message')).to_have_count(0)
    # Explicitly approve the customer rename before retrying the export.
    page.locator('#cust-save-btn').click()
    expect(page.locator('#change-confirmation')).to_be_visible()
    with page.expect_response(lambda response: '/customers/save?' in response.url and response.status == 200):
        page.locator('#change-confirm-button').click()
    expect(page.locator('[name="_customer_identity"]')).to_have_value('Customer Gamma')
    assert submit_invoice(page) == 200
    expect(page.locator('body > .card.status.ok')).to_be_visible()
    assert [customer['name'] for customer in m.load_customers()] == ['Customer Gamma', 'Customer Beta']
    assert len(list(m.OUTPUT_DIR.glob('*.pdf'))) == 1


@pytest.mark.parametrize('language', ['de', 'en'])
@pytest.mark.parametrize('inplace', [False, True])
@pytest.mark.parametrize('action', ['edit', 'correction', 'correction-checked'])
def test_revision_actions_are_explicit_and_edit_requires_acknowledgement(client, live_page, language, inplace, action):
    from playwright.sync_api import expect

    assert export_invoice(client, data=FORM | {"closing_note": "Archived invoice note"}).status_code == 200
    page, base = live_page
    page.context.add_cookies([{'name': 'lang', 'value': language, 'url': base}])
    page = open_editor(live_page, '/' if inplace else '/validate')
    if inplace:
        page.locator('#settings-toggle').click()
    page.locator('.row-menu').first.locator('summary').click()
    page.locator('.archive-revise-form button').first.click()
    edit = page.locator('#change-confirm-button' if inplace else '#change-submit-button')
    correction = page.locator('#change-alternative-button' if inplace else 'button[form="change-alternative-form"]')
    ack = page.locator('#change-acknowledged')
    expect(edit).to_be_visible()
    expect(edit).to_have_text(m.translate(language)['revision_start'])
    expect(edit).to_be_disabled()
    disabled_style = edit.evaluate('el => ({background: getComputedStyle(el).backgroundColor, cursor: getComputedStyle(el).cursor})')
    assert disabled_style['cursor'] == 'default'
    expect(correction).to_be_visible()
    expect(correction).to_be_enabled()
    ack.check()
    expect(edit).to_be_enabled()
    assert edit.evaluate('el => getComputedStyle(el).backgroundColor') != disabled_style['background']
    ack.uncheck()
    expect(edit).to_be_disabled()
    if action != 'correction':
        ack.check()
    with page.expect_navigation():
        (edit if action == 'edit' else correction).click()
    expect(page.locator('#invoice-number')).to_have_value(FORM['number'] if action == 'edit' else f'{m.date.today().year}-012')
    expect(page.locator('[name="closing_note"]')).to_have_value('Archived invoice note')
    assert ('revision_ticket=' if action == 'edit' else 'correction_source=') in page.url
    assert len(list(m.OUTPUT_DIR.glob('*.pdf'))) == 1


@pytest.mark.parametrize('inplace', [False, True])
def test_archive_page_navigation_preserves_selections(live_page, inplace):
    from playwright.sync_api import expect
    seed_archive(205)
    page, base = live_page
    if inplace:
        page = open_editor(live_page)
        page.locator('#settings-toggle').click()
    else:
        page.goto(base + '/validate')
    expect(page.locator('.arch-row')).to_have_count(100)
    page.locator('[data-archive-select]').click()
    page.locator('[data-archive-entry]').first.check()
    expect(page.locator('[data-archive-count]')).to_contain_text('1')
    page.locator('[data-archive-page]').last.click()
    expect(page.locator('.archive-pagination')).to_contain_text('2')
    expect(page.locator('[data-archive-count]')).to_contain_text('1')
    page.locator('[data-archive-all]').check()
    expect(page.locator('[data-archive-count]')).to_contain_text('205')
    page.locator('[data-archive-page]').last.click()
    expect(page.locator('.arch-row')).to_have_count(5)
    expect(page.locator('[data-archive-entry]:checked')).to_have_count(5)
    expect(page.locator('[data-archive-count]')).to_contain_text('205')


@pytest.mark.parametrize('kind', ['customer', 'item', 'reference', 'unit'])
def test_dropdown_keyboard_focus_and_position(live_page, client, kind):
    from playwright.sync_api import expect
    # Real saved data, shared menu mechanics, four distinct selection behaviors.
    if kind == 'reference':
        assert export_invoice(client, data=FORM).status_code == 200
    m._write_json(m.CUSTOMERS_FILE, [{'name': 'Client', 'city': 'Berlin', 'items': [
        {'description': 'Design', 'quantity': '2', 'unit': 'DAY', 'unit_price': '300'}]}])
    page = open_editor(live_page)
    if kind == 'reference':
        page.locator('[name="description"]').fill('Unsaved fictional draft')
        page.locator('#doc_type').select_option('384')
    selector = {'customer': '[name="buyer_name"]', 'item': '[name="description"]',
                'reference': '[name="ref_number"]', 'unit': '.position-row .qtyunit .unitsel-btn'}[kind]
    trigger = page.locator(selector).first
    trigger.scroll_into_view_if_needed()
    trigger.focus()
    if kind == 'unit':
        trigger.press('Enter')
    menu = page.locator('.combo-menu:visible')
    expect(menu).to_have_count(1)
    expect(trigger).to_have_attribute('aria-expanded', 'true')
    expect(trigger).to_be_focused()
    trigger_box, menu_box = trigger.bounding_box(), menu.bounding_box()
    assert abs(trigger_box['x'] - menu_box['x']) < 1
    assert abs(trigger_box['y'] + trigger_box['height'] + 3 - menu_box['y']) < 1
    # Menus continue following their trigger when the page scrolls.
    page.evaluate('window.scrollBy(0, 40)')
    page.wait_for_timeout(50)
    trigger_box, menu_box = trigger.bounding_box(), menu.bounding_box()
    assert abs(trigger_box['y'] + trigger_box['height'] + 3 - menu_box['y']) < 1
    trigger.press('Escape')
    expect(menu).to_have_count(0)
    expect(trigger).to_have_attribute('aria-expanded', 'false')
    expect(trigger).to_be_focused()
    trigger.press('ArrowDown')  # Closed -> open, without advancing the selection.
    expect(menu).to_have_count(1)
    trigger.press('ArrowDown')
    expect(menu.locator('.active')).to_have_count(1)
    selected = menu.locator('.active .combo-opt-desc').inner_text()
    if kind == 'reference':
        # Loading an archived reference deliberately uses the existing draft dialog.
        trigger.press('Enter')
        expect(menu).to_have_count(0)
        expect(page.locator('#reference-load-dialog')).to_be_visible()
        page.locator('#reference-load-dialog').press('Escape')
    else:
        trigger.press('Enter')
        expect(menu).to_have_count(0)
        if kind == 'unit':
            expect(trigger).to_contain_text(selected)
        else:
            expect(trigger).to_have_value(selected)
        if kind == 'item':
            expect(page.locator('[name="unit_price"]')).to_have_value('300')
    # Refocus/pointer dismissal remains functional after keyboard use.
    page.locator('h1').click()
    trigger.click()
    expect(menu).to_have_count(1)
    page.locator('h1').click()
    expect(menu).to_have_count(0)



def test_invoice_closing_note_form_restore_clear_and_validation(client, live_page):
    from playwright.sync_api import expect

    note = "Vielen Dank für das Projekt.\nIhre Referenz: TEST-123"
    assert export_invoice(client, data=FORM | {"closing_note": note}).status_code == 200
    page = open_editor(live_page, f'/?from=Invoice_{FORM["number"]}.pdf')
    field = page.locator('#invoice-form [name="closing_note"]')
    expect(field).to_have_value(note)
    preview = page.frame_locator('#preview-frame')
    expect(preview.locator('.closing-note')).to_have_text(note)
    with page.expect_navigation():
        open_language_option(page).click()
    expect(field).to_have_value(note)
    expect(preview.locator('.closing-note')).to_have_text(note)
    expect(page.locator('#invoice-designer [name="closing_note"]')).to_have_count(0)
    invalid = "one\ntwo\nthree\nfour\nfive\nsix\nseven"
    field.fill(invalid)
    assert submit_invoice(page) == 422
    expect(field).to_have_value(invalid)
    expect(field).to_have_attribute('aria-invalid', 'true')
    expect(page.locator('#invoice-input-error-closing_note-0')).to_be_visible()
    field.fill('')
    expect(field).not_to_have_attribute('aria-invalid', 'true')
    expect(preview.locator('.closing-note')).to_have_count(0)
    assert submit_invoice(page) == 200
    records = [json.loads(p.read_text()) for p in m.OUTPUT_DIR.glob('*.json')]
    assert len(records) == 2
    new = next(r for r in records if r['invoice']['number'] != FORM['number'])
    assert new['invoice']['closing_note'] is None



def test_designer_text_alignment_is_optional_saved_and_retained_when_switching_layouts(live_page):
    from playwright.sync_api import expect
    page = open_editor(live_page)
    page.locator('#design-open').click()
    expect(page.locator('#design-save')).to_be_enabled()
    preview = page.frame_locator('#design-frame')
    page.locator('[data-module="header"]').click()
    page.locator('[data-property="sender_align"][data-value="right"]').click()
    page.locator('[data-property="recipient_align"][data-value="middle"]').click()
    expect(preview.locator('body')).to_have_attribute('data-design-sender-align', 'right')
    page.locator('[data-property="header"][data-value="center"]').click()
    expect(page.locator('#design-sender-alignment')).to_be_hidden()
    expect(page.locator('#design-recipient-alignment')).to_be_hidden()
    page.locator('[data-property="header"][data-value="right"]').click()
    expect(page.locator('#design-recipient-alignment')).to_be_visible()
    expect(page.locator('[data-property="recipient_align"][data-value="middle"]')).to_have_attribute('aria-pressed', 'true')
    expect(page.locator('[data-property="sender_align"][data-value="right"]')).to_have_attribute('aria-pressed', 'true')
    page.locator('#design-back').click()
    page.locator('[data-module="details"]').click()
    expect(page.locator('#design-details-alignment')).to_be_hidden()
    page.locator('[data-property="details"][data-value="right"]').click()
    page.locator('[data-property="details_align"][data-value="left"]').click()
    expect(preview.locator('body')).to_have_attribute('data-design-details-align', 'left')
    page.locator('[data-property="details"][data-value="row"]').click()
    expect(page.locator('#design-details-alignment')).to_be_visible()
    expect(page.locator('#design-details-alignment-title')).to_have_text('Datumsspalte · Textausrichtung')
    expect(page.locator('[data-property="details_align"][data-value="left"]')).to_have_attribute('aria-pressed', 'true')
    page.locator('[data-property="details_align"][data-value="right"]').click()
    expect(preview.locator('body')).to_have_attribute('data-design-details-align', 'right')
    page.locator('[data-property="details_align"][data-value="left"]').click()
    page.locator('[data-property="details"][data-value="right"]').click()
    expect(page.locator('[data-property="details_align"][data-value="left"]')).to_have_attribute('aria-pressed', 'true')
    with page.expect_response(lambda response: '/designs/save' in response.url) as saved:
        page.locator('#design-save').click()
    assert saved.value.status == 200
    page.locator('#design-open').click()
    expect(page.locator('#design-save')).to_be_enabled()
    page.locator('[data-module="details"]').click()
    expect(page.locator('[data-property="details"][data-value="right"]')).to_have_attribute('aria-pressed', 'true')
    expect(page.locator('[data-property="details_align"][data-value="left"]')).to_have_attribute('aria-pressed', 'true')
    page.locator('#design-back').click()
    page.locator('[data-module="header"]').click()
    expect(page.locator('[data-property="sender_align"][data-value="right"]')).to_have_attribute('aria-pressed', 'true')


@pytest.mark.parametrize('language', ('de', 'en'))
def test_designer_compact_and_vertical_alignment_choices_save_and_reopen(live_page, language):
    from playwright.sync_api import expect

    page, base = live_page
    page.context.add_cookies([{'name': 'lang', 'value': language, 'url': base}])
    page = open_editor(live_page)
    page.locator('#design-open').click()
    preview = page.frame_locator('#design-frame')
    page.locator('[data-module="header"]').click()
    expect(page.locator('#design-compact-alignment')).to_be_hidden()
    page.locator('[data-property="header"][data-value="line"]').click()
    expect(page.locator('#design-compact-alignment')).to_be_visible()
    for alignment in ('center', 'right', 'left', 'justify'):
        button = page.locator(f'[data-property="compact_align"][data-value="{alignment}"]')
        button.press('Enter')
        expect(button).to_have_attribute('aria-pressed', 'true')
        expect(preview.locator('body')).to_have_attribute('data-design-compact-align', alignment)
    page.locator('[data-property="header"][data-value="right"]').click()
    expect(page.locator('#design-compact-alignment')).to_be_hidden()
    expect(page.locator('[data-property="compact_align"]:disabled')).to_have_count(4)
    page.locator('[data-property="header"][data-value="line"]').click()
    expect(page.locator('[data-property="compact_align"][data-value="justify"]')).to_have_attribute('aria-pressed', 'true')
    page.locator('#design-back').click()
    page.locator('[data-module="details"]').click()
    expect(page.locator('#design-details-vertical-alignment')).to_be_hidden()
    page.locator('[data-property="details"][data-value="row"]').click()
    expect(page.locator('#design-details-vertical-alignment h5')).to_have_text(
        'Spalten · vertikale Ausrichtung' if language == 'de' else 'Columns · vertical alignment')
    page.locator('#design-back').click()
    page.locator('#design-sample-extra').check()
    page.locator('[data-module="details"]').click()
    page.locator('[data-property="details_align"][data-value="left"]').click()
    for alignment in ('bottom', 'top', 'middle'):
        page.locator(f'[data-property="details_vertical_align"][data-value="{alignment}"]').press('Space')
        expect(preview.locator('body')).to_have_attribute('data-design-details-vertical-align', alignment)
    page.locator('[data-property="details"][data-value="right"]').click()
    expect(page.locator('#design-details-vertical-alignment')).to_be_hidden()
    expect(page.locator('[data-property="details_vertical_align"]:disabled')).to_have_count(3)
    page.locator('[data-property="details"][data-value="row"]').click()
    expect(page.locator('[data-property="details_vertical_align"][data-value="middle"]')).to_have_attribute('aria-pressed', 'true')
    with page.expect_response(lambda response: '/designs/save' in response.url) as saved:
        page.locator('#design-save').click()
    assert saved.value.status == 200
    page.locator('#design-open').click()
    page.locator('[data-module="header"]').click()
    expect(page.locator('[data-property="compact_align"][data-value="justify"]')).to_have_attribute('aria-pressed', 'true')
    page.locator('#design-back').click()
    page.locator('[data-module="details"]').click()
    expect(page.locator('[data-property="details_vertical_align"][data-value="middle"]')).to_have_attribute('aria-pressed', 'true')
    expect(preview.locator('body')).to_have_attribute('data-design-details-vertical-align', 'middle')


@pytest.mark.parametrize('language', ('de', 'en'))
def test_designer_compact_footer_alignment_persists_and_can_be_undone(live_page, language):
    from playwright.sync_api import expect

    page, base = live_page
    page.context.add_cookies([{'name': 'lang', 'value': language, 'url': base}])
    page = open_editor(live_page)
    page.locator('#design-open').click()
    page.locator('[data-module="page_footer"]').click()
    preview = page.frame_locator('#design-frame')
    group = page.locator('#design-page-footer-alignment')
    expect(group).to_be_hidden()
    page.locator('[data-property="page_footer_style"][data-value="compact"]').click()
    expect(group).to_be_visible()
    expect(group.locator('h5')).to_have_text('Textausrichtung' if language == 'de' else 'Text alignment')
    expect(group.locator('[data-value="center"]')).to_have_attribute('aria-pressed', 'true')
    for alignment in ('left', 'center', 'right'):
        group.locator(f'[data-value="{alignment}"]').press('Enter')
        expect(preview.locator('body')).to_have_attribute('data-design-page-footer-align', alignment)
    page.locator('#design-undo').click()
    expect(group.locator('[data-value="center"]')).to_have_attribute('aria-pressed', 'true')
    page.locator('#design-redo').click()
    expect(group.locator('[data-value="right"]')).to_have_attribute('aria-pressed', 'true')
    for style in ('four_columns', 'columns', 'two_columns', 'off'):
        page.locator(f'[data-property="page_footer_style"][data-value="{style}"]').click()
        expect(group).to_be_hidden()
        expect(group.locator('button:disabled')).to_have_count(3)
        page.locator('[data-property="page_footer_style"][data-value="compact"]').click()
        expect(group.locator('[data-value="right"]')).to_have_attribute('aria-pressed', 'true')
    page.locator('#design-reset-section').click()
    expect(group).to_be_hidden()
    expect(group.locator('[data-value="center"]')).to_have_attribute('aria-pressed', 'true')
    page.locator('#design-undo').click()
    expect(group).to_be_visible()
    expect(group.locator('[data-value="right"]')).to_have_attribute('aria-pressed', 'true')
    with page.expect_response(lambda response: '/designs/save' in response.url) as saved:
        page.locator('#design-save').click()
    assert saved.value.status == 200
    page.locator('#design-open').click()
    page.locator('[data-module="page_footer"]').click()
    expect(group).to_be_visible()
    expect(group.locator('[data-value="right"]')).to_have_attribute('aria-pressed', 'true')
    expect(preview.locator('body')).to_have_attribute('data-design-page-footer-align', 'right')


@pytest.mark.parametrize('language', ('de', 'en'))
def test_designer_two_columns_bank_alignment_is_independent_and_persists(live_page, language):
    from playwright.sync_api import expect

    page, base = live_page
    page.context.add_cookies([{'name': 'lang', 'value': language, 'url': base}])
    page = open_editor(live_page)
    page.locator('#design-open').click()
    page.locator('[data-module="page_footer"]').click()
    preview = page.frame_locator('#design-frame').locator('body')
    group = page.locator('#design-page-footer-bank-alignment')
    compact = page.locator('#design-page-footer-alignment')
    two_columns = page.locator('[data-property="page_footer_style"][data-value="two_columns"]')
    left = group.locator('[data-value="left"]')
    right = group.locator('[data-value="right"]')
    labels = page.locator('#design-page-footer-bank-labels')
    expect(page.locator('#design-legacy-footer')).to_be_hidden()
    expect(group).to_be_hidden()
    two_columns.press('Enter')
    expect(group).to_be_visible()
    expect(group.locator('[role="group"]')).to_have_accessible_name(
        'Bankverbindung · Textausrichtung' if language == 'de' else 'Bank details · text alignment')
    expect(right).to_have_attribute('aria-pressed', 'true')
    expect(labels).to_be_hidden()
    left.press('Space')
    expect(preview).to_have_attribute('data-design-page-footer-bank-align', 'left')
    expect(labels).to_have_accessible_name('Bankdaten einzeln beschriften' if language == 'de' else 'Label each bank detail')
    expect(labels).not_to_be_checked()
    labels.press('Space')
    expect(preview).to_have_attribute('data-design-page-footer-bank-labels', 'on')
    page.locator('#design-undo').click()
    expect(labels).not_to_be_checked()
    page.locator('#design-undo').click()
    expect(right).to_have_attribute('aria-pressed', 'true')
    expect(labels).to_be_hidden()
    page.locator('#design-redo').click()
    expect(left).to_have_attribute('aria-pressed', 'true')
    page.locator('#design-redo').click()
    expect(labels).to_be_checked()
    page.locator('#design-reset-section').click()
    expect(labels).not_to_be_checked()
    page.locator('#design-undo').click()
    expect(labels).to_be_checked()
    for style in ('off', 'columns', 'four_columns', 'compact'):
        page.locator(f'[data-property="page_footer_style"][data-value="{style}"]').click()
        expect(group).to_be_hidden()
        expect(labels).to_be_disabled()
        expect(group.locator('button:disabled')).to_have_count(2)
    expect(compact.locator('[data-value="center"]')).to_have_attribute('aria-pressed', 'true')
    compact.locator('[data-value="right"]').press('Enter')
    two_columns.press('Enter')
    expect(left).to_have_attribute('aria-pressed', 'true')
    with page.expect_response(lambda response: '/designs/save' in response.url) as saved:
        page.locator('#design-save').click()
    assert saved.value.status == 200
    settings = saved.value.request.post_data_json['settings']
    assert settings['page_footer_bank_align'] == 'left'
    assert settings['page_footer_bank_labels'] == 'on'
    assert settings['page_footer_align'] == 'right'
    page.locator('#design-open').click()
    page.locator('[data-module="page_footer"]').click()
    expect(group).to_be_visible()
    expect(left).to_have_attribute('aria-pressed', 'true')
    expect(labels).to_be_checked()
    expect(preview).to_have_attribute('data-design-page-footer-bank-align', 'left')
    page.locator('[data-property="page_footer_style"][data-value="compact"]').click()
    expect(compact.locator('[data-value="right"]')).to_have_attribute('aria-pressed', 'true')


def test_designer_existing_preset_only_upgrades_on_explicit_save(live_page):
    from playwright.sync_api import expect

    import invoice_design as design

    path = m.SELLER_FILE.parent / design.FILE_NAME
    state = {'version': 1, 'assignments': {'default': 'clear-v1', 'a' * 32: 'compact-v1'}, 'templates': {}}
    m._write_json(path, state)
    before = path.read_bytes()
    page = open_editor(live_page)
    page.locator('#design-open').click()
    preview = page.frame_locator('#design-frame').locator('body')
    expect(preview).to_have_attribute('data-design-footer-version', '1')
    page.locator('#design-manage').click()
    expect(page.locator('[data-template-id="clear-v1"]')).to_have_attribute('aria-pressed', 'true')
    expect(page.locator('[data-template-id="clear-v2"]')).to_be_visible()
    expect(page.locator('[data-template-id="clear-v2"]')).to_contain_text('1.6.0')
    expect(page.locator('[data-template-id="clear-v3"]')).to_be_visible()
    expect(page.locator('[data-template-id="compact-v1"]')).to_have_count(0)
    page.locator('[data-template-id="clear-v1"]').click()
    page.locator('#design-editor-tab').click()
    page.locator('[data-module="page_footer"]').click()
    upgrade = page.locator('#design-try-footer')
    four = page.locator('[data-property="page_footer_style"][data-value="four_columns"]')
    expect(four).to_be_hidden()
    expect(upgrade).not_to_be_checked()
    page.locator('[data-property="page_footer_style"][data-value="columns"]').click()
    expect(page.locator('#design-undo')).to_be_disabled()
    upgrade.press('Space')
    expect(preview).to_have_attribute('data-design-footer-version', '2')
    four.click()
    upgrade.uncheck()
    expect(four).to_be_hidden()
    expect(preview).to_have_attribute('data-design-footer-version', '1')
    page.locator('#design-undo').click()
    expect(four).to_have_attribute('aria-pressed', 'true')
    page.locator('#design-reset-section').click()
    expect(upgrade).not_to_be_checked()
    expect(four).to_be_hidden()
    assert path.read_bytes() == before
    upgrade.check()
    page.locator('#design-manage').click()
    expect(page.locator('[data-template-id="clear-v2"]')).to_have_attribute('aria-pressed', 'true')
    page.locator('#design-save').click()
    expect(page.locator('#invoice-designer')).to_be_hidden()
    state['assignments']['default'] = 'clear-v2'
    assert json.loads(path.read_text()) == state
    page.locator('#design-open').click()
    page.locator('[data-module="details"]').click()
    expect(page.locator('#design-date-labels')).not_to_be_checked()
    page.locator('#design-back').click()
    page.locator('[data-module="page_footer"]').click()
    expect(upgrade).to_be_hidden()
    expect(four).to_be_visible()


@pytest.mark.parametrize('upgrade_closing', [False, True])
def test_designer_page_footer_reset_keeps_compact_closing_choice(live_page, upgrade_closing):
    from playwright.sync_api import expect

    import invoice_design as design

    identity = 'c' * 32
    path = m.SELLER_FILE.parent / design.FILE_NAME
    m._write_json(path, {'version': 1, 'assignments': {'default': identity}, 'templates': {
        identity: {'name': 'Studio', 'settings': {'footer_position': 'flow', 'footer': 'compact'}}}})
    page = open_editor(live_page)
    page.locator('#design-open').click()
    closing = page.locator('#design-try-closing')
    footer = page.locator('#design-try-footer')
    reset = page.locator('#design-reset-section')
    page.locator('[data-module="footer"]').click()
    expect(closing).to_be_visible()
    if upgrade_closing:
        closing.check()
    page.locator('#design-back').click()
    page.locator('[data-module="page_footer"]').click()
    expect(footer).to_be_hidden()
    expect(reset).to_be_disabled()
    page.locator('[data-property="page_footer_style"][data-value="two_columns"]').click()
    expect(footer).to_be_visible()
    if not upgrade_closing:
        footer.check()
    page.locator('[data-property="page_footer_bank_align"][data-value="left"]').click()
    page.locator('#design-page-footer-bank-labels').check()
    reset.click()
    expect(page.locator('[data-property="page_footer_style"][data-value="off"]')).to_have_attribute('aria-pressed', 'true')
    expect(footer).to_be_hidden()
    expect(reset).to_be_disabled()
    page.locator('#design-undo').click()
    expect(page.locator('#design-page-footer-bank-labels')).to_be_checked()
    reset.click()
    page.locator('#design-back').click()
    page.locator('[data-module="footer"]').click()
    expect(closing).to_be_checked(checked=upgrade_closing)
    expect(reset).to_be_enabled(enabled=upgrade_closing)
    if upgrade_closing:
        reset.click()
        expect(closing).not_to_be_checked()
        page.locator('#design-undo').click()
        expect(closing).to_be_checked()
    page.locator('#design-save').click()
    expect(page.locator('#invoice-designer')).to_be_hidden()
    settings = json.loads(path.read_text())['templates'][identity]['settings']
    assert settings['footer_position'] == 'flow' and settings['footer'] == 'compact'
    assert settings.get('footer_version', '1') == ('2' if upgrade_closing else '1')
    assert settings.get('page_footer_bank_labels', 'off') == 'off'


@pytest.mark.parametrize('position', ['page', 'flow'])
def test_designer_custom_footer_survives_color_edit_copy_and_preview(live_page, position):
    from playwright.sync_api import expect

    import invoice_design as design

    identity = 'c' * 32
    settings = {'footer_position': position, 'page_footer_style': 'two_columns', 'footer': 'compact'}
    path = m.SELLER_FILE.parent / design.FILE_NAME
    m._write_json(path, {'version': 1, 'assignments': {'default': identity}, 'templates': {
        identity: {'name': 'Studio', 'settings': settings}}})
    page = open_editor(live_page)
    page.locator('#design-open').click()
    page.locator('#design-color-text').fill('#203060')
    page.locator('#design-save').click()
    expect(page.locator('#invoice-designer')).to_be_hidden()
    before = json.loads(path.read_text())['templates'][identity]
    assert before['settings']['footer_version'] == '1'
    assert before['settings']['accent'] == '#203060'
    page.locator('#design-open').click()
    section = 'page_footer' if position == 'page' else 'footer'
    page.locator(f'[data-module="{section}"]').click()
    upgrade = page.locator('#design-try-footer' if position == 'page' else '#design-try-closing')
    expect(page.locator('#design-page-footer-bank-alignment')).to_be_hidden()
    if position == 'page':
        # Restoring a previously active page footer must also restore its
        # original style when the compact closing has been upgraded meanwhile.
        page.locator('[data-property="page_footer_style"][data-value="off"]').click()
        page.locator('#design-back').click()
        page.locator('[data-module="footer"]').click()
        page.locator('#design-try-closing').check()
        page.locator('#design-back').click()
        page.locator('[data-module="page_footer"]').click()
        page.locator('#design-reset-section').click()
        expect(upgrade).not_to_be_checked()
        expect(page.locator('#design-reset-section')).to_be_disabled()
    upgrade.check()
    if position == 'page':
        expect(page.locator('#design-page-footer-bank-alignment')).to_be_visible()
    else:
        page.locator('[data-property="footer"][data-value="stacked"]').click()
        expect(upgrade).to_be_hidden()
    page.locator('#design-reset-section').click()
    expect(upgrade).to_be_visible()
    expect(upgrade).not_to_be_checked()
    page.locator('#design-undo').click()
    if position == 'flow':
        page.locator('#design-undo').click()
    expect(upgrade).to_be_checked()
    page.locator('#design-manage').click()
    page.locator('#design-copy').check()
    page.locator('#design-name').fill('Studio neu')
    page.locator('#design-save').click()
    expect(page.locator('#invoice-designer')).to_be_hidden()
    state = json.loads(path.read_text())
    assert state['templates'][identity] == before
    copy = state['templates'][state['assignments']['default']]
    assert copy['settings'] == before['settings'] | {'footer_version': '2'}


@pytest.mark.parametrize('language', ('de', 'en'))
def test_designer_footer_vertical_alignment_persists_and_can_be_undone(live_page, language):
    from playwright.sync_api import expect

    page, base = live_page
    page.context.add_cookies([{'name': 'lang', 'value': language, 'url': base}])
    page = open_editor(live_page)
    page.locator('#design-open').click()
    page.locator('[data-module="page_footer"]').click()
    preview = page.frame_locator('#design-frame')
    group = page.locator('#design-page-footer-vertical-alignment')
    expect(group).to_be_hidden()
    four_columns = page.locator('[data-property="page_footer_style"][data-value="four_columns"]')
    expect(four_columns).to_have_accessible_name('Vier Spalten' if language == 'de' else 'Four columns')
    for style in ('columns', 'two_columns', 'four_columns'):
        page.locator(f'[data-property="page_footer_style"][data-value="{style}"]').press('Enter')
        expect(group).to_be_visible()
        expect(group.locator('h5')).to_have_text(
            'Spalten · vertikale Ausrichtung' if language == 'de' else 'Columns · vertical alignment')
        for alignment in ('top', 'middle', 'bottom'):
            group.locator(f'[data-value="{alignment}"]').press('Space')
            expect(preview.locator('body')).to_have_attribute('data-design-page-footer-vertical-align', alignment)
    page.locator('#design-undo').click()
    expect(group.locator('[data-value="middle"]')).to_have_attribute('aria-pressed', 'true')
    page.locator('#design-redo').click()
    expect(group.locator('[data-value="bottom"]')).to_have_attribute('aria-pressed', 'true')
    for style in ('compact', 'off'):
        page.locator(f'[data-property="page_footer_style"][data-value="{style}"]').click()
        expect(group).to_be_hidden()
        expect(group.locator('button:disabled')).to_have_count(3)
        four_columns.press('Space')
        expect(group.locator('[data-value="bottom"]')).to_have_attribute('aria-pressed', 'true')
    page.locator('#design-reset-section').click()
    expect(group).to_be_hidden()
    expect(group.locator('[data-value="top"]')).to_have_attribute('aria-pressed', 'true')
    page.locator('#design-undo').click()
    expect(group).to_be_visible()
    expect(group.locator('[data-value="bottom"]')).to_have_attribute('aria-pressed', 'true')
    with page.expect_response(lambda response: '/designs/save' in response.url) as saved:
        page.locator('#design-save').click()
    assert saved.value.status == 200
    assert saved.value.request.post_data_json['settings']['page_footer_vertical_align'] == 'bottom'
    assert saved.value.request.post_data_json['settings']['page_footer_style'] == 'four_columns'
    page.locator('#design-open').click()
    page.locator('[data-module="page_footer"]').click()
    expect(group).to_be_visible()
    expect(four_columns).to_have_attribute('aria-pressed', 'true')
    expect(preview.locator('body')).to_have_attribute('data-design-page-footer-style', 'four_columns')
    expect(group.locator('[data-value="bottom"]')).to_have_attribute('aria-pressed', 'true')
    expect(preview.locator('body')).to_have_attribute('data-design-page-footer-vertical-align', 'bottom')


def test_designer_block_positions_are_independent_and_persist(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    page.locator('#design-open').click()
    preview = page.frame_locator('#design-frame')
    for module, key, trigger, hidden_variant in [
        ('details', 'details_position', ('details', 'right'), ('details', 'row')),
        ('footer', 'signoff_position', ('footer', 'stacked'), ('footer', 'columns')),
    ]:
        page.locator(f'[data-module="{module}"]').click()
        page.locator(f'[data-property="{trigger[0]}"][data-value="{trigger[1]}"]').click()
        group = page.locator('#design-' + key.replace('_', '-'))
        expect(group).to_be_visible()
        for alignment in ('left', 'center', 'right'):
            group.locator(f'[data-value="{alignment}"]').press('Space')
            expect(preview.locator('body')).to_have_attribute('data-design-' + key.replace('_', '-'), alignment)
        page.locator(f'[data-property="{hidden_variant[0]}"][data-value="{hidden_variant[1]}"]').click()
        expect(group).to_be_hidden()
        expect(group.locator('button:disabled')).to_have_count(3)
        page.locator(f'[data-property="{trigger[0]}"][data-value="{trigger[1]}"]').click()
        expect(group.locator('[data-value="right"]')).to_have_attribute('aria-pressed', 'true')
        page.locator('#design-back').click()
    with page.expect_response(lambda response: '/designs/save' in response.url) as saved:
        page.locator('#design-save').click()
    assert saved.value.status == 200
    page.locator('#design-open').click()
    for module, key in [('details', 'details_position'), ('footer', 'signoff_position')]:
        page.locator(f'[data-module="{module}"]').click()
        expect(page.locator(f'[data-property="{key}"][data-value="right"]')).to_have_attribute('aria-pressed', 'true')
        page.locator('#design-back').click()


def test_designer_extra_sample_details_do_not_change_current_draft(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    page.locator('#add-order-reference').click()
    page.locator('[name="order_reference"]').fill('MY-ORDER')
    page.locator('[name="buyer_address_line"]').fill('Eigene Straße 9')
    page.locator('#design-open').click()
    preview = page.frame_locator('#design-frame')
    expect(preview.locator('.page-text')).not_to_contain_text('MY-ORDER')
    page.locator('#design-sample-extra').check()
    for value in ('PROJECT-2026-0042', 'ORDER-2026-0187', '2026-042', '01.11.2026', '30.11.2026',
                  'An der Alten Musterwerkstatt', 'Bürgermeister-Friedrich-Wilhelm-Straße'):
        expect(preview.locator('.page-text').first).to_contain_text(value)
    page.locator('#design-sample').select_option('long')
    expect(preview.locator('.designer-page').nth(1)).to_be_attached()
    expect(preview.locator('.page-text').first).to_contain_text('ORDER-2026-0187')
    expect(preview.locator('.page-text').first).to_contain_text('An der Alten Musterwerkstatt')
    page.locator('#design-sample').select_option('current')
    expect(page.locator('#design-sample-extra')).to_be_disabled()
    expect(preview.locator('.page-text').first).to_contain_text('MY-ORDER')
    expect(preview.locator('.page-text').first).not_to_contain_text('ORDER-2026-0187')
    expect(preview.locator('.page-text').first).not_to_contain_text('Musterwerkstatt')
    expect(preview.locator('.page-text').first).not_to_contain_text('Bürgermeister-Friedrich')
    expect(preview.locator('.page-text').first).to_contain_text('Eigene Straße 9')
    page.locator('#design-sample').select_option('short')
    expect(page.locator('#design-sample-extra')).to_be_enabled()
    expect(preview.locator('.page-text').first).to_contain_text('ORDER-2026-0187')
    page.locator('#design-sample-extra').uncheck()
    expect(preview.locator('.page-text').first).not_to_contain_text('ORDER-2026-0187')
    expect(preview.locator('.page-text').first).not_to_contain_text('Musterwerkstatt')
    expect(preview.locator('.page-text').first).not_to_contain_text('Bürgermeister-Friedrich')
    page.locator('#design-close').click()
    expect(page.locator('#invoice-designer')).not_to_be_visible()
    expect(page.locator('[name="order_reference"]')).to_have_value('MY-ORDER')
    expect(page.locator('[name="buyer_address_line"]')).to_have_value('Eigene Straße 9')


def test_designer_sidebar_leaves_full_height_preview_and_focuses_selected_section(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    page.locator('#design-open').click()
    preview = page.frame_locator('#design-frame')
    expect(preview.locator('body')).to_have_attribute('data-render-state', 'ready')
    for width, height in ((1440, 1000), (1100, 780), (900, 700)):
        page.set_viewport_size({'width': width, 'height': height})
        rects = page.evaluate('''() => Object.fromEntries(
            ['.design-workspace', '.design-sidebar', '.design-stage', '#design-canvas',
             '#design-close', '.design-bottom', '.design-preview-controls'].map(selector => {
                const r = document.querySelector(selector).getBoundingClientRect();
                return [selector, {x:r.x, y:r.y, right:r.right, bottom:r.bottom, height:r.height}];
            }))''')
        workspace, sidebar, stage, canvas = (rects[s] for s in ('.design-workspace', '.design-sidebar', '.design-stage', '#design-canvas'))
        assert stage['y'] == pytest.approx(workspace['y'], abs=1)
        assert canvas['height'] == pytest.approx(workspace['height'], abs=1)
        assert stage['x'] == pytest.approx(sidebar['right'], abs=1)
        assert rects['.design-preview-controls']['right'] <= sidebar['right']
        assert rects['#design-close']['right'] <= stage['right']
        assert rects['#design-close']['y'] < stage['y'] + 20
        assert canvas['bottom'] == pytest.approx(rects['.design-bottom']['y'], abs=1)
    # Preview settings belong to the scrolling general settings, not a fixed tray.
    controls = page.locator('.design-preview-controls')
    controls.scroll_into_view_if_needed()
    before = controls.bounding_box()['y']
    page.locator('.design-controls').evaluate('el => el.scrollTop -= 80')
    assert controls.bounding_box()['y'] == pytest.approx(before + 80, abs=1)
    page.locator('#design-manage').click()
    expect(controls).to_be_hidden()
    page.locator('#design-editor-tab').click()
    expect(controls).to_be_visible()
    page.set_viewport_size({'width': 1280, 'height': 1000})
    page.locator('[data-module="footer"]').click()
    expect(controls).to_be_hidden()
    expect(page.locator('[data-options="footer"]')).to_be_visible()
    expect(page.locator('#design-preview-back')).to_be_visible()
    page.wait_for_function("document.getElementById('design-canvas').scrollTop > 100")
    expect(preview.locator('[data-design-module="footer"]')).to_be_in_viewport()
    page.locator('#design-preview-back').click()
    expect(page.locator('#design-preview-back')).to_be_hidden()
    expect(controls).to_be_visible()
    page.wait_for_function("document.getElementById('design-canvas').scrollTop < 1")
    expect(page.locator('#design-paper')).to_have_attribute('data-scale-state', 'ready')
    preview.locator('[data-design-module="header"]').click()
    expect(page.locator('[data-options="header"]')).to_be_visible()
    expect(page.locator('#design-preview-back')).to_be_visible()
    page.locator('#design-close').click()
    page.set_viewport_size({'width': 390, 'height': 844})
    page.locator('#design-open').click()
    expect(preview.locator('body')).to_have_attribute('data-render-state', 'ready')
    expect(preview.locator('[data-design-module="header"]')).to_be_in_viewport()
    assert page.locator('#invoice-designer').evaluate('el => el.scrollWidth <= el.clientWidth + 1')


@pytest.mark.parametrize('viewport', [(1440, 1000), (900, 700), (390, 844)])
def test_designer_overview_centers_full_page_keeps_scrolling_and_zoom_fits_region(live_page, viewport):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    page.set_viewport_size({'width': viewport[0], 'height': viewport[1]})
    page.emulate_media(reduced_motion='reduce')
    page.locator('#design-open').click()
    preview = page.frame_locator('#design-frame')
    expect(preview.locator('body')).to_have_attribute('data-render-state', 'ready')

    def assert_fits(locator):
        expect(page.locator('#design-paper')).to_have_attribute('data-scale-state', 'ready')
        page.wait_for_function('''node => {
            const f = document.getElementById('design-frame');
            const frame = f.getBoundingClientRect();
            const canvas = document.getElementById('design-canvas').getBoundingClientRect();
            const box = node.getBoundingClientRect(), ratio = frame.width / parseFloat(f.style.width);
            const left = frame.left + box.left * ratio, top = frame.top + box.top * ratio;
            return left >= canvas.left + 4 && top >= canvas.top + 4
                && left + box.width * ratio <= canvas.right - 4
                && top + box.height * ratio <= canvas.bottom - 4;
        }''', arg=locator.element_handle())
        canvas = page.locator('#design-canvas').bounding_box()
        box = locator.bounding_box()
        assert box['x'] >= canvas['x'] + 4
        assert box['y'] >= canvas['y'] + 4
        assert box['x'] + box['width'] <= canvas['x'] + canvas['width'] - 4
        assert box['y'] + box['height'] <= canvas['y'] + canvas['height'] - 4
        assert page.locator('#design-canvas').evaluate('el => el.scrollWidth <= el.clientWidth + 1 && el.scrollLeft === 0')

    def assert_overview():
        expect(page.locator('#design-preview-back')).to_be_hidden()
        expect(page.locator('#design-focus, #design-overview')).to_have_count(0)
        sheet = preview.locator('.designer-page').first
        expect(sheet).to_have_attribute('data-rendered', 'true')
        assert_fits(sheet)
        page.wait_for_function("document.getElementById('design-canvas').scrollTop < 1")
        canvas = page.locator('#design-canvas').bounding_box()
        paper = sheet.bounding_box()
        assert paper['x'] + paper['width'] / 2 == pytest.approx(canvas['x'] + canvas['width'] / 2, abs=1)
        assert paper['y'] + paper['height'] / 2 == pytest.approx(canvas['y'] + canvas['height'] / 2, abs=1)
        # The sheet uses the available height unless its width is limiting.
        padding = 12 if viewport[0] <= 900 else 22
        assert min(canvas['width'] - paper['width'], canvas['height'] - paper['height']) == pytest.approx(2 * padding, abs=2)
        assert page.locator('#design-canvas').evaluate('el => el.scrollWidth <= el.clientWidth + 1')

    assert_overview()
    expect(page.locator('#design-preview-back')).to_be_hidden()
    page.locator('#design-sample').select_option('long')
    expect(preview.locator('.designer-page').nth(1)).to_be_attached()
    expect(preview.locator('body')).to_have_attribute('data-render-state', 'ready')
    assert_overview()
    assert page.locator('#design-canvas').evaluate('el => el.scrollHeight > el.clientHeight * 1.5')
    page.locator('#design-canvas').hover()
    page.mouse.wheel(0, 500)
    page.wait_for_function("document.getElementById('design-canvas').scrollTop > 100")
    expect(page.locator('#design-preview-back')).to_be_hidden()
    table = preview.locator('.designer-page').nth(1).locator('[data-design-module="table"]')
    overview_width = table.bounding_box()['width']
    table.click()
    expect(page.locator('#design-preview-back')).to_be_visible()
    page.wait_for_function('''({node, previous}) => {
        const f = document.getElementById('design-frame');
        return node.getBoundingClientRect().width * f.getBoundingClientRect().width / parseFloat(f.style.width) > previous + 1;
    }''', arg={'node': table.element_handle(), 'previous': overview_width})
    assert_fits(table)
    assert table.bounding_box()['width'] > overview_width
    page.locator('#design-preview-back').click()
    assert_overview()
    table.click()
    assert_fits(table)
    page.locator('[data-property="table"][data-value="plain"]').click()
    expect(preview.locator('body')).to_have_attribute('data-design-table', 'plain')
    expect(preview.locator('body')).to_have_attribute('data-render-state', 'ready')
    assert_fits(table)
    page.locator('#design-back').click()
    assert_overview()
    page.locator('[data-module="footer"]').click()
    closing = preview.locator('[data-design-module="footer"]').last
    assert_fits(closing)
    page.locator('#design-preview-back').click()
    # Changing just the height also recalculates the fit, including mobile.
    # The previous size can still report "ready" until ResizeObserver runs.
    # Wait for the new layout before checking its scale and centering.
    old_height = page.locator('.design-stage').evaluate('el => el.clientHeight')
    page.set_viewport_size({'width': viewport[0], 'height': viewport[1] - 100})
    page.wait_for_function("old => document.querySelector('.design-stage').clientHeight < old", arg=old_height)
    assert_overview()
    page.locator('#design-sample').select_option('short')
    expect(preview.locator('.designer-page')).to_have_count(1)
    expect(preview.locator('body')).to_have_attribute('data-render-state', 'ready')
    assert_overview()


def test_designer_zoom_animates_continuously_and_can_reverse(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    page.locator('#design-open').click()
    preview = page.frame_locator('#design-frame')
    expect(preview.locator('body')).to_have_attribute('data-render-state', 'ready')
    expect(page.locator('#design-paper')).to_have_attribute('data-scale-state', 'ready')
    result = page.evaluate('''async () => {
        const paper = document.getElementById('design-paper');
        const frame = () => new Promise(resolve => requestAnimationFrame(resolve));
        const box = () => {
            const r = paper.getBoundingClientRect();
            return {x:r.x, y:r.y, width:r.width};
        };
        await frame(); await frame();
        const before = box();
        document.querySelector('[data-module="footer"]').click();
        let animation;
        for (let i = 0; i < 10 && !animation; i++) {
            await frame(); animation = paper.getAnimations()[0];
        }
        if (animation) { animation.pause(); animation.currentTime = 0; }
        const start = box();
        if (!animation) return {missingAnimation: true};
        const timing = animation.effect.getTiming();
        animation.currentTime = 85;
        await frame();
        const middle = box();
        document.getElementById('design-preview-back').click();
        let active = [];
        for (let i = 0; i < 10; i++) {
            await frame(); active = paper.getAnimations();
            if (active.length && active[0] !== animation) break;
        }
        active.forEach(a => { a.pause(); a.currentTime = 0; });
        const reversed = box();
        active.forEach(a => a.finish());
        await Promise.all(active.map(a => a.finished.catch(() => {})));
        await frame();
        return {before, start, middle, reversed, after:box(), timing, count:active.length};
    }''')
    assert not result.get('missingAnimation')
    assert result['timing']['duration'] <= 300
    assert result['timing']['duration'] >= 150
    assert result['timing']['easing'] != 'linear'
    assert result['start']['width'] == pytest.approx(result['before']['width'], abs=10)
    assert result['start']['y'] == pytest.approx(result['before']['y'], abs=10)
    assert result['middle']['width'] > result['before']['width'] + 10
    assert result['reversed']['width'] == pytest.approx(result['middle']['width'], abs=10)
    assert result['reversed']['y'] == pytest.approx(result['middle']['y'], abs=10)
    assert result['count'] == 1
    for key in ('x', 'y', 'width'):
        assert result['after'][key] == pytest.approx(result['before'][key], abs=1)
    page.emulate_media(reduced_motion='reduce')
    page.locator('[data-module="footer"]').click()
    page.wait_for_function("document.getElementById('design-canvas').scrollTop > 100")
    assert page.locator('#design-paper').evaluate('el => el.getAnimations().length') == 0
    expect(preview.locator('[data-design-module="footer"]')).to_be_in_viewport()


@pytest.mark.parametrize('viewport', [(1280, 720), (390, 844)])
def test_designer_locks_background_scroll_until_closed(live_page, viewport):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    page.set_viewport_size({'width': viewport[0], 'height': viewport[1]})
    page.locator('#design-open').click()
    expect(page.frame_locator('#design-frame').locator('body')).to_have_attribute('data-render-state', 'ready')
    position = page.evaluate('window.scrollY')
    # Wheel input over the backdrop (desktop) or preview edge (mobile) must
    # never reach the invoice form, including at a preview scroll boundary.
    page.mouse.move(3, 3)
    page.mouse.wheel(0, 600)
    page.wait_for_timeout(150)
    assert page.evaluate('window.scrollY') == position
    page.locator('#design-canvas').hover()
    page.mouse.wheel(0, -1000)
    page.wait_for_timeout(150)
    assert page.evaluate('window.scrollY') == position
    page.locator('#design-close').click()
    expect(page.locator('#invoice-designer')).not_to_be_visible()
    assert page.evaluate('window.scrollY') == position
    page.mouse.move(viewport[0] / 2, viewport[1] / 2)
    page.mouse.wheel(0, 500)
    page.wait_for_function('previous => window.scrollY > previous', arg=position)


@pytest.mark.parametrize('language', ('de', 'en'))
def test_designer_curated_template_and_section_reset_preserve_other_edits(live_page, language):
    from playwright.sync_api import expect

    import invoice_design as design

    page, base = live_page
    page.context.add_cookies([{'name': 'lang', 'value': language, 'url': base}])
    page = open_editor(live_page)
    page.emulate_media(reduced_motion='reduce')
    page.locator('#design-open').click()
    expect(page.locator('#design-reset-section')).to_have_text('Allgemeine Einstellungen zurücksetzen' if language == 'de' else 'Reset general settings')
    page.locator('#design-manage').click()
    page.locator('[data-template-id="clear-v3"]').click()
    expect(page.locator('#design-template-description')).to_be_visible()
    page.locator('#design-save').click()
    expect(page.locator('#invoice-designer')).not_to_be_visible()
    path = m.SELLER_FILE.parent / design.FILE_NAME
    assert json.loads(path.read_text())['assignments']['default'] == 'clear-v3'
    page.locator('#design-open').click()
    page.locator('[data-module="footer"]').click()
    page.locator('#design-signoff').fill('Warm regards')
    page.locator('#design-back').click()
    page.locator('[data-module="details"]').click()
    labels = page.locator('#design-date-labels')
    expect(labels).to_be_checked()
    labels.press('Space')
    expect(labels).not_to_be_checked()
    page.locator('#design-reset-section').click()
    expect(labels).to_be_checked()
    hint = page.locator('#design-details-alignment-hint')
    expect(hint).to_be_visible()
    page.locator('[data-property="details"][data-value="right"]').click()
    for position in ('center', 'left', 'right'):
        page.locator(f'[data-property="details_position"][data-value="{position}"]').click()
        expect(labels).to_be_visible()
        expect(labels).to_be_checked()
        expect(hint).to_be_hidden()
        labels.press('Space')
        expect(labels).not_to_be_checked()
        expect(hint).to_be_visible(visible=position == 'right')
        labels.press('Space')
        expect(labels).to_be_checked()
        expect(hint).to_be_hidden()
    page.locator('[data-property="details_align"][data-value="right"]').click()
    expect(labels).to_be_hidden()
    page.locator('[data-property="details_align"][data-value="left"]').click()
    expect(labels).to_be_checked()
    page.locator('[data-property="details"][data-value="left"]').click()
    expect(labels).to_be_hidden()
    expect(hint).to_be_hidden()
    page.locator('[data-property="details"][data-value="row"]').click()
    expect(labels).to_be_visible()
    expect(labels).to_be_checked()
    expect(hint).to_be_visible()
    page.locator('[data-property="details_align"][data-value="right"]').click()
    expect(labels).to_be_hidden()
    page.locator('#design-back').click()
    page.locator('[data-module="total"]').click()
    expect(page.locator('#design-reset-section')).to_have_text('Bereich zurücksetzen' if language == 'de' else 'Reset section')
    page.locator('[data-property="total"][data-value="line"]').click()
    page.locator('#design-reset-section').click()
    expect(page.locator('[data-property="total"][data-value="accent"]')).to_have_attribute('aria-pressed', 'true')
    expect(page.locator('#design-reset-section')).to_be_disabled()
    page.locator('#design-back').click()
    page.locator('[data-module="header"]').click()
    page.locator('[data-property="header"][data-value="line"]').click()
    page.locator('[data-property="compact_align"][data-value="justify"]').click()
    page.locator('#design-header-line').select_option('both')
    page.locator('#design-reset-section').click()
    expect(page.locator('[data-property="header"][data-value="right"]')).to_have_attribute('aria-pressed', 'true')
    expect(page.locator('#design-header-line')).to_have_value('none')
    expect(page.locator('[data-property="compact_align"][data-value="left"]')).to_have_attribute('aria-pressed', 'true')
    page.locator('#design-back').click()
    page.locator('[data-property="density"][data-value="airy"]').click()
    expect(page.locator('#design-reset-section')).to_have_text('Allgemeine Einstellungen zurücksetzen' if language == 'de' else 'Reset general settings')
    page.locator('#design-reset-section').click()
    expect(page.locator('[data-property="density"][data-value="standard"]')).to_have_attribute('aria-pressed', 'true')
    page.locator('#design-save').click()
    expect(page.locator('#invoice-designer')).not_to_be_visible()
    state = json.loads(path.read_text())
    assert state['assignments']['default'] not in design.BUNDLED
    saved = state['templates'][state['assignments']['default']]['settings']
    assert saved == design.BUNDLED['clear-v3'] | {'signoff': 'Warm regards', 'details_align': 'right'}


@pytest.mark.parametrize('language', ['de', 'en'])
def test_invoice_details_number_and_dates_share_sender_axis(live_page, language):
    from test_designer_layout_matrix import spacing_invoice

    import invoice_design as design

    page, base = live_page
    data = spacing_invoice(design.BUNDLED['clear-v3'] | {'details': 'right'})
    data[0].pop('logo')
    data[2].update(number='2026-001', language=language)
    html, _ = m.render_invoice_preview(*data, mode='mini')
    page.set_content(html.replace('<head>', f'<head><base href="{base}/">'))
    page.evaluate('document.fonts.ready')
    starts = page.locator('.sender .v.name, .number-value, .date-value').evaluate_all('''nodes => nodes.map(node => {
        const range = document.createRange();
        range.selectNodeContents(node);
        return range.getBoundingClientRect().left;
    })''')
    assert len(starts) == 5
    assert max(starts) - min(starts) < .2


@pytest.mark.parametrize('font', ('sans', 'serif'))
@pytest.mark.parametrize('density', ('standard', 'compact', 'airy'))
def test_invoice_details_bottom_alignment_shares_last_text_baseline(live_page, font, density):
    from test_designer_layout_matrix import spacing_invoice

    import invoice_design as design

    page, base = live_page
    for content in ('number', 'wrapped_number', 'references', 'labelled_dates'):
        data = spacing_invoice(design.DEFAULT | {
            'details': 'row', 'details_vertical_align': 'bottom', 'font': font, 'density': density,
        })
        if content == 'wrapped_number':
            data[2]['number'] = '2026-PROJECT-' + '1234567890' * 5
        elif content == 'references':
            data[2].update(order_reference='ORDER-2026-0187', ref_number='2026-042', ref_date='2026-11-02')
        elif content == 'labelled_dates':
            data[0].pop('logo')
            data[2]['design'] = design.BUNDLED['clear-v3'] | {'font': font, 'density': density}
        html, _ = m.render_invoice_preview(*data, mode='mini')
        page.set_content(html.replace('<head>', f'<head><base href="{base}/">'))
        page.evaluate('document.fonts.ready')
        if content == 'labelled_dates':
            sender = page.locator('.sender .v.name').bounding_box()
            values = page.locator('.date-value').all()
            assert len(values) == 3
            for value in values:
                assert value.bounding_box()['x'] == pytest.approx(sender['x'], abs=.2)
                assert value.evaluate('el => el.getClientRects().length') == 1
        baselines = page.evaluate('''() => [
            '.invoice-identifiers > :last-child', '.invoice-dates-content > :last-child'
        ].map(selector => {
            const marker = document.createElement('span');
            marker.style.cssText = 'display:inline-block;width:0;height:0;vertical-align:baseline';
            document.querySelector(selector).append(marker);
            return marker.getBoundingClientRect().top;
        })''')
        assert baselines[0] == pytest.approx(baselines[1], abs=.2), content


def test_designer_edits_preserve_scrolled_overview_and_section_zoom(live_page):
    from playwright.sync_api import expect

    page = open_editor(live_page)
    page.emulate_media(reduced_motion='reduce')
    page.locator('#design-open').click()
    expect(page.locator('#design-save')).to_be_enabled()
    page.locator('#design-sample').select_option('long')
    preview = page.frame_locator('#design-frame')
    # PDF generation has its own budget on shared runners; keep the usual
    # short DOM/geometry checks once the current preview has finished painting.
    expect(page.locator('#design-preview-status')).to_be_empty(timeout=60000)
    expect(preview.locator('.designer-page').nth(1)).to_be_attached()
    expect(preview.locator('body')).to_have_attribute('data-render-state', 'ready')
    page.locator('#design-canvas').evaluate('el => el.scrollTo({top: 650, behavior: "instant"})')
    page.wait_for_function("document.getElementById('design-canvas').scrollTop > 500")
    before = page.locator('#design-canvas').evaluate('el => el.scrollTop')
    page.locator('[data-color="#315C85"]').click()
    expect(page.locator('#design-preview-status')).to_be_empty(timeout=60000)
    expect(preview.locator('body')).to_have_attribute('data-design-accent', '#315c85')
    expect(preview.locator('body')).to_have_attribute('data-render-state', 'ready')
    assert page.locator('#design-canvas').evaluate('el => el.scrollTop') == pytest.approx(before, abs=2)
    page.locator('[data-module="footer"]').click()
    target = preview.locator('[data-design-module="footer"]')
    expect(target).to_be_in_viewport()
    def geometry():
        return page.evaluate('''() => {
          const frame = document.getElementById('design-frame');
          const ratio = new DOMMatrix(getComputedStyle(frame).transform).a;
          const target = frame.contentDocument.querySelector('[data-design-module="footer"]');
          return [ratio, document.getElementById('design-paper').getBoundingClientRect().top + target.getBoundingClientRect().top * ratio];
        }''')
    before = geometry()
    page.locator('[data-property="footer"][data-value="compact"]').click()
    expect(page.locator('#design-preview-status')).to_be_empty(timeout=60000)
    expect(preview.locator('body')).to_have_attribute('data-design-footer', 'compact')
    expect(preview.locator('body')).to_have_attribute('data-render-state', 'ready')
    assert geometry() == pytest.approx(before, abs=2)
    assert page.locator('#design-canvas').evaluate('el => el.scrollWidth <= el.clientWidth + 1')
