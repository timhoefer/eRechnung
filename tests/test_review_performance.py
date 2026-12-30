"""Protect measured work counts rather than platform-dependent time limits."""
from types import SimpleNamespace

import pytest
from flask import g
from helpers import export_invoice
from test_browser_workflows import browser as browser
from test_browser_workflows import live_page as live_page
from test_browser_workflows import open_editor
from test_issuer_profiles import FORM
from test_issuer_profiles import client as client
from test_issuer_profiles import fast_generation as fast_generation

import app as m
import invoice_generation
from scripts.windows_ui_test import dismiss_news


def test_rejected_xrechnung_never_renders_pdf(client, monkeypatch):
    def unexpected_render(markup):
        pytest.fail("Rendering rejected XRechnung")

    monkeypatch.setattr(invoice_generation, 'render_html_pdf', unexpected_render)
    monkeypatch.setattr(m.document_validation, 'validate_xml_bytes', lambda xml: (False, ['Rejected']))
    monkeypatch.setattr(m.document_validation, 'validate_schematron', lambda xml: None)
    response = export_invoice(client, data=dict(FORM, profile="xrechnung"))
    assert response.status_code == 422
    assert not list(m.OUTPUT_DIR.glob('*.pdf'))


@pytest.mark.parametrize('csv', [False, True])
def test_file_manager_runs_after_both_locks_are_released(client, fast_generation, monkeypatch, csv):
    assert export_invoice(client, data=FORM).status_code == 200
    locations = []

    def reveal(path):
        assert not g.get("data_locked") and g.get("archive_lock") is None
        assert path.is_absolute() and path.is_file()
        locations.append(path)
        return True

    monkeypatch.setattr(m, "_show_in_file_manager", reveal)
    monkeypatch.setattr(m, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setitem(m.app.config, "DESKTOP", True)
    response = client.get("/export/csv") if csv else client.post(
        "/reveal/" + next(m.OUTPUT_DIR.glob("*.pdf")).name)
    assert response.status_code == 200
    assert len(locations) == 1


def test_restoring_rows_only_updates_new_controls(live_page):
    page = open_editor(live_page)
    calls, currencies = page.evaluate("""() => {
        let calls = 0;
        const sync = syncUnitDisplay;
        syncUnitDisplay = (...args) => { calls++; return sync(...args); };
        const form = document.getElementById('invoice-form');
        form.elements.currency.value = 'USD';
        restoreForm(form, {description: Array(100).fill('Test')});
        const added = [...document.querySelectorAll('#items .disc-type option[value=abs]')].slice(1);
        return [calls, added.map(option => option.text)];
    }""")
    assert calls < 500
    assert currencies == ['$'] * 99


def test_windows_news_waits_for_expected_dialog_only(live_page):
    page = open_editor(live_page)
    page.set_default_timeout(3000)
    page.set_content("""<dialog id="whats-new-dialog" data-auto-open="true" data-seen="false">
        <form method="dialog"><button type="submit">OK</button></form></dialog>
        <script>const news = document.querySelector('dialog');
        news.onclose = () => news.dataset.seen = 'true';
        setTimeout(() => news.showModal(), 150);</script>""")
    dismiss_news(page)
    page.wait_for_function("document.querySelector('dialog').dataset.seen === 'true'")
    dismiss_news(page)
    assert not page.locator("dialog").is_visible()
