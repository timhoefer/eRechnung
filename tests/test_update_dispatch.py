"""Verify the boundary between local consent changes and an automatic request."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

import pytest
from test_updates import DAY, PREF, START, notice, release, set_pref
from test_updates import client as client
from test_updates import second_instance as second_instance

import app
import app_updates as updates
from app_updates import fetch_release
from invoice_archive import data_lock


def test_automatic_check_not_dispatched_after_confirmed_revocation(client):
    assert set_pref(client, True) == {"enabled": True}
    started, resume = Event(), Event()

    def prepare_context():
        started.set()
        assert resume.wait(10)
        return object()

    with (
        patch.object(updates, "fetch_release", fetch_release),
        patch.object(updates, "tls_context", side_effect=prepare_context),
        patch("http.client.HTTPSConnection") as https,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        conn = https.return_value
        conn.getresponse.return_value.status = 200
        conn.getresponse.return_value.read.return_value = json.dumps(release(notice())).encode()
        request = pool.submit(app.app.test_client().post, START)
        try:
            assert started.wait(5)
            assert set_pref(client, False) == {"enabled": False}
        finally:
            resume.set()
        assert request.result().json["enabled"] is False
        conn.connect.assert_not_called()
        conn.request.assert_not_called()
        conn.close.assert_called_once()


@pytest.mark.parametrize("again", [False, True])
def test_revocation_during_connect_cancels_the_get(client, second_instance, again):
    set_pref(client, True)
    connecting, resume = Event(), Event()

    def connect():
        connecting.set()
        assert resume.wait(10)

    with (
        patch.object(updates, "fetch_release", fetch_release),
        patch.object(updates, "tls_context"),
        patch("http.client.HTTPSConnection") as https,
        ThreadPoolExecutor(max_workers=2) as pool,
    ):
        conn = https.return_value
        conn.connect.side_effect = connect
        request = pool.submit(client.post, START)
        try:
            assert connecting.wait(5)
            assert pool.submit(set_pref, second_instance, False).result(timeout=5) == {"enabled": False}
            if again:
                assert set_pref(second_instance, True) == {"enabled": True}
        finally:
            resume.set()
        assert request.result(timeout=5).json["enabled"] is again
        second_instance.post(START)
        conn.connect.assert_called_once()
        conn.request.assert_not_called()
        conn.close.assert_called_once()


def test_dispatch_does_not_lock_invoices_or_wait_for_the_response_under_lock(client):
    assert set_pref(client, True) == {"enabled": True}
    sending, sent, receiving, done = Event(), Event(), Event(), Event()

    def send(*args, **kwargs):
        sending.set()
        assert sent.wait(10)

    def receive(*args):
        receiving.set()
        assert done.wait(10)
        return json.dumps(release(notice())).encode()

    def invoice_work():
        with data_lock(app.BASE):
            return True

    with (
        patch.object(updates, "fetch_release", fetch_release),
        patch.object(updates, "tls_context"),
        patch("http.client.HTTPSConnection") as https,
        ThreadPoolExecutor(max_workers=2) as pool,
    ):
        conn = https.return_value
        conn.request.side_effect = send
        conn.getresponse.return_value.status = 200
        conn.getresponse.return_value.read.side_effect = receive
        request = pool.submit(app.app.test_client().post, START)
        try:
            assert sending.wait(5)
            assert pool.submit(invoice_work).result(timeout=5)
            sent.set()
            assert receiving.wait(5)
            assert pool.submit(set_pref, client, False).result(timeout=5) == {"enabled": False}
        finally:
            sent.set()
            done.set()
        assert request.result().json["enabled"] is False
        conn.request.assert_called_once()


def test_paused_before_dispatch(client, second_instance, monkeypatch):
    now = DAY * 20
    monkeypatch.setattr(app.time, "time_ns", lambda: now)
    set_pref(client, True)
    start, done = Event(), Event()

    def prepare():
        if not start.is_set():
            start.set()
            assert done.wait(timeout=10)
        return object()

    sends = []
    with (
        patch.object(updates, "fetch_release", fetch_release),
        patch.object(updates, "tls_context", side_effect=prepare),
        patch("http.client.HTTPSConnection") as https,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        conn = https.return_value
        conn.request.side_effect = lambda *a, **k: sends.append(now)
        conn.getresponse.return_value.status = 200
        conn.getresponse.return_value.read.return_value = b'{"tag_name":"v1.6.3"}'
        in_flight = pool.submit(client.post, START)
        try:
            assert start.wait(timeout=5)
            now += DAY + 1
            second_instance.post(START)
        finally:
            done.set()
        in_flight.result(timeout=5)
    assert len(sends) == 1, sends


@pytest.mark.parametrize("failure", ["connect", "request"])
def test_sleep_before_dispatch_then_restart(client, second_instance, monkeypatch, failure):
    now = DAY * 20
    monkeypatch.setattr(app.time, "time_ns", lambda: now)
    set_pref(client, True)
    sends = []

    def prepare():
        nonlocal now
        if not sends:
            now += DAY + 1
        return object()

    def offline(*a, **k):
        sends.append(now)
        raise TimeoutError("offline")

    with (
        patch.object(updates, "fetch_release", fetch_release),
        patch.object(updates, "tls_context", side_effect=prepare),
        patch("http.client.HTTPSConnection") as https,
    ):
        getattr(https.return_value, failure).side_effect = offline
        assert client.post(START).json["error"] == "offline"
        now += 1_000_000_000
        second_instance.post(START)
    assert len(sends) == 1, sends


@pytest.mark.parametrize("again", [False, True])
def test_prepared_request_cannot_survive_revocation(client, second_instance, again):
    set_pref(client, True)

    def prepare():
        assert set_pref(second_instance, False)["enabled"] is False
        if again:
            assert set_pref(second_instance, True)["enabled"] is True
        return object()

    with (
        patch.object(updates, "fetch_release", fetch_release),
        patch.object(updates, "tls_context", side_effect=prepare),
        patch("http.client.HTTPSConnection") as https,
    ):
        client.post(START)
        https.return_value.connect.assert_not_called()
        https.return_value.request.assert_not_called()


def test_consent_token_rejected_after_identical_optout(client, second_instance):
    set_pref(client, False)
    before = client.get("/updates/state").json["consent_revision"]
    assert set_pref(second_instance, False)["enabled"] is False
    stale = client.post(PREF, json={"enabled": True}, headers={"X-Update-Consent": before})
    assert stale.status_code == 409
    client.post(START)
    updates.fetch_release.assert_not_called()
