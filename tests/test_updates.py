"""Local-only release checks with simulated GitHub responses and clock."""
import importlib.util
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import ANY, Mock, patch

import pytest
from helpers import configure_test_store

import app
import app_updates as updates

START = "/updates/startup"
MANUAL = "/check-updates"
PREF = "/updates/preference"
DAY = 86_400_000_000_000


@pytest.fixture
def client(tmp_path, monkeypatch):
    configure_test_store(monkeypatch, tmp_path / "invoices", base=tmp_path)
    monkeypatch.setattr(app, "APP_VERSION", "1.6.3")
    monkeypatch.setattr(updates, "fetch_release", Mock(return_value={"tag_name": "v1.10.0"}))
    return app.app.test_client()


def notice(level="critical", start="1.6.0", end="1.6.4"):
    return {"severity": level, "from": start, "before": end, "de": "Bitte prüfen", "en": "Please check"}


def release(*rows):
    return {"tag_name": "v1.10.0", "body": "Notes\n<!-- erechnung-updates-v1\n" + json.dumps(rows) + "\n-->"}


def test_only_explicit_local_boolean_can_opt_in(client):
    assert app._update_preference() is None
    for value in (1, "true", [], None, {}):
        assert client.post(PREF, json={"enabled": value}).status_code == 400
    for path in (PREF, START, "/check-updates"):
        assert client.get(path).status_code == 405
        assert client.post(path, headers={"Origin": "https://example.org"}, json={"enabled": True}).status_code == 403
    assert client.post(START, json={"enabled": True}).json["enabled"] is None
    assert client.post(PREF, json={"enabled": False}).json == {"enabled": False}
    assert client.post(START).json["enabled"] is False
    updates.fetch_release.assert_not_called()
    assert client.post("/check-updates").json["latest"] == "1.10.0"
    updates.fetch_release.assert_called_once_with()
    assert app._update_preference() is False
    assert not app.CONFIG_FILE.exists()
    assert not (app.DATA_DIR / "update-check.json").exists()


@pytest.mark.parametrize("broken", ["not JSON", '["enabled"]', '{"enabled":"yes"}',
                                    '{"enabled":true,"last_attempt":"yesterday"}'])
def test_unreadable_or_invalid_state_never_enables_a_check(client, tmp_path, broken):
    (tmp_path / "update-check.json").write_text(broken)
    assert client.post(START).json["enabled"] is None
    updates.fetch_release.assert_not_called()


def test_startup_limits_attempts_including_failure_across_restarts(client, monkeypatch):
    now = DAY * 20
    monkeypatch.setattr(app.time, "time_ns", lambda: now)
    assert client.post(PREF, json={"enabled": True}).status_code == 200
    updates.fetch_release.side_effect = OSError("offline")
    assert client.post(START).json["error"] == "offline"
    updates.fetch_release.side_effect = None
    other = app.app.test_client()
    now += DAY - 1
    other.post(PREF, json={"enabled": False})
    other.post(PREF, json={"enabled": True})
    assert not other.post(START).json["update_available"]
    now += 1
    assert not other.post(START + "?cached=1").json["update_available"]
    updates.fetch_release.assert_called_once()
    assert other.post(START).json["latest"] == "1.10.0"
    assert client.post(START).json["update_available"]
    assert updates.fetch_release.call_count == 2
    assert client.post("/check-updates").json["update_available"]
    assert updates.fetch_release.call_count == 3


def test_reenable_preserves_newer_manual_warning(client, monkeypatch):
    now = DAY * 20
    monkeypatch.setattr(app.time, "time_ns", lambda: now)
    path = app.BASE / "update-check.json"
    client.post(PREF, json={"enabled": True})
    updates.fetch_release.return_value = {"tag_name": "v1.9.9"}
    assert client.post(START).json["latest"] == "1.9.9"
    client.post(PREF, json={"enabled": False})
    before = path.read_bytes()
    now += DAY // 2
    updates.fetch_release.return_value = release(notice())
    assert client.post("/check-updates").json["severity"] == "critical"
    assert path.read_bytes() == before
    assert not client.post(START).json["update_available"]

    client.post(PREF, json={"enabled": True})
    info = client.post(START).json
    assert (info["latest"], info["severity"]) == ("1.10.0", "critical")
    assert updates.read_state(path)["release"]["tag"] == "v1.10.0"
    client.set_cookie("lang", "en")
    assert client.post(START + "?cached=1").json["message"] == "Please check"
    assert updates.fetch_release.call_count == 2
    now += DAY // 2
    client.post(START)
    assert updates.fetch_release.call_count == 3


