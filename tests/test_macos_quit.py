"""Probe native termination in separate processes, never with an installed app."""

import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import nullcontext
from importlib.util import find_spec
from pathlib import Path


def _probe(mode, revoke):
    assert os.environ["ERECHNUNG_TEST_MODE"] == "1"
    import AppKit
    import webview
    from Foundation import NSMakePoint
    from PyObjCTools import AppHelper

    import app
    import desktop
    import update_packages

    class Installer:
        def finish_install(self, *, before_commit):
            before_commit()
            print("INSTALL", flush=True)

        def cancel_install(self):
            print("CANCEL", flush=True)

    app.app.config.update(UPDATE_INSTALLER=Installer(), UPDATE_PLATFORM="macos")
    package = update_packages.Package("9.0.0", "macos", "test", 0, "test")
    app._downloads.job = update_packages._Job(package, app.BASE, state="queued", protect_archive=nullcontext)
    app._current_package = lambda: None if revoke else package

    window = webview.create_window("Quit probe", html="<p>Quit test</p>", hidden=True)
    webview.create_window = lambda *args, **kwargs: window

    def quit_app():
        native = AppKit.NSApplication.sharedApplication()
        if mode == "close":
            window.native.performClose_(None)
        elif mode == "terminate":
            native.terminate_(None)
        else:
            event = AppKit.NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
                AppKit.NSKeyDown, NSMakePoint(0, 0), AppKit.NSCommandKeyMask, 0,
                window.native.windowNumber(), None, "q", "q", False, 12,
            )
            native.sendEvent_(event)

    # The shown event runs on a worker. Send only to this process on its UI thread.
    window.events.shown += lambda: AppHelper.callAfter(quit_app)
    desktop.main()


@unittest.skipUnless(sys.platform == "darwin", "Requires macOS")
class TestNativeQuit(unittest.TestCase):
    def test_quit_routes(self):
        if not os.environ.get("ERECHNUNG_REQUIRE_NATIVE") and (
                find_spec("webview") is None or find_spec("AppKit") is None):
            self.skipTest("Requires native macOS build dependencies")
        root = Path(__file__).resolve().parents[1]
        for mode in ("close", "terminate", "shortcut"):
            for consent in ("approved", "revoked"):
                with self.subTest(mode=mode, consent=consent), tempfile.TemporaryDirectory() as tmp:
                    result = subprocess.run(
                        [sys.executable, __file__, mode, consent], cwd=root, timeout=30,
                        text=True, capture_output=True,
                        env={**os.environ, "ERECHNUNG_TEST_MODE": "1", "TMPDIR": tmp,
                             "PYTHONPATH": os.pathsep.join([str(root), os.environ.get("PYTHONPATH", "")])},
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    calls = [line for line in result.stdout.splitlines() if line in {"INSTALL", "CANCEL"}]
                    self.assertEqual(calls, ["CANCEL" if consent == "revoked" else "INSTALL"], result.stderr)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] in {"close", "terminate", "shortcut"}:
        _probe(sys.argv[1], sys.argv[2] == "revoked")
    else:
        unittest.main()
