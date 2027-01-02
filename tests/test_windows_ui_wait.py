"""Exercise the Windows harness selectors against actual DOM trees, without Win32."""
import json
import os
from types import SimpleNamespace

import cssselect2
import pytest
from lxml import html

import archive_guard
import upgrade_snapshot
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
    ui.wait_for_invoice_result(page, "Rechnung_2026-003.pdf")
    assert polls == [True], "The harness read the PDF before the result page arrived"


@pytest.mark.parametrize("markup", [
    EDITOR,
    RESULT.replace("2026-003", "2026-002"),
    RESULT.replace("Rechnung_", "Invoice_"),
    RESULT.replace(".pdf?", ".pdf.bak?"),
    RESULT.replace("status ok", "status err"),
    RESULT.replace('<a href="/view/Rechnung_2026-003.pdf?issuer=default">PDF ansehen</a>', ""),
    '<html><body><main class="change-page">Confirm changes first</main></body></html>',
])
def test_only_success_for_the_requested_invoice_completes_export(markup):
    assert not ui.invoice_result_ready(HtmlPage(markup), "Rechnung_2026-003.pdf")


@pytest.mark.parametrize("prefix", ["Rechnung", "Invoice"])
@pytest.mark.parametrize("query", ["", "?issuer=default"])
def test_successful_result_is_ready_for_new_exports_and_revisions(prefix, query):
    markup = RESULT.replace("Rechnung_", f"{prefix}_").replace("?issuer=default", query)
    assert ui.invoice_result_ready(HtmlPage(markup), f"{prefix}_2026-003.pdf")


@pytest.fixture
def upgrade_data(tmp_path):
    base = tmp_path / "Profile/eRechnung Beta"
    data = tmp_path / "Rechnungen ä"
    base.mkdir(parents=True)
    (data / "output").mkdir(parents=True)
    (base / "config.json").write_text('{"seen_announcements": ["1.6.3"]}')
    (data / "seller.json").write_text('{"name": "Windows Test Studio"}')
    (data / "customers.json").write_text("[]")
    (data / "output/Invoice_2026-011.xml").write_text("<example/>")
    # The installer manifest always comes from a Windows host, including on macOS CI.
    seed = {name.replace("/", "\\"): sha for name, sha in ui.snapshot(tmp_path).items()}
    return base, data, seed


def _finish_upgrade(base, data):
    identity = "a" * 32
    version = "1.7.0-rc.1"
    archive = upgrade_snapshot.create_snapshot(base, data, version, archive_id=identity)
    (base / ".erechnung-installation.json").write_text(json.dumps({"id": identity, "version": version}))
    (data / "output/.erechnung-archive-id").write_text(identity)
    return archive


def test_installed_backup_checked_against_old_profile_and_preserved_on_uninstall(tmp_path, upgrade_data):
    base, data, seed = upgrade_data
    archive = _finish_upgrade(base, data)
    (base / "config.json").write_text('{"seen_announcements": ["1.7.0-rc.1"]}')
    (data / "seller.json").write_text('{"name": "Changed after upgrade"}')
    assert ui.verify_upgrade_backup(tmp_path, seed, "1.7.0-rc.1") == (archive.name, ui.digest(archive))
    after = ui.snapshot(tmp_path)
    archive.unlink()
    with pytest.raises(AssertionError, match="Lost user file"):
        ui.verify_snapshot(tmp_path, after)


@pytest.mark.parametrize("sync", [False, True])
def test_upgrade_from_170_preserves_archive_identity_and_updates_local_state(tmp_path, upgrade_data, monkeypatch, sync):
    base, data, _ = upgrade_data
    identity = "a" * 32
    (base / "config.json").write_text('{"seen_announcements": ["1.7.0"]}')
    (base / ".erechnung-installation.json").write_text(json.dumps({
        "id": identity, "version": "1.7.0", "required": ["seller.json", "customers.json"],
    }))
    (data / "output/.erechnung-archive-id").write_text(identity)
    seed = {name.replace("/", "\\"): sha for name, sha in ui.snapshot(tmp_path).items()}
    assert r"Profile\eRechnung Beta\.erechnung-installation.json" in seed
    assert r"Rechnungen ä\output\.erechnung-archive-id" in seed

    def write_json(path, state):
        path.write_text(json.dumps(state))

    # A sync client can refresh a directory timestamp on first access. The
    # Windows installer must still find one complete backup of the old profile.
    pauses = []
    monkeypatch.setattr(upgrade_snapshot, "sleep", pauses.append)
    if sync:
        verify = upgrade_snapshot.verify_snapshot

        def refresh(path):
            if not pauses:
                os.utime(data / "output", (1_700_000_000, 1_700_000_000))
            return verify(path)

        monkeypatch.setattr(upgrade_snapshot, "verify_snapshot", refresh)

    guard = archive_guard.ArchiveGuard(base, "1.7.1")
    assert guard.prepare(data, write_json) is None
    assert guard.active == identity
    assert len(pauses) == int(sync)
    (archive,) = (base / "Backups").glob("*.zip")
    assert ui.verify_upgrade_backup(tmp_path, seed, "1.7.1") == (archive.name, ui.digest(archive))


@pytest.mark.parametrize("change", ["different_contents", "missing_file", "second_copy", "wrong_version", "other_archive"])
def test_installed_backup_cannot_pass_on_valid_but_wrong_zip(tmp_path, upgrade_data, change):
    base, data, seed = upgrade_data
    if change == "different_contents":
        (data / "seller.json").write_text("{}")
    elif change == "missing_file":
        (data / "customers.json").unlink()
    _finish_upgrade(base, data)
    if change == "second_copy":
        upgrade_snapshot.create_snapshot(base, data, "1.7.0-rc.1")
    if change == "other_archive":
        (data / "output/.erechnung-archive-id").write_text("b" * 32)
    version = "1.7.0" if change == "wrong_version" else "1.7.0-rc.1"
    with pytest.raises(AssertionError):
        ui.verify_upgrade_backup(tmp_path, seed, version)