def test_reenable_keeps_newer_check_from_another_instance(client):
    client.post(PREF, json={"enabled": False})
    assert client.post("/check-updates").json["latest"] == "1.10.0"
    # A second instance enabled checks and fetched an even newer version.
    path = app.BASE / "update-check.json"
    app._write_json(path, {"enabled": True, "last_attempt": app.time.time_ns(),
                           "release": {"tag": "v1.11.0", "notices": [notice()]}})
    info = client.post(START).json
    assert (info["latest"], info["severity"]) == ("1.11.0", "critical")
    updates.fetch_release.assert_called_once()


def test_clock_rollback_recovers_after_one_day(client, monkeypatch):
    now = DAY * 500
    monkeypatch.setattr(app.time, "time_ns", lambda: now)
    client.post(PREF, json={"enabled": True})
    updates.fetch_release.return_value = release(notice())
    assert client.post(START).json["severity"] == "critical"
    now = DAY * 100
    assert client.post(START).json["severity"] == "critical"
    assert updates.read_state(app.BASE / "update-check.json")["last_attempt"] == now
    now += DAY - 1
    assert client.post(START).json["severity"] == "critical"
    updates.fetch_release.assert_called_once()
    now += 1
    updates.fetch_release.return_value = {"tag_name": "v1.11.0"}
    assert client.post(START).json["latest"] == "1.11.0"
    assert updates.fetch_release.call_count == 2


def test_cache_reranks_per_version_and_language_and_survives_offline(client, monkeypatch):
    now = DAY * 20
    monkeypatch.setattr(app.time, "time_ns", lambda: now)
    client.post(PREF, json={"enabled": True})
    updates.fetch_release.return_value = release(notice("important", end="1.8.0"), notice())
    assert client.post(START).json["severity"] == "critical"
    client.set_cookie("lang", "en")
    assert client.post(START).json["message"] == "Please check"
    updates.fetch_release.assert_called_once()
    now += DAY
    updates.fetch_release.side_effect = OSError("offline")
    assert client.post(START).json["severity"] == "critical"
    assert client.post("/check-updates").json["error"] == "offline"
    for version, level in [("1.5.0", "normal"), ("1.6.0", "critical"), ("1.6.4", "important"), ("1.8.0", "normal")]:
        monkeypatch.setattr(app, "APP_VERSION", version)
        assert client.post(START).json["severity"] == level
    monkeypatch.setattr(app, "APP_VERSION", "1.10.0")
    assert not client.post(START).json["update_available"]
    assert updates.fetch_release.call_count == 3


def test_no_automatic_request_if_attempt_cannot_be_saved(client, monkeypatch):
    client.post(PREF, json={"enabled": True})
    monkeypatch.setattr(app, "_write_json", Mock(side_effect=OSError("read-only")))
    assert client.post(START).json["error"] == "offline"
    updates.fetch_release.assert_not_called()
    assert client.post(PREF, json={"enabled": False}).status_code == 503
    assert client.post("/check-updates").json["update_available"]


def test_read_only_storage_retains_known_critical_notice(client, monkeypatch):
    now = DAY * 20
    monkeypatch.setattr(app.time, "time_ns", lambda: now)
    updates.fetch_release.return_value = release(notice())
    client.post(PREF, json={"enabled": True})
    assert client.post(START).json["severity"] == "critical"
    now += DAY
    monkeypatch.setattr(app, "_write_json", Mock(side_effect=OSError("read-only")))
    assert client.post(START).json["severity"] == "critical"
    updates.fetch_release.assert_called_once()


