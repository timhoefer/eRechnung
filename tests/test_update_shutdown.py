"""Exercise a real process exit without a live listener, native UI or installer."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


def _run_desktop(tmp_path, slow_dns):
    import socket
    import socketserver
    import threading
    import time
    from unittest.mock import MagicMock, Mock

    from werkzeug.serving import ThreadedWSGIServer

    import app
    import desktop

    assert app.TEST_MODE
    app.BASE = tmp_path
    webview = MagicMock()
    sys.modules["webview"] = webview
    server = ThreadedWSGIServer.__new__(ThreadedWSGIServer)
    socketserver.BaseServer.__init__(server, ("127.0.0.1", 0), None)
    server.socket, peer = socket.socketpair()
    server.server_port = 0
    server.shutdown_request = Mock()
    desktop.make_server = Mock(return_value=server)
    received = threading.Event()
    resolving = threading.Event()
    original_write = app._write_json
    original_lock = app.data_lock

    def preference(enabled):
        response = app.app.test_client().post("/updates/preference", json={"enabled": enabled})
        assert response.status_code == 200

    def delayed_write(path, data):
        received.set()
        # Longer than Werkzeug's normal 0.5s shutdown polling interval.
        time.sleep(0.9)
        original_write(path, data)

    def observe_lock(*args, **kwargs):
        if app.request.path == "/updates/preference":
            # The full preference POST has arrived and is about to take the lock.
            received.set()
        return original_lock(*args, **kwargs)

    def stalled_dns(host, *args, **kwargs):
        assert host == "api.github.com"
        resolving.set()
        threading.Event().wait(21)  # Longer than the 15s shutdown drain.
        raise socket.gaierror("offline")

    def close_window(**kwargs):
        if slow_dns:
            threading.Thread(target=app.app.test_client().post, args=("/updates/startup",), daemon=True).start()
            assert resolving.wait(5)
        server.process_request(object(), ("127.0.0.1", 0))
        assert received.wait(5)

    preference(True)
    if slow_dns:
        app.data_lock = observe_lock
        socket.getaddrinfo = stalled_dns
    else:
        app._write_json = delayed_write
    server.finish_request = lambda *_: preference(False)
    webview.start.side_effect = close_window
    with peer, server.socket:
        desktop.main()


@pytest.mark.parametrize("delay", ["write", "dns"])
def test_desktop_drains_an_already_received_optout(tmp_path, delay):
    root = Path(__file__).resolve().parents[1]
    subprocess.run(
        [sys.executable, __file__, str(tmp_path), delay], timeout=30, check=True, cwd=root,
        env={**os.environ, "ERECHNUNG_TEST_MODE": "1", "PYTHONPATH": str(root)},
    )
    assert json.loads((tmp_path / "update-check.json").read_text())["enabled"] is False


def test_pending_preferences_bound_wait_and_clear_even_on_failure():
    import app_updates

    with pytest.raises(OSError):
        with app_updates.pending_preference():
            assert not app_updates.wait_for_preferences(timeout=0)
            raise OSError("Unwritable preference")
    assert app_updates.wait_for_preferences(timeout=0)


if __name__ == "__main__":
    _run_desktop(Path(sys.argv[1]), slow_dns=sys.argv[2] == "dns")
