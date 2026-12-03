"""Exercise the Windows harness selectors against actual DOM trees, without Win32."""
from types import SimpleNamespace

import cssselect2
import pytest
from lxml import html

from scripts import windows_ui_test as ui


class HtmlPage:
    def __init__(self, markup):
        self.markup = markup

    def locator(self, selector):
        root = cssselect2.ElementWrapper.from_html_root(html.document_fromstring(self.markup))
        nodes = list(root.query_all(selector))
        return SimpleNamespace(count=lambda: len(nodes))


EDITOR = '''<html><body>
<form id="invoice-form"></form>
<div id="settings-pane" hidden>
  <div class="card status ok">Software-Stand: aktuell</div>
</div></body></html>'''
RESULT = '''<html><body>
<div class="card status ok">Validierung bestanden</div>
<div class="actions">
  <a href="/view/Rechnung_2026-003.pdf?issuer=default">PDF ansehen</a>
</div></body></html>'''


def test_export_wait_ignores_settings_success_until_invoice_is_archived(monkeypatch):
    page = HtmlPage(EDITOR)
    # This is the false positive from the old generic success selector.
    assert page.locator(".status.ok").count() == 1
    polls = []

    def complete_export(_seconds):
        polls.append(True)
        page.markup = RESULT

    monkeypatch.setattr(ui.time, "sleep", complete_export)
    ui.wait_for_invoice_result(page, "2026-003")
    assert polls == [True], "The harness read the PDF before the result page arrived"


@pytest.mark.parametrize("markup", [
    EDITOR,
    RESULT.replace("2026-003", "2026-002"),
    RESULT.replace("status ok", "status err"),
    RESULT.replace('<a href="/view/Rechnung_2026-003.pdf?issuer=default">PDF ansehen</a>', ""),
    '<html><body><main class="change-page">Confirm changes first</main></body></html>',
])
def test_only_success_for_the_requested_invoice_completes_export(markup):
    assert not ui.invoice_result_ready(HtmlPage(markup), "2026-003")


def test_successful_result_is_ready_for_new_exports_and_revisions():
    assert ui.invoice_result_ready(HtmlPage(RESULT), "2026-003")