@pytest.mark.parametrize("disable", [False, True])
def test_reload_during_startup_waits_for_current_notice_and_respects_opt_out(client, disable):
    started, resume = Event(), Event()

    def slow_check():
        started.set()
        assert resume.wait(10)
        return release(notice())

    updates.fetch_release.side_effect = slow_check
    client.post(PREF, json={"enabled": True})
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(app.app.test_client().post, START)
        try:
            assert started.wait(5)
            assert updates.read_state(app.BASE / "update-check.json")["last_attempt"] > 0
            other = app.app.test_client()
            other.set_cookie("lang", "en")
            reload = pool.submit(other.post, START + "?cached=1")
            if disable:
                assert client.post(PREF, json={"enabled": False}).status_code == 200
        finally:
            resume.set()
        assert first.result().json["update_available"] == (not disable)
        assert reload.result().json["message"] == ("" if disable else "Please check")
    updates.fetch_release.assert_called_once()
    assert app._update_preference() == (not disable)


@pytest.mark.parametrize("invalid", [
    {"tag_name": "v9.0.0-beta"}, {"tag_name": "v1.9.9", "draft": True},
    {"tag_name": "v9.9.9", "prerelease": True}, {"tag_name": "../bad"}, [], None,
])
def test_untrusted_or_prerelease_tags_are_not_offered(client, invalid):
    updates.fetch_release.return_value = invalid
    assert client.post("/check-updates").json["error"] == "offline"


def test_invalid_metadata_cannot_escalate_or_supply_a_link(client):
    updates.fetch_release.return_value = dict(
        release(notice("unknown"), notice(start="invalid"), notice(end="9.9.9"),
                dict(notice(), en=None), dict(notice(), de="\ud800")),
        html_url="https://example.org", assets=[{"name": "other"}],
    )
    client.post(PREF, json={"enabled": True})
    data = client.post(START).json
    assert data["update_available"] and data["severity"] == "normal" and not data["message"]
    assert data["url"] == "https://github.com/timhoefer/eRechnung/releases/tag/v1.10.0"
    state = (app.BASE / "update-check.json").read_text()
    assert "example.org" not in state and "assets" not in state
    updates.fetch_release.return_value["body"] = "<!-- erechnung-updates-v1 broken -->"
    assert client.post("/check-updates").json["severity"] == "normal"


def test_only_one_fixed_request_without_local_metadata_or_redirects():
    with patch("http.client.HTTPSConnection") as https:
        connection = https.return_value
        response = connection.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"tag_name":"v9.9.9"}'
        assert updates.fetch_release() == {"tag_name": "v9.9.9"}
        https.assert_called_once_with("api.github.com", timeout=5, context=ANY)
        connection.request.assert_called_once_with(
            "GET", "/repos/timhoefer/eRechnung/releases/latest",
            headers={"Accept": "application/vnd.github+json", "User-Agent": "eRechnung"})
        response.read.assert_called_once_with(updates.MAX_BYTES + 1)
        response.status = 302
        with pytest.raises(OSError):
            updates.fetch_release()
        assert connection.request.call_count == 2
        response.status = 200
        response.read.return_value = b"x" * (updates.MAX_BYTES + 1)
        with pytest.raises(ValueError, match="Oversized"):
            updates.fetch_release()
        assert connection.close.call_count == 3


def test_mac_uses_system_roots_if_the_build_machine_ca_path_is_absent(monkeypatch):
    monkeypatch.setattr(updates.sys, "platform", "darwin")
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    with patch("ssl.create_default_context") as default:
        context = default.return_value
        context.cert_store_stats.return_value = {"x509_ca": 0}
        assert updates.tls_context() is context
        context.load_verify_locations.assert_called_once_with(cafile="/etc/ssl/cert.pem")
        monkeypatch.setenv("SSL_CERT_FILE", "custom.pem")
        updates.tls_context()
        assert context.load_verify_locations.call_count == 1


def set_pref(client, enabled, initial=False):
    return client.post(PREF, json={"enabled": enabled, "initial": initial}).get_json()


def test_late_initial_opt_out(client):
    assert set_pref(client, True, initial=True) == {"enabled": True}
    other = app.app.test_client()
    result = set_pref(other, False, initial=True)
    assert result == {"enabled": False}
    assert set_pref(client, True, initial=True) == {"enabled": False}
    assert client.post(START).json["enabled"] is False
    updates.fetch_release.assert_not_called()


