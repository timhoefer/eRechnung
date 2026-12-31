"""Cross-check a stale critical notice against native macOS WebKit without opening a window."""

import sys
import time
from threading import Thread

import pytest
from test_issuer_profiles import client as client
from test_update_notice_recovery import attempt_export, slow_refresh
from werkzeug.serving import make_server

import app


@pytest.mark.skipif(sys.platform != "darwin", reason="Requires native macOS WebKit")
@pytest.mark.parametrize("extension", ["pdf", "xml"])
def test_wk_cached_critical(client, monkeypatch, tmp_path, extension):
    AppKit = pytest.importorskip("AppKit")
    WebKit = pytest.importorskip("WebKit")
    from Foundation import NSURL, NSDate, NSRunLoop, NSURLRequest

    assert app.OUTPUT_DIR.is_relative_to(tmp_path)
    app.BASE.mkdir(exist_ok=True)
    monkeypatch.setitem(app.app.config, "DESKTOP", True)
    monkeypatch.setattr(
        app,
        "ANNOUNCEMENT",
        {
            "id": "test",
            "auto_open": False,
            "items": [{"icon": "invoice", "title": {"de": "Test"}, "text": {"de": "Test"}}],
        },
    )
    monkeypatch.setattr(app, "drafthorse_version_info", lambda: {})
    AppKit.NSApplication.sharedApplication()
    config = WebKit.WKWebViewConfiguration.alloc().init()
    config.setWebsiteDataStore_(WebKit.WKWebsiteDataStore.nonPersistentDataStore())
    view = WebKit.WKWebView.alloc().initWithFrame_configuration_(((0, 0), (1280, 900)), config)

    def spin_until(condition):
        deadline = time.monotonic() + 12
        loop = NSRunLoop.currentRunLoop()
        while not condition():
            assert time.monotonic() < deadline, "WebKit did not resolve within the time limit"
            loop.runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.025))

    def js(script):
        results = []
        view.evaluateJavaScript_completionHandler_(
            script, lambda value, error: results.append((value, error))
        )
        spin_until(lambda: bool(results))
        value, error = results[0]
        assert error is None, str(error)
        return value

    server = make_server("127.0.0.1", 0, app.app, threaded=True)
    server.daemon_threads = False
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with slow_refresh(client, monkeypatch) as started:
            url = NSURL.URLWithString_(f"http://127.0.0.1:{server.server_port}/")
            view.loadRequest_(NSURLRequest.requestWithURL_(url))
            spin_until(started.is_set)
            js(attempt_export(extension))
            spin_until(
                lambda: (
                    bool(list(app.OUTPUT_DIR.glob("*." + extension)))
                    or js("document.querySelector('#update-details').open")
                )
            )
            assert not list(app.OUTPUT_DIR.glob("*." + extension)), "Invoice saved before warning"
            assert js("document.querySelector('#update-badge').dataset.severity") == "critical"
    finally:
        view.stopLoading()
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
