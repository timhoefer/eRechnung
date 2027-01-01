"""Exercise the actual Werkzeug shutdown sequence without a listener or native installer."""
import socket
import socketserver
import sys
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import pytest
from test_update_packages import (
    INSTALL,
    LOCAL,
    NEW,
    PREF,
    START,
    STATUS,
    confirmation,
    enable,
    wait,
)
from test_update_packages import client as client
from test_update_packages import conn as conn
from test_update_packages import key as key
from werkzeug.serving import ThreadedWSGIServer

import app
import desktop
import update_packages


@pytest.mark.parametrize("public_key", ["", "not a key"])
@pytest.mark.parametrize("platform, module", [("darwin", "macos_update"), ("win32", "windows_update")])
def test_desktop_requires_configured_verifier(monkeypatch, platform, module, public_key):
    # Simulate the bundled application's feature gate without touching a real installation.
    adapter = Mock()
    adapter.supported.return_value = True
    monkeypatch.setitem(sys.modules, module, adapter)
    monkeypatch.setattr(desktop, "sys", SimpleNamespace(platform=platform, frozen=True))
    monkeypatch.setattr(desktop, "os", SimpleNamespace(environ={}))
    monkeypatch.setattr(update_packages, "PUBLIC_KEY", public_key)
    monkeypatch.delitem(app.app.config, "UPDATE_INSTALLER", raising=False)
    monkeypatch.delitem(app.app.config, "UPDATE_PLATFORM", raising=False)
    with patch.object(desktop.threading, "Thread") as worker:
        desktop._configure_updates()
        worker.assert_not_called()
    adapter.supported.assert_not_called()
    assert "UPDATE_INSTALLER" not in app.app.config
    assert "UPDATE_PLATFORM" not in app.app.config


@pytest.mark.parametrize("platform, module", [("darwin", "macos_update"), ("win32", "windows_update")])
def test_desktop_update_key_enables_only_macos(monkeypatch, client, conn, platform, module):
    """A working key and adapter must not opt Windows into in-app downloads."""
    adapter = Mock()
    adapter.supported.return_value = True
    monkeypatch.setitem(sys.modules, module, adapter)
    monkeypatch.setattr(desktop, "sys", SimpleNamespace(platform=platform, frozen=True))
    monkeypatch.setattr(desktop, "os", SimpleNamespace(environ={}))
    monkeypatch.delitem(app.app.config, "UPDATE_INSTALLER")
    monkeypatch.delitem(app.app.config, "UPDATE_PLATFORM")
    with patch.object(desktop.threading, "Thread") as worker:
        desktop._configure_updates()
    if platform == "darwin":
        worker.assert_called_once_with(target=adapter.recover_staging, daemon=True)
        worker.return_value.start.assert_called_once_with()
        assert app.app.config["UPDATE_INSTALLER"] is adapter
        assert app.app.config["UPDATE_PLATFORM"] == "macos"
    else:
        worker.assert_not_called()
        adapter.supported.assert_not_called()
        assert "UPDATE_INSTALLER" not in app.app.config
        assert "UPDATE_PLATFORM" not in app.app.config
        assert client.post(PREF, json={"enabled": True, "download": True}, headers=LOCAL).status_code == 400
        assert client.post(PREF, json={"enabled": True}).status_code == 200
        assert client.post(START).json["update_available"]
        assert client.post(INSTALL, headers=LOCAL, json={"version": NEW, "job": "old"}).status_code == 409
        conn.assert_not_called()


def signal_on_join(thread, event):
    join = thread.join

    def signal(*args, **kwargs):
        event.set()
        join(*args, **kwargs)

    thread.join = signal