@pytest.mark.parametrize("error", [OSError("I/O failure"), PermissionError("unreadable")])
def test_late_opt_in_during_read_error_preserves_optout(client, error):
    assert set_pref(client, False) == {"enabled": False}
    path = app.BASE / "update-check.json"
    before = path.read_bytes()
    with patch.object(Path, "read_text", side_effect=error):
        response = client.post(PREF, json={"enabled": True, "initial": True})
        assert response.status_code == 503
        assert response.json == {"error": "storage"}
        assert not client.post(START).json["enabled"]
    assert path.read_bytes() == before
    assert client.post(START).json["enabled"] is False
    updates.fetch_release.assert_not_called()


def test_recent_critical_retained_when_only_cache_write_fails(client, monkeypatch):
    assert set_pref(client, True) == {"enabled": True}
    original = app._write_json
    writes = 0

    def flaky(path, state):
        nonlocal writes
        writes += 1
        if writes == 2:
            raise OSError("Temporary storage failure on cache write")
        return original(path, state)

    monkeypatch.setattr(app, "_write_json", flaky)
    updates.fetch_release.return_value = release(notice())
    assert client.post(START).json["severity"] == "critical"
    client.set_cookie("lang", "en")
    translated = client.post(START + "?cached=1").json
    again = client.post(START).json
    assert (translated["message"], again["severity"], updates.fetch_release.call_count) == (
        "Please check",
        "critical",
        1,
    )


def test_manual_while_read_only_retained_until_next_check(client):
    assert set_pref(client, True) == {"enabled": True}
    updates.fetch_release.return_value = {"tag_name": "v1.9.9"}
    assert client.post(START).json["latest"] == "1.9.9"
    updates.fetch_release.return_value = release(notice())
    with patch.object(app, "_write_json", side_effect=OSError("read-only")):
        assert client.post(MANUAL).json["severity"] == "critical"
    client.set_cookie("lang", "en")
    translated = client.post(START + "?cached=1").json
    again = client.post(START).json
    assert (translated["message"], again["severity"], updates.fetch_release.call_count) == (
        "Please check",
        "critical",
        2,
    )


@pytest.fixture
def second_instance(client, monkeypatch):
    """Same local store and clock, separate server locks and session caches."""
    spec = importlib.util.spec_from_file_location("another_app", app.__file__)
    app_b = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "another_app", app_b)
    spec.loader.exec_module(app_b)
    monkeypatch.setattr(app_b, "BASE", app.BASE)
    monkeypatch.setattr(app_b, "APP_VERSION", app.APP_VERSION)
    return app_b.app.test_client()


def test_another_instance_persisted_newer_manual_result(client, second_instance):
    other = second_instance
    assert set_pref(client, True) == {"enabled": True}
    updates.fetch_release.return_value = {"tag_name": "v1.8.8"}
    assert client.post(START).json["latest"] == "1.8.8"
    assert set_pref(client, False) == {"enabled": False}
    updates.fetch_release.return_value = {"tag_name": "v1.9.9"}
    assert client.post(MANUAL).json["latest"] == "1.9.9"
    updates.fetch_release.return_value = release(notice())
    assert other.post(MANUAL).json["severity"] == "critical"
    assert set_pref(other, True) == {"enabled": True}
    assert other.post(START).json["severity"] == "critical"
    path = app.BASE / "update-check.json"
    assert updates.read_state(path)["release"]["tag"] == "v1.10.0"
    again = client.post(START).json
    assert (
        again["severity"],
        updates.read_state(path)["release"]["tag"],
        other.post(START).json["severity"],
    ) == ("critical", "v1.10.0", "critical")


def test_late_automatic_response_cannot_replace_newer_result_at_same_timestamp(
        client, second_instance, monkeypatch):
    monkeypatch.setattr(app.time, "time_ns", lambda: DAY * 20)
    assert set_pref(client, True) == {"enabled": True}

    def interrupted_check():
        updates.fetch_release.side_effect = None
        updates.fetch_release.return_value = release(notice())
        assert second_instance.post(MANUAL).json["severity"] == "critical"
        return {"tag_name": "v1.9.9"}

    updates.fetch_release.side_effect = interrupted_check
    assert client.post(START).json["severity"] == "critical"
    assert second_instance.post(START + "?cached=1").json["severity"] == "critical"
    assert updates.fetch_release.call_count == 2


