"""Exercise the actual Werkzeug shutdown sequence without a listener or native installer."""
import socket
import socketserver
import sys
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from test_update_packages import INSTALL, LOCAL, PREF, STATUS, confirmation, enable, wait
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
    desktop._configure_updates()
    adapter.supported.assert_not_called()
    assert "UPDATE_INSTALLER" not in app.app.config
    assert "UPDATE_PLATFORM" not in app.app.config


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
