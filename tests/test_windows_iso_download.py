"""Retry a broken transfer without ever accepting partial or altered media."""
import hashlib
import shutil
import socket
import struct
import subprocess
import sys
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or not all(shutil.which(tool) for tool in ("bash", "curl", "sha256sum")),
    reason="ISO downloads run on Unix VM hosts",
)
SCRIPT = Path(__file__).resolve().parents[1] / "scripts/download_windows_iso.sh"
PAYLOAD = b"Fictional Windows ISO fixture\n" * 1024
SHA = hashlib.sha256(PAYLOAD).hexdigest()


@contextmanager
def download_server(mode):
    attempts = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            attempts.append(self.path)
            if mode == "unavailable":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(PAYLOAD)))
            self.end_headers()
            if mode == "reset" and len(attempts) == 1:
                self.wfile.write(PAYLOAD[:100])
                self.wfile.flush()
                self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                self.close_connection = True
                return
            self.wfile.write(PAYLOAD)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/windows.iso", attempts
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def download(tmp_path, url, sha=SHA):
    target = tmp_path / "windows.iso"
    result = subprocess.run(["bash", str(SCRIPT), url, str(target), sha],
                            capture_output=True, text=True, timeout=20)
    return result, target


def test_connection_reset_retries_and_discards_partial_output(tmp_path):
    with download_server("reset") as (url, attempts):
        result, target = download(tmp_path, url)
    assert result.returncode == 0, result.stderr
    assert len(attempts) == 2
    assert target.read_bytes() == PAYLOAD


def test_wrong_checksum_still_stops_the_vm_download(tmp_path):
    with download_server("success") as (url, attempts):
        result, _ = download(tmp_path, url, "0" * 64)
    assert result.returncode != 0
    assert len(attempts) == 1
    assert "FAILED" in result.stdout


def test_permanent_download_error_remains_a_failure_after_bounded_retries(tmp_path):
    with download_server("unavailable") as (url, attempts):
        result, target = download(tmp_path, url)
    assert result.returncode != 0
    assert len(attempts) == 4
    assert not target.exists() or not target.read_bytes()