def test_unreadable_file_optout_cannot_reset_daily_attempt(client, monkeypatch):
    now = DAY * 20
    monkeypatch.setattr(app.time, "time_ns", lambda: now)
    assert set_pref(client, True) == {"enabled": True}
    updates.fetch_release.return_value = release(notice())
    assert client.post(START).json["severity"] == "critical"
    path = app.BASE / "update-check.json"
    # Simulate the read denial on platforms where chmod(0) has no effect, too.
    before = path.read_bytes()
    with patch.object(Path, "read_text", side_effect=PermissionError("unreadable")):
        assert client.post(PREF, json={"enabled": False}).status_code == 503
    assert path.read_bytes() == before
    now += 1
    assert set_pref(client, True) == {"enabled": True}
    updates.fetch_release.side_effect = OSError("offline")
    again = client.post(START).json
    assert (again["severity"], updates.fetch_release.call_count) == ("critical", 1)


def test_read_only_lock_keeps_warning_until_superseded(client):
    assert set_pref(client, True) == {"enabled": True}
    updates.fetch_release.return_value = {"tag_name": "v1.9.9"}
    assert client.post(START).json["latest"] == "1.9.9"
    updates.fetch_release.return_value = release(notice())
    with patch.object(app, "data_lock", side_effect=PermissionError("read-only")):
        assert client.post(MANUAL).json["severity"] == "critical"
        assert client.post(START + "?cached=1").json["severity"] == "critical"
    # A subsequent successful check replaces the in-memory notice.
    updates.fetch_release.return_value = {"tag_name": "v1.11.0"}
    assert client.post(MANUAL).json["latest"] == "1.11.0"
    assert client.post(START + "?cached=1").json["latest"] == "1.11.0"
    assert updates.fetch_release.call_count == 3


def test_failed_newer_check_does_not_hide_only_known_critical(client, second_instance):
    assert set_pref(client, True) == {"enabled": True}

    def delayed_first_check():
        updates.fetch_release.side_effect = OSError("offline")
        assert second_instance.post(MANUAL).json["error"] == "offline"
        return release(notice())

    updates.fetch_release.side_effect = delayed_first_check
    result = client.post(START).json
    cached = second_instance.post(START).json
    assert updates.fetch_release.call_count == 2
    assert (result["severity"], cached["severity"]) == ("critical", "critical")


def test_manual_result_uses_newer_saved_critical(client, second_instance):
    assert set_pref(client, True) == {"enabled": True}

    def delayed_manual():
        updates.fetch_release.side_effect = None
        updates.fetch_release.return_value = release(notice())
        assert second_instance.post(MANUAL).json["severity"] == "critical"
        return {"tag_name": "v1.6.3"}

    updates.fetch_release.side_effect = delayed_manual
    result = client.post(MANUAL).json
    cached = client.post(START + "?cached=1").json
    assert updates.fetch_release.call_count == 2
    assert (result["severity"], result["latest"], cached["severity"]) == (
        "critical",
        "1.10.0",
        "critical",
    )


def test_manual_result_retained_across_optout_while_manual_check_running(client):
    assert set_pref(client, True) == {"enabled": True}
    updates.fetch_release.return_value = {"tag_name": "v1.9.9"}
    assert client.post(START).json["latest"] == "1.9.9"

    started, resume = Event(), Event()

    def delayed_manual():
        started.set()
        assert resume.wait(10)
        return release(notice())

    updates.fetch_release.side_effect = delayed_manual
    with ThreadPoolExecutor(max_workers=1) as pool:
        request = pool.submit(app.app.test_client().post, MANUAL)
        try:
            assert started.wait(5)
            assert set_pref(client, False) == {"enabled": False}
        finally:
            resume.set()
        assert request.result().json["severity"] == "critical"
    assert set_pref(client, True) == {"enabled": True}
    cached = client.post(START).json
    assert updates.fetch_release.call_count == 2
    assert (cached["severity"], cached["latest"]) == ("critical", "1.10.0")


