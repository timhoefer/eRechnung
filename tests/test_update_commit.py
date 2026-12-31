"""Simulate local sync writes that ignore the app's archive lock during shutdown."""
import json
from unittest.mock import Mock

import pytest
from test_macos_update import digest
from test_macos_update import local as local
from test_update_packages import STATUS
from test_update_packages import client as client
from test_update_packages import conn as conn
from test_update_packages import key as key
from test_update_packages import protected as protected
from test_update_packages import queued_update as queued_update

import app
import macos_update
import update_packages
import upgrade_snapshot


@pytest.mark.parametrize("change", ["seller", "new_file", "missing_zip", "damaged_zip"])
def test_external_change_during_final_approval(queued_update, client, monkeypatch, change):
    approve = update_packages._approval_lock

    def external_write(base):
        if change == "seller":
            seller = json.loads(app.SELLER_FILE.read_bytes())
            seller["last_invoice_number"] = "2026-099"
            app._write_json(app.SELLER_FILE, seller)
        elif change == "new_file":
            (app.OUTPUT_DIR / "late.pdf").write_bytes(b"synthetic new invoice")
        else:
            for path in upgrade_snapshot.available_snapshots(app.BASE):
                if change == "missing_zip":
                    path.unlink()
                else:
                    path.write_bytes(b"truncated")
        return approve(base)

    commit = Mock()

    def finish(*, before_commit):
        before_commit()
        commit()

    queued_update.finish_install.side_effect = finish
    monkeypatch.setattr(update_packages, "_approval_lock", external_write)
    with pytest.raises(upgrade_snapshot.SnapshotError):
        app._downloads.finish(queued_update, app._current_package)
    commit.assert_not_called()
    assert client.get(STATUS).json["download"] == "install_failed"


@pytest.mark.parametrize("event", ["unchanged", "sync", "expired"])
def test_final_snapshot_after_mac_assessment(queued_update, client, local, monkeypatch, event):
    macos_update.install(local.archive, "1.2.4", digest(local.archive))
    stage = macos_update._pending.staged.parent
    run = macos_update._run

    def assess(*args):
        result = run(*args)
        if args[0] == "/usr/sbin/spctl":
            if event == "sync":
                (app.OUTPUT_DIR / "late.pdf").write_bytes(b"synthetic new invoice")
            elif event == "expired":
                later = app.time.time_ns() + 86401 * 10**9
                monkeypatch.setattr(app.time, "time_ns", lambda: later)
        return result

    monkeypatch.setattr(macos_update, "_run", assess)
    if event == "unchanged":
        app._downloads.finish(macos_update, app._current_package)
        local.swap.assert_called_once()
        return
    with pytest.raises(InterruptedError if event == "expired" else upgrade_snapshot.SnapshotError):
        app._downloads.finish(macos_update, app._current_package)
    local.swap.assert_not_called()
    assert not stage.exists()
    assert client.get(STATUS).json["download"] == "install_failed"