@pytest.mark.parametrize("revoke", [True, False])
def test_shutdown_drains_pending_preference_before_install(monkeypatch, client, revoke):
    enable(client)
    assert client.post(INSTALL, headers=LOCAL, json=confirmation(client)).status_code == 202
    wait()
    assert client.get(STATUS).json["download"] == "queued"
    adapter = app.app.config["UPDATE_INSTALLER"]
    webview = MagicMock()
    monkeypatch.setitem(sys.modules, "webview", webview)
    monkeypatch.setitem(app.app.config, "DESKTOP", True)

    # Werkzeug itself calls server_close() in serve_forever's finally. A second
    # caller can see an empty worker list while the first is still joining it.
    server = ThreadedWSGIServer.__new__(ThreadedWSGIServer)
    socketserver.BaseServer.__init__(server, ("127.0.0.1", 0), None)
    server.socket, peer = socket.socketpair()
    server.server_port = 0
    server.shutdown_request = Mock()
    monkeypatch.setattr(desktop, "make_server", Mock(return_value=server))
    started, draining, resume = threading.Event(), threading.Event(), threading.Event()
    results = []
    serve = server.serve_forever
    shutdown = server.shutdown

    def run():
        # Keep the request pending until the desktop waits for Werkzeug.
        server.thread = threading.current_thread()
        signal_on_join(server.thread, resume)
        serve(poll_interval=0.01)

    def stop():
        shutdown()
        assert draining.wait(5)

    def pending_preference(*args):
        signal_on_join(threading.current_thread(), draining)
        started.set()
        if resume.wait(10):
            response = app.app.test_client().post(
                PREF, headers=LOCAL, json={"enabled": True, "download": not revoke}
            )
            results.append(response.status_code)

    server.serve_forever = run
    server.shutdown = stop
    server.finish_request = pending_preference

    def close_window(**kwargs):
        server.process_request(object(), ("127.0.0.1", 0))
        assert started.wait(5)

    webview.start.side_effect = close_window
    with peer, server.socket:
        try:
            desktop.main()
            assert results == [200]
        finally:
            resume.set()
            server.thread.join(timeout=5)
    if revoke:
        adapter.cancel_install.assert_called_once()
        adapter.finish_install.assert_not_called()
    else:
        adapter.finish_install.assert_called_once()
        adapter.cancel_install.assert_not_called()


@pytest.mark.parametrize("lookup", ["dns", "reply", "dependency"])
def test_close_with_stalled_dns(tmp_path, monkeypatch, lookup):
    """Use a real server worker and drain a simultaneous opt-out on close."""
    import app_updates

    monkeypatch.setattr(app, "BASE", tmp_path)
    monkeypatch.setattr(app, "_deps_cache", None)
    monkeypatch.setitem(app.app.config, "UPDATE_INSTALLER", Mock())
    monkeypatch.setitem(app.app.config, "UPDATE_PLATFORM", "macos")
    monkeypatch.setitem(app.app.config, "DESKTOP", True)
    webview = MagicMock()
    monkeypatch.setitem(sys.modules, "webview", webview)
    server = ThreadedWSGIServer.__new__(ThreadedWSGIServer)
    socketserver.BaseServer.__init__(server, ("127.0.0.1", 0), None)
    server.socket, peer = socket.socketpair()
    server.server_port = 0
    server.shutdown_request = Mock()
    monkeypatch.setattr(desktop, "make_server", Mock(return_value=server))
    client = app.app.test_client()
    assert client.post(PREF, json={"enabled": True}).status_code == 200
    resolving, release, completed = (threading.Event() for _ in range(3))

    def stall():
        resolving.set()
        assert release.wait(12)
        return b'{"tag_name":"v9.9.9"}'

    connection = MagicMock()
    connection.getresponse.return_value.status = 200
    connection.getresponse.return_value.read.side_effect = lambda _: stall()
    connection.close.side_effect = completed.set
    monkeypatch.setattr("http.client.HTTPSConnection", Mock(return_value=connection))
    monkeypatch.setattr(app_updates, "tls_context", Mock())
    if lookup == "dns":
        # Pause at connect as if DNS were still resolving. No real network.
        connection.connect.side_effect = stall
    elif lookup == "dependency":
        def check_dependency():
            stall()
            completed.set()
            return {"error": None}

        monkeypatch.setattr(app, "_fetch_drafthorse_version", check_dependency)

    def serve(kind, _):
        if kind == "metadata":
            if lookup == "dependency":
                app.drafthorse_version_info()
            else:
                client.post(START)
        else:
            assert app.app.test_client().post(PREF, json={"enabled": False}).status_code == 200

    server.finish_request = serve

    def close_window(**kwargs):
        server.process_request("metadata", ("127.0.0.1", 0))
        assert resolving.wait(5)
        server.process_request("revoke", ("127.0.0.1", 0))

    webview.start.side_effect = close_window
    with server.socket, peer:
        task = threading.Thread(target=desktop.main)
        task.start()
        try:
            assert resolving.wait(5)
            task.join(4)
            assert not task.is_alive(), "Shutdown blocked on passive metadata lookup"
            state = app_updates.read_state(tmp_path / "update-check.json")
            assert state["enabled"] is False
        finally:
            release.set()
            task.join(5)
        assert completed.wait(5)
    assert app_updates.read_state(tmp_path / "update-check.json") == state
    if lookup == "dns":
        connection.request.assert_not_called()