def test_revision_is_independent_of_checks_and_stale_optouts_remain_valid(client, second_instance):
    header = "X-Update-Consent"
    initial = client.get("/updates/state")
    assert initial.headers["Cache-Control"] == "no-store"
    old = {header: initial.json["consent_revision"]}
    accepted = second_instance.post(PREF, headers=old, json={"enabled": True})
    revision = accepted.headers[header]
    assert revision != old[header]
    assert client.post(START).json["enabled"] is True
    assert client.get("/updates/state").json["consent_revision"] == revision
    off = client.post(PREF, headers=old, json={"enabled": False})
    assert off.json["enabled"] is False
    assert off.headers[header] != revision
    for stale in (old, {header: revision}):
        assert second_instance.post(PREF, headers=stale, json={"enabled": True}).status_code == 409
    with patch.object(Path, "read_text", side_effect=OSError("unavailable")):
        failure = client.get("/updates/state")
        assert failure.status_code == 503
        assert failure.headers["Cache-Control"] == "no-store"
    assert client.get("/updates/state").json["enabled"] is False
    updates.fetch_release.assert_called_once_with()


def test_success_during_later_check_does_not_preempt_it(client, second_instance, monkeypatch):
    monkeypatch.setattr(app.time, "time_ns", lambda: DAY * 20)
    assert set_pref(client, True) == {"enabled": True}
    first, second, resume_first, resume_second = Event(), Event(), Event(), Event()

    def delayed():
        if not first.is_set():
            first.set()
            assert resume_first.wait(10)
            return {"tag_name": "v1.9.9"}
        second.set()
        assert resume_second.wait(10)
        return release(notice())

    updates.fetch_release.side_effect = delayed
    with ThreadPoolExecutor(max_workers=2) as pool:
        older = pool.submit(client.post, START)
        try:
            assert first.wait(5)
            newer = pool.submit(second_instance.post, MANUAL)
            assert second.wait(5)
            resume_first.set()
            assert older.result(timeout=5).json["latest"] == "1.9.9"
        finally:
            resume_first.set()
            resume_second.set()
        assert newer.result().json["severity"] == "critical"
    assert client.post(START).json["severity"] == "critical"
    assert updates.fetch_release.call_count == 2


def test_manual_only_check_sees_later_success_in_another_instance(client, second_instance):
    assert set_pref(client, False) == {"enabled": False}

    def delayed():
        assert set_pref(second_instance, True) == {"enabled": True}
        updates.fetch_release.side_effect = None
        updates.fetch_release.return_value = release(notice())
        assert second_instance.post(START).json["severity"] == "critical"
        return {"tag_name": "v1.6.3"}

    updates.fetch_release.side_effect = delayed
    assert client.post(MANUAL).json["severity"] == "critical"
    assert client.post(START).json["severity"] == "critical"
    assert updates.fetch_release.call_count == 2


@pytest.mark.parametrize("consent", ["off", "during", "after", "reopt"])
@pytest.mark.parametrize("following", ["none", "offline", "superseded"])
def test_manual_notice_session_matrix(client, second_instance, consent, following):
    """Navigation cannot reactivate checks or resurrect a superseded warning."""
    assert set_pref(client, consent != "off")["enabled"] is (consent != "off")

    def get_notice():
        if consent == "during":
            assert set_pref(second_instance, False)["enabled"] is False
        return release(notice())

    updates.fetch_release.side_effect = get_notice
    assert client.post(MANUAL).json["severity"] == "critical"
    assert set_pref(client, False)["enabled"] is False
    if consent == "reopt":
        assert set_pref(client, True)["enabled"] is True
        assert client.post(START).json["severity"] == "critical"
        assert set_pref(client, False)["enabled"] is False
    updates.fetch_release.assert_called_once_with()
    if following == "offline":
        updates.fetch_release.side_effect = OSError("offline")
        assert client.post(MANUAL).json["error"] == "offline"
    elif following == "superseded":
        updates.fetch_release.side_effect = None
        updates.fetch_release.return_value = {"tag_name": "v1.6.3"}
        assert set_pref(second_instance, True)["enabled"] is True
        assert not second_instance.post(MANUAL).json["update_available"]
        assert set_pref(second_instance, False)["enabled"] is False

    calls = updates.fetch_release.call_count
    path = app.BASE / "update-check.json"
    before = path.read_bytes()
    client.set_cookie("lang", "en")
    cached = client.post(START + "?cached=1").json
    assert cached["enabled"] is False
    if following == "superseded":
        assert not cached["update_available"]
    else:
        assert (cached["severity"], cached["message"]) == ("critical", "Please check")
    assert client.post(START).json["latest"] is None
    expected = "1.6.3" if following == "superseded" else None
    assert second_instance.post(START + "?cached=1").json["latest"] == expected
    assert updates.fetch_release.call_count == calls
    assert path.read_bytes() == before


def test_simultaneous_promotion_and_critical(client, second_instance, monkeypatch):
    now = updates.INTERVAL_NS * 20
    monkeypatch.setattr(app.time, "time_ns", lambda: now)
    set_pref(client, False)
    updates.fetch_release.return_value = {"tag_name": "v1.6.3"}
    assert client.post(MANUAL).json["latest"] == "1.6.3"
    set_pref(second_instance, True)
    start, done = Event(), Event()

    def delayed():
        start.set()
        assert done.wait(timeout=10)
        return release(notice())

    updates.fetch_release.side_effect = delayed
    with ThreadPoolExecutor(max_workers=1) as pool:
        in_flight = pool.submit(second_instance.post, START)
        try:
            assert start.wait(timeout=5)
            registered = updates.read_state(app.BASE / "update-check.json")
            client.post(START + "?cached=1")
            promoted = updates.read_state(app.BASE / "update-check.json")
        finally:
            done.set()
        actual = in_flight.result(timeout=5).json
    cached = client.post(START + "?cached=1").json
    now += updates.INTERVAL_NS - 1
    before_expiry = second_instance.post(START).json
    assert updates.fetch_release.call_count == 2
    # A new check at the 24-hour boundary succeeds. The existing warning
    # must also have been visible throughout the preceding cooldown.
    now += 1
    updates.fetch_release.side_effect = None
    updates.fetch_release.return_value = release(notice())
    assert client.post(START).json["severity"] == "critical"
    assert updates.fetch_release.call_count == 3
    assert [reply["severity"] for reply in (actual, cached, before_expiry)] == [
        "critical",
        "critical",
        "critical",
    ], (registered, promoted)


def test_transient_preference_denial(client):
    set_pref(client, True)
    updates.fetch_release.return_value = {"tag_name": "v1.6.3"}
    assert client.post(START).json["latest"] == "1.6.3"
    updates.fetch_release.return_value = release(notice())
    original_read = Path.read_text

    def transient(self, *args, **kwargs):
        if self == app.BASE / "update-check.json":
            raise PermissionError("temporarily denied")
        return original_read(self, *args, **kwargs)

    with patch.object(Path, "read_text", transient):
        manual = client.post(MANUAL).json
    client.set_cookie("lang", "en")
    cached = client.post(START + "?cached=1").json
    assert updates.fetch_release.call_count == 2
    assert (manual["severity"], cached["severity"], cached["message"]) == (
        "critical",
        "critical",
        "Please check",
    )


@pytest.mark.parametrize("after_reboot", [False, True])
@pytest.mark.parametrize("newer_first", [False, True])
@pytest.mark.parametrize("same_tick", [False, True])
def test_older_manual_promotion_after_newer_manual(
        client, second_instance, after_reboot, newer_first, same_tick, monkeypatch):
    # Previous automatic check starts the cooldown, then both users switch to manually checking.
    set_pref(client, True)
    updates.fetch_release.return_value = {"tag_name": "v1.6.3"}
    assert client.post(START).json["latest"] == "1.6.3"
    set_pref(client, False)
    if after_reboot:
        # A previous manual result can have a higher clock value from the
        # previous boot. The two new checks still have a definite order.
        path = app.BASE / "update-check.json"
        app._write_json(path, dict(updates.read_state(path), manual_order=2**61))
    if same_tick:
        # Two distinct requests can fall in the same Windows monotonic clock tick.
        clock = Mock(wraps=app.time)
        clock.monotonic_ns.return_value = 100
        clock.perf_counter_ns.side_effect = [101, 102]
        monkeypatch.setattr(app, "time", clock)
        monkeypatch.setattr(sys.modules["another_app"], "time", clock)
    assert client.post(MANUAL).json["latest"] == "1.6.3"
    updates.fetch_release.return_value = release(notice())
    assert second_instance.post(MANUAL).json["severity"] == "critical"
    set_pref(client, True)
    if newer_first:
        assert second_instance.post(START).json["severity"] == "critical"
    client.post(START)
    assert updates.fetch_release.call_count == 3
    assert second_instance.post(START + "?cached=1").json["severity"] == "critical"
    assert client.post(START + "?cached=1").json["severity"] == "critical"


def test_failed_newer_write_and_late_older_success(client, second_instance):
    set_pref(client, True)
    another = sys.modules["another_app"]
    write = another._write_json

    def flaky(path, data):
        if "release" in data:
            raise OSError("Temporary storage failure on cache write")
        write(path, data)

    def older():
        updates.fetch_release.side_effect = None
        updates.fetch_release.return_value = release(notice())
        with patch.object(another, "_write_json", side_effect=flaky):
            assert second_instance.post(MANUAL).json["severity"] == "critical"
        return {"tag_name": "v1.6.3"}

    updates.fetch_release.side_effect = older
    client.post(START)
    assert second_instance.post(START + "?cached=1").json["severity"] == "critical"


def test_newer_saved_critical_after_temporarily_unreadable_manual(client, second_instance):
    set_pref(client, True)
    updates.fetch_release.return_value = {"tag_name": "v1.6.3"}
    assert client.post(START).json["latest"] == "1.6.3"
    original_read = Path.read_text

    def transient(self, *args, **kwargs):
        if self == app.BASE / "update-check.json":
            raise PermissionError("temporarily denied")
        return original_read(self, *args, **kwargs)

    with patch.object(Path, "read_text", transient):
        assert client.post(MANUAL).json["latest"] == "1.6.3"
    updates.fetch_release.return_value = release(notice())
    assert second_instance.post(MANUAL).json["severity"] == "critical"
    client.set_cookie("lang", "en")
    translated = client.post(START + "?cached=1").json
    again = client.post(START).json
    assert updates.fetch_release.call_count == 3
    assert (translated["severity"], again["severity"]) == ("critical", "critical")
    assert translated["message"] == "Please check"


@pytest.mark.parametrize(("local", "saved"), [("1.9.9", "1.10.0"), ("1.10.0", "1.9.9")])
def test_unordered_equal_warnings_prefer_higher_version_until_fresh_success(client, second_instance, local, saved):
    set_pref(client, True)
    updates.fetch_release.return_value = dict(release(notice()), tag_name="v" + local)
    # Keep read_state's distinction between strict reads and package status
    # reads, which treat an inaccessible file as missing consent.
    with patch.object(Path, "read_text", side_effect=PermissionError("temporarily denied")):
        assert client.post(MANUAL).json["severity"] == "critical"
    updates.fetch_release.return_value = dict(release(notice()), tag_name="v" + saved)
    assert second_instance.post(MANUAL).json["severity"] == "critical"
    assert client.post(START + "?cached=1").json["latest"] == "1.10.0"
    updates.fetch_release.return_value = {"tag_name": "v1.6.3"}
    assert not second_instance.post(MANUAL).json["update_available"]
    assert not client.post(START + "?cached=1").json["update_available"]


def test_update_responses_ordered_inside_the_server_session(client, second_instance):
    set_pref(client, True)
    first = client.post(START).json
    cached = client.post(START + "?cached=1").json
    updates.fetch_release.side_effect = OSError("offline")
    failure = client.post(MANUAL).json
    assert failure["error"] == "offline"
    updates.fetch_release.side_effect = None
    updates.fetch_release.return_value = release(notice())
    manual = client.post(MANUAL).json
    assert manual["severity"] == "critical"
    assert first["check_order"] < cached["check_order"] < failure["check_order"] < manual["check_order"]
    assert {info["update_session"] for info in (first, cached, failure, manual)} == {app._UPDATE_SESSION}
    other = second_instance.post(START + "?cached=1").json
    assert other["update_session"] != first["update_session"]
    assert other["check_order"] == 1
    assert manual["severity"] == other["severity"]
